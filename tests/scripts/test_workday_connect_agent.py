# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tests for live native Workday agent completion evidence."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


def _state():
    from workday_connect_model import default_state

    state = default_state()
    state["scope"].update(
        {
            "environmentId": "environment-id",
            "dataverseUrl": "https://example.crm.dynamics.com",
            "agent": {
                "slug": "ess-hr",
                "botId": "bot-id",
                "schemaName": "contoso",
            },
        }
    )
    state["operators"]["powerPlatformMaker"] = {"username": "maker@example.com"}
    return state


@pytest.mark.parametrize("broken", [False, True])
def test_local_prerequisite_workspace_validates_required_runtime_mappings(
    tmp_path, broken,
):
    import workday_connect_agent as agent

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path)
    if broken:
        (
            tmp_path / "workspace" / "agents" / "ess-hr"
            / "topics" / "runtime-template.mcs.yml"
        ).unlink()
        with pytest.raises(agent.WorkdayConnectAgentError, match="Mapped topic file is missing"):
            agent.verify_local_runtime_workspace(tmp_path, _state())
    else:
        assert agent.verify_local_runtime_workspace(tmp_path, _state()) == {
            "verifiedTopics": 3,
        }


def _complete_preflight(store) -> None:
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )
    store.set_phase_status("preflight", "complete")


def _advance_administrator_to_completion(store, phase_id: str) -> None:
    for substage in (
        "administrator-engaged",
        "handoff-presented",
        "awaiting-completion",
        "completion-confirmed",
    ):
        store.record_administrator_progress(phase_id, substage)


def _entra_partial_evidence() -> dict:
    checks = {
        name: {
            "outcome": "verified",
            "provenance": "microsoft-graph",
        }
        for name in (
            "samlMode",
            "signingCertificate",
            "connectorPreauthorized",
            "graphDelegatedPermissions",
            "adminConsent",
            "userAssignment",
        )
    }
    checks.update(
        {
            "samlIdentifier": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": "http://www.workday.com/contoso_impl",
            },
            "connectorResourceUri": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": "http://www.workday.com/contoso_impl",
            },
            "applicationIdUri": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": "api://44444444-4444-4444-4444-444444444444",
            },
            "nameId": {
                "outcome": "verified",
                "provenance": "microsoft-graph",
                "observedValue": "user.userPrincipalName",
            },
            "samlSigningOption": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": "Sign SAML response and assertion",
            },
            "existingScopesPreserved": {
                "outcome": "verified",
                "provenance": "microsoft-graph",
                "observedValue": "preserved",
            },
            "authorizedClientsPreserved": {
                "outcome": "verified",
                "provenance": "microsoft-graph",
                "observedValue": "preserved",
            },
            "permissionsPreserved": {
                "outcome": "verified",
                "provenance": "microsoft-graph",
                "observedValue": "preserved",
            },
        }
    )
    app_id = "44444444-4444-4444-4444-444444444444"
    return {
        "selectedDirectoryId": (
            "00000000-0000-0000-0000-000000000000"
        ),
        "selectedDirectoryDisplayName": "Contoso",
        "applicationId": app_id,
        "samlIdentifier": "http://www.workday.com/contoso_impl",
        "connectorResourceUri": "http://www.workday.com/contoso_impl",
        "applicationIdUri": f"api://{app_id}",
        "applicationDisplayName": "Workday",
        "applicationObjectId": (
            "55555555-5555-5555-5555-555555555555"
        ),
        "servicePrincipalId": (
            "66666666-6666-6666-6666-666666666666"
        ),
        "applicationIdentifierUris": [
            "http://www.workday.com/contoso_impl",
            f"api://{app_id}",
        ],
        "applicationReplyUrls": [
            "https://www.workday.com/saml/acs",
        ],
        "scopeGuid": "77777777-7777-7777-7777-777777777777",
        "replyUrl": "https://www.workday.com/saml/acs",
        "microsoftEntraIdentifier": (
            "https://sts.windows.net/"
            "00000000-0000-0000-0000-000000000000/"
        ),
        "loginUrl": (
            "https://login.microsoftonline.com/"
            "00000000-0000-0000-0000-000000000000/saml2"
        ),
        "entraChecks": checks,
        "nameIdSource": "user.userPrincipalName",
        "samlSigningOption": "Sign SAML response and assertion",
        "certificateThumbprint": "AA11",
        "certificateValidFrom": "2026-01-01T00:00:00Z",
        "certificateValidTo": "2027-01-01T00:00:00Z",
        "scopePreservationOutcome": "preserved",
        "authorizedClientPreservationOutcome": "preserved",
        "permissionPreservationOutcome": "preserved",
    }


def _workday_partial_evidence() -> dict:
    return {
        "identityProviderOutcome": "verified-entra-issuer",
        "enabledServiceProviderId": (
            "http://www.workday.com/contoso_impl"
        ),
        "certificateSelectionOutcome": (
            "entra-signing-certificate-selected"
        ),
        "certificateValidityOutcome": (
            "matches-verified-entra-certificate"
        ),
        "oauthClientId": "safe-client-id",
        "oauthTokenUrl": (
            "https://example.workday.com/ccx/oauth2/"
            "contoso_impl/token"
        ),
        "restBaseUrl": "https://example.workday.com/ccx/api",
        "soapBaseUrl": "https://example.workday.com/ccx/service",
        "authenticationPolicyOutcome": "existing-active-policy",
        "networkReadinessOutcome": "confirmed-hosts-allowed",
        "apiClientOutcome": "existing-client-verified",
        "clientGrantType": "saml-bearer",
        "includeWorkdayOwnedScope": "yes",
        "identityProviderSsoServiceUrl": (
            "https://login.microsoftonline.com/"
            "00000000-0000-0000-0000-000000000000/saml2"
        ),
        "signOnRedirectUrl": "https://www.workday.com/saml/acs",
        "rolloutType": "limited-or-test",
        "employeeSecurityGroup": "ESS Workday Pilot Employees",
        "publicWorkerReportsOutcome": "get-permission-verified",
        "integrationPermissionsGetOutcome": "get-permission-verified",
        "functionalAreaScopes": [
            "Core Payroll",
            "Organizations and Roles",
            "Staffing",
            "Time Off and Leave",
        ],
        "optionalDomains": [],
    }


