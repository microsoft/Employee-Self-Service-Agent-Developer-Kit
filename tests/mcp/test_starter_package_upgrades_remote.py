# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve-mode building blocks: settings, time budget and per-connection browser sign-in."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import msal
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_modules import load_starter_package_upgrades_modules  # noqa: E402

server = load_starter_package_upgrades_modules()["server"]
from starter_package_upgrades.authentication import STORAGE_CONNECTION, Identity, scopes_for  # noqa: E402
from starter_package_upgrades.client import CLIENT_ID  # noqa: E402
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
    assert settings.resource_url == "https://fuzzy-space-8765.app.github.dev/starter-package-upgrades/mcp"
    assert settings.allowed_hosts == ("fuzzy-space-8765.app.github.dev", "127.0.0.1:8765", "localhost:8765")
    assert settings.host == "127.0.0.1" and settings.sign_in_port == 8766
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
    ("https://example.test", {"ESS_UPGRADE_SIGN_IN_PORT": "8765"}, "invalid_port"),
    ("https://example.test", {"ESS_UPGRADE_SIGN_IN_PORT": "80"}, "invalid_port"),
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


def test_a_call_that_never_got_the_lock_never_runs_later_but_sign_in_and_suggestions_need_no_lock():
    async def scenario():
        lock, calls = threading.Lock(), []
        runner = BudgetedRunner(lock, budget=0.1)
        lock.acquire()
        try:
            with pytest.raises(UpgradeError) as raised:
                await runner.call("select", {"agentId": "a"}, lambda: calls.append("ran") or {}, owner="a")
            signed = await runner.call("connect", {}, lambda: {"status": "sign_in_pending"}, kind="signin", owner="a")
            drafted = await runner.call("suggest", {}, lambda: {"mergedContent": "Merged"}, kind="suggest", owner="a")
        finally:
            lock.release()
        await asyncio.sleep(0.2)
        return raised.value.code, calls, signed, drafted

    code, calls, signed, drafted = asyncio.run(scenario())
    assert (code, calls, signed) == ("operation_in_progress", [], {"status": "sign_in_pending"})
    assert drafted == {"mergedContent": "Merged"}


# ----- per-connection browser sign-in ------------------------------------------------


def _token(tenant: str) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"tid": tenant}).encode()).rstrip(b"=").decode()
    return f"e30.{claims}.signature"


