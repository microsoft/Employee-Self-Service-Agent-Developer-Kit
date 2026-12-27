from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
import base64
import json
import sys

import pytest
import requests
import responses


SCRIPTS = (
    Path(__file__).resolve().parents[2] / "solutions" / "ess-maker-skills" / "scripts"
)
sys.path.insert(0, str(SCRIPTS))

import workday_connect_runtime as runtime  # noqa: E402
from workday_connect_model import default_state, target_state_from_active  # noqa: E402
from tests.conftest import require_validated_mock  # noqa: E402
from tests.mocks import agentbuilder_connectivity as native  # noqa: E402


require_validated_mock(native)


BOT_ID = "11111111-1111-1111-1111-111111111111"
WORKDAY_CONNECTION = "22222222-2222-2222-2222-222222222222"
DATAVERSE_CONNECTION = "33333333-3333-3333-3333-333333333333"
TENANT_ID = "00000000-0000-0000-0000-000000004444"
BUSINESS_UNIT_ID = "44444444-4444-4444-4444-444444444444"
AUTHORIZATION_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
TEAM_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
TEAM_NAME = f"ESS DA HR Workday - Development - {BOT_ID}"


def _state():
    state = default_state()
    state["scope"].update(
        {
            "dataverseUrl": "https://org.crm.dynamics.com",
            "packageFlavor": "runtime",
            "ring": "prod",
            "agent": {"botId": BOT_ID},
        }
    )
    state["operators"]["powerPlatformMaker"] = {"username": "maker@contoso.com"}
    state["phases"]["connections"]["status"] = "complete"
    return state


def _connections():
    return {
        "value": [
            {
                "name": WORKDAY_CONNECTION,
                "properties": {
                    "apiId": "/providers/Microsoft.PowerApps/apis/shared_workdaysoap",
                    "displayName": "Workday",
                    "statuses": [{"status": "Connected"}],
                },
            },
            {
                "name": DATAVERSE_CONNECTION,
                "properties": {
                    "apiId": (
                        "/providers/Microsoft.PowerApps/apis/"
                        "shared_commondataserviceforapps"
                    ),
                    "displayName": "Dataverse",
                    "statuses": [{"status": "Connected"}],
                },
            },
        ]
    }


def _api_state(ring="test"):
    state = _state()
    state["scope"].update(
        {
            "environmentId": native.MOCK_ENV_ID,
            "entraTenantId": TENANT_ID,
            "ring": ring,
        }
    )
    return state


def _api_token(username="maker@contoso.com", tenant_id=TENANT_ID):
    claims = {"preferred_username": username, "tid": tenant_id}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"header.{payload.rstrip('=')}.signature"


def _no_pac():
    pytest.fail("PAC must not be used after a successful API response or identity mismatch")


def _native_connection_state(ring="test"):
    state = _api_state(ring)
    state["scope"].update(dataverseUrl="", packageFlavor=None)
    state["scope"]["agent"]["schemaName"] = "gptagent_copilotforemployeeselfservicehr"
    state["templateMode"] = {
        "mode": "non-hybrid",
        "topicSchemas": native.workday_mode_topics(state["scope"]["agent"]["schemaName"]),
        "realm": "dev",
        "agentId": BOT_ID, "schemaName": state["scope"]["agent"]["schemaName"],
        "environmentId": native.MOCK_ENV_ID, "tenantId": TENANT_ID,
        "ring": ring, "makerUsername": "maker@contoso.com",
    }
    return state


@pytest.mark.parametrize("ring", ["prod", "preprod", "test"])
@pytest.mark.parametrize("dataverse_state", ["absent", "connected", "disconnected", "ambiguous"])
@responses.activate
def test_non_hybrid_connections_need_only_workday_and_native_api(monkeypatch, ring, dataverse_state):
    state = _native_connection_state(ring)
    connections = _connections()["value"]
    if dataverse_state == "absent":
        connections = connections[:1]
    else:
        state["scope"].update(dataverseUrl="https://unused.crm.dynamics.com", packageFlavor="runtime")
        if dataverse_state == "disconnected":
            connections[1]["properties"]["statuses"] = [{"status": "Disconnected"}]
        elif dataverse_state == "ambiguous":
            connections.append({**deepcopy(connections[1]), "name": "another-dataverse"})
    before = deepcopy(state)
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_kw: _api_token())
    monkeypatch.setattr(runtime, "_require_shared_connection_selection", lambda *_a: pytest.fail("No shared package references"))
    response = native.list_connections(items=connections)
    response["url"] = response["url"].replace(
        native.MOCK_CONNECTIVITY_BASE,
        f"https://api.{'' if ring == 'prod' else ring + '.'}powerplatform.com",
    )
    responses.add(**response)
    evidence = runtime.verify_physical_connections(state, pac_resolver=_no_pac)
    assert evidence["connectionIds"] == {"workday": WORKDAY_CONNECTION}
    assert evidence["connections"] == [{"connector": "shared_workdaysoap", "displayName": "Workday"}]
    assert len(responses.calls) == 1 and responses.calls[0].request.method == "GET"
    assert state == before


@pytest.mark.parametrize("problem", ["missing", "disconnected", "ambiguous"])
@responses.activate
def test_non_hybrid_connections_still_require_one_connected_workday(monkeypatch, problem):
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_kw: _api_token())
    connections = _connections()["value"][:1]
    if problem == "missing":
        connections = []
    elif problem == "disconnected":
        connections[0]["properties"]["statuses"] = [{"status": "Disconnected"}]
    else:
        connections.append({**deepcopy(connections[0]), "name": "another-workday"})
    responses.add(**native.list_connections(items=connections))
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="exactly one connected shared_workdaysoap") as raised:
        runtime.verify_physical_connections(_native_connection_state(), pac_resolver=_no_pac)
    assert raised.value.details["connector"] == "shared_workdaysoap"


@pytest.mark.parametrize("change", ["maker", "tenant", "agent", "environment", "ring"])
def test_non_hybrid_connections_reject_stale_mode_before_discovery(monkeypatch, change):
    state = _native_connection_state()
    key = {"maker": "makerUsername", "tenant": "tenantId", "agent": "agentId",
           "environment": "environmentId", "ring": "ring"}[change]
    state["templateMode"][key] = "prod" if change == "ring" else "another-target"
    monkeypatch.setattr(runtime, "_api_connections", lambda *_a: pytest.fail("No discovery for stale mode"))
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="selected Dev target and maker"):
        runtime.verify_physical_connections(state, pac_resolver=_no_pac)


def test_non_hybrid_api_failure_never_falls_back_to_pac(monkeypatch):
    def unavailable(_context):
        raise runtime.AgentBuilderError("Connection discovery unavailable")
    monkeypatch.setattr(runtime, "_api_connections", unavailable)
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="PAC and Dataverse are not required") as raised:
        runtime.verify_physical_connections(_native_connection_state(), pac_resolver=_no_pac)
    assert raised.value.details["apiDiscoveryError"] == "Connection discovery unavailable"


def test_non_hybrid_rejects_mismatched_target_identity_before_discovery(monkeypatch):
    state = _native_connection_state()
    state["targets"]["dev"] = {"identity": {"environmentId": "another-environment"}}
    monkeypatch.setattr(runtime, "_api_connections", lambda *_a: pytest.fail("No discovery for another environment"))
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="selected Dev target and maker"):
        runtime.verify_physical_connections(state, pac_resolver=_no_pac)


@pytest.mark.parametrize("realm", ["dev", "test", "prod"])
def test_non_hybrid_runtime_summary_never_promises_hybrid_flow_operations(realm):
    from workday_connect_model import next_phase_summary

    state = _native_connection_state()
    state["activeTargetRealm"] = realm
    for phase in ("preflight", "entra", "workday-admin"):
        state["phases"][phase]["status"] = "complete"
    summary = next_phase_summary(state)
    assert summary["id"] == "runtime"
    assert summary["whatHappens"][0] == "Preview and approve the exact Workday runtime changes."
    if realm == "dev":
        assert summary["whatHappens"][1] == (
            "Bind connections, configure employee context, and enable the Workday topics."
        )
    else:
        assert "read-only" in summary["whatHappens"][1]
        assert "without editing promoted content" in summary["whatHappens"][1]
        assert "enable" not in summary["whatHappens"][1]
    assert summary["whatHappens"][2] == (
        "Reread the agent and preserve any remaining blocker for safe resume."
    )
    assert "flow" not in " ".join(summary["whatHappens"]).casefold()


def test_non_hybrid_rejects_dataverse_selection_and_unapproved_runtime_without_dataverse(monkeypatch):
    monkeypatch.setattr(runtime, "_api_connections", lambda *_a: pytest.fail("No API call expected"))
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="Dataverse connection is not applicable"):
        runtime.verify_physical_connections(_native_connection_state(), dataverse_connection_id=DATAVERSE_CONNECTION)
    monkeypatch.setattr(runtime, "_api_connections", lambda *_a: _connections()["value"])
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="requires an approved plan hash"):
        runtime.run_runtime_operation(
            _native_connection_state(), apply=True,
            token_provider=lambda *_a, **_kw: pytest.fail("No Dataverse sign-in"),
        )


