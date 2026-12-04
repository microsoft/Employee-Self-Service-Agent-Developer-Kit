# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tests for identity-aware native Workday connect preflight."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


BOT_ID = "00000000-0000-4000-8000-000000000001"
ENV_ID = "00000000-0000-4000-8000-000000000002"
ENV_URL = "https://target.crm.dynamics.com"


@pytest.fixture(autouse=True)
def isolate_local_prerequisites(monkeypatch):
    # Local probes have separate coverage in test_workday_connect_prerequisites.
    import workday_connect_preflight as preflight
    from agentbuilder import derive_environment_host

    monkeypatch.setattr(preflight, "check_prerequisites", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        preflight, "derive_environment_host",
        lambda environment, ring: derive_environment_host(
            environment, ring, resolver=lambda *_args: [],
        ),
    )


def _write_foundation(
    root: Path,
    *,
    dataverse_url: str | None = None,
    schema_name: str = "gptagent_copilotforemployeeselfservicehr",
    ring: str = "prod",
) -> None:
    local = root / ".local"
    local.mkdir(parents=True, exist_ok=True)
    config = {
        "configVersion": 1,
        "setup": "complete",
        "releaseLine": "da",
        "environmentId": ENV_ID,
        "powerPlatformApiEndpoint": "https://api.powerplatform.com",
        "ring": ring,
        "activeAgent": "ess-hr",
        "agent": {
            "slug": "ess-hr",
            "botId": BOT_ID,
            "schemaName": schema_name,
            "name": "Employee Self-Service HR",
        },
        "agents": [
            {
                "slug": "ess-hr",
                "botId": BOT_ID,
                "schemaName": schema_name,
                "name": "Employee Self-Service HR",
            }
        ],
    }
    if dataverse_url:
        config["dataverseEndpoint"] = dataverse_url
    (local / "config.json").write_text(json.dumps(config), encoding="utf-8")
    setup = local / "setup"
    setup.mkdir()
    (setup / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 4,
                "agents": {
                    BOT_ID: {
                        "agent": {
                            "id": BOT_ID,
                            "workspace_slug": "ess-hr",
                        },
                        "steps": {"SETUP-07": {"state": "done"}},
                    }
                },
            }
        ),
        encoding="utf-8",
    )


def test_resolve_target_needs_no_dataverse_url_or_pac(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)
    target = preflight.resolve_target(
        tmp_path,
    )

    assert target.environment_id == ENV_ID
    assert target.agent["botId"] == BOT_ID
    assert target.foundation_ring == "prod"


def test_resolve_target_ignores_legacy_dataverse_evidence(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    inventory = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory.write_text(json.dumps({
        "environments": [{"id": ENV_ID, "url": "https://different.crm.dynamics.com"}],
    }), encoding="utf-8")

    target = preflight.resolve_target(
        tmp_path,
    )

    assert target.environment_id == ENV_ID


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("schema", "supported setup schema"),
        ("workspace", "workspace setup"),
        ("agent", "canonical workspace evidence"),
        ("environment", "different Power Platform environment IDs"),
        ("missing-environment", "exact Power Platform environment ID"),
        ("tenant", "different Microsoft Entra tenants"),
    ],
)
def test_resolve_target_preserves_workspace_environment_and_tenant_gates(
    tmp_path: Path, failure: str, message: str,
) -> None:
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)
    foundation_path = tmp_path / ".local" / "config.json"
    setup_path = tmp_path / ".local" / "setup" / "config.json"
    foundation = json.loads(foundation_path.read_text(encoding="utf-8"))
    setup = json.loads(setup_path.read_text(encoding="utf-8"))
    if failure == "schema":
        setup["schema_version"] = 3
    elif failure == "workspace":
        setup["agents"][BOT_ID]["steps"]["SETUP-07"]["state"] = "pending"
    elif failure == "agent":
        setup["agents"][BOT_ID]["agent"]["workspace_slug"] = "another-agent"
    elif failure == "environment":
        setup["environment"] = {"id": "another-environment"}
    elif failure == "missing-environment":
        foundation.pop("environmentId")
    else:
        foundation["tenantId"] = "foundation-tenant"
        setup["environment"] = {"tenant_id": "another-tenant"}
    foundation_path.write_text(json.dumps(foundation), encoding="utf-8")
    setup_path.write_text(json.dumps(setup), encoding="utf-8")

    with pytest.raises(preflight.WorkdayConnectPreflightError, match=message):
        preflight.resolve_target(
            tmp_path,
        )


def test_resolve_target_rejects_unsupported_power_platform_ring(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, ring="staging")
    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="Unsupported Power Platform ring: 'staging'",
    ):
        preflight.resolve_target(
            tmp_path,
        )


def test_resolve_target_rejects_classic_da(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, schema_name="msdyn_copilotforemployeeselfservicedahr")
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="native ESS HR agent only"):
        preflight.resolve_target(
            tmp_path,
        )


