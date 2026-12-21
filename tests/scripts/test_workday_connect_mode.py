# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Dev-only mode detection and mode-scoped Connect Preflight."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from urllib.parse import urlsplit
from types import SimpleNamespace

import pytest
import responses
import yaml

import workday_connect_mode as modes
import workday_connect_preflight as preflight
from workday_connect_store import WorkdayConnectStore, WorkdayConnectStoreError
from tests.scripts.test_workday_connect_preflight import (
    BOT_ID, ENV_URL, _write_foundation,
)

SCHEMA = "gptagent_copilotforemployeeselfservicehr"
MAKER = "maker@example.com"


def _configuration(flows):
    return {"realm": "Dev", "cdsBotId": BOT_ID, "schemaName": SCHEMA, "flows": flows}


@pytest.mark.parametrize("flows,expected", [({}, "non-hybrid"), ({"flow": {}}, "hybrid")])
def test_classification_uses_only_explicit_dev_flows(flows, expected):
    configuration = _configuration(flows)
    configuration.update({"workflowCount": 99, "packages": ["msdyn_EssWorkdayRuntime"]})
    assert modes.classify_dev_configuration(
        configuration, agent_id=BOT_ID, schema_name=SCHEMA,
    ) == {"mode": expected, "flowCount": len(flows)}


@pytest.mark.parametrize("change", [
    {"flows": None}, {"flows": []}, {"flows": ""}, {"flows": 0},
    {"realm": "Test"}, {"realm": "Prod"}, {"realm": None},
    {"cdsBotId": "00000000-0000-4000-8000-000000000002"},
    {"cdsBotId": "invalid"}, {"schemaName": "other"}, {"schemaName": None},
])
def test_unknown_configuration_is_not_treated_as_flowless(change):
    with pytest.raises(modes.WorkdayConnectModeError):
        modes.classify_dev_configuration(
            {**_configuration({}), **change}, agent_id=BOT_ID, schema_name=SCHEMA,
        )


@pytest.mark.parametrize("configuration", [None, [], {}, {"realm": "Dev", "cdsBotId": BOT_ID, "schemaName": SCHEMA}])
def test_missing_configuration_or_flows_is_unknown(configuration):
    with pytest.raises(modes.WorkdayConnectModeError):
        modes.classify_dev_configuration(configuration, agent_id=BOT_ID, schema_name=SCHEMA)


@pytest.fixture
def native_read():
    cassette = Path(__file__).parents[1] / "fixtures" / "cassettes" / "agentbuilder_readiness.yaml"
    interactions = yaml.safe_load(cassette.read_text(encoding="utf-8"))["interactions"]
    return next(row for row in interactions if "/configure?" in row["request"]["uri"])


def _reader_kwargs(native_read):
    from agentbuilder import derive_environment_host

    configuration = json.loads(native_read["response"]["body"]["string"])
    return {
        "agent": {"botId": configuration["cdsBotId"], "schemaName": configuration["schemaName"]},
        "environment_id": "00000000-0000-0000-0000-000000000000",
        "tenant_id": "00000000-0000-0000-0000-000000002222",
        "ring": "test", "maker_username": MAKER,
        "foundation": {"powerPlatformApiEndpoint": derive_environment_host(
            "00000000-0000-0000-0000-000000000000", "test",
        )},
    }


@responses.activate
def test_native_reader_replays_captured_dev_configuration(tmp_path, native_read):
    kwargs = _reader_kwargs(native_read)
    calls = []

    def authenticate(ring, **options):
        calls.append((ring, options))
        return "native-test-token", kwargs["tenant_id"], MAKER

    # Normalize only the cassette's redacted host; preserve its endpoint and body.
    uri = native_read["request"]["uri"].replace(
        urlsplit(native_read["request"]["uri"]).netloc,
        urlsplit(kwargs["foundation"]["powerPlatformApiEndpoint"]).netloc,
    )
    responses.add(
        responses.GET, uri,
        json=json.loads(native_read["response"]["body"]["string"]), status=200,
    )
    result = modes.read_dev_template_mode(tmp_path, **kwargs, authenticator=authenticate)
    assert result == {
        "mode": "non-hybrid", "flowCount": 0,
        "identity": {"username": MAKER, "tenantId": kwargs["tenant_id"]},
    }
    assert len(responses.calls) == 1
    assert responses.calls[0].request.url == uri
    assert calls == [("test", {
        "cache_path": tmp_path / ".local" / ".agentbuilder_token_cache.bin",
        "account_hint": MAKER, "return_account_identity": True,
        "require_account_identity": True, "emit_account_identity": False,
    })]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("tenant,maker", [
    ("00000000-0000-0000-0000-000000009999", MAKER),
    ("00000000-0000-0000-0000-000000002222", "other@example.com"),
    ("00000000-0000-0000-0000-000000002222", None),
])
def test_reader_rejects_wrong_identity_before_agent_read(tmp_path, native_read, tenant, maker):
    kwargs = _reader_kwargs(native_read)
    with pytest.raises(modes.WorkdayConnectModeError):
        modes.read_dev_template_mode(
            tmp_path, **kwargs,
            authenticator=lambda *_args, **_kw: ("test-token", tenant, maker),
            client_factory=lambda *_args, **_kw: pytest.fail("No agent API call expected"),
        )