def _write_workspace(root: Path) -> None:
    agent = root / "workspace" / "agents" / "ess-hr"
    topics = agent / "topics"
    topics.mkdir(parents=True)
    component_map = {}
    for index in (1, 2):
        path = f"topics/workday-{index}.mcs.yml"
        topics.joinpath(f"workday-{index}.mcs.yml").write_text(
            "kind: AdaptiveDialog\n",
            encoding="utf-8",
        )
        component_map[path] = {
            "componentKind": "DialogComponent",
            "componentId": f"topic-{index}",
            "schemaName": f"contoso.topic.WorkdayTopic{index}",
            "displayName": f"Workday Topic {index}",
        }
    agent.joinpath(".component-map.json").write_text(
        json.dumps(component_map),
        encoding="utf-8",
    )
    local = root / ".local"
    local.mkdir()
    local.joinpath("config.json").write_text(
        json.dumps(
            {
                "releaseLine": "da",
                "environmentId": "environment-id",
                "activeAgent": "ess-hr",
                "powerPlatformApiEndpoint": ("https://api.test.powerplatform.com"),
                "agent": {
                    "slug": "ess-hr",
                    "botId": "bot-id",
                    "schemaName": "contoso",
                    "folder": str(agent),
                    "releaseLine": "da",
                },
                "agents": [
                    {
                        "slug": "ess-hr",
                        "botId": "bot-id",
                        "schemaName": "contoso",
                        "folder": str(agent),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def _write_runtime_wiring(root: Path, *, nested_call: bool = False) -> None:
    agent = root / "workspace" / "agents" / "ess-hr"
    component_map_path = agent / ".component-map.json"
    component_map = json.loads(
        component_map_path.read_text(encoding="utf-8")
    )
    runtime_schema = (
        "contoso.topic.WorkdaySystemSetRuntimeTemplateConfigurations"
    )
    topics = agent / "topics"
    topics.joinpath("conversation-start.mcs.yml").write_text(
        (
            "kind: AdaptiveDialog\n"
            "beginDialog:\n"
            "  kind: OnConversationStart\n"
            "  actions:\n"
            "    - kind: BeginDialog\n"
            "      dialog: contoso.topic.System-UserContext-Createglobalvariables\n"
            "    - kind: SendActivity\n"
            "      activity: Welcome\n"
            "    - kind: BeginDialog\n"
            f"      dialog: {runtime_schema}\n"
            "    - kind: BeginDialog\n"
            "      dialog: contoso.topic.System-UserContext-Validate\n"
        ),
        encoding="utf-8",
    )
    topics.joinpath("runtime-template.mcs.yml").write_text(
        "kind: AdaptiveDialog\nbeginDialog:\n  kind: OnRedirect\n",
        encoding="utf-8",
    )
    user_context_actions = (
        "  actions:\n"
        "    - kind: BeginDialog\n"
        f"      dialog: {runtime_schema}\n"
        if nested_call
        else "  actions: []\n"
    )
    topics.joinpath("user-context-v2.mcs.yml").write_text(
        "kind: AdaptiveDialog\nbeginDialog:\n  kind: OnRedirect\n"
        + user_context_actions,
        encoding="utf-8",
    )
    component_map.update(
        {
            "topics/conversation-start.mcs.yml": {
                "componentKind": "DialogComponent",
                "componentId": "conversation-start",
                "schemaName": "contoso.topic.ConversationStart",
                "displayName": "Conversation Start",
            },
            "topics/runtime-template.mcs.yml": {
                "componentKind": "DialogComponent",
                "componentId": "runtime-template",
                "schemaName": runtime_schema,
                "displayName": (
                    "Workday [System] - 1: Set Runtime Template "
                    "Configurations"
                ),
            },
            "topics/user-context-v2.mcs.yml": {
                "componentKind": "DialogComponent",
                "componentId": "user-context-v2",
                "schemaName": (
                    "contoso.topic.WorkdaySystemGetUserContextV2"
                ),
                "displayName": (
                    "Workday [System] - 1: Set User Context V2"
                ),
            },
        }
    )
    component_map_path.write_text(
        json.dumps(component_map),
        encoding="utf-8",
    )


class _VerifiedClient:
    def __init__(self):
        self.signed_in_username = ""
        self.expectations = []

    def authenticate(self, preferred_username=None):
        self.signed_in_username = preferred_username

    def verify_dialog_components(self, expectations):
        self.expectations = expectations
        return {
            "verifiedComponents": len(expectations),
            "activeComponents": len(expectations),
            "blockingDiagnostics": [],
        }


@pytest.fixture
def promoted_verification(tmp_path, monkeypatch):
    import workday_connect_agent as agent
    from minimalbot_evaluation import reviewed_workday_topic_schemas
    from tests.conftest import require_validated_mock
    from tests.mocks import agentbuilder_connectivity as ab

    require_validated_mock(ab)
    _write_workspace(tmp_path)
    source_schema = "gptagent_copilotforemployeeselfservicehr"
    source_identity = {
        "environmentId": "00000000-0000-4000-8000-000000001111",
        "environmentUrl": "https://source.crm.dynamics.com",
        "tenantId": "00000000-0000-4000-8000-000000002222",
        "agentId": "00000000-0000-4000-8000-000000003333",
        "agentSchemaName": source_schema, "agentSlug": "ess-hr",
        "almFamilyId": "family-id", "commitSha": "dev123",
    }
    foundation_path = tmp_path / ".local" / "config.json"
    foundation = json.loads(foundation_path.read_text(encoding="utf-8"))
    foundation["environmentId"] = source_identity["environmentId"]
    foundation["tenantId"] = source_identity["tenantId"]
    for selected in (foundation["agent"], *foundation["agents"]):
        selected.update(botId=source_identity["agentId"], schemaName=source_schema)
    foundation_path.write_text(json.dumps(foundation), encoding="utf-8")
    target_identity = {
        **source_identity,
        "environmentId": "00000000-0000-4000-8000-000000004444",
        "environmentUrl": "https://target.crm.dynamics.com",
        "agentId": "00000000-0000-4000-8000-000000005555",
        "sourceAgentId": source_identity["agentId"],
        "agentSchemaName": f"{source_schema}_test", "commitSha": "test123",
    }
    state = _state()
    state["activeTargetRealm"] = "test"
    state["targets"]["dev"] = {"identity": source_identity}
    state["targets"]["test"] = {
        "identity": target_identity, "deploymentStatus": "blocked",
    }
    state["scope"].update(
        environmentId=target_identity["environmentId"],
        dataverseUrl=target_identity["environmentUrl"],
        entraTenantId=target_identity["tenantId"], ring="prod",
        agent={
            "slug": "ess-hr", "botId": target_identity["agentId"],
            "schemaName": target_identity["agentSchemaName"],
        },
    )
    payload = ab.dialog_components([
        ab.dialog_component_change(schema_name=schema)
        for schema in sorted(reviewed_workday_topic_schemas(
            target_identity["agentSchemaName"], realm="test",
        ))
    ])
    target_schema = target_identity["agentSchemaName"]
    runtime = f"{target_schema}.topic.WorkdaySystemSetRuntimeTemplateConfigurations"
    validation = f"{target_schema}.topic.System-UserContext-Validate"
    payload["botComponentChanges"].append(ab.dialog_component_change(
        schema_name=f"{target_schema}.topic.ConversationStart",
        dialog={
            "$kind": "AdaptiveDialog",
            "beginDialog": {"$kind": "OnConversationStart", "actions": [
                {"$kind": "BeginDialog", "dialog": {"literalValue": runtime}},
                {"$kind": "BeginDialog", "dialog": {"literalValue": validation}},
            ]},
        },
    ))
    for change in payload["botComponentChanges"]:
        change["component"]["state"] = "Active"
    observed = {"reads": [], "auth": []}

    def authenticate(ring, **kwargs):
        observed["auth"].append((ring, kwargs))
        return "token", target_identity["tenantId"], "maker@example.com"

    class ReadOnlyClient:
        def __init__(self, host, token, **kwargs):
            observed["host"] = host
            observed["client"] = kwargs

        def fetch_components(self, bot_id):
            observed["reads"].append(bot_id)
            return payload

    monkeypatch.setattr(agent, "authenticate_flightcheck", authenticate)
    monkeypatch.setattr(agent, "AgentBuilderClient", ReadOnlyClient)
    return state, payload, observed, foundation_path


@pytest.mark.parametrize("realm", ["test", "prod"])
@pytest.mark.parametrize("same_environment", [False, True])
@pytest.mark.parametrize("operation", [
    "verify_topic_activation", "verify_agent_binding", "verify_runtime_template_wiring",
])
def test_promoted_verification_reads_actual_target_without_local_topic_ids(
    tmp_path, promoted_verification, realm, same_environment, operation,
):
    import workday_connect_agent as agent
    from agentbuilder import derive_environment_host

    state, payload, observed, foundation_path = promoted_verification
    target = state["targets"].pop("test")
    old_schema = target["identity"]["agentSchemaName"]
    new_schema = old_schema.removesuffix("_test") + f"_{realm}"
    target["identity"]["agentSchemaName"] = new_schema
    state["activeTargetRealm"] = realm
    state["targets"][realm] = target
    state["scope"]["agent"]["schemaName"] = new_schema
    if same_environment:
        source = state["targets"]["dev"]["identity"]
        target["identity"].update(
            environmentId=source["environmentId"], environmentUrl=source["environmentUrl"],
        )
        state["scope"].update(
            environmentId=source["environmentId"], dataverseUrl=source["environmentUrl"],
        )
    payload.update(json.loads(json.dumps(payload).replace(old_schema, new_schema)))
    before = foundation_path.read_bytes()
    state_before = json.dumps(state, sort_keys=True)

    evidence = getattr(agent, operation)(tmp_path, state)

    assert evidence["botId"] == target["identity"]["agentId"]
    assert evidence["environmentId"] == target["identity"]["environmentId"]
    assert observed["reads"] == [target["identity"]["agentId"]]
    assert observed["host"] == derive_environment_host(
        target["identity"]["environmentId"], "prod",
    )
    assert observed["client"]["tenant_id"] == target["identity"]["tenantId"]
    auth = observed["auth"][0][1]
    assert auth["allow_write"] is False
    assert auth["include_connectivity"] is False
    assert auth["account_hint"] == "maker@example.com"
    assert foundation_path.read_bytes() == before
    assert json.dumps(state, sort_keys=True) == state_before
    if operation == "verify_runtime_template_wiring":
        assert evidence["runtimeTemplate"].startswith(new_schema + ".topic.")
        assert evidence["verifiedComponents"] == 3
    else:
        assert evidence["workdayTopics"]["active"] == 22


@pytest.mark.parametrize("defect", [
    "scope-agent", "scope-environment", "scope-tenant", "source-agent",
    "source-tenant", "family", "commit", "wrong-realm-schema", "account",
    "authenticated-tenant", "missing-topic", "inactive-topic", "inactive-state",
    "duplicate-topic", "malformed-payload", "misplaced-wiring",
])
def test_promoted_verification_rejects_mismatched_or_unready_target(
    tmp_path, promoted_verification, monkeypatch, defect,
):
    import workday_connect_agent as agent

    state, payload, observed, foundation_path = promoted_verification
    identity = state["targets"]["test"]["identity"]
    if defect == "scope-agent":
        state["scope"]["agent"]["botId"] = "different-agent"
    elif defect == "scope-environment":
        state["scope"]["environmentId"] = "different-environment"
    elif defect == "scope-tenant":
        state["scope"]["entraTenantId"] = "different-tenant"
    elif defect == "source-agent":
        identity["sourceAgentId"] = "different-source"
    elif defect == "source-tenant":
        source = json.loads(foundation_path.read_bytes())
        source["tenantId"] = "different-source-tenant"
        foundation_path.write_text(json.dumps(source), encoding="utf-8")
    elif defect == "family":
        identity["almFamilyId"] = "different-family"
    elif defect == "commit":
        identity["commitSha"] = ""
    elif defect == "wrong-realm-schema":
        schema = identity["agentSchemaName"].removesuffix("_test") + "_prod"
        identity["agentSchemaName"] = state["scope"]["agent"]["schemaName"] = schema
    elif defect in {"account", "authenticated-tenant"}:
        monkeypatch.setattr(agent, "authenticate_flightcheck", lambda *_a, **_k: (
            "token",
            "different-tenant" if defect == "authenticated-tenant" else identity["tenantId"],
            "different@example.com" if defect == "account" else "maker@example.com",
        ))
    elif defect == "missing-topic":
        payload["botComponentChanges"].pop(0)
    elif defect == "inactive-topic":
        payload["botComponentChanges"][0]["component"]["status"] = "Inactive"
    elif defect == "inactive-state":
        payload["botComponentChanges"][0]["component"]["state"] = "Inactive"
    elif defect == "duplicate-topic":
        payload["botComponentChanges"].append(payload["botComponentChanges"][0])
    elif defect == "malformed-payload":
        payload.pop("botComponentChanges")
    else:
        actions = payload["botComponentChanges"][-1]["component"]["dialog"]["beginDialog"]["actions"]
        actions.reverse()
    before = foundation_path.read_bytes()
    state_before = json.dumps(state, sort_keys=True)

    operation = (
        agent.verify_runtime_template_wiring
        if defect == "misplaced-wiring" else agent.verify_topic_activation
    )
    with pytest.raises(agent.WorkdayConnectAgentError):
        operation(tmp_path, state)

    assert foundation_path.read_bytes() == before
    assert json.dumps(state, sort_keys=True) == state_before
    if defect == "inactive-topic":
        assert observed["reads"] == [identity["agentId"]]


def test_same_environment_test_completes_native_verification_without_touching_dev(
    tmp_path, promoted_verification, monkeypatch,
):
    """Isolate unrelated profile gates; use real discovery, verifiers and state writes."""
    import workday_connect as controller
    import workday_connect_model as model
    import workday_connect_realms as realms
    from workday_connect_store import WorkdayConnectStore

    state, _payload, observed, foundation_path = promoted_verification
    source = state["targets"]["dev"]["identity"]
    source["sourceAgentId"] = source["agentId"]
    target = state["targets"]["test"]["identity"]
    target.update(
        environmentId=source["environmentId"], environmentUrl=source["environmentUrl"],
    )
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "environmentId": source["environmentId"], "dataverseUrl": source["environmentUrl"],
        "entraTenantId": source["tenantId"], "ring": "prod", "packageFlavor": "runtime",
        "agent": {
            "slug": source["agentSlug"], "botId": source["agentId"],
            "schemaName": source["agentSchemaName"],
        },
    })
    store.merge_section("operators", state["operators"])
    store.record_target_discovery("dev", source, ring="prod")
    for phase_id, actions in model.PHASE_REQUIRED_ACTIONS.items():
        for action in actions:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    dev_before = store.load()["targets"]["dev"]
    foundation_before = foundation_path.read_bytes()

    class RealmReadClient:
        tenant_id = source["tenantId"]
        api_version = realms.DEFAULT_API_VERSION

        def get_realms(self, agent_id):
            assert agent_id == source["agentId"]
            return {"routeRealm": 0, "siblingRealms": [
                {"realm": 1, "botId": target["agentId"]},
            ]}

        def get_agent(self, agent_id):
            identity = source if agent_id == source["agentId"] else target
            assert agent_id == identity["agentId"]
            return {"botId": agent_id, "schemaName": identity["agentSchemaName"]}

        def get_realm_configuration(self, agent_id, realm):
            identity = source if realm == 0 else target
            assert agent_id == identity["agentId"]
            return {
                "realm": realm, "cdsBotId": agent_id,
                "schemaName": identity["agentSchemaName"],
                "grsRepositoryId": identity["almFamilyId"],
                "commitSha": identity["commitSha"],
            }

    discovery_options = {
        "authenticator": lambda *_a, **_k: ("token", source["tenantId"]),
        "client_factory": lambda *_a, **_k: RealmReadClient(),
        "environment_loader": lambda *_a, **_k: [{
            "id": source["environmentId"], "instanceUrl": source["environmentUrl"],
        }],
    }
    discovery = realms.discover_and_record_realm_target(
        tmp_path, store, realm="test",
        environment_id=source["environmentId"],
        environment_url=source["environmentUrl"], **discovery_options,
    )
    assert discovery["realm"] == "test"
    assert store.load()["scope"]["agent"]["botId"] == target["agentId"]
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    for action in (
        "connection-references-bound", "runtime-flows-active",
        "delegated-authorization-configured",
    ):
        store.complete_action("runtime", action, evidence={"outcome": "verified"})
    monkeypatch.setattr(
        controller, "revalidate_active_realm_target",
        lambda root, actual_store: realms.revalidate_active_realm_target(
            root, actual_store, **discovery_options,
        ),
    )
    monkeypatch.setattr(controller, "_run_profile_gate", lambda *_a: {})
    monkeypatch.setattr(controller, "_run_final_readiness", lambda *_a: {})

    assert controller._record_topic_activation(SimpleNamespace(), store)["verified"]
    assert controller._record_runtime_template_wiring(SimpleNamespace(), store)["verified"]
    flow_names = model.load_catalog()["packages"]["runtime"]["agentConnectionFlowNames"]
    assert controller._record_agent_binding(SimpleNamespace(
        attachment_json=json.dumps({
            "outcome": "maker-confirmed", "botId": target["agentId"],
            "flowNames": flow_names,
            "parameterSharingOutcome": "enabled-for-exposed-connections",
        }),
    ), store)["verified"]
    completion = controller._record_validation(SimpleNamespace(
        evidence_json=json.dumps({
            "testUserCategory": "maker", "timestamp": "2026-10-26T18:00:00Z",
            "outcome": "passed",
        }),
    ), store)

    final = store.load()
    assert completion["lifecycleComplete"] is True
    assert final["status"] == "ready"
    assert final["targets"]["test"]["deploymentStatus"] == "ready"
    assert final["targets"]["dev"] == dev_before
    assert foundation_path.read_bytes() == foundation_before
    assert observed["reads"] == [target["agentId"]] * 3
    assert all(kwargs["allow_write"] is False for _ring, kwargs in observed["auth"])


def test_promoted_verification_retains_correlated_diagnostics_without_failing_activation(
    tmp_path, promoted_verification,
):
    from workday_connect_agent import verify_topic_activation

    state, payload, _observed, _foundation = promoted_verification
    component = payload["botComponentChanges"][0]["component"]
    component["dialog"]["diagnostics"] = [{
        "errorCode": "NotFound", "errorMessage": "CloudFlow not found",
        "referenceType": "CloudFlow",
    }]

    topics = verify_topic_activation(tmp_path, state)["workdayTopics"]

    assert topics["active"] == 22
    diagnostic, = topics["blockingDiagnostics"]
    assert diagnostic["componentId"] == component["id"]
    assert diagnostic["schemaName"] == component["schemaName"]
    assert diagnostic["errorCode"] == "NotFound"
    assert diagnostic["referenceType"] == "CloudFlow"


def test_promoted_verification_uses_verified_tenant_when_foundation_omits_it(
    tmp_path, promoted_verification,
):
    from workday_connect_agent import verify_topic_activation

    state, _payload, _observed, path = promoted_verification
    foundation = json.loads(path.read_bytes())
    foundation.pop("tenantId")
    state["targets"]["dev"]["identity"].pop("almFamilyId")
    path.write_text(json.dumps(foundation), encoding="utf-8")
    before = path.read_bytes()

    assert verify_topic_activation(tmp_path, state)["workdayTopics"]["active"] == 22
    assert path.read_bytes() == before


@pytest.mark.parametrize("operation", [
    "_record_topic_activation", "_record_runtime_template_wiring", "_record_agent_binding",
])
def test_promoted_recording_revalidates_identity_before_reads_or_evidence(
    tmp_path, promoted_verification, monkeypatch, operation,
):
    import workday_connect
    from workday_connect_realms import WorkdayConnectRealmError

    state, _payload, observed, _foundation = promoted_verification
    state["phases"]["runtime"]["completedActions"] = ["workday-topics-activated"]
    store = SimpleNamespace(workspace_root=tmp_path, load=lambda: state)
    args = SimpleNamespace(attachment_json=json.dumps({"outcome": "maker-confirmed"}))

    def reject(root, actual_store):
        assert root == tmp_path
        assert actual_store is store
        raise WorkdayConnectRealmError("The promoted identity changed.")

    monkeypatch.setattr(workday_connect, "revalidate_active_realm_target", reject)

    with pytest.raises(WorkdayConnectRealmError, match="identity changed"):
        getattr(workday_connect, operation)(args, store)

    assert observed["reads"] == []
    assert observed["auth"] == []


def test_agent_binding_is_built_from_live_checks_and_components(
    tmp_path: Path,
) -> None:
    from workday_connect_agent import verify_agent_binding

    _write_workspace(tmp_path)
    client = _VerifiedClient()

    evidence = verify_agent_binding(
        tmp_path,
        _state(),
        client_factory=lambda _config: client,
    )

    assert evidence["workdayTopics"] == {
        "expected": 2,
        "verified": 2,
        "active": 2,
        "blockingDiagnostics": [],
    }
    assert all(
        expectation["requireCleanDiagnostics"] is False
        for expectation in client.expectations
    )


def test_topic_activation_skips_checkpoints_and_allows_diagnostics(
    tmp_path: Path,
) -> None:
    from workday_connect_agent import verify_topic_activation

    _write_workspace(tmp_path)
    client = _VerifiedClient()

    def verify(expectations):
        client.expectations = expectations
        return {
            "verifiedComponents": len(expectations),
            "activeComponents": len(expectations),
            "blockingDiagnostics": [
                {
                    "errorCode": "NotFound",
                    "errorMessage": "CloudFlow not found",
                    "referenceType": "CloudFlow",
                }
            ],
        }

    client.verify_dialog_components = verify

    evidence = verify_topic_activation(
        tmp_path,
        _state(),
        client_factory=lambda _config: client,
    )

    assert evidence["workdayTopics"]["active"] == 2
    assert evidence["workdayTopics"]["blockingDiagnostics"]
    assert all(
        expectation["requireCleanDiagnostics"] is False
        for expectation in client.expectations
    )


def test_runtime_template_wiring_is_verified_against_live_topics(
    tmp_path: Path,
) -> None:
    from workday_connect_agent import verify_runtime_template_wiring

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path)
    client = _VerifiedClient()

    evidence = verify_runtime_template_wiring(
        tmp_path,
        _state(),
        client_factory=lambda _config: client,
        converter=lambda items: [
            {
                "key": item["key"],
                "success": True,
                "objectModel": {"$kind": "AdaptiveDialog", "key": item["key"]},
            }
            for item in items
        ],
    )

    assert evidence["verifiedComponents"] == 3
    assert evidence["runtimeTemplate"].endswith(
        "WorkdaySystemSetRuntimeTemplateConfigurations"
    )
    assert {item["componentId"] for item in client.expectations} == {
        "conversation-start",
        "runtime-template",
        "user-context-v2",
    }
    conversation_expectation = next(
        item
        for item in client.expectations
        if item["componentId"] == "conversation-start"
    )
    assert conversation_expectation["state"] == "Active"
    assert conversation_expectation["status"] == "Active"
    assert conversation_expectation["requireCleanDiagnostics"] is True


def test_runtime_template_wiring_rejects_wrong_conversation_start_position(
    tmp_path: Path,
) -> None:
    import pytest

    from workday_connect_agent import (
        WorkdayConnectAgentError,
        verify_runtime_template_wiring,
    )

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path)
    conversation_start = (
        tmp_path
        / "workspace"
        / "agents"
        / "ess-hr"
        / "topics"
        / "conversation-start.mcs.yml"
    )
    text = conversation_start.read_text(encoding="utf-8")
    text = text.replace(
        (
            "    - kind: SendActivity\n"
            "      activity: Welcome\n"
            "    - kind: BeginDialog\n"
            "      dialog: contoso.topic."
            "WorkdaySystemSetRuntimeTemplateConfigurations\n"
        ),
        (
            "    - kind: BeginDialog\n"
            "      dialog: contoso.topic."
            "WorkdaySystemSetRuntimeTemplateConfigurations\n"
            "    - kind: SendActivity\n"
            "      activity: Welcome\n"
        ),
    )
    conversation_start.write_text(text, encoding="utf-8")

    with pytest.raises(
        WorkdayConnectAgentError,
        match="immediately before User Context Validate",
    ):
        verify_runtime_template_wiring(
            tmp_path,
            _state(),
            client_factory=lambda _config: _VerifiedClient(),
        )


def test_runtime_template_wiring_rejects_obsolete_nested_call(
    tmp_path: Path,
) -> None:
    import pytest

    from workday_connect_agent import (
        WorkdayConnectAgentError,
        verify_runtime_template_wiring,
    )

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path, nested_call=True)

    with pytest.raises(
        WorkdayConnectAgentError,
        match="obsolete nested",
    ):
        verify_runtime_template_wiring(
            tmp_path,
            _state(),
            client_factory=lambda _config: _VerifiedClient(),
        )