def test_preflight_uses_native_identity_without_dataverse_or_package_queries(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight
    from agentbuilder import derive_environment_host

    _write_foundation(tmp_path, ring="test")
    authentication_calls = []

    def authenticator(ring, *, account_hint, cache_path):
        authentication_calls.append((ring, account_hint, cache_path))
        return "native-token", "tenant-id"

    def identity_provider(token, *, preferred_username):
        assert token == "native-token"
        assert preferred_username == "maker@example.com"
        return {"username": preferred_username, "tenantId": "tenant-id"}

    result = preflight.run_preflight(
        tmp_path,
        maker_username="maker@example.com",
        authenticator=authenticator,
        identity_provider=identity_provider,
    )

    assert "package" not in result
    assert authentication_calls == [(
        "test", "maker@example.com",
        tmp_path / ".local" / ".agentbuilder_token_cache.bin",
    )]
    assert result["status"]["nextPhaseId"] == "entra"
    assert result["scope"]["entraTenantId"] == "tenant-id"
    assert result["scope"]["environmentId"] == ENV_ID
    assert result["scope"]["environmentUrl"] == derive_environment_host(
        ENV_ID, "test", resolver=lambda *_args: [],
    )
    assert not result["scope"].get("dataverseUrl")
    assert result["operator"]["credentialStores"]["agentbuilder-msal"] == "verified"
    assert [check["status"] for check in result["verificationChecks"]] == [
        "verified", "verified",
    ]


@pytest.mark.parametrize(
    ("authenticated_tenant", "identity_tenant"),
    [("other-tenant", "other-tenant"), ("other-tenant", "setup-tenant")],
)
def test_preflight_rejects_tenant_mismatch_before_prerequisites(
    tmp_path, monkeypatch, authenticated_tenant, identity_tenant,
):
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)
    setup_path = tmp_path / ".local" / "setup" / "config.json"
    setup = json.loads(setup_path.read_text(encoding="utf-8"))
    setup["environment"] = {"id": ENV_ID, "tenant_id": "setup-tenant"}
    setup_path.write_text(json.dumps(setup), encoding="utf-8")
    monkeypatch.setattr(
        preflight, "check_prerequisites",
        lambda *_args, **_kwargs: pytest.fail("Do not probe a mismatched tenant."),
    )

    with pytest.raises(preflight.WorkdayConnectPreflightError, match="different tenant from Step 1"):
        preflight.run_preflight(
            tmp_path,
            maker_username="maker@example.com",
            authenticator=lambda *_args, **_kwargs: ("token", authenticated_tenant),
            identity_provider=lambda *_args, **_kwargs: {
                "username": "maker@example.com", "tenantId": identity_tenant,
            },
        )


def test_preflight_carries_verified_tenant_into_entra_handoff(tmp_path: Path) -> None:
    import workday_connect_contracts as contracts
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path)
    store = WorkdayConnectStore(tmp_path)
    preflight.run_preflight(
        tmp_path,
        maker_username="maker@example.com",
        store=store,
        authenticator=lambda *_args, **_kwargs: ("token", "tenant-id"),
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com", "tenantId": "tenant-id",
        },
    )
    state = store.merge_section("scope", {"workdayTenant": "contoso_impl"})
    handoff = contracts.build_entra_handoff(
        state,
        {
            "directoryDisplayName": "Contoso",
            "applications": [{
                "displayName": "Workday exact",
                "appId": "44444444-4444-4444-4444-444444444444",
                "objectId": "55555555-5555-5555-5555-555555555555",
                "servicePrincipalId": "66666666-6666-6666-6666-666666666666",
                "identifierUris": ["http://www.workday.com/contoso_impl"],
            }],
        },
    )

    assert handoff["scope"]["entraTenantId"] == "tenant-id"


def test_preflight_reuses_persisted_maker_identity_and_preserves_handoffs(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight
    from workday_connect_model import PHASE_REQUIRED_ACTIONS
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path)
    store = WorkdayConnectStore(tmp_path)
    observed = []

    def authenticator(_ring, *, account_hint, cache_path):
        observed.append(account_hint)
        return "token", "tenant-id"

    kwargs = {
        "store": store,
        "authenticator": authenticator,
        "identity_provider": lambda _token, *, preferred_username: {
            "username": preferred_username, "tenantId": "tenant-id",
        },
    }
    preflight.run_preflight(tmp_path, maker_username="maker@example.com", **kwargs)
    for phase_id in ("entra", "workday-admin"):
        for action in PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    before = store.load()["phases"]

    result = preflight.run_preflight(tmp_path, maker_username=None, **kwargs)

    assert observed == ["maker@example.com", "maker@example.com"]
    assert result["operator"]["credentialStores"]["agentbuilder-msal"] == "verified"
    after = store.load()["phases"]
    for phase_id in ("entra", "workday-admin"):
        assert after[phase_id] == before[phase_id]


def test_preflight_identity_mismatch_is_structured(tmp_path: Path, monkeypatch) -> None:
    import workday_connect_auth as auth
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)

    def mismatch(_token, *, preferred_username):
        assert preferred_username == "maker@example.com"
        raise auth.WorkdayConnectIdentityError(
            "Power Platform authentication used a different account from the "
            "selected Environment Maker."
        )

    monkeypatch.setattr(
        preflight, "check_prerequisites",
        lambda *_args, **_kwargs: pytest.fail("Do not probe a mismatched maker."),
    )
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="different account"):
        preflight.run_preflight(
            tmp_path,
            maker_username="maker@example.com",
            authenticator=lambda *_args, **_kwargs: ("token", "tenant-id"),
            identity_provider=mismatch,
        )
