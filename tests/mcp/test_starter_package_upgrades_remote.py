# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve-mode building blocks: settings, time budget and per-connection device sign-in."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_modules import load_starter_package_upgrades_modules  # noqa: E402

server = load_starter_package_upgrades_modules()["server"]
from starter_package_upgrades.authentication import STORAGE_CONNECTION, Identity  # noqa: E402
from starter_package_upgrades.connection import ConnectionManager  # noqa: E402
from starter_package_upgrades.errors import UpgradeError  # noqa: E402
from starter_package_upgrades.remote import connections as remote_connections  # noqa: E402
from starter_package_upgrades.remote.budget import BudgetedRunner  # noqa: E402
from starter_package_upgrades.remote.connections import ConnectionRegistry, connection_key  # noqa: E402
from starter_package_upgrades.remote.settings import resolve  # noqa: E402

CODESPACE = {"CODESPACES": "true", "CODESPACE_NAME": "fuzzy-space", "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev"}
TENANT = "11111111-1111-4111-8111-111111111111"
OTHER_TENANT = "44444444-4444-4444-8444-444444444444"
MAKER = "maker@contoso.test"


def test_settings_derive_the_codespaces_url_and_its_allowed_hosts():
    settings = resolve(env=CODESPACE)
    assert settings.public_url == "https://fuzzy-space-8765.app.github.dev"
    assert settings.resource_url == "https://fuzzy-space-8765.app.github.dev/mcp"
    assert settings.allowed_hosts == ("fuzzy-space-8765.app.github.dev", "127.0.0.1:8765", "localhost:8765")
    assert settings.host == "127.0.0.1"
    assert (settings.allowed_accounts, settings.allowed_tenants) == ((), ())


def test_settings_merge_and_normalize_who_may_sign_in():
    settings = resolve(
        public_url="https://example.test", accounts=["Maker@Contoso.test"], tenants=[TENANT.upper()],
        env={"ESS_UPGRADE_ALLOWED_ACCOUNTS": "maker@contoso.test, second@contoso.test"},
    )
    assert settings.allowed_accounts == ("maker@contoso.test", "second@contoso.test")
    assert settings.allowed_tenants == (TENANT,)


@pytest.mark.parametrize(("public_url", "env", "code"), [
    (None, {}, "public_url_required"),
    ("http://example.test", {}, "invalid_public_url"),
    ("https://example.test/mcp", {}, "invalid_public_url"),
    ("https://user@example.test", {}, "invalid_public_url"),
    ("https://example.test?x=1", {}, "invalid_public_url"),
    ("https://example.test", {"ESS_UPGRADE_TOOL_BUDGET": "600"}, "invalid_setting"),
    ("https://example.test", {"ESS_UPGRADE_ALLOWED_ACCOUNTS": "maker"}, "invalid_setting"),
    ("https://example.test", {"ESS_UPGRADE_ALLOWED_TENANTS": "contoso"}, "invalid_setting"),
])
def test_settings_reject_unsafe_values(public_url, env, code):
    with pytest.raises(UpgradeError) as raised:
        resolve(public_url=public_url, env=env)
    assert raised.value.code == code


# ----- time budget ------------------------------------------------------------------


def _runner(budget: float = 0.2) -> BudgetedRunner:
    return BudgetedRunner(threading.Lock(), budget=budget)


def test_a_slow_apply_runs_once_and_blocks_check_until_it_ends():
    async def scenario():
        runner, release, calls = _runner(), threading.Event(), []

        def apply():
            calls.append("apply")
            release.wait(5)
            return {"status": "applied"}

        args = {"reviewId": "r", "confirmed": True}
        first = await runner.call("apply", args, apply, kind="apply", owner="a")
        again = await runner.call("apply", args, apply, kind="apply", owner="a")
        check = await runner.call("check", {}, lambda: {"status": "applied"}, kind="settle", owner="a")
        release.set()
        await asyncio.to_thread(runner.wait_for_applies, 5)
        later = await runner.call("apply", args, apply, kind="apply", owner="a")
        return first, again, check, later, calls

    first, again, check, later, calls = asyncio.run(scenario())
    assert (first["status"], again["status"], check["status"]) == ("apply_pending", "apply_pending", "apply_in_progress")
    assert later == {"status": "applied"}
    assert calls == ["apply"]


def test_a_slow_read_is_collected_by_repeating_the_call():
    async def scenario():
        runner, release, calls = _runner(), threading.Event(), []

        def read():
            calls.append("read")
            release.wait(5)
            return {"environments": []}

        first = await runner.call("list", {}, read, owner="a")
        release.set()
        await asyncio.sleep(0.05)
        return first, await runner.call("list", {}, read, owner="a"), calls

    first, second, calls = asyncio.run(scenario())
    assert first["status"] == "still_working" and first["pending"] is True
    assert second == {"environments": []}
    assert calls == ["read"]


