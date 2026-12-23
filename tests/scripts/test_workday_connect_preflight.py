# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tests for identity-aware Workday connect preflight."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest
from tests.mocks.agentbuilder_connectivity import workday_mode_topics


BOT_ID = "00000000-0000-4000-8000-000000000001"
ENV_URL = "https://target.crm.dynamics.com"


@pytest.fixture(autouse=True)
def isolate_local_prerequisites(monkeypatch):
    # Target/package tests isolate local probes covered in test_workday_connect_prerequisites.
    import workday_connect_preflight as preflight
    monkeypatch.setattr(preflight, "check_prerequisites", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        preflight, "read_dev_template_mode",
        lambda _root, **kwargs: {
            "mode": "hybrid",
            "topicSchemas": workday_mode_topics(kwargs["agent"]["schemaName"], "hybrid"),
            "identity": {
                "username": kwargs["maker_username"] or "maker@example.com",
                "tenantId": kwargs["tenant_id"],
            },
        },
    )


def _write_foundation(
    root: Path,
    *,
    dataverse_url: str | None = None,
    schema_name: str = "gptagent_copilotforemployeeselfservicehr",
    ring: str = "prod",
    environment_id: str = "agent-environment",
) -> None:
    local = root / ".local"
    local.mkdir(parents=True, exist_ok=True)
    config = {
        "configVersion": 1,
        "setup": "complete",
        "releaseLine": "da",
        "environmentId": environment_id,
        "tenantId": "tenant-id",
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
                "environment": {
                    "id": environment_id, "tenant_id": "tenant-id", "ring": ring,
                },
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
    if dataverse_url:
        (setup / f"environment-list-{ring}.json").write_text(json.dumps({
            "tenantId": "tenant-id", "ring": ring,
            "environments": [{"id": environment_id, "url": dataverse_url}],
        }), encoding="utf-8")


def test_resolve_target_rejects_url_that_differs_from_setup(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="does not match",
    ):
        preflight.resolve_target(
            tmp_path,
            dataverse_url="https://other.crm.dynamics.com",
            state=model.default_state(),
        )


def test_resolve_target_rejects_unsupported_power_platform_ring(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(
        tmp_path,
        dataverse_url=ENV_URL,
        ring="staging",
    )

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="Unsupported Power Platform ring: 'staging'",
    ):
        preflight.resolve_target(
            tmp_path,
            dataverse_url=ENV_URL,
            state=model.default_state(),
        )


def test_preflight_rejects_tenant_different_from_step_one_before_queries(tmp_path):
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    setup_path = tmp_path / ".local" / "setup" / "config.json"
    setup = json.loads(setup_path.read_text(encoding="utf-8"))
    setup["environment"] = {"id": "agent-environment", "tenant_id": "setup-tenant"}
    setup_path.write_text(json.dumps(setup), encoding="utf-8")
    config_path = tmp_path / ".local" / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["tenantId"] = "setup-tenant"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    inventory_path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    inventory["tenantId"] = "setup-tenant"
    inventory_path.write_text(json.dumps(inventory), encoding="utf-8")

    with pytest.raises(preflight.WorkdayConnectPreflightError, match="different tenant from Step 1"):
        preflight.run_preflight(
            tmp_path,
            dataverse_url=ENV_URL,
            maker_username="maker@example.com",
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=lambda *_args, **_kwargs: {
                "username": "maker@example.com", "tenantId": "other-tenant",
            },
            query=lambda *_args: pytest.fail("Do not query a mismatched tenant."),
        )


def test_resolve_target_accepts_exact_url_without_inventory_lookup(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)

    target = preflight.resolve_target(
        tmp_path,
        dataverse_url=ENV_URL,
        state=model.default_state(),
        pac_resolver=lambda: Path("pac.exe"),
        pac_runner=lambda command, **_kwargs: subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps(
                {
                    "EnvironmentId": "agent-environment",
                    "OrgUrl": ENV_URL,
                }
            ),
            stderr="",
        ),
    )

    assert target.dataverse_url == ENV_URL


