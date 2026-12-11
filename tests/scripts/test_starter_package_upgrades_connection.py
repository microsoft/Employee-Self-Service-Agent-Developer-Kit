# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Offline tests of plugin-owned identity, discovery, and explicit selection."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from starter_package_upgrades import authentication, connection
from starter_package_upgrades.authentication import Authenticator, Identity
from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.paths import data_root, using_data_root

TENANT = "11111111-1111-4111-8111-111111111111"
ENV = "22222222-2222-4222-8222-222222222222"
AGENT = "33333333-3333-4333-8333-333333333333"
OTHER = "44444444-4444-4444-8444-444444444444"
IDENTITY = Identity("private-token", TENANT, "home-account", "maker@example.test")


class FakeAuth:
    def __init__(self):
        self.identity = IDENTITY
        self.calls = []

    def acquire(self, ring, **kwargs):
        self.calls.append((ring, kwargs))
        return self.identity


class FakeAPI:
    def __init__(self):
        self.host = "https://environment.example.test"
        self.cards = [{"botId": AGENT, "fullBotName": "ESS", "realm": 0},
                      {"botId": OTHER, "fullBotName": "ESS", "realm": 1}]
        self.components = {"bot": {"cdsBotId": AGENT, "schemaName": "ess_agent"}}

    def list_minimal_bots(self):
        return copy.deepcopy(self.cards)

    def get_agent(self, agent_id):
        return copy.deepcopy(next(card for card in self.cards if card["botId"] == agent_id))

    def fetch_components(self, agent_id):
        return copy.deepcopy(self.components)


@pytest.fixture
def manager(tmp_path, monkeypatch):
    auth, api = FakeAuth(), FakeAPI()
    envs = [{"id": f"Default-{ENV}", "displayName": "Demo", "geo": "US"}]
    monkeypatch.setattr(connection, "derive_environment_host", lambda *_args: api.host)
    result = connection.ConnectionManager(
        tmp_path / "data", auth=auth, api=lambda *_args, **_kwargs: api,
        environments=lambda *_args: copy.deepcopy(envs),
    )
    result.fake_api = api
    result.fake_environments = envs
    return result


def select_target(manager):
    manager.sign_in()
    manager.list_environments()
    manager.select_environment(ENV)
    manager.list_agents()
    manager.select_agent(AGENT)


def test_discovery_never_selects_even_a_single_environment(manager):
    assert manager.status()["status"] == "not_connected"
    assert manager.auth.calls == []
    assert manager.sign_in()["status"] == "signed_in"
    with pytest.raises(UpgradeError, match="List environments"):
        manager.select_environment(ENV)
    assert manager.list_environments()["environments"][0]["id"] == ENV
    assert manager.status()["environment"] is None
    manager.select_environment(ENV)
    choices = manager.list_agents()
    assert [item["eligible"] for item in choices["agents"]] == [True, False]
    assert manager.status()["agent"] is None
    with pytest.raises(UpgradeError):
        manager.select_agent(OTHER)
    manager.select_agent(AGENT)
    assert manager.status()["agent"]["id"] == AGENT


def test_selection_survives_a_new_host_and_never_persists_tokens(manager):
    select_target(manager)
    reloaded = connection.ConnectionManager(manager.root)
    assert reloaded.status() == manager.status()
    assert b"private-token" not in manager.path.read_bytes()
    assert "private-token" not in repr(IDENTITY)
    assert "private-token" not in json.dumps(manager.status())


@pytest.mark.parametrize("change", ["identity", "realm", "component", "schema", "access"])
def test_live_target_is_revalidated_before_every_operation(manager, change):
    select_target(manager)
    if change == "identity":
        manager.auth.identity = Identity("other-token", TENANT, "different", "other@example.test")
    elif change == "realm":
        manager.fake_api.cards[0]["realm"] = "Prod"
    elif change == "component":
        manager.fake_api.components["bot"]["cdsBotId"] = OTHER
    elif change == "schema":
        manager.fake_api.components["bot"]["schemaName"] = "different_schema"
    else:
        manager.fake_environments.clear()
    with pytest.raises(UpgradeError):
        manager.connect()
    assert all(not args.get("interactive", False) for _, args in manager.auth.calls[1:])


