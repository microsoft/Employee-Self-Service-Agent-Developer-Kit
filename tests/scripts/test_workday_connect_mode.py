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
from tests.mocks.agentbuilder_connectivity import (
    agent as native_agent, dialog_component_change, dialog_components, workday_mode_topics,
)
from workday_connect_store import WorkdayConnectStore, WorkdayConnectStoreError
from tests.scripts.test_workday_connect_preflight import (
    BOT_ID, ENV_URL, _write_foundation,
)

SCHEMA = "gptagent_copilotforemployeeselfservicehr"
MAKER = "maker@example.com"


def _components(schemas, status="Active"):
    return dialog_components([
        dialog_component_change(schema_name=name, status=status) for name in schemas
    ])


@pytest.mark.parametrize("mode", ["hybrid", "non-hybrid"])
@pytest.mark.parametrize("status", ["Active", "Inactive"])
def test_classification_uses_exact_system_topic_presence(mode, status):
    schemas = workday_mode_topics(SCHEMA, mode)
    inventory = _components(schemas, status)
    inventory.update({"flows": {}, "workflowCount": 99, "packages": ["msdyn_EssWorkdayRuntime"]})
    assert modes.classify_dev_topics(inventory, agent_id=BOT_ID, schema_name=SCHEMA) == {
        "mode": mode, "topicSchemas": schemas,
    }


@pytest.mark.parametrize("schemas", [
    [],
    workday_mode_topics(SCHEMA)[:1],
    workday_mode_topics(SCHEMA)[1:],
    workday_mode_topics(SCHEMA) + workday_mode_topics(SCHEMA, "hybrid"),
    workday_mode_topics(SCHEMA)[:1] + workday_mode_topics(SCHEMA, "hybrid"),
    workday_mode_topics(SCHEMA, "hybrid") * 2,
    workday_mode_topics(SCHEMA) * 2,
    workday_mode_topics("other"),
    [f"{SCHEMA}.topic.WorkdaySystemGetRESTExecution"],
    [f"{SCHEMA}.topic.NotWorkdaySystemGetCommonExecution"],
])
def test_missing_partial_duplicate_or_conflicting_markers_are_unknown(schemas):
    with pytest.raises(modes.WorkdayConnectModeError):
        modes.classify_dev_topics(_components(schemas), agent_id=BOT_ID, schema_name=SCHEMA)


@pytest.mark.parametrize("payload", [
    None, [], {}, {"botComponentChanges": None}, {"botComponentChanges": {}},
    {"botComponentChanges": [None]}, {"botComponentChanges": [{"component": None}]},
    _components([""]), _components([f"{SCHEMA}.topic.WorkdaySystemGetCommonExecution"]) | {
        "botComponentChanges": [{"component": {"$kind": "DialogComponent", "schemaName": None}}],
    },
])
def test_malformed_topic_inventory_is_unknown(payload):
    with pytest.raises(modes.WorkdayConnectModeError):
        modes.classify_dev_topics(payload, agent_id=BOT_ID, schema_name=SCHEMA)


def test_malformed_component_cannot_hide_a_conflicting_mode_marker():
    payload = _components(workday_mode_topics(SCHEMA, "hybrid"))
    malformed = dialog_component_change(schema_name=workday_mode_topics(SCHEMA)[0])
    malformed["component"].pop("$kind")
    payload["botComponentChanges"].append(malformed)
    with pytest.raises(modes.WorkdayConnectModeError, match="without a kind"):
        modes.classify_dev_topics(payload, agent_id=BOT_ID, schema_name=SCHEMA)


def test_topics_from_a_different_agent_are_not_accepted():
    payload = _components(workday_mode_topics(SCHEMA))
    payload["botComponentChanges"][0]["component"]["parentBotId"] = (
        "00000000-0000-4000-8000-000000000002"
    )
    with pytest.raises(modes.WorkdayConnectModeError, match="different agent"):
        modes.classify_dev_topics(payload, agent_id=BOT_ID, schema_name=SCHEMA)


@pytest.fixture
def native_read():
    cassette = Path(__file__).parents[1] / "fixtures" / "cassettes" / "agentbuilder_readiness.yaml"
    interactions = yaml.safe_load(cassette.read_text(encoding="utf-8"))["interactions"]
    return [
        row for row in interactions if "/minimalBots/api/" in row["request"]["uri"]
    ]