def test_runtime_template_wiring_rejects_spoofed_component_schema(
    tmp_path: Path,
) -> None:
    import pytest

    from workday_connect_agent import (
        WorkdayConnectAgentError,
        verify_runtime_template_wiring,
    )

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path)
    component_map_path = (
        tmp_path
        / "workspace"
        / "agents"
        / "ess-hr"
        / ".component-map.json"
    )
    component_map = json.loads(
        component_map_path.read_text(encoding="utf-8")
    )
    component_map["topics/runtime-template.mcs.yml"]["schemaName"] = (
        "contoso.topic.UnrelatedDialog"
    )
    component_map_path.write_text(
        json.dumps(component_map),
        encoding="utf-8",
    )

    with pytest.raises(
        WorkdayConnectAgentError,
        match="does not match the reviewed",
    ):
        verify_runtime_template_wiring(
            tmp_path,
            _state(),
            client_factory=lambda _config: _VerifiedClient(),
        )


def test_runtime_template_wiring_rejects_recursive_yaml_alias(
    tmp_path: Path,
) -> None:
    import pytest

    from workday_connect_agent import (
        WorkdayConnectAgentError,
        verify_runtime_template_wiring,
    )

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path)
    conversation_start = (
        tmp_path
        / "workspace"
        / "agents"
        / "ess-hr"
        / "topics"
        / "conversation-start.mcs.yml"
    )
    conversation_start.write_text(
        (
            "kind: AdaptiveDialog\n"
            "beginDialog: &start\n"
            "  kind: OnConversationStart\n"
            "  actions:\n"
            "    - kind: BeginDialog\n"
            "      dialog: "
            "contoso.topic.WorkdaySystemSetRuntimeTemplateConfigurations\n"
            "  recursive: *start\n"
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        WorkdayConnectAgentError,
        match="recursive YAML alias",
    ):
        verify_runtime_template_wiring(
            tmp_path,
            _state(),
            client_factory=lambda _config: _VerifiedClient(),
        )


def test_runtime_template_wiring_requires_target_in_live_reread(
    tmp_path: Path,
) -> None:
    import pytest

    from minimalbot_evaluation import MinimalBotEvaluationError
    from workday_connect_agent import (
        WorkdayConnectAgentError,
        verify_runtime_template_wiring,
    )

    _write_workspace(tmp_path)
    _write_runtime_wiring(tmp_path)

    class MissingTargetClient(_VerifiedClient):
        def verify_dialog_components(self, expectations):
            assert any(
                item["componentId"] == "runtime-template"
                for item in expectations
            )
            raise MinimalBotEvaluationError(
                "missing component ID: runtime-template"
            )

    with pytest.raises(
        WorkdayConnectAgentError,
        match="did not retain",
    ):
        verify_runtime_template_wiring(
            tmp_path,
            _state(),
            client_factory=lambda _config: MissingTargetClient(),
            converter=lambda items: [
                {
                    "key": item["key"],
                    "success": True,
                    "objectModel": {
                        "$kind": "AdaptiveDialog",
                        "key": item["key"],
                    },
                }
                for item in items
            ],
        )


def test_agent_binding_rejects_environment_drift(tmp_path: Path) -> None:
    import pytest

    from workday_connect_agent import (
        WorkdayConnectAgentError,
        verify_agent_binding,
    )

    _write_workspace(tmp_path)
    state = _state()
    state["scope"]["environmentId"] = "other-environment"

    with pytest.raises(WorkdayConnectAgentError, match="different environments"):
        verify_agent_binding(
            tmp_path,
            state,
            client_factory=lambda _config: _VerifiedClient(),
        )


def test_controller_persists_phase_blocker(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import pytest

    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )
    store.set_phase_status("preflight", "complete")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "set-workday-tenant",
            "--tenant",
            "",
        ],
    )

    with pytest.raises(SystemExit) as exc:
        workday_connect.main()

    assert exc.value.code == 1
    status = WorkdayConnectStore(tmp_path).status()
    assert status["nextPhaseId"] == "entra"
    assert "operation" not in status["blocker"]
    assert status["blocker"]["summary"]
    assert status["blocker"]["nextAction"]


def test_controller_records_invocation_only_at_status_boundary(
    tmp_path: Path,
    monkeypatch,
) -> None:
    from contextlib import contextmanager

    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    migration_checks = []
    operation_guards = []

    @contextmanager
    def operation_guard(_store):
        operation_guards.append("entered")
        yield

    monkeypatch.setattr(
        WorkdayConnectStore,
        "operation_guard",
        operation_guard,
    )
    monkeypatch.setattr(
        workday_connect,
        "_ensure_migration_baseline",
        lambda _store: migration_checks.append("checked"),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "status",
        ],
    )
    workday_connect.main()
    workday_connect.main()
    assert migration_checks == []
    assert operation_guards == []
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "set-workday-tenant",
            "--tenant",
            "contoso_impl",
        ],
    )
    workday_connect.main()
    assert migration_checks == ["checked"]
    assert operation_guards == ["entered"]

    events = WorkdayConnectStore(tmp_path).load()["lifecycle"]["journal"]
    assert [event["event"] for event in events] == ["invoked"]


def test_auth_attribution_uses_workday_journey_and_command_phase() -> None:
    import workday_connect

    correlation_id = "6f7c8f9c-1234-4abc-9def-0123456789ab"
    store = SimpleNamespace(
        load=lambda: {
            "activeTargetRealm": "test",
            "scope": {"ring": "prod"},
            "lifecycle": {"correlationId": correlation_id},
        }
    )

    assert workday_connect._auth_attribution(store, "runtime-apply") == {
        "adk_capability": "connect",
        "connector": "workday",
        "correlation_id": correlation_id,
        "step_id": "runtime",
        "validation_realm": "test",
        "target_ring": "prod",
    }


def test_controller_parser_accepts_labeled_worksheet_files() -> None:
    import workday_connect

    entra = workday_connect.build_parser().parse_args(
        [
            "record-entra",
            "--verification-worksheet-file",
            "entra.txt",
        ]
    )
    workday = workday_connect.build_parser().parse_args(
        [
            "record-workday-admin",
            "--response-worksheet-file",
            "workday.txt",
        ]
    )

    assert entra.verification_worksheet_file == Path("entra.txt")
    assert workday.response_worksheet_file == Path("workday.txt")


@pytest.mark.parametrize(
    ("command", "option", "input_name"),
    [
        ("record-entra", "--verification-worksheet-file", "verification"),
        ("record-workday-admin", "--response-worksheet-file", "response"),
    ],
)
def test_controller_reads_completed_xlsx_worksheet(
    tmp_path: Path,
    command: str,
    option: str,
    input_name: str,
) -> None:
    import workday_connect
    from workday_connect_workbook import write_administrator_workbook

    path = write_administrator_workbook(
        tmp_path / "completed administrator workbook.xlsx",
        title="Microsoft Entra administrator handoff",
        administrator_role="Microsoft Entra administrator",
        actions=["Complete the required configuration."],
        capture_instructions=[
            {
                "information": "Application ID",
                "portalLocation": "Microsoft Entra admin center",
                "instruction": "Record the Application ID.",
                "exampleValue": "XXXX",
            }
        ],
        answers={"Application ID": "44444444-4444-4444-4444-444444444444"},
    )
    args = workday_connect.build_parser().parse_args([command, option, str(path)])

    result = workday_connect._json_input(
        args,
        input_name,
        "Entra verification",
        worksheet_parser=lambda _state, worksheet: {
            "worksheet": worksheet,
        },
        worksheet_state={},
    )

    assert result == {
        "worksheet": (
            "Application ID: 44444444-4444-4444-4444-444444444444\n"
        )
    }


def test_controller_returns_workbook_corrections_without_reopening_entra(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
) -> None:
    import workday_connect
    from workday_connect_store import WorkdayConnectStore
    from workday_connect_workbook import WORKDAY_ADMIN_WORKBOOK_PATH

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "workdayTenant": "contoso_impl",
        "entraTenantId": "00000000-0000-0000-0000-000000000000",
    })
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra", "collecting-evidence", valid_fields=_entra_partial_evidence()
    )
    workday_connect._record_entra(
        SimpleNamespace(verification_file=None, verification_json="{}"), store
    )
    _advance_administrator_to_completion(store, "workday-admin")
    before = store.load()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py", "--root", str(tmp_path),
            "record-workday-admin",
            "--response-worksheet-file", str(WORKDAY_ADMIN_WORKBOOK_PATH),
        ],
    )

    with pytest.raises(SystemExit) as caught:
        workday_connect.main()

    assert caught.value.code == 1
    payload = json.loads(
        capsys.readouterr().err.split(workday_connect.ERROR_MARKER, maxsplit=1)[1]
    )
    labels = {error["label"] for error in payload["details"]["fieldErrors"]}
    assert {"SAML row settings", "REST base URL", "SOAP base URL"} <= labels
    after = store.load()
    assert after["phases"]["entra"] == before["phases"]["entra"]
    assert after["phases"]["preflight"] == before["phases"]["preflight"]
    assert after["phases"]["workday-admin"]["status"] == "blocked"
    assert after["phases"]["connections"]["status"] == "pending"


def test_controller_parser_accepts_guided_entra_handoff() -> None:
    import workday_connect

    args = workday_connect.build_parser().parse_args(["entra-handoff"])

    assert args.discovery_file is None
    assert args.discovery_json is None


def test_controller_public_command_and_result_contract_is_stable(
    capsys,
) -> None:
    import argparse

    import workday_connect

    parser = workday_connect.build_parser()
    subparsers = next(
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )

    assert tuple(subparsers.choices) == (
        "status",
        "discover-realm-target",
        "set-workday-tenant",
        "entra-handoff",
        "record-entra",
        "administrator-stage",
        "record-administrator-evidence",
        "workday-admin-packet",
        "record-workday-admin",
        "runtime-plan",
        "runtime-apply",
        "runtime-approve",
        "record-connections",
        "record-topic-activation",
        "record-runtime-template-wiring",
        "record-agent-binding",
        "record-validation",
        "record-validation-failure",
        "preflight",
        "repair-dataverse-target",
        "prepare-connections",
        "prepare-connections-approve",
    )

    workday_connect._emit("status", {"status": "in-progress"})
    output = capsys.readouterr().out
    payload = json.loads(
        output.split(workday_connect.RESULT_MARKER, maxsplit=1)[1]
    )

    assert payload == {
        "contractVersion": 4,
        "operation": "status",
        "status": "in-progress",
    }


@pytest.mark.parametrize(
    "command",
    ("begin-employee-test", "abandon-employee-test"),
)
def test_retired_employee_test_commands_are_rejected(command: str) -> None:
    import workday_connect

    with pytest.raises(SystemExit):
        workday_connect.build_parser().parse_args([command])


