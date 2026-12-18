# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve mode over HTTP, in process: MCP sessions, per-connection browser sign-in, the sign-in port and the
HTTP guard."""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import http.client
import json
from pathlib import Path
import sys
import threading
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
from starter_package_upgrades.remote.codespaces import hints as codespace_hints  # noqa: E402
from starter_package_upgrades.remote.connections import MAX_CONNECTIONS, ConnectionRegistry, connection_key  # noqa: E402
from starter_package_upgrades.remote.reachability import self_check  # noqa: E402
from starter_package_upgrades.remote.settings import MCP_PATH, resolve  # noqa: E402
from starter_package_upgrades.remote.sign_in_port import MAX_BODY, SignInListener  # noqa: E402
from starter_package_upgrades.service import UpgradeService  # noqa: E402

PUBLIC = "https://spu.test"
TENANT = "11111111-1111-4111-8111-111111111111"
MAKER = "maker@contoso.test"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _token() -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"tid": TENANT}).encode()).rstrip(b"=").decode()
    return f"e30.{claims}.private-signature"


class BrowserApp:
    def __init__(self) -> None:
        self.flows: list[dict[str, Any]] = []
        self.redeemed: list[dict[str, str]] = []
        self.accounts: list[dict[str, Any]] = []

    def initiate_auth_code_flow(self, scopes: list[str], redirect_uri: str | None = None, **_options: Any):
        state = f"link-state-{len(self.flows) + 1:04d}"
        flow = {"state": state, "auth_uri": f"https://login.microsoftonline.com/organizations/authorize?state={state}",
                "redirect_uri": redirect_uri}
        self.flows.append(flow)
        return flow

    def acquire_token_by_auth_code_flow(self, flow: dict[str, Any], response: dict[str, str]) -> dict[str, Any]:
        assert response["state"] == flow["state"]
        self.redeemed.append(dict(response))
        self.accounts = [{"home_account_id": f"oid-1.{TENANT}", "local_account_id": "oid-1", "realm": "organizations",
                          "username": MAKER}]
        client_info = base64.urlsafe_b64encode(json.dumps({"uid": "oid-1", "utid": TENANT}).encode()).decode()
        return {"access_token": _token(), "client_info": client_info.rstrip("="), "id_token_claims": {"oid": "oid-1"}}

    def get_accounts(self) -> list[dict[str, Any]]:
        return list(self.accounts)


class SilentAuth:
    storage = STORAGE_CONNECTION

    def acquire(self, ring: str, **kwargs: Any) -> Identity:
        return Identity("refreshed-token", kwargs["tenant_id"], kwargs["account_id"], kwargs["account_hint"])


class Harness:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.settings = resolve(public_url=PUBLIC, env={})
        self.logs: list[str] = []
        self.ended: list[str] = []
        self.probe = SelfCheckProbe()
        self.browser = BrowserApp()
        self.connections = ConnectionRegistry(
            root, log=self.logs.append, sign_in_wait=0.05, app_factory=lambda _tenant, _cache: self.browser,
            manager_factory=lambda folder, _auth, state: ConnectionManager(folder, auth=SilentAuth(), state=state),
            on_end=self.ended.append,
        )
        self.app, self.starlette = build_app(
            server, self.settings, log=self.logs.append, connections=self.connections, probe=self.probe,
        )
        monkeypatch.setattr(server, "_service_instance", UpgradeService(root))
        monkeypatch.setattr(server, "_remote", BudgetedRunner(server._operation_lock, budget=5, log=self.logs.append))
        monkeypatch.setattr(server, "_connections", self.connections)

    @asynccontextmanager
    async def client(self):
        async with self.starlette.router.lifespan_context(self.starlette):
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url=PUBLIC) as client:
                yield client

    def run(self, scenario: Callable[[httpx.AsyncClient], Awaitable[Any]]) -> Any:
        async def main() -> Any:
            async with self.client() as client:
                return await scenario(client)

        return asyncio.run(main())


async def initialize(client: httpx.AsyncClient, **headers: str) -> httpx.Response:
    return await client.post(MCP_PATH, json={
        "jsonrpc": "2.0", "id": 0, "method": "initialize",
        "params": {"protocolVersion": LATEST_PROTOCOL_VERSION, "capabilities": {},
                   "clientInfo": {"name": "test-app", "version": "1"}},
    }, headers={**MCP_HEADERS, **headers})


async def open_session(client: httpx.AsyncClient) -> str:
    session = (await initialize(client)).headers["mcp-session-id"]
    await client.post(MCP_PATH, json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                      headers={**MCP_HEADERS, "mcp-session-id": session, "mcp-protocol-version": LATEST_PROTOCOL_VERSION})
    return session


async def rpc(client: httpx.AsyncClient, session: str, method: str, params: dict | None = None) -> httpx.Response:
    return await client.post(
        MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={**MCP_HEADERS, "mcp-session-id": session, "mcp-protocol-version": LATEST_PROTOCOL_VERSION},
    )


async def call(client: httpx.AsyncClient, session: str, tool: str, **arguments: Any) -> dict[str, Any]:
    response = await rpc(client, session, "tools/call", {"name": tool, "arguments": arguments})
    return response.json()["result"]["structuredContent"]


@pytest.fixture
def harness(tmp_path: Path, monkeypatch) -> Harness:
    return Harness(tmp_path / "data", monkeypatch)


def to_sign_in_port(port: int, method: str = "POST", path: str = "/", body: str | None = None,
                    **headers: str) -> SimpleNamespace:
    """A request to the listener this test started on 127.0.0.1 (the MCP tests block httpx network I/O)."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return SimpleNamespace(status_code=response.status, text=response.read().decode("utf-8"),
                               headers={name.casefold(): value for name, value in response.getheaders()})
    finally:
        connection.close()