def test_reader_rejects_wrong_environment_before_authentication(tmp_path, native_read):
    kwargs = _reader_kwargs(native_read)
    kwargs["environment_id"] = "00000000-0000-0000-0000-000000009999"
    with pytest.raises(modes.WorkdayConnectModeError, match="different environment"):
        modes.read_dev_template_mode(
            tmp_path, **kwargs,
            authenticator=lambda *_args, **_kw: pytest.fail("No sign-in expected"),
        )


def _observe(mode):
    return {
        "mode": mode, "flowCount": 0 if mode == "non-hybrid" else 1,
        "identity": {"username": MAKER, "tenantId": "tenant-id"},
    }


def _forbidden(*_args, **_kwargs):
    pytest.fail("Hybrid-only operation was called")


def _run(root, **kwargs):
    return preflight.run_preflight(
        root, dataverse_url=None, maker_username=MAKER,
        token_provider=_forbidden, query=_forbidden, pac_resolver=_forbidden,
        pac_runner=_forbidden, **kwargs,
    )


def test_non_hybrid_preflight_needs_no_dataverse_or_package(tmp_path, monkeypatch):
    _write_foundation(tmp_path)
    observed = []
    monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
    monkeypatch.setattr(preflight, "resolve_target", _forbidden)
    monkeypatch.setattr(preflight, "check_prerequisites", lambda _r, state, **_kw: observed.append(state) or [])
    result = _run(tmp_path, hybrid_baseline=_forbidden)
    state = WorkdayConnectStore(tmp_path).load()
    assert result["package"] == {"required": False, "action": "not-applicable"}
    assert result["scope"]["dataverseUrl"] == ""
    assert result["scope"]["packageFlavor"] is None
    assert result["operator"]["credentialStores"] == {"agentbuilder-msal": "verified"}
    assert {row["store"] for row in result["authenticationPlan"]}.isdisjoint({"pac", "dataverse-msal"})
    assert len(observed) == 1 and modes.is_non_hybrid(observed[0])
    assert state["phases"]["preflight"]["status"] == "complete"
    assert all(phase["status"] == "pending" for key, phase in state["phases"].items() if key != "preflight")
    assert state["status"] != "ready"
    assert result["status"]["templateMode"] == "non-hybrid"
    assert not result["status"]["continuationBlocked"]
    assert state["templateMode"] == {
        "mode": "non-hybrid", "flowCount": 0, "realm": "dev",
        "agentId": BOT_ID, "schemaName": SCHEMA, "environmentId": "agent-environment",
        "tenantId": "tenant-id", "ring": "prod", "makerUsername": MAKER,
    }
    _run(tmp_path)
    assert len(observed) == 2
    with pytest.raises(WorkdayConnectStoreError, match="through Runtime only"):
        WorkdayConnectStore(tmp_path).require_supported_template_mode()
    WorkdayConnectStore(tmp_path).require_supported_template_mode(phase_id="connections")
    WorkdayConnectStore(tmp_path).require_supported_template_mode(phase_id="runtime")
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="Complete the Microsoft Entra"):
        preflight.prepare_connections_package(tmp_path, token_provider=_forbidden, installer=_forbidden)


def test_unknown_mode_stops_before_dataverse_and_preserves_saved_progress(tmp_path, monkeypatch):
    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.complete_action("preflight", "verify-target", evidence={"outcome": "passed"})
    store.set_phase_status("preflight", "complete")
    before = copy.deepcopy(store.load()["phases"])

    def unavailable(*_args, **_kwargs):
        raise modes.WorkdayConnectModeError("Dev configuration is unavailable.")

    monkeypatch.setattr(preflight, "read_dev_template_mode", unavailable)
    monkeypatch.setattr(preflight, "resolve_target", _forbidden)
    monkeypatch.setattr(preflight, "check_prerequisites", _forbidden)
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="mode is unknown") as raised:
        _run(tmp_path, store=store)
    assert raised.value.suppress_blocker_persistence
    assert store.load()["phases"] == before
    assert store.load()["templateMode"]["mode"] == "unknown"
    with pytest.raises(WorkdayConnectStoreError, match="mode could not be established"):
        store.require_supported_template_mode()