def test_switching_away_and_back_changes_review_binding(manager):
    select_target(manager)
    first = manager.connect()[1]
    manager.select_environment(ENV)
    manager.list_agents()
    manager.select_agent(AGENT)
    second = manager.connect()[1]
    assert first["agent"] == second["agent"]
    assert first["connectionId"] != second["connectionId"]
    assert first["account"] == IDENTITY.account


def test_concurrent_selection_cannot_overwrite_the_other_host(manager):
    manager.sign_in()
    before = manager._load()
    manager.list_environments()
    with pytest.raises(UpgradeError) as raised:
        manager._save({**before, "agent": {"id": OTHER}}, before)
    assert raised.value.code == "target_changed"
    assert manager.status()["agent"] is None


def test_empty_inventory_and_discovery_failure_are_distinct(manager):
    manager.sign_in()
    manager.fake_environments.clear()
    assert manager.list_environments()["environments"] == []

    def failed(*_args):
        raise connection.UpgradeError("permission_denied", "No access.")

    manager.environments = failed
    with pytest.raises(UpgradeError, match="No access"):
        manager.list_environments()


def test_data_directory_override_is_scoped_and_installation_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("ESS_UPGRADE_DATA_DIR", str(tmp_path / "default"))
    with using_data_root(tmp_path / "cli"):
        assert data_root() == tmp_path / "cli"
    assert data_root() == tmp_path / "default"
    install = Path(connection.__file__).resolve().parents[2]
    with pytest.raises(UpgradeError):
        data_root(install / "state")


def fake_msal(monkeypatch, *, silent=True, claims=None, account_id="home-account"):
    account = {"home_account_id": account_id, "local_account_id": "oid",
               "realm": TENANT, "username": IDENTITY.account}
    result = {"access_token": "private-token", "id_token_claims": claims or {"oid": "oid"}}
    interactive_calls = []
    app = SimpleNamespace(
        get_accounts=lambda: [account],
        acquire_token_silent=lambda *_args, **_kwargs: result if silent else None,
        acquire_token_interactive=lambda **kwargs: interactive_calls.append(kwargs) or result,
    )
    monkeypatch.setattr(authentication, "build_encrypted_persistence", lambda _path: object())
    monkeypatch.setattr(authentication, "PersistedTokenCache", lambda store: store)
    monkeypatch.setattr(authentication.msal, "PublicClientApplication", lambda *_args, **_kwargs: app)
    monkeypatch.setattr(authentication, "tenant_id_from_access_token", lambda _token: TENANT)
    return interactive_calls


def test_expired_silent_auth_never_opens_the_browser(tmp_path, monkeypatch):
    calls = fake_msal(monkeypatch, silent=False)
    with pytest.raises(UpgradeError) as raised:
        Authenticator(tmp_path).acquire("prod", tenant_id=TENANT, account_id="home-account")
    assert raised.value.code == "sign_in_required"
    assert calls == []


@pytest.mark.parametrize("silent", [True, False])
def test_verified_identity_uses_the_encrypted_cache_and_explicit_browser_flow(tmp_path, monkeypatch, silent):
    calls = fake_msal(monkeypatch, silent=silent)
    identity = Authenticator(tmp_path).acquire(
        "prod", tenant_id=TENANT, account_id="home-account", interactive=True,
    )
    assert identity == IDENTITY
    assert len(calls) == (0 if silent else 1)