@pytest.mark.parametrize("non_hybrid,installed,dataverse_present,realm", [
    (False, True, True, "dev"), (False, False, True, "dev"),
    (True, False, False, "dev"), (True, True, True, "dev"),
    (True, False, False, "test"), (True, True, True, "test"),
    (True, False, False, "prod"), (True, True, True, "prod"),
])
@responses.activate
def test_connections_cli_end_to_end_preserves_admins_and_confirms_live_selection(
    tmp_path, monkeypatch, capsys, non_hybrid, installed, dataverse_present, realm,
):
    """Exercise preparation, discovery failure/retry, preview, confirm and resume."""
    import workday_connect as controller
    import workday_connect_preflight as preflight
    from workday_connect_model import PHASE_REQUIRED_ACTIONS
    from workday_connect_store import WorkdayConnectStore
    from tests.scripts.test_workday_connect_store import _complete_phase

    state = _native_connection_state()
    scope = state["scope"]
    scope["workdayTenant"] = "contoso"
    if dataverse_present:
        scope.update(dataverseUrl="https://org.crm.dynamics.com", packageFlavor="runtime")
    if not non_hybrid:
        state["templateMode"].update(
            mode="hybrid",
            topicSchemas=native.workday_mode_topics(state["scope"]["agent"]["schemaName"], "hybrid"),
        )
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", scope)
    store.merge_section("operators", {
        "powerPlatformMaker": {
            "username": "maker@contoso.com", "tenantId": TENANT_ID,
            "credentialStores": {"agentbuilder-msal": "verified"},
        },
    })
    store.merge_section("identifiers", {
        "workdaySamlEntityId": "http://www.workday.com/contoso",
        "oauthClientId": "workday-client",
    })
    store.merge_section("endpoints", {
        "oauthTokenUrl": "https://example.workday.com/ccx/oauth2/contoso/token",
        "soapBaseUrl": "https://example.workday.com/ccx/service",
        "restBaseUrl": "https://example.workday.com/ccx/api",
    })
    store.record_template_mode(state["templateMode"])
    if realm != "dev":
        from workday_connect_model import TARGET_IDENTITY_FIELDS
        import workday_connect_realms as realms

        identity = dict.fromkeys(TARGET_IDENTITY_FIELDS, "")
        identity.update({
            "environmentId": scope["environmentId"], "environmentUrl": scope["dataverseUrl"],
            "tenantId": TENANT_ID, "agentId": "66666666-6666-6666-6666-666666666666",
            "sourceAgentId": BOT_ID, "agentSchemaName": f'{scope["agent"]["schemaName"]}_{realm}',
            "agentSlug": "ess-hr", "almFamilyId": "family", "commitSha": "deployed",
        })
        store.record_target_discovery(realm, identity, ring=scope["ring"])
        store.activate_target(realm)
        scope = store.load()["scope"]
        monkeypatch.setattr(realms, "_discover_promoted_realm_identity", lambda *_a, **_kw: (
            deepcopy(identity), scope["ring"],
        ))
    active_bot_id = scope["agent"]["botId"]
    for phase in ("preflight", "entra", "workday-admin"):
        _complete_phase(store, phase, set(PHASE_REQUIRED_ACTIONS[phase]))
    administrators = deepcopy({key: store.load()["phases"][key] for key in ("entra", "workday-admin")})
    (tmp_path / ".local" / "config.json").write_text(
        json.dumps({"agentBuilderApiVersion": runtime.DEFAULT_API_VERSION}), encoding="utf-8",
    )
    gates = []
    monkeypatch.setattr(controller, "_run_profile_gate", lambda _store, profile: gates.append(profile))
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_kw: _api_token())
    verify = runtime.verify_physical_connections
    monkeypatch.setattr(controller, "verify_physical_connections", lambda state, **kwargs: verify(
        state, **kwargs, pac_resolver=_no_pac,
    ))
    monkeypatch.setattr(runtime, "_run_authorization", lambda *_a, **_kw: pytest.fail("No flow authorization"))
    package_calls = []

    def token_provider(*_args, **_kwargs):
        assert not non_hybrid, "No Dataverse authentication for non-hybrid"
        package_calls.append("authenticate")
        return "test-token"

    def query(*_args, **_kwargs):
        assert not non_hybrid, "No Dataverse package query for non-hybrid"
        return [{"uniquename": "msdyn_EssWorkdayRuntime"}] if installed else []

    def installer(*_args, **kwargs):
        nonlocal installed
        assert not non_hybrid, "No package installation for non-hybrid"
        assert not installed, "Installed hybrid package must be reused"
        installed = True
        package_calls.append("install")
        return {"authenticatedAccount": kwargs["preferred_username"]}

    prepare = preflight.prepare_connections_package
    monkeypatch.setattr(controller, "prepare_connections_package", lambda root, **kwargs: prepare(
        root, **kwargs, token_provider=token_provider,
        identity_provider=lambda *_a, **_kw: {"username": "maker@contoso.com", "tenantId": TENANT_ID},
        query=query, installer=installer,
    ))

    def run(command, *arguments):
        monkeypatch.setattr(controller.sys, "argv", [
            "workday_connect.py", "--root", str(tmp_path), command, *arguments,
        ])
        controller.main()
        output = capsys.readouterr().out
        line = next(line for line in output.splitlines() if line.startswith(controller.RESULT_MARKER))
        return json.loads(line.removeprefix(controller.RESULT_MARKER))

    prepared = run("prepare-connections")
    needs_install = prepared.get("requiresApproval") is True
    if needs_install:
        assert not non_hybrid
        plan_file = tmp_path / "package-plan.json"
        plan_file.write_text(json.dumps(prepared["plan"]), encoding="utf-8")
        approval = run("prepare-connections-approve", "--plan-file", str(plan_file))
        prepared = run("prepare-connections", "--install-plan-hash", approval["planHash"])
    assert prepared["package"]["action"] == (
        "not-applicable" if non_hybrid else "installed" if needs_install else "unchanged"
    )
    assert gates == ([] if non_hybrid else ["workday-da:package-ready"])
    assert package_calls == (
        [] if non_hybrid else ["authenticate", "authenticate", "install"] if needs_install
        else ["authenticate"]
    )
    missing = _connections()["value"][1:] if dataverse_present else []
    responses.add(**native.list_connections(items=missing))
    with pytest.raises(SystemExit) as failed:
        run("record-connections")
    assert failed.value.code == 1
    assert "shared_workdaysoap" in capsys.readouterr().err
    assert store.load()["phases"]["connections"]["status"] == "blocked"
    connections = _connections()["value"] if dataverse_present else _connections()["value"][:1]
    responses.add(**native.list_connections(items=connections))
    preview = run("record-connections")
    assert preview["requiresConfirmation"]
    assert store.load()["phases"]["connections"]["status"] != "complete"
    arguments = ["--workday-connection-id", WORKDAY_CONNECTION, "--confirm-workday-target"]
    if not non_hybrid:
        arguments.extend(["--dataverse-connection-id", DATAVERSE_CONNECTION])
    confirmed = run("record-connections", *arguments)
    assert confirmed["verified"]
    after = store.load()
    assert after["phases"]["connections"]["status"] == "complete"
    assert after["scope"]["dataverseUrl"] == scope["dataverseUrl"]
    assert after["scope"]["packageFlavor"] == scope["packageFlavor"]
    evidence = next(row for row in after["phases"]["connections"]["evidence"]
                    if row["action"] == "physical-connections-verified")
    assert set(evidence["connectionIds"]) == ({"workday"} if non_hybrid else {"workday", "dataverse"})
    assert {key: after["phases"][key] for key in administrators} == administrators
    assert run("record-connections", *arguments)["verified"]
    status = run("status")
    assert status["nextPhaseId"] == "runtime"
    assert status["status"] != "ready"
    assert all(call.request.method == "GET" for call in responses.calls)
    assert len(responses.calls) == 4
    if non_hybrid:
        assert not status["continuationBlocked"]
        assert next(row for row in status["phases"] if row["id"] == "connections")["readiness"]["accepted"]
        replacement_id = "55555555-5555-5555-5555-555555555555"
        connections[0]["name"] = replacement_id
        responses.add(**native.list_connections(items=connections))
        replacement = ["--workday-connection-id", replacement_id, "--confirm-workday-target"]
        review = run("record-connections", *replacement)
        assert review["requiresConnectionReplacementConfirmation"]
        assert review["replacedConnectors"] == ["Workday"]
        assert run("record-connections", *replacement, "--confirm-connection-replacement")["verified"]
        assert {key: store.load()["phases"][key] for key in administrators} == administrators
        planned = run("runtime-plan")
        assert planned["plan"]["templateMode"] == "non-hybrid"
        assert planned["approvalSummary"]["agentUrl"] == (
            "https://copilotstudio.test.microsoft.com"
            f"/environments/{scope['environmentId']}/bots/{active_bot_id}/overview"
        )
        assert set(planned["plan"]["connectionBindings"]) == {"workday"}
        assert planned["approvalSummary"]["actions"] == planned["plan"]["actions"]
        assert len(planned["approvalSummary"]["actions"]) == 3
        reviewed = " ".join(planned["approvalSummary"]["actions"])
        if realm == "dev":
            assert "Enable the Workday topics" in reviewed
        else:
            assert "without changing promoted content" in reviewed
            assert "Enable" not in reviewed
            assert "configure employee context" not in reviewed
        plan_file = tmp_path / "runtime-plan.json"
        plan_file.write_text(json.dumps(planned["plan"]), encoding="utf-8")
        approval = run("runtime-approve", "--plan-file", str(plan_file))
        applied = run("runtime-apply", "--plan-hash", approval["planHash"])
        assert applied["requiresAgentConfiguration"]
        assert not applied.get("applied")
        assert store.load()["phases"]["runtime"]["status"] != "complete"
        live_evidence = {
            "environmentId": scope["environmentId"], "botId": active_bot_id,
            "makerUsername": "maker@contoso.com",
            "workdayTopics": {
                "expected": 2, "verified": 2, "active": 2, "blockingDiagnostics": [],
            },
        }
        monkeypatch.setattr(controller, "verify_topic_activation", lambda *_a: deepcopy(live_evidence))
        monkeypatch.setattr(controller, "verify_runtime_template_wiring", lambda *_a: {
            "verifiedComponents": 3, "blockingDiagnostics": [],
        })
        monkeypatch.setattr(controller, "verify_agent_binding", lambda *_a: deepcopy(live_evidence))
        run("record-topic-activation")
        run("record-runtime-template-wiring")
        attachment = tmp_path / "native-attachment.json"
        attachment.write_text(json.dumps({
            "outcome": "maker-confirmed", "botId": active_bot_id,
            "connectionId": replacement_id,
        }), encoding="utf-8")
        bound = run("record-agent-binding", "--attachment-file", str(attachment))
        assert bound["verified"]
        assert gates == ["workday-da:post-agent-wiring"]
        final = store.load()
        assert final["phases"]["runtime"]["status"] == "complete"
        for action in (
            "runtime-flows-active", "delegated-authorization-configured",
            "flow-attachment-confirmed", "agent-parameter-sharing-verified",
        ):
            record = next(row for row in final["phases"]["runtime"]["evidence"] if row["action"] == action)
            assert record["outcome"] == "not-applicable" and not record["required"]
        assert bound["status"]["nextPhaseId"] == "maker-validation"
        assert not bound["status"]["continuationBlocked"]
        assert bound["status"]["status"] != "ready"
        assert {key: final["phases"][key] for key in administrators} == administrators
        assert package_calls == []

        from workday_connect_readiness import run_final_readiness
        from workday_connect_flightcheck import evaluate_contract, effective_validation_state
        from tests.scripts.test_workday_connect_flightcheck import _contract
        final_profiles = []

        def final_runner(_root, state, profile):
            final_profiles.append(profile)
            state = effective_validation_state(_root, state)
            return evaluate_contract(_contract(profile=profile, state=state), state, profile)

        monkeypatch.setattr(controller, "_run_final_readiness", lambda current: run_final_readiness(
            current, profile_runner=final_runner,
        ))
        failure = tmp_path / "maker-remediation.json"
        failure.write_text(json.dumps({
            "remediationId": "WD-E2E-006", "scenarioName": "Employee ID",
            "affectedDomain": "Worker Data", "timestamp": "2026-06-01T10:00:00Z",
        }), encoding="utf-8")
        run("record-validation-failure", "--evidence-file", str(failure))
        maker = tmp_path / "maker-validation.json"
        maker.write_text(json.dumps({
            "testUserCategory": "maker", "scenarioName": "Another scenario",
            "timestamp": "2026-06-01T10:01:00Z", "outcome": "passed",
        }), encoding="utf-8")
        with pytest.raises(SystemExit):
            run("record-validation", "--evidence-file", str(maker))
        assert "same named scenario" in capsys.readouterr().err
        maker.write_text(json.dumps({
            "testUserCategory": "maker", "scenarioName": "Employee ID",
            "timestamp": "2026-06-01T10:01:00Z", "outcome": "passed",
        }), encoding="utf-8")
        responses.add(**native.list_connections(items=missing))
        with pytest.raises(SystemExit):
            run("record-validation", "--evidence-file", str(maker))
        assert store.load()["status"] != "ready"
        assert not final_profiles
        responses.add(**native.list_connections(items=connections))
        completed = run("record-validation", "--evidence-file", str(maker))
        assert completed["lifecycleComplete"]
        assert completed["activeTargetRealm"] == realm
        assert completed["status"]["status"] == "ready"
        assert final_profiles == ["workday-da:final"]
        for phase, before in administrators.items():
            for field in ("administrator", "evidence", "completedActions"):
                assert store.load()["phases"][phase][field] == before[field]
        assert set(store.load()["phases"]["runtime"]["validationProfiles"]) == {"workday-da:post-agent-wiring"}
        assert not store.load()["phases"]["connections"]["validationProfiles"]
        assert set(store.load()["phases"]["maker-validation"]["validationProfiles"]) == {"workday-da:final"}
        maker_record = next(
            row for row in store.load()["phases"]["maker-validation"]["evidence"]
            if row["action"] == "maker-smoke-test"
        )
        assert maker_record["authorizationRemediationDomain"] == "Worker Data"
        assert maker_record["authorizationRetestOutcome"] == "verified-after-remediation"
        replay = run("record-validation", "--evidence-file", str(maker))
        assert replay["replayed"] and replay["lifecycleComplete"]
        assert store.load()["templateMode"] == state["templateMode"]
        if realm != "dev":
            dev_progress = deepcopy(store.load()["targets"]["dev"]["phases"])
            store.activate_target("dev")
            assert store.load()["phases"] == dev_progress
            store.activate_target(realm)
            assert store.status()["status"] == "ready"
        assert all(call.request.method == "GET" for call in responses.calls)
        assert package_calls == []
        disconnected = deepcopy(connections)
        disconnected[0]["properties"]["statuses"][0]["status"] = "Disconnected"
        responses.add(**native.list_connections(items=disconnected))
        with pytest.raises(SystemExit):
            run("record-validation", "--evidence-file", str(maker))
        assert store.status()["status"] != "ready"
        assert store.load()["phases"]["runtime"]["status"] == "complete"
        assert store.load()["phases"]["maker-validation"]["status"] == "blocked"