def test_unknown_observation_never_falls_through_to_non_hybrid(tmp_path, monkeypatch):
    _write_foundation(tmp_path)
    monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: {"mode": "unknown"})
    monkeypatch.setattr(preflight, "resolve_target", _forbidden)
    monkeypatch.setattr(preflight, "check_prerequisites", _forbidden)
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="mode is unknown"):
        _run(tmp_path)
    assert WorkdayConnectStore(tmp_path).load()["scope"] == {}


@pytest.mark.parametrize("ready", [True, False])
def test_non_hybrid_controller_requires_shared_native_readiness(tmp_path, monkeypatch, ready):
        import workday_connect as controller

        _write_foundation(tmp_path)
        store = WorkdayConnectStore(tmp_path)
        monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
        monkeypatch.setattr(preflight, "check_prerequisites", lambda *_a, **_kw: [])
        monkeypatch.setattr(controller, "_ensure_migration_baseline", _forbidden)
        observed = []

        def gate(_store, profile):
            observed.append(profile)
            if not ready:
                raise WorkdayConnectStoreError("Native content is not ready.")

        monkeypatch.setattr(controller, "_run_profile_gate", gate)
        args = SimpleNamespace(root=str(tmp_path), dataverse_url=None, maker_username=MAKER)
        if ready:
            result = controller._preflight(args, store)
            assert result["verificationChecks"][-1]["name"] == "Selected agent availability and content readiness"
            assert store.load()["phases"]["preflight"]["status"] == "complete"
        else:
            with pytest.raises(WorkdayConnectStoreError, match="Native content"):
                controller._preflight(args, store)
            assert store.load()["phases"]["preflight"]["status"] != "complete"
        assert observed == ["workday-da:setup-readiness"]


def test_non_hybrid_cli_blocks_maker_validation_before_migration_or_flow_operations(tmp_path, monkeypatch, capsys):
        import workday_connect as controller

        _write_foundation(tmp_path)
        monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
        monkeypatch.setattr(preflight, "check_prerequisites", lambda *_a, **_kw: [])
        _run(tmp_path)
        store = WorkdayConnectStore(tmp_path)
        before = copy.deepcopy(store.load()["phases"])
        monkeypatch.setattr(controller.sys, "argv", [
            "workday_connect.py", "--root", str(tmp_path), "record-validation",
            "--evidence-file", str(tmp_path / "unused.json"),
        ])
        monkeypatch.setattr(controller, "_ensure_migration_baseline", _forbidden)
        monkeypatch.setitem(controller._COMMAND_HANDLERS, "record-validation", _forbidden)
        with pytest.raises(SystemExit) as raised:
            controller.main()
        assert raised.value.code == 1
        assert "through Runtime only" in capsys.readouterr().err
        assert store.load()["phases"] == before


def test_saved_hybrid_mode_cannot_be_borrowed_for_another_dev_agent(tmp_path):
        store = WorkdayConnectStore(tmp_path)
        store.initialize()
        store.merge_section("scope", {
            "agent": {"botId": BOT_ID, "schemaName": SCHEMA},
            "environmentId": "environment-id", "entraTenantId": "tenant-id", "ring": "prod",
        })
        record = {
            "mode": "hybrid", "flowCount": 1, "realm": "dev", "agentId": BOT_ID,
            "schemaName": SCHEMA, "environmentId": "other-environment",
            "tenantId": "tenant-id", "ring": "prod", "makerUsername": MAKER,
        }
        store.record_template_mode(record)
        with pytest.raises(WorkdayConnectStoreError, match="different Dev target"):
            store.require_supported_template_mode()
        store.merge_section("scope", {"environmentId": "new-environment"})
        assert "templateMode" not in store.load()


def test_native_readiness_contract_does_not_require_a_dataverse_url():
        from tests.scripts.test_workday_connect_flightcheck import _state, _contract, PROFILE
        from workday_connect_flightcheck import evaluate_contract

        state = _state()
        state["scope"]["dataverseUrl"] = ""
        state["scope"]["packageFlavor"] = None
        state["templateMode"] = {"mode": "non-hybrid"}
        contract = _contract()
        contract["requestedValidationContext"]["environmentUrl"] = ""
        contract["validationContext"]["environmentUrl"] = ""
        assert evaluate_contract(contract, state, PROFILE)["accepted"]


def test_non_hybrid_preflight_can_resume_after_temporary_unknown_mode(tmp_path, monkeypatch):
        _write_foundation(tmp_path)
        monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
        monkeypatch.setattr(preflight, "check_prerequisites", lambda *_a, **_kw: [])
        _run(tmp_path)
        store = WorkdayConnectStore(tmp_path)
        before = copy.deepcopy(store.load()["phases"])

        def unavailable(*_args, **_kwargs):
            raise modes.WorkdayConnectModeError("Dev configuration is temporarily unavailable.")

        monkeypatch.setattr(preflight, "read_dev_template_mode", unavailable)
        with pytest.raises(preflight.WorkdayConnectPreflightError, match="mode is unknown"):
            _run(tmp_path)
        assert store.load()["phases"] == before
        monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
        result = _run(tmp_path)
        assert result["status"]["templateMode"] == "non-hybrid"
        assert store.load()["phases"]["preflight"]["status"] == "complete"