def test_controller_persists_valid_partial_administrator_fields(
    tmp_path: Path,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    for action in model.PHASE_REQUIRED_ACTIONS["preflight"]:
        store.complete_action(
            "preflight",
            action,
            evidence={"outcome": "verified"},
        )
    store.set_phase_status("preflight", "complete")
    for substage in (
        "administrator-engaged",
        "handoff-presented",
        "awaiting-completion",
        "completion-confirmed",
    ):
        store.record_administrator_progress("entra", substage)
    evidence_file = tmp_path / "partial.json"
    evidence_file.write_text(
        json.dumps(
            {
                "fields": {
                    "selectedDirectoryId": "tenant-id",
                    "loginUrl": (
                        "https://login.microsoftonline.com/wrong/saml2"
                    ),
                },
                "invalidFields": [],
            }
        ),
        encoding="utf-8",
    )

    result = workday_connect._record_administrator_evidence(
        SimpleNamespace(
            phase="entra",
            evidence_file=evidence_file,
            evidence_json=None,
        ),
        store,
    )

    assert result["acceptedFields"] == ["selectedDirectoryId"]
    assert result["invalidFields"] == ["loginUrl"]
    assert "loginUrl" in result["fieldErrors"]
    administrator = store.load()["phases"]["entra"]["administrator"]
    assert administrator["partialEvidence"] == {
        "selectedDirectoryId": "tenant-id",
    }


def test_entra_handoff_rediscovery_and_replay_return_actionable_packet(
    tmp_path: Path,
) -> None:
    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": (
                "00000000-0000-0000-0000-000000000000"
            ),
            "workdayTenant": "contoso_impl",
        },
    )
    _complete_preflight(store)
    store.record_administrator_progress(
        "entra",
        "administrator-engaged",
    )
    guided = workday_connect._entra_handoff(
        SimpleNamespace(
            discovery_file=None,
            discovery_json=None,
        ),
        store,
    )
    assert guided["packet"]["target"]["mode"] == "administrator-selection"
    assert guided["rediscoveryRequired"] is False
    assert Path(guided["workbookFile"]).name == "entra-admin-workbook.xlsx"
    assert Path(guided["workbookFile"]).is_file()

    creation = workday_connect._entra_handoff(
        SimpleNamespace(
            discovery_file=None,
            discovery_json=json.dumps(
                {
                    "directoryDisplayName": "Contoso",
                    "applications": [],
                    "allowCreate": True,
                }
            ),
        ),
        store,
    )

    assert creation["packet"]["requiresRediscovery"] is True
    assert creation["packet"] is not None
    assert store.load()["phases"]["entra"]["administrator"]["substage"] == (
        "administrator-engaged"
    )

    discovery = {
        "directoryDisplayName": "Contoso",
        "selectedApplicationId": "44444444-4444-4444-4444-444444444444",
        "applications": [
            {
                "displayName": "Workday",
                "appId": "44444444-4444-4444-4444-444444444444",
                "objectId": "55555555-5555-5555-5555-555555555555",
                "servicePrincipalId": (
                    "66666666-6666-6666-6666-666666666666"
                ),
                "identifierUris": [
                    "http://www.workday.com/contoso_impl",
                ],
                "replyUrls": [],
            }
        ]
    }
    actionable = workday_connect._entra_handoff(
        SimpleNamespace(
            discovery_file=None,
            discovery_json=json.dumps(discovery),
        ),
        store,
    )
    assert actionable["alreadyPresented"] is False
    assert store.load()["phases"]["entra"]["administrator"]["substage"] == (
        "administrator-engaged"
    )
    store.record_administrator_progress("entra", "handoff-presented")
    replay = workday_connect._entra_handoff(
        SimpleNamespace(
            discovery_file=None,
            discovery_json=json.dumps(discovery),
        ),
        store,
    )

    assert actionable["packet"]["target"]["mode"] == "reuse"
    assert replay["alreadyPresented"] is True
    assert replay["packet"] == actionable["packet"]


def test_controller_rejects_non_string_invalid_field_names(
    tmp_path: Path,
) -> None:
    import pytest

    import workday_connect
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")

    with pytest.raises(
        WorkdayConnectStoreError,
        match="must contain field names",
    ):
        workday_connect._record_administrator_evidence(
            SimpleNamespace(
                phase="entra",
                evidence_file=None,
                evidence_json=json.dumps(
                    {
                        "fields": {},
                        "invalidFields": [{}],
                    }
                ),
            ),
            store,
        )


@pytest.fixture
def entra_evidence_store(tmp_path):
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "entraTenantId": "00000000-0000-0000-0000-000000000000",
        "workdayTenant": "contoso_impl",
    })
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra", "collecting-evidence", valid_fields=_entra_partial_evidence(),
    )
    return store




@pytest.mark.parametrize(
    ("field", "identifier"),
    [
        ("samlIdentifier", "workdaySamlEntityId"),
        ("connectorResourceUri", "connectorResourceUri"),
    ],
)
@pytest.mark.parametrize("change", ["changed", "invalidated"])
def test_saml_resource_correction_requires_fresh_confirmation(
    entra_evidence_store, field, identifier, change,
):
    import workday_connect
    from workday_connect_contract_common import WorkdayConnectContractError

    store = entra_evidence_store
    original = _entra_partial_evidence()
    value = "http://www.workday.com/EXISTING"
    correction = (
        {"invalidFields": [field]}
        if change == "invalidated"
        else {"fields": {field: value}}
    )
    result = workday_connect._record_administrator_evidence(
        SimpleNamespace(
            phase="entra", evidence_file=None,
            evidence_json=json.dumps(correction),
        ),
        store,
    )
    assert field in result["outstandingFields"]
    store.record_administrator_progress(
        "entra", "collecting-evidence",
        valid_fields={"applicationDisplayName": "Workday"},
    )
    partial = store.load()["phases"]["entra"]["administrator"]["partialEvidence"]
    assert field not in partial["entraChecks"]
    assert partial["certificateThumbprint"] == original["certificateThumbprint"]
    with pytest.raises(WorkdayConnectContractError, match=field):
        workday_connect._record_entra(
            SimpleNamespace(verification_file=None, verification_json="{}"), store,
        )

    result = workday_connect._record_entra(
        SimpleNamespace(
            verification_file=None,
            verification_json=json.dumps({"checks": {field: {
                **original["entraChecks"][field], "observedValue": value,
            }}}),
        ),
        store,
    )
    assert result["verified"] is True
    assert store.load()["identifiers"][identifier] == value
    assert workday_connect._record_entra(
        SimpleNamespace(verification_file=None, verification_json="{}"), store,
    )["replayed"] is True


@pytest.mark.parametrize(
    "application",
    [
        {"samlIdentifiers": ["urn:example:other"]},
        {"appId": "77777777-7777-7777-7777-777777777777"},
    ],
)
def test_entra_cannot_reuse_saml_proof_for_changed_application(
    entra_evidence_store, application,
):
    import workday_connect
    from workday_connect_contract_common import WorkdayConnectContractError

    before = entra_evidence_store.load()
    with pytest.raises(WorkdayConnectContractError):
        workday_connect._record_entra(
            SimpleNamespace(
                verification_file=None,
                verification_json=json.dumps({"application": application}),
            ),
            entra_evidence_store,
        )
    assert entra_evidence_store.load() == before


@pytest.mark.parametrize("reply_urls_present", [True, False])
def test_entra_workbook_clears_reply_urls_only_when_explicitly_blank(
    entra_evidence_store, tmp_path, reply_urls_present,
):
    import workday_connect
    from workday_connect_workbook import write_administrator_workbook

    store = entra_evidence_store
    partial = _entra_partial_evidence()
    reply_url = partial["applicationReplyUrls"][0]
    answers = {
        "Application ID": partial["applicationId"],
        "Application ID URI": partial["applicationIdUri"],
        "SAML Identifier (Entity ID)": partial["samlIdentifier"],
        "Connector resource URI": partial["connectorResourceUri"],
        "Reply URLs": reply_url,
        "Selected Reply URL": reply_url,
        "NameID source": "user.userPrincipalName",
        "SAML signing": "Sign SAML response and assertion",
        "Certificate thumbprint (active certificate row)": partial["certificateThumbprint"],
        "Certificate expiration date (active certificate row)": partial["certificateValidTo"],
        "SAML configuration": "Yes, confirmed",
        "Signing certificate": "Yes, confirmed",
        "Authorized connector": "Yes, confirmed",
        "Permissions and consent": "Yes, permissions and consent are confirmed",
        "Employee assignment": "Yes, access is confirmed or assignment is not required",
    }

    def workbook_args(name):
        path = write_administrator_workbook(
            tmp_path / name,
            title="Microsoft Entra administrator handoff",
            administrator_role="Microsoft Entra administrator",
            actions=["Record the current application configuration."],
            capture_instructions=[
                {
                    "information": label,
                    "portalLocation": "Microsoft Entra admin center",
                    "instruction": "Record the current value.",
                    "exampleValue": "Copy the observed value",
                }
                for label in answers
            ],
            answers=answers,
        )
        return workday_connect.build_parser().parse_args([
            "record-entra", "--verification-worksheet-file", str(path),
        ])

    assert workday_connect._record_entra(workbook_args("initial.xlsx"), store)["verified"]
    assert store.load()["identifiers"]["replyUrl"] == reply_url
    answers.pop("Selected Reply URL")
    if reply_urls_present:
        answers["Reply URLs"] = ""
    else:
        answers.pop("Reply URLs")
    args = workbook_args("updated.xlsx")
    result = workday_connect._record_entra(args, store)
    if reply_urls_present:
        assert result.get("replayed") is not True
        assert result["driftDetected"] is True
        assert store.load()["identifiers"]["replyUrls"] == []
        assert "replyUrl" not in store.load()["identifiers"]
        _advance_administrator_to_completion(store, "entra")
        assert workday_connect._record_entra(args, store)["verified"] is True
    else:
        assert result["replayed"] is True
    reloaded = type(store)(store.workspace_root).load()
    expected = [] if reply_urls_present else [reply_url]
    assert reloaded["identifiers"]["replyUrls"] == expected
    assert reloaded["phases"]["entra"]["administrator"]["partialEvidence"][
        "applicationReplyUrls"
    ] == expected
    assert workday_connect._record_entra(args, store)["replayed"] is True


@pytest.mark.parametrize(
    "replies",
    [
        ["https://example.workday.com/acs-one", "https://example.workday.com/acs-two"],
        [],
    ],
)
def test_fresh_reply_url_capture_does_not_inherit_legacy_acs_selection(
    entra_evidence_store, replies,
):
    import workday_connect

    args = SimpleNamespace(
        verification_file=None,
        verification_json=json.dumps({"application": {"replyUrls": replies}}),
    )
    assert workday_connect._record_entra(args, entra_evidence_store)["verified"] is True
    state = entra_evidence_store.load()
    assert state["identifiers"]["replyUrls"] == replies
    assert "replyUrl" not in state["phases"]["entra"]["administrator"]["partialEvidence"]
    args.verification_json = "{}"
    assert workday_connect._record_entra(args, entra_evidence_store)["replayed"] is True


@pytest.mark.parametrize("via_partial", [False, True])
def test_entra_saml_identifier_list_persists_through_completion_and_reload(
    entra_evidence_store, via_partial,
):
    import workday_connect

    store = entra_evidence_store
    identifiers = [
        "http://www.workday.com/OTHER",
        _entra_partial_evidence()["samlIdentifier"],
    ]
    if via_partial:
        result = workday_connect._record_administrator_evidence(
            SimpleNamespace(
                phase="entra", evidence_file=None,
                evidence_json=json.dumps({
                    "fields": {"applicationSamlIdentifiers": identifiers},
                }),
            ),
            store,
        )
        assert not result.get("fieldErrors")
        payload = {}
    else:
        payload = {"application": {"samlIdentifiers": identifiers}}
    args = SimpleNamespace(
        verification_file=None, verification_json=json.dumps(payload),
    )
    assert workday_connect._record_entra(args, store)["verified"] is True
    reloaded = type(store)(store.workspace_root).load()
    for container in [reloaded, *reloaded["targets"].values()]:
        if container is not None:
            assert container["phases"]["entra"]["administrator"]["partialEvidence"][
                "applicationSamlIdentifiers"
            ] == identifiers
    assert workday_connect._record_entra(args, store)["replayed"] is True








@pytest.mark.parametrize("change", ["changed", "invalidated", "malformed"])
def test_uri_correction_requires_fresh_confirmation(entra_evidence_store, change):
    import workday_connect
    from workday_connect_contract_common import WorkdayConnectContractError

    store = entra_evidence_store
    original = _entra_partial_evidence()
    uri = (
        "http://www.workday.com/contoso_impl"
        if change == "changed" else original["applicationIdUri"]
    )
    correction = (
        {"invalidFields": ["applicationIdUri"]}
        if change == "invalidated" else {
            "fields": {
                "applicationIdUri": "not-a-uri" if change == "malformed" else uri,
            },
        }
    )
    result = workday_connect._record_administrator_evidence(
        SimpleNamespace(
            phase="entra", evidence_file=None, evidence_json=json.dumps(correction),
        ),
        store,
    )
    assert ("applicationIdUri" in result["invalidFields"]) == (change != "changed")
    assert "applicationIdUri" in result["outstandingFields"]
    partial = store.load()["phases"]["entra"]["administrator"]["partialEvidence"]
    assert "applicationIdUri" not in partial["entraChecks"]
    assert partial["entraChecks"] == {
        key: value for key, value in original["entraChecks"].items()
        if key != "applicationIdUri"
    }
    assert partial["certificateThumbprint"] == original["certificateThumbprint"]
    assert partial["applicationId"] == original["applicationId"]
    if change == "changed":
        assert partial["applicationIdUri"] == uri

    store.record_administrator_progress(
        "entra", "collecting-evidence",
        valid_fields={"applicationDisplayName": "Workday"},
    )
    if change != "changed":
        assert "applicationIdUri" in (
            store.load()["phases"]["entra"]["administrator"]["invalidFields"]
        )
    before = store.load()
    args = SimpleNamespace(verification_file=None, verification_json="{}")
    with pytest.raises(WorkdayConnectContractError, match="applicationIdUri"):
        workday_connect._record_entra(args, store)
    assert store.load() == before

    check = {
        **original["entraChecks"]["applicationIdUri"], "observedValue": uri,
    }
    result = workday_connect._record_administrator_evidence(
        SimpleNamespace(
            phase="entra", evidence_file=None,
            evidence_json=json.dumps({
                "fields": {"entraChecks": {"applicationIdUri": check}},
            }),
        ),
        store,
    )
    assert "applicationIdUri" not in result["invalidFields"]
    assert workday_connect._record_entra(args, store)["verified"] is True
    assert store.load()["identifiers"]["entraAppIdUri"] == uri


@pytest.mark.parametrize("stale", ["invalid", "missing", "different"])
@pytest.mark.parametrize("submission", [{}, {"checks": {"samlMode": {
    "outcome": "verified", "provenance": "microsoft-graph",
}}}])
def test_entra_finalization_rejects_stale_saved_uri(
    entra_evidence_store, stale, submission,
):
    import workday_connect
    from workday_connect_contract_common import WorkdayConnectContractError

    store = entra_evidence_store
    state = store.load()
    for container in [state, *state["targets"].values()]:
        if container is None:
            continue
        administrator = container["phases"]["entra"]["administrator"]
        if stale == "invalid":
            administrator["partialEvidence"].pop("applicationIdUri")
            administrator["invalidFields"] = ["applicationIdUri"]
        elif stale == "missing":
            administrator["partialEvidence"].pop("applicationIdUri")
        else:
            administrator["partialEvidence"]["applicationIdUri"] = (
                "http://www.workday.com/contoso_impl"
            )
    store.config_path.write_text(json.dumps(state), encoding="utf-8")
    before = store.load()
    with pytest.raises(WorkdayConnectContractError, match="applicationIdUri"):
        workday_connect._record_entra(
            SimpleNamespace(
                verification_file=None, verification_json=json.dumps(submission),
            ),
            store,
        )
    assert store.load() == before

    uri = "http://www.workday.com/contoso_impl"
    assert workday_connect._record_entra(
        SimpleNamespace(
            verification_file=None, verification_json=json.dumps({
                "checks": {"applicationIdUri": {
                    "outcome": "confirmed",
                    "provenance": "administrator-attestation",
                    "observedValue": uri,
                }},
            }),
        ),
        store,
    )["verified"] is True
    assert store.load()["identifiers"]["entraAppIdUri"] == uri