@pytest.mark.parametrize("dataverse_present", [False, True])
@pytest.mark.parametrize("ring", ["prod", "preprod", "test"])
@responses.activate
def test_non_hybrid_runtime_requires_exact_approval_without_flow_operations(monkeypatch, dataverse_present, ring):
    from workday_connect_model import plan_hash

    state = _native_connection_state(ring)
    state["phases"]["connections"]["evidence"] = [{
        "action": "physical-connections-verified",
        "connectionIds": {"workday": WORKDAY_CONNECTION},
    }]
    if dataverse_present:
        state["scope"].update(dataverseUrl="https://unused.crm.dynamics.com", packageFlavor="runtime")
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_kw: _api_token())
    response = native.list_connections(items=_connections()["value"])
    response["url"] = response["url"].replace(
        native.MOCK_CONNECTIVITY_BASE,
        f"https://api.{'' if ring == 'prod' else ring + '.'}powerplatform.com",
    )
    responses.add(**response)
    def forbidden(*_a, **_kw):
        pytest.fail("Native Runtime must not use Dataverse or flow tooling")
    dependencies = {
        "token_provider": forbidden, "query": forbidden, "updater": forbidden,
        "authorization_runner": forbidden, "pac_resolver": forbidden,
    }
    preview = runtime.run_runtime_operation(state, apply=False, **dependencies)
    assert not ({"flows", "delegatedAuthorization"} & preview["plan"].keys())
    assert preview["approvalSummary"] == {
        "targetRealm": "Development",
        "environmentId": state["scope"]["environmentId"],
        "agentName": "ESS HR agent",
        "agentUrl": (
            f"https://copilotstudio{'' if ring == 'prod' else '.' + ring}.microsoft.com"
            f"/environments/{state['scope']['environmentId']}/bots/{BOT_ID}/overview"
        ),
        "connections": ["Workday"],
        "actions": [
            "Confirm the selected Workday connection in the agent's Connection Settings",
            "Enable the Workday topics and configure employee context",
            "Reread and verify the selected agent's topic wiring",
        ],
    }
    summary = json.dumps({
        key: value for key, value in preview["approvalSummary"].items()
        if key != "agentUrl"
    })
    assert not any(value in summary for value in (WORKDAY_CONNECTION, DATAVERSE_CONNECTION, BOT_ID))
    actions = " ".join(preview["approvalSummary"]["actions"]).casefold()
    assert not any(value in actions for value in ("dataverse", "flow", "package", "parameter sharing"))
    approved = plan_hash(preview["plan"])
    recorded = []
    def verify(plan, value):
        assert plan_hash(plan) == value == approved
    result = runtime.run_runtime_operation(
        state, apply=True, approved_hash=approved, verifier=verify,
        stage_recorder=lambda action, evidence: recorded.append((action, evidence)),
        **dependencies,
    )
    assert result["requiresAgentConfiguration"]
    assert {action for action, _ in recorded} == {
        "runtime-flows-active", "delegated-authorization-configured",
        "agent-parameter-sharing-verified",
    }
    assert "agent-parameter-sharing-verified" not in result["pendingStages"]
    assert all(row == {"outcome": "not-applicable", "required": False} for _, row in recorded)
    responses.reset()
    changed = _connections()["value"]
    changed[0]["name"] = "another-workday"
    responses.add(**{**native.list_connections(items=changed), "url": response["url"]})
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="recorded|selected|connection"):
        runtime.run_runtime_operation(
            state, apply=True, approved_hash=approved, verifier=verify, **dependencies,
        )


def test_non_hybrid_runtime_cannot_adopt_an_unrecorded_connection(monkeypatch):
    state = _native_connection_state()
    monkeypatch.setattr(
        runtime, "authenticate_connections",
        lambda *_a, **_kw: pytest.fail("Missing Connections evidence must block before discovery"),
    )
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="recorded during Connections"):
        runtime.run_runtime_operation(state, apply=False)


@pytest.mark.parametrize(
    ("ring", "host"),
    [
        ("prod", "https://api.powerplatform.com"),
        ("preprod", "https://api.preprod.powerplatform.com"),
        ("test", "https://api.test.powerplatform.com"),
    ],
)
@responses.activate
def test_connection_api_is_primary_and_uses_selected_ring_tenant_and_maker(
    monkeypatch, ring, host,
):
    calls = []

    def authenticate(tenant_id, service_ring, **kwargs):
        calls.append((tenant_id, service_ring, kwargs))
        return _api_token()

    monkeypatch.setattr(runtime, "authenticate_connections", authenticate)
    response = native.list_connections(items=_connections()["value"])
    response["url"] = response["url"].replace(native.MOCK_CONNECTIVITY_BASE, host)
    responses.add(**response)

    evidence = runtime.verify_physical_connections(
        _api_state(ring), pac_resolver=_no_pac,
    )

    assert evidence["connectionIds"] == {
        "workday": WORKDAY_CONNECTION,
        "dataverse": DATAVERSE_CONNECTION,
    }
    assert calls == [
        (
            TENANT_ID,
            ring,
            {
                "account_hint": "maker@contoso.com",
                "scopes": (f"{host}/Connectivity.Connections.Read",),
            },
        )
    ]
    assert all(call.request.method == "GET" for call in responses.calls)


@pytest.mark.parametrize("configured_version", [None, "2022-03-01-preview"])
@pytest.mark.parametrize("operation", ["connections", "preview", "apply"])
@responses.activate
def test_controller_discovery_preserves_foundation_api_version(
    tmp_path, monkeypatch, configured_version, operation,
):
    from urllib.parse import parse_qs, urlsplit

    import workday_connect as controller

    foundation = tmp_path / ".local" / "config.json"
    foundation.parent.mkdir()
    foundation.write_text(json.dumps(
        {} if configured_version is None else {
            "agentBuilderApiVersion": configured_version,
        }
    ), encoding="utf-8")
    original_config = foundation.read_bytes()
    state, records = _colocated_targets()
    state["phases"]["connections"]["completedActions"].append("verify-package")
    original_state = deepcopy(state)
    store = SimpleNamespace(
        workspace_root=tmp_path,
        load=lambda: state,
        status=lambda: {},
        record_lifecycle_event=lambda *_a, **_k: None,
        verify_plan=lambda _phase, plan, _hash: plan["planHash"],
        complete_action=lambda *_a, **_k: None,
    )
    args = SimpleNamespace(
        root=str(tmp_path), workday_connection_id=None,
        dataverse_connection_id=None, plan_hash="approved",
        confirm_workday_target=False,
    )
    monkeypatch.setattr(controller, "revalidate_active_realm_target", lambda *_a: None)
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    monkeypatch.setattr(runtime, "_run_authorization", lambda *_a, **_k: {"outcome": "verified"})

    def run_operation(current, **kwargs):
        return runtime.run_runtime_operation(
            current, **kwargs,
            token_provider=lambda *_a, **_k: "token", identity_provider=_identity,
            query=_query_for(records), pac_resolver=_no_pac,
            updater=lambda *_a: pytest.fail("Existing healthy Runtime bindings must not change"),
        )

    monkeypatch.setattr(controller, "run_runtime_operation", run_operation)
    expected_version = configured_version or runtime.DEFAULT_API_VERSION
    response = native.list_connections(items=_connections()["value"])
    response["url"] = response["url"].split("?")[0]
    responses.add(**response)

    handler = {
        "connections": controller._record_connections,
        "preview": controller._runtime_plan,
        "apply": controller._runtime_apply,
    }[operation]
    handler(args, store)

    assert len(responses.calls) == 1
    request = responses.calls[0].request
    assert request.method == "GET"
    assert parse_qs(urlsplit(request.url).query)["api-version"] == [expected_version]
    assert foundation.read_bytes() == original_config
    assert state == original_state


@pytest.mark.parametrize("content", [
    "{bad", "[]", '{"agentBuilderApiVersion": null}', '{"agentBuilderApiVersion": ""}',
])
def test_discovery_rejects_unreadable_or_invalid_foundation_config(tmp_path, content):
    foundation = tmp_path / ".local" / "config.json"
    foundation.parent.mkdir()
    foundation.write_text(content, encoding="utf-8")

    with pytest.raises(runtime.WorkdayConnectRuntimeError):
        runtime.configured_connection_api_version(tmp_path)


@pytest.mark.parametrize("failure", ["denied", "service", "malformed", "timeout", "auth"])
@responses.activate
def test_connection_api_failure_falls_back_to_pac_for_same_target(
    monkeypatch, capsys, failure,
):
    def authenticate(*_args, **_kwargs):
        if failure == "auth":
            raise runtime.AgentBuilderError("Consent is required.")
        return _api_token()

    monkeypatch.setattr(runtime, "authenticate_connections", authenticate)
    response = native.list_connections()
    if failure == "timeout":
        response.pop("json")
        response["body"] = requests.Timeout("Connection inventory timed out.")
    elif failure == "malformed":
        response["json"] = {"unexpected": []}
    elif failure != "auth":
        response["status"] = 403 if failure == "denied" else 500
    responses.add(**response)
    auth_calls = []
    commands = []

    def runner(command, **kwargs):
        commands.append(command)
        return _pac_runner(command, **kwargs)

    evidence = runtime.verify_physical_connections(
        _api_state(),
        pac_resolver=lambda: Path("pac.exe"),
        pac_auth=lambda pac, **kwargs: auth_calls.append((pac, kwargs)),
        runner=runner,
    )

    assert evidence["connectionIds"]["workday"] == WORKDAY_CONNECTION
    assert auth_calls == [
        (
            Path("pac.exe"),
            {
                "ring": "preprod",
                "environment_url": "https://org.crm.dynamics.com",
                "preferred_username": "maker@contoso.com",
                "runner": runner,
            },
        )
    ]
    assert commands == [
        [
            "pac.exe", "connectivity", "list-connections", "--environment",
            "https://org.crm.dynamics.com", "--json",
        ]
    ]
    warning = capsys.readouterr().err
    assert "[WARNING] Power Platform connection API discovery failed:" in warning
    assert "Falling back to PAC for the same environment and maker account." in warning