def test_one_connection_never_collects_or_waits_for_another_connections_work():
    async def scenario():
        runner, loop = _runner(budget=1.0), asyncio.get_running_loop()
        read_done, apply_done = threading.Event(), threading.Event()

        def slow(done, name):
            def run():
                done.wait(5)
                return {"owner": name}
            return run

        mine = await runner.call("list", {}, slow(read_done, "a"), owner="a")
        loop.call_later(0.05, read_done.set)
        theirs = await runner.call("list", {}, lambda: {"owner": "b"}, owner="b")
        collected = await runner.call("list", {}, lambda: {"owner": "late"}, owner="a")

        apply = await runner.call("apply", {"reviewId": "r"}, slow(apply_done, "a"), kind="apply", owner="a")
        own_check = await runner.call("check", {}, lambda: {"status": "nothing_pending"}, kind="settle", owner="a")
        loop.call_later(0.05, apply_done.set)
        other_check = await runner.call("check", {}, lambda: {"status": "nothing_pending"}, kind="settle", owner="b")
        await asyncio.to_thread(runner.wait_for_applies, 5)
        return mine, theirs, collected, apply, own_check, other_check

    mine, theirs, collected, apply, own_check, other_check = asyncio.run(scenario())
    assert mine["status"] == "still_working"
    assert theirs == {"owner": "b"}
    assert collected == {"owner": "a"}
    assert (apply["status"], own_check["status"]) == ("apply_pending", "apply_in_progress")
    assert other_check == {"status": "nothing_pending"}


def test_a_call_that_never_got_the_lock_never_runs_later_but_sign_in_needs_no_lock():
    async def scenario():
        lock, calls = threading.Lock(), []
        runner = BudgetedRunner(lock, budget=0.1)
        lock.acquire()
        try:
            with pytest.raises(UpgradeError) as raised:
                await runner.call("select", {"agentId": "a"}, lambda: calls.append("ran") or {}, owner="a")
            signed = await runner.call("connect", {}, lambda: {"status": "sign_in_pending"}, kind="signin", owner="a")
        finally:
            lock.release()
        await asyncio.sleep(0.2)
        return raised.value.code, calls, signed

    code, calls, signed = asyncio.run(scenario())
    assert (code, calls, signed) == ("operation_in_progress", [], {"status": "sign_in_pending"})


# ----- per-connection device sign-in -------------------------------------------------


def _token(tenant: str) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"tid": tenant}).encode()).rstrip(b"=").decode()
    return f"e30.{claims}.signature"


class FakeDeviceApp:
    """MSAL's device flow: a code at once, then a token when the maker finishes (release)."""

    def __init__(self, *, account: str = MAKER, tenant: str = TENANT, error: str | None = None,
                 refuse: bool = False, error_codes: list[int] | None = None) -> None:
        self.account, self.tenant, self.error, self.refuse = account, tenant, error, refuse
        self.error_codes = error_codes
        self.release = threading.Event()
        self.flows: list[dict[str, Any]] = []
        self.accounts: list[dict[str, Any]] = []

    def initiate_device_flow(self, scopes: list[str]) -> dict[str, Any]:
        if self.refuse:
            return {"error": "unauthorized_client", "error_description": "secret detail"}
        flow = {"user_code": f"CODE-{len(self.flows) + 1:04d}", "verification_uri": "https://microsoft.com/devicelogin",
                "expires_at": time.time() + 900, "scopes": scopes}
        self.flows.append(flow)
        return flow

    def acquire_token_by_device_flow(self, flow: dict[str, Any]) -> dict[str, Any]:
        while not self.release.wait(0.01):
            if flow["expires_at"] < time.time():
                return {"error": "expired_token"}
        if self.error:
            return {"error": self.error, **({"error_codes": self.error_codes} if self.error_codes else {})}
        self.accounts = [{"home_account_id": "home-1", "local_account_id": "oid-1", "realm": self.tenant,
                          "username": self.account}]
        return {"access_token": _token(self.tenant), "id_token_claims": {"oid": "oid-1"}}

    def get_accounts(self) -> list[dict[str, Any]]:
        return list(self.accounts)