def test_uri_change_accepts_matching_confirmation_in_same_submission(
    entra_evidence_store,
):
    import workday_connect

    uri = "http://www.workday.com/contoso_impl"
    result = workday_connect._record_administrator_evidence(
        SimpleNamespace(
            phase="entra", evidence_file=None, evidence_json=json.dumps({
                "fields": {
                    "applicationIdUri": uri,
                    "entraChecks": {"applicationIdUri": {
                        "outcome": "confirmed",
                        "provenance": "administrator-attestation",
                        "observedValue": uri,
                    }},
                },
            }),
        ),
        entra_evidence_store,
    )
    assert result["invalidFields"] == []
    assert workday_connect._record_entra(
        SimpleNamespace(verification_file=None, verification_json="{}"),
        entra_evidence_store,
    )["verified"] is True
    assert entra_evidence_store.load()["identifiers"]["entraAppIdUri"] == uri


def test_reentering_invalid_uri_cannot_restore_stale_confirmation(entra_evidence_store):
    import workday_connect
    from workday_connect_contract_common import WorkdayConnectContractError

    store = entra_evidence_store
    state = store.load()
    for container in [state, *state["targets"].values()]:
        if container is None:
            continue
        administrator = container["phases"]["entra"]["administrator"]
        administrator["partialEvidence"].pop("applicationIdUri")
        administrator["invalidFields"] = ["applicationIdUri"]
    store.config_path.write_text(json.dumps(state), encoding="utf-8")

    store.record_administrator_progress(
        "entra", "collecting-evidence",
        valid_fields={"applicationIdUri": _entra_partial_evidence()["applicationIdUri"]},
    )
    saved = store.load()["phases"]["entra"]["administrator"]["partialEvidence"]
    assert "applicationIdUri" not in saved["entraChecks"]
    with pytest.raises(WorkdayConnectContractError, match="applicationIdUri"):
        workday_connect._record_entra(
            SimpleNamespace(verification_file=None, verification_json="{}"), store,
        )


@pytest.mark.parametrize("browser_redirect", [None, "https://myapps.microsoft.com"])
def test_combined_uri_and_saml_fixes_reach_workday_signoff(
    entra_evidence_store, monkeypatch, browser_redirect,
):
    import workday_connect

    store = entra_evidence_store
    partial = _entra_partial_evidence()
    uri = partial["applicationIdUri"]
    resource = "https://example.workday.com/ccx/api"
    partial["samlIdentifier"] = uri
    partial["applicationSamlIdentifiers"] = [uri]
    partial["connectorResourceUri"] = resource
    partial["entraChecks"]["samlIdentifier"]["observedValue"] = uri
    partial["entraChecks"]["connectorResourceUri"]["observedValue"] = resource
    store.record_administrator_progress(
        "entra", "collecting-evidence", valid_fields=partial,
    )
    args = SimpleNamespace(verification_file=None, verification_json="{}")
    assert workday_connect._record_entra(args, store)["verified"] is True
    packet = workday_connect._workday_admin_packet(SimpleNamespace(), store)["packet"]
    assert packet["referenceValues"]["serviceProviderId"] == uri
    assert packet["referenceValues"]["entraApplicationIdUri"] == uri

    _advance_administrator_to_completion(store, "workday-admin")
    response = _workday_partial_evidence()
    response["enabledServiceProviderId"] = uri
    if browser_redirect is None:
        response.pop("signOnRedirectUrl")
    else:
        response["signOnRedirectUrl"] = browser_redirect
        assert browser_redirect not in partial["applicationReplyUrls"]
    store.record_administrator_progress(
        "workday-admin", "collecting-evidence", valid_fields=response,
    )
    monkeypatch.setattr(
        workday_connect, "_run_profile_gate",
        lambda *_args, **_kwargs: {"checkpointStatuses": {}},
    )
    result = workday_connect._record_workday_admin(
        SimpleNamespace(response_file=None, response_json="{}"), store,
    )
    assert result["verified"] is True
    saved = store.load()
    assert saved["identifiers"]["workdaySamlEntityId"] == uri
    assert saved["identifiers"]["entraAppIdUri"] == uri
    assert saved["identifiers"]["connectorResourceUri"] == resource
    assert saved["phases"]["workday-admin"]["status"] == "complete"
    assert saved["phases"]["workday-admin"]["administrator"]["partialEvidence"].get(
        "signOnRedirectUrl"
    ) == browser_redirect


def test_entra_finalization_uses_retained_partial_evidence_and_replays(
    tmp_path: Path,
) -> None:
    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": (
                "00000000-0000-0000-0000-000000000000"
            ),
            "workdayTenant": "contoso_impl",
        },
    )
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra",
        "collecting-evidence",
        valid_fields=_entra_partial_evidence(),
    )
    args = SimpleNamespace(
        verification_file=None,
        verification_json="{}",
    )

    result = workday_connect._record_entra(args, store)
    replay = workday_connect._record_entra(args, store)
    changed_verification = workday_connect._merge_entra_verification(
        store.load(),
        {},
    )
    changed_verification["application"].update(
        {
            "appId": "88888888-8888-8888-8888-888888888888",
            "objectId": "99999999-9999-9999-9999-999999999999",
            "servicePrincipalId": (
                "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
            ),
            "identifierUris": [
                "http://www.workday.com/contoso_impl",
                "api://88888888-8888-8888-8888-888888888888",
            ],
        }
    )
    changed_verification["checks"]["applicationIdUri"]["observedValue"] = (
        "api://88888888-8888-8888-8888-888888888888"
    )
    drift = workday_connect._record_entra(
        SimpleNamespace(
            verification_file=None,
            verification_json=json.dumps(changed_verification),
        ),
        store,
    )

    assert result["verified"] is True
    assert result["tenantFoundationReused"] is False
    assert replay["replayed"] is True
    assert replay["tenantFoundationReused"] is False
    assert drift["driftDetected"] is True
    state = store.load()
    assert state["phases"]["entra"]["status"] == "pending"
    assert state["identifiers"]["entraAppId"] == (
        "88888888-8888-8888-8888-888888888888"
    )


def test_entra_signoff_requires_fresh_workday_handoff_despite_matching_foundation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    from workday_connect_contract_common import WorkdayConnectContractError
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    profile_calls = []
    monkeypatch.setattr(
        workday_connect,
        "_run_profile_gate",
        lambda _store, profile: profile_calls.append(profile),
    )
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "00000000-0000-0000-0000-000000000000",
            "workdayTenant": "contoso_impl",
            "environmentId": "environment-a",
        },
    )
    args = SimpleNamespace(verification_file=None, verification_json="{}")
    workday_args = SimpleNamespace(response_file=None, response_json="{}")
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra",
        "collecting-evidence",
        valid_fields=_entra_partial_evidence(),
    )
    workday_connect._record_entra(args, store)
    _advance_administrator_to_completion(store, "workday-admin")
    store.record_administrator_progress(
        "workday-admin",
        "collecting-evidence",
        valid_fields=_workday_partial_evidence(),
    )
    workday_connect._record_workday_admin(workday_args, store)
    foundation = store.load()["tenantFoundation"]
    profile_calls.clear()

    store.merge_section("scope", {"environmentId": "environment-b"})
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra",
        "collecting-evidence",
        valid_fields=_entra_partial_evidence(),
    )
    result = workday_connect._record_entra(args, store)
    replay = workday_connect._record_entra(args, store)

    assert result["verified"] is True
    assert result["tenantFoundationReused"] is False
    assert replay["replayed"] is True
    assert replay["tenantFoundationReused"] is False
    assert result["status"]["nextPhaseId"] == "workday-admin"
    state = store.load()
    assert state["tenantFoundation"] == foundation
    assert state["phases"]["entra"]["status"] == "complete"
    assert state["phases"]["workday-admin"]["status"] == "pending"
    assert state["phases"]["workday-admin"]["completedActions"] == []
    assert state["phases"]["workday-admin"]["evidence"] == []
    administrator = state["phases"]["workday-admin"]["administrator"]
    assert administrator["partialEvidence"] == {}
    assert profile_calls == []
    with pytest.raises(WorkdayConnectStoreError, match="completed the presented"):
        workday_connect._record_workday_admin(workday_args, store)

    _advance_administrator_to_completion(store, "workday-admin")
    with pytest.raises(WorkdayConnectContractError, match="identityProviderOutcome"):
        workday_connect._record_workday_admin(workday_args, store)
    store.record_administrator_progress(
        "workday-admin",
        "collecting-evidence",
        valid_fields=_workday_partial_evidence(),
    )
    workday_result = workday_connect._record_workday_admin(workday_args, store)

    assert workday_result["verified"] is True
    assert workday_result["status"]["nextPhaseId"] == "connections"
    assert profile_calls == ["workday-da:external-prerequisites"]
    replay_after_workday = workday_connect._record_entra(args, store)
    assert replay_after_workday["tenantFoundationReused"] is False
    assert store.load()["phases"]["workday-admin"]["status"] == "complete"


@pytest.mark.parametrize(
    "fields",
    [
        ("samlIdentifier",),
        ("connectorResourceUri",),
        ("samlIdentifier", "connectorResourceUri"),
        ("samlIdentifier", "connectorResourceUri", "applicationIdUri"),
    ],
)
def test_legacy_saml_resource_confirmation_preserves_workday_evidence(
    entra_evidence_store, fields,
):
    import workday_connect
    import workday_connect_model as model
    from workday_connect_contract_common import WorkdayConnectContractError

    store = entra_evidence_store
    args = SimpleNamespace(verification_file=None, verification_json="{}")
    workday_connect._record_entra(args, store)
    for action in model.PHASE_REQUIRED_ACTIONS["workday-admin"]:
        store.complete_action("workday-admin", action, evidence={"outcome": "verified"})
    store.set_phase_status("workday-admin", "complete")
    original = store.load()
    for container in [original, *original["targets"].values()]:
        if container is None:
            continue
        phase = container["phases"]["entra"]
        for field in fields:
            phase["administrator"]["partialEvidence"].pop(field)
            phase["administrator"]["partialEvidence"]["entraChecks"].pop(field)
            for record in phase["evidence"]:
                (record.get("checks") or {}).pop(field, None)
    store.config_path.write_text(json.dumps(original), encoding="utf-8")
    resumed = store.load()
    assert resumed == store.load()
    assert resumed["identifiers"] == original["identifiers"]
    assert resumed["phases"]["entra"]["status"] == "active"
    assert resumed["phases"]["workday-admin"]["status"] == "active"
    for container in [resumed, *resumed["targets"].values()]:
        if container is None:
            continue
        phase = container["phases"]["entra"]
        assert set(fields) <= set(phase["administrator"]["invalidFields"])
        for field in fields:
            assert sum(
                record.get("action") == f"legacy-{field}-unconfirmed"
                for record in phase["evidence"]
            ) == 1
    with pytest.raises(WorkdayConnectContractError, match=fields[0]):
        workday_connect._record_entra(args, store)
    args.verification_json = json.dumps({
        "checks": {
            field: _entra_partial_evidence()["entraChecks"][field]
            for field in fields
        },
    })
    assert workday_connect._record_entra(args, store)["verified"] is True
    confirmed = store.load()
    assert confirmed["identifiers"] == original["identifiers"]
    assert confirmed["phases"]["workday-admin"]["evidence"] == (
        original["phases"]["workday-admin"]["evidence"]
    )
    assert confirmed["phases"]["workday-admin"]["status"] == "active"