@pytest.mark.parametrize(
    ("token", "message"),
    [
        (_api_token(username="other@contoso.com"), "different account"),
        (
            _api_token(tenant_id="00000000-0000-0000-0000-000000005555"),
            "different Microsoft Entra tenant",
        ),
        ("unreadable-token", "readable identity claims"),
    ],
)
def test_connection_api_identity_failure_does_not_fall_back(
    monkeypatch, token, message,
):
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: token,
    )
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match=message):
        runtime.verify_physical_connections(_api_state(), pac_resolver=_no_pac)


@pytest.mark.parametrize("inventory", ["empty", "disconnected", "ambiguous"])
@responses.activate
def test_valid_api_inventory_with_unresolved_connections_does_not_use_pac(
    monkeypatch, inventory,
):
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: _api_token(),
    )
    connections = _connections()["value"]
    if inventory == "empty":
        connections = []
    elif inventory == "disconnected":
        connections[1]["properties"]["statuses"] = [{"status": "Error"}]
    else:
        duplicate = native.connection(
            connection_id="alternate-dataverse",
            connector="shared_commondataserviceforapps",
        )
        connections.append(duplicate)
    responses.add(**native.list_connections(items=connections))

    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime.verify_physical_connections(_api_state(), pac_resolver=_no_pac)

    assert raised.value.details["connector"] == "shared_commondataserviceforapps"


@responses.activate
def test_api_inventory_reuses_recorded_connection_ids(monkeypatch):
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: _api_token(),
    )
    state = _api_state()
    state["phases"]["connections"]["evidence"] = [
        {
            "action": "physical-connections-verified",
            "outcome": "verified",
            "connectionIds": {
                "workday": WORKDAY_CONNECTION,
                "dataverse": DATAVERSE_CONNECTION,
            },
        }
    ]
    connections = _connections()["value"]
    connections.append(
        native.connection(connection_id="other-workday", connector="shared_workdaysoap")
    )
    responses.add(**native.list_connections(items=connections))

    evidence = runtime.verify_physical_connections(state, pac_resolver=_no_pac)

    assert evidence["connectionIds"]["workday"] == WORKDAY_CONNECTION


@pytest.mark.parametrize(
    ("path", "guidance"),
    [
        (
            r"C:\Users\maker\.dotnet\tools\pac.exe",
            "dotnet tool update --global Microsoft.PowerApps.CLI.Tool",
        ),
        (
            r"C:\Users\maker\.vscode\extensions\microsoft.powerplatform\pac.exe",
            "Update the Microsoft Power Platform Tools extension",
        ),
        (
            r"C:\Users\maker\AppData\Local\InternalTools\pac\pac.exe",
            "Update this exact PAC installation",
        ),
    ],
)
def test_unsupported_pac_fallback_reports_exact_installation_and_upgrade(
    monkeypatch, path, guidance,
):
    def failed_api(*_args, **_kwargs):
        raise runtime.AgentBuilderError("Connection listing failed with HTTP 403")

    monkeypatch.setattr(runtime, "authenticate_connections", failed_api)
    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime.verify_physical_connections(
            _api_state(),
            pac_resolver=lambda: Path(path),
            pac_auth=lambda *_args, **_kwargs: None,
            runner=lambda *_args, **_kwargs: SimpleNamespace(
                returncode=1,
                stdout="Microsoft PowerPlatform CLI\nVersion: 1.44.0\n",
                stderr="Error: Not a valid command. Try running 'pac [command] help'.",
            ),
        )

    message = str(raised.value)
    assert "HTTP 403" in message
    assert "PAC fallback failed:" in message
    assert path in message
    assert "version 1.44.0" in message
    assert guidance in message
    assert "connectivity list-connections help" in message
    assert "updating a different PAC on PATH will not update that copy" in message
    assert "Do not use 'pac connection list' as a substitute" in message


def test_pac_permission_error_is_not_reported_as_version_problem():
    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime._list_connections(
            Path("pac.exe"),
            "https://org.crm.dynamics.com",
            runner=lambda *_args, **_kwargs: SimpleNamespace(
                returncode=1, stdout="", stderr="Access denied.",
            ),
        )
    assert "Check the selected maker's access and PAC sign-in" in str(raised.value)
    assert "Update" not in str(raised.value)


@pytest.mark.parametrize("payload", [[], {"value": [None]}, {"value": {}}])
def test_pac_rejects_malformed_inventory_instead_of_dropping_rows(payload):
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="valid value array"):
        runtime._list_connections(
            Path("pac.exe"),
            "https://org.crm.dynamics.com",
            runner=lambda *_args, **_kwargs: SimpleNamespace(
                returncode=0, stdout=json.dumps(payload), stderr="",
            ),
        )


def _pac_runner(command, **_kwargs):
    if command[1:3] == ["auth", "list"]:
        return SimpleNamespace(
            returncode=0,
            stdout="[1] * maker@contoso.com Public\n",
            stderr="",
        )
    if command[1:3] == ["connectivity", "list-connections"]:
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(_connections()),
            stderr="",
        )
    raise AssertionError(command)


def _pac_runner_with_connections(payload):
    def runner(command, **_kwargs):
        if command[1:3] == ["auth", "list"]:
            return SimpleNamespace(
                returncode=0,
                stdout="[1] * maker@contoso.com Public\n",
                stderr="",
            )
        if command[1:3] == ["connectivity", "list-connections"]:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(payload),
                stderr="",
            )
        raise AssertionError(command)

    return runner


def _records():
    catalog = runtime.load_catalog()
    logical_names = [
        catalog["connectionReferences"]["workday"]["logicalName"],
        catalog["connectionReferences"]["dataverse"]["logicalName"],
    ]
    flow_names = catalog["packages"]["runtime"]["flowNames"]
    flows = {
        name: {
            "workflowid": f"44444444-4444-4444-4444-{index:012d}",
            "name": name,
            "statecode": 0,
            "statuscode": 1,
            "category": 5,
        }
        for index, name in enumerate(flow_names, start=1)
    }
    return {
        "references": {
            logical_names[0]: {
                "connectionreferenceid": "ref-workday",
                "connectionreferencelogicalname": logical_names[0],
                "connectionid": None,
            },
            logical_names[1]: {
                "connectionreferenceid": "ref-dataverse",
                "connectionreferencelogicalname": logical_names[1],
                "connectionid": None,
            },
            "agent-workday": {
                "connectionreferencelogicalname": (
                    "contoso.55555555-5555-5555-5555-555555555555.shared_workdaysoap"
                ),
                "connectionreferencedisplayname": "ESS HR Workday",
                "connectionid": "agent-workday-connection",
                "connectionparametersetconfig": '{"values":{}}',
            },
            "agent-dataverse": {
                "connectionreferencelogicalname": (
                    "contoso."
                    "66666666-6666-6666-6666-666666666666."
                    "shared_commondataserviceforapps"
                ),
                "connectionreferencedisplayname": "Microsoft Dataverse",
                "connectionid": "agent-dataverse-connection",
                "connectionparametersconfig": '{"values":{}}',
            },
        },
        "solution": {
            "solutionid": "77777777-7777-7777-7777-777777777777",
            "uniquename": "msdyn_EssWorkdayRuntime",
        },
        "flows": flows,
    }


def _query_for(records):
    def query(_url, _token, entity_set, _select, filter_expr=None):
        if entity_set == "connectionreferences":
            return list(records["references"].values())
        if entity_set == "solutions":
            return [records["solution"]]
        if entity_set == "solutioncomponents":
            return [
                {"objectid": flow["workflowid"], "componenttype": 29}
                for flow in records["flows"].values()
            ]
        if entity_set == "workflows":
            return list(records["flows"].values())
        if entity_set == "delegatedauthorizations":
            return records.get("authorizations", [])
        if entity_set == "businessunits":
            return records.get("businessunits", [{"businessunitid": BUSINESS_UNIT_ID}])
        if entity_set == "teams":
            return records.get(
                "teams" if filter_expr.startswith("delegatedauthorizationid/")
                else "nameConflicts",
                [],
            )
        raise AssertionError(entity_set)

    return query


def _discovery_dependencies(records):
    return {
        "query": _query_for(records),
        "pac_resolver": lambda: Path("pac.exe"),
        "runner": _pac_runner,
    }


def _identity(_token, *, preferred_username):
    return {
        "username": preferred_username,
        "tenantId": "tenant-id",
    }


def _colocated_targets():
    state = _api_state()
    records = _records()
    connections = _connections()["value"]
    context = runtime._runtime_discovery_context(state, None)
    for connector, connection in zip(("workday", "dataverse"), connections, strict=True):
        name = context["referencesCatalog"][connector]["logicalName"]
        records["references"][name]["connectionid"] = connection["name"]
    for flow in records["flows"].values():
        flow.update(statecode=1, statuscode=2)
    plan = runtime._build_runtime_discovery(
        context, workday=connections[0], dataverse=connections[1],
        references=records["references"], flows=records["flows"],
        authorization_target=runtime._authorization_target(
            context["environmentUrl"], "token", "dev", BOT_ID, query=_query_for(records),
        ),
    )["plan"]
    state["status"] = "ready"
    state["phases"]["runtime"].update(
        status="complete", approvedPlan=plan, approvedPlanHash=plan["planHash"],
        completedActions=["connection-references-bound", "runtime-flows-active", "delegated-authorization-configured"],
    )
    state["targets"]["dev"] = target_state_from_active(state, "dev")
    state["activeTargetRealm"] = "test"
    state["status"] = "in-progress"
    state["scope"]["realm"] = "test"
    state["scope"]["agent"] = {"botId": "77777777-7777-4777-8777-777777777777"}
    state["phases"]["runtime"] = deepcopy(default_state()["phases"]["runtime"])
    state["phases"]["connections"]["evidence"] = [{
        "action": "physical-connections-verified",
        "connectionIds": {"workday": WORKDAY_CONNECTION, "dataverse": DATAVERSE_CONNECTION},
    }]
    state["targets"]["test"] = target_state_from_active(
        state, "test", identity={"almFamilyId": BOT_ID, "commitSha": "a" * 40},
    )
    return state, records


@pytest.mark.parametrize("connector", ["workday", "dataverse"])
@pytest.mark.parametrize("operation", ["connections", "replacement", "preview", "apply"])
@responses.activate
def test_colocated_target_cannot_change_an_established_shared_binding(monkeypatch, connector, operation):
    state, records = _colocated_targets()
    alternate_id = "88888888-8888-4888-8888-888888888888"
    if operation != "replacement":
        state["phases"]["connections"]["evidence"][-1]["connectionIds"][connector] = alternate_id
    original = deepcopy(state)
    items = _connections()["value"]
    alternate = deepcopy(items[0 if connector == "workday" else 1])
    alternate["name"] = alternate_id
    items.append(alternate)
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    responses.add(**native.list_connections(items=items))
    writes = []
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="shared runtime bindings") as raised:
        if operation in {"connections", "replacement"}:
            selection = (
                {f"{connector}_connection_id": alternate_id}
                if operation == "replacement" else {}
            )
            runtime.verify_physical_connections(state, pac_resolver=_no_pac, **selection)
        else:
            runtime.run_runtime_operation(
                state, apply=operation == "apply", approved_hash="previously-approved",
                verifier=lambda *_a: writes.append("approval-verification"),
                token_provider=lambda *_a, **_k: "token", identity_provider=_identity,
                query=_query_for(records), pac_resolver=_no_pac,
                updater=lambda *_a: writes.append("update"),
                authorization_runner=lambda *_a, **_k: writes.append("authorization"),
            )
    assert raised.value.details["cause"] == "shared-runtime-binding-conflict"
    assert raised.value.details["conflictingConnectors"] == [connector]
    assert "separate Power Platform environment" in raised.value.customer_remediation
    assert alternate_id not in str(raised.value)
    assert not writes
    assert state == original
    assert state["targets"]["dev"]["status"] == "ready"