def post_sign_in(port: int, body: str, **headers: str) -> SimpleNamespace:
    """What the maker's browser sends after Microsoft's sign-in page, through the forwarded port."""
    return to_sign_in_port(port, body=body, **{
        "Content-Type": "application/x-www-form-urlencoded", "Origin": "https://login.microsoftonline.com", **headers,
    })


def test_each_connection_signs_in_on_its_own_and_logs_hold_no_secrets(harness: Harness):
    listener = SignInListener(harness.connections.complete, port=0, log=harness.logs.append)
    listener.start()

    async def scenario(client: httpx.AsyncClient):
        first = await open_session(client)
        listed = await rpc(client, first, "tools/list")
        pending = await call(client, first, "connect_upgrade_account")
        state = harness.browser.flows[0]["state"]
        page = await asyncio.to_thread(
            post_sign_in, listener.port, f"code=private-code&state={state}&session_state=private-session",
            Host=f"localhost:{listener.port}",
        )
        signed_in = await call(client, first, "get_upgrade_connection")
        second = await open_session(client)
        theirs = await call(client, second, "get_upgrade_connection")
        mine = await call(client, first, "get_upgrade_connection")
        return SimpleNamespace(first=first, second=second, listed=listed, pending=pending, page=page,
                               signed_in=signed_in, theirs=theirs, mine=mine)

    try:
        result = harness.run(scenario)
    finally:
        listener.stop()
    # A remote server offers the same tools, AI suggestions included.
    local = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
    tools = {tool["name"]: tool for tool in result.listed.json()["result"]["tools"]}
    assert set(tools) == set(local)
    writes = {name for name, tool in tools.items() if not tool["annotations"]["readOnlyHint"]}
    assert writes == {"select_upgrade_environment", "select_upgrade_agent",
                      "check_starter_package_upgrade", "dismiss_starter_package_upgrade"}
    for name, tool in tools.items():
        assert tool["_meta"] == local[name].meta
        if name not in ("list_upgrade_agents", "open_starter_package_upgrade"):
            # FastMCP derives the schema title from the transport-specific handler.
            for field in ("properties", "required", "$defs"):
                assert tool["inputSchema"].get(field) == local[name].inputSchema.get(field)
        assert tool["annotations"]["destructiveHint"] is False
        assert tool["annotations"]["title"] and "_" not in tool["annotations"]["title"]
    assert tools["dismiss_starter_package_upgrade"]["inputSchema"]["properties"]["confirmed"]["default"] is False
    assert result.pending["status"] == "sign_in_pending" and result.pending["signInUrl"].endswith("link-state-0001")
    assert result.page.status_code == 200 and "You're signed in" in result.page.text
    assert "private-code" not in result.page.text and "link-state" not in result.page.text
    assert harness.browser.redeemed == [{"code": "private-code", "state": "link-state-0001",
                                         "session_state": "private-session"}]
    assert result.signed_in["status"] == "signed_in" and result.signed_in["identity"]["account"] == MAKER
    assert (result.theirs["status"], result.theirs["mode"]) == ("not_connected", "remote")
    assert result.mine["identity"]["account"] == MAKER and "signIn" not in result.mine
    log = "\n".join(harness.logs)
    assert "session  opened  c:" in log and f"signin   {MAKER}" in log
    assert log.count("tool     connect_upgrade_account ") == 1 and "tool     get_upgrade_connection  ok" in log
    assert f"http     POST {MCP_PATH} 200" in log
    leaked = [value for value in (result.first, result.second, "link-state-0001", "private-code", "private-session",
                                  _token(), "private-signature") if value in log]
    assert leaked == []