def test_guest_identity_selects_the_saved_tenant_not_another_cached_realm(tmp_path, monkeypatch):
    calls = fake_msal(monkeypatch)
    app = authentication.msal.PublicClientApplication()
    saved = app.get_accounts()
    app.get_accounts = lambda: [dict(saved[0], realm=OTHER), *saved]
    assert Authenticator(tmp_path).acquire("prod", tenant_id=TENANT, account_id="home-account") == IDENTITY
    assert calls == []


def test_reconnecting_clears_the_old_environment_and_agent_choices(manager):
    select_target(manager)
    assert manager.sign_in(switch_account=True)["status"] == "signed_in"
    with pytest.raises(UpgradeError):
        manager.select_agent(AGENT)
    assert manager.status()["environment"] is None


@pytest.mark.parametrize("mismatch", ["account", "tenant", "claims"])
def test_interactive_auth_rejects_an_unverified_identity(tmp_path, monkeypatch, mismatch):
    fake_msal(monkeypatch, silent=False, claims={"oid": "unknown"} if mismatch == "claims" else None)
    with pytest.raises(UpgradeError) as raised:
        Authenticator(tmp_path).acquire(
            "prod", tenant_id=OTHER if mismatch == "tenant" else TENANT,
            account_id="other-account" if mismatch == "account" else "home-account", interactive=True,
        )
    assert raised.value.code == "identity_mismatch"


def _os_store_unavailable(monkeypatch):
    def unavailable(_path):
        raise RuntimeError("OS store offline")

    monkeypatch.setattr(authentication, "build_encrypted_persistence", unavailable)
    monkeypatch.setattr(authentication, "_memory_caches", {})


def test_without_an_os_store_tokens_stay_in_process_memory_outside_codespaces(tmp_path, monkeypatch):
    fake_msal(monkeypatch)
    _os_store_unavailable(monkeypatch)
    monkeypatch.delenv("CODESPACES", raising=False)
    first, second = Authenticator(tmp_path), Authenticator(tmp_path)
    assert first.acquire("prod", tenant_id=TENANT, account_id="home-account") == IDENTITY
    assert first.storage == authentication.STORAGE_MEMORY
    assert first._token_cache()[0] is second._token_cache()[0]
    assert list(tmp_path.iterdir()) == []


def test_codespaces_without_an_os_store_uses_an_owner_only_token_file(tmp_path, monkeypatch):
    fake_msal(monkeypatch)
    _os_store_unavailable(monkeypatch)
    monkeypatch.setenv("CODESPACES", "true")
    authenticator = Authenticator(tmp_path / "data")
    assert authenticator.acquire("prod", tenant_id=TENANT, account_id="home-account") == IDENTITY
    assert authenticator.storage == authentication.STORAGE_CODESPACES_FILE
    persistence, _ = authenticator._token_cache()
    persistence.save("{}")
    token_file = tmp_path / "data" / authentication.CODESPACES_TOKEN_FILE
    assert token_file.read_text() == "{}"
    if os.name == "posix":
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
        assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700


def test_memory_only_sign_in_tells_the_maker_to_reconnect_after_restart(manager):
    manager.auth.storage = authentication.STORAGE_MEMORY
    result = manager.sign_in()
    assert result["credentialStorage"] == authentication.STORAGE_MEMORY
    assert "memory only" in result["credentialNotice"]


def test_merge_preparation_finds_dotnet_installed_without_path_changes(tmp_path, monkeypatch):
    from starter_package_upgrades import object_model_packages

    name = "dotnet.exe" if os.name == "nt" else "dotnet"
    (tmp_path / ".dotnet").mkdir()
    (tmp_path / ".dotnet" / name).write_text("")
    monkeypatch.setattr(object_model_packages.shutil, "which", lambda _name: None)
    monkeypatch.delenv("DOTNET_ROOT", raising=False)
    monkeypatch.setattr(object_model_packages.Path, "home", lambda: tmp_path)
    assert object_model_packages.dotnet_executable() == str(tmp_path / ".dotnet" / name)