@pytest.mark.parametrize(
    "confirmation",
    [
        "checks", "workbook", "workbook-changed-replies",
        "workbook-changed-nameid", "workbook-changed-sp", "workbook-changed-added-reply",
    ],
)
def test_base_version_foundation_confirmation_preserves_only_unchanged_evidence(
    tmp_path, monkeypatch, confirmation,
):
    import workday_connect
    from workday_connect_state_policy import tenant_foundation_from_state
    from workday_connect_store import WorkdayConnectStore, WorkdayConnectStoreError

    fixture = json.loads((
        Path(__file__).parents[1] / "fixtures" / "workday_connect_main_v12_foundation.json"
    ).read_text(encoding="utf-8"))
    original = fixture["state"]
    store = WorkdayConnectStore(tmp_path)
    store.config_path.parent.mkdir(parents=True)
    store.config_path.write_text(json.dumps(original), encoding="utf-8")
    resumed = store.load()
    assert store.status()["nextPhaseId"] == "entra"
    assert resumed == store.load()
    assert resumed["tenantFoundation"] == original["tenantFoundation"]
    assert resumed["identifiers"] == original["identifiers"]
    assert tenant_foundation_from_state(original) is None
    for container in [resumed, *resumed["targets"].values()]:
        if container is not None:
            assert {"samlIdentifier", "connectorResourceUri", "applicationIdUri"} <= set(
                container["phases"]["entra"]["administrator"]["invalidFields"]
            )
    target = {
        "environmentId": "test-environment-id",
        "environmentUrl": "https://contoso-test.crm.dynamics.com",
        "tenantId": original["scope"]["entraTenantId"],
        "agentId": "test-agent-id",
        "agentSchemaName": "gptagent_copilotforemployeeselfservicehr",
        "agentSlug": "ess-hr",
        "almFamilyId": "family-id",
        "commitSha": "abc123",
        "sourceAgentId": "dev-agent-id",
    }
    saved = store.config_path.read_bytes()
    with pytest.raises(WorkdayConnectStoreError, match="legacy tenant foundation"):
        store.record_and_initialize_promoted_target("test", target, ring="test")
    assert store.config_path.read_bytes() == saved

    checks = _entra_partial_evidence()["entraChecks"]
    args = SimpleNamespace(verification_file=None, verification_json=json.dumps({
        "checks": {
            field: checks[field]
            for field in ("samlIdentifier", "connectorResourceUri", "applicationIdUri")
        },
    }))
    if confirmation != "checks":
        from workday_connect_workbook import write_administrator_workbook

        partial = _entra_partial_evidence()
        answers = {
            "Application ID": partial["applicationId"],
            "Application ID URI": partial["applicationIdUri"],
            "SAML Identifier (Entity ID)": partial["samlIdentifier"],
            "Connector resource URI": partial["connectorResourceUri"],
            "Reply URLs": "\n".join(partial["applicationReplyUrls"]),
            "NameID source": partial["nameIdSource"],
            "SAML signing": partial["samlSigningOption"],
            "Certificate thumbprint (active certificate row)": partial["certificateThumbprint"],
            "Certificate expiration date (active certificate row)": partial["certificateValidTo"],
            "SAML configuration": "Yes, confirmed",
            "Signing certificate": "Yes, confirmed",
            "Authorized connector": "Yes, confirmed",
            "Permissions and consent": "Yes, permissions and consent are confirmed",
            "Employee assignment": "Yes, access is confirmed or assignment is not required",
        }
        if confirmation == "workbook-changed-replies":
            answers["Reply URLs"] = "https://example.workday.com/changed-acs"
        elif confirmation == "workbook-changed-nameid":
            answers["NameID source"] = "user.mail"
        elif confirmation == "workbook-changed-sp":
            answers["SAML Identifier (Entity ID)"] = "http://www.workday.com/changed"
        elif confirmation == "workbook-changed-added-reply":
            answers["Reply URLs"] += "\nhttps://example.workday.com/added-acs"
        path = write_administrator_workbook(
            tmp_path / "recaptured-entra.xlsx",
            title="Microsoft Entra administrator handoff",
            administrator_role="Microsoft Entra administrator",
            actions=["Confirm the existing configuration without changing it."],
            capture_instructions=[
                {
                    "information": label,
                    "portalLocation": "Microsoft Entra admin center",
                    "instruction": "Record the current value.",
                    "exampleValue": "Copy the observed value",
                }
                for label in answers
            ],
            answers=answers,
        )
        args = workday_connect.build_parser().parse_args([
            "record-entra", "--verification-worksheet-file", str(path),
        ])
    assert workday_connect._record_entra(args, store)["verified"] is True
    confirmed = store.load()
    if confirmation.startswith("workbook-changed-"):
        for container in [confirmed, *confirmed["targets"].values()]:
            if container is not None:
                workday = container["phases"]["workday-admin"]
                assert workday["status"] == "pending"
                assert workday["evidence"] == []
                assert workday["administrator"]["partialEvidence"] == {}
        return
    for container in [confirmed, *confirmed["targets"].values()]:
        if container is not None:
            assert container["phases"]["workday-admin"]["evidence"] == (
                original["phases"]["workday-admin"]["evidence"]
            )
            assert container["phases"]["workday-admin"]["administrator"]["partialEvidence"] == (
                original["phases"]["workday-admin"]["administrator"]["partialEvidence"]
            )
            assert container["phases"]["workday-admin"]["administrator"] == (
                resumed["phases"]["workday-admin"]["administrator"]
            )
    assert confirmed["tenantFoundation"] == original["tenantFoundation"]
    if confirmation == "workbook":
        assert confirmed["identifiers"]["replyUrls"] == (
            _entra_partial_evidence()["applicationReplyUrls"]
        )
        assert "replyUrl" not in confirmed["identifiers"]
    assert workday_connect._record_entra(args, store)["replayed"] is True
    assert store.load()["phases"]["workday-admin"] == confirmed["phases"]["workday-admin"]

    monkeypatch.setattr(
        workday_connect, "_run_profile_gate",
        lambda *_args, **_kwargs: {"checkpointStatuses": {}},
    )
    assert workday_connect._record_workday_admin(
        SimpleNamespace(response_file=None, response_json="{}"), store,
    )["verified"] is True
    captured = store.load()["tenantFoundation"]
    assert captured["identifiers"]["connectorResourceUri"] == checks[
        "connectorResourceUri"
    ]["observedValue"]
    _, reused = store.record_and_initialize_promoted_target("test", target, ring="test")
    assert reused is True


@pytest.mark.parametrize(
    ("existing_resource", "values", "verified_phase"),
    [
        (None, {
            "connectorResourceUri": "https://example.com/resource",
            "workdaySamlEntityId": "http://www.workday.com/changed",
        }, "entra"),
        ("https://example.com/old-resource", {
            "connectorResourceUri": "https://example.com/new-resource",
        }, "entra"),
        (None, {"connectorResourceUri": "https://example.com/resource"}, None),
        (None, {
            "connectorResourceUri": "https://example.com/resource",
            "replyUrls": [],
        }, "entra"),
    ],
)
def test_base_version_foundation_identifier_changes_still_clear_workday_evidence(
    tmp_path, existing_resource, values, verified_phase,
):
    from workday_connect_store import WorkdayConnectStore

    original = json.loads((
        Path(__file__).parents[1] / "fixtures" / "workday_connect_main_v12_foundation.json"
    ).read_text(encoding="utf-8"))["state"]
    if existing_resource is not None:
        original["identifiers"]["connectorResourceUri"] = existing_resource
    store = WorkdayConnectStore(tmp_path)
    store.config_path.parent.mkdir(parents=True)
    store.config_path.write_text(json.dumps(original), encoding="utf-8")
    assert store.load()["phases"]["workday-admin"]["evidence"]

    store.merge_section("identifiers", values, verified_phase=verified_phase)

    for container in [store.load(), *store.load()["targets"].values()]:
        if container is not None:
            assert container["phases"]["workday-admin"]["evidence"] == []
            assert container["phases"]["workday-admin"]["administrator"]["partialEvidence"] == {}


@pytest.mark.parametrize("field", ["entraAppId", "workdaySamlEntityId", "oauthClientId"])
def test_base_version_foundation_still_requires_other_identifiers(tmp_path, field):
    from workday_connect_model import WorkdayConnectModelError
    from workday_connect_store import WorkdayConnectStore

    original = json.loads((
        Path(__file__).parents[1] / "fixtures" / "workday_connect_main_v12_foundation.json"
    ).read_text(encoding="utf-8"))["state"]
    original["tenantFoundation"]["identifiers"].pop(field)
    store = WorkdayConnectStore(tmp_path)
    store.config_path.parent.mkdir(parents=True)
    store.config_path.write_text(json.dumps(original), encoding="utf-8")

    with pytest.raises(WorkdayConnectModelError, match=field):
        store.load()


@pytest.mark.parametrize("resource", [None, ""])
def test_base_version_foundation_rejects_present_but_empty_resource(tmp_path, resource):
    from workday_connect_model import WorkdayConnectModelError
    from workday_connect_store import WorkdayConnectStore

    original = json.loads((
        Path(__file__).parents[1] / "fixtures" / "workday_connect_main_v12_foundation.json"
    ).read_text(encoding="utf-8"))["state"]
    original["tenantFoundation"]["identifiers"]["connectorResourceUri"] = resource
    store = WorkdayConnectStore(tmp_path)
    store.config_path.parent.mkdir(parents=True)
    store.config_path.write_text(json.dumps(original), encoding="utf-8")

    with pytest.raises(WorkdayConnectModelError, match="connectorResourceUri"):
        store.load()


@pytest.mark.parametrize(
    ("uri", "confirmed_uri"),
    [
        ("http://www.workday.com/contoso_impl", "http://www.workday.com/contoso_impl"),
        ("api://44444444-4444-4444-4444-444444444444",
         "api://44444444-4444-4444-4444-444444444444"),
        ("api://44444444-4444-4444-4444-444444444444",
         "https://example.com/actual-workday-resource"),
    ],
)
def test_legacy_uri_resume_requires_only_missing_confirmation(tmp_path, uri, confirmed_uri):
    import workday_connect
    import workday_connect_model as model
    from workday_connect_contract_common import WorkdayConnectContractError
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "entraTenantId": "00000000-0000-0000-0000-000000000000",
        "workdayTenant": "contoso_impl",
    })
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    partial = _entra_partial_evidence()
    partial["applicationIdUri"] = uri
    partial["applicationIdentifierUris"] = [uri]
    partial["entraChecks"]["applicationIdUri"]["observedValue"] = uri
    store.record_administrator_progress(
        "entra", "collecting-evidence", valid_fields=partial,
    )
    args = SimpleNamespace(verification_file=None, verification_json="{}")
    workday_connect._record_entra(args, store)
    for action in model.PHASE_REQUIRED_ACTIONS["workday-admin"]:
        store.complete_action("workday-admin", action, evidence={"outcome": "verified"})
    store.set_phase_status("workday-admin", "complete")
    old = store.load()
    identifiers = old["identifiers"].copy()
    downstream_evidence = old["phases"]["workday-admin"]["evidence"]
    for container in [old, *old["targets"].values()]:
        if container is None:
            continue
        phase = container["phases"]["entra"]
        phase["administrator"]["partialEvidence"].pop("applicationIdUri")
        phase["administrator"]["partialEvidence"]["entraChecks"].pop("applicationIdUri")
        for record in phase["evidence"]:
            (record.get("checks") or {}).pop("applicationIdUri", None)
    store.config_path.write_text(json.dumps(old), encoding="utf-8")

    resumed = store.load()
    assert resumed == store.load()
    assert resumed["identifiers"] == identifiers
    assert resumed["phases"]["entra"]["status"] == "active"
    assert resumed["phases"]["workday-admin"]["status"] == "active"
    assert resumed["phases"]["workday-admin"]["evidence"] == downstream_evidence
    snapshot = next(
        record for record in resumed["phases"]["entra"]["evidence"]
        if record["action"] == "legacy-applicationIdUri-unconfirmed"
    )
    assert snapshot["applicationIdentifierUris"] == [uri]
    status = store.status()["phases"]
    entra = next(phase for phase in status if phase["id"] == "entra")
    assert entra["administrator"]["outstandingFields"] == ["applicationIdUri"]
    with pytest.raises(WorkdayConnectContractError, match="applicationIdUri"):
        workday_connect._record_entra(args, store)
    args.verification_json = json.dumps({
        "checks": {"applicationIdUri": {
            "outcome": "confirmed",
            "provenance": "administrator-attestation",
            "observedValue": confirmed_uri,
        }},
    })
    assert workday_connect._record_entra(args, store)["verified"] is True
    confirmed = store.load()
    assert confirmed["identifiers"] == {**identifiers, "entraAppIdUri": confirmed_uri}
    assert confirmed["phases"]["entra"]["status"] == "complete"
    if uri == confirmed_uri:
        assert confirmed["phases"]["workday-admin"]["status"] == "active"
        assert confirmed["phases"]["workday-admin"]["evidence"] == downstream_evidence
    else:
        assert confirmed["phases"]["workday-admin"]["status"] == "pending"
        assert confirmed["phases"]["workday-admin"]["evidence"] == []


def test_new_application_cannot_inherit_old_uri_or_security_checks(tmp_path):
    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    _complete_preflight(store)
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra", "collecting-evidence", valid_fields=_entra_partial_evidence(),
    )
    merged = workday_connect._merge_entra_verification(
        store.load(), {"application": {"appId": "another-app"}},
    )
    assert merged["application"]["appId"] == "another-app"
    assert merged["application"].get("identifierUris") is None
    assert merged["checks"] is None
    assert merged["certificate"].get("thumbprint") is None
    store.record_administrator_progress(
        "entra", "collecting-evidence",
        valid_fields={"applicationId": "another-app"},
    )
    saved = store.load()["phases"]["entra"]["administrator"]["partialEvidence"]
    assert saved == {"applicationId": "another-app"}


def test_workday_finalization_uses_retained_partial_evidence_and_replays(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    monkeypatch.setattr(
        workday_connect,
        "_run_profile_gate",
        lambda *_args, **_kwargs: {"checkpointStatuses": {}},
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": (
                "00000000-0000-0000-0000-000000000000"
            ),
            "workdayTenant": "contoso_impl",
        },
    )
    _complete_preflight(store)
    store.merge_section(
        "identifiers",
        {
            "entraAppId": "44444444-4444-4444-4444-444444444444",
            "entraAppObjectId": (
                "55555555-5555-5555-5555-555555555555"
            ),
            "entraServicePrincipalId": (
                "66666666-6666-6666-6666-666666666666"
            ),
            "entraAppIdUri": (
                "api://44444444-4444-4444-4444-444444444444"
            ),
            "scopeGuid": "77777777-7777-7777-7777-777777777777",
            "microsoftEntraIdentifier": (
                "https://sts.windows.net/"
                "00000000-0000-0000-0000-000000000000/"
            ),
            "entraLoginUrl": (
                "https://login.microsoftonline.com/"
                "00000000-0000-0000-0000-000000000000/saml2"
            ),
            "replyUrl": "https://www.workday.com/saml/acs",
            "connectorResourceUri": "http://www.workday.com/contoso_impl",
            "workdaySamlEntityId": (
                "http://www.workday.com/contoso_impl"
            ),
            "signingCertificate": {
                "thumbprint": "AA11",
                "validTo": "2027-01-01T00:00:00Z",
            },
        },
    )
    _advance_administrator_to_completion(store, "entra")
    store.record_administrator_progress(
        "entra", "collecting-evidence", valid_fields=_entra_partial_evidence(),
    )
    for action in model.PHASE_REQUIRED_ACTIONS["entra"]:
        store.complete_action(
            "entra",
            action,
            evidence={
                "outcome": "verified",
                "checks": _entra_partial_evidence()["entraChecks"],
            },
        )
    store.set_phase_status("entra", "complete")
    _advance_administrator_to_completion(store, "workday-admin")
    partial = _workday_partial_evidence()
    partial.pop("networkReadinessOutcome")
    store.record_administrator_progress(
        "workday-admin",
        "collecting-evidence",
        valid_fields=partial,
    )
    args = SimpleNamespace(
        response_file=None,
        response_json=json.dumps(
            {
                "networkReadinessOutcome": (
                    "confirmed-hosts-allowed"
                )
            }
        ),
    )

    result = workday_connect._record_workday_admin(args, store)
    completed = store.load()
    assert completed["tenantFoundation"] is not None
    assert "validFrom" not in completed["tenantFoundation"]["identifiers"][
        "signingCertificate"
    ]
    completed["tenantFoundation"] = None
    store.config_path.write_text(
        json.dumps(completed),
        encoding="utf-8",
    )
    replay = workday_connect._record_workday_admin(
        SimpleNamespace(
            response_file=None,
            response_json="{}",
        ),
        store,
    )
    assert store.load()["tenantFoundation"] is not None
    drift = workday_connect._record_workday_admin(
        SimpleNamespace(
            response_file=None,
            response_json=json.dumps(
                {"oauthClientId": "rotated-client-id"}
            ),
        ),
        store,
    )

    assert result["verified"] is True
    assert replay["replayed"] is True
    assert drift["driftDetected"] is True
    state = store.load()
    assert state["phases"]["workday-admin"]["status"] == "pending"
    assert state["identifiers"]["oauthClientId"] == "rotated-client-id"