class SilentAuth:
    """The connection's token cache, after a sign-in: refreshes the saved identity without prompting."""

    storage = STORAGE_CONNECTION

    def acquire(self, ring: str, **kwargs: Any) -> Identity:
        return Identity("refreshed-token", kwargs["tenant_id"], kwargs["account_id"], kwargs["account_hint"])


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def make_registry(tmp_path: Path, app: FakeDeviceApp, **options: Any) -> tuple[ConnectionRegistry, list[str], list[str]]:
    logs: list[str] = []
    ended: list[str] = []
    registry = ConnectionRegistry(
        tmp_path, log=logs.append, sign_in_wait=options.pop("sign_in_wait", 0.02),
        app_factory=lambda _tenant, _cache: app,
        manager_factory=lambda root, _auth, state: ConnectionManager(root, auth=SilentAuth(), state=state),
        on_end=ended.append, **options,
    )
    return registry, logs, ended


def sign_in(registry: ConnectionRegistry, connection: Any, app: FakeDeviceApp, **arguments: Any) -> dict[str, Any]:
    pending = registry.connect(connection, **arguments)
    assert pending["status"] == "sign_in_pending"
    app.release.set()
    assert connection.sign_in.done.wait(5)
    return registry.connect(connection, **arguments)


def test_a_device_sign_in_shows_its_code_at_once_and_finishes_on_a_later_call(tmp_path):
    app = FakeDeviceApp()
    registry, logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")

    first = registry.connect(connection)
    again = registry.connect(connection)
    waiting = registry.status(connection)
    app.release.set()
    assert connection.sign_in.done.wait(5)
    done = registry.connect(connection)

    assert first["pending"] is True and first["userCode"] == "CODE-0001"
    assert first["verificationUri"] == "https://microsoft.com/devicelogin" and "CODE-0001" in first["message"]
    assert again["userCode"] == "CODE-0001" and len(app.flows) == 1
    assert waiting["signIn"]["status"] == "pending" and waiting["status"] == "not_connected"
    assert done["status"] == "signed_in" and done["identity"]["account"] == MAKER
    assert (done["mode"], done["credentialStorage"]) == ("remote", STORAGE_CONNECTION)
    assert "signIn" not in registry.status(connection)
    assert registry.connect(connection)["status"] == "signed_in" and len(app.flows) == 1
    log = "\n".join(logs)
    assert "session  opened  c:" in log and "signin   pending" in log and f"signin   {MAKER} (tenant 11111111" in log
    assert "CODE-0001" not in log and "session-a" not in log


def test_connections_never_share_a_sign_in_or_a_selection(tmp_path):
    app = FakeDeviceApp()
    registry, _logs, _ended = make_registry(tmp_path, app)
    first = registry.get("session-a")
    sign_in(registry, first, app)

    second = registry.get("session-b")

    assert registry.status(second)["status"] == "not_connected"
    assert registry.connect(second)["status"] == "sign_in_pending"
    assert registry.status(first)["identity"]["account"] == MAKER
    assert registry.get("session-a") is first and connection_key("session-a") == first.key


@pytest.mark.parametrize(("app", "arguments", "code"), [
    (FakeDeviceApp(error="authorization_declined"), {}, "sign_in_required"),
    (FakeDeviceApp(error="expired_token"), {}, "sign_in_required"),
    (FakeDeviceApp(), {"tenant_id": OTHER_TENANT}, "identity_mismatch"),
    (FakeDeviceApp(), {"account": "someone@contoso.test"}, "identity_mismatch"),
    (FakeDeviceApp(account="stranger@fabrikam.test"), {}, "account_not_allowed"),
])
def test_an_unfinished_or_unexpected_sign_in_is_discarded(tmp_path, app, arguments, code):
    registry, logs, _ended = make_registry(tmp_path, app, allowed_accounts=(MAKER, "someone@contoso.test"))
    connection = registry.get("session-a")

    with pytest.raises(UpgradeError) as raised:
        sign_in(registry, connection, app, **arguments)

    assert raised.value.code == code
    assert registry.status(connection)["status"] == "not_connected"
    assert connection.sign_in is None
    assert registry.connect(connection, **arguments)["userCode"] == "CODE-0002"
    assert "signin   " in "\n".join(logs)


def test_a_new_sign_in_or_a_closed_connection_cancels_the_waiting_code(tmp_path):
    app = FakeDeviceApp()
    registry, logs, ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")

    registry.connect(connection)
    registry.connect(connection, ring="preprod")
    registry.end("session-a", "closed by the app")

    assert [flow["expires_at"] for flow in app.flows] == [0, 0]
    assert ended == [connection.key]
    assert connection.sign_in is None
    assert "session  ended (closed by the app)" in "\n".join(logs)
    assert registry.get("session-a") is not connection