def _reader_kwargs(native_read):
    from agentbuilder import derive_environment_host

    metadata = json.loads(native_read[0]["response"]["body"]["string"])
    return {
        "agent": {"botId": metadata["botId"], "schemaName": SCHEMA},
        "environment_id": "00000000-0000-0000-0000-000000000000",
        "tenant_id": "00000000-0000-0000-0000-000000002222",
        "ring": "test", "maker_username": MAKER,
        "foundation": {"powerPlatformApiEndpoint": derive_environment_host(
            "00000000-0000-0000-0000-000000000000", "test",
        )},
    }


@responses.activate
def test_native_reader_replays_captured_agent_and_components_without_configure(tmp_path, native_read):
    kwargs = _reader_kwargs(native_read)
    calls = []

    def authenticate(ring, **options):
        calls.append((ring, options))
        return "native-test-token", kwargs["tenant_id"], MAKER

    # Preserve captured methods, paths and bodies; use the SDK's current version query.
    from agentbuilder import DEFAULT_API_VERSION, NATIVE_ALM_API_VERSION

    uris = []
    for row in native_read:
        uri = row["request"]["uri"].replace(
            urlsplit(row["request"]["uri"]).netloc,
            urlsplit(kwargs["foundation"]["powerPlatformApiEndpoint"]).netloc,
        )
        version = NATIVE_ALM_API_VERSION if row["request"]["method"] == "POST" else DEFAULT_API_VERSION
        uri = urlsplit(uri)._replace(query=f"api-version={version}").geturl()
        uris.append(uri)
        responses.add(
            row["request"]["method"], uri,
            json=json.loads(row["response"]["body"]["string"]), status=200,
        )
    # The unmodified captured agent has no Workday mode markers, not an empty-flow native template.
    with pytest.raises(modes.WorkdayConnectModeError, match="missing, incomplete, or conflicting"):
        modes.read_dev_template_mode(tmp_path, **kwargs, authenticator=authenticate)
    assert [call.request.url for call in responses.calls] == uris
    assert [call.request.method for call in responses.calls] == ["GET", "POST"]
    assert json.loads(responses.calls[1].request.body) == {}
    assert calls == [("test", {
        "cache_path": tmp_path / ".local" / ".agentbuilder_token_cache.bin",
        "account_hint": MAKER, "return_account_identity": True,
        "require_account_identity": True, "emit_account_identity": False,
    })]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["hybrid", "non-hybrid"])
def test_native_reader_classifies_captured_component_shape(tmp_path, native_read, mode):
    kwargs = _reader_kwargs(native_read)
    selected_id = kwargs["agent"]["botId"]
    metadata = {**native_agent(), "botId": selected_id}
    client = SimpleNamespace(
        get_agent=lambda selected: metadata if selected == selected_id else pytest.fail("Wrong agent"),
        fetch_components=lambda selected: _components(workday_mode_topics(SCHEMA, mode))
        if selected == selected_id else pytest.fail("Wrong agent"),
    )
    result = modes.read_dev_template_mode(
        tmp_path, **kwargs,
        authenticator=lambda *_a, **_kw: ("token", kwargs["tenant_id"], MAKER),
        client_factory=lambda *_a, **_kw: client,
    )
    assert result == {
        "mode": mode, "topicSchemas": workday_mode_topics(SCHEMA, mode),
        "identity": {"username": MAKER, "tenantId": kwargs["tenant_id"]},
    }