def test_resolve_target_accepts_case_insensitive_https_scheme(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    uppercase_scheme_url = "HTTPS://target.crm.dynamics.com"
    _write_foundation(tmp_path, dataverse_url=uppercase_scheme_url)

    target = preflight.resolve_target(
        tmp_path,
        dataverse_url=uppercase_scheme_url,
        state=model.default_state(),
    )

    assert target.dataverse_url == uppercase_scheme_url


def test_resolve_target_ignores_stale_url_from_different_environment(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)
    state = model.default_state()
    state["scope"].update(
        {
            "environmentId": "old-environment",
            "dataverseUrl": "https://old.crm.dynamics.com",
        }
    )
    inventory = (
        tmp_path / ".local" / "setup" / "environment-list-prod.json"
    )
    inventory.write_text(
        json.dumps(
            {
                "tenantId": "tenant-id", "ring": "prod",
                "environments": [
                    {
                        "id": "agent-environment",
                        "url": ENV_URL,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    target = preflight.resolve_target(
        tmp_path,
        dataverse_url=None,
        state=state,
    )

    assert target.environment_id == "agent-environment"
    assert target.dataverse_url == ENV_URL


def test_resolve_target_reuses_setup_environment_inventory(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)
    inventory = (
        tmp_path / ".local" / "setup" / "environment-list-prod.json"
    )
    inventory.write_text(
        json.dumps(
            {
                "tenantId": "tenant-id", "ring": "prod",
                "environments": [
                    {
                        "id": "agent-environment",
                        "displayName": "ESS HR",
                        "url": ENV_URL,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    target = preflight.resolve_target(
        tmp_path,
        dataverse_url=None,
        state=model.default_state(),
    )

    assert target.dataverse_url == ENV_URL


@pytest.mark.parametrize("foundation_field", ["instanceUrl", "instanceApiUrl"])
@pytest.mark.parametrize("candidate_source", [None, "supplied", "stored"])
@pytest.mark.parametrize("inventory_shape", ["linked", "flat"])
def test_resolve_target_accepts_advertised_dataverse_aliases(
    tmp_path: Path,
    foundation_field: str,
    candidate_source: str | None,
    inventory_shape: str,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    addresses = {
        "instanceUrl": ENV_URL,
        "instanceApiUrl": "https://target.api.crm.dynamics.com",
    }
    foundation_url = addresses[foundation_field]
    other_url = next(
        value for field, value in addresses.items() if field != foundation_field
    ).upper() + "/"
    _write_foundation(tmp_path, dataverse_url=foundation_url)
    inventory = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory.write_text(
        json.dumps({
            "tenantId": "tenant-id", "ring": "prod",
            "environments": [{
                "id": "agent-environment",
                **(
                    {"properties": {"linkedEnvironmentMetadata": addresses}}
                    if inventory_shape == "linked" else addresses
                ),
            }],
        }),
        encoding="utf-8",
    )
    state = model.default_state()
    if candidate_source == "stored":
        state["scope"].update({
            "environmentId": "agent-environment",
            "dataverseUrl": other_url,
        })

    target = preflight.resolve_target(
        tmp_path,
        dataverse_url=other_url if candidate_source == "supplied" else None,
        state=state,
    )

    assert target.dataverse_url == (
        other_url.rstrip("/") if candidate_source == "stored" else foundation_url
    )
    assert target.environment_id == "agent-environment"


@pytest.mark.parametrize("inventory_environment", [None, "other-environment"])
def test_resolve_target_does_not_invent_unadvertised_dataverse_alias(
    tmp_path: Path,
    inventory_environment: str | None,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    if inventory_environment:
        inventory = tmp_path / ".local" / "setup" / "environment-list-prod.json"
        inventory.write_text(
            json.dumps({
                "tenantId": "tenant-id", "ring": "prod",
                "environments": [{
                    "id": inventory_environment,
                    "instanceUrl": ENV_URL,
                    "instanceApiUrl": "https://target.api.crm.dynamics.com",
                }],
            }),
            encoding="utf-8",
        )
    with pytest.raises(
        preflight.WorkdayConnectPreflightError, match="does not match|missing the selected",
    ):
        preflight.resolve_target(
            tmp_path,
            dataverse_url="https://target.api.crm.dynamics.com",
            state=model.default_state(),
        )


def test_resolve_target_rejects_conflicting_setup_urls(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    inventory = (
        tmp_path / ".local" / "setup" / "environment-list-prod.json"
    )
    inventory.write_text(
        json.dumps(
            {
                "tenantId": "tenant-id", "ring": "prod",
                "environments": [
                    {
                        "id": "agent-environment",
                        "url": "https://different.crm.dynamics.com",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="disagree",
    ) as error:
        preflight.resolve_target(
            tmp_path,
            dataverse_url=None,
            state=model.default_state(),
        )

    assert "repair-dataverse-target" in str(error.value)
    assert "Add or change an external HR or IT system" in str(error.value)
    assert error.value.details["targetRecovery"] == {
        "kind": "dataverse-address-refresh",
        "agentId": BOT_ID,
        "environmentId": "agent-environment",
        "tenantId": "tenant-id",
        "ring": "prod",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"tenantId": "another-tenant"}, {"ring": "test"},
        {"tenantId": None}, {"ring": None},
        {"environments": [{"id": "agent-environment", "tenantId": "other", "url": ENV_URL}]},
        {"environments": [{"id": "agent-environment", "ring": "test", "url": ENV_URL}]},
        {"environments": [{"id": "agent-environment", "url": "https://user@target.crm.dynamics.com"}]},
        {"environments": [{"id": "agent-environment", "url": ENV_URL + "/api/data"}]},
    ],
)
def test_preflight_rejects_unbound_or_invalid_inventory(tmp_path, change):
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    inventory = {
        "tenantId": "tenant-id", "ring": "prod",
        "environments": [{"id": "agent-environment", "url": ENV_URL}],
        **change,
    }
    (tmp_path / ".local" / "setup" / "environment-list-prod.json").write_text(json.dumps(inventory))
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="inventory"):
        preflight.resolve_target(tmp_path, dataverse_url=None, state=model.default_state())


@pytest.mark.parametrize("metadata_location", ["entry", "properties", "linked"])
def test_inventory_identity_can_be_proven_without_duplicate_wrapper_metadata(
    tmp_path, metadata_location,
):
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    metadata = {"tenantId": "tenant-id", "ring": "prod"}
    entry = {
        "id": "agent-environment", "instanceUrl": ENV_URL,
        "instanceApiUrl": "https://target.api.crm.dynamics.com",
        **(
            metadata if metadata_location == "entry"
            else {"properties": metadata} if metadata_location == "properties"
            else {"properties": {"linkedEnvironmentMetadata": metadata}}
        ),
    }
    inventory = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory.write_text(json.dumps({"environments": [entry]}), encoding="utf-8")
    target = preflight.resolve_target(
        tmp_path, dataverse_url=entry["instanceApiUrl"], state=model.default_state(),
    )
    assert target.dataverse_url == ENV_URL


def test_address_repair_refreshes_only_selected_inventory_record(tmp_path):
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url="https://stale.crm.dynamics.com")
    path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    other = {"id": "other-environment", "url": "https://other.crm.dynamics.com", "keep": True}
    inventory = json.loads(path.read_text(encoding="utf-8"))
    inventory["environments"].append(other)
    inventory["keepWrapperMetadata"] = True
    path.write_text(json.dumps(inventory), encoding="utf-8")
    selected = {"id": "agent-environment", "url": ENV_URL}
    store = WorkdayConnectStore(tmp_path)
    with store.operation_guard():
        preflight.repair_dataverse_target(
            tmp_path, store=store, agent_id=BOT_ID, environment_id="agent-environment",
            tenant_id="tenant-id", ring="prod", maker_username="maker@example.com",
            authenticator=lambda *_args, **_kwargs: ("token", "tenant-id", "maker@example.com"),
            environment_loader=lambda *_args: [selected, {"id": "other-environment", "url": "https://changed.crm.dynamics.com"}],
        )
    assert json.loads(path.read_text(encoding="utf-8")) == {
        **inventory, "environments": [selected, other],
    }


def test_controller_persists_target_specific_address_recovery(tmp_path, monkeypatch, capsys):
    import sys
    import workday_connect as controller
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url="https://stale.crm.dynamics.com")
    path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory = json.loads(path.read_text(encoding="utf-8"))
    inventory["environments"][0]["url"] = ENV_URL
    path.write_text(json.dumps(inventory), encoding="utf-8")
    monkeypatch.setattr(controller, "_ensure_migration_baseline", lambda *_args: None)
    monkeypatch.setattr(controller, "flush_lifecycle_telemetry", lambda: None)
    monkeypatch.setattr(sys, "argv", ["workday_connect.py", "--root", str(tmp_path), "preflight"])
    with pytest.raises(SystemExit) as error:
        controller.main()
    assert error.value.code == 1
    payload = json.loads(capsys.readouterr().err.split(controller.ERROR_MARKER)[1])
    blocker = WorkdayConnectStore(tmp_path).load()["phases"]["preflight"]["blocker"]
    assert blocker["targetRecovery"] == payload["details"]["targetRecovery"]
    assert blocker["targetRecovery"]["environmentId"] == "agent-environment"
    assert blocker["targetRecovery"]["kind"] == "dataverse-address-refresh"


@pytest.mark.parametrize("completed_progress", [False, True])
def test_cli_unknown_mode_retry_can_repair_hybrid_address_and_finish_preflight(
    tmp_path, monkeypatch, capsys, completed_progress,
):
    import functools
    import sys
    import workday_connect as controller
    import workday_connect_mode as modes
    import workday_connect_model as model
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    common = {
        "token_provider": lambda *_args, **_kwargs: "token",
        "identity_provider": lambda *_args, **_kwargs: {
            "username": "maker@example.com", "tenantId": "tenant-id",
        },
        "query": lambda *_args: [{"uniquename": "msdyn_EssWorkdayRuntime"}],
    }
    if completed_progress:
        preflight.run_preflight(
            tmp_path, dataverse_url=None, maker_username="maker@example.com",
            store=store, **common,
        )
        for phase in ("entra", "workday-admin"):
            for action in model.PHASE_REQUIRED_ACTIONS[phase]:
                store.complete_action(phase, action, evidence={"outcome": "verified"})
            store.set_phase_status(phase, "complete")
    before = store.load()
    setup_path = tmp_path / ".local" / "setup" / "config.json"
    setup_before = setup_path.read_bytes()
    observations = 0

    def observe(_root, **kwargs):
        nonlocal observations
        observations += 1
        if observations == 1:
            raise modes.WorkdayConnectModeError("Temporary topic-read failure")
        return {
            "mode": "hybrid",
            "topicSchemas": workday_mode_topics(kwargs["agent"]["schemaName"], "hybrid"),
            "identity": {"username": "maker@example.com", "tenantId": "tenant-id"},
        }

    monkeypatch.setattr(preflight, "read_dev_template_mode", observe)
    monkeypatch.setattr(controller, "_ensure_migration_baseline", lambda *_args: None)
    monkeypatch.setattr(controller, "_run_profile_gate", lambda *_args: None)
    monkeypatch.setattr(controller, "flush_lifecycle_telemetry", lambda: None)
    monkeypatch.setattr(controller, "run_preflight", functools.partial(preflight.run_preflight, **common))

    def invoke(*arguments, fails=False):
        monkeypatch.setattr(sys, "argv", [
            "workday_connect.py", "--root", str(tmp_path), *arguments,
        ])
        if fails:
            with pytest.raises(SystemExit) as failure:
                controller.main()
            assert failure.value.code == 1
            return json.loads(capsys.readouterr().err.split(controller.ERROR_MARKER)[1])
        controller.main()
        return json.loads(capsys.readouterr().out.split(controller.RESULT_MARKER)[1])

    first = invoke("preflight", fails=True)
    assert first["details"]["templateMode"] == "unknown"
    assert store.load()["templateMode"]["mode"] == "unknown"
    config_path = tmp_path / ".local" / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["dataverseEndpoint"] = "https://stale.crm.dynamics.com"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    retry = invoke("preflight", fails=True)
    assert retry["details"]["targetRecovery"]["kind"] == "dataverse-address-refresh"
    assert store.load()["templateMode"]["mode"] == "hybrid"
    assert store.load()["scope"] == before["scope"]
    monkeypatch.setattr(controller, "repair_dataverse_target", functools.partial(
        preflight.repair_dataverse_target,
        authenticator=lambda *_args, **_kwargs: ("token", "tenant-id", "maker@example.com"),
        environment_loader=lambda *_args: [{"id": "agent-environment", "url": ENV_URL}],
    ))
    invoke(
        "repair-dataverse-target", "--agent-id", BOT_ID,
        "--environment-id", "agent-environment", "--tenant-id", "tenant-id",
        "--ring", "prod", "--maker-username", "maker@example.com",
    )
    invoke("preflight")
    after = store.load()
    assert observations == 3
    assert after["phases"]["preflight"]["status"] == "complete"
    assert after["phases"]["preflight"]["blocker"] is None
    assert "addressRecovery" not in after["phases"]["preflight"]
    for phase in ("entra", "workday-admin"):
        expected = dict(before["phases"][phase])
        if not completed_progress:
            expected["updatedAt"] = after["phases"][phase]["updatedAt"]
        assert after["phases"][phase] == expected
    assert after["targets"]["test"] == before["targets"]["test"]
    assert after["targets"]["prod"] == before["targets"]["prod"]
    assert setup_path.read_bytes() == setup_before


@pytest.mark.parametrize("invalid", [
    "unknown", "non-hybrid", "legacy", "different-agent",
    "different-environment", "different-maker",
])
def test_address_repair_rejects_unverified_or_mismatched_mode(tmp_path, invalid):
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    schema = "gptagent_copilotforemployeeselfservicehr"
    record = {
        "mode": "hybrid", "topicSchemas": workday_mode_topics(schema, "hybrid"),
        "realm": "dev", "agentId": BOT_ID, "schemaName": schema,
        "environmentId": "agent-environment", "tenantId": "tenant-id",
        "ring": "prod", "makerUsername": "maker@example.com",
    }
    if invalid == "unknown":
        record.update(mode="unknown", topicSchemas=None, reason="Topic read unavailable")
    elif invalid == "non-hybrid":
        record.update(mode="non-hybrid", topicSchemas=workday_mode_topics(schema))
    elif invalid == "different-agent":
        record["agentId"] = "00000000-0000-4000-8000-000000000002"
    elif invalid == "different-environment":
        record["environmentId"] = "another-environment"
    elif invalid == "different-maker":
        record["makerUsername"] = "another@example.com"
    if invalid == "legacy":
        record.pop("topicSchemas")
        record["flowCount"] = 1
        state = store.load()
        state["templateMode"] = record
        store.config_path.write_text(json.dumps(state), encoding="utf-8")
    else:
        store.record_template_mode(record)
    before = store.config_path.read_bytes()
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="verified hybrid mode"):
        preflight.repair_dataverse_target(
            tmp_path, store=store, agent_id=BOT_ID, environment_id="agent-environment",
            tenant_id="tenant-id", ring="prod", maker_username="maker@example.com",
            authenticator=lambda *_a, **_kw: pytest.fail("No inventory sign-in expected"),
            environment_loader=lambda *_a: pytest.fail("No inventory read expected"),
        )
    assert store.config_path.read_bytes() == before


def test_cli_address_recovery_preserves_completed_evidence_until_success(
    tmp_path, monkeypatch, capsys,
):
    import functools
    import sys
    import workday_connect as controller
    import workday_connect_model as model
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = WorkdayConnectStore(tmp_path)
    common = {
        "token_provider": lambda *_args, **_kwargs: "token",
        "identity_provider": lambda *_args, **_kwargs: {
            "username": "maker@example.com", "tenantId": "tenant-id",
        },
        "query": lambda *_args: [{"uniquename": "msdyn_EssWorkdayRuntime"}],
    }
    preflight.run_preflight(
        tmp_path, dataverse_url=None, maker_username="maker@example.com", store=store, **common,
    )
    for phase in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase]:
            store.complete_action(phase, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase, "complete")
    before = store.load()
    setup_path = tmp_path / ".local" / "setup" / "config.json"
    setup_before = setup_path.read_bytes()
    config_path = tmp_path / ".local" / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["dataverseEndpoint"] = "https://stale.crm.dynamics.com"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(controller, "_ensure_migration_baseline", lambda *_args: None)
    monkeypatch.setattr(controller, "_run_profile_gate", lambda *_args: None)
    monkeypatch.setattr(controller, "flush_lifecycle_telemetry", lambda: None)
    monkeypatch.setattr(controller, "run_preflight", functools.partial(preflight.run_preflight, **common))

    def invoke(*arguments, fails=False):
        monkeypatch.setattr(sys, "argv", ["workday_connect.py", "--root", str(tmp_path), *arguments])
        if fails:
            with pytest.raises(SystemExit) as failure:
                controller.main()
            assert failure.value.code == 1
            return json.loads(capsys.readouterr().err.split(controller.ERROR_MARKER)[1])
        controller.main()
        return json.loads(capsys.readouterr().out.split(controller.RESULT_MARKER)[1])

    invoke("preflight", fails=True)
    after_failure = store.load()
    for phase in ("entra", "workday-admin"):
        assert after_failure["phases"][phase] == before["phases"][phase]
    assert after_failure["phases"]["preflight"]["status"] == "complete"
    assert after_failure["phases"]["preflight"]["blocker"] is None
    recovery = after_failure["phases"]["preflight"]["addressRecovery"]["targetRecovery"]
    assert recovery["kind"] == "dataverse-address-refresh"
    assert recovery["makerUsername"] == "maker@example.com"
    status = invoke("status")
    assert status["nextPhaseId"] == "preflight"
    assert status["status"] == "in-progress"
    assert status["targetRecovery"] == recovery
    assert "recovery" in status["progressText"].casefold()
    assert status["blocker"]
    state_bytes = store.config_path.read_bytes()
    blocked = invoke("set-workday-tenant", "--tenant", "different", fails=True)
    assert "repair-dataverse-target" in blocked["error"]
    assert store.config_path.read_bytes() == state_bytes
    monkeypatch.setattr(controller, "repair_dataverse_target", functools.partial(
        preflight.repair_dataverse_target,
        authenticator=lambda *_args, **_kwargs: ("token", "tenant-id", "maker@example.com"),
        environment_loader=lambda *_args: [{"id": "agent-environment", "url": ENV_URL}],
    ))
    invoke(
        "repair-dataverse-target", "--agent-id", BOT_ID,
        "--environment-id", "agent-environment", "--tenant-id", "tenant-id",
        "--ring", "prod", "--maker-username", "maker@example.com",
    )
    assert store.config_path.read_bytes() == state_bytes

    def failed_auth(*_args, **_kwargs):
        raise RuntimeError("Temporary sign-in failure")

    monkeypatch.setattr(controller, "run_preflight", functools.partial(
        preflight.run_preflight, **{**common, "token_provider": failed_auth},
    ))
    invoke("preflight", fails=True)
    assert store.load()["phases"]["preflight"]["addressRecovery"]["targetRecovery"] == recovery
    monkeypatch.setattr(controller, "run_preflight", functools.partial(preflight.run_preflight, **common))
    invoke("preflight")
    final = store.load()
    assert "addressRecovery" not in final["phases"]["preflight"]
    for phase in ("entra", "workday-admin"):
        assert final["phases"][phase] == before["phases"][phase]
    assert final["targets"]["test"] == before["targets"]["test"]
    assert final["targets"]["prod"] == before["targets"]["prod"]
    assert setup_path.read_bytes() == setup_before
    assert "targetRecovery" not in store.status()
    assert store.status()["nextPhaseId"] == "connections"


@pytest.mark.parametrize("record_prefix", ["Default-", "DEFAULT-"])
@pytest.mark.parametrize("target_prefix", ["", "Default-"])
def test_default_environment_ids_resolve_and_repair_without_duplicate_records(
    tmp_path, record_prefix, target_prefix,
):
    import workday_connect_model as model
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    environment_id = "00000000-0000-4000-8000-000000000002"
    _write_foundation(
        tmp_path, dataverse_url=ENV_URL, environment_id=target_prefix + environment_id,
    )
    path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    selected = {"id": record_prefix + environment_id, "url": ENV_URL}
    other = {"id": "other-environment", "url": "https://other.crm.dynamics.com"}
    path.write_text(json.dumps({
        "tenantId": "tenant-id", "ring": "prod", "environments": [selected, other],
    }), encoding="utf-8")
    assert preflight.resolve_target(
        tmp_path, dataverse_url=None, state=model.default_state(),
    ).dataverse_url == ENV_URL
    store = WorkdayConnectStore(tmp_path)
    refreshed = {"id": environment_id, "instanceUrl": ENV_URL}
    with store.operation_guard():
        preflight.repair_dataverse_target(
            tmp_path, store=store, agent_id=BOT_ID, environment_id=environment_id,
            tenant_id="tenant-id", ring="prod", maker_username="maker@example.com",
            authenticator=lambda *_args, **_kwargs: ("token", "tenant-id", "maker@example.com"),
            environment_loader=lambda *_args: [refreshed],
        )
    assert json.loads(path.read_text(encoding="utf-8"))["environments"] == [refreshed, other]


def test_inventory_rejects_duplicate_default_and_bare_environment_ids():
    import workday_connect_preflight as preflight

    environment_id = "00000000-0000-4000-8000-000000000002"
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="duplicate"):
        preflight._inventory_dataverse_urls(
            {"tenantId": "tenant-id", "ring": "prod", "environments": [
                {"id": environment_id, "url": ENV_URL},
                {"id": "Default-" + environment_id, "url": ENV_URL},
            ]},
            environment_id=environment_id, tenant_id="tenant-id", ring="prod",
        )


@pytest.mark.parametrize("ring", ["prod", "preprod", "test"])
def test_repair_uses_canonical_ring_for_discovery_and_cache(tmp_path, ring):
    import agentbuilder
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url=ENV_URL, ring=ring)
    seen = []

    def authenticate(actual_ring, **_kwargs):
        agentbuilder.agent_inventory_read_scopes(actual_ring)
        seen.append(("auth", actual_ring))
        return "token", "tenant-id", "maker@example.com"

    def discover(_token, actual_ring):
        seen.append(("inventory", actual_ring))
        return [{"id": "agent-environment", "url": ENV_URL}]

    store = WorkdayConnectStore(tmp_path)
    with store.operation_guard():
        result = preflight.repair_dataverse_target(
            tmp_path, store=store, agent_id=BOT_ID, environment_id="agent-environment",
            tenant_id="tenant-id", ring=ring.upper(), maker_username="maker@example.com",
            authenticator=authenticate, environment_loader=discover,
        )
    assert seen == [("auth", ring), ("inventory", ring)]
    assert result["ring"] == ring
    paths = list((tmp_path / ".local" / "setup").glob("environment-list-*.json"))
    assert [path.name for path in paths] == [f"environment-list-{ring}.json"]
    assert json.loads(paths[0].read_text(encoding="utf-8"))["ring"] == ring


@pytest.mark.parametrize("cache_kind", ["missing", "malformed", "unbound"])
def test_address_repair_rebuilds_untrusted_cache_with_selected_evidence_only(tmp_path, cache_kind):
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url="https://stale.crm.dynamics.com")
    path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    if cache_kind == "missing":
        path.unlink()
    elif cache_kind == "malformed":
        path.write_text("{", encoding="utf-8")
    else:
        path.write_text(json.dumps({
            "tenantId": "unverified-tenant", "ring": "prod",
            "environments": [{"id": "unrelated-environment", "url": ENV_URL}],
        }), encoding="utf-8")
    selected = {"id": "agent-environment", "url": ENV_URL}
    store = WorkdayConnectStore(tmp_path)
    with store.operation_guard():
        preflight.repair_dataverse_target(
            tmp_path, store=store, agent_id=BOT_ID, environment_id="agent-environment",
            tenant_id="tenant-id", ring="prod", maker_username="maker@example.com",
            authenticator=lambda *_args, **_kwargs: ("token", "tenant-id", "maker@example.com"),
            environment_loader=lambda *_args: [selected, {"id": "other", "url": ENV_URL}],
        )
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "tenantId": "tenant-id", "ring": "prod", "environments": [selected],
    }


@pytest.mark.parametrize("ring", ["prod", "preprod", "test"])
@pytest.mark.parametrize(
    "endpoint", [None, ENV_URL, "https://target.api.crm.dynamics.com", "https://stale.crm.dynamics.com"],
)
def test_cli_address_repair_and_preflight_preserve_completed_evidence(
    tmp_path, monkeypatch, capsys, ring, endpoint,
):
    import functools
    import sys
    import workday_connect as controller
    import workday_connect_model as model
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url=ENV_URL, ring=ring)
    store = WorkdayConnectStore(tmp_path)
    common = {
        "dataverse_url": None, "maker_username": "maker@example.com", "store": store,
        "token_provider": lambda *_args, **_kwargs: "token",
        "identity_provider": lambda *_args, **_kwargs: {
            "username": "maker@example.com", "tenantId": "tenant-id",
        },
        "query": lambda *_args: [{"uniquename": "msdyn_EssWorkdayRuntime"}],
    }
    preflight.run_preflight(tmp_path, **common)
    for phase in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase]:
            store.complete_action(phase, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase, "complete")
    before = store.load()
    setup_path = tmp_path / ".local" / "setup" / "config.json"
    setup_bytes = setup_path.read_bytes()
    config_path = tmp_path / ".local" / "config.json"
    foundation = json.loads(config_path.read_text())
    foundation["connections"] = {"unrelated": "preserved"}
    foundation["agents"].append({"slug": "other-agent", "botId": "other-id"})
    foundation.pop("dataverseEndpoint", None)
    if endpoint:
        foundation["dataverseEndpoint"] = endpoint
    config_path.write_text(json.dumps(foundation))
    inventory_path = tmp_path / ".local" / "setup" / f"environment-list-{ring}.json"
    inventory_path.write_text('{"tenantId": "old-tenant", "environments": []}')
    environments = [
        {"id": "other-environment", "url": "https://other.crm.dynamics.com"},
        {"id": "agent-environment", "instanceUrl": ENV_URL,
         "instanceApiUrl": "https://target.api.crm.dynamics.com"},
    ]

    def authenticate(actual_ring, **kwargs):
        assert actual_ring == ring
        assert kwargs["tenant_id"] == "tenant-id"
        assert kwargs["account_hint"] == "maker@example.com"
        assert kwargs["require_account_identity"] is True
        return "token", "tenant-id", "maker@example.com"

    monkeypatch.setattr(controller, "repair_dataverse_target", functools.partial(
        preflight.repair_dataverse_target, authenticator=authenticate,
        environment_loader=lambda _token, actual_ring: environments if actual_ring == ring else [],
    ))
    monkeypatch.setattr(controller, "_ensure_migration_baseline",
                        lambda *_: pytest.fail("Address repair must not migrate or reopen phases."))
    monkeypatch.setattr(controller, "flush_lifecycle_telemetry", lambda: None)
    monkeypatch.setattr(sys, "argv", [
        "workday_connect.py", "--root", str(tmp_path), "repair-dataverse-target",
        "--agent-id", BOT_ID, "--environment-id", "agent-environment",
        "--tenant-id", "tenant-id", "--ring", ring,
        "--maker-username", "maker@example.com",
    ])
    state_bytes = store.config_path.read_bytes()
    for _ in range(2):
        controller.main()
        assert controller.RESULT_MARKER in capsys.readouterr().out
        assert store.config_path.read_bytes() == state_bytes
        assert setup_path.read_bytes() == setup_bytes
        repaired = json.loads(config_path.read_text())
        expected = dict(foundation)
        if endpoint == "https://stale.crm.dynamics.com":
            expected["dataverseEndpoint"] = ENV_URL
        assert repaired == expected

    monkeypatch.setattr(controller, "run_preflight", functools.partial(
        preflight.run_preflight,
        token_provider=common["token_provider"],
        identity_provider=common["identity_provider"],
        query=common["query"],
    ))
    monkeypatch.setattr(controller, "_ensure_migration_baseline", lambda *_args: None)
    monkeypatch.setattr(controller, "_run_profile_gate", lambda *_args: None)
    monkeypatch.setattr(sys, "argv", [
        "workday_connect.py", "--root", str(tmp_path), "preflight",
        "--maker-username", "maker@example.com",
    ])
    controller.main()
    result = json.loads(capsys.readouterr().out.split(controller.RESULT_MARKER)[1])
    after = store.load()
    assert result["scope"]["dataverseUrl"] == ENV_URL
    for phase in ("entra", "workday-admin"):
        assert after["phases"][phase] == before["phases"][phase]
    assert after["lifecycle"]["correlationId"] == before["lifecycle"]["correlationId"]
    assert after["targets"]["test"] == before["targets"]["test"]
    assert after["targets"]["prod"] == before["targets"]["prod"]


@pytest.mark.parametrize(
    "failure", ["auth", "discovery", "tenant", "maker", "missing", "malformed", "duplicate", "no-url",
                "stored-org", "other-agent", "other-environment", "promoted", "wrong-argument"],
)
def test_address_repair_failure_preserves_all_saved_evidence(tmp_path, failure):
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url="https://stale.crm.dynamics.com")
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    if failure in ("stored-org", "other-agent", "other-environment"):
        store.merge_section("scope", {
            "stored-org": {"environmentId": "agent-environment", "dataverseUrl": "https://other.crm.dynamics.com"},
            "other-agent": {"agent": {"botId": "other-id"}},
            "other-environment": {"environmentId": "other-environment"},
        }[failure])
    if failure == "promoted":
        state = store.load()
        state["activeTargetRealm"] = "prod"
        state["targets"]["prod"] = dict(state["targets"]["dev"], realm="prod")
        store.config_path.write_text(json.dumps(state))
    inventory_path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory_path.write_text("invalid old inventory")
    paths = [tmp_path / ".local" / "config.json", tmp_path / ".local" / "setup" / "config.json",
             inventory_path, store.config_path]
    before = {path: path.read_bytes() for path in paths}
    environments = [{"id": "agent-environment", "url": ENV_URL}]
    if failure == "missing":
        environments = []
    elif failure == "duplicate":
        environments *= 2
    elif failure == "no-url":
        environments = [{"id": "agent-environment"}]
    elif failure == "malformed":
        environments = {"error": "inventory unavailable"}

    def authenticate(*_args, **_kwargs):
        if failure == "auth":
            raise RuntimeError("Discovery unavailable")
        return ("token", "other-tenant" if failure == "tenant" else "tenant-id",
                "other@example.com" if failure == "maker" else "maker@example.com")

    def discover(*_args):
        if failure == "discovery":
            raise RuntimeError("Inventory access denied")
        return environments

    with pytest.raises(preflight.WorkdayConnectPreflightError):
        with store.operation_guard():
            preflight.repair_dataverse_target(
                tmp_path, store=store, agent_id="other" if failure == "wrong-argument" else BOT_ID,
                environment_id="agent-environment", tenant_id="tenant-id", ring="prod",
                maker_username="maker@example.com", authenticator=authenticate,
                environment_loader=discover,
            )
    assert {path: path.read_bytes() for path in paths} == before


@pytest.mark.parametrize("changed_file", ["setup", "inventory"])
def test_address_repair_refuses_target_changed_during_discovery(tmp_path, changed_file):
    import workday_connect_preflight as preflight
    from workday_connect_store import WorkdayConnectStore

    _write_foundation(tmp_path, dataverse_url="https://stale.crm.dynamics.com")
    store = WorkdayConnectStore(tmp_path)
    config_path = tmp_path / ".local" / "config.json"
    config_before = config_path.read_bytes()
    inventory_path = tmp_path / ".local" / "setup" / "environment-list-prod.json"
    inventory_before = inventory_path.read_bytes()

    def discover(*_args):
        if changed_file == "inventory":
            inventory_path.write_text('{"concurrentRefresh": true}', encoding="utf-8")
            return [{"id": "agent-environment", "url": ENV_URL}]
        setup_path = tmp_path / ".local" / "setup" / "config.json"
        setup = json.loads(setup_path.read_text())
        setup["environment"]["id"] = "new-selection"
        setup_path.write_text(json.dumps(setup))
        return [{"id": "agent-environment", "url": ENV_URL}]

    with pytest.raises(preflight.WorkdayConnectPreflightError, match="changed during discovery"):
        with store.operation_guard():
            preflight.repair_dataverse_target(
                tmp_path, store=store, agent_id=BOT_ID, environment_id="agent-environment",
                tenant_id="tenant-id", ring="prod", maker_username="maker@example.com",
                authenticator=lambda *_args, **_kwargs: ("token", "tenant-id", "maker@example.com"),
                environment_loader=discover,
            )
    assert config_path.read_bytes() == config_before
    assert inventory_path.read_bytes() == (
        inventory_before if changed_file == "setup" else b'{"concurrentRefresh": true}'
    )
    assert not store.config_path.exists()


@pytest.mark.parametrize("observed_prefix", ["", "Default-"])
def test_resolve_target_reuses_exact_pac_environment(tmp_path: Path, observed_prefix) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    environment_id = "00000000-0000-4000-8000-000000000002"
    _write_foundation(tmp_path, environment_id=environment_id)

    def runner(command, **_kwargs):
        assert command[-3:] == [
            "--environment",
            environment_id,
            "--json",
        ]
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps(
                {
                    "EnvironmentId": observed_prefix + environment_id,
                    "OrgUrl": f"{ENV_URL}/",
                }
            ),
            stderr="",
        )

    target = preflight.resolve_target(
        tmp_path,
        dataverse_url=None,
        state=model.default_state(),
        pac_resolver=lambda: Path("pac.exe"),
        pac_runner=runner,
    )

    assert target.dataverse_url == ENV_URL


@pytest.mark.parametrize("pac_url", [ENV_URL, "https://different.crm.dynamics.com"])
def test_missing_inventory_requires_exact_id_proof_even_with_saved_endpoint(tmp_path, pac_url):
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    (tmp_path / ".local" / "setup" / "environment-list-prod.json").unlink()
    kwargs = {
        "dataverse_url": None, "state": model.default_state(),
        "pac_resolver": lambda: Path("pac.exe"),
        "pac_runner": lambda command, **_kwargs: subprocess.CompletedProcess(
            command, 0,
            stdout=json.dumps({"EnvironmentId": "agent-environment", "OrgUrl": pac_url}),
        ),
    }
    if pac_url != ENV_URL:
        with pytest.raises(preflight.WorkdayConnectPreflightError, match="disagree"):
            preflight.resolve_target(tmp_path, **kwargs)
    else:
        assert preflight.resolve_target(tmp_path, **kwargs).dataverse_url == ENV_URL


def test_resolve_target_rejects_mismatched_pac_environment(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="different environment",
    ):
        preflight.resolve_target(
            tmp_path,
            dataverse_url=None,
            state=model.default_state(),
            pac_resolver=lambda: Path("pac.exe"),
            pac_runner=lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "EnvironmentId": "other-environment",
                        "OrgUrl": ENV_URL,
                    }
                ),
                stderr="",
            ),
        )