@pytest.mark.parametrize("apply", [False, True])
@responses.activate
def test_colocated_target_reuses_identical_bindings_without_changing_ready_sibling(monkeypatch, apply):
    state, records = _colocated_targets()
    source = deepcopy(state["targets"]["dev"])
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    monkeypatch.setattr(runtime, "_run_authorization", lambda *_a, **_k: {"outcome": "verified"})
    responses.add(**native.list_connections(items=_connections()["value"]))
    writes = []
    result = runtime.run_runtime_operation(
        state, apply=apply, approved_hash="approved",
        verifier=lambda plan, _: plan["planHash"],
        token_provider=lambda *_a, **_k: "token", identity_provider=_identity,
        query=_query_for(records), pac_resolver=_no_pac,
        updater=lambda *_a: writes.append("update"),
    )
    assert not writes
    assert state["targets"]["dev"] == source
    if apply:
        assert result["applied"]["verified"] is True
        assert "connection-references-bound" in result["applied"]["verifiedStages"]
    else:
        assert result["observed"]["connectionBindings"]
        assert all(item["alreadyBoundToSelection"] for item in result["observed"]["connectionBindings"].values())


@responses.activate
def test_runtime_apply_rechecks_sibling_bindings_established_after_preview(monkeypatch):
    state, records = _colocated_targets()
    source = state["targets"]["dev"]
    source["status"] = "in-progress"
    source["phases"]["runtime"]["status"] = "active"
    source["phases"]["runtime"]["completedActions"] = []
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    responses.add(**native.list_connections(items=_connections()["value"]))
    plan = runtime.discover_runtime_plan(state, token="token", query=_query_for(records), pac_resolver=_no_pac)["plan"]
    source["phases"]["runtime"]["completedActions"] = ["connection-references-bound"]
    name = runtime.load_catalog()["connectionReferences"]["dataverse"]["logicalName"]
    source_plan = source["phases"]["runtime"]["approvedPlan"]
    source_plan["connectionBindings"][name]["connectionId"] = "88888888-8888-4888-8888-888888888888"
    source_plan["planHash"] = runtime.plan_hash(source_plan)
    source["phases"]["runtime"]["approvedPlanHash"] = source_plan["planHash"]
    records["references"][name]["connectionid"] = source_plan["connectionBindings"][name]["connectionId"]
    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="shared runtime bindings"):
        runtime.run_runtime_operation(
            state, apply=True, approved_hash=plan["planHash"],
            verifier=lambda *_a: pytest.fail("A stale plan must not reach approval verification"),
            token_provider=lambda *_a, **_k: "token", identity_provider=_identity,
            query=_query_for(records), pac_resolver=_no_pac,
            updater=lambda *_a: pytest.fail("No runtime write is allowed"),
        )


@responses.activate
def test_separate_environment_can_select_different_connections(monkeypatch):
    state, _ = _colocated_targets()
    source = state["targets"]["dev"]
    source["identity"].update(
        environmentId="99999999-9999-4999-8999-999999999999",
        environmentUrl="https://other.crm.dynamics.com",
    )
    source["scope"].update(
        environmentId=source["identity"]["environmentId"],
        dataverseUrl=source["identity"]["environmentUrl"],
    )
    name = runtime.load_catalog()["connectionReferences"]["dataverse"]["logicalName"]
    source["phases"]["runtime"]["approvedPlan"]["connectionBindings"][name]["connectionId"] = "88888888-8888-4888-8888-888888888888"
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    responses.add(**native.list_connections(items=_connections()["value"]))
    evidence = runtime.verify_physical_connections(state, pac_resolver=_no_pac)
    assert evidence["connectionIds"]["dataverse"] == DATAVERSE_CONNECTION
    assert source["status"] == "ready"


@pytest.mark.parametrize("recorded", [False, True])
@responses.activate
def test_legacy_ready_sibling_requires_verified_connection_evidence(monkeypatch, recorded):
    state, _ = _colocated_targets()
    source = state["targets"]["dev"]
    source["phases"]["runtime"].update(approvedPlan=None, approvedPlanHash=None)
    if recorded:
        source["phases"]["connections"]["evidence"] = deepcopy(state["phases"]["connections"]["evidence"])
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    responses.add(**native.list_connections(items=_connections()["value"]))
    if recorded:
        result = runtime.verify_physical_connections(state, pac_resolver=_no_pac)
        assert result["connectionIds"]["dataverse"] == DATAVERSE_CONNECTION
    else:
        with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
            runtime.verify_physical_connections(state, pac_resolver=_no_pac)
        assert raised.value.details["cause"] == "shared-runtime-binding-conflict"
        assert raised.value.details["requiredConnectionIds"] == {}


def _authorization_records(*, team_name=TEAM_NAME):
    records = _records()
    records["authorizations"] = [{
        "delegatedauthorizationid": AUTHORIZATION_ID,
        "botid": BOT_ID,
        "providertype": 3,
    }]
    records["teams"] = [{
        "teamid": TEAM_ID,
        "name": team_name,
        "teamtype": 1,
        "_delegatedauthorizationid_value": AUTHORIZATION_ID,
        "_businessunitid_value": BUSINESS_UNIT_ID,
    }]
    return records


def _authorization_target(records, *, bot_id=BOT_ID, realm="dev"):
    return runtime._authorization_target(
        "https://org.crm.dynamics.com", "token", realm, bot_id,
        query=_query_for(records),
    )


def test_new_team_names_separate_agents_in_the_same_reused_environment():
    records = _records()
    first = _authorization_target(records)
    second = _authorization_target(
        records, bot_id="CCCCCCCC-CCCC-CCCC-CCCC-CCCCCCCCCCCC",
    )
    assert first["teamName"] == TEAM_NAME
    assert second["teamName"] == (
        "ESS DA HR Workday - Development - cccccccc-cccc-cccc-cccc-cccccccccccc"
    )
    assert first["teamName"] != second["teamName"]
    assert first["businessUnitId"] == second["businessUnitId"] == BUSINESS_UNIT_ID
    assert _authorization_target(records, realm="test")["teamName"] == (
        f"ESS DA HR Workday - Test - {BOT_ID}"
    )


def test_existing_exact_agent_legacy_team_is_reused_without_a_name_lookup():
    legacy_name = "ESS DA HR Workday - Development"
    records = _authorization_records(team_name=legacy_name)
    records["nameConflicts"] = [{"teamid": "unrelated-team"}]

    target = _authorization_target(records)

    assert target == {
        "authorizationId": AUTHORIZATION_ID,
        "teamId": TEAM_ID,
        "teamName": legacy_name,
        "businessUnitId": BUSINESS_UNIT_ID,
    }


def test_authorization_created_before_a_failure_can_resume_without_a_team():
    records = _authorization_records()
    records["teams"] = []

    target = _authorization_target(records)

    assert target["authorizationId"] == AUTHORIZATION_ID
    assert target["teamId"] is None
    assert target["teamName"] == TEAM_NAME


@pytest.mark.parametrize("fault", [
    "duplicate-authorization", "duplicate-team", "wrong-provider", "foreign-bot",
    "wrong-team-type", "foreign-authorization", "orphan-team", "unreadable",
    "unreadable-row", "invalid-authorization-id", "invalid-team-id", "missing-team-name",
    "missing-business-unit", "ambiguous-business-unit", "foreign-name",
])
def test_authorization_conflicts_fail_before_any_runtime_mutation(fault):
    records = _authorization_records()
    if fault == "duplicate-authorization":
        records["authorizations"] *= 2
    elif fault == "duplicate-team":
        records["teams"] *= 2
    elif fault == "wrong-provider":
        records["authorizations"][0]["providertype"] = 2
    elif fault == "foreign-bot":
        records["authorizations"][0]["botid"] = TEAM_ID
    elif fault == "wrong-team-type":
        records["teams"][0]["teamtype"] = 0
    elif fault == "foreign-authorization":
        records["teams"][0]["_delegatedauthorizationid_value"] = TEAM_ID
    elif fault == "orphan-team":
        records["authorizations"] = []
    elif fault == "unreadable":
        records["authorizations"] = None
    elif fault == "unreadable-row":
        records["authorizations"] = [{}]
        records["teams"] = []
    elif fault == "invalid-authorization-id":
        records["authorizations"][0]["delegatedauthorizationid"] = "not-a-guid"
    elif fault == "invalid-team-id":
        records["teams"][0]["teamid"] = "not-a-guid"
    elif fault == "missing-team-name":
        records["teams"][0]["name"] = ""
    else:
        records["teams"] = []
        if fault == "missing-business-unit":
            records["businessunits"] = []
        elif fault == "ambiguous-business-unit":
            records["businessunits"] = [{"businessunitid": BUSINESS_UNIT_ID}] * 2
        else:
            records["nameConflicts"] = [{"teamid": "foreign-team"}]
    writes = []
    with pytest.raises(runtime.WorkdayConnectRuntimeError) as error:
        runtime.apply_runtime_plan(
            {
                "scope": {"dataverseUrl": "https://org.crm.dynamics.com", "realm": "dev"},
                "delegatedAuthorization": {"botId": BOT_ID},
            },
            token="token", query=_query_for(records),
            updater=lambda *args: writes.append(args),
        )
    assert writes == []
    assert "administrator" in str(error.value)
    assert error.value.details["stage"] == "authorization-preflight"
    assert error.value.details["nextAction"] in error.value.customer_remediation
    assert "No runtime changes were made" in error.value.customer_remediation
    if fault == "foreign-name":
        assert error.value.details["cause"] == "team-name-conflict"
        assert error.value.details["stage"] == "authorization-preflight"
        assert "No runtime changes were made" in str(error.value)


def test_unreadable_authorization_ownership_is_not_treated_as_absent():
    def denied(*_args, **_kwargs):
        raise requests.HTTPError("403 raw confidential response")

    with pytest.raises(runtime.WorkdayConnectRuntimeError) as error:
        runtime._authorization_target(
            "https://org.crm.dynamics.com", "token", "dev", BOT_ID, query=denied,
        )

    assert error.value.details["cause"] == "read-failed"
    assert "verify read access" in str(error.value)
    assert "verify read access" in error.value.details["nextAction"]
    assert error.value.customer_remediation == str(error.value)
    assert "confidential" not in str(error.value)
    assert "confidential" not in json.dumps(error.value.details)


def test_apply_rechecks_reviewed_authorization_identity_before_runtime_writes():
    records = _authorization_records()
    approved = _authorization_target(records)
    records["teams"][0]["teamid"] = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    writes = []

    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="changed after approval"):
        runtime.apply_runtime_plan(
            {
                "scope": {"dataverseUrl": "https://org.crm.dynamics.com", "realm": "dev"},
                "delegatedAuthorization": {"botId": BOT_ID, **approved},
            },
            token="token", query=_query_for(records),
            updater=lambda *args: writes.append(args),
        )
    assert writes == []