@pytest.mark.parametrize("change", [
    {"realm": "Test"}, {"realm": "Prod"}, {"realm": None},
    {"botId": "00000000-0000-4000-8000-000000000002"},
    {"botId": "invalid"}, {"schemaName": "other"},
])
def test_reader_rejects_wrong_agent_or_realm_before_fetching_topics(tmp_path, native_read, change):
    kwargs = _reader_kwargs(native_read)
    client = SimpleNamespace(
        get_agent=lambda _selected: {**native_agent(), "botId": kwargs["agent"]["botId"], **change},
        fetch_components=lambda *_a: pytest.fail("No component read expected"),
    )
    with pytest.raises(modes.WorkdayConnectModeError):
        modes.read_dev_template_mode(
            tmp_path, **kwargs,
            authenticator=lambda *_a, **_kw: ("token", kwargs["tenant_id"], MAKER),
            client_factory=lambda *_a, **_kw: client,
        )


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
        "mode": mode, "topicSchemas": workday_mode_topics(SCHEMA, mode),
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
        "mode": "non-hybrid", "topicSchemas": workday_mode_topics(SCHEMA), "realm": "dev",
        "agentId": BOT_ID, "schemaName": SCHEMA, "environmentId": "agent-environment",
        "tenantId": "tenant-id", "ring": "prod", "makerUsername": MAKER,
    }
    _run(tmp_path)
    assert len(observed) == 2
    WorkdayConnectStore(tmp_path).require_supported_template_mode()
    WorkdayConnectStore(tmp_path).require_supported_template_mode(phase_id="maker-validation")
    WorkdayConnectStore(tmp_path).require_supported_template_mode(phase_id="connections")
    WorkdayConnectStore(tmp_path).require_supported_template_mode(phase_id="runtime")
    with pytest.raises(preflight.WorkdayConnectPreflightError, match="Complete the Microsoft Entra"):
        preflight.prepare_connections_package(tmp_path, token_provider=_forbidden, installer=_forbidden)


@pytest.mark.parametrize("mode", ["hybrid", "non-hybrid"])
def test_first_start_mode_inspection_precedes_briefing_without_advancing_preflight(
    tmp_path, monkeypatch, capsys, mode,
):
    import workday_connect as controller

    _write_foundation(tmp_path)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    before = copy.deepcopy(store.load()["phases"])
    monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe(mode))
    monkeypatch.setattr(preflight, "resolve_target", _forbidden)
    monkeypatch.setattr(preflight, "check_prerequisites", _forbidden)
    monkeypatch.setattr(controller, "_ensure_migration_baseline", _forbidden)
    monkeypatch.setattr(controller, "_run_profile_gate", _forbidden)
    monkeypatch.setattr(controller.sys, "argv", [
        "workday_connect.py", "--root", str(tmp_path), "preflight", "--template-mode-only",
    ])
    controller.main()
    result = json.loads(capsys.readouterr().out.split(controller.RESULT_MARKER)[1])
    assert result["templateMode"] == mode and result["detectionOnly"]
    assert result["status"]["nextPhaseId"] == "preflight"
    assert not result.get("lifecycleComplete")
    assert store.load()["phases"] == before
    assert store.load()["scope"] == {}
    assert store.load()["templateMode"]["mode"] == mode


@pytest.mark.parametrize("non_hybrid", [False, True])
@pytest.mark.parametrize("phase", ["preflight", "connections"])
def test_phase_summary_only_omits_inapplicable_dataverse_details(non_hybrid, phase):
    from workday_connect_model import PHASE_BY_ID, default_state, next_phase_summary

    state = default_state()
    if non_hybrid:
        state["templateMode"] = {"mode": "non-hybrid"}
    if phase == "connections":
        for previous in ("preflight", "entra", "workday-admin"):
            state["phases"][previous]["status"] = "complete"
    native = {
        "preflight": [
            "Confirm the selected ESS HR agent, Power Platform environment, and maker account.",
            "Reuse setup-complete capacity evidence.",
        ],
        "connections": [
            "Find or guide creation of the Workday connection in the selected environment.",
            "Use the verified Workday values and confirm the connection is live before runtime configuration.",
        ],
    }
    expected = native[phase] if non_hybrid else list(PHASE_BY_ID[phase].what_happens)
    assert next_phase_summary(state)["whatHappens"] == expected


def test_first_start_guide_classifies_before_the_roadmap():
    guide = (
        Path(preflight.__file__).parents[1]
        / "src" / "skills" / "connect" / "workday" / "SKILL.md"
    ).read_text(encoding="utf-8")
    presentation = guide.split("### Choose the presentation for the verified realm", 1)[1]
    inspection = presentation.split("- **First Development start:**", 1)[0]
    normalized = " ".join(inspection.split())
    assert "no `templateMode` in status" in normalized
    assert "before showing the opening briefing, role table, or phase question" in normalized
    assert "preflight --template-mode-only" in inspection
    assert "Reread `status`" in normalized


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