def test_workday_administrator_commands_require_completed_entra(
    tmp_path: Path,
) -> None:
    import pytest
    import workday_connect
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    _complete_preflight(store)

    with pytest.raises(
        WorkdayConnectStoreError,
        match="Complete the Microsoft Entra app administrator sign-off",
    ):
        workday_connect._workday_admin_packet(
            SimpleNamespace(),
            store,
        )

    with pytest.raises(
        WorkdayConnectStoreError,
        match="Complete the Microsoft Entra app administrator sign-off",
    ):
        workday_connect._record_workday_admin(
            SimpleNamespace(response_file=None, response_json="{}"),
            store,
        )


def test_controller_surfaces_blocker_persistence_failure(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    import pytest

    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    def fail_persistence(*_args, **_kwargs):
        raise OSError("state is read-only")

    monkeypatch.setattr(
        WorkdayConnectStore,
        "set_phase_status",
        fail_persistence,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "set-workday-tenant",
            "--tenant",
            "",
        ],
    )

    with pytest.raises(SystemExit) as exc:
        workday_connect.main()

    assert exc.value.code == 1
    error = capsys.readouterr().err
    assert '"blockerPersistenceError": "state is read-only"' in error


def test_controller_emits_structured_runtime_error_details(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    import pytest

    import workday_connect
    from workday_connect_runtime import WorkdayConnectRuntimeError

    details = {
        "connector": "shared_workdaysoap",
        "candidateConnections": [
            {
                "connectionId": "connection-id",
                "displayName": "Workday",
            }
        ],
    }

    def raise_ambiguity(_args, _store):
        raise WorkdayConnectRuntimeError(
            "Select one connected Workday connection.",
            details=details,
        )

    monkeypatch.setitem(
        workday_connect._COMMAND_HANDLERS,
        "status",
        raise_ambiguity,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "status",
        ],
    )

    with pytest.raises(SystemExit) as exc:
        workday_connect.main()

    assert exc.value.code == 1
    error = capsys.readouterr().err
    payload = json.loads(
        error.split(workday_connect.ERROR_MARKER, maxsplit=1)[1]
    )
    assert payload["details"] == details


def test_authorization_recovery_survives_controller_error_and_later_status(
    tmp_path, monkeypatch, capsys,
):
    import workday_connect
    import workday_connect_model as model
    import workday_connect_runtime as runtime
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")

    def fail_authorization(_args, active_store):
        for action in ("connection-references-bound", "runtime-flows-active"):
            active_store.complete_action("runtime", action, evidence={"outcome": "verified"})
        raise runtime._authorization_failure("ndx_TeamName_BusinessUnitId")

    monkeypatch.setitem(
        workday_connect._COMMAND_HANDLERS, "runtime-apply", fail_authorization,
    )
    monkeypatch.setattr(sys, "argv", [
        "workday_connect.py", "--root", str(tmp_path),
        "runtime-apply", "--plan-hash", "approved",
    ])

    with pytest.raises(SystemExit) as error:
        workday_connect.main()

    assert error.value.code == 1
    payload = json.loads(
        capsys.readouterr().err.split(workday_connect.ERROR_MARKER, maxsplit=1)[1]
    )
    assert payload["details"]["cause"] == "team-name-conflict"
    resumed = WorkdayConnectStore(tmp_path).status()
    assert resumed["nextPhaseId"] == "runtime"
    guidance = resumed["blocker"]["nextAction"]
    assert "access-team name is already in use" in guidance
    assert "Refresh the runtime plan" in guidance
    assert "do not delete, rename, or adopt another agent's records" in guidance
    assert "Earlier verified runtime stages remain saved" in guidance
    assert resumed["status"] != "ready"
    saved = WorkdayConnectStore(tmp_path).load()
    assert saved["phases"]["runtime"]["status"] == "blocked"
    assert {
        item["action"] for item in saved["phases"]["runtime"]["evidence"]
    } == {"connection-references-bound", "runtime-flows-active"}


@pytest.mark.parametrize("failure", ["read-failed", "duplicate-authorization"])
def test_authorization_preflight_recovery_survives_controller_and_status(
    tmp_path, monkeypatch, capsys, failure,
):
    import requests
    import workday_connect
    import workday_connect_model as model
    import workday_connect_runtime as runtime
    from workday_connect_store import WorkdayConnectStore
    from tests.scripts import test_workday_connect_runtime as fixtures

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(phase_id, action, evidence={"outcome": "verified"})
        store.set_phase_status(phase_id, "complete")
    before = store.load()

    def fail_preflight(_args, _store):
        records = fixtures._authorization_records()
        records["authorizations"] *= 2

        def denied(*_args, **_kwargs):
            raise requests.HTTPError("403 confidential response body")

        return runtime._authorization_target(
            "https://org.crm.dynamics.com", "token", "dev", fixtures.BOT_ID,
            query=denied if failure == "read-failed" else fixtures._query_for(records),
        )

    monkeypatch.setitem(
        workday_connect._COMMAND_HANDLERS, "runtime-plan", fail_preflight,
    )
    monkeypatch.setattr(sys, "argv", [
        "workday_connect.py", "--root", str(tmp_path), "runtime-plan",
    ])
    with pytest.raises(SystemExit) as error:
        workday_connect.main()

    assert error.value.code == 1
    payload = json.loads(
        capsys.readouterr().err.split(workday_connect.ERROR_MARKER, maxsplit=1)[1]
    )
    assert payload["details"]["nextAction"]
    assert "confidential" not in json.dumps(payload)
    resumed_store = WorkdayConnectStore(tmp_path)
    status = resumed_store.status()
    guidance = status["blocker"]["nextAction"]
    assert payload["details"]["nextAction"] in guidance
    assert "No runtime changes were made" in guidance
    if failure == "read-failed":
        assert "verify read access" in guidance
    else:
        assert "resolve these duplicates" in guidance
        assert "Do not delete another agent's records" in guidance
    saved = resumed_store.load()
    assert status["nextPhaseId"] == "runtime"
    assert saved["phases"]["runtime"]["status"] == "blocked"
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        assert saved["phases"][phase_id] == before["phases"][phase_id]


def test_record_connections_uses_live_verification(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {"environmentId": "environment-id", "workdayTenant": "contoso"})
    store.merge_section("endpoints", {"restBaseUrl": "https://example.workday.com/ccx/api"})
    for phase_id in ("preflight", "entra", "workday-admin"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    store.complete_action(
        "connections",
        "verify-package",
        evidence={"outcome": "verified"},
    )
    monkeypatch.setattr(
        workday_connect,
        "verify_physical_connections",
        lambda *_args, **_kwargs: {
            "makerUsername": "maker@example.com",
            "connectionIds": {
                "workday": "workday-id",
                "dataverse": "dataverse-id",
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
        },
    )

    result = workday_connect._record_connections(
        SimpleNamespace(
            evidence_json=None,
            workday_connection_id=None,
            dataverse_connection_id=None,
            confirm_workday_target=True,
        ),
        store,
    )

    connections = store.load()["phases"]["connections"]
    assert result["verified"] is True
    assert connections["status"] == "complete"
    assert connections["completedActions"] == [
        "verify-package",
        "physical-connections-verified",
    ]
    assert connections["evidence"][1]["connectionIds"] == {
        "workday": "workday-id",
        "dataverse": "dataverse-id",
    }
    assert connections["evidence"][1]["workdayTarget"] == {
        "environmentId": "environment-id",
        "workdayTenant": "contoso",
        "restBaseUrl": "https://example.workday.com/ccx/api",
        "connectionId": "workday-id",
    }


def test_record_connections_previews_before_target_confirmation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {"workdayTenant": "contoso"},
    )
    store.merge_section(
        "identifiers",
        {
            "workdaySamlEntityId": "http://www.workday.com/contoso",
            "connectorResourceUri": "http://www.workday.com/contoso",
            "entraAppId": "44444444-4444-4444-4444-444444444444",
            "oauthClientId": "client-id",
        },
    )
    store.merge_section(
        "endpoints",
        {
            "oauthTokenUrl": "https://example.workday.com/oauth/token",
            "soapBaseUrl": "https://example.workday.com/ccx/service",
            "restBaseUrl": "https://example.workday.com/ccx/api",
        },
    )
    for phase_id in ("preflight", "entra", "workday-admin"):
        if phase_id == "entra":
            partial = _entra_partial_evidence()
            partial["samlIdentifier"] = "http://www.workday.com/contoso"
            partial["connectorResourceUri"] = "http://www.workday.com/contoso"
            store.merge_section(
                "identifiers", {"entraAppIdUri": f"api://{partial['applicationId']}"}
            )
            _advance_administrator_to_completion(store, "entra")
            for field in ("samlIdentifier", "connectorResourceUri"):
                partial["entraChecks"][field]["observedValue"] = partial[field]
            store.record_administrator_progress(
                "entra", "collecting-evidence", valid_fields=partial
            )
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={
                    "outcome": "verified",
                    **({"checks": partial["entraChecks"]} if phase_id == "entra" else {}),
                },
            )
        store.set_phase_status(phase_id, "complete")
    store.complete_action(
        "connections",
        "verify-package",
        evidence={"outcome": "verified"},
    )
    monkeypatch.setattr(
        workday_connect,
        "verify_physical_connections",
        lambda *_args, **_kwargs: {
            "makerUsername": "maker@example.com",
            "connectionIds": {
                "workday": "workday-id",
                "dataverse": "dataverse-id",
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
        },
    )

    result = workday_connect._record_connections(
        SimpleNamespace(
            evidence_json=None,
            workday_connection_id=None,
            dataverse_connection_id=None,
            confirm_workday_target=False,
        ),
        store,
    )

    assert result["requiresConfirmation"] is True
    assert result["workdayTarget"] == {
        "displayName": "",
        "authenticationType": "Microsoft Entra ID Integrated",
        "resourceUrl": "http://www.workday.com/contoso",
        "oauthTokenUrl": "https://example.workday.com/oauth/token",
        "oauthClientId": "client-id",
        "soapBaseUrl": "https://example.workday.com/ccx/service",
        "restBaseUrl": "https://example.workday.com/ccx/api",
        "tenantName": "contoso",
    }
    assert store.load()["phases"]["connections"]["status"] == "active"


def test_record_agent_binding_completes_only_from_verifier_output(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "environmentId": "environment-id",
            "packageFlavor": "runtime",
            "agent": {
                "slug": "ess-hr",
                "botId": "bot-id",
                "schemaName": "contoso",
            },
        },
    )
    store.merge_section(
        "operators",
        {"powerPlatformMaker": {"username": "maker@example.com"}},
    )
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    for action in (
        "connection-references-bound",
        "runtime-flows-active",
        "delegated-authorization-configured",
        "runtime-template-configured",
    ):
        store.complete_action(
            "runtime",
            action,
            evidence={"outcome": "verified"},
        )
    monkeypatch.setattr(
        workday_connect,
        "verify_agent_binding",
        lambda *_args, **_kwargs: {
            "environmentId": "environment-id",
            "botId": "bot-id",
            "makerUsername": "maker@example.com",
            "workdayTopics": {
                "expected": 23,
                "verified": 23,
                "active": 23,
                "blockingDiagnostics": [
                    {
                        "errorCode": "NotFound",
                        "errorMessage": "CloudFlow not found",
                        "referenceType": "CloudFlow",
                    }
                ],
            },
        },
    )
    observed_profiles = []

    def run_profile_gate(_store, profile_name):
        observed_profiles.append(profile_name)
        return {
            "checkpointStatuses": (
                {"WD-CONN-013": "Passed"}
                if profile_name == "workday-da:post-connection"
                else {"WD-REST-002": "Passed"}
            )
        }

    monkeypatch.setattr(
        workday_connect,
        "_run_profile_gate",
        run_profile_gate,
    )
    attachment_file = tmp_path / "attachment.json"
    attachment_file.write_text(
        json.dumps(
            {
                "outcome": "maker-confirmed",
                "botId": "bot-id",
                "flowNames": [
                    "ESS Workday Runtime",
                    "ESS Workday Runtime REST Execution",
                ],
                "parameterSharingOutcome": (
                    "enabled-for-exposed-connections"
                ),
            }
        ),
        encoding="utf-8",
    )

    result = workday_connect._record_agent_binding(
        SimpleNamespace(attachment_file=attachment_file),
        store,
    )

    runtime = store.load()["phases"]["runtime"]
    assert result["verified"] is True
    assert observed_profiles == [
        "workday-da:dataverse-ready",
        "workday-da:post-connection",
        "workday-da:post-agent-wiring",
    ]
    assert runtime["status"] == "complete"
    assert "workday-topics-activated" in runtime["completedActions"]
    topic_evidence = next(
        item
        for item in runtime["evidence"]
        if item["action"] == "workday-topics-activated"
    )
    assert topic_evidence["blockingDiagnostics"] == [
        {
            "errorCode": "NotFound",
            "errorMessage": "CloudFlow not found",
            "referenceType": "CloudFlow",
        }
    ]


def test_record_topic_activation_does_not_infer_runtime_failure_from_diagnostics(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
    ):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    monkeypatch.setattr(
        workday_connect,
        "verify_topic_activation",
        lambda *_args, **_kwargs: {
            "environmentId": "environment-id",
            "botId": "bot-id",
            "makerUsername": "maker@example.com",
            "workdayTopics": {
                "expected": 23,
                "verified": 23,
                "active": 23,
                "blockingDiagnostics": [
                    {
                        "errorCode": "NotFound",
                        "errorMessage": "CloudFlow not found",
                        "referenceType": "CloudFlow",
                    }
                ],
            },
        },
    )

    result = workday_connect._record_topic_activation(
        SimpleNamespace(),
        store,
    )

    runtime = store.load()["phases"]["runtime"]
    assert result["verified"] is True
    assert result["diagnosticsObserved"] == 1
    assert "workday-topics-activated" in runtime["completedActions"]
    assert runtime["status"] == "active"
    assert runtime["blocker"] is None


def test_runtime_template_wiring_requires_topic_activation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import pytest

    import workday_connect
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    verifier_called = False

    def verify(*_args, **_kwargs):
        nonlocal verifier_called
        verifier_called = True
        return {}

    monkeypatch.setattr(
        workday_connect,
        "verify_runtime_template_wiring",
        verify,
    )

    with pytest.raises(
        WorkdayConnectStoreError,
        match="Enable and verify all Workday topics",
    ):
        workday_connect._record_runtime_template_wiring(
            SimpleNamespace(),
            store,
        )

    assert verifier_called is False


def test_record_agent_binding_rejects_manual_boolean_evidence(
    tmp_path: Path,
) -> None:
    import pytest

    import workday_connect
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    with pytest.raises(
        WorkdayConnectStoreError,
        match="requires a JSON input file",
    ):
        workday_connect._record_agent_binding(
            SimpleNamespace(attachment_file=None),
            WorkdayConnectStore(tmp_path),
        )