def test_remote_preview_and_summary_use_only_reads_and_leave_the_connection_unselected(harness: Harness, monkeypatch):
    from starter_package_upgrades import connection
    from tests.scripts.starter_package_upgrade_samples import preview_payload
    from tests.scripts.test_starter_package_upgrades_connection import AGENT, ENV, OTHER, FakeAPI

    api = FakeAPI()
    monkeypatch.setattr(connection, "derive_environment_host", lambda *_args: api.host)
    monkeypatch.setattr(connection, "list_environments", lambda *_args: [{"id": ENV}, {"id": OTHER}])
    monkeypatch.setattr(connection, "AgentBuilderClient", lambda *_args, **_kwargs: api)
    monkeypatch.setattr(server._service_instance.api, "preview", lambda *_args: preview_payload(conflicts=[]))

    async def scenario(client: httpx.AsyncClient):
        session = await open_session(client)
        tools = {t["name"]: t for t in (await rpc(client, session, "tools/list")).json()["result"]["tools"]}

        async def read(name, **args):
            assert tools[name]["annotations"]["readOnlyHint"] is True
            return await call(client, session, name, **args)

        await read("connect_upgrade_account")
        assert harness.connections.complete({"state": harness.browser.flows[0]["state"], "code": "code"}) == "finished"
        before = await read("get_upgrade_connection")
        assert before["status"] == "signed_in"
        await read("list_upgrade_environments")
        agents = await read("list_upgrade_agents", environmentId=ENV)
        assert agents["environment"]["id"] == ENV and agents["agents"][0]["id"] == AGENT
        for args in ({"agentId": AGENT}, {"environmentId": ENV}, {"environmentId": OTHER, "agentId": AGENT},
                     {"environmentId": ENV, "agentId": OTHER}):
            refused = await read("open_starter_package_upgrade", **args)
            assert refused["error"]["code"] == "invalid_selection"
        opened = await read("open_starter_package_upgrade", environmentId=ENV, agentId=AGENT)
        assert opened["target"]["environmentId"] == ENV and opened["target"]["agentId"] == AGENT
        result = await read("review_starter_package_upgrade", sessionId=opened["sessionId"], decisions=[])
        assert result["confirmationRequired"] is False and "reviewId" not in result
        server._service_instance.store.begin_attempt({"environment": {"id": ENV}, "agent": {"id": AGENT}}, {})
        blocked = await read("open_starter_package_upgrade", environmentId=ENV, agentId=AGENT)
        assert blocked["error"]["code"] == "attempt_pending"
        assert blocked["error"]["details"]["target"] == opened["target"]
        assert await read("get_upgrade_connection") == before

    harness.run(scenario)


def test_a_suggestion_reads_the_callers_review_and_outlasts_the_tool_budget(harness: Harness, monkeypatch):
    suggest = "suggest_starter_package_merge"
    owners: list[str] = []
    drafted: list[str] = []
    release = threading.Event()

    def document(view: UpgradeService, session_id: str, selection_id: str) -> dict[str, Any]:
        owners.append(view.owner)
        return {"selectionId": selection_id}

    async def draft(item: dict[str, Any], _provider: Any) -> dict[str, Any]:
        drafted.append(item["selectionId"])
        await asyncio.to_thread(release.wait, 5)
        return {"selectionId": item["selectionId"], "mergedContent": "Merged", "rationale": "", "unresolved": []}

    monkeypatch.setattr(UpgradeService, "merge_document", document)
    monkeypatch.setattr(server.suggestions, "suggest_merge", draft)
    monkeypatch.setattr(server, "_suggestion_provider", "maker-provider")
    monkeypatch.setattr(server, "_remote", BudgetedRunner(server._operation_lock, budget=0.2, log=harness.logs.append))
    arguments = {"sessionId": "review-1", "selectionId": "topic:greeting"}

    async def scenario(client: httpx.AsyncClient):
        mine, theirs = await open_session(client), await open_session(client)
        first = await call(client, mine, suggest, **arguments)
        busy = await call(client, theirs, suggest, **arguments)
        release.set()
        for _ in range(50):
            result = await call(client, mine, suggest, **arguments)
            if result.get("status") != "still_working":
                return mine, first, busy, result
            await asyncio.sleep(0.05)
        raise AssertionError("The suggestion never finished.")

    mine, first, busy, result = harness.run(scenario)
    assert first["status"] == "still_working" and first["pending"] is True
    assert busy["error"]["code"] == "suggestion_busy"
    assert result["mergedContent"] == "Merged"
    # Drafted once, from the caller's own review, however often the app asked.
    assert (owners, drafted) == ([connection_key(mine)], ["topic:greeting"])
    log = "\n".join(harness.logs)
    assert f"tool     {suggest}  pending" in log and f"tool     {suggest}  ok" in log