def test_resolve_target_rejects_classic_da(tmp_path: Path) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(
        tmp_path,
        schema_name="msdyn_copilotforemployeeselfservicedahr",
    )

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="native ESS HR agent only",
    ):
        preflight.resolve_target(
            tmp_path,
            dataverse_url=ENV_URL,
            state=model.default_state(),
        )


def test_preflight_skips_install_when_package_exists(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    def query(_url, _token, entity_set, _select, _filter):
        assert entity_set == "solutions"
        return [{"uniquename": "msdyn_EssWorkdayRuntime"}]

    result = preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username="maker@example.com",
        store=store_module.WorkdayConnectStore(tmp_path),
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=query,
    )

    assert result["package"]["action"] == "unchanged"
    assert result["package"]["installed"] is True
    assert result["status"]["nextPhaseId"] == "entra"
    assert result["scope"]["entraTenantId"] == "tenant-id"
    assert [check["status"] for check in result["verificationChecks"]] == [
        "verified",
        "verified",
    ]


def test_preflight_carries_verified_tenant_into_entra_handoff(
    tmp_path: Path,
) -> None:
    import workday_connect_contracts as contracts
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username="maker@example.com",
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=lambda *_args, **_kwargs: [
            {"uniquename": "msdyn_EssWorkdayRuntime"}
        ],
    )
    state = store.merge_section(
        "scope",
        {"workdayTenant": "contoso_impl"},
    )

    handoff = contracts.build_entra_handoff(
        state,
        {
            "directoryDisplayName": "Contoso",
            "applications": [
                {
                    "displayName": "Workday exact",
                    "appId": "44444444-4444-4444-4444-444444444444",
                    "objectId": "55555555-5555-5555-5555-555555555555",
                    "servicePrincipalId": (
                        "66666666-6666-6666-6666-666666666666"
                    ),
                    "identifierUris": [
                        "http://www.workday.com/contoso_impl"
                    ],
                }
            ]
        },
    )

    assert handoff["scope"]["entraTenantId"] == "tenant-id"


