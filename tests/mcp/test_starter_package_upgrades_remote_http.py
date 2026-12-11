# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve mode over HTTP, in process: MCP sessions, per-connection device sign-in, and the HTTP guard."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import httpx
from mcp.types import LATEST_PROTOCOL_VERSION
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_modules import load_starter_package_upgrades_modules  # noqa: E402

server = load_starter_package_upgrades_modules()["server"]
from starter_package_upgrades.authentication import STORAGE_CONNECTION, Identity  # noqa: E402
from starter_package_upgrades.connection import ConnectionManager  # noqa: E402
from starter_package_upgrades.remote import serve  # noqa: E402
from starter_package_upgrades.remote.access_log import SelfCheckProbe  # noqa: E402
from starter_package_upgrades.remote.app import build_app  # noqa: E402
from starter_package_upgrades.remote.budget import BudgetedRunner  # noqa: E402
from starter_package_upgrades.remote.codespaces import self_check  # noqa: E402
from starter_package_upgrades.remote.connections import MAX_CONNECTIONS, ConnectionRegistry  # noqa: E402
from starter_package_upgrades.remote.settings import resolve  # noqa: E402
from starter_package_upgrades.service import UpgradeService  # noqa: E402

PUBLIC = "https://spu.test"
TENANT = "11111111-1111-4111-8111-111111111111"
MAKER = "maker@contoso.test"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _token() -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"tid": TENANT}).encode()).rstrip(b"=").decode()
    return f"e30.{claims}.private-signature"


class DeviceApp:
    def __init__(self) -> None:
        self.release = threading.Event()
        self.flows: list[dict[str, Any]] = []
        self.accounts: list[dict[str, Any]] = []

    def initiate_device_flow(self, scopes: list[str]) -> dict[str, Any]:
        flow = {"user_code": f"CODE-{len(self.flows) + 1:04d}", "verification_uri": "https://microsoft.com/devicelogin",
                "expires_at": time.time() + 900}
        self.flows.append(flow)
        return flow

    def acquire_token_by_device_flow(self, flow: dict[str, Any]) -> dict[str, Any]:
        while not self.release.wait(0.01):
            if flow["expires_at"] < time.time():
                return {"error": "expired_token"}
        self.accounts = [{"home_account_id": "home-1", "local_account_id": "oid-1", "realm": TENANT, "username": MAKER}]
        return {"access_token": _token(), "id_token_claims": {"oid": "oid-1"}}

    def get_accounts(self) -> list[dict[str, Any]]:
        return list(self.accounts)


class SilentAuth:
    storage = STORAGE_CONNECTION

    def acquire(self, ring: str, **kwargs: Any) -> Identity:
        return Identity("refreshed-token", kwargs["tenant_id"], kwargs["account_id"], kwargs["account_hint"])


class Harness:
    def __init__(self, root: Path) -> None:
        self.settings = resolve(public_url=PUBLIC, env={})
        self.logs: list[str] = []
        self.ended: list[str] = []
        self.probe = SelfCheckProbe()
        self.device = DeviceApp()
        self.connections = ConnectionRegistry(
            root, log=self.logs.append, sign_in_wait=0.05, app_factory=lambda _tenant, _cache: self.device,
            manager_factory=lambda folder, _auth, state: ConnectionManager(folder, auth=SilentAuth(), state=state),
            on_end=self.ended.append,
        )
        self.app, self.starlette = build_app(
            server, self.settings, log=self.logs.append, connections=self.connections, probe=self.probe,
        )

    def run(self, scenario: Callable[[httpx.AsyncClient], Awaitable[Any]]) -> Any:
        async def main() -> Any:
            async with self.starlette.router.lifespan_context(self.starlette):
                transport = httpx.ASGITransport(app=self.app)
                async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as client:
                    return await scenario(client)

        return asyncio.run(main())


async def initialize(client: httpx.AsyncClient, **headers: str) -> httpx.Response:
    return await client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 0, "method": "initialize",
        "params": {"protocolVersion": LATEST_PROTOCOL_VERSION, "capabilities": {},
                   "clientInfo": {"name": "test-app", "version": "1"}},
    }, headers={**MCP_HEADERS, **headers})


async def open_session(client: httpx.AsyncClient) -> str:
    session = (await initialize(client)).headers["mcp-session-id"]
    await client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                      headers={**MCP_HEADERS, "mcp-session-id": session, "mcp-protocol-version": LATEST_PROTOCOL_VERSION})
    return session


async def rpc(client: httpx.AsyncClient, session: str, method: str, params: dict | None = None) -> httpx.Response:
    return await client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={**MCP_HEADERS, "mcp-session-id": session, "mcp-protocol-version": LATEST_PROTOCOL_VERSION},
    )


async def call(client: httpx.AsyncClient, session: str, tool: str, **arguments: Any) -> dict[str, Any]:
    response = await rpc(client, session, "tools/call", {"name": tool, "arguments": arguments})
    return response.json()["result"]["structuredContent"]