def test_closing_a_connection_forgets_it_and_its_waiting_link(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        session = await open_session(client)
        await call(client, session, "connect_upgrade_account")
        closed = await client.delete(MCP_PATH, headers={"mcp-session-id": session,
                                                      "mcp-protocol-version": LATEST_PROTOCOL_VERSION})
        after = await rpc(client, session, "tools/list")
        unknown = await rpc(client, "f" * 32, "tools/list")
        return closed, after, unknown

    closed, after, unknown = harness.run(scenario)
    assert closed.status_code == 200
    assert (after.status_code, unknown.status_code) == (404, 404)
    assert len(harness.ended) == 1
    assert harness.connections.complete({"code": "c", "state": harness.browser.flows[0]["state"]}) == "unknown"
    assert "session  ended (closed by the app)" in "\n".join(harness.logs)


def test_machine_endpoints_never_redirect_and_check_the_host_and_origin(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        return SimpleNamespace(
            health=await client.get("/healthz"),
            metadata=await client.get("/.well-known/oauth-protected-resource"),
            slash=await client.get(f"{MCP_PATH}/"),
            old=await client.post("/mcp", json={}, headers=MCP_HEADERS),
            missing=await client.get("/nope"),
            foreign=await client.get("/healthz", headers={"Host": "evil.test"}),
            origin=await initialize(client, Origin="https://evil.test"),
        )

    result = harness.run(scenario)
    assert result.health.json() == {"server": "ess-starter-package-upgrades", "ok": True}
    assert result.health.headers["x-content-type-options"] == "nosniff"
    for response in (result.metadata, result.slash, result.old, result.missing):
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
    private = asyncio.run(self_check(harness.settings, SelfCheckProbe(), hints=codespace_hints(8765),
                                     client_factory=private_port, delay=0))
    assert reachable.status == "ok"
    assert private.status == "private" and "gh codespace ports visibility 8765:public" in private.message
    assert not any("/healthz" in line for line in harness.logs)


@pytest.mark.parametrize(("argv", "code"), [
    (["--public-url", "http://example.test"], "invalid_public_url"),
    (["--public-url", "https://example.test", "--allow-account", "maker"], "invalid_setting"),
    (["--public-url", "https://example.test", "--sign-in-port", "8765"], "invalid_port"),
    (["--tunnel", "devtunnel", "--public-url", "https://example.test"], "invalid_setting"),
    (["--public-url", "https://example.test", "--tunnel-account", "octo"], "invalid_setting"),
    (["--tunnel", "devtunnel", "--allow-account", "maker"], "invalid_setting"),
])
def test_serve_stops_before_listening_on_bad_settings(capsys, monkeypatch, argv, code):
    loaded: list[Any] = []
    monkeypatch.setattr(serve.tunnels, "load", lambda *args: loaded.append(args))
    assert serve.main(argv, server) == 2
    assert code in capsys.readouterr().err
    assert loaded == []  # the tunnel never signs in or publishes anything with bad settings


def _free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_serve_publishes_nothing_when_the_tunnel_cannot_prepare(capsys, monkeypatch, tmp_path: Path):
    from starter_package_upgrades.errors import UpgradeError

    calls: list[str] = []

    class RefusingTunnel:
        def prepare(self, port: int) -> str:
            calls.append(f"prepare {port}")
            raise UpgradeError("tunnel_account_mismatch", "Nothing is published.")

        def start(self) -> None:
            calls.append("start")

    contexts: list[Any] = []
    monkeypatch.setattr(serve.tunnels, "load",
                        lambda name, context: contexts.append((name, context)) or RefusingTunnel())
    monkeypatch.setattr(server, "_service_instance", UpgradeService(tmp_path / "data"))
    monkeypatch.setenv("ESS_UPGRADE_DATA_DIR", str(tmp_path / "data"))
    port, sign_in_port = _free_port(), _free_port()
    argv = ["--tunnel", "devtunnel", "--tunnel-account", "octo", "--port", str(port),
            "--sign-in-port", str(sign_in_port)]
    assert serve.main(argv, server) == 2
    assert calls == [f"prepare {port}"]
    assert contexts[0][0] == "devtunnel" and contexts[0][1].account == "octo"
    assert "tunnel_account_mismatch: Nothing is published." in capsys.readouterr().err


def test_the_banner_for_a_tunnel_on_this_computer_says_where_sign_in_finishes(tmp_path: Path):
    settings = resolve(public_url="https://quiet-fox-8765.usw2.devtunnels.ms", env={})
    text = serve.banner(settings, root=tmp_path, notice=None, codespace=False, tunnel="Microsoft Dev Tunnels")
    assert "Connector URL    https://quiet-fox-8765.usw2.devtunnels.ms/starter-package-upgrades/mcp" in text
    assert "build.py --cowork-mcp-url https://quiet-fox-8765.usw2.devtunnels.ms/starter-package-upgrades/mcp" in text
    assert "Tunnel           Microsoft Dev Tunnels" in text and "a browser on this computer" in text
    assert "AI suggestions   On, as this computer's GitHub Copilot sign-in." in text
    assert "gh codespace" not in text and "Make port" not in text


def test_the_landing_page_lists_the_tools_and_connector_url_but_nothing_private(harness: Harness):
    async def scenario(client: httpx.AsyncClient):
        session = await open_session(client)
        await call(client, session, "connect_upgrade_account")
        return await client.get("/"), session

    page, session = harness.run(scenario)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["content-security-policy"].startswith("default-src 'none'")
    assert f"{PUBLIC}{MCP_PATH}" in page.text
    for tool in asyncio.run(server.mcp.list_tools()):
        assert f"<code>{tool.name}</code>" in page.text, tool.name
    assert session not in page.text and "link-state" not in page.text and "login.microsoftonline" not in page.text

def test_the_sign_in_port_takes_only_a_sign_in_response_at_localhost():
    received: list[dict[str, str]] = []
    logs: list[str] = []

    def complete(form):
        received.append(form)
        return "finished" if form["state"] == "waiting" else "unknown"

    listener = SignInListener(complete, port=0, log=logs.append)
    listener.start()
    port = listener.port
    try:
        signed_in = post_sign_in(port, "code=private-code&state=waiting", Host=f"localhost:{port}")
        unknown = post_sign_in(port, "code=c&state=elsewhere")
        public = post_sign_in(port, "code=c&state=waiting", Host=f"fuzzy-space-{port}.app.github.dev")
        duplicate = post_sign_in(port, "code=c&state=waiting&state=other")
        no_state = post_sign_in(port, "code=c")
        not_a_form = post_sign_in(port, '{"code":"c","state":"waiting"}', **{"Content-Type": "application/json"})
        oversized = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        oversized.putrequest("POST", "/")
        oversized.putheader("Content-Type", "application/x-www-form-urlencoded")
        oversized.putheader("Content-Length", str(MAX_BODY + 1))
        oversized.endheaders()
        too_large = oversized.getresponse()
        oversized.close()
        other_path = to_sign_in_port(port, path="/callback", body="code=c&state=waiting",
                                     **{"Content-Type": "application/x-www-form-urlencoded"})
        info = to_sign_in_port(port, "GET")
    finally:
        listener.stop()

    statuses = [response.status_code for response in (
        signed_in, unknown, public, duplicate, no_state, not_a_form, other_path, info,
    )]
    assert statuses == [200, 400, 421, 400, 400, 415, 404, 200] and too_large.status == 413
    assert received == [{"code": "private-code", "state": "waiting"}, {"code": "c", "state": "elsewhere"}]
    assert "You're signed in" in signed_in.text and "private-code" not in signed_in.text
    assert signed_in.headers["cache-control"] == "no-store"
    assert signed_in.headers["content-security-policy"].startswith("default-src 'none'")
    assert logs == ["signin   refused a request for another address"]