@pytest.mark.parametrize(("output", "cause"), [
    ("Dataverse POST failed: ndx_TeamName_BusinessUnitId", "team-name-conflict"),
    ("[WD-AUTH-TEAM-NAME-CONFLICT]", "team-name-conflict"),
    ("403 Forbidden", "forbidden"),
    ("[WD-AUTH-INVALID-RECORDS]", "invalid-records"),
    ("unexpected subprocess failure", "script-failed"),
])
@pytest.mark.parametrize("preview", [False, True])
def test_authorization_errors_are_actionable_without_echoing_raw_output(
    monkeypatch, output, cause, preview,
):
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")
    plan = {
        "scope": {
            "dataverseUrl": "https://org.crm.dynamics.com",
            "makerUsername": "maker@contoso.com",
            "realm": "dev",
        },
        "flows": [{"name": "Read Workday"}],
        "delegatedAuthorization": {
            "botId": BOT_ID, "teamName": TEAM_NAME, "script": runtime.AUTHORIZATION_SCRIPT,
            "workflowIds": [WORKDAY_CONNECTION],
        },
    }
    with pytest.raises(runtime.WorkdayConnectRuntimeError) as error:
        runtime._run_authorization(
            plan, preview=preview,
            runner=lambda *_args, **_kwargs: SimpleNamespace(
                returncode=1, stdout=output, stderr="Bearer private-token password=private",
            ),
        )
    message = str(error.value)
    assert "private" not in message
    if cause == "script-failed" and preview:
        assert "preview" in message
    else:
        assert error.value.details["cause"] == cause
        assert error.value.details["nextAction"]
        assert "administrator" in message
        assert "not complete" in message or "No runtime changes" in message


@pytest.mark.parametrize("preview", [False, True])
def test_successful_authorization_does_not_treat_record_names_or_guids_as_errors(
    monkeypatch, preview,
):
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")
    plan = {
        "scope": {
            "dataverseUrl": "https://org.crm.dynamics.com",
            "makerUsername": "maker@contoso.com",
            "realm": "dev",
        },
        "flows": [{"name": "Read Workday"}],
        "delegatedAuthorization": {
            "botId": BOT_ID, "teamName": "Forbidden Legacy Team",
            "script": runtime.AUTHORIZATION_SCRIPT,
            "workflowIds": [WORKDAY_CONNECTION],
            "authorizationId": AUTHORIZATION_ID,
            "teamId": TEAM_ID,
            "businessUnitId": BUSINESS_UNIT_ID,
        },
    }

    def runner(command, **_kwargs):
        assert f"-ExpectedAuthorizationId '{AUTHORIZATION_ID}'" in command[-1]
        assert f"-ExpectedTeamId '{TEAM_ID}'" in command[-1]
        assert f"-BusinessUnitId '{BUSINESS_UNIT_ID}'" in command[-1]
        return SimpleNamespace(
            returncode=0, stderr="",
            stdout="\n".join([
                "[reuse] delegatedauthorization 40311111-1111-1111-1111-111111111111",
                "[reuse] team team-id 'Forbidden Legacy Team' (teamtype 1)",
                "[reuse] 'Read Workday' already shared with the team",
                "Dataverse authorization is in place.",
            ]),
        )

    result = runtime._run_authorization(plan, preview=preview, runner=runner)

    assert result["outcome"] == ("already-configured" if preview else "verified")


def _authorization_preview_runner(command, **_kwargs):
    assert command[-1].endswith("-WhatIf")
    flow_names = runtime.load_catalog()["packages"]["runtime"]["flowNames"]
    output = [
        "  [reuse]  delegatedauthorization authorization-id (providertype 3)",
        "  [reuse]  team team-id 'ESS DA HR Workday - Development' (teamtype 1)",
        *[
            f"  [reuse]  '{flow_name}' already shared with the team "
            "(mask: ReadAccess,WriteAccess)"
            for flow_name in flow_names
        ],
        "Dataverse authorization is in place.",
    ]
    return SimpleNamespace(returncode=0, stdout="\n".join(output), stderr="")


@responses.activate
def test_runtime_plan_uses_one_dataverse_token_and_exact_targets(monkeypatch):
    records = _records()
    token_calls = []
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")
    monkeypatch.setattr(
        runtime, "authenticate_connections", lambda *_args, **_kwargs: _api_token(),
    )
    responses.add(**native.list_connections(items=_connections()["value"]))

    result = runtime.run_runtime_operation(
        _api_state(),
        apply=False,
        token_provider=lambda url, preferred_username: (
            token_calls.append((url, preferred_username)) or "token"
        ),
        identity_provider=_identity,
        authorization_runner=_authorization_preview_runner,
        query=_query_for(records),
        pac_resolver=_no_pac,
    )

    assert token_calls == [("https://org.crm.dynamics.com", "maker@contoso.com")]
    bindings = result["plan"]["connectionBindings"]
    assert {value["connectionId"] for value in bindings.values()} == {
        WORKDAY_CONNECTION,
        DATAVERSE_CONNECTION,
    }
    assert result["approvalSummary"]["connections"] == [
        "Workday",
        "Dataverse",
    ]
    assert result["approvalSummary"]["targetRealm"] == "Development"
    assert result["approvalSummary"]["authorizationTeam"] == (
        "Create a new internal Dataverse access team for this agent."
    )
    assert result["plan"]["delegatedAuthorization"]["teamName"] == TEAM_NAME
    assert result["authorizationPreview"]["outcome"] == "already-configured"
    serialized_summary = __import__("json").dumps(
        result["approvalSummary"],
        sort_keys=True,
    )
    assert WORKDAY_CONNECTION not in serialized_summary
    assert DATAVERSE_CONNECTION not in serialized_summary
    assert BOT_ID not in serialized_summary
    assert len(result["plan"]["flows"]) == 3
    assert "userContext" not in result["plan"]
    assert "token" not in json.dumps(result).casefold()


def test_runtime_plan_requires_verified_physical_connections():
    state = _state()
    state["phases"]["connections"]["status"] = "pending"

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="connection sign-ins",
    ):
        runtime.run_runtime_operation(
            state,
            apply=False,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            **_discovery_dependencies(_records()),
        )


def test_physical_connection_verification_returns_selected_connection_ids():
    result = runtime.verify_physical_connections(
        _state(),
        pac_resolver=lambda: Path("pac.exe"),
        runner=_pac_runner,
    )

    assert result == {
        "makerUsername": "maker@contoso.com",
        "connectionIds": {
            "workday": WORKDAY_CONNECTION,
            "dataverse": DATAVERSE_CONNECTION,
        },
        "connections": [
            {
                "connector": "shared_workdaysoap",
                "displayName": "Workday",
            },
            {
                "connector": "shared_commondataserviceforapps",
                "displayName": "Dataverse",
            },
        ],
    }


def test_physical_connection_verification_reports_dataverse_before_workday():
    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime.verify_physical_connections(
            _state(),
            pac_resolver=lambda: Path("pac.exe"),
            runner=_pac_runner_with_connections({"value": []}),
        )

    assert raised.value.details["connector"] == (
        "shared_commondataserviceforapps"
    )


def test_physical_connection_verification_reports_workday_after_dataverse():
    payload = {
        "value": [
            value
            for value in _connections()["value"]
            if value["name"] == DATAVERSE_CONNECTION
        ]
    }

    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime.verify_physical_connections(
            _state(),
            pac_resolver=lambda: Path("pac.exe"),
            runner=_pac_runner_with_connections(payload),
        )

    assert raised.value.details["connector"] == "shared_workdaysoap"


@pytest.mark.parametrize(
    ("connector_name", "duplicate_id", "display_name"),
    [
        (
            "shared_workdaysoap",
            "88888888-8888-8888-8888-888888888888",
            "Workday alternate",
        ),
        (
            "shared_commondataserviceforapps",
            "99999999-9999-9999-9999-999999999999",
            "Dataverse alternate",
        ),
    ],
)
def test_physical_connection_ambiguity_exposes_structured_candidates(
    connector_name: str,
    duplicate_id: str,
    display_name: str,
):
    payload = _connections()
    payload["value"].append(
        {
            "name": duplicate_id,
            "properties": {
                "apiId": (
                    f"/providers/Microsoft.PowerApps/apis/{connector_name}"
                ),
                "displayName": display_name,
                "statuses": [{"status": "Connected"}],
            },
        }
    )

    def runner(command, **_kwargs):
        if command[1:3] == ["auth", "list"]:
            return SimpleNamespace(
                returncode=0,
                stdout="[1] * maker@contoso.com Public\n",
                stderr="",
            )
        if command[1:3] == ["connectivity", "list-connections"]:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(payload),
                stderr="",
            )
        raise AssertionError(command)

    with pytest.raises(runtime.WorkdayConnectRuntimeError) as raised:
        runtime.verify_physical_connections(
            _state(),
            pac_resolver=lambda: Path("pac.exe"),
            runner=runner,
        )

    details = raised.value.details
    candidates = details["candidateConnections"]
    assert details["connector"] == connector_name
    assert {value["connectionId"] for value in candidates} == {
        duplicate_id,
        (
            WORKDAY_CONNECTION
            if connector_name == "shared_workdaysoap"
            else DATAVERSE_CONNECTION
        ),
    }
    assert duplicate_id not in str(raised.value)


def test_runtime_plan_reuses_recorded_connection_ids(monkeypatch):
    state = _state()
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")
    state["phases"]["connections"]["evidence"] = [
        {
            "action": "physical-connections-verified",
            "outcome": "verified",
            "connectionIds": {
                "workday": WORKDAY_CONNECTION,
                "dataverse": DATAVERSE_CONNECTION,
            },
        }
    ]
    duplicate_workday = "99999999-9999-9999-9999-999999999999"
    payload = _connections()
    payload["value"].append(
        {
            "name": duplicate_workday,
            "properties": {
                "apiId": (
                    "/providers/Microsoft.PowerApps/apis/shared_workdaysoap"
                ),
                "displayName": "Workday duplicate",
                "statuses": [{"status": "Connected"}],
            },
        }
    )

    def runner(command, **_kwargs):
        if command[1:3] == ["auth", "list"]:
            return SimpleNamespace(
                returncode=0,
                stdout="[1] * maker@contoso.com Public\n",
                stderr="",
            )
        if command[1:3] == ["connectivity", "list-connections"]:
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(payload),
                stderr="",
            )
        raise AssertionError(command)

    result = runtime.run_runtime_operation(
        state,
        apply=False,
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=_identity,
        authorization_runner=_authorization_preview_runner,
        runner=runner,
        query=_query_for(_records()),
        pac_resolver=lambda: Path("pac.exe"),
    )

    bindings = result["plan"]["connectionBindings"].values()
    assert next(
        binding["connectionId"]
        for binding in bindings
        if binding["connector"] == "shared_workdaysoap"
    ) == WORKDAY_CONNECTION


@pytest.mark.parametrize("connector", ["workday", "dataverse"])
def test_runtime_plan_rejects_connection_id_drift_after_verification(connector):
    state = _state()
    state["phases"]["connections"]["evidence"] = [
        {
            "action": "physical-connections-verified",
            "outcome": "verified",
            "connectionIds": {
                "workday": WORKDAY_CONNECTION,
                "dataverse": DATAVERSE_CONNECTION,
            },
        }
    ]

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="differs from the connection verified",
    ):
        runtime.run_runtime_operation(
            state,
            apply=False,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            **{f"{connector}_connection_id": "99999999-9999-9999-9999-999999999999"},
            **_discovery_dependencies(_records()),
        )