@pytest.fixture
def harness(tmp_path: Path, monkeypatch) -> Harness:
    result = Harness(tmp_path / "data")
    monkeypatch.setattr(server, "_service_instance", UpgradeService(tmp_path / "data"))
    monkeypatch.setattr(server, "_remote", BudgetedRunner(server._operation_lock, budget=5, log=result.logs.append))
    monkeypatch.setattr(server, "_connections", result.connections)
    return result


def test_each_connection_signs_in_on_its_own_and_logs_hold_no_secrets(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        first = await open_session(client)
        listed = await rpc(client, first, "tools/list")
        pending = await call(client, first, "connect_upgrade_account")
        harness.device.release.set()
        connection = harness.connections.get(first)
        await asyncio.to_thread(connection.sign_in.done.wait, 5)
        signed_in = await call(client, first, "connect_upgrade_account")
        second = await open_session(client)
        theirs = await call(client, second, "get_upgrade_connection")
        mine = await call(client, first, "get_upgrade_connection")
        return SimpleNamespace(first=first, second=second, listed=listed, pending=pending, signed_in=signed_in,
                               theirs=theirs, mine=mine)

    result = harness.run(scenario)
    local = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert {tool["name"] for tool in result.listed.json()["result"]["tools"]} == local
    assert result.pending["status"] == "sign_in_pending" and result.pending["userCode"] == "CODE-0001"
    assert result.signed_in["status"] == "signed_in" and result.signed_in["identity"]["account"] == MAKER
    assert (result.theirs["status"], result.theirs["mode"]) == ("not_connected", "remote")
    assert result.mine["identity"]["account"] == MAKER and "signIn" not in result.mine
    log = "\n".join(harness.logs)
    assert "session  opened  c:" in log and f"signin   {MAKER}" in log
    assert "tool     connect_upgrade_account  pending" in log and "tool     connect_upgrade_account  ok" in log
    assert "http     POST /mcp 200" in log
    leaked = [value for value in (result.first, result.second, "CODE-0001", _token(), "private-signature")
              if value in log]
    assert leaked == []


def test_closing_a_connection_forgets_it_and_its_waiting_code(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        session = await open_session(client)
        await call(client, session, "connect_upgrade_account")
        closed = await client.delete("/mcp", headers={"mcp-session-id": session,
                                                      "mcp-protocol-version": LATEST_PROTOCOL_VERSION})
        after = await rpc(client, session, "tools/list")
        unknown = await rpc(client, "f" * 32, "tools/list")
        return closed, after, unknown

    closed, after, unknown = harness.run(scenario)
    assert closed.status_code == 200
    assert (after.status_code, unknown.status_code) == (404, 404)
    assert len(harness.ended) == 1 and harness.device.flows[0]["expires_at"] == 0
    assert "session  ended (closed by the app)" in "\n".join(harness.logs)


def test_machine_endpoints_never_redirect_and_check_the_host_and_origin(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        return SimpleNamespace(
            health=await client.get("/healthz"),
            metadata=await client.get("/.well-known/oauth-protected-resource"),
            slash=await client.get("/mcp/"),
            missing=await client.get("/nope"),
            foreign=await client.get("/healthz", headers={"Host": "evil.test"}),
            origin=await initialize(client, Origin="https://evil.test"),
        )

    result = harness.run(scenario)
    assert result.health.json() == {"server": "ess-starter-package-upgrades", "ok": True}
    assert result.health.headers["x-content-type-options"] == "nosniff"
    for response in (result.metadata, result.slash, result.missing):
        assert (response.status_code, response.json()["error"]) == (404, "not_found")
    assert result.foreign.status_code == 421
    assert result.origin.status_code == 403
    assert harness.connections.open_count == 0


def test_the_server_refuses_more_connections_than_its_cap(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        opened = [await initialize(client) for _ in range(MAX_CONNECTIONS)]
        return opened, await initialize(client)

    opened, refused = harness.run(scenario)
    assert all(response.status_code == 200 for response in opened)
    assert refused.status_code == 503


def test_self_check_tells_a_reachable_server_from_a_private_port(harness: Harness):
    def through_app(**kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=harness.app), **kwargs)

    def private_port(**kwargs: Any) -> httpx.AsyncClient:
        transport = httpx.MockTransport(lambda _request: httpx.Response(302, headers={"location": "https://github.com/login"}))
        return httpx.AsyncClient(transport=transport, **kwargs)

    reachable = harness.run(lambda _client: self_check(harness.settings, harness.probe, client_factory=through_app))
    private = asyncio.run(self_check(harness.settings, SelfCheckProbe(), client_factory=private_port, delay=0))
    assert reachable.status == "ok"
    assert private.status == "private" and "gh codespace ports visibility 8765:public" in private.message
    assert not any("/healthz" in line for line in harness.logs)


@pytest.mark.parametrize(("argv", "code"), [
    (["--public-url", "http://example.test"], "invalid_public_url"),
    (["--public-url", "https://example.test", "--allow-account", "maker"], "invalid_setting"),
])
def test_serve_stops_before_listening_on_bad_settings(capsys, argv, code):
    assert serve.main(argv, server) == 2
    assert code in capsys.readouterr().err