def test_connections_reuses_existing_package_without_install(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username="maker@example.com",
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=lambda *_args, **_kwargs: [
            {"uniquename": "msdyn_EssWorkdayRuntime"}
        ],
    )
    for phase_id in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    installer_calls = []

    result = preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=lambda *_args, **_kwargs: [
            {"uniquename": "msdyn_EssWorkdayRuntime"}
        ],
        installer=lambda *_args, **_kwargs: installer_calls.append(True),
    )

    assert installer_calls == []
    assert result["requiresApproval"] is False
    assert result["package"]["action"] == "unchanged"
    assert (
        store.load()["phases"]["connections"]["completedActions"]
        == ["verify-package"]
    )


def test_connections_installs_and_reverifies_with_same_account(
    tmp_path: Path,
) -> None:
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    installed = False

    def query(*_args, **_kwargs):
        return (
            [{"uniquename": "msdyn_EssWorkdayRuntime"}]
            if installed
            else []
        )

    preflight_result = preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username="maker@example.com",
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=query,
    )
    assert preflight_result["package"]["action"] == "deferred"
    assert preflight_result["status"]["nextPhaseId"] == "entra"
    import workday_connect_model as model

    for phase_id in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    plan_result = preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=query,
    )
    assert plan_result["requiresApproval"] is True
    assert plan_result["plan"]["scope"]["agent"] == {
        "slug": "ess-hr",
        "botId": BOT_ID,
        "schemaName": "gptagent_copilotforemployeeselfservicehr",
    }
    assert store.status()["nextPhaseId"] == "connections"
    _state, approved_hash = store.approve_plan(
        "connections",
        plan_result["plan"],
    )

    def installer(*_args, **kwargs):
        nonlocal installed
        installed = True
        return {
            "schemaName": "msdyn_EssWorkdayRuntime",
            "authenticatedAccount": kwargs["preferred_username"],
        }

    result = preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=query,
        installer=installer,
        approved_install_hash=approved_hash,
        plan_verifier=lambda plan, value: store.verify_plan(
            "connections",
            plan,
            value,
        ),
    )

    assert result["package"]["action"] == "installed"
    assert (
        store.load()["operators"]["powerPlatformMaker"]["credentialStores"][
            "pac"
        ]
        == "verified"
    )