def test_non_hybrid_cli_keeps_runtime_prerequisite_for_maker_validation(tmp_path, monkeypatch, capsys):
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
        monkeypatch.setattr(controller, "_ensure_migration_baseline", lambda *_a: None)
        (tmp_path / "unused.json").write_text(json.dumps({
            "testUserCategory": "maker", "outcome": "passed",
            "timestamp": "2026-06-01T10:00:00Z",
        }), encoding="utf-8")
        monkeypatch.setattr(controller, "_run_final_readiness", _forbidden)
        with pytest.raises(SystemExit) as raised:
            controller.main()
        assert raised.value.code == 1
        assert "runtime" in capsys.readouterr().err.lower()
        assert store.load()["phases"]["runtime"] == before["runtime"]
        assert "maker-smoke-test" not in store.load()["phases"]["maker-validation"]["completedActions"]


def test_saved_hybrid_mode_cannot_be_borrowed_for_another_dev_agent(tmp_path):
        store = WorkdayConnectStore(tmp_path)
        store.initialize()
        store.merge_section("scope", {
            "agent": {"botId": BOT_ID, "schemaName": SCHEMA},
            "environmentId": "environment-id", "entraTenantId": "tenant-id", "ring": "prod",
        })
        record = {
            "mode": "hybrid", "topicSchemas": workday_mode_topics(SCHEMA, "hybrid"), "realm": "dev", "agentId": BOT_ID,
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
@pytest.mark.parametrize("mode", ["hybrid", "non-hybrid"])
def test_promotion_retains_dev_mode_without_reclassification(tmp_path, monkeypatch, realm, mode):
        from tests.scripts.test_workday_connect_realms import (
            _identity, _record_dev, TEST_AGENT_ID, TEST_ENVIRONMENT_ID, TEST_URL,
        )

        _write_foundation(tmp_path)
        store = WorkdayConnectStore(tmp_path)
        store.initialize()
        _record_dev(store)
        store.merge_section("operators", {"powerPlatformMaker": {"username": MAKER}})
        scope = store.load()["scope"]
        record = {
            "mode": mode, "topicSchemas": workday_mode_topics(scope["agent"]["schemaName"], mode), "realm": "dev",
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


def test_native_mode_allows_rediscovery_but_not_work_on_incomplete_promoted_identity(tmp_path, monkeypatch):
        from tests.scripts.test_workday_connect_realms import _record_dev

        store = WorkdayConnectStore(tmp_path)
        store.initialize()
        _record_dev(store)
        dev_scope = copy.deepcopy(store.load()["scope"])
        state = store.load()
        state["operators"] = {"powerPlatformMaker": {"username": MAKER}}
        state["templateMode"] = {
            "mode": "non-hybrid",
            "topicSchemas": workday_mode_topics(dev_scope["agent"]["schemaName"]), "realm": "dev",
            "agentId": dev_scope["agent"]["botId"], "schemaName": dev_scope["agent"]["schemaName"],
            "environmentId": dev_scope["environmentId"], "tenantId": dev_scope["entraTenantId"],
            "ring": dev_scope["ring"], "makerUsername": MAKER,
        }
        state["activeTargetRealm"] = "test"
        state["targets"]["test"] = {"identity": {}}
        monkeypatch.setattr(store, "load", lambda: state)
        store.require_supported_template_mode()
        with pytest.raises(WorkdayConnectStoreError, match="promoted target"):
            store.require_supported_template_mode(phase_id="maker-validation")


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
                "mode": "hybrid", "topicSchemas": workday_mode_topics(SCHEMA, "hybrid"), "realm": "dev",
                "agentId": BOT_ID, "schemaName": SCHEMA, "environmentId": "environment-id",
                "tenantId": "tenant-id", "ring": "prod", "makerUsername": MAKER,
                **changes,
            })
        assert "templateMode" not in store.load()