def test_device_code_sign_in_prints_the_code_and_never_opens_a_browser(tmp_path, monkeypatch, capsys):
    calls = fake_msal(monkeypatch, silent=False)
    app = authentication.msal.PublicClientApplication()
    app.initiate_device_flow = lambda scopes: {"user_code": "ABC123", "message": "Go to the device page."}
    app.acquire_token_by_device_flow = lambda flow: {"access_token": "private-token", "id_token_claims": {"oid": "oid"}}
    identity = Authenticator(tmp_path).acquire(
        "prod", tenant_id=TENANT, account_id="home-account", interactive=True, flow="device-code",
    )
    assert identity == IDENTITY
    assert calls == []
    assert "Go to the device page." in capsys.readouterr().err


def test_a_connection_cache_never_prompts_and_never_writes(tmp_path, monkeypatch):
    calls = fake_msal(monkeypatch, silent=False)
    authenticator = Authenticator(tmp_path / "data", cache=authentication.msal.SerializableTokenCache())
    with pytest.raises(UpgradeError) as raised:
        authenticator.acquire("prod", tenant_id=TENANT, account_id="home-account", interactive=True)
    assert raised.value.code == "sign_in_required"
    assert authenticator.storage == authentication.STORAGE_CONNECTION
    assert calls == []
    assert list(tmp_path.iterdir()) == []


def test_checking_a_remote_sign_in_is_silent(manager):
    assert manager.signed_in_as(ring="prod") is False
    select_target(manager)
    assert manager.signed_in_as(ring="prod", tenant_id=TENANT, account="MAKER@example.test") is True
    for changed in ({"ring": "preprod"}, {"ring": "prod", "tenant_id": OTHER}, {"ring": "prod", "account": "x@example.test"}):
        assert manager.signed_in_as(**changed) is False
    manager.auth.identity = Identity("private-token", TENANT, "someone-else", "maker@example.test")
    assert manager.signed_in_as(ring="prod") is False
    assert manager.status()["agent"]["id"] == AGENT
    assert all(not args.get("interactive", False) for _, args in manager.auth.calls[1:])


def test_a_connection_held_in_memory_rejects_a_stale_save():
    state = connection.MemoryConnectionState()
    first = state.load()
    state.save({"ring": "prod"}, first)
    with pytest.raises(UpgradeError) as raised:
        state.save({"ring": "test"}, first)
    assert raised.value.code == "target_changed"
    assert state.load()["ring"] == "prod"


@pytest.fixture
def codespace(tmp_path, monkeypatch):
    from starter_package_upgrades import paths

    workspaces = tmp_path / "workspaces"
    workspaces.mkdir()
    legacy = tmp_path / "home" / paths.FOLDER_NAME
    monkeypatch.setenv("CODESPACES", "true")
    monkeypatch.delenv("ESS_UPGRADE_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "CODESPACES_WORKSPACES", workspaces)
    monkeypatch.setattr(paths, "_platform_default", lambda: legacy)
    monkeypatch.setattr(paths, "_storage_notice", None)
    return SimpleNamespace(paths=paths, target=workspaces / f".{paths.FOLDER_NAME}", legacy=legacy)


def test_codespaces_state_moves_once_out_of_the_home_folder(codespace):
    (codespace.legacy / ".local").mkdir(parents=True)
    (codespace.legacy / ".local" / "attempt.json").write_text("pending")
    assert data_root() == codespace.target.resolve()
    assert (codespace.target / ".local" / "attempt.json").read_text() == "pending"
    assert not codespace.legacy.exists()
    assert codespace.paths.storage_notice() is None


def test_codespaces_state_is_never_merged_with_older_home_state(codespace):
    codespace.legacy.mkdir(parents=True)
    (codespace.legacy / "old.json").write_text("old")
    codespace.target.mkdir()
    assert data_root() == codespace.target.resolve()
    assert not (codespace.target / "old.json").exists()
    assert (codespace.legacy / "old.json").exists()
    assert codespace.paths.storage_notice() == "legacy_state_ignored"