@pytest.mark.parametrize("connector", ["workday", "dataverse"])
@pytest.mark.parametrize("connected", [False, True])
@responses.activate
def test_connections_can_explicitly_verify_a_replacement_but_never_select_it_silently(
    monkeypatch, connector, connected,
):
    state = _api_state()
    recorded = {"workday": WORKDAY_CONNECTION, "dataverse": DATAVERSE_CONNECTION}
    state["phases"]["connections"]["evidence"] = [{
        "action": "physical-connections-verified",
        "connectionIds": recorded,
    }]
    original = deepcopy(state)
    items = _connections()["value"]
    replacement = items[0 if connector == "workday" else 1]
    replacement_id = "88888888-8888-4888-8888-888888888888"
    replacement["name"] = replacement_id
    replacement["properties"]["statuses"] = [
        {"status": "Connected" if connected else "Disconnected"},
    ]
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    responses.add(**native.list_connections(items=items))

    with pytest.raises(runtime.WorkdayConnectRuntimeError, match="Expected exactly one connected"):
        runtime.verify_physical_connections(state, pac_resolver=_no_pac)

    selection = {f"{connector}_connection_id": replacement_id}
    if connected:
        evidence = runtime.verify_physical_connections(state, pac_resolver=_no_pac, **selection)
        assert evidence["connectionIds"] == {**recorded, connector: replacement_id}
        assert evidence["replacedConnectors"] == [
            "Workday" if connector == "workday" else "Microsoft Dataverse",
        ]
    else:
        with pytest.raises(runtime.WorkdayConnectRuntimeError, match="Expected exactly one connected"):
            runtime.verify_physical_connections(state, pac_resolver=_no_pac, **selection)
    assert state == original


@pytest.mark.parametrize(
    ("confirm_workday_target", "confirm_connection_replacement"),
    [(False, False), (True, False), (False, True)],
)
@responses.activate
def test_controller_replaces_deleted_dataverse_only_after_confirmation_and_reopens_runtime(
    tmp_path, monkeypatch, confirm_workday_target, confirm_connection_replacement,
):
    import workday_connect as controller
    from workday_connect_model import PHASE_REQUIRED_ACTIONS
    from workday_connect_store import WorkdayConnectPlanChangedError, WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    state = _api_state()
    store.merge_section("scope", {**state["scope"], "workdayTenant": "contoso"})
    store.merge_section("operators", state["operators"])
    store.merge_section("endpoints", {"restBaseUrl": "https://example.workday.com/ccx/api"})
    for phase_id in ("preflight", "entra", "workday-admin"):
        for action in PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    store.complete_action("connections", "verify-package", evidence={"outcome": "verified"})
    monkeypatch.setattr(runtime, "authenticate_connections", lambda *_a, **_k: _api_token())
    responses.add(**native.list_connections(items=_connections()["value"]))
    args = SimpleNamespace(
        workday_connection_id=WORKDAY_CONNECTION,
        dataverse_connection_id=DATAVERSE_CONNECTION,
        confirm_workday_target=True,
        confirm_connection_replacement=False,
    )
    controller._record_connections(args, store)
    plan = {
        "phase": "runtime",
        "actions": ["Bind the reviewed connection references"],
        "scope": state["scope"],
        "connectionBindings": {"dataverse": DATAVERSE_CONNECTION},
    }
    _, old_hash = store.approve_plan("runtime", plan)
    for phase_id in ("runtime", "maker-validation"):
        for action in PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    before = store.load()
    saved = store.config_path.read_bytes()

    items = _connections()["value"]
    replacement_id = "88888888-8888-4888-8888-888888888888"
    items[1]["name"] = replacement_id
    items[1]["properties"]["displayName"] = "Replacement Dataverse"
    responses.reset()
    responses.add(**native.list_connections(items=items))
    args.dataverse_connection_id = replacement_id
    args.confirm_workday_target = confirm_workday_target
    args.confirm_connection_replacement = confirm_connection_replacement
    preview = controller._record_connections(args, store)
    assert preview["requiresConfirmation"] is True
    assert preview["replacedConnectors"] == ["Microsoft Dataverse"]
    assert preview["requiresConnectionReplacementConfirmation"] is True
    assert store.config_path.read_bytes() == saved

    args = controller.build_parser().parse_args([
        "record-connections",
        "--workday-connection-id", WORKDAY_CONNECTION,
        "--dataverse-connection-id", replacement_id,
        "--confirm-workday-target",
        "--confirm-connection-replacement",
    ])
    result = controller._record_connections(args, store)
    assert result["verified"] is True
    after = WorkdayConnectStore(tmp_path).load()
    evidence = next(
        item for item in after["phases"]["connections"]["evidence"]
        if item["action"] == "physical-connections-verified"
    )
    assert evidence["connectionIds"] == {
        "workday": WORKDAY_CONNECTION, "dataverse": replacement_id,
    }
    for phase_id in ("preflight", "entra", "workday-admin"):
        assert after["phases"][phase_id] == before["phases"][phase_id]
    for phase_id in ("runtime", "maker-validation"):
        phase = after["phases"][phase_id]
        assert phase["status"] == "pending"
        assert phase["completedActions"] == []
        assert phase["evidence"] == []
        assert phase["approvedPlanHash"] is None
    assert after["phases"]["connections"]["status"] == "complete"
    assert "verify-package" in after["phases"]["connections"]["completedActions"]
    assert after["status"] != "ready"
    with pytest.raises(WorkdayConnectPlanChangedError):
        store.verify_plan("runtime", plan, old_hash)


@pytest.mark.parametrize("authorization_exists", [False, True])
@pytest.mark.parametrize("scenario", ["partial-failure", "concurrent-create"])
def test_runtime_retry_uses_real_approval_and_preserves_verified_progress(
    tmp_path, monkeypatch, authorization_exists, scenario,
):
    from workday_connect_model import PHASE_REQUIRED_ACTIONS
    from workday_connect_store import WorkdayConnectStore

    records = _authorization_records() if authorization_exists else _records()
    records.pop("teams", None)
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    state = _api_state()
    store.merge_section("scope", state["scope"])
    store.merge_section("operators", state["operators"])
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        for action in PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    administrator_phases = store.load()["phases"]
    monkeypatch.setattr(runtime, "_api_connections", lambda _context: _connections()["value"])
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh.exe")
    dependencies = {
        "token_provider": lambda *_args, **_kwargs: "token",
        "identity_provider": _identity,
        "query": _query_for(records),
    }

    def preview_authorization(command, **_kwargs):
        assert command[-1].endswith("-WhatIf")
        output = [
            (
                f"[reuse] delegatedauthorization {AUTHORIZATION_ID} (providertype 3)"
                if authorization_exists
                else "[create] would create delegatedauthorization (providertype 3)"
            ),
            "[create] would create access team (teamtype 1)",
            *[
                f"[create] would share '{name}' with the team"
                for name in records["flows"]
            ],
            "[FAIL] GetTeamsForBotId returned 0 teams",
            *[
                f"[FAIL] {flow['workflowid']} is NOT shared with the team with WriteAccess"
                for flow in records["flows"].values()
            ],
            "Verification FAILED - see [FAIL] lines above.",
        ]
        return SimpleNamespace(returncode=1, stdout="\n".join(output), stderr="")

    preview = runtime.run_runtime_operation(
        store.load(), apply=False,
        authorization_runner=preview_authorization, **dependencies,
    )
    assert preview["authorizationPreview"]["outcome"] == "changes-required"
    _, approved_hash = store.approve_plan("runtime", preview["plan"])

    def updater(_url, _token, entity_set, record_id, data):
        collection, key = {
            "connectionreferences": ("references", "connectionreferenceid"),
            "workflows": ("flows", "workflowid"),
        }[entity_set]
        for row in records[collection].values():
            if row.get(key) == record_id:
                row.update(data)
                return True
        raise AssertionError((entity_set, record_id))

    def create_authorization():
        created = _authorization_records()
        records["authorizations"] = created["authorizations"]
        records["teams"] = created["teams"]

    def incomplete_authorization(command, **_kwargs):
        create_authorization()
        return SimpleNamespace(
            returncode=1, stdout="[FAIL] Final flow-share verification failed.", stderr="",
        )

    def apply(runner):
        return runtime.run_runtime_operation(
            store.load(), apply=True, approved_hash=approved_hash,
            verifier=lambda plan, digest: store.verify_plan("runtime", plan, digest),
            updater=updater, authorization_runner=runner,
            stage_recorder=lambda action, evidence: store.complete_action(
                "runtime", action, evidence=evidence,
            ),
            **dependencies,
        )

    if scenario == "partial-failure":
        with pytest.raises(runtime.WorkdayConnectRuntimeError, match="authorization failed"):
            apply(incomplete_authorization)
        assert set(store.load()["phases"]["runtime"]["completedActions"]) == {
            "connection-references-bound", "runtime-flows-active",
        }
    else:
        create_authorization()

    def verified_authorization(command, **_kwargs):
        assert f"-ExpectedAuthorizationId '{AUTHORIZATION_ID}'" in command[-1]
        assert f"-ExpectedTeamId '{TEAM_ID}'" in command[-1]
        return SimpleNamespace(
            returncode=0, stdout="Dataverse authorization is in place.", stderr="",
        )

    result = apply(verified_authorization)

    assert result["applied"]["verified"] is True
    saved = store.load()
    assert saved["phases"]["runtime"]["approvedPlanHash"] == approved_hash
    assert {
        "connection-references-bound", "runtime-flows-active",
        "delegated-authorization-configured",
    } <= set(saved["phases"]["runtime"]["completedActions"])
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        assert saved["phases"][phase_id] == administrator_phases[phase_id]


def test_runtime_apply_verifies_all_mutations(monkeypatch, capsys):
    records = _records()
    verified_hashes = []
    recorded_stages = []

    def updater(_url, _token, entity_set, record_id, data):
        if entity_set == "connectionreferences":
            for value in records["references"].values():
                if value["connectionreferenceid"] == record_id:
                    value.update(data)
                    return True
        if entity_set == "workflows":
            for value in records["flows"].values():
                if value["workflowid"] == record_id:
                    value.update(data)
                    return True
        raise AssertionError((entity_set, record_id, data))

    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh.exe")

    def authorization_runner(command, **_kwargs):
        invocation = command[-1]
        assert "-PreferredUsername 'maker@contoso.com'" in invocation
        assert "-WorkflowId @(" in invocation
        for value in records["flows"].values():
            assert value["workflowid"] in invocation
        assert (
            f"-TeamName '{TEAM_NAME}'" in invocation
        )
        assert "-WhatIf" not in invocation
        return SimpleNamespace(
            returncode=0,
            stdout="Dataverse authorization is in place.",
            stderr="",
        )

    result = runtime.run_runtime_operation(
        _state(),
        apply=True,
        approved_hash="approved",
        verifier=lambda plan, approved_hash: verified_hashes.append(
            (plan["planHash"], approved_hash)
        ),
        token_provider=lambda *_args, **_kwargs: "token",
        identity_provider=_identity,
        updater=updater,
        authorization_runner=authorization_runner,
        stage_recorder=lambda action, evidence: recorded_stages.append(
            (action, evidence["outcome"])
        ),
        **_discovery_dependencies(records),
    )

    assert len(verified_hashes) == 1
    assert len(verified_hashes[0][0]) == 64
    assert verified_hashes[0][1] == "approved"
    assert "plan" not in result
    assert result["applied"]["verified"] is True
    assert recorded_stages == [
        ("connection-references-bound", "verified"),
        ("runtime-flows-active", "verified"),
        ("delegated-authorization-configured", "verified"),
    ]
    assert all(value["connectionid"] for value in records["references"].values())
    assert all(
        value["statecode"] == 1 and value["statuscode"] == 2
        for value in records["flows"].values()
    )
    messages = capsys.readouterr().err
    script = "alm/Enable-CosmosDAFlowAuthorization.ps1"
    assert (
        f"[INFO] Running {script} once for 3 reviewed Workday flows in "
        "Development."
    ) in messages
    assert (
        f"[INFO] {script} completed in Development; Dataverse authorization "
        "was verified."
    ) in messages
    assert messages.count("Dataverse authorization was verified.") == 1
    assert result["applied"]["delegatedAuthorization"] == {
        "outcome": "verified",
        "realm": "dev",
        "teamName": TEAM_NAME,
        "workflowCount": 3,
    }
    assert len(result["applied"]["flows"]) == 3
    assert "[ERROR]" not in messages