def test_preflight_reuses_persisted_maker_identity(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "operators",
        {
            "powerPlatformMaker": {
                "username": "maker@example.com",
                "tenantId": "tenant-id",
            }
        },
    )
    observed = {}

    def token_provider(_url, *, preferred_username):
        observed["preferred"] = preferred_username
        return "token"

    preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username=None,
        store=store,
        token_provider=token_provider,
        identity_provider=lambda _token, *, preferred_username: {
            "username": preferred_username,
            "tenantId": "tenant-id",
        },
        query=lambda *_args, **_kwargs: [
            {"uniquename": "msdyn_EssWorkdayRuntime"}
        ],
    )

    assert observed["preferred"] == "maker@example.com"


def test_connections_apply_reuses_recorded_maker_identity(
    tmp_path: Path,
) -> None:
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    installed = False

    def query(*_args, **_kwargs):
        return (
            [{"uniquename": "msdyn_EssWorkdayRuntime"}]
            if installed
            else []
        )

    preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username="maker@example.com",
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=query,
    )
    import workday_connect_model as model

    for phase_id in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    plan_result = preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=query,
    )
    _state, approved_hash = store.approve_plan(
        "connections",
        plan_result["plan"],
    )
    observed = {}

    def token_provider(_url, *, preferred_username):
        observed["preferred"] = preferred_username
        return "token"

    def installer(*_args, **kwargs):
        nonlocal installed
        installed = True
        return {
            "schemaName": "msdyn_EssWorkdayRuntime",
            "authenticatedAccount": kwargs["preferred_username"],
        }

    preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=token_provider,
        identity_provider=lambda _token, *, preferred_username: {
            "username": preferred_username,
            "tenantId": "tenant-id",
        },
        query=query,
        installer=installer,
        approved_install_hash=approved_hash,
        plan_verifier=lambda plan, value: store.verify_plan(
            "connections",
            plan,
            value,
        ),
    )

    assert observed["preferred"] == "maker@example.com"