def test_record_validation_failure_tracks_maker_authorization_remediation(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    import pytest

    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
    ):
        if phase_id == "runtime":
            store.approve_plan(
                "runtime",
                {
                    "phase": "runtime",
                    "scope": {"environmentId": "environment-id"},
                    "actions": ["Configure runtime"],
                    "flows": [
                        {"name": "REST", "workflowId": "flow-id"}
                    ],
                },
            )
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            evidence = {"outcome": "verified"}
            if (
                phase_id == "runtime"
                and action == "flow-attachment-confirmed"
            ):
                evidence["flowNames"] = ["REST"]
            store.complete_action(
                phase_id,
                action,
                evidence=evidence,
            )
        store.set_phase_status(phase_id, "complete")
    evidence_file = tmp_path / "employee-failure.json"
    evidence_file.write_text(
        json.dumps(
            {
                "remediationId": "WD-E2E-006",
                "scenarioName": "Check vacation balance",
                "affectedDomain": "Worker Data: Public Worker Reports",
                "timestamp": "2026-10-06T01:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    result = workday_connect._record_validation_failure(
        SimpleNamespace(evidence_file=evidence_file),
        store,
    )

    phase = store.load()["phases"]["maker-validation"]
    assert result["recorded"] is True
    assert phase["status"] == "blocked"
    assert phase["blocker"]["scenarioName"] == "Check vacation balance"
    assert phase["blocker"]["affectedDomain"] == (
        "Worker Data: Public Worker Reports"
    )

    success_file = tmp_path / "maker-validation.json"
    success_file.write_text(
        json.dumps(
            {
                "testUserCategory": "maker",
                "scenarioName": "Check worker profile",
                "timestamp": "2026-10-06T01:10:00Z",
                "outcome": "passed",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "record-validation",
            "--evidence-file",
            str(success_file),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        workday_connect.main()
    assert exc.value.code == 1
    capsys.readouterr()
    preserved_blocker = store.load()["phases"]["maker-validation"][
        "blocker"
    ]
    assert preserved_blocker["scenarioName"] == "Check vacation balance"
    assert preserved_blocker["affectedDomain"] == (
        "Worker Data: Public Worker Reports"
    )

    success_file.write_text(
        json.dumps(
            {
                "testUserCategory": "maker",
                "scenarioName": "Check vacation balance",
                "timestamp": "2026-10-06T01:10:00Z",
                "outcome": "passed",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(workday_connect, "_run_final_readiness", lambda _store: None)
    result = workday_connect._record_validation(
        SimpleNamespace(evidence_file=success_file),
        store,
    )

    assert result["lifecycleComplete"] is True
    maker_evidence = store.load()["phases"]["maker-validation"]["evidence"][0]
    assert maker_evidence["scenarioName"] == "Check vacation balance"
    assert maker_evidence["authorizationRemediationDomain"] == (
        "Worker Data: Public Worker Reports"
    )
    assert maker_evidence["authorizationRetestOutcome"] == (
        "verified-after-remediation"
    )


@pytest.mark.parametrize("transport_failure", [False, True])
def test_runtime_apply_revalidation_failure_does_not_persist_blocker(
    tmp_path: Path,
    monkeypatch,
    capsys,
    transport_failure: bool,
) -> None:
    import pytest

    import workday_connect
    import workday_connect_realms as realms
    from workday_connect_store import WorkdayConnectStore

    dev_identity = {
        "environmentId": "dev-environment-id",
        "environmentUrl": "https://contoso-dev.crm.dynamics.com",
        "tenantId": "tenant-id",
        "agentId": "dev-agent-id",
        "agentSchemaName": "gptagent_copilotforemployeeselfservicehr",
        "agentSlug": "ess-hr",
        "almFamilyId": "family-id",
        "commitSha": "dev123",
        "sourceAgentId": "dev-agent-id",
    }
    test_identity = {
        **dev_identity,
        "environmentId": "test-environment-id",
        "environmentUrl": "https://contoso-test.crm.dynamics.com",
        "agentId": "test-agent-id",
        "commitSha": "test123",
    }
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.record_target_discovery("dev", dev_identity, ring="test")
    store.record_target_discovery("test", test_identity, ring="test")
    store.activate_target("test")
    approved_state = store.load()
    def rediscover(*_args, **_kwargs):
        if transport_failure:
            raise OSError("network unavailable")
        return {**test_identity, "commitSha": "drifted"}, "test"

    monkeypatch.setattr(
        realms,
        "_discover_promoted_realm_identity",
        rediscover,
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "runtime-apply",
            "--plan-hash",
            "unused-after-revalidation-failure",
        ],
    )

    with pytest.raises(SystemExit) as exc:
        workday_connect.main()

    assert exc.value.code == 1
    error = capsys.readouterr().err
    expected = (
        "discovery failed before mutation"
        if transport_failure
        else "changed after approval: commitSha"
    )
    assert expected in error
    assert store.load() == approved_state


def test_invalid_validation_retry_preserves_stable_failure_evidence(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import pytest

    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
    ):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    store.set_phase_status(
        "maker-validation",
        "blocked",
        blocker={
            "operation": "record-validation-failure",
            "remediationId": "WD-E2E-006",
            "errorType": "workday-access",
            "failureSurface": "workday-response",
            "message": "Canonical guidance",
            "capturedAt": "2026-09-25T00:00:00Z",
        },
    )
    evidence_file = tmp_path / "invalid-validation.json"
    evidence_file.write_text(
        json.dumps(
            {
                "scenarioName": "Worker profile",
                "testUserCategory": "non-maker employee",
                "outcome": "verified",
                "timestamp": "not-a-timestamp",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "record-validation",
            "--evidence-file",
            str(evidence_file),
        ],
    )

    with pytest.raises(SystemExit) as exc:
        workday_connect.main()

    assert exc.value.code == 1
    blocker = store.load()["phases"]["maker-validation"]["blocker"]
    assert blocker["remediationId"] == "WD-E2E-006"
    assert blocker["failureSurface"] == "workday-response"
    assert blocker["capturedAt"] == "2026-09-25T00:00:00Z"
    assert blocker["operation"] == "record-validation"


def test_non_maker_validation_is_explicitly_post_skill(
    tmp_path: Path,
) -> None:
    import pytest

    import workday_connect
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
    ):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    runtime_plan = {
        "phase": "runtime",
        "scope": {"environmentId": "environment-id"},
        "actions": ["Configure runtime"],
        "flows": [{"name": "REST", "workflowId": "flow-id"}],
    }
    store.approve_plan("runtime", runtime_plan)
    for action in model.PHASE_REQUIRED_ACTIONS["runtime"]:
        evidence = {"outcome": "verified"}
        if action == "flow-attachment-confirmed":
            evidence["flowNames"] = ["REST"]
        store.complete_action(
            "runtime",
            action,
            evidence=evidence,
        )
    store.set_phase_status("runtime", "complete")
    evidence_file = tmp_path / "employee.json"
    evidence_file.write_text(
        json.dumps(
            {
                "testUserCategory": "non-maker employee",
                "timestamp": "2026-10-05T18:00:00-07:00",
                "outcome": "passed",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        workday_connect.WorkdayConnectContractError,
        match="post-skill activity",
    ):
        workday_connect._record_validation(
            SimpleNamespace(evidence_file=evidence_file),
            store,
        )

    state = store.load()
    assert state["status"] == "in-progress"
    assert state["phases"]["maker-validation"]["evidence"] == []
    assert "employeeTestAttempt" not in state["phases"]["maker-validation"]


def test_non_maker_cli_rejection_does_not_persist_blocker(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    before = store.initialize()
    evidence_file = tmp_path / "non-maker-validation.json"
    evidence_file.write_text(
        json.dumps(
            {
                "testUserCategory": "non-maker employee",
                "timestamp": "2026-10-05T18:00:00-07:00",
                "outcome": "passed",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "workday_connect.py",
            "--root",
            str(tmp_path),
            "record-validation",
            "--evidence-file",
            str(evidence_file),
        ],
    )

    with pytest.raises(SystemExit) as exc:
        workday_connect.main()

    assert exc.value.code == 1
    assert store.load() == before


def test_maker_success_completes_without_run_history_correlation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect
    import workday_connect_model as model
    from workday_connect_flightcheck import (
        effective_validation_state,
        validation_input_fingerprint,
    )
    from workday_connect_readiness_policy import PROFILE_POLICIES
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
    ):
        if phase_id == "runtime":
            store.approve_plan(
                "runtime",
                {
                    "phase": "runtime",
                    "scope": {"environmentId": "environment-id"},
                    "actions": ["Configure runtime"],
                    "flows": [{"name": "REST", "workflowId": "flow-id"}],
                },
            )
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            evidence = {"outcome": "verified"}
            if action == "flow-attachment-confirmed":
                evidence["flowNames"] = ["REST"]
            store.complete_action(
                phase_id,
                action,
                evidence=evidence,
            )
        store.set_phase_status(phase_id, "complete")
    evidence_file = tmp_path / "maker-validation.json"
    evidence_file.write_text(
        json.dumps(
            {
                "testUserCategory": "maker",
                "timestamp": "2026-10-05T18:00:00-07:00",
                "outcome": "passed",
            }
        ),
        encoding="utf-8",
    )

    def profile_runner(root, state, profile_name, **_kwargs):
        effective_state = effective_validation_state(root, state)
        return {
            "profile": profile_name,
            "sourceProfile": profile_name,
            "schemaVersion": "flightcheck.result.v2",
            "overall": "READY",
            "target": {
                "realm": "dev",
                "environmentId": "environment-id",
                "environmentUrl": "https://example.crm.dynamics.com",
                "tenantId": "tenant-id",
                "agentSlug": "ess-hr",
                "agentSchemaName": "contoso_agent",
                "agentId": "bot-id",
            },
            "inputFingerprint": validation_input_fingerprint(
                effective_state,
                profile_name,
            ),
            "checkpointStatuses": {
                checkpoint_id: "Passed"
                for checkpoint_id in PROFILE_POLICIES[
                    profile_name
                ].checkpoints
            },
            "acceptedSuppressions": [],
            "remediationIds": [],
            "accepted": True,
            "migrationBaseline": False,
        }

    monkeypatch.setattr(
        workday_connect,
        "run_profile",
        profile_runner,
    )

    result = workday_connect._record_validation(
        SimpleNamespace(evidence_file=evidence_file),
        store,
    )

    state = store.load()
    assert result["verified"] is True
    assert result["lifecycleComplete"] is True
    assert result["activeTargetRealm"] == "dev"
    assert result["completionMessage"] == (
        "Workday Connect is complete in Development. "
        "The maker Test pane validation passed. "
        "No further Workday Connect action is required in this realm."
    )
    assert result["postSkillNextSteps"] == [
        (
            "Promote the agent from Development to Test when ready. "
            "Open the source agent in Copilot Studio and use your "
            "organization's approved promotion process. Ask the maker "
            "responsible for agent deployment if you need access or "
            "instructions."
        ),
        (
            "After promotion is complete, return to Connect Workday and "
            "say that the agent was promoted to Test."
        ),
    ]
    assert "non-maker employee" not in " ".join(
        result["postSkillNextSteps"]
    )
    assert state["status"] == "ready"
    ready_status = workday_connect._status(SimpleNamespace(), store)
    for field in ("lifecycleComplete", "completionMessage", "postSkillNextSteps"):
        assert ready_status[field] == result[field]
    assert "employeeTestAttempt" not in state["phases"]["maker-validation"]
    assert set(
        state["phases"]["maker-validation"]["validationProfiles"]
    ) == {
        "workday-da:post-runtime",
        "workday-da:final",
    }
    maker_status = next(
        phase
        for phase in result["status"]["phases"]
        if phase["id"] == "maker-validation"
    )
    assert maker_status["readiness"]["accepted"] is True
    assert maker_status["readiness"]["summary"] == (
        "Maker validation readiness checks passed."
    )
    assert maker_status["readiness"]["validatedAt"]
    evidence = state["phases"]["maker-validation"]["evidence"][0]
    assert evidence["action"] == "maker-smoke-test"
    assert evidence["testUserCategory"] == "maker"
    assert evidence["timestamp"] == "2026-10-06T01:00:00Z"

    replay = workday_connect._record_validation(
        SimpleNamespace(evidence_file=evidence_file),
        store,
    )
    assert replay["replayed"] is True
    for field in ("lifecycleComplete", "completionMessage", "postSkillNextSteps"):
        assert replay[field] == result[field]
    assert store.load()["phases"]["maker-validation"]["evidence"] == (
        state["phases"]["maker-validation"]["evidence"]
    )


@pytest.mark.parametrize(
    "realm,display_name",
    [("dev", "Development"), ("test", "Test"), ("prod", "Production")],
)
def test_ready_status_confirms_current_realm_completion(realm, display_name) -> None:
    import workday_connect

    store = SimpleNamespace(
        status=lambda: {"status": "ready", "activeTargetRealm": realm},
    )
    result = workday_connect._status(SimpleNamespace(), store)

    assert result["lifecycleComplete"] is True
    assert result["completionMessage"] == (
        f"Workday Connect is complete in {display_name}. "
        "The maker Test pane validation passed. "
        "No further Workday Connect action is required in this realm."
    )
    assert result["postSkillNextSteps"][0].startswith(
        "Publish and deploy" if realm == "prod" else "Promote the agent"
    )
    if realm != "prod":
        assert result["postSkillNextSteps"][1].startswith(
            "After promotion is complete,"
        )


def test_unfinished_status_does_not_claim_completion() -> None:
    import workday_connect

    store = SimpleNamespace(
        status=lambda: {"status": "blocked", "activeTargetRealm": "dev"},
    )
    result = workday_connect._status(SimpleNamespace(), store)

    assert "lifecycleComplete" not in result
    assert "completionMessage" not in result
    assert "postSkillNextSteps" not in result


def test_post_skill_next_steps_are_realm_specific() -> None:
    import workday_connect

    dev_steps = workday_connect._post_skill_next_steps("dev")
    test_steps = workday_connect._post_skill_next_steps("test")
    prod_steps = workday_connect._post_skill_next_steps("prod")

    assert "promoted to Test" in " ".join(dev_steps)
    assert "promoted to Production" in " ".join(test_steps)
    assert "non-maker employee" not in " ".join(dev_steps)
    assert "non-maker employee" not in " ".join(test_steps)
    assert prod_steps == [
        "Publish and deploy the Production agent when ready.",
        (
            "After deployment, have each non-maker employee establish their own Workday "
            "connections in Microsoft 365 Chat."
        ),
        (
            "After deployment, validate an enabled Workday scenario with the published "
            "Production agent."
        ),
    ]