def test_runtime_records_verified_stages_before_later_failure(monkeypatch, capsys):
    records = _records()
    recorded_stages = []

    def updater(_url, _token, entity_set, record_id, data):
        collections = {
            "connectionreferences": records["references"].values(),
            "workflows": records["flows"].values(),
        }
        if entity_set in collections:
            id_key = (
                "connectionreferenceid"
                if entity_set == "connectionreferences"
                else "workflowid"
            )
            for value in collections[entity_set]:
                if value[id_key] == record_id:
                    value.update(data)
                    return True
        raise AssertionError((entity_set, record_id, data))

    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh.exe")

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="authorization failed",
    ):
        runtime.run_runtime_operation(
            _state(),
            apply=True,
            approved_hash="approved",
            verifier=lambda *_args: None,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            updater=updater,
            authorization_runner=lambda *_args, **_kwargs: SimpleNamespace(
                returncode=1,
                stdout="[FAIL] denied",
                stderr="",
            ),
            stage_recorder=lambda action, _evidence: recorded_stages.append(action),
            **_discovery_dependencies(records),
        )

    assert recorded_stages == [
        "connection-references-bound",
        "runtime-flows-active",
    ]
    assert all(value["connectionid"] for value in records["references"].values())
    assert all(
        value["statecode"] == 1 and value["statuscode"] == 2
        for value in records["flows"].values()
    )
    messages = capsys.readouterr().err
    script = "alm/Enable-CosmosDAFlowAuthorization.ps1"
    assert f"[INFO] Running {script} once for 3 reviewed Workday flows" in messages
    assert f"[ERROR] {script} failed in Development" in messages
    assert "explicit [FAIL] result" in messages
    assert "Dataverse authorization was verified." not in messages


def test_runtime_requires_completed_connection_phase():
    state = _state()
    state["phases"]["connections"]["status"] = "active"

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="connection sign-ins",
    ):
        runtime.run_runtime_operation(
            state,
            apply=True,
            approved_hash="approved",
            verifier=lambda *_args: None,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            **_discovery_dependencies(_records()),
        )


def test_runtime_plan_rejects_same_named_flow_outside_package():
    records = _records()
    first_flow = next(iter(records["flows"].values()))
    original_id = first_flow["workflowid"]

    def query(_url, _token, entity_set, _select, filter_expr=None):
        if entity_set == "solutioncomponents":
            return [
                {"objectid": flow["workflowid"], "componenttype": 29}
                for flow in records["flows"].values()
                if flow["workflowid"] != original_id
            ]
        return _query_for(records)(
            _url,
            _token,
            entity_set,
            _select,
            filter_expr,
        )

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="outside the selected installed package",
    ):
        runtime.run_runtime_operation(
            _state(),
            apply=False,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            query=query,
            pac_resolver=lambda: Path("pac.exe"),
            runner=_pac_runner,
        )


def test_runtime_connection_inventory_timeout_is_structured():
    def timed_out(command, **_kwargs):
        if command[1:3] == ["auth", "list"]:
            return SimpleNamespace(
                returncode=0,
                stdout="[1] * maker@contoso.com Public\n",
                stderr="",
            )
        raise __import__("subprocess").TimeoutExpired(command, 120)

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="within 2 minutes",
    ):
        runtime.run_runtime_operation(
            _state(),
            apply=False,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            query=_query_for(_records()),
            pac_resolver=lambda: Path("pac.exe"),
            runner=timed_out,
        )


def test_runtime_ambiguity_reports_only_safe_display_names():
    records = _records()
    connections = [
        {
            "name": WORKDAY_CONNECTION,
            "properties": {
                "apiId": ("/providers/Microsoft.PowerApps/apis/shared_workdaysoap"),
                "displayName": "Workday Primary",
                "statuses": [{"status": "Connected"}],
            },
        },
        {
            "name": "raw-connection-id-that-must-not-appear",
            "properties": {
                "apiId": ("/providers/Microsoft.PowerApps/apis/shared_workdaysoap"),
                "displayName": "Workday Secondary",
                "statuses": [{"status": "Connected"}],
            },
        },
        {
            "name": DATAVERSE_CONNECTION,
            "properties": {
                "apiId": (
                    "/providers/Microsoft.PowerApps/apis/"
                    "shared_commondataserviceforapps"
                ),
                "displayName": "Dataverse",
                "statuses": [{"status": "Connected"}],
            },
        },
    ]

    def runner(command, **_kwargs):
        if command[1:3] == ["auth", "list"]:
            return SimpleNamespace(
                returncode=0,
                stdout="[1] * maker@contoso.com Public\n",
                stderr="",
            )
        return SimpleNamespace(
            returncode=0,
            stdout=__import__("json").dumps({"value": connections}),
            stderr="",
        )

    with pytest.raises(runtime.WorkdayConnectRuntimeError) as exc_info:
        runtime.run_runtime_operation(
            _state(),
            apply=False,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=_identity,
            query=_query_for(records),
            pac_resolver=lambda: Path("pac.exe"),
            runner=runner,
        )

    message = str(exc_info.value)
    assert "Workday Primary" in message
    assert "Workday Secondary" in message
    assert WORKDAY_CONNECTION not in message
    assert "raw-connection-id-that-must-not-appear" not in message


def test_runtime_rejects_a_different_dataverse_identity():
    import workday_connect_auth as auth

    def mismatch(_token, *, preferred_username):
        raise auth.WorkdayConnectIdentityError(
            "Dataverse authentication used a different account from the "
            "selected Environment Maker."
        )

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="different account",
    ):
        runtime.run_runtime_operation(
            _state(),
            apply=False,
            token_provider=lambda *_args, **_kwargs: "token",
            identity_provider=mismatch,
            **_discovery_dependencies(_records()),
        )


def test_runtime_authorization_timeout_is_structured(monkeypatch, capsys):
    plan = {
        "scope": {
            "realm": "test",
            "realmDisplayName": "Test",
            "dataverseUrl": "https://contoso.crm.dynamics.com",
            "makerUsername": "maker@contoso.com",
        },
        "flows": [{"name": "Get Employee Information"}],
        "delegatedAuthorization": {
            "script": "alm/Enable-CosmosDAFlowAuthorization.ps1",
            "botId": BOT_ID,
            "workflowIds": ["workflow-id"],
            "teamName": "ESS DA HR Workday - Test",
        },
    }

    def timed_out(command, **_kwargs):
        raise __import__("subprocess").TimeoutExpired(command, 600)

    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")
    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="within 10 minutes",
    ):
        runtime._run_authorization(
            plan,
            runner=timed_out,
        )

    messages = capsys.readouterr().err
    script = "alm/Enable-CosmosDAFlowAuthorization.ps1"
    assert (
        f"[INFO] Running {script} once for 1 reviewed Workday flows in Test."
    ) in messages
    assert (
        f"[ERROR] {script} failed in Test: "
        "execution did not finish within 10 minutes."
    ) in messages
    assert "Dataverse authorization was verified." not in messages


def test_runtime_authorization_accepts_first_time_whatif_preview(monkeypatch):
    workflow_ids = [
        "44444444-4444-4444-4444-000000000001",
        "44444444-4444-4444-4444-000000000002",
        "44444444-4444-4444-4444-000000000003",
    ]
    flow_names = [
        "Get Employee Information",
        "Get Employee Time Off",
        "Get Employee Time Off Balances",
    ]
    plan = {
        "scope": {
            "realm": "test",
            "realmDisplayName": "Test",
            "dataverseUrl": "https://contoso.crm.dynamics.com",
            "makerUsername": "maker@contoso.com",
        },
        "flows": [
            {"name": name, "workflowId": workflow_id}
            for name, workflow_id in zip(flow_names, workflow_ids, strict=True)
        ],
        "delegatedAuthorization": {
            "script": "alm/Enable-CosmosDAFlowAuthorization.ps1",
            "botId": BOT_ID,
            "workflowIds": workflow_ids,
            "teamName": "ESS DA HR Workday - Test",
        },
    }
    output = "\n".join(
        [
            "  [create] would create delegatedauthorization (providertype 3)",
            "  [create] would create access team (teamtype 1)",
            *[
                f"  [create] would share '{name}' with the team"
                for name in flow_names
            ],
            (
                "  [FAIL] GetTeamsForBotId returned 0 teams; Flow-RP takes "
                "the first and expects exactly one"
            ),
            *[
                f"  [FAIL] {workflow_id} is NOT shared with the team "
                "with WriteAccess"
                for workflow_id in workflow_ids
            ],
            "Verification FAILED - see [FAIL] lines above.",
        ]
    )
    commands = []

    def runner(command, **_kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=1, stdout=output, stderr="")

    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")
    result = runtime._run_authorization(plan, runner=runner, preview=True)

    assert len(commands) == 1
    assert commands[0][-1].endswith("-WhatIf")
    assert result == {
        "outcome": "changes-required",
        "realm": "test",
        "teamName": "ESS DA HR Workday - Test",
        "workflowCount": 3,
        "changesRequired": True,
    }


def test_runtime_authorization_rejects_unsafe_whatif_preview(monkeypatch):
    plan = {
        "scope": {
            "realm": "test",
            "realmDisplayName": "Test",
            "dataverseUrl": "https://contoso.crm.dynamics.com",
            "makerUsername": "maker@contoso.com",
        },
        "flows": [{"name": "Get Employee Information"}],
        "delegatedAuthorization": {
            "script": "alm/Enable-CosmosDAFlowAuthorization.ps1",
            "botId": BOT_ID,
            "workflowIds": [
                "44444444-4444-4444-4444-000000000001",
            ],
            "teamName": "ESS DA HR Workday - Test",
        },
    }
    output = "\n".join(
        [
            "  [reuse] delegatedauthorization authorization-id",
            "  [create] would create access team (teamtype 1)",
            (
                "  [create] would share 'Get Employee Information' "
                "with the team"
            ),
            "Access denied while reading workflow shares.",
        ]
    )
    monkeypatch.setattr(runtime.shutil, "which", lambda _name: "pwsh")

    with pytest.raises(
        runtime.WorkdayConnectRuntimeError,
        match="unsafe or ambiguous",
    ):
        runtime._run_authorization(
            plan,
            runner=lambda *_args, **_kwargs: SimpleNamespace(
                returncode=1,
                stdout=output,
                stderr="",
            ),
            preview=True,
        )