def test_preflight_identity_mismatch_is_structured(tmp_path: Path) -> None:
    import workday_connect_auth as auth
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()

    def mismatch(_token, *, preferred_username):
        raise auth.WorkdayConnectIdentityError(
            "Dataverse authentication used a different account from the "
            "selected Environment Maker."
        )

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="different account",
    ):
        preflight.run_preflight(
            tmp_path,
            dataverse_url=ENV_URL,
            maker_username="maker@example.com",
            store=store,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=mismatch,
            query=lambda *_args, **_kwargs: [],
        )


def test_connections_rejects_unproven_pac_account(tmp_path: Path) -> None:
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    preflight.run_preflight(
        tmp_path,
        dataverse_url=ENV_URL,
        maker_username="maker@example.com",
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=lambda *_args, **_kwargs: [],
    )
    import workday_connect_model as model

    for phase_id in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    plan_result = preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        query=lambda *_args, **_kwargs: [],
    )
    _state, approved_hash = store.approve_plan(
        "connections",
        plan_result["plan"],
    )

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="did not prove",
    ):
        preflight.prepare_connections_package(
            tmp_path,
            store=store,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=lambda *_args, **_kwargs: {
                "username": "maker@example.com",
                "tenantId": "tenant-id",
            },
            query=lambda *_args, **_kwargs: [],
            installer=lambda *_args, **_kwargs: {
                "schemaName": "msdyn_EssWorkdayRuntime",
                "authenticatedAccount": "other@example.com",
            },
            approved_install_hash=approved_hash,
            plan_verifier=lambda plan, value: store.verify_plan(
                "connections",
                plan,
                value,
            ),
        )