def test_switching_account_starts_a_new_sign_in_and_keeps_the_old_one_until_it_finishes(tmp_path):
    app = FakeDeviceApp()
    registry, _logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")
    sign_in(registry, connection, app)
    app.release.clear()

    switching = registry.connect(connection, switch_account=True)

    assert switching["userCode"] == "CODE-0002"
    assert registry.status(connection)["identity"]["account"] == MAKER


def test_device_code_refusal_names_the_reason_without_details(tmp_path):
    registry, logs, _ended = make_registry(tmp_path, FakeDeviceApp(refuse=True))
    with pytest.raises(UpgradeError) as raised:
        registry.connect(registry.get("session-a"))
    assert raised.value.code == "device_code_unavailable"
    assert raised.value.details == {"error": "unauthorized_client"}
    assert "secret detail" not in raised.value.message + "\n".join(logs)


@pytest.mark.parametrize("error", ["invalid_client", "unauthorized_client"])
def test_an_app_refused_after_sign_in_ends_the_new_code_loop(tmp_path, error):
    # Entra issues the code and the maker finishes in the browser, but the token request is refused for the app
    # (AADSTS7000218: public client flows aren't allowed). A new code can't succeed, so none is offered.
    app = FakeDeviceApp(error=error, error_codes=[7000218, 9999])
    registry, logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")

    with pytest.raises(UpgradeError) as raised:
        sign_in(registry, connection, app)

    assert raised.value.code == "device_code_unavailable"
    assert raised.value.details == {"error": error, "aadsts": "AADSTS7000218"}
    assert "AADSTS7000218" in raised.value.message and "connect_upgrade_account" not in raised.value.message
    assert f"signin   not completed ({error} AADSTS7000218)" in "\n".join(logs)
    assert connection.sign_in is None


def test_sign_ins_are_capped_across_the_server(tmp_path, monkeypatch):
    app = FakeDeviceApp()
    registry, _logs, _ended = make_registry(tmp_path, app)
    remaining = remote_connections.DEVICE_STARTS_PER_MINUTE - remote_connections.MAX_DEVICE_SIGN_INS
    for index in range(remote_connections.MAX_DEVICE_SIGN_INS):
        registry.connect(registry.get(f"session-{index}"))
    with pytest.raises(UpgradeError) as raised:
        registry.connect(registry.get("one-too-many"))
    assert raised.value.code == "rate_limited"

    monkeypatch.setattr(remote_connections, "MAX_DEVICE_SIGN_INS", 100)
    for index in range(remaining):
        registry.connect(registry.get(f"later-{index}"))
    with pytest.raises(UpgradeError) as raised:
        registry.connect(registry.get("too-soon"))
    assert raised.value.code == "rate_limited"
    for flow in app.flows:
        flow["expires_at"] = 0


def test_idle_and_long_lived_connections_end_and_forget_their_sign_in(tmp_path):
    app = FakeDeviceApp()
    clock = Clock()
    registry, logs, ended = make_registry(tmp_path, app, clock=clock)
    idle = registry.get("idle")
    busy = registry.get("busy")
    sign_in(registry, busy, app)

    clock.now += remote_connections.IDLE_SECONDS - 1
    registry.touch("busy")
    clock.now += 2
    registry.prune()
    assert ended == [idle.key] and registry.open_count == 1

    for _ in range(remote_connections.MAX_AGE_SECONDS // remote_connections.IDLE_SECONDS + 1):
        clock.now += remote_connections.IDLE_SECONDS - 1
        registry.touch("busy")
    registry.prune()
    assert ended == [idle.key, busy.key]
    assert registry.status(registry.get("busy"))["status"] == "not_connected"
    log = "\n".join(logs)
    assert "session  ended (idle)" in log and "session  ended (8-hour limit)" in log


# ----- remote tool surface ----------------------------------------------------------


def test_a_remote_tool_without_an_mcp_session_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_service_instance", object())
    monkeypatch.setattr(server, "_remote", BudgetedRunner(server._operation_lock, budget=5))
    monkeypatch.setattr(server, "_connections", make_registry(tmp_path, FakeDeviceApp())[0])

    result = asyncio.run(server.connect_upgrade_account())

    assert result.isError and result.structuredContent["error"]["code"] == "session_required"


def test_remote_and_local_servers_expose_the_same_tools():
    def describe(tools):
        return {tool.name: (tool.inputSchema, tool.annotations, tool.meta) for tool in tools}

    remote = server.create_server(instructions_addendum=" Remote.")
    assert describe(asyncio.run(remote.list_tools())) == describe(asyncio.run(server.mcp.list_tools()))
    assert remote.instructions.endswith(" Remote.")