@pytest.mark.parametrize("ready", [False, True])
def test_non_hybrid_does_not_convert_existing_hybrid_progress(tmp_path, monkeypatch, ready):
    _write_foundation(tmp_path, dataverse_url=ENV_URL)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "agent": {"botId": BOT_ID, "schemaName": SCHEMA},
        "environmentId": "agent-environment", "entraTenantId": "tenant-id", "ring": "prod",
    })
    store.merge_section("operators", {
        "powerPlatformMaker": {"username": MAKER, "tenantId": "tenant-id"},
    })
    store.complete_action("preflight", "verify-target", evidence={"outcome": "passed"})
    store.set_phase_status("preflight", "complete")
    if ready:
        from workday_connect_model import PHASE_REQUIRED_ACTIONS
        from tests.scripts.test_workday_connect_store import _complete_phase

        for phase in ("entra", "workday-admin", "connections", "runtime", "maker-validation"):
            _complete_phase(store, phase, set(PHASE_REQUIRED_ACTIONS[phase]))
        assert store.status()["status"] == "ready"
    before = copy.deepcopy(store.load())
    monkeypatch.setattr(preflight, "read_dev_template_mode", lambda *_a, **_kw: _observe("non-hybrid"))
    for _attempt in range(2):
        with pytest.raises(preflight.WorkdayConnectPreflightError, match="hybrid progress"):
            _run(tmp_path, store=store)
        assert store.load()["phases"] == before["phases"]
        assert store.load()["scope"] == before["scope"]
        assert store.status()["continuationBlocked"]
        assert store.status()["status"] != "ready"
        assert "hybrid progress" in store.status()["blocker"]["summary"]
        for phase in (None, "runtime", "maker-validation"):
            with pytest.raises(WorkdayConnectStoreError, match="hybrid progress"):
                store.require_supported_template_mode(phase_id=phase)


def test_hybrid_mode_metadata_preserves_ready_and_validation_fingerprints(tmp_path):
    from tests.scripts.test_workday_connect_store import _address_recovery_target
    from workday_connect_flightcheck import validation_input_fingerprint

    store, _identity = _address_recovery_target(tmp_path, fully_complete=True)
    store._mutate(lambda state: state["scope"]["agent"].update({"schemaName": SCHEMA}))
    before = store.load()
    fingerprint = validation_input_fingerprint(before, "workday-da:setup-readiness")
    scope = before["scope"]
    store.record_template_mode({
        "mode": "hybrid", "topicSchemas": workday_mode_topics(SCHEMA, "hybrid"), "realm": "dev",
        "agentId": scope["agent"]["botId"], "schemaName": scope["agent"]["schemaName"],
        "environmentId": scope["environmentId"], "tenantId": scope["entraTenantId"],
        "ring": scope["ring"], "makerUsername": MAKER,
    })
    after = store.load()
    assert before["status"] == after["status"] == "ready"
    assert before["phases"] == after["phases"]
    assert validation_input_fingerprint(after, "workday-da:setup-readiness") == fingerprint
    store.require_supported_template_mode()


@pytest.mark.parametrize("realm", ["dev", "test", "prod"])
def test_native_phase_summary_describes_only_applicable_operations(realm):
    from workday_connect_model import default_state, next_phase_summary

    state = default_state()
    state["templateMode"] = {"mode": "non-hybrid"}
    state["activeTargetRealm"] = realm
    preflight = " ".join(next_phase_summary(state)["whatHappens"])
    assert "Dataverse" not in preflight and "package" not in preflight
    for phase in ("preflight", "entra", "workday-admin", "connections"):
        state["phases"][phase]["status"] = "complete"
    runtime = " ".join(next_phase_summary(state)["whatHappens"])
    assert "flows" not in runtime and "permissions" not in runtime
    if realm != "dev":
        assert "read-only" in runtime
        assert "enable the Workday topics" not in runtime
    else:
        assert "enable the Workday topics" in runtime


@pytest.mark.parametrize("mode", ["hybrid", "non-hybrid"])
def test_flow_derived_records_remain_loadable_but_cannot_authorize_continuation(tmp_path, mode):
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    legacy = {
        "mode": mode, "flowCount": 0 if mode == "non-hybrid" else 1, "realm": "dev",
        "agentId": BOT_ID, "schemaName": SCHEMA, "environmentId": "environment-id",
        "tenantId": "tenant-id", "ring": "prod", "makerUsername": MAKER,
    }
    store._mutate(lambda state: state.update(templateMode=legacy))
    before = store.load()
    with pytest.raises(WorkdayConnectStoreError, match="fresh Dev system-topic inspection"):
        store.require_supported_template_mode()
    assert store.status()["continuationBlocked"]
    assert store.load() == before