def test_preflight_rejects_supplied_url_not_proven_for_environment(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight

    _write_foundation(tmp_path)

    with pytest.raises(
        preflight.WorkdayConnectPreflightError,
        match="does not match",
    ):
        preflight.resolve_target(
            tmp_path,
            dataverse_url="https://wrong.crm.dynamics.com",
            state=model.default_state(),
            pac_resolver=lambda: Path("pac.exe"),
            pac_runner=lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "EnvironmentId": "agent-environment",
                        "OrgUrl": ENV_URL,
                    }
                ),
                stderr="",
            ),
        )


def test_repeated_preflight_preserves_verified_pac_evidence(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_preflight as preflight
    import workday_connect_store as store_module

    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = store_module.WorkdayConnectStore(tmp_path)
    installed = False

    def query(*_args, **_kwargs):
        return (
            [{"uniquename": "msdyn_EssWorkdayRuntime"}]
            if installed
            else []
        )

    common_kwargs = {
        "dataverse_url": ENV_URL,
        "maker_username": "maker@example.com",
        "store": store,
        "token_provider": lambda *_args, **_kwargs: "token",
        "identity_provider": lambda *_args, **_kwargs: {
            "username": "maker@example.com",
            "tenantId": "tenant-id",
        },
        "query": query,
    }
    preflight.run_preflight(tmp_path, **common_kwargs)
    for phase_id in ("entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    plan_result = preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=common_kwargs["token_provider"],
        identity_provider=common_kwargs["identity_provider"],
        query=query,
    )
    _state, approved_hash = store.approve_plan(
        "connections",
        plan_result["plan"],
    )

    def installer(*_args, **kwargs):
        nonlocal installed
        installed = True
        return {
            "schemaName": "msdyn_EssWorkdayRuntime",
            "authenticatedAccount": kwargs["preferred_username"],
        }

    preflight.prepare_connections_package(
        tmp_path,
        store=store,
        token_provider=common_kwargs["token_provider"],
        identity_provider=common_kwargs["identity_provider"],
        query=query,
        installer=installer,
        approved_install_hash=approved_hash,
        plan_verifier=lambda plan, value: store.verify_plan(
            "connections",
            plan,
            value,
        ),
    )

    result = preflight.run_preflight(
        tmp_path,
        **common_kwargs,
    )

    assert result["operator"]["credentialStores"]["pac"] == "verified"
    assert store.load()["phases"]["entra"]["status"] == "complete"