def _b64(data: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


class FakeBrowserApp:
    """MSAL's auth-code flow: a link at once, then a token when the browser hands the code back.

    Like MSAL, the cached account's realm is the authority path, not the tenant.
    """

    def __init__(self, *, account: str = MAKER, tenant: str = TENANT, error: str | None = None,
                 error_codes: list[int] | None = None) -> None:
        self.account, self.tenant, self.error, self.error_codes = account, tenant, error, error_codes
        self.flows: list[dict[str, Any]] = []
        self.redeemed: list[dict[str, str]] = []
        self.accounts: list[dict[str, Any]] = []

    def initiate_auth_code_flow(self, scopes: list[str], redirect_uri: str | None = None, **options: Any):
        state = f"state-{len(self.flows) + 1:04d}"
        flow = {"state": state, "auth_uri": f"https://login.microsoftonline.com/organizations/authorize?state={state}",
                "redirect_uri": redirect_uri, "scopes": scopes, "code_verifier": "private-verifier", **options}
        self.flows.append(flow)
        return flow

    def acquire_token_by_auth_code_flow(self, flow: dict[str, Any], response: dict[str, str]) -> dict[str, Any]:
        if response.get("state") != flow["state"]:
            raise ValueError("state mismatch")
        self.redeemed.append(dict(response))
        if "error" in response:
            return dict(response)
        if self.error:
            return {"error": self.error, **({"error_codes": self.error_codes} if self.error_codes else {})}
        self.accounts = [{"home_account_id": f"oid-1.{self.tenant}", "local_account_id": "oid-1",
                          "realm": "organizations", "username": self.account}]
        return {"access_token": _token(self.tenant), "client_info": _b64({"uid": "oid-1", "utid": self.tenant}),
                "id_token_claims": {"oid": "oid-1"}}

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


def make_registry(tmp_path: Path, app: FakeBrowserApp, **options: Any) -> tuple[ConnectionRegistry, list[str], list[str]]:
    logs: list[str] = []
    ended: list[str] = []
    registry = ConnectionRegistry(
        tmp_path, log=logs.append, sign_in_wait=options.pop("sign_in_wait", 0.02), codespace_name="fuzzy-space",
        app_factory=lambda _tenant, _cache: app,
        manager_factory=lambda root, _auth, state: ConnectionManager(root, auth=SilentAuth(), state=state),
        on_end=ended.append, **options,
    )
    return registry, logs, ended


def returned(app: FakeBrowserApp, **response: str) -> dict[str, str]:
    """What Microsoft's page posts to the sign-in port for the latest link."""
    return {"state": app.flows[-1]["state"], **(response or {"code": "private-code"})}


def sign_in(registry: ConnectionRegistry, connection: Any, app: FakeBrowserApp, **arguments: Any) -> dict[str, Any]:
    pending = registry.connect(connection, **arguments)
    assert pending["status"] == "sign_in_pending"
    assert registry.complete(returned(app)) in ("finished", "failed")
    return registry.connect(connection, **arguments)


def test_a_browser_sign_in_finishes_in_the_callback_before_the_status_read(tmp_path):
    app = FakeBrowserApp()
    registry, logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")

    first = registry.connect(connection)
    again = registry.connect(connection)
    waiting = registry.status(connection)
    assert connection.manager().status()["status"] == "not_connected"
    outcome = registry.complete(returned(app))
    assert connection.manager().status()["status"] == "signed_in"
    done = registry.status(connection)

    link = app.flows[0]["auth_uri"]
    assert first["pending"] is True and first["signInUrl"] == link and first["signInPort"] == 8766
    assert link in first["message"] and "http://localhost:8766" in first["message"]
    assert "gh codespace ports forward 8766:8766 -c fuzzy-space" in first["message"]
    assert "hasn't handed the sign-in back" not in first["message"]
    assert (app.flows[0]["redirect_uri"], app.flows[0]["response_mode"]) == ("http://localhost:8766", "form_post")
    assert app.flows[0]["prompt"] == "select_account" and "login_hint" not in app.flows[0]
    assert again["signInUrl"] == link and "hasn't handed the sign-in back" in again["message"] and len(app.flows) == 1
    assert waiting["signIn"]["status"] == "pending" and waiting["status"] == "not_connected"
    assert waiting["signIn"]["message"] == again["message"]
    assert outcome == "finished" and app.redeemed == [{"state": "state-0001", "code": "private-code"}]
    assert done["status"] == "signed_in" and done["identity"]["account"] == MAKER
    assert (done["mode"], done["credentialStorage"]) == ("remote", STORAGE_CONNECTION)
    assert "signIn" not in registry.status(connection)
    assert registry.connect(connection)["status"] == "signed_in" and len(app.flows) == 1
    log = "\n".join(logs)
    assert "session  opened  c:" in log and "signin   pending" in log and "signin   returned from the browser" in log
    assert f"signin   {MAKER} (tenant 11111111" in log
    assert [secret for secret in ("state-0001", "private-code", link, "session-a") if secret in log] == []


def test_a_server_on_this_computer_asks_for_the_link_on_the_same_computer(tmp_path):
    app = FakeBrowserApp()
    registry, _logs, _ended = make_registry(tmp_path, app, in_codespace=False)
    connection = registry.get("session-a")

    first = registry.connect(connection)
    again = registry.connect(connection)

    assert "Open it on the computer that runs the server" in first["message"]
    assert "http://localhost:8766 there" in first["message"]
    assert "codespace" not in first["message"] and "codespace" not in again["message"]
    assert "it isn't on the computer that runs the server: open the link there" in again["message"]


def test_connections_never_share_a_sign_in_or_a_selection(tmp_path):
    app = FakeBrowserApp()
    registry, _logs, _ended = make_registry(tmp_path, app)
    first = registry.get("session-a")
    sign_in(registry, first, app)

    second = registry.get("session-b")

    assert registry.status(second)["status"] == "not_connected"
    assert registry.connect(second)["status"] == "sign_in_pending"
    assert registry.status(first)["identity"]["account"] == MAKER
    assert registry.get("session-a") is first and connection_key("session-a") == first.key


def test_the_sign_in_port_accepts_each_link_once_and_only_while_it_waits(tmp_path):
    app = FakeBrowserApp()
    registry, logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")
    registry.connect(connection, account=MAKER)

    unknown = [registry.complete(response) for response in (
        {"code": "c", "state": "state-9999"}, {"code": "c"}, {"code": "c", "state": ""},
    )]
    first = registry.complete(returned(app))
    replayed = registry.complete(returned(app))

    assert unknown == ["unknown"] * 3
    assert (first, replayed) == ("finished", "unknown") and len(app.redeemed) == 1
    assert app.flows[0]["login_hint"] == MAKER and app.flows[0]["prompt"] == "select_account"
    assert registry.connect(connection, account=MAKER)["status"] == "signed_in"
    assert "\n".join(logs).count("signin   refused a response no sign-in is waiting for") == 4


@pytest.mark.parametrize(("app", "arguments", "code"), [
    (FakeBrowserApp(error="invalid_grant", error_codes=[70008]), {}, "sign_in_required"),
    (FakeBrowserApp(), {"tenant_id": OTHER_TENANT}, "identity_mismatch"),
    (FakeBrowserApp(), {"account": "someone@contoso.test"}, "identity_mismatch"),
    (FakeBrowserApp(account="stranger@fabrikam.test"), {}, "account_not_allowed"),
])
def test_an_unfinished_or_unexpected_sign_in_is_discarded(tmp_path, app, arguments, code):
    registry, logs, _ended = make_registry(tmp_path, app, allowed_accounts=(MAKER, "someone@contoso.test"))
    connection = registry.get("session-a")

    with pytest.raises(UpgradeError) as raised:
        sign_in(registry, connection, app, **arguments)

    assert raised.value.code == code
    assert registry.status(connection)["status"] == "not_connected"
    assert connection.sign_in is None
    assert registry.connect(connection, **arguments)["signInUrl"].endswith("state=state-0002")
    assert "signin   " in "\n".join(logs)


class FakeEntra:
    """Microsoft's sign-in endpoints, offline, for the real MSAL library. Sign-ins land in TENANT."""

    def __init__(self) -> None:
        self.nonce: str | None = None
        self.token_requests: list[tuple[str, str]] = []

    @staticmethod
    def _reply(body: dict[str, Any]) -> Any:
        return SimpleNamespace(status_code=200, text=json.dumps(body), headers={}, raise_for_status=lambda: None)

    def get(self, url: str, **_kwargs: Any) -> Any:
        base = "https://login.microsoftonline.com/" + urlsplit(url).path.split("/")[1]
        return self._reply({"authorization_endpoint": f"{base}/oauth2/v2.0/authorize",
                            "token_endpoint": f"{base}/oauth2/v2.0/token",
                            "issuer": "https://login.microsoftonline.com/{tenantid}/v2.0"})

    def post(self, url: str, data: dict[str, str] | None = None, **_kwargs: Any) -> Any:
        authority = urlsplit(url).path.split("/")[1]
        self.token_requests.append((authority, (data or {}).get("grant_type", "")))
        claims = {"aud": CLIENT_ID, "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "tid": TENANT,
                  "oid": "oid-1", "sub": "sub-1", "preferred_username": MAKER, "nonce": self.nonce,
                  "iat": 0, "exp": 4_102_444_800}
        return self._reply({"token_type": "Bearer", "scope": " ".join(scopes_for("prod")), "expires_in": 3600,
                            "access_token": _token(TENANT), "refresh_token": "private-refresh",
                            "id_token": f"e30.{_b64(claims)}.signature",
                            "client_info": _b64({"uid": "oid-1", "utid": TENANT})})

    def close(self) -> None:
        pass


def test_a_real_msal_sign_in_through_organizations_connects_and_then_refreshes_silently(tmp_path, monkeypatch):
    entra = FakeEntra()
    real = msal.application.PublicClientApplication
    monkeypatch.setattr(msal, "PublicClientApplication", lambda *args, **kwargs: real(*args, http_client=entra, **kwargs))
    registry = ConnectionRegistry(tmp_path, sign_in_wait=0.02, codespace_name="fuzzy-space")
    connection = registry.get("session-a")

    link = parse_qs(urlsplit(registry.connect(connection)["signInUrl"]).query)
    entra.nonce = link["nonce"][0]
    outcome = registry.complete({"state": link["state"][0], "code": "private-code"})
    done = registry.connect(connection)

    assert outcome == "finished"
    assert [account["realm"] for account in connection.cache.find(msal.TokenCache.CredentialType.ACCOUNT)] == [
        "organizations"]
    assert done["status"] == "signed_in" and done["identity"] == {
        "tenantId": TENANT, "accountId": f"oid-1.{TENANT}", "account": MAKER}
    assert connection.manager().signed_in_as(ring="prod", tenant_id=TENANT, account=MAKER)
    assert entra.token_requests == [("organizations", "authorization_code"), (TENANT, "refresh_token")]


def test_an_error_the_browser_hands_back_names_microsofts_number_without_its_text(tmp_path):
    app = FakeBrowserApp()
    registry, logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")
    registry.connect(connection)

    outcome = registry.complete(returned(
        app, error="access_denied", error_description="AADSTS65004: User declined to consent. Trace ID: private-trace",
    ))
    with pytest.raises(UpgradeError) as raised:
        registry.connect(connection)

    assert outcome == "failed"
    assert raised.value.code == "sign_in_required" and "cancelled" in raised.value.message
    assert raised.value.details == {"error": "access_denied", "aadsts": "AADSTS65004"}
    log = "\n".join(logs)
    assert "signin   not completed (access_denied AADSTS65004)" in log
    assert "private-trace" not in raised.value.message + log


def test_an_expired_link_is_refused_and_the_next_call_starts_over(tmp_path):
    app = FakeBrowserApp()
    clock = Clock()
    registry, logs, _ended = make_registry(tmp_path, app, clock=clock)
    late, silent = registry.get("late"), registry.get("silent")
    registry.connect(late)
    late_state = app.flows[-1]["state"]
    registry.connect(silent)

    clock.now += remote_connections.SIGN_IN_SECONDS
    outcome = registry.complete({"code": "c", "state": late_state})
    errors = []
    for connection in (late, silent):
        with pytest.raises(UpgradeError) as raised:
            registry.connect(connection)
        errors.append((raised.value.code, "expired" in raised.value.message, connection.sign_in))

    assert outcome == "expired" and app.redeemed == []
    assert errors == [("sign_in_required", True, None)] * 2
    assert registry.connect(late)["signInUrl"].endswith("state=state-0003")
    assert "\n".join(logs).count("signin   link expired") == 3


def test_a_new_sign_in_or_a_closed_connection_cancels_the_waiting_link(tmp_path):
    app = FakeBrowserApp()
    registry, logs, ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")

    registry.connect(connection)
    registry.connect(connection, ring="preprod")
    registry.end("session-a", "closed by the app")

    assert [registry.complete({"code": "c", "state": flow["state"]}) for flow in app.flows] == ["unknown"] * 2
    assert app.redeemed == [] and ended == [connection.key]
    assert connection.sign_in is None
    assert "session  ended (closed by the app)" in "\n".join(logs)
    assert registry.get("session-a") is not connection


def test_switching_account_starts_a_new_sign_in_and_keeps_the_old_one_until_it_finishes(tmp_path):
    app = FakeBrowserApp()
    registry, _logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")
    sign_in(registry, connection, app)

    switching = registry.connect(connection, switch_account=True)

    assert switching["signInUrl"].endswith("state=state-0002")
    assert registry.status(connection)["identity"]["account"] == MAKER


def test_status_reports_failed_switch_without_replacing_the_previous_target(tmp_path):
    app = FakeBrowserApp()
    registry, _logs, _ended = make_registry(tmp_path, app, allowed_accounts=(MAKER,), allowed_tenants=(TENANT,))
    connection = registry.get("session-a")
    sign_in(registry, connection, app)
    state = connection.state.load()
    connection.state.save({**state, "environment": {"id": "env"}, "agent": {"id": "agent"}}, state)
    previous, cache = connection.state.load(), connection.cache

    registry.connect(connection, switch_account=True)
    app.tenant = OTHER_TENANT
    assert registry.complete(returned(app)) == "failed"
    with pytest.raises(UpgradeError) as raised:
        registry.status(connection)
    assert raised.value.code == "account_not_allowed"
    assert connection.state.load() == previous and connection.cache is cache

    app.tenant = TENANT
    registry.connect(connection, switch_account=True)
    assert registry.complete(returned(app)) == "finished"
    assert registry.status(connection)["status"] == "signed_in"
    assert connection.cache is not cache and connection.state.load()["connectionId"] != previous["connectionId"]


@pytest.mark.parametrize("cancel", ["close", "replace", "expire"])
def test_browser_response_cannot_adopt_an_account_after_link_invalidation(tmp_path, monkeypatch, cancel):
    app, clock = FakeBrowserApp(), Clock()
    registry, _logs, _ended = make_registry(tmp_path, app, clock=clock)
    connection = registry.get("session-a")
    registry.connect(connection)
    redeem = app.acquire_token_by_auth_code_flow

    def invalidate_during_redemption(flow, response):
        if cancel == "close":
            registry.end("session-a")
        elif cancel == "replace":
            registry.connect(connection, account="another@contoso.test")
        else:
            clock.now += remote_connections.SIGN_IN_SECONDS
        return redeem(flow, response)

    monkeypatch.setattr(app, "acquire_token_by_auth_code_flow", invalidate_during_redemption)
    assert registry.complete(returned(app)) == ("expired" if cancel == "expire" else "unknown")
    assert connection.manager().status()["identity"] is None
    if cancel == "replace":
        assert registry.status(connection)["signIn"]["signInUrl"] == app.flows[-1]["auth_uri"]


@pytest.mark.parametrize("error", ["invalid_client", "unauthorized_client"])
def test_an_app_refused_after_sign_in_ends_the_new_link_loop(tmp_path, error):
    # The maker signs in, but Microsoft won't issue the app a token. A new link can't succeed, so none is offered.
    app = FakeBrowserApp(error=error, error_codes=[7000218, 9999])
    registry, logs, _ended = make_registry(tmp_path, app)
    connection = registry.get("session-a")

    with pytest.raises(UpgradeError) as raised:
        sign_in(registry, connection, app)

    assert raised.value.code == "sign_in_unavailable"
    assert raised.value.details == {"error": error, "aadsts": "AADSTS7000218"}
    assert "AADSTS7000218" in raised.value.message and "connect_upgrade_account" not in raised.value.message
    assert f"signin   not completed ({error} AADSTS7000218)" in "\n".join(logs)
    assert connection.sign_in is None


def test_sign_ins_are_capped_across_the_server(tmp_path, monkeypatch):
    app = FakeBrowserApp()
    registry, _logs, _ended = make_registry(tmp_path, app)
    remaining = remote_connections.SIGN_IN_STARTS_PER_MINUTE - remote_connections.MAX_WAITING_SIGN_INS
    for index in range(remote_connections.MAX_WAITING_SIGN_INS):
        registry.connect(registry.get(f"session-{index}"))
    with pytest.raises(UpgradeError) as raised:
        registry.connect(registry.get("one-too-many"))
    assert raised.value.code == "rate_limited"

    monkeypatch.setattr(remote_connections, "MAX_WAITING_SIGN_INS", 100)
    for index in range(remaining):
        registry.connect(registry.get(f"later-{index}"))
    with pytest.raises(UpgradeError) as raised:
        registry.connect(registry.get("too-soon"))
    assert raised.value.code == "rate_limited"


def test_idle_and_long_lived_connections_end_and_forget_their_sign_in(tmp_path):
    app = FakeBrowserApp()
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
    monkeypatch.setattr(server, "_connections", make_registry(tmp_path, FakeBrowserApp())[0])

    remote = server.create_server(remote=True)
    result = asyncio.run(remote.call_tool("connect_upgrade_account", {}))

    assert result.isError and result.structuredContent["error"]["code"] == "session_required"


def test_remote_link_tool_cannot_fall_back_to_interactive_local_sign_in(monkeypatch):
    monkeypatch.setattr(server, "_remote", None)
    remote = server.create_server(remote=True)
    result = asyncio.run(remote.call_tool("connect_upgrade_account", {}))
    assert result.isError and result.structuredContent["error"]["code"] == "session_required"


def test_apply_enabled_remote_server_still_requires_target_selection_and_confirmation():
    remote = server.create_server(remote=True, apply_available=True)
    tools = {tool.name: tool for tool in asyncio.run(remote.list_tools())}
    assert not tools["list_upgrade_agents"].inputSchema["properties"]
    assert not tools["open_starter_package_upgrade"].inputSchema["properties"]
    assert not tools["review_starter_package_upgrade"].annotations.readOnlyHint
    apply = tools["apply_starter_package_upgrade"]
    assert not apply.annotations.readOnlyHint and apply.annotations.destructiveHint
    assert apply.inputSchema["properties"]["confirmed"]["default"] is False