@pytest.mark.parametrize("realm", ["test", "prod"])
def test_promotion_retains_dev_mode_without_reclassification(tmp_path, monkeypatch, realm):
        from tests.scripts.test_workday_connect_realms import (
            _identity, _record_dev, TEST_AGENT_ID, TEST_ENVIRONMENT_ID, TEST_URL,
        )

        _write_foundation(tmp_path)
        store = WorkdayConnectStore(tmp_path)
        store.initialize()
        _record_dev(store)
        scope = store.load()["scope"]
        record = {
            "mode": "hybrid", "flowCount": 1, "realm": "dev",
            "agentId": scope["agent"]["botId"], "schemaName": scope["agent"]["schemaName"],
            "environmentId": scope["environmentId"], "tenantId": scope["entraTenantId"],
            "ring": scope["ring"], "makerUsername": MAKER,
        }
        store.record_template_mode(record)
        store.complete_action("preflight", "verify-target", evidence={"outcome": "verified"})
        store.set_phase_status("preflight", "complete")
        store.record_target_discovery(
            realm, _identity(
                environment_id=TEST_ENVIRONMENT_ID, environment_url=TEST_URL,
                agent_id=TEST_AGENT_ID, commit_sha="abc123",
            ), ring="test",
        )
        store.activate_target(realm)
        before = copy.deepcopy(store.load()["phases"])
        monkeypatch.setattr(preflight, "read_dev_template_mode", _forbidden)
        store.require_supported_template_mode()
        with pytest.raises(preflight.WorkdayConnectPreflightError, match="for Development"):
            _run(tmp_path, store=store)
        assert store.load()["templateMode"] == record
        assert store.load()["activeTargetRealm"] == realm
        assert store.load()["phases"] == before


@pytest.mark.parametrize("changes", [
        {"mode": "non-hybrid", "flowCount": 1},
        {"mode": "hybrid", "flowCount": 0},
        {"flowCount": True}, {"realm": "test"}, {"agentId": ""},
        {"mode": "unknown", "flowCount": None},
])
def test_invalid_mode_evidence_cannot_be_persisted(tmp_path, changes):
        store = WorkdayConnectStore(tmp_path)
        store.initialize()
        with pytest.raises(modes.WorkdayConnectModeError):
            store.record_template_mode({
                "mode": "hybrid", "flowCount": 1, "realm": "dev",
                "agentId": BOT_ID, "schemaName": SCHEMA, "environmentId": "environment-id",
                "tenantId": "tenant-id", "ring": "prod", "makerUsername": MAKER,
                **changes,
            })
        assert "templateMode" not in store.load()


def test_non_hybrid_does_not_convert_existing_hybrid_progress(tmp_path, monkeypatch):
    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.complete_action("preflight", "verify-target", evidence={"outcome": "passed"})
    store.set_phase_status("preflight", "complete")
    before = copy.deepcopy(store.load())
    monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
    for _attempt in range(2):
        with pytest.raises(preflight.WorkdayConnectPreflightError, match="hybrid progress"):
            _run(tmp_path, store=store)
        assert store.load()["phases"] == before["phases"]
        assert store.load()["scope"] == before["scope"]


def test_hybrid_mode_metadata_preserves_ready_and_validation_fingerprints(tmp_path):
    from tests.scripts.test_workday_connect_store import _address_recovery_target
    from workday_connect_flightcheck import validation_input_fingerprint

    store, _identity = _address_recovery_target(tmp_path, fully_complete=True)
    store._mutate(lambda state: state["scope"]["agent"].update({"schemaName": SCHEMA}))
    before = store.load()
    fingerprint = validation_input_fingerprint(before, "workday-da:setup-readiness")
    scope = before["scope"]
    store.record_template_mode({
        "mode": "hybrid", "flowCount": 1, "realm": "dev",
        "agentId": scope["agent"]["botId"], "schemaName": scope["agent"]["schemaName"],
        "environmentId": scope["environmentId"], "tenantId": scope["entraTenantId"],
        "ring": scope["ring"], "makerUsername": MAKER,
    })
    after = store.load()
    assert before["status"] == after["status"] == "ready"
    assert before["phases"] == after["phases"]
    assert validation_input_fingerprint(after, "workday-da:setup-readiness") == fingerprint
    store.require_supported_template_mode()
