# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

from __future__ import annotations

import copy
import io
import json
import re
import subprocess
import sys
import uuid

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest

import connect_lifecycle
import connect_servicenow_da as snow
from setup_existing_da import AUTHORING_READY_STEPS


ENVIRONMENT_ID = "00000000-0000-4000-8000-000000001111"
TENANT_ID = "00000000-0000-4000-8000-000000009999"
AGENT_ID = "00000000-0000-4000-8000-000000002222"
OTHER_AGENT_ID = "00000000-0000-4000-8000-000000002223"
CONNECTION_ID = "00000000-0000-4000-8000-000000003333"
APP_CLIENT_ID = "00000000-0000-4000-8000-000000006666"
SERVICENOW_CONNECTOR_APP_ID = "c26b24aa-7874-4e06-ad55-7d06b1f79b63"
AGENT_SLUG = "employee-self-service-hr"
_RECOVERY_HEADINGS = (
    "**Problem**",
    "**Category**",
    "**Owner**",
    "**Where**",
    "**Values to use**",
    "**Action**",
    "**Success**",
    "**Check again and resume**",
)


def _assert_recovery_handoff(value: dict) -> None:
    assert set(value) == {
        "problem",
        "category",
        "owner",
        "where",
        "values",
        "action",
        "success",
        "recheck",
        "message",
    }
    assert all(value[key] for key in value)
    assert all(heading in value["message"] for heading in _RECOVERY_HEADINGS)
    assert "{" not in value["message"]
_CONTRACT_PATH = (
    Path(__file__).resolve().parents[2]
    / "solutions"
    / "ess-maker-skills"
    / "src"
    / "skills"
    / "connect"
    / snow.PROVIDER_KEY
    / "contract.json"
)
_SCRIPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "solutions"
    / "ess-maker-skills"
    / "scripts"
    / "connect_servicenow_da.py"
)


@pytest.fixture(autouse=True)
def _disable_real_servicenow_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, _event: None,
    )


@pytest.fixture(autouse=True)
def _disable_tamper_check_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Most tests hand-write lifecycle fixtures; tamper tests opt back in."""
    monkeypatch.setattr(snow, "state_integrity_mismatch", lambda _state: False)


@pytest.fixture
def tamper_check_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        snow, "state_integrity_mismatch", connect_lifecycle.state_integrity_mismatch
    )


def _cli_output_without_rules(capsys: pytest.CaptureFixture[str]) -> dict:
    output = json.loads(capsys.readouterr().out)
    output.pop("agentRules", None)
    return output


def _context() -> dict:
    return {
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.HR_SCHEMA_NAME,
            "workspace_slug": AGENT_SLUG,
        },
        "active": {"slug": AGENT_SLUG},
        "environment": {
            "id": ENVIRONMENT_ID,
            "tenant_id": TENANT_ID,
            "ring": "test",
        },
    }


def _lifecycle_path(root: Path) -> Path:
    return (
        root
        / ".local"
        / "connect"
        / snow.PROVIDER_KEY
        / "agents"
        / AGENT_SLUG
        / "lifecycle.json"
    )


def _context_at(root: Path) -> dict:
    context = _context()
    context["root"] = root
    return context


def _add_current_agent_binding(
    context: dict,
    state: dict,
    components: dict,
) -> dict:
    state.setdefault("evidence", {})["credential"] = {
        "connectionId": CONNECTION_ID.replace("-", ""),
        "connectorId": snow.CONNECTOR_ID,
        "environmentId": context["environment"]["id"],
        "instanceName": "dev123",
        "resourceUri": APP_CLIENT_ID,
        "authMode": snow.AUTH_MODE,
        "physicalStatus": "Connected",
    }
    identity = snow._agent_binding_identity(
        context,
        state,
        components,
    )
    identity_sha256 = snow._canonical_json_hash(identity)
    state["evidence"]["agentConnection"] = {
        "kind": "binding-proof",
        "mode": "adk-verified",
        "verificationSource": "saved-draft-connection-reference",
        "bindingVerified": True,
        "status": "completed",
        "recordedAt": "2026-10-01T00:00:00Z",
        "physicalStatus": "Connected",
        "authMode": snow.AUTH_MODE,
        "connectionId": CONNECTION_ID.replace("-", ""),
        "binding": {
            "provider": snow.ACTIVE_PROFILE.provider_key,
            "profile": snow.ACTIVE_PROFILE.key,
            "agentSlug": context["agent"]["workspace_slug"],
            "agentId": context["agent"]["id"],
            "environmentId": context["environment"]["id"],
            "bindingIdentity": identity,
            "bindingIdentitySha256": identity_sha256,
        },
    }
    state["agentBindingIdentitySha256"] = identity_sha256
    state["connectionBindingHash"] = (
        snow._connection_binding_hash_for_identity(
            identity,
            recorded_at="2026-10-01T00:00:00Z",
        )
    )
    return state


def _seed_current_agent_binding(
    root: Path,
    components: dict,
    *,
    profile: str = "hrsd",
) -> dict:
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = root
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        _add_current_agent_binding(context, state, components)
        path = snow._lifecycle_state_path(context)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
    return state


def _confirm_identity_requirement(
    context: dict,
    *,
    choice: str = "email",
) -> dict:
    return snow.record_identity_requirement(
        context,
        choice=choice,
    )


def _complete_entra_admin(
    context: dict,
    *,
    client_id: str | None = None,
    status: str = "completed",
) -> dict:
    return snow.record_admin_phase(
        context,
        phase="entra-registration",
        status=status,
        client_id=client_id,
        application_registration_confirmed=True,
        claim_emission_confirmed=True,
        user_impersonation_scope_confirmed=True,
        connector_preauthorization_confirmed=True,
    )


def _complete_servicenow_admin(
    context: dict,
    *,
    status: str = "completed",
) -> dict:
    return snow.record_admin_phase(
        context,
        phase="servicenow-oidc",
        status=status,
        configuration_saved_confirmed=True,
        claim_mapping_confirmed=True,
    )


def _ack_identity_availability(
    context: dict,
    *,
    stage: str,
) -> dict:
    state = snow._load_lifecycle_state(context)
    contract, group = snow._identity_direct_group(
        context,
        stage=stage,
    )
    group_context = snow._business_group_context(
        context,
        contract,
        group,
    )
    return snow._record_business_group_acknowledgement(
        context,
        state,
        contract,
        group,
        context_sha256=snow._canonical_json_hash(group_context),
    )


def _record_test_identity_mapping(
    root: Path,
    *,
    candidates: tuple[str, ...] = ("employee_id",),
    selected_claim: str = "employee_id",
    user_field: str = "employee_number",
) -> dict:
    context = _context_at(root)
    state_path = _lifecycle_path(root)
    if not state_path.exists():
        state = snow._state_base(context, _components())
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        snow._write_json_atomic(state_path, state)
    assert candidates == (selected_claim,)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name=selected_claim,
        user_field=None,
        confirmed=True,
    )
    _complete_entra_admin(context, client_id=APP_CLIENT_ID)
    return snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field=user_field,
        confirmed=True,
    )


def _phase_contract(phase_id: str) -> dict:
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    return next(
        phase for phase in contract["phases"] if phase["id"] == phase_id
    )


def _seed_passing_test(
    root: Path,
    components: dict,
    *,
    publish: dict | None = None,
) -> dict:
    state = snow._state_base(_context(), components)
    normalized_connection_id = CONNECTION_ID.replace("-", "")
    state["evidence"]["credential"] = {
        "connectionId": normalized_connection_id,
        "connectorId": snow.CONNECTOR_ID,
        "environmentId": ENVIRONMENT_ID,
        "physicalStatus": "Connected",
        "authMode": snow.AUTH_MODE,
        "instanceName": "dev123",
        "resourceUri": APP_CLIENT_ID,
    }
    identity = snow._agent_binding_identity(
        _context(),
        state,
        components,
    )
    identity_sha256 = snow._canonical_json_hash(identity)
    state["evidence"]["agentConnection"] = {
        "kind": "binding-proof",
        "mode": "adk-verified",
        "verificationSource": "saved-draft-connection-reference",
        "bindingVerified": True,
        "status": "completed",
        "connectionId": normalized_connection_id,
        "physicalStatus": "Connected",
        "authMode": snow.AUTH_MODE,
        "recordedAt": "2026-10-01T00:00:00Z",
        "binding": {
            "bindingIdentity": identity,
            "bindingIdentitySha256": identity_sha256,
        },
    }
    state["agentBindingIdentitySha256"] = identity_sha256
    connection_binding_hash = snow._connection_binding_hash(
        _context(),
        state,
        components,
    )
    state["connectionBindingHash"] = connection_binding_hash
    state["evidence"]["test"] = {
        "kind": "maker-attestation",
        "status": "completed",
        "promptCategory": "list-my-open-hr-cases",
        "result": "pass",
        "failureCategory": None,
        "recordedAt": "2026-10-01T00:01:00Z",
        "binding": {
            "provider": snow.PROVIDER_KEY,
            "profile": snow.PROFILE_KEY,
            "agentSlug": AGENT_SLUG,
            "agentId": AGENT_ID,
            "environmentId": ENVIRONMENT_ID,
            "connectionId": normalized_connection_id,
            "draftSemanticHash": snow._draft_semantic_hash(components),
            "connectionBindingHash": connection_binding_hash,
        },
    }
    if publish is not None:
        state["evidence"]["publish"] = publish
    state_path = _lifecycle_path(root)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state), encoding="utf-8")
    return state


def _seed_complete_dev_state(
    root: Path,
    *,
    profile: str,
    legacy_publish_status: str | None = None,
    include_expected_values: bool = False,
) -> tuple[dict, dict]:
    product = snow.PRODUCT_PROFILES[profile]
    slug = (
        "employee-self-service-hr"
        if profile == "hrsd"
        else "employee-self-service-it"
    )
    agent_id = AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=slug,
    )
    context["root"] = root
    components = _target_profile_components(
        profile,
        instance_name="dev123",
        connection_id=CONNECTION_ID,
    )
    contract_path = (
        root
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    source_contract = (
        Path(__file__).resolve().parents[2]
        / "solutions"
        / "ess-maker-skills"
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        state["attested"] = True
        state["attestedAt"] = "2026-10-23T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        if include_expected_values:
            state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        state["evidence"]["credential"] = {
            "connectionId": CONNECTION_ID.replace("-", ""),
            "connectorId": snow.CONNECTOR_ID,
            "environmentId": ENVIRONMENT_ID,
            "instanceName": "dev123",
            "resourceUri": APP_CLIENT_ID,
            "authMode": snow.AUTH_MODE,
            "physicalStatus": "Connected",
        }
        binding_identity = snow._agent_binding_identity(
            context,
            state,
            components,
        )
        binding_identity_sha256 = snow._canonical_json_hash(
            binding_identity
        )
        state["evidence"]["agentConnection"] = {
            "kind": "binding-proof",
            "mode": "adk-verified",
            "verificationSource": "saved-draft-connection-reference",
            "bindingVerified": True,
            "status": "completed",
            "recordedAt": "2026-10-23T00:00:30Z",
            "physicalStatus": "Connected",
            "authMode": snow.AUTH_MODE,
            "connectionId": CONNECTION_ID.replace("-", ""),
            "binding": {
                "provider": product.provider_key,
                "profile": profile,
                "agentSlug": slug,
                "agentId": agent_id,
                "environmentId": ENVIRONMENT_ID,
                "bindingIdentity": binding_identity,
                "bindingIdentitySha256": binding_identity_sha256,
            },
        }
        state["agentBindingIdentitySha256"] = binding_identity_sha256
        state["connectionBindingHash"] = snow._connection_binding_hash(
            context,
            state,
            components,
        )
        state["phases"] = {}
        for phase in contract["phases"]:
            checkpoint_results = {}
            for target in phase["checkpoints"]:
                checkpoints = (
                    [
                        f"{target[:-1]}{suffix}-001"
                        for suffix in (
                            "APP",
                            "CLAIMS",
                            "SCOPE",
                            "PREAUTH",
                            "PERMISSIONS",
                            "CONSENT",
                        )
                    ]
                    if target.endswith("*")
                    else [target]
                )
                for checkpoint in checkpoints:
                    checkpoint_results[checkpoint] = (
                        "Passed"
                        if "Passed" in phase["completionStatuses"]
                        else phase["completionStatuses"][0]
                    )
            state["phases"][phase["id"]] = {
                "status": "done",
                "checkpointResults": checkpoint_results,
                "checkpointAcknowledgements": {},
            }
        state["evidence"]["test"] = {
            "kind": "maker-attestation",
            "status": "completed",
            "promptCategory": product.test_prompt_category,
            "result": "pass",
            "failureCategory": None,
            "recordedAt": "2026-10-23T00:01:00Z",
            "binding": {
                "provider": product.provider_key,
                "profile": profile,
                "agentSlug": slug,
                "agentId": agent_id,
                "environmentId": ENVIRONMENT_ID,
                "connectionId": CONNECTION_ID.replace("-", ""),
                "draftSemanticHash": state["draftSemanticHash"],
                "connectionBindingHash": state["connectionBindingHash"],
            },
        }
        if profile == "hrsd":
            state["adminSetup"]["phaseHandoffs"][
                "plugin-prerequisites"
            ] = {
                "status": "completed",
                "evidence": {
                    "kind": "structured-admin-attestation",
                    "recordedAt": "2026-10-23T00:00:05Z",
                },
            }
        identity_binding = {
            "tenantId": TENANT_ID,
            "environmentId": ENVIRONMENT_ID,
            "instanceName": "dev123",
            "applicationClientId": APP_CLIENT_ID,
            "provider": product.provider_key,
            "profile": profile,
            "agentSlug": slug,
            "agentId": agent_id,
        }
        candidate_hash = snow._identity_candidate_set_hash(
            application_client_id=APP_CLIENT_ID,
            candidates=["email"],
            binding=identity_binding,
        )
        state["evidence"]["identityClaimCandidates"] = {
            "kind": "administrator-confirmed-claim-candidates",
            "status": "entra-confirmed",
            "currentSource": "direct-capture",
            "applicationClientId": APP_CLIENT_ID,
            "candidates": ["email"],
            "candidateSetSha256": candidate_hash,
            "entraAdministratorConfirmed": True,
            "identityHandoffConfirmed": True,
            "binding": copy.deepcopy(identity_binding),
            "provenanceSha256": "a" * 64,
            "importedWorkbookSha256": "a" * 64,
            "importedFileFormat": "direct",
            "sheetProtected": False,
            "recordedAt": "2026-10-23T00:00:08Z",
        }
        mapping = {
            "kind": "administrator-confirmed-identity-mapping",
            "status": "servicenow-confirmed",
            "applicationClientId": APP_CLIENT_ID,
            "tokenClaimName": "email",
            "serviceNowUserField": "email",
            "candidateSetSha256": candidate_hash,
            "entraAdministratorConfirmed": True,
            "serviceNowAdministratorConfirmed": True,
            "binding": copy.deepcopy(identity_binding),
            "provenanceSha256": "b" * 64,
            "importedWorkbookSha256": "b" * 64,
            "importedFileFormat": "direct",
            "sheetProtected": False,
            "recordedAt": "2026-10-23T00:00:10Z",
        }
        mapping["relationshipSha256"] = (
            snow._identity_mapping_relationship_hash(mapping)
        )
        state["evidence"]["identityMapping"] = mapping
        state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] = {
            "status": "completed",
            "evidence": {
                "kind": "structured-admin-attestation",
                "recordedAt": "2026-10-23T00:00:10Z",
                "currentSource": "identity-mapping",
                "identityMappingReceiptConfirmed": True,
                "mappingReceiptCurrent": True,
                "oidcCapabilityConfirmed": True,
                "runbookCompleted": True,
                "mappingDetailsCollected": True,
                "claimMappingConfirmed": True,
                "tokenClaimName": "email",
                "serviceNowUserField": "email",
                "candidateSetSha256": candidate_hash,
                "mappingWorkbookSha256": "b" * 64,
                "mappingRelationshipSha256": mapping[
                    "relationshipSha256"
                ],
                "activeUserMatchConfirmed": True,
                "connectorPreauthorizationConfirmed": True,
                "binding": copy.deepcopy(identity_binding),
            },
        }
        state["adminSetup"]["phaseHandoffs"]["entra-registration"] = {
            "status": "completed",
            "evidence": {
                "kind": "structured-admin-attestation",
                "recordedAt": "2026-10-23T00:00:08Z",
                "currentSource": "identity-handoff",
                "identityHandoffConfirmed": True,
                "entraAdministratorConfirmed": True,
                "clientId": APP_CLIENT_ID,
                "directoryTenantId": TENANT_ID,
                "tokenClaimCandidates": ["email"],
                "selectedClaimName": "email",
                "candidateSetSha256": candidate_hash,
                "mappingWorkbookSha256": "a" * 64,
                "tokenClaimEmissionConfirmed": True,
                "binding": copy.deepcopy(identity_binding),
            },
        }
        state["evidence"]["lastInspection"] = {
            "mode": "live",
            "agentId": agent_id,
            "environmentId": ENVIRONMENT_ID,
            "componentHash": state["componentHash"],
            "components": snow.summarize_components(components),
        }
        portal_topic = snow._portal_topic_component(components)
        snow._record_portal_confirmation(
            state,
            topic=portal_topic,
            portal_url="https://dev123.service-now.com/employee",
            instance_name="dev123",
            source="test-seed",
        )
        if legacy_publish_status is not None:
            state["phases"]["publish"] = {
                "status": legacy_publish_status,
                "checkpointResults": {},
            }
            state["evidence"]["publish"] = {
                "status": "completed",
                "componentHash": state["componentHash"],
            }
        state_path = snow._lifecycle_state_path(context)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
    return context, state


def _to_legacy_attested_shape(state: dict) -> dict:
    """Rewrite current merged-phase evidence into the pre-v13 shape."""
    record = state["evidence"]["agentConnection"]
    for key in ("mode", "verificationSource", "bindingVerified"):
        record.pop(key, None)
    record["kind"] = "maker-attestation"
    record["makerAttested"] = True
    phases = {}
    for phase_id, phase in state["phases"].items():
        phases[phase_id] = phase
        if phase_id == "credential":
            phases["agent-connection"] = {
                "status": "done",
                "checkpointResults": {"legacy": "Manual"},
                "checkpointAcknowledgements": {},
            }
    state["phases"] = phases
    return state


def _target_profile_components(
    profile: str,
    *,
    instance_name: str,
    connection_id: str | None = None,
) -> dict:
    product = snow.PRODUCT_PROFILES[profile]
    namespace = "ServiceNowHRSD" if profile == "hrsd" else "ServiceNowITSM"
    portal_display = (
        "Set ServiceNow Portal BaseURI"
        if profile == "hrsd"
        else "Set ServiceNow Portal Base URI"
    )
    portal_variable = (
        "Global.ServiceNowHRSDPortalBaseURI"
        if profile == "hrsd"
        else "Global.ServiceNowITSMPortalBaseURI"
    )
    components = {
        "changeToken": "target-token",
        "botComponentChanges": [
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": "00000000-0000-4000-8000-000000005551",
                    "version": 1,
                    "displayName": f"{namespace} Runtime",
                    "schemaName": (
                        f"{product.schema_name}.topic.{namespace}Runtime"
                    ),
                    "state": "Active",
                    "status": "Active",
                    "dialog": {
                        "$kind": "TaskDialog",
                        "action": {
                            "$kind": "InvokeConnectorAction",
                            "connectionReference": "servicenow-ref",
                        },
                    },
                },
            },
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": "00000000-0000-4000-8000-000000005552",
                    "version": 1,
                    "displayName": f"{namespace} Setup Configurations",
                    "schemaName": (
                        f"{product.schema_name}.topic."
                        f"{namespace}SetupConfigurations"
                    ),
                    "state": "Active",
                    "status": "Active",
                    "dialog": {
                        "$kind": "TaskDialog",
                        "beginDialog": {
                            "actions": [
                                {
                                    "$kind": "SetVariable",
                                    "displayName": portal_display,
                                    "variable": portal_variable,
                                    "value": {
                                        "$kind": "Literal",
                                        "literalValue": (
                                            f"https://{instance_name}."
                                            "service-now.com/employee"
                                        ),
                                    },
                                }
                            ],
                        },
                    },
                },
            },
        ],
        "connectionReferenceChanges": [
            {
                "$kind": "ConnectionReferenceInsert",
                "connectionReference": {
                    "$kind": "ConnectionReference",
                    "id": "00000000-0000-4000-8000-000000004441",
                    "version": 1,
                    "connectionId": (
                        connection_id.replace("-", "")
                        if connection_id
                        else None
                    ),
                    "connectorId": snow.CONNECTOR_ID,
                    "connectionReferenceLogicalName": "servicenow-ref",
                    "displayName": "ServiceNow",
                    "sharedConnectionParameters": json.dumps(
                        {
                            "name": snow.AUTH_MODE,
                            "values": {
                                "token:InstanceName": {
                                    "value": instance_name,
                                },
                                "token:ResourceUri": {
                                    "value": APP_CLIENT_ID,
                                },
                            },
                        }
                    ),
                },
            }
        ],
        "connectorDefinitionChanges": [],
    }
    return components


def _components(connection_id: str | None = None) -> dict:
    return {
        "changeToken": "token",
        "botComponentChanges": [
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": "00000000-0000-4000-8000-000000005555",
                    "version": 7,
                    "displayName": "ServiceNow HRSD Common Orchestrator",
                    "schemaName": (
                        f"{snow.HR_SCHEMA_NAME}.topic."
                        "ServiceNowHRSDSystemCommonOrchestrator"
                    ),
                    "state": "Active",
                    "status": "Active",
                    "dialog": {
                        "$kind": "TaskDialog",
                        "action": {
                            "$kind": "InvokeConnectorAction",
                            "connectionReference": "servicenow-ref",
                        },
                    },
                },
            },
                {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "schemaName": f"{snow.HR_SCHEMA_NAME}.topic.WorkdayRuntime",
                    "state": "Active",
                    "dialog": {
                        "$kind": "TaskDialog",
                        "action": {
                            "$kind": "InvokeFlowAction",
                            "flowId": "flow-1",
                        },
                    },
                },
            },
        ],
        "connectionReferenceChanges": [
            {
                "$kind": "ConnectionReferenceInsert",
                "connectionReference": {
                    "$kind": "ConnectionReference",
                    "version": 4,
                    "id": "00000000-0000-4000-8000-000000004444",
                    "connectionId": connection_id,
                    "connectorId": snow.CONNECTOR_ID,
                    "connectionReferenceLogicalName": "servicenow-ref",
                    "displayName": "ServiceNow",
                    "sharedConnectionParameters": json.dumps(
                        {
                            "name": "entraIDUserLogin",
                            "values": {
                                "token:ResourceUri": {"value": APP_CLIENT_ID},
                                "token:InstanceName": {"value": "dev123"},
                            },
                        }
                    ),
                },
            }
        ],
        "connectorDefinitionChanges": [
            {"$kind": "ConnectorDefinitionInsert"}
        ],
    }


def _portal_components() -> dict:
    components = _components()
    components["botComponentChanges"].insert(
        1,
        {
            "$kind": "BotComponentInsert",
            "component": {
                "$kind": "DialogComponent",
                "id": "00000000-0000-4000-8000-000000005556",
                "version": 3,
                "displayName": "ServiceNow HRSD Setup Configurations",
                "schemaName": (
                    f"{snow.HR_SCHEMA_NAME}.topic."
                    "ServiceNowHRSDSetupConfigurations"
                ),
                "state": "Active",
                "status": "Active",
                "dialog": {
                    "$kind": "TaskDialog",
                    "beginDialog": {
                        "actions": [
                            {
                                "$kind": "SetVariable",
                                "displayName": (
                                    "Set ServiceNow Portal BaseURI"
                                ),
                                "variable": (
                                    "Global.ServiceNowHRSDPortalBaseURI"
                                ),
                                "value": {
                                    "$kind": "Literal",
                                    "literalValue": (
                                        "https://dev123.service-now.com/"
                                        "employee"
                                    ),
                                },
                            }
                        ]
                    },
                },
            },
        },
    )
    return components


def _connection_record(
    connection_id: str = CONNECTION_ID,
    *,
    display_name: str = "ServiceNow",
    status: str = "Connected",
    auth_mode: str = snow.AUTH_MODE,
    instance_name: str = "dev123",
    resource_uri: str = APP_CLIENT_ID,
) -> dict:
    return {
        "name": connection_id.replace("-", ""),
        "properties": {
            "displayName": display_name,
            "apiId": snow.CONNECTOR_ID,
            "statuses": [{"target": "token", "status": status}],
            "connectionParametersSet": {
                "name": auth_mode,
                "values": {
                    "token:InstanceName": {"value": instance_name},
                    "token:ResourceUri": {"value": resource_uri},
                },
            },
        },
    }


def _profile_context(
    profile: str,
    *,
    agent_id: str,
    agent_slug: str,
) -> dict:
    schema = (
        snow.HR_SCHEMA_NAME if profile == "hrsd" else snow.IT_SCHEMA_NAME
    )
    return {
        "root": Path.cwd(),
        "agent": {
            "id": agent_id,
            "schema_name": schema,
            "workspace_slug": agent_slug,
        },
        "active": {"slug": agent_slug},
        "environment": {
            "id": ENVIRONMENT_ID,
            "tenant_id": TENANT_ID,
            "ring": "test",
        },
    }


def _write_shared_source_state(
    root: Path,
    *,
    profile: str,
    agent_id: str,
    agent_slug: str,
    environment_id: str = ENVIRONMENT_ID,
    instance_name: str = "dev123",
    include_oidc: bool = True,
    include_credential: bool = True,
) -> Path:
    source_profile = snow.PRODUCT_PROFILES[profile]
    source_path = (
        root
        / ".local"
        / "connect"
        / source_profile.provider_key
        / "agents"
        / agent_slug
        / "lifecycle.json"
    )
    binding = {
        "tenantId": TENANT_ID,
        "environmentId": environment_id,
        "instanceName": instance_name,
        "applicationClientId": APP_CLIENT_ID,
        "provider": source_profile.provider_key,
        "profile": profile,
        "agentSlug": agent_slug,
        "agentId": agent_id,
    }
    candidates = {
        "kind": "administrator-confirmed-claim-candidates",
        "status": "entra-confirmed",
        "currentSource": "local-handoff",
        "applicationClientId": APP_CLIENT_ID,
        "candidates": ["employee_id"],
        "entraAdministratorConfirmed": True,
        "tokenClaimEmissionConfirmed": True,
        "binding": binding,
        "provenanceSha256": "a" * 64,
        "sourceWorkbookSha256": "c" * 64,
        "sourceWorkbookRole": "legacy-handoff",
        "importedWorkbookSha256": "a" * 64,
        "importedFileFormat": "xlsx",
        "sheetProtected": True,
        "recordedAt": "2026-10-01T00:01:00Z",
    }
    candidates["candidateSetSha256"] = snow._identity_candidate_set_hash(
        application_client_id=APP_CLIENT_ID,
        candidates=candidates["candidates"],
        binding=binding,
    )
    mapping = {
        "kind": "administrator-confirmed-identity-mapping",
        "status": "servicenow-confirmed",
        "applicationClientId": APP_CLIENT_ID,
        "tokenClaimName": "employee_id",
        "serviceNowUserField": "employee_number",
        "candidateSetSha256": candidates["candidateSetSha256"],
        "entraAdministratorConfirmed": True,
        "tokenClaimEmissionConfirmed": True,
        "serviceNowAdministratorConfirmed": True,
        "binding": binding,
        "provenanceSha256": "b" * 64,
        "sourceWorkbookSha256": "c" * 64,
        "sourceWorkbookRole": "legacy-handoff",
        "importedWorkbookSha256": "b" * 64,
        "importedFileFormat": "xlsx",
        "sheetProtected": True,
        "recordedAt": "2026-10-01T00:01:00Z",
    }
    mapping["relationshipSha256"] = snow._identity_mapping_relationship_hash(
        mapping
    )
    phase_handoffs = {
        "preflight": {
            "status": "completed",
            "evidence": {
                "kind": "read-only-resource-discovery",
                "instanceName": instance_name,
                "recordedAt": "2026-10-01T00:00:00Z",
            },
        },
        "entra-registration": {
            "status": "completed",
            "evidence": {
                "kind": "structured-admin-attestation",
                "currentSource": "administrator-confirmed",
                "entraAdministratorConfirmed": True,
                "applicationRegistrationConfirmed": True,
                "clientId": APP_CLIENT_ID,
                "tokenClaimCandidates": candidates["candidates"],
                "selectedClaimName": "employee_id",
                "tokenClaimEmissionConfirmed": True,
                "userImpersonationScopeConfirmed": True,
                "connectorPreauthorizationConfirmed": True,
                "candidateSetSha256": candidates["candidateSetSha256"],
                "mappingWorkbookSha256": "a" * 64,
                "binding": binding,
                "recordedAt": "2026-10-01T00:00:00Z",
            },
        },
        "servicenow-oidc": (
            {
                "status": "completed",
                "evidence": {
                    "kind": "structured-admin-attestation",
                    "oidcCapabilityConfirmed": True,
                    "identityMappingReceiptConfirmed": True,
                    "mappingReceiptCurrent": True,
                    "runbookCompleted": True,
                    "mappingDetailsCollected": True,
                    "claimMappingConfirmed": True,
                    "activeUserMatchConfirmed": True,
                    "connectorPreauthorizationConfirmed": True,
                    "tokenClaimName": "employee_id",
                    "serviceNowUserField": "employee_number",
                    "candidateSetSha256": candidates[
                        "candidateSetSha256"
                    ],
                    "mappingRelationshipSha256": mapping[
                        "relationshipSha256"
                    ],
                    "binding": binding,
                    "recordedAt": "2026-10-01T00:01:00Z",
                },
            }
            if include_oidc
            else {"status": "pending"}
        ),
        "credential": (
            {
                "status": "completed",
                "evidence": {
                    "kind": "maker-connection-return",
                    "connectionId": CONNECTION_ID.replace("-", ""),
                    "recordedAt": "2026-10-01T00:02:00Z",
                },
            }
            if include_credential
            else {"status": "pending"}
        ),
    }
    state = {
        "schemaVersion": snow.LIFECYCLE_SCHEMA_VERSION,
        "provider": source_profile.provider_key,
        "profile": profile,
        "agentSlug": agent_slug,
        "agentId": agent_id,
        "agentSchemaName": source_profile.schema_name,
        "tenantId": TENANT_ID,
        "environmentId": environment_id,
        "ring": "test",
        "attested": True,
        "phases": {
            "preflight": {"status": "done"},
            "entra-registration": {"status": "done"},
            "servicenow-oidc": {
                "status": "done" if include_oidc else "pending"
            },
            "credential": {
                "status": "done" if include_credential else "pending"
            },
            "topics": {"status": "pending"},
            "test": {"status": "pending"},
            "publish": {"status": "pending"},
        },
        "adminSetup": {
            "schemaVersion": snow.ADMIN_SETUP_SCHEMA_VERSION,
            "scope": profile,
            "authMode": snow.AUTH_MODE,
            "preflight": {
                "instanceName": instance_name,
                "instanceOrigin": (
                    f"https://{instance_name}.service-now.com"
                ),
                "discovery": {},
            },
            "phaseHandoffs": phase_handoffs,
        },
        "evidence": {
            "identityClaimCandidates": candidates,
            **({"identityMapping": mapping} if include_oidc else {}),
            **(
                {
                    "credential": {
                        "connectionId": CONNECTION_ID.replace("-", ""),
                        "displayName": "Shared ServiceNow",
                        "connectorId": snow.CONNECTOR_ID,
                        "physicalStatus": "Connected",
                        "authMode": snow.AUTH_MODE,
                        "environmentId": environment_id,
                        "instanceName": instance_name,
                        "resourceUri": APP_CLIENT_ID,
                    },
                    "topics": {"customerChoice": "source-only"},
                    "test": {"status": "completed", "result": "pass"},
                    "publish": {"status": "completed"},
                }
                if include_credential
                else {}
            ),
        },
        "transactions": {"topics": {}},
        "migration": {},
    }
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text(json.dumps(state), encoding="utf-8")
    return source_path


def _write_shared_target_state(
    root: Path,
    *,
    profile: str,
    agent_id: str,
    agent_slug: str,
    instance_name: str | None = None,
) -> tuple[dict, Path]:
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
    )
    target_profile = snow.PRODUCT_PROFILES[profile]
    path = (
        root
        / ".local"
        / "connect"
        / target_profile.provider_key
        / "agents"
        / agent_slug
        / "lifecycle.json"
    )
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _components())
        state["attested"] = True
        state["acceptedContractRevision"] = 1
        state["phases"] = {
            phase: {"status": "pending", "checkpointResults": {}}
            for phase in (
                "preflight",
                "entra-registration",
                "servicenow-oidc",
                "credential",
                "topics",
                "portal-url",
                "test",
            )
        }
        if instance_name:
            state["adminSetup"]["preflight"]["instanceName"] = instance_name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    return context, path


def _prepare_shared_reuse_resume(
    root: Path,
) -> tuple[dict, Path, Path]:
    source_path = _write_shared_source_state(
        root,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_oidc=True,
        include_credential=True,
    )
    source_state = json.loads(source_path.read_text(encoding="utf-8"))
    source_state["phases"]["test"]["checkpointResults"] = {
        "SN-DA-HRSD-TEST-001": "Manual"
    }
    source_path.write_text(json.dumps(source_state), encoding="utf-8")
    context, target_path = _write_shared_target_state(
        root,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    contract_source = (
        snow.SOLUTION_ROOT / snow.ITSM_PROFILE.contract_path
    )
    contract_target = root / snow.ITSM_PROFILE.contract_path
    contract_target.parent.mkdir(parents=True, exist_ok=True)
    contract_target.write_bytes(contract_source.read_bytes())
    contract = json.loads(contract_target.read_text(encoding="utf-8"))
    state = json.loads(target_path.read_text(encoding="utf-8"))
    state["acceptedContractRevision"] = contract["contractRevision"]
    state["phases"]["preflight"] = {
        "status": "done",
        "checkpointResults": {
            contract["phases"][0]["checkpoints"][0]: "Passed"
        },
        "checkpointAcknowledgements": {},
    }
    state["adminSetup"]["phaseHandoffs"]["preflight"] = {
        "status": "completed",
        "evidence": {
            "kind": "maker-confirmed-target",
            "instanceName": "dev123",
            "recordedAt": "2026-11-03T00:00:00Z",
        },
    }
    target_path.write_text(json.dumps(state), encoding="utf-8")
    with snow.product_profile_context("itsm"):
        normalized = snow._load_lifecycle_state(context)
        snow._write_lifecycle_state(context, normalized)
    return context, source_path, target_path


def _write_portal_value_source_state(
    root: Path,
    *,
    profile: str,
    agent_id: str,
    agent_slug: str,
    portal_url: str,
    instance_name: str = "dev123",
    environment_id: str = ENVIRONMENT_ID,
    tenant_id: str = TENANT_ID,
    valid_proof: bool = True,
) -> Path:
    path = _write_shared_source_state(
        root,
        profile=profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
        environment_id=environment_id,
        instance_name=instance_name,
        include_oidc=False,
        include_credential=False,
    )
    state = json.loads(path.read_text(encoding="utf-8"))
    state["tenantId"] = tenant_id
    state["adminSetup"]["phaseHandoffs"]["preflight"] = {
        "status": "completed",
        "evidence": {
            "kind": "maker-confirmed-target",
            "instanceName": instance_name,
            "recordedAt": "2026-10-01T00:00:00Z",
        },
    }
    binding = {
        "provider": state["provider"],
        "profile": state["profile"],
        "agentSlug": agent_slug,
        "agentId": agent_id,
        "environmentId": environment_id,
        "tenantId": tenant_id,
        "instanceName": instance_name,
        "topicId": f"topic-{agent_slug}",
        "topicSchemaName": f"{state['agentSchemaName']}.topic.SetupConfigurations",
    }
    state.setdefault("evidence", {})["portalConfirmation"] = {
        "kind": "maker-confirmed-portal-url",
        "status": "confirmed",
        "source": "committed",
        "portalUrl": portal_url,
        "recordedAt": "2026-10-01T00:03:00Z",
        "readbackAt": "2026-10-01T00:03:00Z",
        "binding": binding,
        "readbackEvidence": {
            "topicVersion": 1 if valid_proof else None,
            "topicContentHashExcludingVersion": (
                "a" * 64 if valid_proof else ""
            ),
        },
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def _seed_admin_credential_requirements(
    root: Path,
    *,
    include_binding: bool = False,
) -> None:
    state = (
        _seed_current_agent_binding(root, _components())
        if include_binding
        else snow._state_base(_context(), _components())
    )
    setup = snow._admin_setup(state)
    setup["preflight"]["instanceName"] = "dev123"
    setup["phaseHandoffs"]["entra-registration"] = {
        "status": "completed",
        "evidence": {
            "kind": "structured-admin-attestation",
            "recordedAt": "2026-10-01T00:00:00Z",
            "clientId": APP_CLIENT_ID,
        },
    }
    snow._write_json_atomic(_lifecycle_path(root), state)


def _write_foundation_context(
    root: Path,
    *,
    components: dict | None = None,
    canonical_account: str | None = None,
    operational_account: str | None = None,
) -> Path:
    setup_path = root / snow.SETUP_STATE
    config_path = root / snow.ACTIVE_CONFIG
    snapshot = Path(
        "workspace/agents/employee-self-service-hr/"
        ".agentbuilder/components.json"
    )
    setup_path.parent.mkdir(parents=True, exist_ok=True)
    setup_path.write_text(
        json.dumps(
            {
                "schema_version": 4,
                "intent": "DA foundation setup",
                "environment": {
                    "id": ENVIRONMENT_ID,
                    "tenant_id": "00000000-0000-4000-8000-000000009999",
                    "ring": "test",
                    "api_version": "2024-10-01",
                    "power_platform_api_endpoint": (
                        "https://example.environment.api.test.powerplatform.com"
                    ),
                    **(
                        {"account": canonical_account}
                        if canonical_account
                        else {}
                    ),
                },
                "agents": {
                    AGENT_ID: {
                        "connect_ready": False,
                        "agent": {
                            "id": AGENT_ID,
                            "schema_name": snow.HR_SCHEMA_NAME,
                            "realm": "dev",
                            "workspace_slug": AGENT_SLUG,
                        },
                        "workspace": {
                            "folder": f"workspace/agents/{AGENT_SLUG}",
                            "agent_path": "agent.mcs.yml",
                        },
                        "steps": {
                            "SETUP-01": {"state": "done"},
                            "SETUP-02.1": {"state": "done"},
                            "SETUP-02.2": {"state": "blocked"},
                            "SETUP-03": {"state": "done"},
                            "SETUP-04": {"state": "done"},
                            "SETUP-05": {"state": "blocked"},
                            "SETUP-06": {"state": "done"},
                            "SETUP-07": {"state": "done"},
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    config_path.write_text(
        json.dumps(
            {
                "activeAgent": AGENT_SLUG,
                **(
                    {"account": operational_account}
                    if operational_account
                    else {}
                ),
                "agents": [
                    {
                        "slug": AGENT_SLUG,
                        "botId": AGENT_ID,
                        "agentBuilderChangeSetPath": snapshot.as_posix(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    if components is not None:
        snapshot_path = root / snapshot
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_text(json.dumps(components), encoding="utf-8")
    return snapshot


def test_summarize_components_separates_servicenow_from_workday_flows() -> None:
    result = snow.summarize_components(_components(CONNECTION_ID))

    assert result["serviceNowTopicCount"] == 1
    assert result["activeServiceNowTopicCount"] == 1
    assert result["serviceNowTopics"][0]["displayName"] == (
        "ServiceNow HRSD Common Orchestrator"
    )
    assert result["serviceNowInvokeConnectorActionCount"] == 1
    assert result["serviceNowInvokeFlowActionCount"] == 0
    assert result["invokeFlowActionCount"] == 1
    assert result["cloudFlowDefinitionCount"] == 0
    assert result["reference"]["instanceName"] == "dev123"
    assert result["reference"]["resourceUri"] == APP_CLIENT_ID


def test_summarize_components_requires_active_state_and_status() -> None:
    components = _components(CONNECTION_ID)
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Active"
    topic["status"] = "Inactive"

    result = snow.summarize_components(components)

    assert result["serviceNowTopicCount"] == 1
    assert result["activeServiceNowTopicCount"] == 0


def test_draft_semantic_hash_ignores_only_known_publish_metadata() -> None:
    components = _components(CONNECTION_ID)
    baseline = snow._draft_semantic_hash(components)
    metadata_only = copy.deepcopy(components)
    metadata_only["changeToken"] = "server-revision"
    topic = metadata_only["botComponentChanges"][0]["component"]
    topic["version"] = 99
    topic["auditInfo"] = {"modifiedAt": "2026-10-01T00:00:00Z"}

    assert snow._draft_semantic_hash(metadata_only) == baseline

    authored_edit = copy.deepcopy(metadata_only)
    authored_edit["botComponentChanges"][0]["component"]["displayName"] = (
        "Edited authored topic"
    )
    assert snow._draft_semantic_hash(authored_edit) != baseline

    connection_edit = copy.deepcopy(metadata_only)
    reference = connection_edit["connectionReferenceChanges"][0][
        "connectionReference"
    ]
    parameters = json.loads(reference["sharedConnectionParameters"])
    parameters["values"]["token:InstanceName"]["value"] = "dev456"
    reference["sharedConnectionParameters"] = json.dumps(parameters)
    assert snow._draft_semantic_hash(connection_edit) != baseline


def test_draft_semantic_hash_fails_closed_on_malformed_relevant_shape() -> None:
    components = _components(CONNECTION_ID)
    components["botComponentChanges"] = {"unexpected": True}

    with pytest.raises(snow.ServiceNowConnectError, match="topic collection"):
        snow._draft_semantic_hash(components)


def test_portal_url_payload_updates_only_exact_literal_node() -> None:
    components = _portal_components()
    before = copy.deepcopy(components)

    payload, preimage, postimage = snow.build_portal_url_update_payload(
        components,
        "https://dev123.service-now.com/hrportal",
        expected_instance_name="dev123",
    )

    assert payload["changeToken"] == "token"
    assert len(payload["botComponentChanges"]) == 1
    update = payload["botComponentChanges"][0]
    assert update["$kind"] == "BotComponentUpdate"
    assert update["component"] == postimage
    assert snow._portal_literal_value(preimage) == (
        "https://dev123.service-now.com/employee"
    )
    assert snow._portal_literal_value(postimage) == (
        "https://dev123.service-now.com/hrportal"
    )
    assert components == before
    restored = copy.deepcopy(postimage)
    snow._portal_value_node(restored)["value"]["literalValue"] = (
        snow._portal_literal_value(preimage)
    )
    assert snow._component_content_hash(restored) == (
        snow._component_content_hash(preimage)
    )


def _portal_expression_components() -> dict:
    components = _portal_components()
    topic = components["botComponentChanges"][1]["component"]
    node = snow._portal_value_node(topic)
    node["value"] = {
        "$kind": "ValueExpression",
        "expressionText": (
            '"https://dev123.service-now.com/employee"'
        ),
    }
    return components


def _portal_literal_value_expression_components(
    literal: str = "https://<instance>.service-now.com/sp",
) -> dict:
    components = _portal_components()
    topic = components["botComponentChanges"][1]["component"]
    node = snow._portal_value_node(topic)
    node["value"] = {
        "$kind": "ValueExpression",
        "literalValue": literal,
    }
    return components


def test_portal_value_expression_literal_wrapper_preserves_shape_and_preimage(
) -> None:
    components = _portal_literal_value_expression_components()
    before = copy.deepcopy(components)

    summary = snow.portal_configuration_summary(
        components,
        expected_instance_name="dev123",
    )
    payload, preimage, postimage = snow.build_portal_url_update_payload(
        components,
        "https://dev123.service-now.com/hrportal",
        expected_instance_name="dev123",
    )

    assert summary["configured"] is False
    assert summary["valid"] is False
    assert summary["reason"] == "placeholder"
    assert snow._portal_value_node(preimage)["value"] == {
        "$kind": "ValueExpression",
        "literalValue": "https://<instance>.service-now.com/sp",
    }
    assert snow._portal_value_node(postimage)["value"] == {
        "$kind": "ValueExpression",
        "literalValue": "https://dev123.service-now.com/hrportal",
    }
    assert payload["botComponentChanges"][0]["component"] == postimage
    restored = copy.deepcopy(postimage)
    snow._write_portal_value(
        snow._portal_value_node(restored)["value"],
        snow._portal_literal_value(preimage),
    )
    assert restored == preimage
    assert components == before


def test_portal_value_expression_reads_actual_package_shape() -> None:
    components = _portal_expression_components()

    summary = snow.portal_configuration_summary(
        components,
        expected_instance_name="dev123",
    )

    assert summary["valid"] is True
    assert summary["path"] == "/employee"
    topic = components["botComponentChanges"][1]["component"]
    assert snow._portal_literal_value(topic) == (
        "https://dev123.service-now.com/employee"
    )


def test_portal_value_expression_update_preserves_representation() -> None:
    components = _portal_expression_components()
    before = copy.deepcopy(components)

    payload, preimage, postimage = snow.build_portal_url_update_payload(
        components,
        "https://dev123.service-now.com/hrportal",
        expected_instance_name="dev123",
    )

    pre_value = snow._portal_value_node(preimage)["value"]
    post_value = snow._portal_value_node(postimage)["value"]
    assert pre_value == {
        "$kind": "ValueExpression",
        "expressionText": (
            '"https://dev123.service-now.com/employee"'
        ),
    }
    assert post_value == {
        "$kind": "ValueExpression",
        "expressionText": (
            '"https://dev123.service-now.com/hrportal"'
        ),
    }
    assert payload["botComponentChanges"][0]["component"] == postimage
    assert components == before


@pytest.mark.parametrize(
    "value",
    [
        {
            "$kind": "ValueExpression",
            "expressionText": (
                'Concatenate("https://dev123.service-now.com", "/sp")'
            ),
        },
        {
            "$kind": "ValueExpression",
            "expressionText": "Global.ServiceNowPortalBaseURI",
        },
        {
            "$kind": "ValueExpression",
            "expressionText": " true ",
        },
        {
            "$kind": "ValueExpression",
            "expressionText": (
                '"https://dev123.service-now.com/sp"'
            ),
            "extra": True,
        },
        {
            "$kind": "UnknownExpression",
            "expressionText": (
                '"https://dev123.service-now.com/sp"'
            ),
        },
        {
            "$kind": "ValueExpression",
            "literalValue": 123,
        },
        {
            "$kind": "ValueExpression",
            "literalValue": "https://dev123.service-now.com/sp",
            "expressionText": (
                '"https://dev123.service-now.com/sp"'
            ),
        },
    ],
)
def test_portal_expression_rejects_computed_or_unknown_shapes(
    value: dict,
) -> None:
    components = _portal_expression_components()
    topic = components["botComponentChanges"][1]["component"]
    snow._portal_value_node(topic)["value"] = value

    with pytest.raises(snow.ServiceNowConnectError):
        snow.portal_configuration_summary(
            components,
            expected_instance_name="dev123",
        )


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("https://other.service-now.com/sp", "confirmed ServiceNow instance"),
        ("http://dev123.service-now.com/sp", "plain HTTPS"),
        ("https://dev123.service-now.com/sp?x=1", "plain HTTPS"),
        ("https://dev123.service-now.com:8443/sp", "plain HTTPS"),
        ("https://dev123.service-now.com/hr portal", "plain HTTPS"),
    ],
)
def test_portal_url_validation_rejects_unsafe_or_inferred_values(
    value: str,
    message: str,
) -> None:
    with pytest.raises(snow.ServiceNowConnectError, match=message):
        snow.normalize_portal_url(
            value,
            expected_instance_name="dev123",
        )


def test_portal_payload_rejects_zero_or_multiple_target_nodes() -> None:
    components = _portal_components()
    setup_topic = components["botComponentChanges"][1]["component"]
    setup_topic["dialog"]["beginDialog"]["actions"] = []
    with pytest.raises(snow.ServiceNowConnectError, match="exactly one Set"):
        snow.build_portal_url_update_payload(
            components,
            "https://dev123.service-now.com/hrportal",
            expected_instance_name="dev123",
        )

    duplicate = copy.deepcopy(components)
    duplicate["botComponentChanges"][1]["component"]["dialog"][
        "beginDialog"
    ]["actions"] = [
        {
            "$kind": "SetVariable",
            "displayName": snow.PORTAL_NODE_DISPLAY_NAME,
            "variable": snow.PORTAL_VARIABLE_NAME,
            "value": {"$kind": "Literal", "literalValue": ""},
        },
        {
            "$kind": "SetVariable",
            "displayName": snow.PORTAL_NODE_DISPLAY_NAME,
            "variable": snow.PORTAL_VARIABLE_NAME,
            "value": {"$kind": "Literal", "literalValue": ""},
        },
    ]
    with pytest.raises(snow.ServiceNowConnectError, match="found 2"):
        snow.build_portal_url_update_payload(
            duplicate,
            "https://dev123.service-now.com/hrportal",
            expected_instance_name="dev123",
        )


@pytest.mark.parametrize(
    "value",
    [
        "https://dev123.service-now.com",
        "https://dev123.service-now.com/",
    ],
)
def test_portal_url_validation_accepts_explicit_root(value: str) -> None:
    assert snow.normalize_portal_url(
        value,
        expected_instance_name="dev123",
    ) == "https://dev123.service-now.com"


def test_portal_summary_never_echoes_url_credentials() -> None:
    components = _portal_components()
    setup_topic = components["botComponentChanges"][1]["component"]
    snow._portal_value_node(setup_topic)["value"]["literalValue"] = (
        "https://user:password@dev123.service-now.com/employee"
    )

    summary = snow.portal_configuration_summary(
        components,
        expected_instance_name="dev123",
    )

    assert summary["valid"] is False
    assert summary["reason"] == "invalid-url"
    assert summary["origin"] == "https://dev123.service-now.com"
    assert "user" not in json.dumps(summary)
    assert "password" not in json.dumps(summary)


def test_portal_payload_rejects_zero_or_multiple_setup_topics() -> None:
    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Setup Configurations topic; found 0",
    ):
        snow.build_portal_url_update_payload(
            _components(),
            "https://dev123.service-now.com/hrportal",
            expected_instance_name="dev123",
        )

    components = _portal_components()
    duplicate = copy.deepcopy(
        components["botComponentChanges"][1]
    )
    duplicate["component"]["id"] = (
        "00000000-0000-4000-8000-000000005557"
    )
    components["botComponentChanges"].append(duplicate)
    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Setup Configurations topic; found 2",
    ):
        snow.build_portal_url_update_payload(
            components,
            "https://dev123.service-now.com/hrportal",
            expected_instance_name="dev123",
        )


def test_topic_state_update_replays_full_dialog_component() -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]

    payload = snow.build_topic_state_update_payload(
        components,
        topic["id"],
        "Inactive",
    )

    assert set(payload) == {"changeToken", "botComponentChanges"}
    assert payload["changeToken"] == "token"
    change = payload["botComponentChanges"][0]
    assert change["$kind"] == "BotComponentUpdate"
    updated = change["component"]
    assert updated["id"] == topic["id"]
    assert updated["version"] == 7
    assert updated["schemaName"] == topic["schemaName"]
    assert updated["dialog"] == topic["dialog"]
    assert updated["state"] == "Inactive"
    assert updated["status"] == "Inactive"
    assert topic["state"] == "Active"
    assert topic["status"] == "Active"


def test_topic_state_update_requires_change_token() -> None:
    components = _components()
    del components["changeToken"]
    topic_id = components["botComponentChanges"][0]["component"]["id"]

    with pytest.raises(snow.ServiceNowConnectError, match="change token"):
        snow.build_topic_state_update_payload(
            components,
            topic_id,
            "Inactive",
        )


def test_topic_state_mutation_requires_confirmation() -> None:
    with pytest.raises(snow.ServiceNowConnectError, match="confirmation"):
        snow.set_topic_state(
            {},
            "00000000-0000-4000-8000-000000005555",
            "Inactive",
            confirmed=False,
        )


def test_enable_all_topics_payload_contains_only_inactive_servicenow_topics() -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"

    payload = snow.build_enable_all_topics_payload(components)

    assert payload["changeToken"] == "token"
    assert len(payload["botComponentChanges"]) == 1
    change = payload["botComponentChanges"][0]
    assert change["$kind"] == "BotComponentUpdate"
    assert change["component"]["id"] == topic["id"]
    assert change["component"]["state"] == "Active"
    assert change["component"]["status"] == "Active"


def test_enable_all_topics_refetches_and_verifies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(
            self,
            _agent_id: str,
            payload: dict,
        ) -> dict:
            update = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][0]["component"] = update
            components["changeToken"] = "token-2"
            return {}

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)

    result = snow.enable_all_servicenow_topics(
        {
            "agent": {
                "id": AGENT_ID,
                "schema_name": snow.HR_SCHEMA_NAME,
                "workspace_slug": AGENT_SLUG,
            },
            "active": {"slug": AGENT_SLUG},
            "environment": {
                "id": ENVIRONMENT_ID,
                "ring": "test",
            },
        },
        confirmed=True,
    )

    assert result["customerChoice"] == "enable-all"
    assert result["before"] == {"total": 1, "active": 0, "inactive": 1}
    assert result["after"] == {"total": 1, "active": 1, "inactive": 0}
    assert result["changedTopics"][0]["id"] == topic["id"]
    assert result["published"] is False


def test_enable_all_topics_requires_confirmation() -> None:
    with pytest.raises(snow.ServiceNowConnectError, match="confirmation"):
        snow.enable_all_servicenow_topics({}, confirmed=False)


def test_topic_activation_requires_current_agent_binding(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"
    update_calls = 0

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, *_args: object, **_kwargs: object) -> dict:
            nonlocal update_calls
            update_calls += 1
            return {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Connect ServiceNow to this agent first",
    ) as raised:
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    assert raised.value.details["requiredPhase"] == "credential"
    assert update_calls == 0


def test_topic_and_portal_changes_preserve_binding_but_invalidate_final_test(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    components = _portal_components()
    state = _seed_current_agent_binding(tmp_path, components)
    old_binding_hash = state["connectionBindingHash"]
    old_draft_hash = state["draftSemanticHash"]
    state["evidence"]["test"] = {
        "kind": "maker-attestation",
        "status": "completed",
        "promptCategory": "list-my-open-hr-cases",
        "result": "pass",
        "failureCategory": None,
        "recordedAt": "2026-10-01T00:01:00Z",
        "binding": {
            "provider": snow.PROVIDER_KEY,
            "profile": snow.PROFILE_KEY,
            "agentSlug": AGENT_SLUG,
            "agentId": AGENT_ID,
            "environmentId": ENVIRONMENT_ID,
            "connectionId": CONNECTION_ID.replace("-", ""),
            "draftSemanticHash": old_draft_hash,
            "connectionBindingHash": old_binding_hash,
        },
    }
    _lifecycle_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")
    changed = copy.deepcopy(components)
    changed["botComponentChanges"][0]["component"]["state"] = "Inactive"
    changed["botComponentChanges"][0]["component"]["status"] = "Inactive"
    portal = snow._portal_topic_component(changed)
    snow._write_portal_value(
        snow._portal_value_node(portal)["value"],
        "https://dev123.service-now.com/new-path",
    )

    loaded = snow._load_lifecycle_state(_context(), changed)

    assert snow._agent_binding_proof_current(loaded, changed) is True
    assert loaded["connectionBindingHash"] == old_binding_hash
    assert loaded["agentBindingIdentitySha256"] == state[
        "agentBindingIdentitySha256"
    ]
    assert loaded["draftSemanticHash"] != old_draft_hash
    assert loaded["evidence"]["test"]["binding"]["draftSemanticHash"] != (
        loaded["draftSemanticHash"]
    )


@pytest.mark.parametrize(
    "change",
    ("agent", "environment", "connection", "reference-resource"),
)
def test_binding_identity_changes_invalidate_agent_binding(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    change: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    components = _components()
    state = _seed_current_agent_binding(tmp_path, components)
    context = _context()
    changed_components = copy.deepcopy(components)
    changed_state = copy.deepcopy(state)
    changed_context = copy.deepcopy(context)
    if change == "agent":
        changed_context["agent"]["id"] = OTHER_AGENT_ID
    elif change == "environment":
        changed_context["environment"]["id"] = (
            "00000000-0000-4000-8000-000000008888"
        )
    elif change == "connection":
        changed_state["evidence"]["credential"]["connectionId"] = (
            "00000000000040008000000000003334"
        )
    else:
        reference = changed_components["connectionReferenceChanges"][0][
            "connectionReference"
        ]
        parameters = json.loads(reference["sharedConnectionParameters"])
        parameters["values"]["token:ResourceUri"]["value"] = (
            "00000000-0000-4000-8000-000000006667"
        )
        reference["sharedConnectionParameters"] = json.dumps(parameters)

    current_hash = snow._agent_binding_identity_hash(
        changed_context,
        changed_state,
        changed_components,
    )

    assert current_hash != state["agentBindingIdentitySha256"]
    if change in {"connection", "reference-resource"}:
        assert (
            snow._agent_binding_proof_current(
                changed_state,
                changed_components,
            )
            is False
        )


def test_enable_all_topics_is_noop_when_all_are_active(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            raise AssertionError(f"Unexpected update: {payload}")

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.chdir(tmp_path)

    result = snow.enable_all_servicenow_topics(
        {
            "agent": {
                "id": AGENT_ID,
                "schema_name": snow.HR_SCHEMA_NAME,
            },
            "environment": {
                "id": ENVIRONMENT_ID,
                "ring": "test",
            },
        },
        confirmed=True,
    )

    assert result["status"] == "already-active"
    assert result["changedTopics"] == []
    assert result["published"] is False


def test_keep_current_topic_choice_records_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            raise AssertionError(f"Unexpected update: {payload}")

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.record_keep_current_topic_choice(_context())

    assert result["customerChoice"] == "keep-current"
    assert result["changedTopics"] == []
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert state["evidence"]["topics"]["customerChoice"] == "keep-current"
    assert state["evidence"]["topics"]["kind"] == "maker-attestation"
    assert state["evidence"]["topics"]["status"] == "recorded"
    assert state["provider"] == snow.PROVIDER_KEY


def test_enable_all_topics_fails_when_refetch_is_still_inactive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            return {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    _seed_current_agent_binding(tmp_path, components)

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="before any topic mutation",
    ):
        snow.enable_all_servicenow_topics(_context(), confirmed=True)


def test_connection_summary_prefers_token_status() -> None:
    result = snow.connection_summary(
        {
            "name": CONNECTION_ID.replace("-", ""),
            "properties": {
                "displayName": "ServiceNow",
                "statuses": [
                    {"target": "connector", "status": "Ready"},
                    {"target": "token", "status": "Connected"},
                ],
                "connectionParametersSet": {
                    "name": "entraIDUserLogin",
                    "values": {
                        "token:InstanceName": {"value": "dev123"},
                        "token:ResourceUri": {"value": APP_CLIENT_ID},
                        "password": {"value": "must-not-be-returned"},
                    },
                },
            },
        }
    )

    assert result["status"] == "Connected"
    assert result["statusTarget"] == "token"
    assert result["parameterValues"]["token:InstanceName"] == "dev123"
    assert result["parameterValues"]["token:ResourceUri"] == APP_CLIENT_ID
    assert "password" not in result["parameterValues"]


def test_load_context_requires_matching_schema_v4_hr_agent(
    tmp_path: Path,
) -> None:
    snapshot = _write_foundation_context(tmp_path)

    result = snow.load_context(tmp_path)

    assert result["agent"]["id"] == AGENT_ID
    assert result["snapshotPath"] == tmp_path / snapshot


def test_load_context_preserves_matching_setup_account(
    tmp_path: Path,
) -> None:
    account = "maker@example.test"
    _write_foundation_context(
        tmp_path,
        canonical_account=account,
        operational_account=account,
    )

    result = snow.load_context(tmp_path)

    assert result["account"] == account


def test_load_context_rejects_conflicting_setup_accounts(
    tmp_path: Path,
) -> None:
    _write_foundation_context(
        tmp_path,
        canonical_account="expected@example.test",
        operational_account="other@example.test",
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="different Microsoft accounts",
    ):
        snow.load_context(tmp_path)


@pytest.mark.parametrize(
    ("config_key", "value"),
    [
        ("environmentId", "00000000-0000-4000-8000-000000008888"),
        ("tenantId", "00000000-0000-4000-8000-000000007777"),
        (
            "powerPlatformApiEndpoint",
            "https://other.environment.api.test.powerplatform.com",
        ),
        ("ring", "prod"),
        ("agentBuilderApiVersion", "2099-01-01"),
    ],
)
def test_load_context_rejects_operational_environment_contradiction(
    tmp_path: Path,
    config_key: str,
    value: str,
) -> None:
    _write_foundation_context(tmp_path)
    config_path = tmp_path / snow.ACTIVE_CONFIG
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.update(
        {
            "environmentId": ENVIRONMENT_ID,
            "tenantId": "00000000-0000-4000-8000-000000009999",
            "powerPlatformApiEndpoint": (
                "https://example.environment.api.test.powerplatform.com"
            ),
            "ring": "test",
            "agentBuilderApiVersion": "2024-10-01",
        }
    )
    config[config_key] = value
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(
        snow.ServiceNowConnectError,
        match=f"different environment {config_key} values",
    ):
        snow.load_context(tmp_path)


def test_agentbuilder_client_uses_setup_account_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    context = {
        "environment": {
            "tenant_id": "00000000-0000-4000-8000-000000009999",
            "ring": "test",
            "power_platform_api_endpoint": (
                "https://example.environment.api.test.powerplatform.com"
            ),
            "api_version": "2024-10-01",
        },
        "account": "maker@example.test",
    }

    def fake_authenticate(*_args, **kwargs):
        observed.update(kwargs)
        return "token"

    monkeypatch.setattr(snow, "authenticate", fake_authenticate)

    client = snow._agentbuilder_client(context)

    assert client is not None
    assert observed["account_hint"] == "maker@example.test"


def _pin_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **kw):
    _write_foundation_context(
        tmp_path,
        canonical_account="setup@example.test",
        operational_account="setup@example.test",
    )
    monkeypatch.chdir(tmp_path)
    return snow.load_context(tmp_path, **kw)


def _seed_sealed_lifecycle(context: dict, **extra: object) -> Path:
    path = snow._lifecycle_state_path(context)
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {"schemaVersion": snow.LIFECYCLE_SCHEMA_VERSION, **extra}
    state[snow.STATE_INTEGRITY_KEY] = snow.state_integrity_digest(state)
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def _fake_signed_in(monkeypatch: pytest.MonkeyPatch, account: str) -> list:
    calls: list[dict[str, object]] = []

    def fake_authenticate(*_args, **kwargs):
        calls.append(kwargs)
        hint = kwargs.get("account_hint")
        if hint and hint.casefold() != account.casefold():
            raise snow.AgentBuilderAccountMismatch(
                "different account", actual_account=account
            )
        return "token", account

    monkeypatch.setattr(snow, "authenticate", fake_authenticate)
    return calls


def test_connect_pins_first_verified_maker_account(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tamper_check_enabled: None,
) -> None:
    context = _pin_context(tmp_path, monkeypatch)
    path = _seed_sealed_lifecycle(context)
    setup_before = {
        name: (tmp_path / name).read_bytes()
        for name in (snow.SETUP_STATE, snow.ACTIVE_CONFIG)
    }
    assert context["account"] == "setup@example.test"
    assert context["accountPin"] is None
    _fake_signed_in(monkeypatch, "Setup@Example.test")

    assert snow._agentbuilder_token(context) == "token"

    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["makerAccount"] == {"username": "Setup@Example.test"}
    assert not snow.state_integrity_mismatch(state)
    for name, content in setup_before.items():
        assert (tmp_path / name).read_bytes() == content


def test_connect_uses_pinned_account_and_stops_on_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context = _pin_context(tmp_path, monkeypatch)
    _seed_sealed_lifecycle(context, makerAccount={"username": "Pin@Example.test"})

    context = snow.load_context(tmp_path)

    assert context["accountPin"] == "Pin@Example.test"
    assert context["account"] == "Pin@Example.test"
    calls = _fake_signed_in(monkeypatch, "pin@example.test")
    assert snow._agentbuilder_token(context) == "token"
    assert calls[0]["account_hint"] == "Pin@Example.test"
    assert calls[0]["require_account_identity"] is True

    _fake_signed_in(monkeypatch, "other@example.test")
    with pytest.raises(snow.ServiceNowConnectError, match="pinned to the Maker"):
        snow._agentbuilder_token(context)


def test_connect_explicit_maker_username_overrides_pin_and_repins(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context = _pin_context(tmp_path, monkeypatch)
    path = _seed_sealed_lifecycle(context, makerAccount={"username": "old@example.test"})

    context = snow.load_context(tmp_path, maker_username="new@example.test")

    assert context["accountPin"] == "old@example.test"
    assert context["account"] == "new@example.test"
    _fake_signed_in(monkeypatch, "new@example.test")
    snow._agentbuilder_token(context)
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["makerAccount"] == {"username": "new@example.test"}


def test_connect_legacy_lifecycle_without_pin_loads_and_pins_on_first_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context = _pin_context(tmp_path, monkeypatch)
    path = _seed_sealed_lifecycle(context)

    assert snow._recorded_maker_account(context) is None
    _fake_signed_in(monkeypatch, "setup@example.test")
    snow._agentbuilder_token(context)

    assert snow._recorded_maker_account(context) == "setup@example.test"
    assert snow._load_json(path)["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION


def test_connect_account_pin_ignores_tampered_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tamper_check_enabled: None,
) -> None:
    context = _pin_context(tmp_path, monkeypatch)
    path = _seed_sealed_lifecycle(context, makerAccount={"username": "pin@example.test"})
    state = json.loads(path.read_text(encoding="utf-8"))
    state["makerAccount"] = {"username": "forged@example.test"}
    path.write_text(json.dumps(state), encoding="utf-8")

    assert snow._recorded_maker_account(context) is None


def test_connect_pins_account_when_lifecycle_state_is_first_written(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context = _pin_context(tmp_path, monkeypatch)
    _fake_signed_in(monkeypatch, "setup@example.test")

    snow._agentbuilder_token(context)
    state = snow._load_lifecycle_state(context)
    snow._write_lifecycle_state(context, state)

    path = snow._lifecycle_state_path(context)
    assert snow._load_json(path)["makerAccount"] == {
        "username": "setup@example.test"
    }
    assert snow._recorded_maker_account(context) == "setup@example.test"


def test_load_context_rejects_incomplete_foundation_step(
    tmp_path: Path,
) -> None:
    test_load_context_requires_matching_schema_v4_hr_agent(tmp_path)
    setup_path = tmp_path / snow.SETUP_STATE
    setup = json.loads(setup_path.read_text(encoding="utf-8"))
    setup["agents"][AGENT_ID]["steps"]["SETUP-03"]["state"] = "blocked"
    setup_path.write_text(json.dumps(setup), encoding="utf-8")

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="not ready for authoring",
    ):
        snow.load_context(tmp_path)


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_publish_is_disabled_before_any_remote_client_or_write(
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    client_calls = 0

    def forbidden_client(_context: dict) -> None:
        nonlocal client_calls
        client_calls += 1
        pytest.fail("Disabled publish must not construct a remote client.")

    monkeypatch.setattr(snow, "_agentbuilder_client", forbidden_client)
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    with snow.product_profile_context(profile):
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="Automatic publishing is disabled",
        ):
            snow.publish(context, confirmed=True)

    assert client_calls == 0


def test_publish_cli_returns_explicit_disabled_error_without_remote_client(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client_calls = 0

    def forbidden_client(_context: dict) -> None:
        nonlocal client_calls
        client_calls += 1
        pytest.fail("Disabled publish CLI must not construct a client.")

    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: _context())
    monkeypatch.setattr(snow, "_agentbuilder_client", forbidden_client)

    assert snow.main(
        [
            "--provider",
            "servicenow-da-hrsd",
            "publish",
            "--yes",
        ]
    ) == 1

    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "error"
    assert "Automatic publishing is disabled" in error["message"]
    assert client_calls == 0


def test_generated_question_families_have_distinct_headers_and_bodies() -> None:
    context = _context()
    instance_question, _choices, manual_instance_question = (
        snow._preflight_instance_question(
            context=context,
            candidates=["dev111"],
            discovery_error=None,
        )
    )
    groups = (
        {
            "id": "hr-prerequisite",
            "label": "HR prerequisite",
        },
        {
            "id": "entra-identity",
            "label": "Entra identity",
        },
        {
            "id": "servicenow-sso",
            "label": "ServiceNow SSO and user mapping",
        },
        {
            "id": "maker-configuration",
            "label": "Maker configuration and validation",
        },
    )
    with snow.product_profile_context("hrsd"):
        questions = {
            "agent-link": snow._agent_link_question(),
            "instance-choice": instance_question,
            "instance-freeform": manual_instance_question,
            **{
                f"availability-{group['id']}": (
                    snow._business_group_availability_question(group)
                )
                for group in groups
            },
        }

    for family, question in questions.items():
        assert question["header"].strip(), family
        assert question["question"].strip(), family
        assert question["header"] != question["question"], family
        assert question["question"].strip().splitlines()[0] != (
            question["header"]
        ), family
        assert "**Phases**" not in question["question"], family
        assert not any(
            glyph in question["question"]
            for glyph in ("✅", "🔄", "⬜", "❌")
        ), family
        options = question.get("options")
        if options:
            assert all(
                option["label"].strip() and len(option["label"]) <= 40
                for option in options
            ), family
        else:
            assert question["allowFreeformInput"] is True, family
        adapted = snow.adapt_question_to_ask_user(question)
        assert adapted["canonicalQuestion"] == question, family
        assert adapted["askUserArguments"]["message"] == (
            question["header"]
        ), family
        field = adapted["askUserArguments"]["requestedSchema"][
            "properties"
        ]["response"]
        assert "description" not in field, family
        assert adapted["askUserArguments"]["requestedSchema"]["required"] == [
            "response"
        ], family
        assert field["title"] == question["header"], family
        assert field["title"] not in {"Selection", "Input"}, family
        if options:
            assert [item["title"] for item in field["oneOf"]] == [
                option["label"] for option in options
            ], family
            assert adapted["knownHostLimitation"], family
        else:
            assert "oneOf" not in field, family
            assert adapted["knownHostLimitation"] is None, family


def test_ask_user_adapter_preserves_selection_values_and_freeform() -> None:
    selection = {
        "topic": "Agent choice",
        "header": "Choose agent",
        "question": "Which prepared agent should be used?",
        "options": [
            {
                "label": "Employee Self-Service (HR)",
                "selectionKey": "prepared:hr",
            },
            {
                "label": "Use another agent",
                "selectionKey": "another-agent",
            },
        ],
        "allowFreeformInput": False,
    }
    original = copy.deepcopy(selection)
    adapted = snow.adapt_question_to_ask_user(selection)
    field = adapted["askUserArguments"]["requestedSchema"]["properties"][
        "response"
    ]
    assert selection == original
    assert adapted["askUserArguments"]["message"] == "Choose agent"
    assert field == {
        "type": "string",
        "title": "Choose agent",
        "oneOf": [
            {
                "const": "prepared:hr",
                "title": "Employee Self-Service (HR)",
            },
            {
                "const": "another-agent",
                "title": "Use another agent",
            },
        ],
    }
    assert adapted["canonicalAllowFreeformInput"] is False
    assert "no freeform-control field" in adapted["knownHostLimitation"]

    freeform = {
        "topic": "ServiceNow instance",
        "header": "ServiceNow instance URL",
        "question": "Enter the public ServiceNow HTTPS root URL.",
        "allowFreeformInput": True,
    }
    adapted = snow.adapt_question_to_ask_user(freeform)
    assert adapted["askUserArguments"] == {
        "message": "ServiceNow instance URL",
        "requestedSchema": {
            "properties": {
                "response": {
                    "type": "string",
                    "title": "ServiceNow instance URL",
                }
            },
            "required": ["response"],
        },
    }
    assert adapted["knownHostLimitation"] is None


def test_adapt_question_cli_reads_canonical_json_from_stdin(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    question = snow._native_question(
        topic="Admin availability",
        header="HR prerequisite",
        question="Is your ServiceNow administrator available to complete this step?",
        option_labels=[
            "Yes, the ServiceNow admin is available now",
            "No, I need to bring the ServiceNow admin in",
        ],
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(question)))
    monkeypatch.setattr(
        snow,
        "load_context",
        lambda **_kwargs: pytest.fail(
            "adapt-question must not load lifecycle context"
        ),
    )

    assert snow.main(["adapt-question"]) == 0

    result = json.loads(capsys.readouterr().out)
    assert result["schemaVersion"] == "servicenow.ask-user-arguments.v1"
    assert result["canonicalQuestion"] == question
    assert result["askUserArguments"]["message"] == "HR prerequisite"
    field = result["askUserArguments"]["requestedSchema"]["properties"][
        "response"
    ]
    assert field["title"] == "HR prerequisite"
    assert "description" not in field
    assert [item["title"] for item in field["oneOf"]] == [
        option["label"] for option in question["options"]
    ]


@pytest.mark.parametrize("legacy_status", ("pending", "done"))
def test_schema_v7_retires_legacy_publish_without_resetting_test(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    legacy_status: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, state = _seed_complete_dev_state(
        tmp_path,
        profile="hrsd",
        legacy_publish_status=legacy_status,
    )
    _to_legacy_attested_shape(state)
    state["schemaVersion"] = 6
    state["acceptedContractRevision"] = 8
    path = snow._lifecycle_state_path(context)
    path.write_text(json.dumps(state), encoding="utf-8")
    test_before = copy.deepcopy(state["evidence"]["test"])

    with snow.product_profile_context("hrsd"):
        migrated = snow._load_lifecycle_state(context)

    assert migrated["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert "publish" not in migrated["phases"]
    assert migrated["retiredPhases"]["publish"]["status"] == legacy_status
    assert migrated["evidence"]["publish"]["status"] == "completed"
    assert migrated["evidence"]["test"] == test_before
    assert migrated["migration"]["schemaV7"][
        "retiredAutomaticPublishPhase"
    ] is True
    assert migrated["migration"]["schemaV8"][
        "retiredEntraCheckpointIds"
    ] == []
    assert migrated["migration"]["schemaV10"][
        "bindingEvidenceMigrated"
    ] is True
    assert migrated["migration"]["schemaV12"][
        "currentCheckpointId"
    ] == "SN-DA-HRSD-ENTRA-SETUP-001"


def test_schema_v8_retires_graph_gates_without_fabricating_completion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["schemaVersion"] = 7
    state["phases"] = {
        "entra-registration": {
            "status": "in-progress",
            "checkpointResults": {
                "SN-DA-HRSD-ENTRA-APP-001": "Passed",
                "SN-DA-HRSD-ENTRA-CLAIMS-001": "Manual",
                "SN-DA-HRSD-ENTRA-SCOPE-001": "Passed",
                "SN-DA-HRSD-ENTRA-PREAUTH-001": "Passed",
                "SN-DA-HRSD-ENTRA-PERMISSIONS-001": "NotConfigured",
                "SN-DA-HRSD-ENTRA-CONSENT-001": "Failed",
            },
            "checkpointAcknowledgements": {
                "SN-DA-HRSD-ENTRA-APP-001": {
                    "status": "Passed",
                    "source": "legacy",
                },
                "SN-DA-HRSD-ENTRA-PERMISSIONS-001": {
                    "status": "NotConfigured",
                },
                "SN-DA-HRSD-ENTRA-CONSENT-001": {
                    "status": "Failed",
                },
            },
        }
    }
    path = snow._lifecycle_state_path(context)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    emitted: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: emitted.append(copy.deepcopy(event)),
    )

    migrated = snow._load_lifecycle_state(context)
    snow._write_lifecycle_state(context, migrated)

    phase = migrated["phases"]["entra-registration"]
    assert phase["status"] == "pending"
    assert phase["checkpointResults"] == {
        "SN-DA-HRSD-ENTRA-SETUP-001": "NotConfigured"
    }
    assert phase["checkpointAcknowledgements"] == {}
    retired = migrated["retiredCheckpointResults"]["entra-registration"]
    assert retired["SN-DA-HRSD-ENTRA-PERMISSIONS-001"]["status"] == (
        "NotConfigured"
    )
    assert retired["SN-DA-HRSD-ENTRA-CONSENT-001"]["status"] == "Failed"
    assert retired["SN-DA-HRSD-ENTRA-CONSENT-001"][
        "acknowledgement"
    ] == {"status": "Failed"}
    for checkpoint_id in (
        "SN-DA-HRSD-ENTRA-APP-001",
        "SN-DA-HRSD-ENTRA-CLAIMS-001",
        "SN-DA-HRSD-ENTRA-SCOPE-001",
        "SN-DA-HRSD-ENTRA-PREAUTH-001",
    ):
        assert checkpoint_id in retired
    assert retired["SN-DA-HRSD-ENTRA-APP-001"][
        "acknowledgement"
    ] == {
        "status": "Passed",
        "source": "legacy",
    }
    assert migrated["migration"]["schemaV8"][
        "retiredEntraCheckpointIds"
    ] == [
        "SN-DA-HRSD-ENTRA-CONSENT-001",
        "SN-DA-HRSD-ENTRA-PERMISSIONS-001",
    ]
    assert migrated["migration"]["schemaV12"][
        "retiredLegacyCheckpointIds"
    ] == [
        "SN-DA-HRSD-ENTRA-APP-001",
        "SN-DA-HRSD-ENTRA-CLAIMS-001",
        "SN-DA-HRSD-ENTRA-PREAUTH-001",
        "SN-DA-HRSD-ENTRA-SCOPE-001",
    ]
    assert emitted == []


def test_schema_v9_migrates_strict_binding_identity_and_final_test(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, state = _seed_complete_dev_state(tmp_path, profile="hrsd")
    _to_legacy_attested_shape(state)
    state["schemaVersion"] = 9
    state["evidence"]["agentConnection"]["binding"] = {
        "provider": state["provider"],
        "profile": state["profile"],
        "agentSlug": state["agentSlug"],
        "agentId": state["agentId"],
        "environmentId": state["environmentId"],
        "draftSemanticHash": state["draftSemanticHash"],
    }
    state.pop("agentBindingIdentitySha256", None)
    path = snow._lifecycle_state_path(context)
    path.write_text(json.dumps(state), encoding="utf-8")

    with snow.product_profile_context("hrsd"):
        migrated = snow._load_lifecycle_state(context)

    assert migrated["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert migrated["migration"]["schemaV10"]["bindingEvidenceMigrated"] is True
    assert migrated["migration"]["schemaV10"]["testEvidenceMigrated"] is True
    assert "agent-connection" not in migrated["phases"]
    assert migrated["retiredPhases"]["agent-connection"]["status"] == "done"
    assert migrated["phases"]["credential"]["status"] == "done"
    assert migrated["evidence"]["agentConnection"]["kind"] == "binding-proof"
    assert migrated["evidence"]["agentConnection"]["verificationSource"] == (
        "migrated-maker-attestation"
    )
    assert migrated["evidence"]["agentConnection"]["binding"][
        "bindingIdentitySha256"
    ] == migrated["agentBindingIdentitySha256"]
    assert migrated["evidence"]["test"]["binding"][
        "connectionBindingHash"
    ] == migrated["connectionBindingHash"]


def test_schema_v12_pending_binding_resets_merged_phase_and_keeps_retired(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, state = _seed_complete_dev_state(tmp_path, profile="hrsd")
    _to_legacy_attested_shape(state)
    state["schemaVersion"] = 12
    state["phases"]["agent-connection"]["status"] = "pending"
    state["phases"]["agent-connection"]["checkpointResults"] = {}
    state["evidence"]["agentConnection"]["makerAttested"] = False
    path = snow._lifecycle_state_path(context)
    path.write_text(json.dumps(state), encoding="utf-8")

    with snow.product_profile_context("hrsd"):
        migrated = snow._load_lifecycle_state(context)

    assert migrated["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert "agent-connection" not in migrated["phases"]
    assert migrated["retiredPhases"]["agent-connection"]["status"] == "pending"
    assert migrated["phases"]["credential"]["status"] == "pending"
    assert "agentConnection" not in migrated["evidence"]
    assert "agentConnectionSchemaV12" in migrated["retiredEvidence"]
    assert "agentBindingIdentitySha256" not in migrated
    assert "connectionBindingHash" not in migrated


def test_schema_v9_untrusted_binding_resets_later_phases_without_remote_change(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, state = _seed_complete_dev_state(tmp_path, profile="itsm")
    _to_legacy_attested_shape(state)
    state["schemaVersion"] = 9
    state["evidence"]["credential"].pop("resourceUri")
    state["phases"]["agent-connection-and-test"] = {
        "status": "done",
        "checkpointResults": {"legacy": "Manual"},
    }
    with snow.product_profile_context("itsm"):
        path = snow._lifecycle_state_path(context)
        path.write_text(json.dumps(state), encoding="utf-8")
        migrated = snow._load_lifecycle_state(context)

    assert migrated["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    migration = migrated["migration"]["schemaV10"]
    assert migration["bindingEvidenceMigrated"] is False
    assert migration["testEvidenceMigrated"] is False
    assert migration["retiredCombinedPhase"] is True
    assert migration["completionInferred"] is False
    assert "agentConnection" not in migrated["evidence"]
    assert "test" not in migrated["evidence"]
    assert "agentConnectionSchemaV9" in migrated["retiredEvidence"]
    assert "testSchemaV9" in migrated["retiredEvidence"]
    assert migrated["retiredPhases"]["agent-connection-and-test"][
        "status"
    ] == "done"
    assert "agent-connection" not in migrated["phases"]
    assert "agent-connection" in migrated["retiredPhases"]
    for phase_id in ("topics", "portal-url", "test"):
        assert migrated["phases"][phase_id]["status"] == "pending"
    assert migrated["componentHash"] == state["componentHash"]


def test_reconcile_legacy_publish_receipt_requires_stable_double_read(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    component_hash = snow._component_hash(components)
    last_published_at = "2026-09-30T20:22:44.5041453Z"
    _seed_passing_test(
        tmp_path,
        components,
        publish={
            "requestedAt": "2026-09-30T20:22:44.806391Z",
            "completedAt": "2026-09-30T20:22:54.575668Z",
            "status": "confirmation-required",
            "componentHash": "a" * 64,
            "response": {"validationPending": None},
        },
    )

    class FakeAgentBuilder:
        def get_agent(self, _agent_id: str) -> dict:
            return {"lastPublishedAt": last_published_at}

        def fetch_components(self, _agent_id: str) -> dict:
            return components

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    inspected = snow.inspect_publish_state(_context())
    reconciled = snow.reconcile_publish_receipt(
        _context(),
        expected_component_hash=inspected["componentHash"],
        expected_last_published_at=inspected["serverLastPublishedAt"],
        confirmed=True,
    )

    assert inspected["reconciliationEligible"] is True
    assert reconciled["status"] == "confirmation-required"
    assert reconciled["publishedComponentHash"] == component_hash
    assert reconciled["componentHash"] == component_hash
    assert reconciled["verifiedBy"] == "maker-attested-current-revision"
    assert reconciled["recordedAt"] == reconciled["reconciledAt"]
    assert reconciled["completedAt"] == "2026-09-30T20:22:54.575668Z"
    assert reconciled["legacyReceipt"]["componentHash"] == "a" * 64

    test_record = snow.record_test_attestation(
        _context(),
        prompt_category="list-my-open-hr-cases",
        result="pass",
        failure_category=None,
    )
    assert test_record["binding"]["draftSemanticHash"] == (
        reconciled["publishedSemanticHash"]
    )
    assert test_record["binding"]["connectionBindingHash"] == (
        reconciled["connectionBindingHash"]
    )
    acknowledgement = _phase_contract("test")[
        "manualAcknowledgementEvidence"
    ]
    assert test_record["status"] in acknowledgement[
        "acceptedRecordStatuses"
    ]
    assert test_record["kind"] == acknowledgement["requiredEvidenceKind"]
    assert test_record["result"] == acknowledgement["requiredValues"]["result"]


def test_reconcile_legacy_publish_receipt_uses_server_time_when_completion_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    component_hash = snow._component_hash(components)
    last_published_at = "2026-09-30T20:22:44.5041453Z"
    _seed_passing_test(
        tmp_path,
        components,
        publish={
            "requestedAt": "2026-09-30T20:22:44.806391Z",
            "status": "needs_remediation",
            "componentHash": "a" * 64,
        },
    )

    class FakeAgentBuilder:
        def get_agent(self, _agent_id: str) -> dict:
            return {"lastPublishedAt": last_published_at}

        def fetch_components(self, _agent_id: str) -> dict:
            return components

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    reconciled = snow.reconcile_publish_receipt(
        _context(),
        expected_component_hash=component_hash,
        expected_last_published_at=last_published_at,
        confirmed=True,
    )

    assert reconciled["completedAt"] == last_published_at
    assert reconciled["recordedAt"]


def test_reconcile_publish_receipt_rejects_revision_drift(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    state_path = _lifecycle_path(tmp_path)
    _seed_passing_test(
        tmp_path,
        components,
        publish={
            "requestedAt": "2026-09-30T20:22:44.806391Z",
            "status": "confirmation-required",
            "componentHash": "a" * 64,
        },
    )

    class FakeAgentBuilder:
        def get_agent(self, _agent_id: str) -> dict:
            return {"lastPublishedAt": "2026-09-30T20:22:44.5041453Z"}

        def fetch_components(self, _agent_id: str) -> dict:
            changed = copy.deepcopy(components)
            changed["changeToken"] = "changed-after-confirmation"
            return changed

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="component revision changed",
    ):
        snow.reconcile_publish_receipt(
            _context(),
            expected_component_hash=snow._component_hash(components),
            expected_last_published_at="2026-09-30T20:22:44.5041453Z",
            confirmed=True,
        )

    unchanged = json.loads(state_path.read_text(encoding="utf-8"))
    assert unchanged["evidence"]["publish"]["componentHash"] == "a" * 64


def test_inspect_preserves_progress_and_reports_completed_steps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_path = (
        tmp_path
        / ".local"
        / "connect"
        / "servicenow"
        / "agents"
        / AGENT_ID
        / "state.json"
    )
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "agentConnection": {
                    "connectionId": CONNECTION_ID.replace("-", ""),
                    "makerAttested": True,
                },
                "parameterSharing": {"status": "not-exposed"},
                "publish": {"completedAt": "2026-09-24T00:00:00Z"},
                "test": {"result": "pass"},
                "steps": {
                    "topics": "done",
                    "agentConnection": "done",
                    "parameterSharing": "done",
                    "publish": "done",
                    "test": "done",
                },
            }
        ),
        encoding="utf-8",
    )

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return _components(CONNECTION_ID)

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [
                {
                    "name": CONNECTION_ID.replace("-", ""),
                    "properties": {
                        "displayName": "maker@example.com",
                        "statuses": [
                            {"target": "token", "status": "Connected"}
                        ],
                        "connectionParametersSet": {
                            "name": "entraIDUserLogin",
                        },
                    },
                }
            ]

    context = _context()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    result = snow.inspect(context)

    assert "connector" not in result["connectivity"]
    assert result["connectivity"]["connections"][0]["connectionId"] == (
        CONNECTION_ID.replace("-", "")
    )
    assert result["connectivity"]["userConnectionBinding"]["mode"] == (
        "maker-ui"
    )
    assert result["progress"]["topics"]["status"] == "done"
    assert result["progress"]["credential"]["status"] == "pending"
    assert "must be verified" in result["progress"]["credential"]["message"]
    assert "agentConnection" not in result["progress"]
    assert result["progress"]["legacyPublish"]["status"] == "historical"
    assert "parameterSharing" not in result["progress"]
    assert result["progress"]["test"]["status"] == "pending"
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert state["evidence"]["agentConnection"]["reconfirmRequired"] is True
    assert state["evidence"]["parameterSharing"]["reconfirmRequired"] is True
    assert state["evidence"]["test"]["reconfirmRequired"] is True


def test_inspect_reopens_topics_after_later_deactivation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_path = (
        tmp_path
        / ".local"
        / "connect"
        / "servicenow"
        / "agents"
        / AGENT_ID
        / "state.json"
    )
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "topicEnablement": {"customerChoice": "enable-all"},
                "steps": {"topics": "done"},
            }
        ),
        encoding="utf-8",
    )
    components = _components(CONNECTION_ID)
    components["botComponentChanges"][0]["component"]["state"] = "Inactive"
    components["botComponentChanges"][0]["component"]["status"] = "Inactive"

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return []

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    result = snow.inspect(
        {
            "agent": {
                "id": AGENT_ID,
                "schema_name": snow.HR_SCHEMA_NAME,
            },
            "environment": {
                "id": ENVIRONMENT_ID,
                "tenant_id": TENANT_ID,
                "ring": "test",
            },
        }
    )

    assert "connector" not in result["connectivity"]
    assert result["connectivity"]["connections"] == []
    assert result["progress"]["topics"]["status"] == "pending"


def test_inspect_preserves_explicit_keep_current_topic_choice(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    state_path = (
        tmp_path
        / ".local"
        / "connect"
        / "servicenow"
        / "agents"
        / AGENT_ID
        / "state.json"
    )
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "topicEnablement": {"customerChoice": "keep-current"},
                "steps": {"topics": "done"},
            }
        ),
        encoding="utf-8",
    )
    components = _components(CONNECTION_ID)
    components["botComponentChanges"][0]["component"]["state"] = "Inactive"
    components["botComponentChanges"][0]["component"]["status"] = "Inactive"

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return []

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    result = snow.inspect(
        {
            "agent": {
                "id": AGENT_ID,
                "schema_name": snow.HR_SCHEMA_NAME,
            },
            "environment": {
                "id": ENVIRONMENT_ID,
                "tenant_id": TENANT_ID,
                "ring": "test",
            },
        }
    )

    assert "connector" not in result["connectivity"]
    assert result["connectivity"]["connections"] == []
    assert result["progress"]["topics"]["status"] == "pending"


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_inspect_live_uses_components_and_connection_list_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    components = (
        _components(CONNECTION_ID)
        if profile == "hrsd"
        else _itsm_components()
    )
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = tmp_path
    calls: list[tuple[str, str, dict]] = []

    class FakeResponse:
        ok = True
        status_code = 200
        headers: dict[str, str] = {}

        def __init__(self, body: dict) -> None:
            self.body = body

        def json(self) -> dict:
            return copy.deepcopy(self.body)

    class RecordingSession:
        def mount(self, _prefix: str, _adapter: object) -> None:
            return None

        def request(
            self,
            method: str,
            url: str,
            **kwargs,
        ) -> FakeResponse:
            calls.append((method, url, copy.deepcopy(kwargs)))
            if url.endswith(
                f"/copilotstudio/minimalBots/api/"
                f"{context['agent']['id']}/components"
            ):
                assert method == "POST"
                return FakeResponse(components)
            if url.endswith(
                "/connectivity/connectors/shared_service-now/connections"
            ):
                assert method == "GET"
                return FakeResponse(
                    {
                        "value": [
                            _connection_record(
                                connection_id=CONNECTION_ID,
                            )
                        ]
                    }
                )
            if url.endswith(
                "/connectivity/connectors/shared_service-now"
            ):
                raise AssertionError(
                    "inspect must not read connector definition"
                )
            raise AssertionError(f"Unexpected request: {method} {url}")

    session = RecordingSession()
    host = "https://example.environment.api.test.powerplatform.com"
    agent_client = snow.AgentBuilderClient(
        host,
        "token",
        ring="test",
        tenant_id=TENANT_ID,
        session=session,
    )
    connectivity_client = snow.ConnectivityClient(
        host,
        ENVIRONMENT_ID,
        "token",
        ring="test",
        session=session,
    )
    state = {
        "evidence": {},
        "phases": {},
        "componentHash": "component-hash",
        "draftSemanticHash": "draft-hash",
        "connectionBindingHash": "binding-hash",
    }
    persisted: list[dict] = []
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: agent_client,
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: connectivity_client,
    )
    monkeypatch.setattr(
        snow,
        "_state_for_components",
        lambda _context, _components_value: state,
    )
    monkeypatch.setattr(
        snow,
        "_write_lifecycle_state",
        lambda _context, value: persisted.append(copy.deepcopy(value)),
    )

    with snow.product_profile_context(profile):
        result = snow.inspect(context)

    component_calls = [
        call for call in calls if call[1].endswith("/components")
    ]
    connection_list_calls = [
        call
        for call in calls
        if call[1].endswith(
            "/connectivity/connectors/shared_service-now/connections"
        )
    ]
    connector_definition_calls = [
        call
        for call in calls
        if call[1].endswith(
            "/connectivity/connectors/shared_service-now"
        )
    ]
    assert len(component_calls) == 1
    assert component_calls[0][0] == "POST"
    assert component_calls[0][2]["params"] == {
        "api-version": "2022-03-01-preview"
    }
    assert component_calls[0][2]["json"] == {}
    assert len(connection_list_calls) == 1
    assert connection_list_calls[0][0] == "GET"
    assert connection_list_calls[0][2]["params"] == {
        "api-version": snow.CONNECTIVITY_API_VERSION,
        "$filter": f"environment eq '{ENVIRONMENT_ID}'",
    }
    assert connector_definition_calls == []
    assert len(calls) == 2
    assert "connector" not in result["connectivity"]
    assert result["connectivity"]["connections"][0]["connectionId"] == (
        CONNECTION_ID.replace("-", "")
    )
    assert result["connectivity"]["userConnectionBinding"]["mode"] == (
        "maker-ui"
    )
    assert result["progress"]["credential"]["status"] == "pending"
    assert "must be verified" in result["progress"]["credential"]["message"]
    assert persisted[-1]["evidence"]["lastInspection"] == result
    assert "connector" not in persisted[-1]["evidence"]["lastInspection"][
        "connectivity"
    ]


def test_inspect_connection_read_failure_stops_without_partial_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return _components(CONNECTION_ID)

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            raise snow.ServiceNowConnectError("connection inventory failed")

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    monkeypatch.setattr(
        snow,
        "_write_lifecycle_state",
        lambda _context, _state: pytest.fail(
            "failed inspection must not persist a partial result"
        ),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="connection inventory failed",
    ):
        snow.inspect(_context())


def test_inspect_offline_does_not_create_remote_clients(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    snapshot = tmp_path / "components.json"
    snapshot.write_text(
        json.dumps(_components(CONNECTION_ID)),
        encoding="utf-8",
    )
    context = _context_at(tmp_path)
    context["snapshotPath"] = snapshot
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: pytest.fail("offline inspect used AgentBuilder"),
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: pytest.fail("offline inspect used Connectivity"),
    )

    result = snow.inspect(context, offline=True)

    assert result["mode"] == "offline"
    assert "connectivity" not in result
    assert "progress" not in result


def test_parameter_sharing_has_no_active_cli_surface() -> None:
    help_text = snow.build_parser().format_help()
    phase_help = snow.build_parser()._subparsers._group_actions[0].choices[
        "record-admin-phase"
    ].format_help()

    assert "record-parameter-sharing" not in help_text
    assert not hasattr(snow, "record_parameter_sharing")
    assert "--claim" not in phase_help
    assert "--user-field" not in phase_help


def test_connectivity_scopes_are_read_only() -> None:
    scopes = snow.connectivity_scopes("test")

    assert (
        "https://api.test.powerplatform.com/Connectivity.Connections.Read"
        in scopes
    )
    assert not any(scope.endswith(".Write") for scope in scopes)


def test_set_portal_url_commits_with_fresh_readback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(copy.deepcopy(payload))
            updated = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][1]["component"] = copy.deepcopy(
                updated
            )
            components["botComponentChanges"][1]["component"]["version"] += 1
            components["changeToken"] = "token-2"
            return {"changeToken": "token-2"}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com/hrportal",
        confirmed=True,
    )

    assert result["status"] == "committed"
    assert result["readbackVerified"] is True
    assert len(updates) == 1
    assert snow._portal_literal_value(
        components["botComponentChanges"][1]["component"]
    ) == "https://dev123.service-now.com/hrportal"
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = state["transactions"]["portal"][result["operationId"]]
    assert transaction["status"] == "committed"


def test_set_portal_url_commits_value_expression_without_shape_change(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_expression_components()

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updated = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][1]["component"] = copy.deepcopy(
                updated
            )
            components["botComponentChanges"][1]["component"]["version"] += 1
            components["changeToken"] = "token-2"
            return {"changeToken": "token-2"}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com/hrportal",
        confirmed=True,
    )

    node = snow._portal_value_node(
        components["botComponentChanges"][1]["component"]
    )
    assert result["status"] == "committed"
    assert node["value"] == {
        "$kind": "ValueExpression",
        "expressionText": (
            '"https://dev123.service-now.com/hrportal"'
        ),
    }


def test_set_portal_url_skips_update_when_already_configured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()
    snow._portal_value_node(
        components["botComponentChanges"][1]["component"]
    )["value"]["literalValue"] = "https://dev123.service-now.com"

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, _payload: dict) -> dict:
            raise AssertionError("already configured value must not be updated")

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com",
        confirmed=True,
    )

    assert result["status"] == "already-configured"
    assert result["readbackVerified"] is True
    saved = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    receipt = saved["evidence"]["portalConfirmation"]
    assert receipt["kind"] == "maker-confirmed-portal-url"
    assert receipt["status"] == "confirmed"
    assert receipt["source"] == "already-configured"
    assert receipt["portalUrl"] == "https://dev123.service-now.com"
    assert receipt["binding"]["provider"] == "servicenow-da-hrsd"
    assert receipt["binding"]["agentId"] == AGENT_ID
    assert result["confirmation"] == receipt


def test_set_portal_url_skips_literal_value_expression_when_already_configured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_literal_value_expression_components(
        "https://dev123.service-now.com/hrportal"
    )

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, _payload: dict) -> dict:
            raise AssertionError("already configured value must not be updated")

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com/hrportal",
        confirmed=True,
    )

    assert result["status"] == "already-configured"
    assert result["readbackVerified"] is True
    assert snow._portal_value_node(
        components["botComponentChanges"][1]["component"]
    )["value"] == {
        "$kind": "ValueExpression",
        "literalValue": "https://dev123.service-now.com/hrportal",
    }


def test_portal_confirmation_rejects_wrong_binding_or_changed_value(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, _payload: dict) -> dict:
            raise AssertionError("same-value confirmation must not update")

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com/employee",
        confirmed=True,
    )
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    topic = snow._portal_topic_component(components)

    assert snow.portal_confirmation_url(
        state,
        topic=topic,
        current_portal_url="https://dev123.service-now.com/employee",
        expected_instance_name="dev123",
    ) == "https://dev123.service-now.com/employee"

    wrong_binding = copy.deepcopy(state)
    wrong_binding["environmentId"] = str(uuid.uuid4())
    assert snow.portal_confirmation_url(
        wrong_binding,
        topic=topic,
        current_portal_url="https://dev123.service-now.com/employee",
        expected_instance_name="dev123",
    ) is None
    assert snow.portal_confirmation_url(
        state,
        topic=topic,
        current_portal_url="https://dev123.service-now.com/other",
        expected_instance_name="dev123",
    ) is None


def test_set_portal_url_reports_failed_unchanged_for_unsupported_update(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, _payload: dict) -> dict:
            raise PermissionError("unsupported")

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="did not apply the Portal BaseURI change",
    ) as raised:
        snow.set_portal_url(
            _context(),
            "https://dev123.service-now.com/hrportal",
            confirmed=True,
        )

    transaction = raised.value.details["transaction"]
    assert transaction["status"] == "failed-unchanged"
    assert transaction["rollbackVerified"] is True


def test_set_portal_url_can_verify_and_roll_back(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()
    original = snow._portal_literal_value(
        components["botComponentChanges"][1]["component"]
    )
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(copy.deepcopy(payload))
            updated = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][1]["component"] = copy.deepcopy(
                updated
            )
            components["botComponentChanges"][1]["component"]["version"] += 1
            components["changeToken"] = f"token-{len(updates) + 1}"
            return {"changeToken": components["changeToken"]}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com/hrportal",
        confirmed=True,
        rollback_after_verify=True,
    )

    assert result["status"] == "verified-and-rolled-back"
    assert result["rollbackVerified"] is True
    assert len(updates) == 2
    assert snow._portal_literal_value(
        components["botComponentChanges"][1]["component"]
    ) == original


def test_set_portal_expression_can_verify_and_roll_back(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_expression_components()
    original_value = copy.deepcopy(
        snow._portal_value_node(
            components["botComponentChanges"][1]["component"]
        )["value"]
    )
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(copy.deepcopy(payload))
            updated = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][1]["component"] = copy.deepcopy(
                updated
            )
            components["botComponentChanges"][1]["component"]["version"] += 1
            components["changeToken"] = f"token-{len(updates) + 1}"
            return {"changeToken": components["changeToken"]}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.set_portal_url(
        _context(),
        "https://dev123.service-now.com/hrportal",
        confirmed=True,
        rollback_after_verify=True,
    )

    final_value = snow._portal_value_node(
        components["botComponentChanges"][1]["component"]
    )["value"]
    assert result["status"] == "verified-and-rolled-back"
    assert result["rollbackVerified"] is True
    assert len(updates) == 2
    assert final_value == original_value


def test_set_portal_url_reports_rollback_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()
    update_count = 0

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            nonlocal update_count
            update_count += 1
            if update_count == 2:
                raise PermissionError("rollback rejected")
            updated = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][1]["component"] = copy.deepcopy(
                updated
            )
            components["botComponentChanges"][1]["component"]["version"] += 1
            components["changeToken"] = "token-2"
            return {"changeToken": "token-2"}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Rollback did not restore",
    ) as raised:
        snow.set_portal_url(
            _context(),
            "https://dev123.service-now.com/hrportal",
            confirmed=True,
            rollback_after_verify=True,
        )

    transaction = raised.value.details["transaction"]
    assert transaction["status"] == "rollback-incomplete"
    assert transaction["rollbackVerified"] is False
    assert transaction["rollbackError"] == "PermissionError"


def test_set_portal_url_preserves_concurrent_authored_edit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updated = copy.deepcopy(
                payload["botComponentChanges"][0]["component"]
            )
            updated["externalConcurrentEdit"] = "must-survive"
            components["botComponentChanges"][1]["component"] = updated
            components["changeToken"] = "token-2"
            return {"changeToken": "token-2"}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="changed unexpectedly",
    ):
        snow.set_portal_url(
            _context(),
            "https://dev123.service-now.com/hrportal",
            confirmed=True,
            rollback_after_verify=True,
        )

    assert (
        components["botComponentChanges"][1]["component"][
            "externalConcurrentEdit"
        ]
        == "must-survive"
    )
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = next(iter(state["transactions"]["portal"].values()))
    assert transaction["status"] == "conflict"


def test_set_portal_url_reports_unverifiable_readback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _portal_components()
    fetch_count = 0

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            nonlocal fetch_count
            fetch_count += 1
            if fetch_count > 1:
                raise RuntimeError("readback unavailable")
            return copy.deepcopy(components)

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updated = payload["botComponentChanges"][0]["component"]
            components["botComponentChanges"][1]["component"] = copy.deepcopy(
                updated
            )
            return {}

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path, include_binding=True)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="readback failed",
    ) as raised:
        snow.set_portal_url(
            _context(),
            "https://dev123.service-now.com/hrportal",
            confirmed=True,
        )

    transaction = raised.value.details["transaction"]
    assert transaction["status"] == "reconciliation-required"
    assert transaction["reconciliationError"] == "RuntimeError"
    assert transaction["mutationMayHaveOccurred"] is True


def test_inspect_portal_url_offline_reports_sanitized_configuration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    components = _portal_components()
    _write_foundation_context(tmp_path, components=components)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert snow.main(["inspect-portal-url", "--offline"]) == 0
    result = json.loads(capsys.readouterr().out)

    assert result["status"] == "configured"
    assert result["mode"] == "offline"
    assert result["portal"]["origin"] == "https://dev123.service-now.com"
    assert result["portal"]["path"] == "/employee"
    assert result["input"] is None


def test_inspect_portal_url_requires_expected_maker_value(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    components = _portal_components()
    _write_foundation_context(tmp_path, components=components)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "inspect-portal-url",
            "--offline",
            "--expected-portal-url",
            "https://dev123.service-now.com/employee/",
        ]
    ) == 0
    matching = json.loads(capsys.readouterr().out)
    assert matching["status"] == "configured"
    assert matching["expectedPortalUrlMatch"] is True

    assert snow.main(
        [
            "inspect-portal-url",
            "--offline",
            "--expected-portal-url",
            "https://dev123.service-now.com/different-portal",
        ]
    ) == 0
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["status"] == "input-required"
    assert mismatch["expectedPortalUrlMatch"] is False
    assert mismatch["portal"]["path"] == "/employee"
    assert "exact administrator-confirmed" in mismatch["input"]["description"]


def test_inspect_portal_url_requires_explicit_root_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    components = _portal_components()
    snow._portal_value_node(
        components["botComponentChanges"][1]["component"]
    )["value"]["literalValue"] = "https://dev123.service-now.com"
    _write_foundation_context(tmp_path, components=components)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert snow.main(["inspect-portal-url", "--offline"]) == 0
    unconfirmed = json.loads(capsys.readouterr().out)
    assert unconfirmed["status"] == "input-required"
    assert unconfirmed["expectedPortalUrlMatch"] is None
    assert "Explicit administrator confirmation" in (
        unconfirmed["input"]["description"]
    )

    assert snow.main(
        [
            "inspect-portal-url",
            "--offline",
            "--expected-portal-url",
            "https://dev123.service-now.com",
        ]
    ) == 0
    confirmed = json.loads(capsys.readouterr().out)
    assert confirmed["status"] == "configured"
    assert confirmed["expectedPortalUrlMatch"] is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("dev123", "dev123"),
        ("https://dev123.service-now.com", "dev123"),
        ("https://DEV123.service-now.com/", "dev123"),
    ],
)
def test_normalize_instance_name(value: str, expected: str) -> None:
    assert snow.normalize_instance_name(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://dev123.service-now.com",
        "https://dev123.service-now.com/path",
        "https://example.com",
        "dev123.example.com",
    ],
)
def test_normalize_instance_name_rejects_unsafe_values(value: str) -> None:
    with pytest.raises(snow.ServiceNowConnectError):
        snow.normalize_instance_name(value)


@pytest.mark.parametrize(
    ("ring", "power_automate", "power_apps", "copilot_studio"),
    [
        (
            "prod",
            "https://make.powerautomate.com",
            "https://make.powerapps.com",
            "https://copilotstudio.microsoft.com",
        ),
        (
            "preprod",
            "https://make.preprod.powerautomate.com",
            "https://make.preprod.powerapps.com",
            "https://copilotstudio.preprod.microsoft.com",
        ),
        (
            "test",
            "https://make.test.powerautomate.com",
            "https://make.test.powerapps.com",
            "https://copilotstudio.test.microsoft.com",
        ),
    ],
)
def test_maker_portal_links_are_ring_aware_and_identity_scoped(
    ring: str,
    power_automate: str,
    power_apps: str,
    copilot_studio: str,
) -> None:
    context = _context()
    context["environment"]["ring"] = ring

    links = snow.maker_portal_links(
        context,
        instance_name="dev123",
    )

    assert links["serviceNowInstance"] == {
        "label": "Open this ServiceNow instance",
        "url": "https://dev123.service-now.com/",
    }
    assert links["hrCorePlugin"] == {
        "label": "Open HR Service Delivery Core",
        "url": (
            "https://dev123.service-now.com/now/app-manager/home/plugin/"
            "id/com.sn_hr_core/details"
        ),
    }
    assert links["entra"]["url"] == "https://entra.microsoft.com/"
    assert links["powerAutomateConnections"]["url"] == (
        f"{power_automate}/environments/{ENVIRONMENT_ID}/connections"
    )
    assert links["powerApps"]["url"] == f"{power_apps}/"
    assert links["copilotStudioAgent"]["url"] == (
        f"{copilot_studio}/environments/{ENVIRONMENT_ID}/copilots/"
        f"{AGENT_ID}/details?agentBackend=cosmos"
    )
    template = "[Open Power Apps]({POWER_APPS_URL})"
    rendered = template.replace(
        "{POWER_APPS_URL}",
        links["powerApps"]["url"],
    )
    assert rendered == f"[Open Power Apps]({power_apps}/)"
    assert rendered.replace("https://", "").find("//") == -1


def test_maker_portal_links_reject_unknown_ring() -> None:
    context = _context()
    context["environment"]["ring"] = "unknown"

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Unsupported Power Platform ring",
    ):
        snow.maker_portal_links(context)


def test_plugin_requirements_are_scope_and_auth_dynamic() -> None:
    hrsd = snow.required_servicenow_prerequisites("hrsd")
    itsm = snow.required_servicenow_prerequisites("itsm")

    assert [item["id"] for item in hrsd] == ["hr-core"]
    assert itsm == []
    assert hrsd[0]["aliases"] == ["com.sn_hr_core", "sn_hr_core"]
    with pytest.raises(snow.ServiceNowConnectError):
        snow.required_servicenow_prerequisites("hrsd", "oauth2ServiceNow")


@pytest.mark.parametrize(
    ("profile", "agent_id", "agent_slug"),
    (
        ("hrsd", AGENT_ID, "employee-self-service-hr"),
        ("itsm", OTHER_AGENT_ID, "employee-self-service-it"),
    ),
)
def test_preflight_limitations_describe_admin_confirmed_entra_without_graph(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent_id: str,
    agent_slug: str,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return []

    profile_root = tmp_path / profile
    profile_root.mkdir()
    monkeypatch.chdir(profile_root)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
    )

    with snow.product_profile_context(profile):
        discovery = snow.inspect_admin_setup(context)

    limitations = discovery["limitations"]
    entra_limitation = limitations[1]
    assert entra_limitation == (
        "Entra application setup is confirmed through one target-bound "
        "administrator handoff. The Maker does not run a Microsoft Graph "
        "API recheck."
    )
    assert "Graph checkpoints" not in entra_limitation
    assert "verified by" not in entra_limitation


def test_preflight_requires_maker_confirmation_for_single_candidate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [
                {
                    "name": CONNECTION_ID.replace("-", ""),
                    "properties": {
                        "displayName": "Existing ServiceNow",
                        "statuses": [
                            {"target": "token", "status": "Connected"}
                        ],
                        "connectionParametersSet": {
                            "name": snow.AUTH_MODE,
                            "values": {
                                "token:InstanceName": {"value": "dev123"},
                                "token:ResourceUri": {
                                    "value": APP_CLIENT_ID
                                },
                            },
                        },
                    },
                }
            ]

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    discovery = snow.inspect_admin_setup(_context())
    assert discovery["instanceName"] is None
    assert discovery["instanceInputRequired"] is True
    assert discovery["instanceSelectionRequired"] is True
    assert discovery["instanceCandidates"] == [
        "https://dev123.service-now.com"
    ]
    assert discovery["instanceQuestion"]["options"] == [
        {"label": "Yes"},
        {"label": "No"},
    ]
    assert discovery["instanceQuestion"]["header"] == (
        "Should Employee Self-Service HR use the ServiceNow instance "
        "dev123?"
    )
    candidate_body = discovery["instanceQuestion"]["question"]
    assert "We found **dev123** in your existing connections." in (
        candidate_body
    )
    assert ENVIRONMENT_ID not in candidate_body
    assert "**Problem**" not in candidate_body
    assert "**Category**" not in candidate_body
    assert "**Check again and resume**" not in candidate_body
    manual = discovery["manualInstanceQuestion"]
    assert manual["allowFreeformInput"] is True
    assert manual["header"] == (
        "Which ServiceNow instance should Employee Self-Service HR use?"
    )
    assert ENVIRONMENT_ID not in manual["question"]
    assert "`https://<your-instance>.service-now.com`" in manual["question"]
    assert "ask your ServiceNow administrator" in manual["question"]
    assert "/sp" in manual["question"]
    assert "credentials" in manual["question"]
    assert discovery["instanceChoices"]["Yes"] == (
        "https://dev123.service-now.com"
    )
    assert discovery["instanceChoices"]["No"] == "manual"
    recorded = snow.record_preflight_instance(
        _context(),
        instance_url=discovery["instanceChoices"]["Yes"],
    )
    refreshed = snow.inspect_admin_setup(_context())
    _record_test_identity_mapping(tmp_path)
    _complete_entra_admin(_context(), client_id=APP_CLIENT_ID)
    with_client_id = snow.inspect_admin_setup(_context())

    assert discovery["connectionCandidates"][0]["status"] == "Connected"
    assert "fingerprint" not in discovery
    assert "fingerprint" not in refreshed
    assert "fingerprint" not in with_client_id
    assert refreshed["instanceName"] == "dev123"
    assert refreshed["instanceInputRequired"] is False
    assert discovery["credentialResolution"]["healthyExactCount"] == 0
    assert with_client_id["credentialResolution"]["healthyExactCount"] == 1
    assert with_client_id["credentialResolution"]["unhealthyExactCount"] == 0
    assert refreshed["links"]["serviceNowInstance"]["url"] == (
        "https://dev123.service-now.com/"
    )
    assert discovery["links"]["powerAutomateConnections"]["url"].startswith(
        "https://make.test.powerautomate.com/"
    )
    assert with_client_id["entraClientId"] == APP_CLIENT_ID
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert "scenario" not in state["adminSetup"]["preflight"]
    assert "reuseDecision" not in state["adminSetup"]["preflight"]
    assert state["adminSetup"]["phaseHandoffs"]["preflight"] == {
        "status": "completed",
        "evidence": {
            "kind": "maker-confirmed-target",
            "instanceName": "dev123",
            "recordedAt": recorded["recordedAt"],
        },
    }


def test_preflight_requests_only_missing_instance_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return []

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    discovery = snow.inspect_admin_setup(_context())
    recorded = snow.record_preflight_instance(
        _context(),
        instance_url="https://dev123.service-now.com",
    )
    refreshed = snow.inspect_admin_setup(_context())

    assert discovery["instanceInputRequired"] is True
    assert discovery["instanceQuestion"] == (
        discovery["manualInstanceQuestion"]
    )
    manual_body = discovery["instanceQuestion"]["question"]
    assert discovery["instanceQuestion"]["header"] == (
        "Which ServiceNow instance should Employee Self-Service HR use?"
    )
    assert ENVIRONMENT_ID not in manual_body
    assert "`https://<your-instance>.service-now.com`" in manual_body
    assert "public HTTPS URL, not credentials" in manual_body
    assert "portal path" in manual_body
    assert "ask your ServiceNow administrator" in manual_body
    assert recorded["instanceName"] == "dev123"
    assert refreshed["instanceInputRequired"] is False
    assert "scenario" not in recorded
    assert "--scenario" not in snow.build_parser().format_help()


@pytest.mark.parametrize(
    ("profile", "slug", "display_name"),
    (
        ("hrsd", "employee-self-service-hr", "Employee Self-Service (HR)"),
        ("itsm", "employee-self-service-it", "Employee Self-Service (IT)"),
    ),
)
def test_preflight_multiple_candidates_are_independent_normal_choices(
    profile: str,
    slug: str,
    display_name: str,
) -> None:
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=slug,
    )
    with snow.product_profile_context(profile):
        question, choices, manual = snow._preflight_instance_question(
            context=context,
            candidates=["dev111", "dev222"],
            discovery_error=None,
        )

    assert question["header"] == (
        f"Should {display_name.replace('(', '').replace(')', '')} use the "
        "ServiceNow instance dev111?"
    )
    assert [option["label"] for option in question["options"]] == [
        "Yes",
        "No",
    ]
    assert not any(
        option.get("recommended") for option in question["options"]
    )
    assert choices == {
        "Yes": "https://dev111.service-now.com",
        "No": "next",
    }
    assert slug not in question["question"]
    assert "**Problem**" not in question["question"]
    assert "`https://<your-instance>.service-now.com`" in manual["question"]
    assert manual["allowFreeformInput"] is True
    assert "options" not in manual
    with snow.product_profile_context(profile):
        follow_ups = snow._instance_follow_up_questions(
            candidates=["dev111", "dev222"],
            discovery_error=None,
        )
    assert len(follow_ups) == 1
    assert follow_ups[0]["question"]["header"] == (
        f"Should {display_name.replace('(', '').replace(')', '')} use the "
        "ServiceNow instance dev222?"
    )
    assert [o["label"] for o in follow_ups[0]["question"]["options"]] == [
        "Yes",
        "No",
    ]
    assert follow_ups[0]["choiceValues"] == {
        "Yes": "https://dev222.service-now.com",
        "No": "manual",
    }


def test_preflight_keeps_confirmed_instance_when_new_connection_appears(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [
                _connection_record(
                    instance_name="other-instance",
                    connection_id=CONNECTION_ID,
                )
            ]

    monkeypatch.chdir(tmp_path)
    snow.record_preflight_instance(
        _context(),
        instance_url="https://confirmed-instance.service-now.com",
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    discovery = snow.inspect_admin_setup(_context())

    assert discovery["instanceName"] == "confirmed-instance"
    assert discovery["instanceInputRequired"] is False
    assert discovery["instanceSelectionRequired"] is False
    assert discovery["instanceCandidates"] == [
        "https://other-instance.service-now.com"
    ]
    saved = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert saved["adminSetup"]["preflight"]["instanceName"] == (
        "confirmed-instance"
    )
    assert saved["adminSetup"]["phaseHandoffs"]["preflight"]["status"] == (
        "completed"
    )


def test_resolve_credential_automatically_records_unique_healthy_exact(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    record = _connection_record(display_name="Existing ServiceNow")

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [record]

        def get_connection(self, connection_id: str) -> dict:
            assert connection_id == CONNECTION_ID.replace("-", "")
            return record

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {
                "fetch_components": lambda self, _agent_id: _components(
                    CONNECTION_ID
                )
            },
        )(),
    )

    result = snow.resolve_credential_completion(_context())

    assert result["status"] == "selected"
    assert result["selection"] == {"label": "Existing ServiceNow"}
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert state["evidence"]["credential"]["connectionId"] == (
        CONNECTION_ID.replace("-", "")
    )
    assert state["adminSetup"]["phaseHandoffs"]["credential"]["status"] == (
        "completed"
    )


@pytest.mark.parametrize(
    ("scenario", "blocking_issue", "message_part"),
    (
        ("not-selected", "agent-not-bound", "don't use it yet"),
        ("other-connection", "agent-bound-elsewhere", "different ServiceNow"),
        ("other-instance", "agent-binding-mismatch", "instance name"),
    ),
)
def test_credential_completion_blocks_without_saved_agent_binding(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    scenario: str,
    blocking_issue: str,
    message_part: str,
) -> None:
    record = _connection_record(display_name="Existing ServiceNow")
    components = _components(CONNECTION_ID)
    reference_change = components["connectionReferenceChanges"][0]
    reference = reference_change["connectionReference"]
    if scenario == "not-selected":
        reference["connectionId"] = None
    elif scenario == "other-connection":
        reference["connectionId"] = "00000000-0000-4000-8000-000000009999"
    elif scenario == "other-instance":
        parameters = json.loads(reference["sharedConnectionParameters"])
        parameters["values"]["token:InstanceName"]["value"] = "other"
        reference["sharedConnectionParameters"] = json.dumps(parameters)

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [record]

        def get_connection(self, connection_id: str) -> dict:
            return record

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )

    with pytest.raises(snow.ServiceNowConnectError) as caught:
        snow.resolve_credential_completion(_context())

    assert message_part in str(caught.value)
    assert caught.value.details["blockingIssue"] == blocking_issue
    assert caught.value.details["requiredPhase"] == "credential"
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert "credential" not in state["evidence"]
    assert "agentConnection" not in state["evidence"]
    assert state["phases"].get("credential", {}).get("status") != "done"


def test_credential_completion_records_both_proofs_together(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    record = _connection_record(display_name="Existing ServiceNow")

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [record]

        def get_connection(self, connection_id: str) -> dict:
            return record

    components = _components(CONNECTION_ID)
    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )

    snow.resolve_credential_completion(_context())

    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    proof = state["evidence"]["agentConnection"]
    assert proof["kind"] == "binding-proof"
    assert proof["verificationSource"] == "saved-draft-connection-reference"
    assert state["agentBindingIdentitySha256"] == proof["binding"][
        "bindingIdentitySha256"
    ]
    assert state["connectionBindingHash"]
    assert snow._agent_binding_proof_current(state, components) is True


def test_resolve_credential_requires_bounded_choice_for_multiple_exact(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    first_id = "00000000-0000-4000-8000-000000003331"
    second_id = "00000000-0000-4000-8000-000000003332"
    records = [
        _connection_record(first_id, display_name="ServiceNow A"),
        _connection_record(second_id, display_name="ServiceNow B"),
    ]

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return records

        def get_connection(self, connection_id: str) -> dict:
            return next(
                record
                for record in records
                if record["name"] == connection_id
            )

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {
                "fetch_components": lambda self, _agent_id: _components(
                    second_id
                )
            },
        )(),
    )

    choice = snow.resolve_credential_completion(_context())

    assert choice["status"] == "choice-required"
    assert [candidate["label"] for candidate in choice["candidates"]] == [
        "ServiceNow A (Connected, option 1)",
        "ServiceNow B (Connected, option 2)",
    ]
    first_card = choice["question"]
    assert first_card["header"] == (
        "Use the ServiceNow connection ServiceNow A (Connected, option 1)?"
    )
    assert [option["label"] for option in first_card["options"]] == [
        "Yes",
        "No",
    ]
    assert choice["questionSelectionKey"] == (
        choice["candidates"][0]["selectionKey"]
    )
    assert len(choice["followUpQuestions"]) == 1
    follow_up = choice["followUpQuestions"][0]
    assert follow_up["selectionKey"] == choice["candidates"][1]["selectionKey"]
    assert follow_up["question"]["header"] == (
        "Use the ServiceNow connection ServiceNow B (Connected, option 2)?"
    )
    assert [o["label"] for o in follow_up["question"]["options"]] == [
        "Yes",
        "No",
    ]
    serialized = json.dumps(choice)
    assert first_id not in serialized
    assert first_id.replace("-", "") not in serialized
    assert second_id not in serialized
    pending_state = json.loads(
        _lifecycle_path(tmp_path).read_text(encoding="utf-8")
    )
    assert "credential" not in pending_state["evidence"]

    selected = snow.resolve_credential_completion(
        _context(),
        selection_key=choice["candidates"][1]["selectionKey"],
    )

    assert selected["status"] == "selected"
    assert selected["selection"] == {"label": "ServiceNow B"}
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert state["evidence"]["credential"]["connectionId"] == (
        second_id.replace("-", "")
    )


@pytest.mark.parametrize(
    "record",
    [
        _connection_record(status="Disconnected"),
        _connection_record(auth_mode="oauth2"),
        _connection_record(instance_name="dev456"),
        _connection_record(
            resource_uri="00000000-0000-4000-8000-000000009999"
        ),
    ],
)
def test_resolve_credential_rejects_nonhealthy_or_nonexact_candidates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record: dict,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [record]

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    result = snow.resolve_credential_completion(_context())

    assert result["status"] == "not-ready"
    assert "Copilot Studio" in result["remediation"]
    assert result["connectionsSeen"] == 1
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert "credential" not in state["evidence"]


@pytest.mark.parametrize(
    ("record", "differences", "phrase"),
    [
        (
            _connection_record(
                resource_uri="00000000-0000-4000-8000-000000009999"
            ),
            ["resourceUri"],
            "its Resource URI isn't the one listed below",
        ),
        (
            _connection_record(instance_name="dev456"),
            ["instance"],
            "its Instance Name isn't the one listed below",
        ),
        (
            _connection_record(auth_mode="oauth2"),
            ["signIn"],
            "its sign-in type isn't Microsoft Entra ID User Login",
        ),
        (
            _connection_record(status="Disconnected"),
            None,
            "doesn't show Connected",
        ),
    ],
)
def test_resolve_credential_names_the_field_that_did_not_match(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    record: dict,
    differences: list[str] | None,
    phrase: str,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [record]

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow, "_connectivity_client", lambda _context: FakeConnectivity()
    )

    result = snow.resolve_credential_completion(_context())

    assert result["status"] == "not-ready"
    assert phrase in result["remediation"]
    assert "card" not in result["remediation"]
    assert "**Instance name:** `dev123`" in result["remediation"]
    assert "**Resource URI:** `00000000-0000-4000-8000-000000006666`" in (
        result["remediation"]
    )
    if differences is not None:
        assert result["closestDifferences"] == differences
        assert "We can see 1 ServiceNow connection" in result["remediation"]
        assert ("Entra administrator" in result["remediation"]) == (
            "resourceUri" in differences
        )


def test_agent_can_switch_to_another_agents_app_and_share_its_connection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    placeholder_app = "00000000-0000-4000-8000-000000007777"
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=placeholder_app,
        claim_name="payrollid",
        user_field=None,
        confirmed=True,
    )
    snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="u_payroll_id",
        confirmed=True,
    )
    old = snow._load_lifecycle_state(context)
    assert old["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
        "status"
    ] == "completed"

    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="payrollid",
        user_field=None,
        confirmed=True,
    )
    switched = snow._load_lifecycle_state(context)
    handoffs = switched["adminSetup"]["phaseHandoffs"]
    assert handoffs["entra-registration"]["evidence"]["clientId"] == (
        APP_CLIENT_ID
    )
    assert handoffs["entra-registration"]["evidence"][
        "selectedClaimName"
    ] == "payrollid"
    assert handoffs["servicenow-oidc"] == {"status": "pending"}
    assert handoffs["credential"] == {"status": "pending"}

    snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="u_payroll_id",
        confirmed=True,
    )
    shared = _connection_record(display_name="Shared ServiceNow")

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [shared]

        def get_connection(self, connection_id: str) -> dict:
            return shared

    monkeypatch.setattr(
        snow, "_connectivity_client", lambda _context: FakeConnectivity()
    )
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {
                "fetch_components": lambda self, _agent_id: _components(
                    CONNECTION_ID
                )
            },
        )(),
    )

    result = snow.resolve_credential_completion(context)

    assert result["status"] == "selected"
    final = snow._load_lifecycle_state(context)
    assert final["adminSetup"]["phaseHandoffs"]["credential"]["status"] == (
        "completed"
    )


def test_resolve_credential_says_when_no_connection_exists(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return []

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow, "_connectivity_client", lambda _context: FakeConnectivity()
    )

    result = snow.resolve_credential_completion(_context())

    assert result["connectionsSeen"] == 0
    assert "can't see any ServiceNow connection" in result["remediation"]


def test_resolve_credential_read_failure_is_explicit_nonzero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            raise snow.ServiceNowConnectError(
                "Connection inventory is unavailable."
            )

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(snow, "load_context", lambda: _context())
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["connect_servicenow_da.py", "resolve-credential"],
    )

    assert snow.main() == 1
    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "error"
    assert error["message"] == "Connection inventory is unavailable."
    recovery = error["details"]["recoveryHandoff"]
    _assert_recovery_handoff(recovery)
    assert recovery["category"] == "Read or network error"
    assert recovery["owner"] == "ESS Maker / Agent Developer"


def test_resolve_credential_rejects_stale_selection_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    record = _connection_record()

    class FakeConnectivity:
        def list_connections(self) -> list[dict]:
            return [record]

    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="no longer an exact healthy candidate",
    ):
        snow.resolve_credential_completion(
            _context(),
            selection_key="connection-stale",
        )

    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    assert "credential" not in state["evidence"]


def test_phase_local_reuse_does_not_require_global_preflight_choice(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)

    record = snow.record_admin_phase(
        _context(),
        phase="plugin-prerequisites",
        status="reused",
    )

    assert record["status"] == "reused"
    assert "record-reuse-decision" not in snow.build_parser().format_help()


def test_shared_reuse_partial_hr_to_it_requires_one_maker_acceptance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    before = target_path.read_bytes()
    connection_reads = 0

    class FakeConnectivity:
        def get_connection(self, connection_id: str) -> dict:
            nonlocal connection_reads
            connection_reads += 1
            assert uuid.UUID(connection_id).hex == CONNECTION_ID.replace("-", "")
            return _connection_record()

    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

        assert target_path.read_bytes() == before
        assert connection_reads == 0
        assert handoff["decision"] == "question-required"
        assert [item["id"] for item in handoff["candidate"]["items"]] == [
            "entra-registration",
            "servicenow-oidc",
        ]
        assert handoff["question"]["options"] == [
            {"label": "Yes"},
            {"label": "No"},
        ]
        assert handoff["question"]["header"] == (
            "Reuse the shared setup from your existing HR agent?"
        )
        assert handoff["reuseDecisionChoices"] == [
            {"label": "Yes", "decision": "accept"},
            {"label": "No", "decision": "decline"},
        ]
        body = handoff["question"]["question"]
        for technical in ("Current target:", "Environment:", "Realm:", "Agent:"):
            assert technical not in body
        assert ENVIRONMENT_ID not in body
        assert "employee-self-service-hr" not in body
        assert "Entra administrator-confirmed application" in body
        assert "Current target-bound ServiceNow user-field mapping" in body
        assert "Physical ServiceNow" not in body
        assert "fresh read of that exact connection" not in body
        assert "each readiness check still runs" in body

        result = snow.apply_shared_configuration_reuse(
            context,
            source_key=handoff["candidate"]["sourceKey"],
            decision="accept",
        )
        entra_handoff = snow.identity_direct_handoff(
            context,
            stage="entra",
        )
        oidc_handoff = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )
        resumed_entra = snow.identity_direct_handoff(
            context,
            stage="entra",
        )


    assert connection_reads == 0
    assert result["reusedItems"] == [
        "entra-registration",
        "servicenow-oidc",
    ]
    state = json.loads(target_path.read_text(encoding="utf-8"))
    assert state["sharedConfigurationReuse"]["decision"] == "accepted"
    assert state["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "status"
    ] == "reused"
    assert state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
        "status"
    ] == "reused"
    assert state["adminSetup"]["phaseHandoffs"]["credential"] == {
        "status": "pending"
    }
    assert "credential" not in state["evidence"]
    assert state["evidence"]["identityMapping"]["binding"]["agentId"] == (
        OTHER_AGENT_ID
    )
    assert "topics" not in state["evidence"]
    assert "test" not in state["evidence"]
    assert "publish" not in state["evidence"]
    assert all(
        phase["status"] == "pending"
        for phase in state["phases"].values()
    )
    for completed_handoff in (
        entra_handoff,
        oidc_handoff,
        resumed_entra,
    ):
        assert completed_handoff["decision"] == "no-action"
        assert completed_handoff["questions"] == []
        assert completed_handoff["ordinaryReply"] is None


def test_shared_reuse_supports_partial_it_to_hr_without_oidc_or_credential(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        include_oidc=False,
        include_credential=False,
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        instance_name="dev123",
    )

    with snow.product_profile_context("hrsd"):
        handoff = snow.shared_reuse_handoff(context)
        result = snow.apply_shared_configuration_reuse(
            context,
            source_key=handoff["candidate"]["sourceKey"],
            decision="accept",
        )
        entra_handoff = snow.identity_direct_handoff(
            context,
            stage="entra",
        )
        oidc_handoff = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )

    assert handoff["decision"] == "question-required"
    assert [item["id"] for item in handoff["candidate"]["items"]] == [
        "entra-registration",
    ]
    assert result["reusedItems"] == ["entra-registration"]
    assert entra_handoff["decision"] == "no-action"
    assert entra_handoff["questions"] == []
    assert oidc_handoff["decision"] == "availability-required"
    assert oidc_handoff["availability"]["question"] is not None
    assert oidc_handoff["stage"] == "servicenow"
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "status"
    ] == "reused"
    assert saved["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] == {
        "status": "pending"
    }


def test_shared_reuse_full_it_to_hr_skips_both_admin_handoffs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        instance_name="dev123",
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: pytest.fail(
            "Shared Identity reuse and admin handoff routing must stay local."
        ),
    )

    with snow.product_profile_context("hrsd"):
        offer = snow.shared_reuse_handoff(context)
        accepted = snow.apply_shared_configuration_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
        entra = snow.identity_direct_handoff(context, stage="entra")
        oidc = snow.identity_direct_handoff(context, stage="servicenow")
        resumed = snow.shared_reuse_handoff(context)

    assert accepted["reusedItems"] == [
        "entra-registration",
        "servicenow-oidc",
    ]
    assert resumed["decision"] == "already-recorded"
    assert entra["decision"] == "no-action"
    assert entra["questions"] == []
    assert oidc["decision"] == "no-action"
    assert oidc["questions"] == []
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["phases"]["entra-registration"]["status"] == "pending"
    assert saved["phases"]["servicenow-oidc"]["status"] == "pending"
    assert saved["phases"]["entra-registration"]["checkpointResults"] == {}
    assert saved["phases"]["servicenow-oidc"]["checkpointResults"] == {}


def test_accepted_shared_reuse_rejects_changed_source_without_target_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    with snow.product_profile_context("itsm"):
        offer = snow.shared_reuse_handoff(context)
        snow.apply_shared_configuration_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    source["updatedAt"] = "2026-10-30T00:00:00Z"
    source_path.write_text(json.dumps(source), encoding="utf-8")
    target_before = target_path.read_bytes()

    with snow.product_profile_context("itsm"):
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="source changed after it was accepted",
        ):
            snow.identity_direct_handoff(context, stage="entra")

    assert target_path.read_bytes() == target_before


def test_accepted_shared_reuse_repairs_legacy_oidc_handoff_hash(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    with snow.product_profile_context("itsm"):
        offer = snow.shared_reuse_handoff(context)
        snow.apply_shared_configuration_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    target = json.loads(target_path.read_text(encoding="utf-8"))
    source_hash = source["evidence"]["identityClaimCandidates"][
        "candidateSetSha256"
    ]
    target_hash = target["evidence"]["identityClaimCandidates"][
        "candidateSetSha256"
    ]
    assert source_hash != target_hash
    target["adminSetup"]["phaseHandoffs"]["servicenow-oidc"]["evidence"][
        "candidateSetSha256"
    ] = source_hash
    target_path.write_text(json.dumps(target), encoding="utf-8")

    with snow.product_profile_context("itsm"):
        handoff = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )

    assert handoff["decision"] == "no-action"
    assert handoff["questions"] == []
    assert handoff["remoteMutationCount"] == 0
    with snow.product_profile_context("itsm"):
        repaired = snow._load_lifecycle_state(context)
    oidc_evidence = repaired["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]["evidence"]
    assert oidc_evidence["candidateSetSha256"] == target_hash
    assert oidc_evidence["mappingRelationshipSha256"] == repaired[
        "evidence"
    ]["identityMapping"]["relationshipSha256"]


def test_legacy_reuse_repair_is_atomic_when_required_evidence_is_invalid(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    with snow.product_profile_context("itsm"):
        offer = snow.shared_reuse_handoff(context)
        snow.apply_shared_configuration_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    target = json.loads(target_path.read_text(encoding="utf-8"))
    oidc_evidence = target["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]["evidence"]
    oidc_evidence["candidateSetSha256"] = source["evidence"][
        "identityClaimCandidates"
    ]["candidateSetSha256"]
    oidc_evidence["kind"] = "unstructured-confirmation"
    target_path.write_text(json.dumps(target), encoding="utf-8")
    state = json.loads(target_path.read_text(encoding="utf-8"))
    original_evidence = copy.deepcopy(
        state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"]["evidence"]
    )
    target_before = target_path.read_bytes()

    with snow.product_profile_context("itsm"):
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="incomplete or inconsistent",
        ):
            snow._identity_admin_handoff_is_ready(
                context,
                state,
                phase="servicenow-oidc",
            )

    assert target_path.read_bytes() == target_before
    assert state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
        "evidence"
    ] == original_evidence


def test_shared_reuse_can_apply_oidc_only_against_current_target_entra(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    state = json.loads(target_path.read_text(encoding="utf-8"))
    binding = {
        "tenantId": TENANT_ID,
        "environmentId": ENVIRONMENT_ID,
        "instanceName": "dev123",
        "applicationClientId": APP_CLIENT_ID,
        "provider": "servicenow-da-itsm",
        "profile": "itsm",
        "agentSlug": "employee-self-service-it",
        "agentId": OTHER_AGENT_ID,
    }
    candidates = ["employee_id"]
    state["adminSetup"]["phaseHandoffs"]["entra-registration"] = {
        "status": "completed",
        "evidence": {
            "kind": "structured-admin-attestation",
            "recordedAt": "2026-10-01T00:00:00Z",
            "currentSource": "administrator-confirmed",
            "entraAdministratorConfirmed": True,
            "applicationRegistrationConfirmed": True,
            "clientId": APP_CLIENT_ID,
            "tokenClaimCandidates": candidates,
            "selectedClaimName": "employee_id",
            "tokenClaimEmissionConfirmed": True,
            "userImpersonationScopeConfirmed": True,
            "connectorPreauthorizationConfirmed": True,
            "mappingWorkbookSha256": "entra-workbook-hash",
        },
    }
    state["evidence"]["identityClaimCandidates"] = {
        "kind": "administrator-confirmed-claim-candidates",
        "status": "entra-confirmed",
        "currentSource": "local-handoff",
        "applicationClientId": APP_CLIENT_ID,
        "candidates": candidates,
        "entraAdministratorConfirmed": True,
        "tokenClaimEmissionConfirmed": True,
        "binding": binding,
        "importedWorkbookSha256": "entra-workbook-hash",
        "importedFileFormat": "xlsx",
        "sheetProtected": True,
        "candidateSetSha256": snow._identity_candidate_set_hash(
            application_client_id=APP_CLIENT_ID,
            candidates=candidates,
            binding=binding,
        ),
    }
    state["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "evidence"
    ].update(
        {
            "tokenClaimCandidates": candidates,
            "tokenClaimEmissionConfirmed": True,
            "candidateSetSha256": state["evidence"][
                "identityClaimCandidates"
            ]["candidateSetSha256"],
            "binding": binding,
        }
    )
    target_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: pytest.fail(
            "Shared Identity reuse must not call Connectivity."
        ),
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)
        assert [item["id"] for item in handoff["candidate"]["items"]] == [
            "servicenow-oidc"
        ]
        result = snow.apply_shared_configuration_reuse(
            context,
            source_key=handoff["candidate"]["sourceKey"],
            decision="accept",
        )
        entra_handoff = snow.identity_direct_handoff(
            context,
            stage="entra",
        )
        oidc_handoff = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )

    assert result["reusedItems"] == ["servicenow-oidc"]
    assert entra_handoff["decision"] == "no-action"
    assert entra_handoff["questions"] == []
    assert oidc_handoff["decision"] == "no-action"
    assert oidc_handoff["questions"] == []
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "status"
    ] == "completed"
    assert saved["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
        "status"
    ] == "reused"
    assert saved["evidence"]["identityClaimCandidates"][
        "candidateSetSha256"
    ] == state["evidence"]["identityClaimCandidates"]["candidateSetSha256"]
    assert saved["evidence"]["identityMapping"]["binding"]["agentId"] == (
        OTHER_AGENT_ID
    )
    assert "credential" not in saved["evidence"]


def test_shared_reuse_does_not_offer_before_target_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: pytest.fail(
            "Preparing the local reuse offer must not call an API."
        ),
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    assert handoff == {
        "schemaVersion": "servicenow.shared-reuse-handoff.v1",
        "decision": "none",
        "candidates": [],
    }


def test_resume_offers_shared_reuse_before_entra_availability(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, _source_path, target_path = _prepare_shared_reuse_resume(
        tmp_path
    )
    before = target_path.read_bytes()

    with snow.product_profile_context("itsm"):
        first = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )

    assert first["status"] == "shared-identity-reuse-required"
    assert first["provider"] == snow.ITSM_PROFILE.provider_key
    assert first["agentSlug"] == "employee-self-service-it"
    assert first["transport"]["businessGroupAvailability"]["question"] is None
    reuse = first["preActionHandoff"]
    assert reuse["decision"] == "question-required"
    assert reuse["candidate"]["sourceProfile"] == "hrsd"
    assert reuse["candidate"]["sourceAgentSlug"] == (
        "employee-self-service-hr"
    )
    assert [item["id"] for item in reuse["candidate"]["items"]] == [
        "entra-registration",
        "servicenow-oidc",
    ]
    assert target_path.read_bytes() == before

    with snow.product_profile_context("itsm"):
        accepted = snow.apply_shared_configuration_reuse(
            context,
            source_key=reuse["candidate"]["sourceKey"],
            decision="accept",
        )
        after_accept = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )

    assert accepted["reusedItems"] == [
        "entra-registration",
        "servicenow-oidc",
    ]
    assert after_accept.get("status") != (
        "business-group-availability-required"
    )
    assert after_accept["transport"]["businessGroupAvailability"][
        "question"
    ] is None
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "status"
    ] == "reused"
    assert saved["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
        "status"
    ] == "reused"
    assert "identityClaimCandidates" in saved["evidence"]
    assert "identityMapping" in saved["evidence"]
    for key in (
        "credential",
        "agentConnection",
        "topics",
        "portal",
        "test",
        "realmValidations",
    ):
        assert key not in saved["evidence"]
    assert saved["phases"]["credential"]["status"] == "pending"
    assert saved["phases"]["topics"]["status"] == "pending"
    assert saved["phases"]["portal-url"]["status"] == "pending"
    assert "agent-connection" not in saved["phases"]
    assert saved["phases"]["test"]["status"] == "pending"


def test_declined_shared_reuse_then_asks_entra_availability(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, _source_path, target_path = _prepare_shared_reuse_resume(
        tmp_path
    )

    with snow.product_profile_context("itsm"):
        first = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )
        reuse = first["preActionHandoff"]
        snow.apply_shared_configuration_reuse(
            context,
            source_key=reuse["candidate"]["sourceKey"],
            decision="decline",
        )
        next_resume = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )

    assert next_resume["status"] == "business-group-availability-required"
    assert next_resume["transport"]["businessGroupAvailability"][
        "currentGroup"
    ]["id"] == "entra-identity"
    assert "preActionHandoff" not in next_resume
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    decisions = saved["sharedConfigurationReuse"]["identityItemDecisions"]
    assert {
        (row["itemId"], row["decision"]) for row in decisions
    } == {
        ("entra-registration", "declined"),
        ("servicenow-oidc", "declined"),
    }


def test_shared_reuse_not_now_is_stable_and_zero_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, _source_path, target_path = _prepare_shared_reuse_resume(
        tmp_path
    )
    before = target_path.read_bytes()

    with snow.product_profile_context("itsm"):
        first = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )
        second = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )

    assert first["status"] == "shared-identity-reuse-required"
    assert second["status"] == "shared-identity-reuse-required"
    assert first["preActionHandoff"] == second["preActionHandoff"]
    assert target_path.read_bytes() == before


@pytest.mark.parametrize(
    "decision",
    ("accept", "configure-separately", "not-now"),
)
def test_it_cli_resume_offers_compatible_hr_reuse_before_availability(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    request: pytest.FixtureRequest,
    decision: str,
) -> None:
    request.addfinalizer(lambda: snow.configure_product_profile("hrsd"))
    monkeypatch.chdir(tmp_path)
    context, source_path, target_path = _prepare_shared_reuse_resume(
        tmp_path
    )
    source_before = source_path.read_bytes()
    target_before = target_path.read_bytes()
    config_path = tmp_path / ".local" / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "activeAgent": "employee-self-service-hr",
                "sentinel": "must-not-change",
            }
        ),
        encoding="utf-8",
    )
    config_before = config_path.read_bytes()
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: context)
    base = [
        "--provider",
        snow.ITSM_PROFILE.provider_key,
        "--agent-slug",
        "employee-self-service-it",
    ]
    resume = [
        *base,
        "resume-handoff",
        "--verified-phase",
        "preflight",
    ]

    assert snow.main(resume) == 0
    first = json.loads(capsys.readouterr().out)

    assert first["status"] == "shared-identity-reuse-required"
    assert first["provider"] == snow.ITSM_PROFILE.provider_key
    assert first["agentSlug"] == "employee-self-service-it"
    assert first["transport"]["businessGroupAvailability"]["question"] is None
    reuse = first["preActionHandoff"]
    assert reuse["decision"] == "question-required"
    assert reuse["candidate"]["sourceProfile"] == "hrsd"
    assert reuse["candidate"]["sourceAgentSlug"] == (
        "employee-self-service-hr"
    )
    assert [item["id"] for item in reuse["candidate"]["items"]] == [
        "entra-registration",
        "servicenow-oidc",
    ]
    assert target_path.read_bytes() == target_before

    if decision == "not-now":
        assert snow.main(resume) == 0
        repeated = json.loads(capsys.readouterr().out)

        def stable(output: dict) -> dict:
            # The checklist is shown once per change, so only the text differs.
            kept = {
                key: value
                for key, value in output.items()
                if key not in {"chatMessage", "renderBlock", "transport"}
            }
            internal = dict(output["transport"]["internal"])
            internal.pop("ordinaryReply", None)
            kept["transport"] = {
                **output["transport"],
                "internal": internal,
            }
            return kept

        assert stable(repeated) == stable(first)
        assert target_path.read_bytes() == target_before
    else:
        assert snow.main(
            [
                *base,
                "record-shared-reuse",
                "--source-key",
                reuse["candidate"]["sourceKey"],
                "--decision",
                "accept" if decision == "accept" else "decline",
            ]
        ) == 0
        recorded = json.loads(capsys.readouterr().out)
        assert snow.main(resume) == 0
        next_resume = json.loads(capsys.readouterr().out)
        if decision == "configure-separately":
            assert recorded["decision"] == "declined"
            assert next_resume["status"] == (
                "business-group-availability-required"
            )
            assert next_resume["transport"]["businessGroupAvailability"][
                "currentGroup"
            ]["id"] == "entra-identity"
            assert "preActionHandoff" not in next_resume
        else:
            assert recorded["reusedItems"] == [
                "entra-registration",
                "servicenow-oidc",
            ]
            assert next_resume.get("status") != (
                "business-group-availability-required"
            )
            assert next_resume["transport"]["businessGroupAvailability"][
                "question"
            ] is None
            saved = json.loads(target_path.read_text(encoding="utf-8"))
            assert saved["adminSetup"]["phaseHandoffs"][
                "entra-registration"
            ]["status"] == "reused"
            assert saved["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
                "status"
            ] == "reused"
            assert saved["evidence"]["identityClaimCandidates"]["binding"][
                "provider"
            ] == snow.ITSM_PROFILE.provider_key
            assert saved["evidence"]["identityClaimCandidates"]["binding"][
                "agentSlug"
            ] == "employee-self-service-it"
            assert saved["evidence"]["identityMapping"]["binding"][
                "agentId"
            ] == OTHER_AGENT_ID
            for key in (
                "credential",
                "agentConnection",
                "topics",
                "portal",
                "test",
            ):
                assert key not in saved["evidence"]
            for phase in (
                "credential",
                "topics",
                "portal-url",
                "test",
            ):
                assert saved["phases"][phase]["status"] == "pending"

    assert source_path.read_bytes() == source_before
    assert config_path.read_bytes() == config_before


@pytest.mark.parametrize(
    ("legacy_items", "expected_decision"),
    (
        (["preflight", "credential"], "question-required"),
        (
            ["preflight", "credential", "entra-registration"],
            "already-recorded",
        ),
    ),
)
def test_shared_identity_compatibility_ignores_legacy_physical_only_record(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    legacy_items: list[str],
    expected_decision: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_oidc=False,
        include_credential=True,
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    state = json.loads(target_path.read_text(encoding="utf-8"))
    with snow.product_profile_context("itsm"):
        candidate = snow._shared_reuse_candidates(context)[0]
    state["sharedConfigurationReuse"] = {
        "decision": "accepted",
        "sourceKey": candidate["sourceKey"],
        "sourceProvider": candidate["sourceProvider"],
        "sourceAgentSlug": candidate["sourceAgentSlug"],
        "applicableItems": legacy_items,
    }
    target_path.write_text(json.dumps(state), encoding="utf-8")

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    assert handoff["decision"] == expected_decision


def test_declined_entra_does_not_offer_dependent_oidc(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_oidc=False,
        include_credential=False,
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    with snow.product_profile_context("itsm"):
        first = snow.shared_reuse_handoff(context)
        assert [item["id"] for item in first["candidate"]["items"]] == [
            "entra-registration"
        ]
        snow.apply_shared_configuration_reuse(
            context,
            source_key=first["candidate"]["sourceKey"],
            decision="decline",
        )
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_oidc=True,
        include_credential=False,
    )

    with snow.product_profile_context("itsm"):
        second = snow.shared_reuse_handoff(context)

    assert second["decision"] == "already-recorded"


def test_shared_reuse_asks_yes_no_about_each_source_in_turn(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    for slug, agent_id in (
        ("hr-source-a", AGENT_ID),
        ("hr-source-b", "00000000-0000-4000-8000-000000002224"),
    ):
        _write_shared_source_state(
            tmp_path,
            profile="hrsd",
            agent_id=agent_id,
            agent_slug=slug,
            include_oidc=False,
            include_credential=False,
        )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    with snow.product_profile_context("itsm"):
        first = snow.shared_reuse_handoff(context)
        assert first["decision"] == "question-required"
        assert first["moreCandidates"] is True
        assert [o["label"] for o in first["question"]["options"]] == [
            "Yes",
            "No",
        ]
        snow.apply_shared_configuration_reuse(
            context,
            source_key=first["candidate"]["sourceKey"],
            decision="decline",
        )
        second = snow.shared_reuse_handoff(context)

    assert second["decision"] == "question-required"
    assert second["moreCandidates"] is False
    assert second["candidate"]["sourceKey"] != first["candidate"]["sourceKey"]


def test_identity_item_decision_history_preserves_prior_acceptance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_oidc=False,
        include_credential=False,
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    with snow.product_profile_context("itsm"):
        first = snow.shared_reuse_handoff(context)
        snow.apply_shared_configuration_reuse(
            context,
            source_key=first["candidate"]["sourceKey"],
            decision="accept",
        )
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_oidc=True,
        include_credential=False,
    )
    with snow.product_profile_context("itsm"):
        second = snow.shared_reuse_handoff(context)
        assert [item["id"] for item in second["candidate"]["items"]] == [
            "servicenow-oidc"
        ]
        snow.apply_shared_configuration_reuse(
            context,
            source_key=second["candidate"]["sourceKey"],
            decision="accept",
        )
        final = snow.shared_reuse_handoff(context)

    assert final["decision"] == "already-recorded"
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    decisions = saved["sharedConfigurationReuse"]["identityItemDecisions"]
    assert {
        (row["itemId"], row["decision"]) for row in decisions
    } == {
        ("entra-registration", "accepted"),
        ("servicenow-oidc", "accepted"),
    }


@pytest.mark.parametrize(
    ("mutation", "expected_items"),
    (
        ("candidate-hash", []),
        ("mapping-hash", ["entra-registration"]),
        ("mapping-client-id", ["entra-registration"]),
        ("source-binding", []),
    ),
)
def test_shared_identity_rejects_stale_hashes_and_source_bindings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mutation: str,
    expected_items: list[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_credential=False,
    )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    if mutation == "candidate-hash":
        source["evidence"]["identityClaimCandidates"][
            "candidateSetSha256"
        ] = "stale"
    elif mutation == "mapping-hash":
        source["evidence"]["identityMapping"]["relationshipSha256"] = (
            "stale"
        )
    elif mutation == "mapping-client-id":
        source["evidence"]["identityMapping"]["applicationClientId"] = (
            "00000000-0000-4000-8000-000000006667"
        )
        source["evidence"]["identityMapping"]["relationshipSha256"] = (
            snow._identity_mapping_relationship_hash(
                source["evidence"]["identityMapping"]
            )
        )
    else:
        source["evidence"]["identityClaimCandidates"]["binding"][
            "agentSlug"
        ] = "different-source-agent"
        source["evidence"]["identityMapping"]["binding"][
            "agentSlug"
        ] = "different-source-agent"
    source_path.write_text(json.dumps(source), encoding="utf-8")
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    if expected_items:
        assert [item["id"] for item in handoff["candidate"]["items"]] == (
            expected_items
        )
    else:
        assert handoff == {
            "schemaVersion": "servicenow.shared-reuse-handoff.v1",
            "decision": "none",
            "candidates": [],
        }


def test_shared_identity_discovers_same_profile_different_agent_slug(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr-source",
        include_credential=False,
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-hr-target",
        instance_name="dev123",
    )

    with snow.product_profile_context("hrsd"):
        handoff = snow.shared_reuse_handoff(context)

    assert handoff["decision"] == "question-required"
    assert handoff["candidate"]["sourceProfile"] == "hrsd"
    assert handoff["candidate"]["sourceAgentSlug"] == (
        "employee-self-service-hr-source"
    )
    assert [item["id"] for item in handoff["candidate"]["items"]] == [
        "entra-registration",
        "servicenow-oidc",
    ]


@pytest.mark.parametrize(
    ("source_profile", "target_profile", "source_slug", "target_slug"),
    (
        (
            "itsm",
            "hrsd",
            "employee-self-service-it",
            "employee-self-service-hr",
        ),
        (
            "hrsd",
            "itsm",
            "employee-self-service-hr",
            "employee-self-service-it",
        ),
        (
            "hrsd",
            "hrsd",
            "employee-self-service-hr-source",
            "employee-self-service-hr-target",
        ),
    ),
)
def test_saved_portal_value_persists_and_reloads_for_future_agent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    source_profile: str,
    target_profile: str,
    source_slug: str,
    target_slug: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_agent_id = AGENT_ID
    target_agent_id = OTHER_AGENT_ID
    source_path = _write_portal_value_source_state(
        tmp_path,
        profile=source_profile,
        agent_id=source_agent_id,
        agent_slug=source_slug,
        portal_url="https://dev123.service-now.com/employee",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile=target_profile,
        agent_id=target_agent_id,
        agent_slug=target_slug,
        instance_name="dev123",
    )
    source_before = source_path.read_bytes()

    with snow.product_profile_context(target_profile):
        offer = snow.portal_value_reuse_handoff(context)
        accepted = snow.record_portal_value_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
        resumed = snow.portal_value_reuse_handoff(context)

    assert offer["decision"] == "question-required"
    assert offer["candidate"]["portalUrl"] == (
        "https://dev123.service-now.com/employee"
    )
    assert offer["question"]["options"] == [
        {"label": "Yes"},
        {"label": "No"},
    ]
    assert offer["question"]["header"] == (
        "Reuse the saved employee portal URL "
        "https://dev123.service-now.com/employee?"
    )
    assert accepted["decision"] == "accepted"
    assert resumed["decision"] == "already-recorded"
    assert resumed["record"]["portalUrl"] == accepted["portalUrl"]
    assert source_path.read_bytes() == source_before
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["portalValueReuse"] == accepted
    assert "portalConfirmation" not in saved["evidence"]
    assert saved["phases"]["portal-url"]["status"] == "pending"


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("kind", "wrong-kind"),
        ("valueType", "wrong-type"),
        ("targetProvider", "servicenow-da-itsm"),
        ("targetProfile", "itsm"),
        ("targetAgentSlug", "different-agent"),
        ("targetAgentId", "00000000-0000-4000-8000-000000002226"),
        ("tenantId", "00000000-0000-4000-8000-000000009998"),
        ("environmentId", "00000000-0000-4000-8000-000000001112"),
        ("instanceName", "different"),
    ),
)
def test_saved_portal_reuse_rejects_wrong_target_record_without_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    field: str,
    value: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_portal_value_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="it-source",
        portal_url="https://dev123.service-now.com/employee",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="hr-target",
        instance_name="dev123",
    )
    with snow.product_profile_context("hrsd"):
        offer = snow.portal_value_reuse_handoff(context)
        snow.record_portal_value_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
    target = json.loads(target_path.read_text(encoding="utf-8"))
    target["portalValueReuse"][field] = value
    target_path.write_text(json.dumps(target), encoding="utf-8")
    before = target_path.read_bytes()

    with snow.product_profile_context("hrsd"):
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="does not match the active target",
        ):
            snow.portal_value_reuse_handoff(context)

    assert target_path.read_bytes() == before


def test_saved_portal_reuse_survives_new_earlier_same_url_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_portal_value_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="zz-source",
        portal_url="https://dev123.service-now.com/employee",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="hr-target",
        instance_name="dev123",
    )
    with snow.product_profile_context("hrsd"):
        offer = snow.portal_value_reuse_handoff(context)
        accepted = snow.record_portal_value_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
    assert accepted["sourceAgentSlug"] == "zz-source"
    _write_portal_value_source_state(
        tmp_path,
        profile="hrsd",
        agent_id="00000000-0000-4000-8000-000000002226",
        agent_slug="aa-source",
        portal_url="https://dev123.service-now.com/employee",
    )

    with snow.product_profile_context("hrsd"):
        resumed = snow.portal_value_reuse_handoff(context)

    assert resumed["decision"] == "already-recorded"
    assert resumed["record"]["sourceAgentSlug"] == "zz-source"
    assert len(resumed["candidate"]["sources"]) == 2
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["portalValueReuse"] == accepted


def test_saved_portal_reuse_rejects_changed_accepted_source_receipt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_portal_value_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="it-source",
        portal_url="https://dev123.service-now.com/employee",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="hr-target",
        instance_name="dev123",
    )
    with snow.product_profile_context("hrsd"):
        offer = snow.portal_value_reuse_handoff(context)
        snow.record_portal_value_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    source["evidence"]["portalConfirmation"]["recordedAt"] = (
        "2026-10-02T00:03:00Z"
    )
    source_path.write_text(json.dumps(source), encoding="utf-8")
    before = target_path.read_bytes()

    with snow.product_profile_context("hrsd"):
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="source changed or is no longer compatible",
        ):
            snow.portal_value_reuse_handoff(context)

    assert target_path.read_bytes() == before


def test_saved_portal_value_deduplicates_and_requires_value_selection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_portal_value_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="hr-source-a",
        portal_url="https://dev123.service-now.com/employee",
    )
    _write_portal_value_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="it-source-a",
        portal_url="https://dev123.service-now.com/employee",
    )
    _write_portal_value_source_state(
        tmp_path,
        profile="hrsd",
        agent_id="00000000-0000-4000-8000-000000002224",
        agent_slug="hr-source-b",
        portal_url="https://dev123.service-now.com/esc",
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id="00000000-0000-4000-8000-000000002225",
        agent_slug="it-target",
        instance_name="dev123",
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.portal_value_reuse_handoff(context)

    assert handoff["decision"] == "question-required"
    assert handoff["candidate"]["portalUrl"].endswith("/employee")
    assert handoff["nextSourceKey"] is not None
    assert [choice["label"] for choice in handoff["portalDecisionChoices"]] == [
        "Yes",
        "No",
    ]
    employee = handoff["candidate"]
    assert len(employee["sources"]) == 2
    assert len(employee["sourceLabels"]) == 2
    with snow.product_profile_context("itsm"):
        second = snow.portal_value_reuse_handoff(
            context,
            source_key=handoff["nextSourceKey"],
        )
    assert second["decision"] == "question-required"
    assert second["candidate"]["portalUrl"].endswith("/esc")
    assert second["nextSourceKey"] is None


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("environment", "00000000-0000-4000-8000-000000001112"),
        ("tenant", "00000000-0000-4000-8000-000000009998"),
        ("instance", "different"),
        ("url", "http://dev123.service-now.com/employee"),
        ("proof", False),
    ),
)
def test_saved_portal_value_rejects_incompatible_or_unconfirmed_sources(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    field: str,
    value: str | bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_portal_value_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="hr-source",
        portal_url=(
            str(value)
            if field == "url"
            else "https://dev123.service-now.com/employee"
        ),
        environment_id=(
            str(value) if field == "environment" else ENVIRONMENT_ID
        ),
        tenant_id=str(value) if field == "tenant" else TENANT_ID,
        instance_name=str(value) if field == "instance" else "dev123",
        valid_proof=bool(value) if field == "proof" else True,
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="it-target",
        instance_name="dev123",
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.portal_value_reuse_handoff(context)

    assert handoff == {
        "schemaVersion": "servicenow.portal-value-reuse.v1",
        "decision": "none",
        "candidates": [],
    }


def test_saved_portal_value_same_target_uses_fresh_readback_without_update(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_portal_value_source_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        portal_url="https://dev123.service-now.com/employee",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        instance_name="dev123",
    )
    components = _portal_components()
    topic = next(
        change["component"]
        for change in components["botComponentChanges"]
        if change["component"].get("displayName")
        == "ServiceNow HRSD Setup Configurations"
    )
    topic["dialog"]["beginDialog"]["actions"][0]["value"]["literalValue"] = (
        "https://dev123.service-now.com/employee"
    )

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return copy.deepcopy(components)

        def update_components(self, *_args, **_kwargs) -> None:
            pytest.fail("Same saved portal URL must not call update.")

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    with snow.product_profile_context("hrsd"):
        target_state = json.loads(target_path.read_text(encoding="utf-8"))
        _add_current_agent_binding(context, target_state, components)
        target_path.write_text(json.dumps(target_state), encoding="utf-8")
        offer = snow.portal_value_reuse_handoff(context)
        accepted = snow.record_portal_value_reuse(
            context,
            source_key=offer["candidate"]["sourceKey"],
            decision="accept",
        )
        result = snow.set_portal_url(
            context,
            accepted["portalUrl"],
            confirmed=True,
        )

    assert result["status"] == "already-configured"
    assert result["readbackVerified"] is True
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    receipt = saved["evidence"]["portalConfirmation"]
    assert receipt["portalUrl"] == accepted["portalUrl"]
    assert receipt["binding"]["agentId"] == AGENT_ID
    assert receipt["binding"]["topicId"] != (
        json.loads(
            (
                tmp_path
                / ".local/connect/servicenow-da-itsm/agents/"
                "employee-self-service-it/lifecycle.json"
            ).read_text(encoding="utf-8")
        )["evidence"]["portalConfirmation"]["binding"]["topicId"]
    )


def test_local_confirmed_instance_is_preflight_candidate_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_portal_value_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="hr-source",
        portal_url="https://dev123.service-now.com/employee",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="it-target",
    )

    class EmptyConnectivity:
        def list_connections(self) -> list:
            return []

    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: EmptyConnectivity(),
    )
    with snow.product_profile_context("itsm"):
        discovery = snow.inspect_admin_setup(context)

    assert discovery["instanceInputRequired"] is True
    assert discovery["instanceCandidates"] == [
        "https://dev123.service-now.com"
    ]
    assert discovery["instanceChoices"]["Yes"] == (
        "https://dev123.service-now.com"
    )
    saved = json.loads(target_path.read_text(encoding="utf-8"))
    assert saved["adminSetup"]["preflight"].get("instanceName") is None
    assert saved["adminSetup"]["phaseHandoffs"]["preflight"] == {
        "status": "pending"
    }


def test_validated_identity_mapping_rejects_application_id_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    _record_test_identity_mapping(tmp_path)
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    mapping = state["evidence"]["identityMapping"]
    mapping["applicationClientId"] = (
        "00000000-0000-4000-8000-000000006667"
    )
    mapping["relationshipSha256"] = (
        snow._identity_mapping_relationship_hash(mapping)
    )
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="valid ServiceNow-selected claim",
    ):
        snow._validated_identity_mapping(context, state)


def test_shared_reuse_does_not_fabricate_legacy_mapping_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    del source["evidence"]["identityMapping"]
    source_path.write_text(json.dumps(source), encoding="utf-8")
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    item_ids = {item["id"] for item in handoff["candidate"]["items"]}
    assert "entra-registration" in item_ids
    assert "servicenow-oidc" not in item_ids
    assert item_ids == {"entra-registration"}


def test_shared_reuse_does_not_grandfather_legacy_two_name_mapping(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    source = json.loads(source_path.read_text(encoding="utf-8"))
    source["evidence"].pop("identityClaimCandidates")
    source["evidence"]["identityMapping"] = {
        "kind": "administrator-confirmed-identity-mapping",
        "applicationClientId": APP_CLIENT_ID,
        "entraSourceAttribute": "user.employeeid",
        "tokenClaimName": "employee_id",
        "entraAdministratorConfirmed": True,
        "tokenClaimEmissionConfirmed": True,
    }
    source_path.write_text(json.dumps(source), encoding="utf-8")
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    assert handoff == {
        "schemaVersion": "servicenow.shared-reuse-handoff.v1",
        "decision": "none",
        "candidates": [],
    }


def test_shared_reuse_wait_is_zero_write_and_decline_imports_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_credential=False,
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    before = target_path.read_bytes()

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)
        assert target_path.read_bytes() == before

        declined = snow.apply_shared_configuration_reuse(
            context,
            source_key=handoff["candidate"]["sourceKey"],
            decision="decline",
        )
        repeated = snow.shared_reuse_handoff(context)

    state = json.loads(target_path.read_text(encoding="utf-8"))
    assert declined["decision"] == "declined"
    assert repeated["decision"] == "already-recorded"
    assert "identityMapping" not in state["evidence"]
    assert state["adminSetup"]["phaseHandoffs"]["entra-registration"] == {
        "status": "pending"
    }


@pytest.mark.parametrize(
    ("environment_id", "instance_name"),
    [
        ("00000000-0000-4000-8000-000000009998", "dev123"),
        (ENVIRONMENT_ID, "otherinstance"),
    ],
)
def test_shared_reuse_rejects_incompatible_target_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    environment_id: str,
    instance_name: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        environment_id=environment_id,
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name=instance_name,
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    assert handoff == {
        "schemaVersion": "servicenow.shared-reuse-handoff.v1",
        "decision": "none",
        "candidates": [],
    }


def test_shared_reuse_rejects_different_target_app_and_claim_relationship(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context, target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )
    state = json.loads(target_path.read_text(encoding="utf-8"))
    target_app_id = "00000000-0000-4000-8000-000000006667"
    state["adminSetup"]["phaseHandoffs"]["entra-registration"] = {
        "status": "completed",
        "evidence": {
            "kind": "structured-admin-attestation",
            "recordedAt": "2026-10-01T00:00:00Z",
            "clientId": target_app_id,
            "tokenClaimCandidates": ["email"],
            "tokenClaimEmissionConfirmed": True,
        },
    }
    binding = {
        "tenantId": TENANT_ID,
        "environmentId": ENVIRONMENT_ID,
        "instanceName": "dev123",
        "applicationClientId": target_app_id,
        "provider": "servicenow-da-itsm",
        "profile": "itsm",
        "agentSlug": "employee-self-service-it",
        "agentId": OTHER_AGENT_ID,
    }
    state["evidence"]["identityClaimCandidates"] = {
        "kind": "administrator-confirmed-claim-candidates",
        "status": "entra-confirmed",
        "applicationClientId": target_app_id,
        "candidates": ["email"],
        "entraAdministratorConfirmed": True,
        "tokenClaimEmissionConfirmed": True,
        "binding": binding,
    }
    state["evidence"]["identityClaimCandidates"]["candidateSetSha256"] = (
        snow._identity_candidate_set_hash(
            application_client_id=target_app_id,
            candidates=["email"],
            binding=binding,
        )
    )
    target_path.write_text(json.dumps(state), encoding="utf-8")

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)

    assert handoff == {
        "schemaVersion": "servicenow.shared-reuse-handoff.v1",
        "decision": "none",
        "candidates": [],
    }


def test_shared_reuse_rejects_source_change_after_question(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    source_path = _write_shared_source_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        include_credential=False,
    )
    context, _target_path = _write_shared_target_state(
        tmp_path,
        profile="itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
        instance_name="dev123",
    )

    with snow.product_profile_context("itsm"):
        handoff = snow.shared_reuse_handoff(context)
        source = json.loads(source_path.read_text(encoding="utf-8"))
        source["updatedAt"] = "changed-after-question"
        source_path.write_text(json.dumps(source), encoding="utf-8")

        with pytest.raises(
            snow.ServiceNowConnectError,
            match="stale or no longer unique",
        ):
            snow.apply_shared_configuration_reuse(
                context,
                source_key=handoff["candidate"]["sourceKey"],
                decision="accept",
            )


def test_identity_requirement_not_sure_idempotency_and_scope_are_safe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "example-instance"
    state_path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(state_path, state)
    before = state_path.read_bytes()

    waiting = snow.record_identity_requirement(
        context,
        choice="not-sure",
    )
    assert waiting["status"] == "waiting"
    assert waiting["recorded"] is False
    assert state_path.read_bytes() == before

    receipt = _confirm_identity_requirement(context, choice="email")
    after_record = state_path.read_bytes()
    repeated = _confirm_identity_requirement(context, choice="email")
    assert repeated["requirementSha256"] == receipt["requirementSha256"]
    assert state_path.read_bytes() == after_record

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="immutable",
    ):
        _confirm_identity_requirement(context, choice="upn")
    assert state_path.read_bytes() == after_record

    other_context = copy.deepcopy(context)
    other_context["environment"]["id"] = (
        "99999999-9999-4999-8999-999999999999"
    )
    with pytest.raises(
        snow.ServiceNowConnectError,
        match="does not match the active agent",
    ):
        snow.identity_direct_handoff(other_context, stage="entra")
    assert state_path.read_bytes() == after_record


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
@pytest.mark.parametrize("needs_handoff", (True, False))
def test_legacy_candidate_receipt_does_not_replace_setup_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    needs_handoff: bool,
) -> None:
    scenario_root = tmp_path / f"{profile}-{needs_handoff}"
    scenario_root.mkdir()
    monkeypatch.chdir(scenario_root)
    product = snow.PRODUCT_PROFILES[profile]
    slug = (
        "employee-self-service-hr"
        if profile == "hrsd"
        else "employee-self-service-it"
    )
    agent_id = AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=slug,
    )
    context["root"] = scenario_root
    components = _components() if profile == "hrsd" else _itsm_components()
    prefix = "SN-DA-HRSD" if profile == "hrsd" else "SN-DA-ITSM"
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        state["attested"] = True
        state["acceptedContractRevision"] = 1
        state["phases"] = {
            phase: {"status": "pending", "checkpointResults": {}}
            for phase in (
                "preflight",
                "entra-registration",
                "servicenow-oidc",
                "credential",
                "topics",
                "portal-url",
                "test",
                "publish",
            )
        }
        state["adminSetup"]["preflight"]["instanceName"] = "example-instance"
        statuses = {
            "APP": "Passed",
            "CLAIMS": "Passed",
            "SCOPE": "Passed",
            "PREAUTH": "Failed" if needs_handoff else "Passed",
        }
        state["phases"]["entra-registration"]["checkpointResults"] = {
            f"{prefix}-ENTRA-{suffix}-001": status
            for suffix, status in statuses.items()
        }
        binding = {
            "tenantId": TENANT_ID,
            "environmentId": ENVIRONMENT_ID,
            "instanceName": "example-instance",
            "applicationClientId": APP_CLIENT_ID,
            "provider": product.provider_key,
            "profile": profile,
            "agentSlug": slug,
            "agentId": agent_id,
        }
        receipt = {
            "kind": "administrator-confirmed-claim-candidates",
            "status": "entra-confirmed",
            "applicationClientId": APP_CLIENT_ID,
            "candidates": ["email"],
            "entraAdministratorConfirmed": True,
            "tokenClaimEmissionConfirmed": True,
            "binding": binding,
            "importedWorkbookSha256": "legacy-workbook-hash",
            "sheetProtected": True,
            "recordedAt": "2026-10-01T00:00:00Z",
        }
        receipt["candidateSetSha256"] = snow._identity_candidate_set_hash(
            application_client_id=APP_CLIENT_ID,
            candidates=["email"],
            binding=binding,
        )
        state["evidence"]["identityClaimCandidates"] = receipt
        state_path = snow._lifecycle_state_path(context)
        snow._write_json_atomic(state_path, state)
        before = state_path.read_bytes()
        handoff = snow.identity_direct_handoff(context, stage="entra")

    if not needs_handoff:
        # A current single-claim receipt completes Entra, so no new admin handoff;
        # the no-action handoff reconciles on load without rewriting disk.
        assert state_path.read_bytes() == before
        with snow.product_profile_context(profile):
            saved = snow._load_lifecycle_state(context)
        entra = saved["adminSetup"]["phaseHandoffs"]["entra-registration"]
        assert entra["status"] == "completed"
        assert entra["verifiedBy"] == "current-target-identity-handoff"
        assert entra["evidence"]["clientId"] == APP_CLIENT_ID
        assert entra["evidence"]["selectedClaimName"] == "email"
        assert entra["evidence"]["candidateSetSha256"] == receipt[
            "candidateSetSha256"
        ]
        assert saved["migration"]["entraTwoFieldCompletion"][
            "criterion"
        ] == "client-id-and-one-claim-name"
        assert handoff["decision"] == "no-action"
        assert handoff["questions"] == []
        return

    assert state_path.read_bytes() == before
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["evidence"]["identityClaimCandidates"][
        "candidateSetSha256"
    ] == receipt["candidateSetSha256"]
    assert "identityRequirement" not in saved["evidence"]
    assert handoff["decision"] in {
        "availability-required",
        "instructions-required",
    }


@pytest.mark.parametrize(
    ("invalid_evidence", "message"),
    (
        ("missing-app-id", "must be a GUID"),
        ("missing-selected-claim", "Current target-bound Entra"),
        ("wrong-binding", "does not match the active target"),
    ),
)
def test_servicenow_handoff_rejects_unready_or_wrong_bound_entra_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    invalid_evidence: str,
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    _confirm_identity_requirement(context)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="custom_employee_id",
        user_field=None,
        confirmed=True,
    )
    state = snow._load_lifecycle_state(context)
    receipt = state["evidence"]["identityClaimCandidates"]
    if invalid_evidence == "missing-app-id":
        receipt["applicationClientId"] = ""
        receipt["binding"]["applicationClientId"] = ""
    elif invalid_evidence == "missing-selected-claim":
        receipt["candidates"] = []
    else:
        receipt["binding"]["tenantId"] = (
            "00000000-0000-4000-8000-000000000001"
        )
    receipt["candidateSetSha256"] = snow._identity_candidate_set_hash(
        application_client_id=receipt["applicationClientId"],
        candidates=list(receipt["candidates"]),
        binding=receipt["binding"],
    )
    snow._write_lifecycle_state(context, state)
    _ack_identity_availability(context, stage="servicenow")

    with pytest.raises(snow.ServiceNowConnectError, match=message):
        snow.identity_direct_handoff(context, stage="servicenow")


@pytest.mark.parametrize(
    ("mutation", "message"),
    (
        ("confirmation", "Current target-bound Entra"),
        ("binding", "active target"),
        ("hash", "hash"),
    ),
)
def test_servicenow_handoff_rejects_stale_candidate_receipt_before_write(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mutation: str,
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    _confirm_identity_requirement(context)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    persisted = json.loads(
        _lifecycle_path(tmp_path).read_text(encoding="utf-8")
    )
    receipt = persisted["evidence"]["identityClaimCandidates"]
    if mutation == "confirmation":
        receipt["entraAdministratorConfirmed"] = False
    elif mutation == "binding":
        receipt["binding"]["instanceName"] = "dev999"
    else:
        receipt["candidateSetSha256"] = "stale"
    snow._write_json_atomic(_lifecycle_path(tmp_path), persisted)
    _ack_identity_availability(context, stage="servicenow")
    state_before = _lifecycle_path(tmp_path).read_bytes()

    with pytest.raises(snow.ServiceNowConnectError, match=message):
        snow.identity_direct_handoff(context, stage="servicenow")

    assert _lifecycle_path(tmp_path).read_bytes() == state_before


def test_rerecording_changed_claim_invalidates_old_oidc_selection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    state["phases"] = {
        "entra-registration": {"status": "done", "checkpointResults": {}},
        "servicenow-oidc": {"status": "done", "checkpointResults": {}},
    }
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    _record_test_identity_mapping(
        tmp_path,
        candidates=("email",),
        selected_claim="email",
        user_field="email",
    )
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    state["phases"]["entra-registration"]["checkpointResults"] = {
        "SN-DA-HRSD-ENTRA-SETUP-001": "NotConfigured"
    }
    state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] = {"status": "completed", "evidence": {"kind": "structured-admin-attestation", "recordedAt": "2026-10-01T00:00:00Z"}}
    _lifecycle_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="employee_id",
        user_field=None,
        confirmed=True,
    )
    changed = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))

    assert "identityMapping" not in changed["evidence"]
    assert changed["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] == {"status": "pending"}
    assert changed["phases"]["servicenow-oidc"]["status"] == "pending"


def test_admin_operation_records_only_non_secret_identity_fields(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    mapping = _record_test_identity_mapping(tmp_path)
    app = _complete_entra_admin(_context(), client_id=APP_CLIENT_ID)
    oidc = _complete_servicenow_admin(_context())
    assert app["evidence"]["tokenClaimCandidates"] == ["employee_id"]
    assert oidc["evidence"]["tokenClaimName"] == "employee_id"
    assert oidc["evidence"]["serviceNowUserField"] == "employee_number"
    assert mapping["serviceNowUserField"] == "employee_number"
    serialized = _lifecycle_path(tmp_path).read_text(encoding="utf-8").casefold()
    assert "secret" not in serialized
    assert "password" not in serialized
    assert "employee-value" not in serialized


@pytest.mark.parametrize(
    ("profile", "agent_id", "agent_slug", "old_revision", "prefix"),
    (
        (
            "hrsd",
            AGENT_ID,
            "employee-self-service-hr",
            10,
            "SN-DA-HRSD-ENTRA",
        ),
        (
            "itsm",
            OTHER_AGENT_ID,
            "employee-self-service-it",
            5,
            "SN-DA-ITSM-ENTRA",
        ),
    ),
)
def test_historical_graph_pass_reapproval_advances_without_new_admin_handoff(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent_id: str,
    agent_slug: str,
    old_revision: int,
    prefix: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _write_shared_source_state(
        tmp_path,
        profile=profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
        include_oidc=False,
        include_credential=False,
    )
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["attested"] = True
    state["attestedAt"] = "2026-10-01T00:00:00Z"
    state["schemaVersion"] = 11
    state["acceptedContractRevision"] = old_revision
    evidence = state["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "evidence"
    ]
    for field in (
        "currentSource",
        "entraAdministratorConfirmed",
        "applicationRegistrationConfirmed",
        "selectedClaimName",
        "userImpersonationScopeConfirmed",
        "connectorPreauthorizationConfirmed",
    ):
        evidence.pop(field, None)
    state["phases"]["entra-registration"]["checkpointResults"] = {
        f"{prefix}-{suffix}-001": "Passed"
        for suffix in snow.LEGACY_ENTRA_CHECKPOINT_SUFFIXES
    }
    state_path.write_text(json.dumps(state), encoding="utf-8")
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
    )

    with snow.product_profile_context(profile):
        loaded = snow._load_lifecycle_state(context)
        snow._write_lifecycle_state(context, loaded)
        assert snow._identity_admin_handoff_is_ready(
            context,
            loaded,
            phase="entra-registration",
        )

    migrated = json.loads(state_path.read_text(encoding="utf-8"))
    assert migrated["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    migrated_evidence = migrated["adminSetup"]["phaseHandoffs"][
        "entra-registration"
    ]["evidence"]
    assert migrated_evidence["currentSource"] == "identity-handoff"
    assert migrated_evidence["historicalGraphPassCompatible"] is True
    assert migrated_evidence["historicalGraphPassMigratedAt"]
    assert migrated["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "verifiedBy"
    ] == "current-target-identity-handoff"
    assert migrated["phases"]["entra-registration"]["checkpointResults"] == {
        f"{prefix}-SETUP-001": "Manual"
    }
    assert migrated["phases"]["entra-registration"]["status"] == "done"
    assert set(
        migrated["retiredCheckpointResults"]["entra-registration"]
    ).issuperset(
        {
            f"{prefix}-{suffix}-001"
            for suffix in snow.LEGACY_ENTRA_CHECKPOINT_SUFFIXES
        }
    )
    assert migrated["migration"]["schemaV12"][
        "currentCheckpointStatus"
    ] == "Manual"
    assert migrated["migration"]["schemaV12"][
        "historicalGraphPassCompatibilityMigrated"
    ] is True
    assert migrated["migration"]["schemaV12"][
        "completionRecomputedFromCurrentEvidence"
    ] is True

    migrated["acceptedContractRevision"] = old_revision + 1
    migrated["phases"]["entra-registration"]["checkpointResults"] = {
        f"{prefix}-SETUP-001": "Manual"
    }
    state_path.write_text(json.dumps(migrated), encoding="utf-8")
    with snow.product_profile_context(profile):
        contract = snow._load_json(snow.SOLUTION_ROOT / snow.CONTRACT_PATH)
        phase_contract = next(
            phase
            for phase in contract["phases"]
            if phase["id"] == "entra-registration"
        )
        assert snow._manual_evidence_current(migrated, phase_contract)
        assert snow._phase_contract_complete(migrated, phase_contract)
        assert snow._identity_admin_handoff_is_ready(
            context,
            migrated,
            phase="entra-registration",
        )


def _ready_to_send_body(ordinary: str) -> str:
    assert ordinary.count("**Ready-to-send message**") == 1
    match = re.search(
        r"\*\*Ready-to-send message\*\*\n(`{3,})text\n(.*?)\n\1(?:\n|$)",
        ordinary,
        re.DOTALL,
    )
    assert match is not None
    return match.group(2)


@pytest.mark.parametrize("profile_key", ("hrsd", "itsm"))
def test_ready_to_send_messages_are_wrapped_in_one_fenced_block(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile_key: str,
) -> None:
    scenario = tmp_path / profile_key
    scenario.mkdir()
    monkeypatch.chdir(scenario)
    context = _profile_context(
        profile_key,
        agent_id=AGENT_ID if profile_key == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile_key == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = scenario
    with snow.product_profile_context(profile_key):
        state = snow._state_base(
            context,
            _components() if profile_key == "hrsd" else _itsm_components(),
        )
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        snow._write_json_atomic(snow._lifecycle_state_path(context), state)
        _ack_identity_availability(context, stage="entra")
        entra = snow.identity_direct_handoff(context, stage="entra")
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name="employee_id",
            user_field=None,
            confirmed=True,
        )
        _ack_identity_availability(context, stage="servicenow")
        service_now = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )
        expected_service_now = snow._first_agent_servicenow_packet(
            instance_name="dev123",
            client_id=APP_CLIENT_ID,
            tenant_id=TENANT_ID,
            claim_name="employee_id",
        )
        expected_entra = snow._first_agent_entra_packet("dev123")
        plugin = (
            snow._current_task_guidance(
                context,
                snow._load_lifecycle_state(context),
                phase_id="plugin-prerequisites",
                role="ServiceNow administrator",
            )
            if profile_key == "hrsd"
            else None
        )

    assert _ready_to_send_body(entra["ordinaryReply"]["text"]) == (
        expected_entra
    )
    assert _ready_to_send_body(service_now["ordinaryReply"]["text"]) == (
        expected_service_now
    )
    if plugin is not None:
        body = _ready_to_send_body(plugin)
        instance_url = "https://dev123.service-now.com"
        assert body == (
            "We're connecting **Employee Self-Service HR** to ServiceNow HR "
            f"Service Delivery on [**{instance_url}**]({instance_url}).\n\n"
            "Please confirm that the **HR Service Delivery Core** plugin "
            "(`com.sn_hr_core`) is installed and active:\n\n"
            "1. In ServiceNow, go to **All > System Definition > Plugins**.\n"
            "2. Search for **Human Resources Scoped App: Core**.\n"
            "3. Confirm whether it is installed and active.\n\n"
            "**Please send back:** confirmation that the plugin is "
            "installed and active on this instance. If it isn't, tell us "
            "what remains to be completed."
        )
        assert "src/skills" not in body
        assert "timestamp" not in body
        for technical in (
            "**Current task**",
            "**Where and how**",
            "**Expected nonsecret evidence**",
            "**Completion boundary**",
        ):
            assert technical not in plugin
    assert "```" not in expected_entra + expected_service_now
    entra_lead_in = entra["ordinaryReply"]["text"].split(
        "**Ready-to-send message**"
    )[0]
    assert entra_lead_in.endswith(
        (
            "The HR prerequisite is confirmed. Next, send"
            if profile_key == "hrsd"
            else "Next, send"
        )
        + " this message to your Microsoft Entra administrator to prepare "
        "ServiceNow sign-in.\n\n"
        "When they reply, answer the questions below without secrets. "
        "We'll use their reply to prepare the ServiceNow handoff; you "
        "don't need to interpret the settings.\n\n"
    )
    for technical in (
        "Target agent:",
        "Tenant:",
        "ServiceNow instance:",
        "Current contract boundary",
    ):
        assert technical not in entra["ordinaryReply"]["text"]
        assert technical not in service_now["ordinaryReply"]["text"]
    assert "contractBoundary" in entra and "target" in entra
    assert service_now["ordinaryReply"]["text"].split(
        "**Ready-to-send message**"
    )[0].endswith(
        "We have the Entra values. Send this message to your ServiceNow "
        "administrator to set up employee matching.\n\n"
        "It includes the values already supplied. When they reply, answer "
        "the questions below without secrets.\n\n"
    )
    if plugin is not None:
        assert plugin.split("**Ready-to-send message**")[0].endswith(
            "First, your ServiceNow administrator needs to confirm that this "
            "instance supports the HR scenarios.\n\n"
            "Send them this message, then answer the question below.\n\n"
        )

@pytest.mark.parametrize("profile_key", ("hrsd", "itsm"))
def test_direct_identity_handoff_uses_authoritative_source_and_adapter(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile_key: str,
) -> None:
    scenario = tmp_path / profile_key
    scenario.mkdir()
    monkeypatch.chdir(scenario)
    context = _profile_context(
        profile_key,
        agent_id=(
            AGENT_ID if profile_key == "hrsd" else OTHER_AGENT_ID
        ),
        agent_slug=(
            "employee-self-service-hr"
            if profile_key == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = scenario
    with snow.product_profile_context(profile_key):
        state = snow._state_base(
            context,
            _components() if profile_key == "hrsd" else _itsm_components(),
        )
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        snow._write_json_atomic(snow._lifecycle_state_path(context), state)
        gated = snow.identity_direct_handoff(context, stage="entra")
        _ack_identity_availability(context, stage="entra")
        entra = snow.identity_direct_handoff(context, stage="entra")

    assert gated["decision"] == "availability-required"
    assert gated["ordinaryReply"] is None
    assert gated["questions"] == []
    assert gated["availability"]["question"]["header"] == (
        "Is your Microsoft Entra administrator available to complete this "
        "step?"
    )
    gated_arguments = gated["availability"]["askUserArguments"]
    gated_field = gated_arguments["requestedSchema"]["properties"]["response"]
    assert gated_arguments["message"] == (
        "Is your Microsoft Entra administrator available to complete this "
        "step?"
    )
    assert gated_field["title"] == gated_arguments["message"]
    assert "description" not in gated_field
    assert [option["title"] for option in gated_field["oneOf"]] == [
        "Yes",
        "No",
    ]
    assert gated_arguments["requestedSchema"]["required"] == ["response"]
    assert entra["decision"] == "instructions-required"
    assert entra["availability"]["acknowledged"] is True
    assert entra["runtimeInstructionPath"].replace("\\", "/").endswith(
        "runtime-instructions/entra-administrator.md"
    )
    assert entra["runtimeInstructionSha256"] == (
        "0306CE216C696E56C02CBEC78DB152096867B2D26C7AC06BE8AD89D8B01B4D04"
    )
    assert "sourceWorkbookSha256" not in entra
    assert "sourceWorkbookRole" not in entra
    ordinary = entra["ordinaryReply"]["text"]
    source_text = _ready_to_send_body(ordinary)
    _, canonical_entra, _ = snow._identity_runtime_instruction_source(
        "entra"
    )
    with snow.product_profile_context(profile_key):
        assert source_text == snow._first_agent_entra_packet("dev123")
    assert source_text != canonical_entra
    assert "**Before creating another app registration**" in source_text
    assert "**Part 4: Only if ServiceNow identifies employees" in source_text
    assert "**Please send back:** the Application (client) ID" in source_text
    assert "The Entra administrator should:" not in ordinary
    assert len(entra["questions"]) == 1
    assert [
        item["canonicalQuestion"]["header"]
        for item in entra["questions"]
    ] == [
        "What Application (client) ID did your Entra administrator provide?",
    ]
    assert "Selected User Claim" not in json.dumps(entra["questions"])
    assert "non-sensitive reply" in entra["questions"][0]["canonicalQuestion"][
        "question"
    ]
    for item in entra["questions"]:
        canonical = item["canonicalQuestion"]
        arguments = item["askUserArguments"]
        field = arguments["requestedSchema"]["properties"]["response"]
        assert arguments["message"] == canonical["header"]
        assert "description" not in field
        assert field["title"] == canonical["header"]
        assert canonical["card"] is True
        assert arguments["requestedSchema"]["required"] == ["response"]

    with snow.product_profile_context(profile_key):
        captured = snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name="employee_id",
            user_field=None,
            confirmed=True,
        )
        completed_state = snow._load_lifecycle_state(context)
        assert snow._identity_admin_handoff_is_ready(
            context,
            completed_state,
            phase="entra-registration",
        ) is True
        assert completed_state["adminSetup"]["phaseHandoffs"][
            "entra-registration"
        ]["evidence"]["directoryTenantId"] == TENANT_ID
        completed_entra = snow.identity_direct_handoff(
            context,
            stage="entra",
        )
        gated_service_now = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )
        _ack_identity_availability(context, stage="servicenow")
        service_now = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )
        service_now_completion = snow.identity_direct_handoff(
            context,
            stage="servicenow",
            captured_user_field="u_employee_id",
        )
        recorded_mapping = snow.record_identity_direct(
            context,
            stage="servicenow",
            client_id=None,
            claim_name=None,
            user_field="u_employee_id",
            confirmed=True,
        )
        completed_service_now = snow.identity_direct_handoff(
            context,
            stage="servicenow",
        )

    assert completed_entra["decision"] == "no-action"
    assert completed_entra["ordinaryReply"] is None
    assert completed_entra["questions"] == []
    assert gated_service_now["decision"] == "availability-required"
    assert gated_service_now["ordinaryReply"] is None
    assert captured["currentSource"] == "direct-capture"
    assert captured["directoryTenantId"] == TENANT_ID
    assert captured["identityHandoffConfirmed"] is True
    assert "tokenClaimEmissionConfirmed" not in captured
    assert captured["importedFileFormat"] == "direct"
    entra_evidence = completed_state["adminSetup"]["phaseHandoffs"][
        "entra-registration"
    ]["evidence"]
    assert entra_evidence["identityHandoffConfirmed"] is True
    for historical_field in (
        "applicationRegistrationConfirmed",
        "tokenClaimEmissionConfirmed",
        "userImpersonationScopeConfirmed",
        "connectorPreauthorizationConfirmed",
    ):
        assert historical_field not in entra_evidence
    assert "sourceWorkbookSha256" not in service_now
    assert service_now["runtimeInstructionPath"].replace("\\", "/").endswith(
        "runtime-instructions/servicenow-administrator.md"
    )
    assert service_now["runtimeInstructionSha256"] == (
        "ED080226F6E6A956BFAB0AFD1AA2D3DD2EFD449DE16869B18CC82282E4B35632"
    )
    assert service_now["lockedValues"] == {
        "applicationClientId": APP_CLIENT_ID,
        "directoryTenantId": TENANT_ID,
        "selectedClaimName": "employee_id",
    }
    ordinary = service_now["ordinaryReply"]["text"]
    assert APP_CLIENT_ID in ordinary
    assert "employee_id" in ordinary
    assert TENANT_ID in ordinary
    assert f"tenant ID `{TENANT_ID}`" not in ordinary
    assert (
        f"https://login.microsoftonline.com/{TENANT_ID}/.well-known/"
        "openid-configuration"
    ) in ordinary
    assert "<client ID>" not in ordinary
    assert "<tenant ID>" not in ordinary
    assert "<instance>" not in ordinary
    assert "`employee_id`" in ordinary
    assert "- **Custom claim:** `employee_id`" in ordinary
    assert (
        "- **User Claim:** `employee_id`, the claim confirmed by the Entra "
        "administrator. Don't change it." in ordinary
    )
    assert "<claim>" not in ordinary
    assert "**https://dev123.service-now.com**" in ordinary
    assert ("**HR access:**" in ordinary) is (profile_key == "hrsd")
    source_text = _ready_to_send_body(ordinary)
    with snow.product_profile_context(profile_key):
        assert source_text == snow._first_agent_servicenow_packet(
            instance_name="dev123",
            client_id=APP_CLIENT_ID,
            tenant_id=TENANT_ID,
            claim_name="employee_id",
        )
    assert len(service_now["questions"]) == 2
    saved_card, input_card = service_now["questions"]
    assert saved_card["canonicalQuestion"]["allowFreeformInput"] is False
    assert [
        option["label"] for option in saved_card["canonicalQuestion"]["options"]
    ] == ["Yes", "No"]
    assert input_card["canonicalQuestion"]["allowFreeformInput"] is True
    assert "description" not in input_card["askUserArguments"][
        "requestedSchema"
    ]["properties"]["response"]
    assert service_now_completion["ordinaryReply"] == {
        "kind": "ordinary-agent-response",
        "text": (
            "Thanks—please ask your ServiceNow administrator to confirm "
            "that the configuration is saved and name both the **User "
            "Claim** and **User Field**.\n\nThat will clarify which "
            "settings use `employee_id` to identify the signed-in employee."
        ),
    }
    assert "```" not in service_now_completion["ordinaryReply"]["text"]
    completion_cards = service_now_completion["questions"]
    assert len(completion_cards) == 1
    completion_card = completion_cards[0]["canonicalQuestion"]
    assert completion_card["header"] == (
        "Has your ServiceNow Administrator confirmed that the "
        "configuration is saved?"
    )
    assert [option["label"] for option in completion_card["options"]] == [
        "Yes",
        "No",
    ]
    assert recorded_mapping["tokenClaimName"] == "employee_id"
    assert recorded_mapping["serviceNowUserField"] == "u_employee_id"
    assert "savedMappingConfirmed" not in recorded_mapping
    assert completed_service_now["decision"] == "no-action"
    assert completed_service_now["ordinaryReply"] is None
    assert completed_service_now["questions"] == []


def test_canonical_runtime_instruction_sources_are_exact_and_structured():
    entra_path, entra, entra_sha = (
        snow._identity_runtime_instruction_source("entra")
    )
    service_now_path, service_now, service_now_sha = (
        snow._identity_runtime_instruction_source("servicenow")
    )

    assert str(entra_path).replace("\\", "/").endswith(
        "runtime-instructions/entra-administrator.md"
    )
    assert str(service_now_path).replace("\\", "/").endswith(
        "runtime-instructions/servicenow-administrator.md"
    )
    assert entra_sha == (
        "0306CE216C696E56C02CBEC78DB152096867B2D26C7AC06BE8AD89D8B01B4D04"
    )
    assert service_now_sha == (
        "ED080226F6E6A956BFAB0AFD1AA2D3DD2EFD449DE16869B18CC82282E4B35632"
    )
    assert "\u00a0" not in entra + service_now
    assert entra.startswith("#### Instructions for the Entra administrator")
    assert entra.split("\n")[2] == (
        "For the full steps, see [Register an application in Microsoft "
        "Entra ID for OIDC integration with ServiceNow]"
        "(https://learn.microsoft.com/en-us/copilot/employee-self-service/"
        "declarative-agent-servicenow-hr-it#task-1-register-an-application-"
        "in-microsoft-entra-id-for-oidc-integration-with-servicenow)."
    )
    assert service_now.split("\n")[2] == (
        "For the full steps, see [Register the OIDC provider in ServiceNow]"
        "(https://learn.microsoft.com/en-us/copilot/employee-self-service/"
        "declarative-agent-servicenow-hr-it"
        "#task-2-register-oidc-provider-in-servicenow)."
    )
    assert "**Part 1: Register the app**" in entra
    assert "**Part 2: Add the user claims to the token**" in entra
    assert (
        "**Part 3: Allow the Microsoft ServiceNow connector to sign users "
        "in**"
    ) in entra
    assert "**Part 4 (only when ServiceNow identifies users" in entra
    assert "api://<client ID>" in entra
    assert SERVICENOW_CONNECTOR_APP_ID in entra
    assert (
        "declarative-agent-servicenow-hr-it#coexistence-with-the-"
        "microsoft-graph-connector-for-servicenow"
    ) in entra
    assert service_now.startswith(
        "#### Instructions for the ServiceNow administrator"
    )
    assert "**Values from the maker:** Client ID `<client ID>`" in service_now
    assert "tenant ID" not in service_now.split("**Send back")[0].split(
        "OIDC Metadata URL"
    )[0]
    assert "login.microsoftonline.com/<tenant ID>/.well-known" in service_now
    assert "User Claim `<claim>`, confirmed by the Entra administrator." in (
        service_now
    )
    assert "Client ID `<client ID>` and User Claim `<claim>`" in service_now
    assert "tenant ID" not in entra
    assert "1. Sign in to `https://<instance>.service-now.com`." in (
        service_now
    )
    assert "   - **Client ID:** `<client ID>`." in service_now
    assert "   - **OIDC Metadata URL:**" in service_now
    assert "8. **HR agent only:**" in service_now
    assert "**Send back to the maker:**" in service_now
    for profile in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        entra_guide = (
            snow.SOLUTION_ROOT
            / "src"
            / "skills"
            / "connect"
            / profile
            / "actions"
            / "guide-entra-registration.md"
        ).read_text(encoding="utf-8")
        service_now_guide = (
            snow.SOLUTION_ROOT
            / "src"
            / "skills"
            / "connect"
            / profile
            / "actions"
            / "guide-servicenow-oidc.md"
        ).read_text(encoding="utf-8")
        assert (
            "../../shared/runtime-instructions/entra-administrator.md"
            in entra_guide
        )
        assert "--directory-tenant-id" not in entra_guide
        assert (
            "Do not ask the maker for the claim up front"
            in " ".join(entra_guide.split())
        )
        assert (
            "../../shared/runtime-instructions/"
            "servicenow-administrator.md"
            in service_now_guide
        )


@pytest.mark.parametrize("profile_key", ("hrsd", "itsm"))
def test_direct_identity_handoff_pauses_before_instructions_until_ack(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile_key: str,
) -> None:
    root = tmp_path / profile_key
    root.mkdir()
    monkeypatch.chdir(root)
    context = _profile_context(
        profile_key,
        agent_id=(
            AGENT_ID if profile_key == "hrsd" else OTHER_AGENT_ID
        ),
        agent_slug=(
            "employee-self-service-hr"
            if profile_key == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = root
    with snow.product_profile_context(profile_key):
        state = snow._state_base(
            context,
            _components() if profile_key == "hrsd" else _itsm_components(),
        )
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        path = snow._lifecycle_state_path(context)
        snow._write_json_atomic(path, state)
        before = path.read_bytes()
        first_no = snow.identity_direct_handoff(
            context,
            stage="entra",
        )
        repeated_no = snow.identity_direct_handoff(
            context,
            stage="entra",
        )

    assert first_no["decision"] == "availability-required"
    assert repeated_no["decision"] == "availability-required"
    assert first_no["ordinaryReply"] is None
    assert repeated_no["ordinaryReply"] is None
    assert first_no["questions"] == repeated_no["questions"] == []
    assert first_no["availability"]["questionSha256"] == repeated_no[
        "availability"
    ]["questionSha256"]
    assert first_no["availability"]["unavailableReply"] == repeated_no[
        "availability"
    ]["unavailableReply"]
    assert path.read_bytes() == before

    with snow.product_profile_context(profile_key):
        acknowledgement = _ack_identity_availability(
            context,
            stage="entra",
        )
        acknowledged_bytes = path.read_bytes()
        after_yes = snow.identity_direct_handoff(
            context,
            stage="entra",
        )
        after_client = snow.identity_direct_handoff(
            context,
            stage="entra",
            captured_client_id=APP_CLIENT_ID,
        )
        same_group_resume = snow.identity_direct_handoff(
            context,
            stage="entra",
        )

    assert acknowledgement["businessGroupId"] == "entra-identity"
    assert after_yes["decision"] == "instructions-required"
    assert after_yes["ordinaryReply"]["text"]
    assert after_yes["questions"][0]["canonicalQuestion"]["header"] == (
        "What Application (client) ID did your Entra administrator provide?"
    )
    assert after_yes["questions"][0]["canonicalQuestion"]["card"] is True
    assert [
        item["canonicalQuestion"]["header"]
        for item in after_client["questions"]
    ] == [
        "Which claim name did your Entra administrator confirm?",
    ]
    assert after_client["retainedDirectInput"] == {
        "applicationClientId": APP_CLIENT_ID,
    }
    assert after_client["ordinaryReply"] is None
    claim_followup = after_client["questions"][0]["canonicalQuestion"][
        "question"
    ]
    assert claim_followup.startswith(
        "We have the Client ID. Next, we need the "
        "exact claim name your Entra administrator configured for "
        "ServiceNow to use (`email`, `upn`, or a custom claim name).\n\n"
        "Ask your Entra administrator for that name. You don't need to "
        "resend the Client ID."
    )
    assert APP_CLIENT_ID not in claim_followup
    assert all(
        item["canonicalQuestion"]["header"]
        != "Entra administrator availability"
        for item in after_yes["questions"]
    )
    assert same_group_resume["availability"]["acknowledged"] is True
    assert same_group_resume["questions"][0]["canonicalQuestion"][
        "header"
    ] == "What Application (client) ID did your Entra administrator provide?"
    assert same_group_resume["questions"] == after_yes["questions"]
    assert path.read_bytes() == acknowledged_bytes


def test_identity_availability_ack_isolated_by_group_role_target_and_contract(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    contract = json.loads(
        (snow.SOLUTION_ROOT / snow.HRSD_PROFILE.contract_path).read_text(
            encoding="utf-8"
        )
    )
    target_contract = tmp_path / snow.HRSD_PROFILE.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(
        json.dumps(contract),
        encoding="utf-8",
    )
    groups = {
        group["id"]: group
        for group in snow._business_groups(contract)
    }

    def acknowledge(group_id: str) -> dict:
        current = snow._load_lifecycle_state(context)
        group = groups[group_id]
        group_context = snow._business_group_context(
            context,
            contract,
            group,
        )
        return snow._record_business_group_acknowledgement(
            context,
            current,
            contract,
            group,
            context_sha256=snow._canonical_json_hash(group_context),
        )

    acknowledge("hr-prerequisite")
    assert snow.identity_direct_handoff(
        context,
        stage="entra",
    )["decision"] == "availability-required"
    acknowledge("maker-configuration")
    assert snow.identity_direct_handoff(
        context,
        stage="entra",
    )["decision"] == "availability-required"
    entra_ack = acknowledge("entra-identity")
    assert snow.identity_direct_handoff(
        context,
        stage="entra",
    )["decision"] == "instructions-required"
    assert snow.identity_direct_handoff(
        context,
        stage="servicenow",
    )["decision"] == "availability-required"

    saved = snow._load_lifecycle_state(context)
    entra_group = groups["entra-identity"]
    exact_context = snow._business_group_context(
        context,
        contract,
        entra_group,
    )
    exact_hash = snow._canonical_json_hash(exact_context)
    assert entra_ack["contextIdentity"] == exact_context
    assert snow._business_group_acknowledgement_current(
        saved,
        group=entra_group,
        context_sha256=exact_hash,
    )
    for changed_field, changed_value in (
        ("agentId", OTHER_AGENT_ID),
        ("environmentId", "00000000-0000-4000-8000-000000008888"),
        ("contractRevision", contract["contractRevision"] + 1),
        ("businessGroupId", "servicenow-sso"),
        ("role", "ServiceNow admin / security_admin"),
    ):
        changed = copy.deepcopy(exact_context)
        changed[changed_field] = changed_value
        assert not snow._business_group_acknowledgement_current(
            saved,
            group=entra_group,
            context_sha256=snow._canonical_json_hash(changed),
        )


@pytest.mark.parametrize(
    ("client_id", "claim_name", "message"),
    (
        ("not-a-guid", "email", "GUID"),
        (APP_CLIENT_ID, "aud", "aud audience claim"),
        (
            APP_CLIENT_ID,
            "personal@example.com",
            "explicit non-secret attribute or claim name",
        ),
    ),
)
def test_direct_entra_capture_rejects_invalid_nonsecret_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    client_id: str,
    claim_name: str,
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    before = path.read_bytes()

    with pytest.raises(snow.ServiceNowConnectError, match=message):
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=client_id,
            claim_name=claim_name,
            user_field=None,
            confirmed=True,
        )
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("directory_tenant_id", "message"),
    (
        ("not-a-guid", "tenant ID must be a GUID"),
        (
            "00000000-0000-4000-8000-000000000001",
            "does not match the current target tenant",
        ),
    ),
)
def test_optional_direct_entra_tenant_argument_only_validates_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    directory_tenant_id: str,
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    before = path.read_bytes()

    with pytest.raises(snow.ServiceNowConnectError, match=message):
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            directory_tenant_id=directory_tenant_id,
            claim_name="email",
            user_field=None,
            confirmed=True,
        )
    assert path.read_bytes() == before


def test_direct_entra_capture_blocks_without_target_tenant_context(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    context["environment"]["tenant_id"] = ""
    state = snow._state_base(_context_at(tmp_path), _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="no tenant identity",
    ):
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name="email",
            user_field=None,
            confirmed=True,
        )


def test_direct_entra_tenant_receipt_is_current_target_bound(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["evidence"]["identityClaimCandidates"]["directoryTenantId"] = (
        "00000000-0000-4000-8000-000000000001"
    )
    snow._write_json_atomic(path, saved)

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Directory tenant ID does not match",
    ):
        snow._validated_claim_candidates(
            context,
            snow._load_lifecycle_state(context),
            require_completion=False,
        )


def test_direct_servicenow_capture_locks_values_and_completes_from_receipt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    _complete_entra_admin(context, client_id=APP_CLIENT_ID)

    with pytest.raises(snow.ServiceNowConnectError, match="do not re-enter"):
        snow.record_identity_direct(
            context,
            stage="servicenow",
            client_id=APP_CLIENT_ID,
            claim_name="email",
            user_field="user_name",
            confirmed=True,
        )
    with pytest.raises(snow.ServiceNowConnectError, match="safe ServiceNow"):
        snow.record_identity_direct(
            context,
            stage="servicenow",
            client_id=None,
            claim_name=None,
            user_field="User ID",
            confirmed=True,
        )
    with pytest.raises(
        snow.ServiceNowConnectError,
        match="valid ServiceNow-selected claim and user-field pair",
    ):
        snow.record_admin_phase(
            context,
            phase="servicenow-oidc",
            status="completed",
            configuration_saved_confirmed=True,
            claim_mapping_confirmed=True,
        )
    mapping = snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="user_name",
        confirmed=True,
    )
    completed_state = snow._load_lifecycle_state(context)
    assert snow._identity_admin_handoff_is_ready(
        context,
        completed_state,
        phase="servicenow-oidc",
    ) is True
    no_action = snow.identity_direct_handoff(
        context,
        stage="servicenow",
    )

    assert mapping["applicationClientId"] == APP_CLIENT_ID
    assert mapping["tokenClaimName"] == "email"
    assert mapping["serviceNowUserField"] == "user_name"
    assert mapping["importedFileFormat"] == "direct"
    assert "savedMappingConfirmed" not in mapping
    completed = completed_state["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]
    assert completed["status"] == "completed"
    assert completed["evidence"]["identityMappingReceiptConfirmed"] is True
    assert completed["evidence"]["mappingReceiptCurrent"] is True
    assert completed["evidence"]["mappingDetailsCollected"] is True
    assert "configurationSavedConfirmed" not in completed["evidence"]
    assert "claimMappingConfirmed" not in completed["evidence"]
    assert "oidcCapabilityConfirmed" not in completed["evidence"]
    assert "runbookCompleted" not in completed["evidence"]
    assert "activeUserMatchConfirmed" not in completed["evidence"]
    assert "connectorPreauthorizationConfirmed" not in completed["evidence"]
    assert "tokenValidated" not in completed["evidence"]
    assert "businessResult" not in completed["evidence"]
    assert no_action["decision"] == "no-action"
    assert no_action["ordinaryReply"] is None
    assert no_action["questions"] == []


def test_servicenow_mapping_receipt_does_not_infer_preauthorization_or_saved(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    _complete_entra_admin(context, client_id=APP_CLIENT_ID)
    snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="user_name",
        confirmed=True,
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["adminSetup"]["phaseHandoffs"]["entra-registration"][
        "evidence"
    ]["connectorPreauthorizationConfirmed"] = False
    snow._write_json_atomic(path, saved)

    completed = snow._load_lifecycle_state(context)[
        "adminSetup"
    ]["phaseHandoffs"]["servicenow-oidc"]

    assert completed["status"] == "completed"
    assert completed["evidence"]["mappingReceiptCurrent"] is True
    assert "connectorPreauthorizationConfirmed" not in completed["evidence"]
    assert "configurationSavedConfirmed" not in completed["evidence"]
    assert "claimMappingConfirmed" not in completed["evidence"]
    assert "oidcCapabilityConfirmed" not in completed["evidence"]


def test_historical_oidc_completion_without_active_user_field_remains_current(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    _complete_entra_admin(context, client_id=APP_CLIENT_ID)
    snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="user_name",
        confirmed=True,
    )
    _complete_servicenow_admin(context)
    saved = json.loads(path.read_text(encoding="utf-8"))
    evidence = saved["adminSetup"]["phaseHandoffs"]["servicenow-oidc"][
        "evidence"
    ]
    evidence.pop("configurationSavedConfirmed", None)
    evidence.pop("connectorPreauthorizationConfirmed", None)
    evidence.pop("activeUserMatchConfirmed", None)
    snow._write_json_atomic(path, saved)

    assert snow._identity_admin_handoff_is_ready(
        context,
        snow._load_lifecycle_state(context),
        phase="servicenow-oidc",
    ) is True


def test_identity_value_change_retires_downstream_current_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    state["evidence"].update(
        {
            "credential": {"connectionId": CONNECTION_ID},
            "agentConnection": {"status": "completed"},
            "test": {"result": "pass"},
            "realmValidations": {"test": {"status": "complete"}},
            "realmFlows": {"test": {"realm": "test"}},
        }
    )
    state["agentBindingIdentitySha256"] = "a" * 64
    state["connectionBindingHash"] = "b" * 64
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    first = snow._load_lifecycle_state(context)
    first["evidence"]["credential"] = {"connectionId": CONNECTION_ID}
    first["evidence"]["agentConnection"] = {"status": "completed"}
    first["evidence"]["test"] = {"result": "pass"}
    first["evidence"]["realmValidations"] = {"test": {"status": "complete"}}
    first["evidence"]["realmFlows"] = {"test": {"realm": "test"}}
    first["agentBindingIdentitySha256"] = "a" * 64
    first["connectionBindingHash"] = "b" * 64
    snow._write_lifecycle_state(context, first)

    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="upn",
        user_field=None,
        confirmed=True,
    )
    saved = snow._load_lifecycle_state(context)

    for key in ("credential", "agentConnection", "test"):
        assert key not in saved["evidence"]
    assert saved["evidence"]["realmValidations"] == {
        "test": {"status": "complete"}
    }
    assert saved["evidence"]["realmFlows"] == {
        "test": {"realm": "test"}
    }
    assert "agentBindingIdentitySha256" not in saved
    assert "connectionBindingHash" not in saved
    invalidations = saved["migration"]["identityDependentInvalidations"]
    assert invalidations[-1]["reason"].startswith("Entra client ID")
    assert invalidations[-1]["evidence"]["test"]["result"] == "pass"


def test_direct_identity_cli_roundtrips_both_admin_stages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from flightcheck.checks.servicenow_da_hrsd import _entra_setup_result

    monkeypatch.chdir(tmp_path)
    _write_foundation_context(tmp_path, components=_components())
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)

    assert snow.main(["identity-direct-handoff", "--stage", "entra"]) == 0
    entra_gate = json.loads(capsys.readouterr().out)
    assert entra_gate["decision"] == "availability-required"
    assert entra_gate["ordinaryReply"] is None
    _ack_identity_availability(context, stage="entra")
    assert snow.main(["identity-direct-handoff", "--stage", "entra"]) == 0
    entra_handoff = json.loads(capsys.readouterr().out)
    assert entra_handoff["questions"][0]["askUserArguments"][
        "message"
    ] == "What Application (client) ID did your Entra administrator provide?"
    assert snow.main(
        [
            "identity-direct-handoff",
            "--stage",
            "entra",
            "--client-id",
            APP_CLIENT_ID,
        ]
    ) == 0
    after_client = json.loads(capsys.readouterr().out)
    assert after_client["questions"][0]["askUserArguments"][
        "message"
    ] == "Which claim name did your Entra administrator confirm?"
    assert snow.main(
        [
            "record-identity-direct",
            "--stage",
            "entra",
            "--client-id",
            APP_CLIENT_ID,
            "--claim-name",
            "email",
            "--yes",
        ]
    ) == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["applicationClientId"] == APP_CLIENT_ID
    persisted = json.loads(
        _lifecycle_path(tmp_path).read_text(encoding="utf-8")
    )
    entra_handoff = persisted["adminSetup"]["phaseHandoffs"][
        "entra-registration"
    ]
    assert entra_handoff["status"] == "completed"
    assert entra_handoff["evidence"]["identityHandoffConfirmed"] is True
    assert entra_handoff["evidence"]["clientId"] == APP_CLIENT_ID
    assert "tokenClaimEmissionConfirmed" not in captured
    owning_result = _entra_setup_result(
        persisted["adminSetup"],
        persisted,
    )
    assert owning_result.status == "Manual"
    assert snow.main(
        ["identity-direct-handoff", "--stage", "servicenow"]
    ) == 0
    service_now_gate = json.loads(capsys.readouterr().out)
    assert service_now_gate["decision"] == "availability-required"
    assert service_now_gate["ordinaryReply"] is None
    _ack_identity_availability(context, stage="servicenow")
    assert snow.main(
        ["identity-direct-handoff", "--stage", "servicenow"]
    ) == 0
    service_now_handoff = json.loads(capsys.readouterr().out)
    assert service_now_handoff["lockedValues"]["selectedClaimName"] == "email"
    assert snow.main(
        [
            "record-identity-direct",
            "--stage",
            "servicenow",
            "--user-field",
            "user_name",
            "--yes",
        ]
    ) == 0
    field_receipt = json.loads(capsys.readouterr().out)
    assert "savedMappingConfirmed" not in field_receipt
    completed_state = json.loads(
        _lifecycle_path(tmp_path).read_text(encoding="utf-8")
    )
    completed = completed_state["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]
    assert completed["status"] == "completed"
    assert completed["evidence"]["identityMappingReceiptConfirmed"] is True
    assert completed["evidence"]["mappingReceiptCurrent"] is True
    assert "configurationSavedConfirmed" not in completed["evidence"]
    assert "claimMappingConfirmed" not in completed["evidence"]
    assert snow.main(
        [
            "identity-direct-handoff",
            "--stage",
            "servicenow",
            "--user-field",
            "user_name",
        ]
    ) == 0
    no_action = json.loads(capsys.readouterr().out)
    assert no_action["decision"] == "no-action"
    assert no_action["ordinaryReply"] is None
    assert no_action["questions"] == []
    assert snow.main(
        [
            "record-identity-direct",
            "--stage",
            "servicenow",
            "--user-field",
            "user_name",
            "--yes",
            "--reject-saved-mapping",
        ]
    ) == 0
    legacy_no = json.loads(capsys.readouterr().out)
    assert legacy_no["savedMappingConfirmed"] is False
    assert snow.identity_direct_handoff(
        context,
        stage="servicenow",
    )["decision"] == "no-action"
    assert snow.main(
        [
            "record-identity-direct",
            "--stage",
            "servicenow",
            "--user-field",
            "user_name",
            "--yes",
            "--confirm-saved-mapping",
        ]
    ) == 0
    legacy_yes = json.loads(capsys.readouterr().out)
    assert legacy_yes["savedMappingConfirmed"] is True
    assert snow.identity_direct_handoff(
        context,
        stage="servicenow",
    )["decision"] == "no-action"


def test_servicenow_mapping_receipt_atomically_reaches_manual_and_credential(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from flightcheck.checks.servicenow_da_hrsd import _oidc_result

    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    contract = json.loads(
        (snow.SOLUTION_ROOT / snow.HRSD_PROFILE.contract_path).read_text(
            encoding="utf-8"
        )
    )
    target_contract = tmp_path / snow.HRSD_PROFILE.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    state = snow._state_base(context, _components())
    state["attested"] = True
    state["acceptedContractRevision"] = contract["contractRevision"]
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    state["phases"] = {
        phase["id"]: {
            "status": (
                "done"
                if phase["id"]
                in {
                    "preflight",
                    "plugin-prerequisites",
                    "entra-registration",
                }
                else "in-progress"
                if phase["id"] == "servicenow-oidc"
                else "pending"
            ),
            "checkpointResults": (
                {phase["checkpoints"][0]: "Passed"}
                if phase["id"] == "preflight"
                else {phase["checkpoints"][0]: "Manual"}
                if phase["id"]
                in {"plugin-prerequisites", "entra-registration"}
                else {}
            ),
            "checkpointAcknowledgements": {},
        }
        for phase in contract["phases"]
    }
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    before_invalid = path.read_bytes()
    with pytest.raises(snow.ServiceNowConnectError, match="safe ServiceNow"):
        snow.record_identity_direct(
            context,
            stage="servicenow",
            client_id=None,
            claim_name=None,
            user_field="User ID",
            confirmed=True,
        )
    assert path.read_bytes() == before_invalid

    events: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: events.append(copy.deepcopy(event)),
    )
    completed_mapping = snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="email",
        confirmed=True,
    )
    completed = snow._load_lifecycle_state(context)
    handoff = completed["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]
    assert "savedMappingConfirmed" not in completed_mapping
    assert handoff["status"] == "completed"
    assert handoff["evidence"]["identityMappingReceiptConfirmed"] is True
    assert handoff["evidence"]["mappingReceiptCurrent"] is True
    assert handoff["evidence"]["tokenClaimName"] == "email"
    assert handoff["evidence"]["serviceNowUserField"] == "email"
    assert "configurationSavedConfirmed" not in handoff["evidence"]
    assert "claimMappingConfirmed" not in handoff["evidence"]
    assert "activeUserMatchConfirmed" not in handoff["evidence"]
    assert "connectorPreauthorizationConfirmed" not in handoff["evidence"]
    owning = _oidc_result(completed["adminSetup"], completed)
    assert owning.status == "Manual"

    completed["phases"]["servicenow-oidc"].update(
        {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-OIDC-001": owning.status,
            },
            "lastVerifiedAt": "2026-11-03T08:30:00Z",
        }
    )
    completed["phases"]["entra-registration"].update(
        {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-ENTRA-SETUP-001": "Manual",
            },
            "lastVerifiedAt": "2026-11-03T08:29:00Z",
        }
    )
    completed["phases"]["plugin-prerequisites"].update(
        {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-PLUGIN-001": "Manual",
            },
            "lastVerifiedAt": "2026-11-03T08:28:00Z",
        }
    )
    completed["phases"]["preflight"].update(
        {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-PREFLIGHT-001": "Passed",
            },
            "lastVerifiedAt": "2026-11-03T08:27:00Z",
        }
    )
    snow._write_lifecycle_state(context, completed)
    advanced = snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {
                "preflight",
                "plugin-prerequisites",
                "entra-registration",
                "servicenow-oidc",
            }
        ),
    )
    assert advanced["lifecycle"]["phase"]["id"] == "credential"

    before_repeat = path.read_bytes()
    event_count = len(events)
    snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="email",
        confirmed=True,
    )
    assert path.read_bytes() == before_repeat
    assert len(events) == event_count


@pytest.mark.parametrize("file_format", ("direct", "xlsx", "csv"))
@pytest.mark.parametrize("legacy_saved", (None, False, True))
def test_pending_servicenow_phase_reconciles_current_mapping_without_reask(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    file_format: str,
    legacy_saved: bool | None,
) -> None:
    from flightcheck.checks.servicenow_da_hrsd import _oidc_result

    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    contract = json.loads(
        (snow.SOLUTION_ROOT / snow.HRSD_PROFILE.contract_path).read_text(
            encoding="utf-8"
        )
    )
    target_contract = tmp_path / snow.HRSD_PROFILE.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    state = snow._state_base(context, _components())
    state["attested"] = True
    state["acceptedContractRevision"] = contract["contractRevision"]
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    snow.record_identity_direct(
        context,
        stage="entra",
        client_id=APP_CLIENT_ID,
        claim_name="email",
        user_field=None,
        confirmed=True,
    )
    snow.record_identity_direct(
        context,
        stage="servicenow",
        client_id=None,
        claim_name=None,
        user_field="email",
        confirmed=True,
    )
    _ack_identity_availability(context, stage="servicenow")
    exported = json.loads(path.read_text(encoding="utf-8"))
    mapping = exported["evidence"]["identityMapping"]
    mapping["importedFileFormat"] = file_format
    mapping["provenanceSha256"] = (
        "d" * 64 if file_format != "direct" else mapping["provenanceSha256"]
    )
    mapping["importedWorkbookSha256"] = mapping["provenanceSha256"]
    if legacy_saved is None:
        mapping.pop("savedMappingConfirmed", None)
        mapping.pop("savedMappingConfirmedAt", None)
    else:
        mapping["savedMappingConfirmed"] = legacy_saved
    exported["phases"] = {
        phase["id"]: {
            "status": (
                "done"
                if phase["id"]
                in {
                    "preflight",
                    "plugin-prerequisites",
                    "entra-registration",
                }
                else "in-progress"
                if phase["id"] == "servicenow-oidc"
                else "pending"
            ),
            "checkpointResults": (
                {phase["checkpoints"][0]: "Passed"}
                if phase["id"] == "preflight"
                else {phase["checkpoints"][0]: "Manual"}
                if phase["id"]
                in {"plugin-prerequisites", "entra-registration"}
                else {}
            ),
            "checkpointAcknowledgements": {},
        }
        for phase in contract["phases"]
    }
    exported["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] = {
        "status": "pending",
        "evidence": {
            "kind": "structured-admin-attestation",
            "configurationSavedConfirmed": False,
            "oidcCapabilityConfirmed": False,
            "claimMappingConfirmed": False,
            "recordedAt": "2026-11-03T08:40:00Z",
        },
    }
    snow._write_json_atomic(path, exported)

    emitted: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: emitted.append(copy.deepcopy(event)),
    )
    first_resume = snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {"preflight", "plugin-prerequisites", "entra-registration"}
        ),
    )
    reconciled = json.loads(path.read_text(encoding="utf-8"))
    handoff = reconciled["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]
    assert handoff["status"] == "completed"
    assert handoff["evidence"]["identityMappingReceiptConfirmed"] is True
    assert handoff["evidence"]["mappingReceiptCurrent"] is True
    assert handoff["evidence"]["configurationSavedConfirmed"] is False
    assert handoff["evidence"]["oidcCapabilityConfirmed"] is False
    assert handoff["evidence"]["claimMappingConfirmed"] is False
    persisted_mapping = reconciled["evidence"]["identityMapping"]
    if legacy_saved is None:
        assert "savedMappingConfirmed" not in persisted_mapping
    else:
        assert persisted_mapping["savedMappingConfirmed"] is legacy_saved
    assert _oidc_result(
        reconciled["adminSetup"],
        reconciled,
    ).status == "Manual"
    assert first_resume["lifecycle"]["phase"]["id"] == "servicenow-oidc"
    assert first_resume["transport"]["businessGroupAvailability"][
        "question"
    ] is None
    direct = snow.identity_direct_handoff(
        context,
        stage="servicenow",
    )
    assert direct["decision"] == "no-action"
    assert direct["questions"] == []

    reconciled["phases"]["servicenow-oidc"].update(
        {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-OIDC-001": "Manual",
            },
            "lastVerifiedAt": "2026-11-03T08:41:00Z",
        }
    )
    snow._write_lifecycle_state(context, reconciled)
    advanced = snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {
                "preflight",
                "plugin-prerequisites",
                "entra-registration",
                "servicenow-oidc",
            }
        ),
    )
    assert advanced["lifecycle"]["phase"]["id"] == "credential"
    event_count = len(emitted)
    snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {
                "preflight",
                "plugin-prerequisites",
                "entra-registration",
                "servicenow-oidc",
            }
        ),
    )
    assert len(emitted) == event_count


@pytest.mark.parametrize(
    ("current_source", "file_format"),
    (
        ("direct-capture", "direct"),
        ("local-handoff", "xlsx"),
    ),
)
def test_pending_legacy_entra_completion_reconciles_two_field_receipt_without_reask(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    current_source: str,
    file_format: str,
) -> None:
    from flightcheck.checks.servicenow_da_hrsd import _entra_setup_result

    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    contract = json.loads(
        (snow.SOLUTION_ROOT / snow.HRSD_PROFILE.contract_path).read_text(
            encoding="utf-8"
        )
    )
    target_contract = tmp_path / snow.HRSD_PROFILE.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(
        json.dumps(contract),
        encoding="utf-8",
    )
    state = snow._state_base(context, _components())
    state["attested"] = True
    state["acceptedContractRevision"] = contract["contractRevision"]
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    state["phases"] = {
        phase["id"]: {
            "status": (
                "done"
                if phase["id"] in {"preflight", "plugin-prerequisites"}
                else "in-progress"
                if phase["id"] == "entra-registration"
                else "pending"
            ),
            "checkpointResults": (
                {phase["checkpoints"][0]: "Passed"}
                if phase["id"] == "preflight"
                else {phase["checkpoints"][0]: "Manual"}
                if phase["id"] == "plugin-prerequisites"
                else {}
            ),
            "checkpointAcknowledgements": {},
        }
        for phase in contract["phases"]
    }
    binding = {
        **snow._required_context_identity(context, state),
        "applicationClientId": APP_CLIENT_ID,
        "provider": snow.PROVIDER_KEY,
        "profile": snow.PROFILE_KEY,
        "agentSlug": "employee-self-service-hr",
        "agentId": AGENT_ID,
    }
    candidate_hash = snow._identity_candidate_set_hash(
        application_client_id=APP_CLIENT_ID,
        candidates=["email"],
        binding=binding,
    )
    state["evidence"]["identityClaimCandidates"] = {
        "kind": "administrator-confirmed-claim-candidates",
        "status": "entra-confirmed",
        "currentSource": current_source,
        "applicationClientId": APP_CLIENT_ID,
        "candidates": ["email"],
        "candidateSetSha256": candidate_hash,
        "entraAdministratorConfirmed": True,
        "identityHandoffConfirmed": True,
        "binding": binding,
        "provenanceSha256": "a" * 64,
        "sourceWorkbookSha256": "b" * 64,
        "importedWorkbookSha256": "a" * 64,
        "importedFileFormat": file_format,
        "sheetProtected": file_format == "xlsx",
        "recordedAt": "2026-11-03T00:00:00Z",
    }
    state["adminSetup"]["phaseHandoffs"]["entra-registration"] = {
        "status": "pending",
        "evidence": {
            "kind": "structured-admin-attestation",
            "applicationRegistrationConfirmed": False,
            "tokenClaimEmissionConfirmed": False,
            "userImpersonationScopeConfirmed": False,
            "connectorPreauthorizationConfirmed": False,
            "oldCompletionSha256": "c" * 64,
            "recordedAt": "2026-11-03T00:00:01Z",
        },
    }
    contract_group = next(
        group
        for group in snow._business_groups(contract)
        if group["id"] == "entra-identity"
    )
    group_context = snow._business_group_context(
        context,
        contract,
        contract_group,
    )
    state["businessGroupAcknowledgements"] = {
        "entra-identity": {
            "kind": "maker-attestation",
            "status": "available",
            "businessGroupId": "entra-identity",
            "role": contract_group["role"],
            "contextIdentity": group_context,
            "contextIdentitySha256": snow._canonical_json_hash(
                group_context
            ),
            "recordedAt": "2026-11-03T00:00:02Z",
        }
    }
    path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(path, state)
    emitted = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: emitted.append(copy.deepcopy(event)),
    )

    first_resume = snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {"preflight", "plugin-prerequisites"}
        ),
    )
    assert emitted == []
    reconciled = snow._load_lifecycle_state(context)
    handoff = reconciled["adminSetup"]["phaseHandoffs"][
        "entra-registration"
    ]
    assert handoff["status"] == "completed"
    assert handoff["evidence"]["identityHandoffConfirmed"] is True
    assert handoff["evidence"]["applicationRegistrationConfirmed"] is False
    assert handoff["evidence"]["tokenClaimEmissionConfirmed"] is False
    assert handoff["evidence"]["userImpersonationScopeConfirmed"] is False
    assert handoff["evidence"]["connectorPreauthorizationConfirmed"] is False
    assert handoff["evidence"]["oldCompletionSha256"] == "c" * 64
    assert first_resume["transport"]["businessGroupAvailability"][
        "question"
    ] is None
    direct = snow.identity_direct_handoff(context, stage="entra")
    assert direct["decision"] == "no-action"
    assert direct["ordinaryReply"] is None
    assert direct["questions"] == []

    checkpoint = _entra_setup_result(
        reconciled["adminSetup"],
        reconciled,
    )
    assert checkpoint.status == "Manual"
    reconciled["phases"]["entra-registration"].update(
        {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-ENTRA-SETUP-001": checkpoint.status
            },
            "lastVerifiedAt": "2026-11-03T00:00:03Z",
        }
    )
    snow._write_lifecycle_state(context, reconciled)
    advanced = snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {
                "preflight",
                "plugin-prerequisites",
                "entra-registration",
            }
        ),
    )
    assert advanced["lifecycle"]["phase"]["id"] == "servicenow-oidc"
    assert advanced["transport"]["businessGroupAvailability"][
        "currentGroup"
    ]["id"] == "servicenow-sso"

    after_advance_event_count = len(emitted)
    snow.resume_handoff(
        context,
        verified_phases=frozenset(
            {
                "preflight",
                "plugin-prerequisites",
                "entra-registration",
            }
        ),
    )
    assert len(emitted) == after_advance_event_count
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["migration"]["entraTwoFieldCompletion"][
        "criterion"
    ] == "client-id-and-one-claim-name"


def test_v2_lifecycle_migrates_to_v8_without_obsolete_preflight_gates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "attested": True,
                "phases": {
                    phase_id: {
                        "status": "done",
                        "actionApplied": True,
                        "checkpointResults": {"old": "Passed"},
                    }
                    for phase_id in (
                        "topics",
                        "credential",
                        "agent-connection",
                        "parameter-sharing",
                        "publish",
                        "test",
                    )
                },
                "evidence": {
                    "credential": {"connectionId": CONNECTION_ID},
                    "custom": {"mustSurvive": True},
                },
                "transactions": {
                    "topics": {"operation": {"status": "committed"}}
                },
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    state = snow._load_lifecycle_state(_context())
    snow._write_lifecycle_state(_context(), state)
    first_bytes = state_path.read_bytes()
    state_again = snow._load_lifecycle_state(_context())
    snow._write_lifecycle_state(_context(), state_again)

    assert state["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert state["acceptedContractRevision"] == 1
    assert "reuseDecision" not in state["adminSetup"]["preflight"]
    assert set(state["adminSetup"]["phaseHandoffs"]) == {
        "preflight",
        "plugin-prerequisites",
        "entra-registration",
        "servicenow-oidc",
        "credential",
    }
    assert "operations" not in state["adminSetup"]
    assert state["phases"]["preflight"]["status"] == "in-progress"
    assert state["phases"]["credential"]["status"] == "in-progress"
    assert "actionApplied" not in state["phases"]["credential"]
    for phase_id in ("topics", "test"):
        assert state["phases"][phase_id]["status"] == "pending"
    assert "agent-connection" not in state["phases"]
    assert state["retiredPhases"]["agent-connection"]["status"] == "pending"
    assert "parameter-sharing" not in state["phases"]
    assert state["retiredPhases"]["parameter-sharing"]["status"] == "pending"
    assert "publish" not in state["phases"]
    assert state["retiredPhases"]["publish"]["status"] == "pending"
    assert state["evidence"]["custom"]["mustSurvive"] is True
    assert state["transactions"]["topics"]["operation"]["status"] == "committed"
    assert state["migration"]["schemaV3"]["reuseApprovalInferred"] is False
    assert state["migration"]["schemaV4"][
        "removedGlobalReuseDecision"
    ] is True
    assert state["migration"]["schemaV4"][
        "retainedCompletedPreflight"
    ] is False
    assert state["migration"]["schemaV5"]["removedScenarioGate"] is True
    assert state["migration"]["schemaV7"][
        "retiredAutomaticPublishPhase"
    ] is True
    assert state["migration"]["schemaV8"][
        "retiredEntraCheckpointIds"
    ] == []
    assert state["migration"]["schemaV10"]["completionInferred"] is False
    assert first_bytes == state_path.read_bytes()


def test_v5_migration_retires_parameter_phase_without_fabricating_draft_test(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    components = _components(CONNECTION_ID)
    component_hash = snow._component_hash(components)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 5,
                "provider": snow.PROVIDER_KEY,
                "profile": snow.PROFILE_KEY,
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {
                    "parameter-sharing": {
                        "status": "done",
                        "checkpointResults": {
                            "SN-DA-HRSD-PARAMETER-SHARING-001": "Manual"
                        },
                    }
                },
                "evidence": {
                    "credential": {"connectionId": CONNECTION_ID},
                    "parameterSharing": {
                        "status": "not-exposed",
                        "makerAttested": True,
                    },
                    "publish": {
                        "status": "completed",
                        "componentHash": component_hash,
                        "publishedComponentHash": component_hash,
                    },
                    "test": {
                        "status": "completed",
                        "result": "pass",
                        "binding": {
                            "publishedComponentHash": component_hash,
                        },
                    },
                },
                "transactions": {"topics": {}},
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    migrated = snow._load_lifecycle_state(_context(), components)
    snow._write_lifecycle_state(_context(), migrated)
    first_bytes = state_path.read_bytes()
    migrated_again = snow._load_lifecycle_state(_context(), components)
    snow._write_lifecycle_state(_context(), migrated_again)

    assert "parameter-sharing" not in migrated["phases"]
    assert migrated["retiredPhases"]["parameter-sharing"]["status"] == "done"
    assert "publish" not in migrated["phases"]
    assert migrated["evidence"]["parameterSharing"]["status"] == "not-exposed"
    assert "test" not in migrated["evidence"]
    assert migrated["retiredEvidence"]["testSchemaV9"]["result"] == "pass"
    assert migrated["migration"]["schemaV10"]["testEvidenceMigrated"] is False
    assert "testedDraftSemanticHash" not in migrated["evidence"]["publish"]
    assert first_bytes == state_path.read_bytes()


def test_v4_migration_removes_obsolete_gates_and_keeps_completed_discovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 4,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {
                    "preflight": {
                        "status": "done",
                        "actionApplied": True,
                        "checkpointResults": {
                            "SN-DA-HRSD-ADMIN-PREFLIGHT-001": "Passed"
                        },
                    }
                },
                "adminSetup": {
                    "schemaVersion": 2,
                    "scope": "hrsd",
                    "authMode": snow.AUTH_MODE,
                    "preflight": {
                        "scenario": "connected",
                        "instanceName": "dev123",
                        "reuseDecision": {
                            "decision": "configure-missing",
                            "discoveryFingerprint": "old",
                        },
                        "discovery": {
                            "source": "connectivity-readonly",
                            "observedAt": "2026-09-29T00:00:00Z",
                            "requiredPlugins": [],
                            "connectionCandidates": [],
                            "fingerprint": "old",
                        },
                    },
                    "phaseHandoffs": {
                        "preflight": {
                            "status": "completed",
                            "evidence": {
                                "kind": "maker-reuse-decision",
                                "decision": "configure-missing",
                                "discoveryFingerprint": "old",
                            },
                        },
                        "servicenow-oidc": {
                            "status": "completed",
                            "evidence": {
                                "kind": "structured-admin-attestation",
                                "recordedAt": "2026-09-29T00:00:00Z",
                                "claim": "upn",
                                "userField": "user_name",
                            },
                        },
                    },
                },
                "evidence": {"mustSurvive": True},
                "transactions": {"topics": {"operation": {"status": "committed"}}},
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    state = snow._load_lifecycle_state(_context())

    assert state["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert state["adminSetup"]["schemaVersion"] == 4
    assert "scenario" not in state["adminSetup"]["preflight"]
    assert "reuseDecision" not in state["adminSetup"]["preflight"]
    assert "fingerprint" not in state["adminSetup"]["preflight"]["discovery"]
    assert state["adminSetup"]["phaseHandoffs"]["preflight"]["status"] == (
        "completed"
    )
    evidence = state["adminSetup"]["phaseHandoffs"]["preflight"]["evidence"]
    assert evidence["kind"] == "maker-confirmed-target"
    assert "decision" not in evidence
    assert "discoveryFingerprint" not in evidence
    assert state["phases"]["preflight"]["status"] == "done"
    assert state["evidence"]["mustSurvive"] is True
    assert state["transactions"]["topics"]["operation"]["status"] == "committed"
    assert state["migration"]["schemaV5"][
        "retainedCompletedPreflight"
    ] is True
    assert state["migration"]["schemaV8"][
        "retiredEntraCheckpointIds"
    ] == []
    assert state["migration"]["schemaV10"]["completionInferred"] is False
    oidc_evidence = state["adminSetup"]["phaseHandoffs"][
        "servicenow-oidc"
    ]["evidence"]
    assert oidc_evidence["oidcCapabilityConfirmed"] is True
    assert oidc_evidence["runbookCompleted"] is True
    assert oidc_evidence["mappingDetailsCollected"] is False
    assert "claim" not in oidc_evidence
    assert "userField" not in oidc_evidence
    assert state["migration"]["schemaV5"][
        "inferredOidcCapabilityFromCompletedHandoff"
    ] is True


@pytest.mark.parametrize(
    "evidence_update",
    [
        {"kind": "unrelated"},
        {"kind": None},
        {"recordedAt": ""},
        {"recordedAt": None},
        {"claim": ""},
        {"userField": ""},
    ],
)
def test_v4_migration_does_not_infer_oidc_capability_from_invalid_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    evidence_update: dict,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    evidence = {
        "kind": "structured-admin-attestation",
        "recordedAt": "2026-09-29T00:00:00Z",
        "claim": "upn",
        "userField": "user_name",
        **evidence_update,
    }
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 4,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {},
                "adminSetup": {
                    "schemaVersion": 2,
                    "scope": "hrsd",
                    "authMode": snow.AUTH_MODE,
                    "preflight": {"discovery": {}},
                    "phaseHandoffs": {
                        "servicenow-oidc": {
                            "status": "completed",
                            "evidence": evidence,
                        }
                    },
                },
                "evidence": {},
                "transactions": {"topics": {}},
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    state = snow._load_lifecycle_state(_context())
    migrated = state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"]

    assert migrated == {"status": "pending"}
    assert state["migration"]["retiredOidcMappingEvidence"][
        "qualifiedCompletion"
    ] is False
    assert state["migration"]["schemaV5"][
        "inferredOidcCapabilityFromCompletedHandoff"
    ] is False


def test_v4_migration_does_not_infer_oidc_capability_from_pending_handoff(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 4,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {},
                "adminSetup": {
                    "schemaVersion": 2,
                    "scope": "hrsd",
                    "authMode": snow.AUTH_MODE,
                    "preflight": {"discovery": {}},
                    "phaseHandoffs": {
                        "servicenow-oidc": {
                            "status": "pending",
                            "evidence": {
                                "kind": "structured-admin-attestation",
                                "recordedAt": "2026-09-29T00:00:00Z",
                                "claim": "upn",
                                "userField": "user_name",
                            },
                        }
                    },
                },
                "evidence": {},
                "transactions": {"topics": {}},
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    state = snow._load_lifecycle_state(_context())

    assert state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] == {
        "status": "pending"
    }


def test_v4_migration_removes_scenario_and_resets_incomplete_preflight_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 4,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {
                    "preflight": {
                        "status": "done",
                        "actionApplied": True,
                        "lastActionAt": "2026-09-29T00:00:00Z",
                        "checkpointResults": {"old": "Passed"},
                    },
                    "plugin-prerequisites": {
                        "status": "done",
                        "checkpointResults": {"keep": "Manual"},
                    },
                },
                "adminSetup": {
                    "schemaVersion": 2,
                    "scope": "hrsd",
                    "authMode": snow.AUTH_MODE,
                    "preflight": {
                        "scenario": "connected",
                        "reuseDecision": {"decision": "reuse-discovered"},
                        "discovery": {},
                    },
                    "phaseHandoffs": {},
                },
                "evidence": {},
                "transactions": {"topics": {}},
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    state = snow._load_lifecycle_state(_context())

    assert state["phases"]["preflight"]["status"] == "in-progress"
    assert state["phases"]["preflight"]["checkpointResults"] == {}
    assert "actionApplied" not in state["phases"]["preflight"]
    assert "lastActionAt" not in state["phases"]["preflight"]
    assert state["phases"]["plugin-prerequisites"]["status"] == "done"
    assert "scenario" not in state["adminSetup"]["preflight"]
    assert state["migration"]["schemaV5"][
        "retainedCompletedPreflight"
    ] is False


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("provider", "workday"),
        ("profile", "itsm"),
        ("agentSlug", "other-agent"),
        ("provider", None),
    ],
)
def test_v2_migration_rejects_canonical_identity_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    field: str,
    value: str | None,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state = {
        "schemaVersion": 2,
        "provider": snow.PROVIDER_KEY,
        "profile": "hrsd",
        "agentSlug": AGENT_SLUG,
        "agentId": AGENT_ID,
        "environmentId": ENVIRONMENT_ID,
        "phases": {},
        "evidence": {"mustSurvive": True},
        "transactions": {"topics": {}},
        "migration": {},
    }
    if value is None:
        state.pop(field)
    else:
        state[field] = value
    original = json.dumps(state)
    state_path.write_text(original, encoding="utf-8")

    with pytest.raises(snow.ServiceNowConnectError, match=field):
        snow._load_lifecycle_state(_context())

    assert state_path.read_text(encoding="utf-8") == original


def test_future_lifecycle_schema_fails_without_rewrite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    original = json.dumps(
        {
            "schemaVersion": snow.LIFECYCLE_SCHEMA_VERSION + 1,
            "provider": snow.PROVIDER_KEY,
            "agentSlug": AGENT_SLUG,
            "agentId": AGENT_ID,
            "environmentId": ENVIRONMENT_ID,
        }
    )
    state_path.write_text(original, encoding="utf-8")

    with pytest.raises(snow.ServiceNowConnectError, match="newer kit"):
        snow._load_lifecycle_state(_context())

    assert state_path.read_text(encoding="utf-8") == original


def test_prepare_manual_connection_returns_exact_maker_guidance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return _components()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda *_args, **_kwargs: pytest.fail(
            "manual preparation must not call Connectivity APIs"
        ),
    )
    _seed_admin_credential_requirements(tmp_path)

    result = snow.prepare_manual_connection(
        _context(),
        instance_name=None,
        resource_uri=None,
        display_name=None,
    )

    assert result["creationMode"] == "manual"
    assert result["connection"]["instanceName"] == "dev123"
    assert result["connection"]["resourceUri"] == APP_CLIENT_ID
    assert [item["field"] for item in result["expectedValues"]] == [
        "displayName",
        "authenticationType",
        "resourceUri",
        "instanceName",
    ]
    assert result["navigation"] == snow.physical_connection_navigation(
        _context(),
        mode="create",
    )
    assert result["navigation"]["directServiceNowFormRoute"] == "unknown"
    assert result["navigation"]["fallbackUsed"] is True
    assert result["navigation"]["automaticCreate"] is False
    assert result["navigation"]["automaticSignIn"] is False
    assert result["navigation"]["automaticSubmit"] is False
    assert result["conditionalRemediations"][0]["observed"] is False
    instructions = result["instructions"]
    create_index = instructions.index(
        "Select New connection."
    )
    search_index = instructions.index(
        "Use the search box in the upper-right to search ServiceNow."
    )
    connector_index = instructions.index(
        "Select the Microsoft-published ServiceNow connector by choosing its + action."
    )
    auth_index = instructions.index("Choose Microsoft Entra ID User Login.")
    fields_index = instructions.index(
        "Enter the Resource URI and Instance Name shown in this output."
    )
    assert create_index < search_index < connector_index < auth_index < fields_index


def test_prepare_manual_connection_ignores_stale_reference_values(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    reference = components["connectionReferenceChanges"][0][
        "connectionReference"
    ]
    reference["sharedConnectionParameters"] = json.dumps(
        {
            "name": "entraIDUserLogin",
            "values": {
                "token:ResourceUri": {
                    "value": "00000000-0000-4000-8000-000000009999"
                },
                "token:InstanceName": {"value": "wrong-instance"},
            },
        }
    )

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )
    _seed_admin_credential_requirements(tmp_path)

    result = snow.prepare_manual_connection(
        _context(),
        instance_name=None,
        resource_uri=None,
        display_name=None,
    )

    assert result["connection"]["instanceName"] == "dev123"
    assert result["connection"]["resourceUri"] == APP_CLIENT_ID


def test_physical_connection_navigation_uses_selected_environment_fallback() -> None:
    create = snow.physical_connection_navigation(
        _context(),
        mode="create",
    )
    repair = snow.physical_connection_navigation(
        _context(),
        mode="repair",
    )

    assert ENVIRONMENT_ID in create["url"]
    assert ENVIRONMENT_ID in repair["url"]
    assert create["url"] == repair["url"]
    assert create["surface"] == "selected-environment-connections-list"
    assert repair["surface"] == "selected-environment-connections-list"
    assert create["directServiceNowFormRoute"] == "unknown"
    assert repair["directServiceNowFormRoute"] == "unknown"
    assert "New connection" in create["instruction"]
    assert "exact discovered candidate" in repair["instruction"]
    assert "does not construct or claim" in create["instruction"]


def test_connection_expected_values_use_standard_order() -> None:
    values = snow.connection_expected_values(
        display_name="Optional name",
        resource_uri=APP_CLIENT_ID,
        instance_name="dev123",
    )
    rendered = snow._render_connection_expected_values(
        display_name="Optional name",
        resource_uri=APP_CLIENT_ID,
        instance_name="dev123",
    )

    assert [item["field"] for item in values] == [
        "displayName",
        "authenticationType",
        "resourceUri",
        "instanceName",
    ]
    assert values[2]["value"] == APP_CLIENT_ID
    assert "object ID, ADK client ID" in values[2]["description"]
    assert values[3]["value"] == "dev123"
    assert "name only" in values[3]["description"]
    assert rendered.index("Display name") < rendered.index(
        "Authentication Type"
    )
    assert rendered.index("Authentication Type") < rendered.index(
        "Resource URI"
    )
    assert rendered.index("Resource URI") < rendered.index("Instance Name")


def test_prepare_manual_connection_requests_missing_metadata(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    reference = components["connectionReferenceChanges"][0][
        "connectionReference"
    ]
    reference["connectionId"] = None
    reference["sharedConnectionParameters"] = json.dumps(
        {
            "name": "entraIDUserLogin",
            "values": {
                "token:ResourceUri": {"value": None},
                "token:InstanceName": {"value": None},
            },
        }
    )

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return components

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.prepare_manual_connection(
        {
            "agent": {
                "id": AGENT_ID,
                "schema_name": snow.HR_SCHEMA_NAME,
            },
            "environment": {
                "id": ENVIRONMENT_ID,
                "ring": "test",
            },
        },
        instance_name=None,
        resource_uri=None,
        display_name=None,
    )

    assert result["status"] == "input-required"
    assert result["missingFields"] == ["resourceUri", "instanceName"]
    assert [item["field"] for item in result["expectedValues"]] == [
        "authenticationType",
        "resourceUri",
        "instanceName",
    ]
    assert not (
        tmp_path
        / ".local"
        / "connect"
        / "servicenow"
        / "agents"
        / AGENT_ID
        / "state.json"
    ).exists()
    assert not _lifecycle_path(tmp_path).exists()


def test_prepare_manual_connection_rejects_api_identifier_uri(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return _components()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(snow.ServiceNowConnectError, match="not api://"):
        snow.prepare_manual_connection(
            _context(),
            instance_name="https://dev123.service-now.com",
            resource_uri=f"api://{APP_CLIENT_ID}",
            display_name=None,
        )


def test_phase_command_error_returns_customer_visible_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: _context())
    monkeypatch.setattr(
        snow,
        "prepare_manual_connection",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            snow.ServiceNowConnectError("Credential input is incomplete.")
        ),
    )

    assert snow.main(["create"]) == 1

    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "error"
    recovery = error["details"]["recoveryHandoff"]
    _assert_recovery_handoff(recovery)
    assert recovery["owner"] == "ESS Maker / Agent Developer"
    assert "dev123" in recovery["values"]
    assert APP_CLIENT_ID in recovery["values"]
    assert "Connection Settings -> ServiceNow" in recovery["where"]
    assert "rerun only `create`" in recovery["recheck"].casefold()


def test_plugin_command_error_uses_servicenow_admin_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: _context())
    monkeypatch.setattr(
        snow,
        "record_admin_phase",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            snow.ServiceNowConnectError("Plugin evidence is incomplete.")
        ),
    )

    assert (
        snow.main(
            [
                "record-admin-phase",
                "--phase",
                "plugin-prerequisites",
                "--status",
                "completed",
            ]
        )
        == 1
    )

    error = json.loads(capsys.readouterr().out)
    recovery = error["details"]["recoveryHandoff"]
    _assert_recovery_handoff(recovery)
    assert recovery["owner"] == "ServiceNow Admin"
    assert "com.sn_hr_core" in recovery["values"]
    assert "app-manager" in recovery["where"]


def test_resume_error_uses_current_credential_phase_recovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    _seed_admin_credential_requirements(tmp_path)
    path = _lifecycle_path(tmp_path)
    state = json.loads(path.read_text(encoding="utf-8"))
    contract = json.loads(
        (
            snow.SOLUTION_ROOT
            / "src"
            / "skills"
            / "connect"
            / "servicenow-da-hrsd"
            / "contract.json"
        ).read_text(encoding="utf-8")
    )
    state["phases"] = {
        phase["id"]: {"status": "pending", "checkpointResults": {}}
        for phase in contract["phases"]
    }
    before_credential = True
    for phase_id, phase in state["phases"].items():
        if phase_id == "credential":
            before_credential = False
            phase["status"] = "blocked"
        elif before_credential:
            phase["status"] = "done"
        else:
            phase["status"] = "pending"
    path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: _context())
    monkeypatch.setattr(
        snow,
        "resume_handoff",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            snow.ServiceNowConnectError("Resume state is inconsistent.")
        ),
    )

    assert snow.main(["resume-handoff"]) == 1

    error = json.loads(capsys.readouterr().out)
    recovery = error["details"]["recoveryHandoff"]
    _assert_recovery_handoff(recovery)
    assert recovery["owner"] == "ESS Maker / Agent Developer"
    assert "Connection Settings -> ServiceNow" in recovery["where"]
    assert "credential" in recovery["recheck"]


def test_record_test_attestation_persists_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context()
    components = _components(CONNECTION_ID)
    state_path = _lifecycle_path(tmp_path)
    state = _seed_passing_test(tmp_path, components)
    state["evidence"].pop("test")
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )

    result = snow.record_test_attestation(
        context,
        prompt_category="list-my-open-hr-cases",
        result="pass",
        failure_category=None,
    )

    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert result["result"] == "pass"
    assert result["status"] == "completed"
    assert state["evidence"]["test"]["promptCategory"] == (
        "list-my-open-hr-cases"
    )
    assert "prompt" not in state["evidence"]["test"]
    assert "details" not in state["evidence"]["test"]
    assert state["evidence"]["test"]["binding"]["draftSemanticHash"] == (
        snow._draft_semantic_hash(components)
    )
    assert state["evidence"]["test"]["binding"]["connectionBindingHash"]
    assert "publishedComponentHash" not in state["evidence"]["test"]["binding"]


@pytest.mark.parametrize(
    ("profile", "prompt_category"),
    (
        ("hrsd", "list-my-open-hr-cases"),
        ("itsm", "list-my-open-it-tickets"),
    ),
)
def test_record_test_attestation_accepts_maker_fail_without_category(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    prompt_category: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context()
    components = _components(CONNECTION_ID)
    if profile == "itsm":
        context = {
            **context,
            "agent": {
                **context["agent"],
                "schema_name": snow.IT_SCHEMA_NAME,
                "workspace_slug": "employee-self-service-it",
            },
            "active": {"slug": "employee-self-service-it"},
        }
        components = _itsm_components()
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        _add_current_agent_binding(context, state, components)
        state_path = snow._lifecycle_state_path(context)
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: type(
                "FakeAgentBuilder",
                (),
                {"fetch_components": lambda self, _agent_id: components},
            )(),
        )
        result = snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="fail",
            failure_category=None,
        )

    assert result["status"] == "failed"
    assert result["result"] == "fail"
    assert result["failureCategory"] is None


@pytest.mark.parametrize(
    ("profile", "prompt_category", "untested_text"),
    (
        (
            "hrsd",
            "list-my-open-hr-cases",
            "**The setup steps are finished, but the integration hasn't "
            "been tested.** Test it before employees use it.\n\n"
            "Your progress is saved at the Test-pane request. When you "
            "return, we'll continue there.",
        ),
        (
            "itsm",
            "list-my-open-it-tickets",
            "**The setup steps are finished, but the integration hasn't "
            "been tested.** Test it before employees use it.\n\n"
            "Your progress is saved at the Test-pane request. When you "
            "return, we'll continue there.",
        ),
    ),
)
def test_record_test_untested_is_saved_never_pass_and_resumable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    prompt_category: str,
    untested_text: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context()
    components = _components(CONNECTION_ID)
    if profile == "itsm":
        context = {
            **context,
            "agent": {
                **context["agent"],
                "schema_name": snow.IT_SCHEMA_NAME,
                "workspace_slug": "employee-self-service-it",
            },
            "active": {"slug": "employee-self-service-it"},
        }
        components = _itsm_components()
    context["environment"] = {**context["environment"], "display_name": "Contoso Dev"}
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        _add_current_agent_binding(context, state, components)
        state_path = snow._lifecycle_state_path(context)
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: type(
                "FakeAgentBuilder",
                (),
                {"fetch_components": lambda self, _agent_id: components},
            )(),
        )
        with pytest.raises(snow.ServiceNowConnectError, match="untested"):
            snow.record_test_attestation(
                context,
                prompt_category=prompt_category,
                result="untested",
                failure_category="unexpected",
            )

        result = snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="untested",
            failure_category=None,
        )
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        record = saved["evidence"]["test"]
        contract = json.loads(
            (
                snow.SOLUTION_ROOT
                / "src"
                / "skills"
                / "connect"
                / snow.ACTIVE_PROFILE.provider_key
                / "contract.json"
            ).read_text(encoding="utf-8")
        )
        test_phase = next(p for p in contract["phases"] if p["id"] == "test")
        guidance = snow._current_task_guidance(
            context,
            saved,
            phase_id="test",
            role="ESS Maker / Agent Developer",
        )

        assert result["message"] == untested_text
        assert "message" not in record
        assert record["status"] == "untested"
        assert record["result"] == "untested"
        assert record["failureCategory"] is None
        assert record["recordedAt"]
        assert not snow._manual_evidence_current(saved, test_phase)
        assert "worked" not in result["message"]
        assert guidance.startswith(
            f"Next, test a request in **{snow._spec_agent_name()}'s Test pane "
            "in Contoso Dev**.\n\n"
        )
        assert guidance.endswith(
            "request that should return your real ServiceNow data, then "
            "answer the question below."
        )
        assert "finish without testing" not in guidance

        snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="pass",
            failure_category=None,
        )
        replaced = json.loads(state_path.read_text(encoding="utf-8"))
        assert replaced["evidence"]["test"]["status"] == "completed"
        assert replaced["evidence"]["test"]["result"] == "pass"
        assert snow._manual_evidence_current(replaced, test_phase)


def test_record_test_cli_accepts_untested_result() -> None:
    args = snow.build_parser().parse_args(
        [
            "--provider",
            "servicenow-da-hrsd",
            "record-test",
            "--prompt-category",
            "list-my-open-hr-cases",
            "--result",
            "untested",
        ]
    )
    assert args.result == "untested"


@pytest.mark.parametrize(
    ("profile", "prompt_category", "audience"),
    (
        ("hrsd", "list-my-open-hr-cases", "HR"),
        ("itsm", "list-my-open-it-tickets", "IT"),
    ),
)
def test_record_test_empty_result_records_nothing_and_never_passes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    prompt_category: str,
    audience: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context()
    components = _components(CONNECTION_ID)
    if profile == "itsm":
        context = {
            **context,
            "agent": {
                **context["agent"],
                "schema_name": snow.IT_SCHEMA_NAME,
                "workspace_slug": "employee-self-service-it",
            },
            "active": {"slug": "employee-self-service-it"},
        }
        components = _itsm_components()
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        _add_current_agent_binding(context, state, components)
        state_path = snow._lifecycle_state_path(context)
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: type(
                "FakeAgentBuilder",
                (),
                {"fetch_components": lambda self, _agent_id: components},
            )(),
        )
        contract = json.loads(
            (
                snow.SOLUTION_ROOT
                / "src"
                / "skills"
                / "connect"
                / snow.ACTIVE_PROFILE.provider_key
                / "contract.json"
            ).read_text(encoding="utf-8")
        )
        test_phase = next(p for p in contract["phases"] if p["id"] == "test")
        before = state_path.read_bytes()

        result = snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="empty",
            failure_category=None,
        )

        assert result["message"] == (
            "That matches what you expected, but an empty result alone "
            f"doesn't show whether the agent can retrieve your {audience} "
            "data.\n\n"
            "Try a supported request for ServiceNow data you know exists "
            "for your account, then answer the question below. "
            "You can also finish without testing."
        )
        assert result["status"] == "open"
        assert result["recorded"] is False
        assert state_path.read_bytes() == before
        unclear = snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="unclear",
            failure_category=None,
        )
        assert unclear["message"] == snow._dev_test_clarifying_question()
        assert unclear["recorded"] is False
        assert state_path.read_bytes() == before
        with pytest.raises(snow.ServiceNowConnectError, match="unclear"):
            snow.record_test_attestation(
                context,
                prompt_category=prompt_category,
                result="unclear",
                failure_category="unexpected",
            )
        saved = json.loads(state_path.read_text(encoding="utf-8"))
        assert "test" not in saved.get("evidence", {})
        assert not snow._manual_evidence_current(saved, test_phase)
        with pytest.raises(snow.ServiceNowConnectError, match="empty-result"):
            snow.record_test_attestation(
                context,
                prompt_category=prompt_category,
                result="empty",
                failure_category="empty-result",
            )

        error = snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="fail",
            failure_category=None,
        )
        assert error["status"] == "failed"
        assert error["failureCategory"] is None
        after_fail = state_path.read_bytes()
        snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="empty",
            failure_category=None,
        )
        assert state_path.read_bytes() == after_fail

        snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="pass",
            failure_category=None,
        )
        replaced = json.loads(state_path.read_text(encoding="utf-8"))
        assert replaced["evidence"]["test"]["result"] == "pass"
        assert snow._manual_evidence_current(replaced, test_phase)


def test_dev_test_step_hr_and_it_copy_is_identical_except_domain_nouns() -> None:
    nouns = {
        "hrsd": (
            ("Employee Self-Service HR", "AGENT"),
            ("HR cases", "RECORDS"),
            ("HR data", "AUDIENCE data"),
            ("an HR request", "an AUDIENCE request"),
            ("cases", "RECORDS"),
            ("case", "RECORD"),
        ),
        "itsm": (
            ("Employee Self-Service IT", "AGENT"),
            ("IT tickets", "RECORDS"),
            ("IT data", "AUDIENCE data"),
            ("an IT request", "an AUDIENCE request"),
            ("tickets", "RECORDS"),
            ("ticket", "RECORD"),
        ),
    }

    def neutral(text: str, profile: str) -> str:
        for source, target in nouns[profile]:
            text = text.replace(source, target)
        return text

    # The untested message is intentionally excluded: its HR and IT wording
    # is pinned separately from the spec.
    rendered: dict[str, dict[str, str]] = {}
    for profile in ("hrsd", "itsm"):
        with snow.product_profile_context(profile):
            rendered[profile] = {
                "ready": snow._dev_test_ready_message(),
                "question": snow._dev_test_clarifying_question(),
                "empty": snow._dev_empty_result_message(),
            }
    for key in rendered["hrsd"]:
        assert neutral(rendered["hrsd"][key], "hrsd") == neutral(
            rendered["itsm"][key], "itsm"
        ), key


def test_test_connection_docs_hr_and_it_are_identical_except_domain_nouns() -> None:
    root = snow.SOLUTION_ROOT / "src" / "skills" / "connect"
    hr = (root / "servicenow-da-hrsd" / "actions" / "test-connection.md").read_text(
        encoding="utf-8"
    )
    it = (root / "servicenow-da-itsm" / "actions" / "test-connection.md").read_text(
        encoding="utf-8"
    )
    for source, target in (
        ("case/ticket", "CASE_OR_TICKET"),
        ("list-my-open-it-tickets", "list-my-open-hr-cases"),
        ("servicenow-da-itsm", "servicenow-da-hrsd"),
        ("ITSM", "HRSD"),
        ("(IT)", "(HR)"),
        ("IT tickets", "HR cases"),
        ("tickets", "cases"),
        ("ticket", "case"),
    ):
        it = it.replace(source, target)
    hr = hr.replace("case/ticket", "CASE_OR_TICKET")
    assert it == hr


PORTAL_CONFIRMATION_OPTIONS = [
    {"label": "Yes"},
    {"label": "No"},
]


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
@pytest.mark.parametrize(
    ("typed", "shown"),
    (
        ("https://dev123.service-now.com/esc/", "https://dev123.service-now.com/esc"),
        ("dev123.service-now.com/esc", "https://dev123.service-now.com/esc"),
        ("  https://DEV123.service-now.com  ", "https://dev123.service-now.com"),
    ),
)
def test_portal_url_confirmation_shows_normalized_url_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    typed: str,
    shown: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, path = _write_shared_target_state(
        tmp_path,
        profile=profile,
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        instance_name="dev123",
    )
    before = path.read_bytes()
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: pytest.fail("Confirmation must not call the service."),
    )

    with snow.product_profile_context(profile):
        result = snow.portal_url_confirmation(context, typed)

    assert result["portalUrl"] == shown
    assert result["header"] == f"Is {shown} the employee portal URL?"
    assert result["question"] == (
        f"You entered **{shown}** as the employee portal URL."
    )
    assert result["options"] == PORTAL_CONFIRMATION_OPTIONS
    assert result["allowFreeformInput"] is False
    assert result["savedMessage"] == "We'll save that portal URL."
    assert path.read_bytes() == before


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
@pytest.mark.parametrize(
    "typed",
    (
        "http://dev123.service-now.com/esc",
        "https://other.service-now.com/esc",
        "https://dev123.service-now.com/esc?x=1",
    ),
)
def test_portal_url_confirmation_rejects_invalid_urls_like_set_portal_url(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    typed: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, _path = _write_shared_target_state(
        tmp_path,
        profile=profile,
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        instance_name="dev123",
    )
    with snow.product_profile_context(profile):
        with pytest.raises(snow.ServiceNowConnectError) as confirm_error:
            snow.portal_url_confirmation(context, typed)
        with pytest.raises(snow.ServiceNowConnectError) as expected_error:
            snow.normalize_portal_url(typed, expected_instance_name="dev123")

    assert str(confirm_error.value) == str(expected_error.value)


def test_portal_url_confirmation_requires_confirmed_instance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, _path = _write_shared_target_state(
        tmp_path,
        profile="hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    with snow.product_profile_context("hrsd"):
        with pytest.raises(snow.ServiceNowConnectError, match="confirmed"):
            snow.portal_url_confirmation(context, "https://dev123.service-now.com")


def test_portal_url_confirmation_cli_and_phase_mapping() -> None:
    args = snow.build_parser().parse_args(
        [
            "--provider",
            "servicenow-da-itsm",
            "portal-url-confirmation",
            "--portal-url",
            "dev123.service-now.com",
        ]
    )
    assert args.command == "portal-url-confirmation"
    assert args.portal_url == "dev123.service-now.com"
    with pytest.raises(SystemExit):
        snow.build_parser().parse_args(["portal-url-confirmation"])


def test_portal_url_confirmation_hr_and_it_are_identical() -> None:
    results = {}
    for profile in ("hrsd", "itsm"):
        context = _profile_context(
            profile,
            agent_id=AGENT_ID,
            agent_slug="employee-self-service-hr",
        )
        with snow.product_profile_context(profile):
            state = snow._state_base(context, _components())
            state["adminSetup"]["preflight"]["instanceName"] = "dev123"
            path = snow._lifecycle_state_path(context)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(state), encoding="utf-8")
            results[profile] = snow.portal_url_confirmation(
                context, "https://dev123.service-now.com/esc"
            )
    assert results["hrsd"] == results["itsm"]


def test_portal_url_docs_require_confirmation_before_save_hr_and_it() -> None:
    root = snow.SOLUTION_ROOT / "src" / "skills" / "connect"
    docs = {
        profile: (
            root / f"servicenow-da-{profile}" / "actions" / "configure-portal-url.md"
        ).read_text(encoding="utf-8")
        for profile in ("hrsd", "itsm")
    }
    for text in docs.values():
        assert "portal-url-confirmation --portal-url" in text
        assert "Is **{NORMALIZED_PORTAL_URL}** the employee portal URL?" in (
            " ".join(text.split())
        )
        assert 'options "Yes" and "No"' in text
        assert "Nothing is saved before the Maker selects **Yes**." in text
        assert text.index("portal-url-confirmation --portal-url") < text.index(
            "set-portal-url --portal-url"
        )
    def confirmation_block(text: str) -> str:
        start = text.index("portal-url-confirmation --portal-url")
        end = text.index("Nothing is saved before the Maker selects **Yes**.")
        return text[start:end].replace("itsm", "hrsd")

    assert confirmation_block(docs["itsm"]) == confirmation_block(docs["hrsd"])
    skill_root = root / "servicenow"
    entry = (skill_root / "entry.md").read_text(encoding="utf-8")
    assert "`portal-url-confirmation`" in entry
    for profile in ("hrsd", "itsm"):
        skill = (root / f"servicenow-da-{profile}" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert "`portal-url-confirmation`" in skill


def test_record_test_cli_accepts_empty_result() -> None:
    args = snow.build_parser().parse_args(
        [
            "--provider",
            "servicenow-da-itsm",
            "record-test",
            "--prompt-category",
            "list-my-open-it-tickets",
            "--result",
            "empty",
        ]
    )
    assert args.result == "empty"
    realm = snow.build_parser().parse_args(
        [
            "--provider",
            "servicenow-da-hrsd",
            "record-realm-test",
            "--realm",
            "test",
            "--prompt-category",
            "list-my-open-hr-cases",
            "--result",
            "pass",
        ]
    )
    assert realm.result == "pass"
    with pytest.raises(SystemExit):
        snow.build_parser().parse_args(
            [
                "--provider",
                "servicenow-da-hrsd",
                "record-realm-test",
                "--realm",
                "test",
                "--prompt-category",
                "list-my-open-hr-cases",
                "--result",
                "empty",
            ]
        )


@pytest.mark.parametrize(
    ("profile", "records", "record"),
    (("hrsd", "cases", "case"), ("itsm", "tickets", "ticket")),
)
def test_dev_test_follow_up_question_follows_spec(
    profile: str,
    records: str,
    record: str,
) -> None:
    with snow.product_profile_context(profile):
        question = snow._dev_test_clarifying_question()

    assert question == (
        f"What did the request return—your expected {records}, an empty "
        f"result, or an error? No need to share {record} contents."
    )


@pytest.mark.parametrize(
    ("profile", "audience", "records", "record"),
    (
        ("hrsd", "HR", "cases", "case"),
        ("itsm", "IT", "tickets", "ticket"),
    ),
)
def test_existing_identity_test_follow_ups_follow_spec(
    profile: str,
    audience: str,
    records: str,
    record: str,
) -> None:
    with snow.product_profile_context(profile):
        question = snow._dev_test_clarifying_question("knowledge")
        empty = snow._dev_empty_result_message("knowledge")

    assert question == (
        f"What did the request return—your expected {records}, an empty "
        f"result, or an error? Don't share {record} contents, employee "
        "identifiers, tokens, or other secrets."
    )
    assert empty.startswith(
        "That matches what you expected, but it doesn't confirm that the "
        f"agent can retrieve your real {audience} data.\n\n"
        "Try a supported request"
    )


def test_record_test_attestation_keeps_legacy_failure_category_compatible(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    components = _components(CONNECTION_ID)
    state = _seed_passing_test(tmp_path, components)
    state["evidence"].pop("test")
    _lifecycle_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )

    result = snow.record_test_attestation(
        _context(),
        prompt_category="list-my-open-hr-cases",
        result="fail",
        failure_category="permission",
    )

    assert result["failureCategory"] == "permission"


def _seed_unrecorded_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, Any]:
    monkeypatch.chdir(tmp_path)
    components = _components(CONNECTION_ID)
    state = _seed_passing_test(tmp_path, components)
    state["evidence"].pop("test")
    _lifecycle_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )
    return components


def test_record_test_fail_records_note_and_breaks_the_retest_loop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_unrecorded_test(monkeypatch, tmp_path)

    first = snow.record_test_attestation(
        _context(),
        prompt_category="list-my-open-hr-cases",
        result="fail",
        failure_category="no-answer",
        failure_note="The agent returned no answer.",
    )

    assert first["status"] == "failed"
    assert first["failureCategory"] == "no-answer"
    assert first["failureNote"] == "The agent returned no answer."
    assert first["failureCount"] == 1
    assert "We recorded: no answer: The agent returned no answer." in (
        first["message"]
    )
    assert "Connection Settings" in first["message"]
    assert "support contact" not in first["message"]
    assert "ready to try" not in first["message"]
    recorded = json.loads(_lifecycle_path(tmp_path).read_text("utf-8"))
    assert recorded["evidence"]["test"]["failureNote"] == (
        "The agent returned no answer."
    )

    again = snow.record_test_attestation(
        _context(),
        prompt_category="list-my-open-hr-cases",
        result="fail",
        failure_category="wrong-content",
    )

    assert again["failureCount"] == 2
    assert "We can't identify the cause automatically" in again["message"]
    for needed in ("link to this agent", "UTC time", "conversation ID", "connection"):
        assert needed in again["message"]
    assert "Connection Settings" not in again["message"]


@pytest.mark.parametrize(
    "note",
    (
        "Reply mentioned jane.doe@example.com.",
        "See https://example.com/x for details.",
        "Conversation 00000000-0000-0000-0000-000000000000 failed.",
        "The agent mentioned case HRC0010023.",
        "The agent said \"no cases found\".",
        "Sent to jane doe at contoso dot com.",
        "Sent to jane [at] contoso [dot] com.",
        "Host snow01.corp.contoso failed.",
        "Server 10.12.34.56 answered.",
        "Token eyJhbGciOiJI.eyJzdWIiOiIx.SflKx failed.",
        "Request 12345 failed.",
        "Id deadbeef returned nothing.",
        "The agent said \u201cno cases\u201d.",
        "Reply contained\u200bhidden text.",
        "Used 'jane doe' as the name.",
        "x" * 141,
    ),
)
def test_record_test_fail_rejects_sensitive_or_long_notes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    note: str,
) -> None:
    _seed_unrecorded_test(monkeypatch, tmp_path)
    before = _lifecycle_path(tmp_path).read_text("utf-8")

    with pytest.raises(snow.ServiceNowConnectError):
        snow.record_test_attestation(
            _context(),
            prompt_category="list-my-open-hr-cases",
            result="fail",
            failure_category=None,
            failure_note=note,
        )

    assert _lifecycle_path(tmp_path).read_text("utf-8") == before


def test_record_test_note_is_only_allowed_with_a_fail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_unrecorded_test(monkeypatch, tmp_path)

    with pytest.raises(snow.ServiceNowConnectError):
        snow.record_test_attestation(
            _context(),
            prompt_category="list-my-open-hr-cases",
            result="pass",
            failure_category=None,
            failure_note="The agent answered correctly.",
        )


def test_current_test_failure_replaces_the_ready_to_test_guidance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_unrecorded_test(monkeypatch, tmp_path)
    snow.record_test_attestation(
        _context(),
        prompt_category="list-my-open-hr-cases",
        result="fail",
        failure_category="connector",
    )
    state = json.loads(_lifecycle_path(tmp_path).read_text("utf-8"))

    guidance = snow._dev_test_guidance(_context(), state)

    assert "We recorded: connection problem." in guidance
    assert "Connection Settings" in guidance


@pytest.mark.parametrize(
    ("profile", "prompt_category"),
    (
        ("hrsd", "list-my-open-hr-cases"),
        ("itsm", "list-my-open-it-tickets"),
    ),
)
def test_test_failure_marks_the_checklist_until_a_later_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    prompt_category: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context()
    components = _components(CONNECTION_ID)
    if profile == "itsm":
        context = {
            **context,
            "agent": {
                **context["agent"],
                "schema_name": snow.IT_SCHEMA_NAME,
                "workspace_slug": "employee-self-service-it",
            },
            "active": {"slug": "employee-self-service-it"},
        }
        components = _itsm_components()
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        _add_current_agent_binding(context, state, components)
        state_path = snow._lifecycle_state_path(context)
        state_path.parent.mkdir(parents=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: type(
                "FakeAgentBuilder",
                (),
                {"fetch_components": lambda self, _agent_id: components},
            )(),
        )
        contract = _real_contract(snow.ACTIVE_PROFILE.provider_key)
        other_phases = [
            phase["id"] for phase in contract["phases"] if phase["id"] != "test"
        ]

        def progress() -> dict[str, Any]:
            current = json.loads(state_path.read_text(encoding="utf-8"))
            for phase_id in other_phases:
                current["phases"][phase_id] = {
                    "status": "done",
                    "checkpointResults": {"X": "Passed"},
                }
            current["phases"]["test"] = {
                "status": "in-progress",
                "checkpointResults": {},
            }
            return snow._build_phase_progress(
                contract,
                current,
                {"decision": "run-action", "phase": {"id": "test"}},
                executed_actions=frozenset(),
                verified_phases=frozenset(other_phases),
            )["internal"]["groupedText"]

        def guidance() -> str:
            return snow._dev_test_guidance(
                context, json.loads(state_path.read_text(encoding="utf-8"))
            )

        assert "Moving on to Test a ServiceNow request" in progress()

        snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="fail",
            failure_category="no-answer",
        )
        failed = progress()
        assert "- ❌ Test a ServiceNow request — needs attention" in failed
        assert "Test a ServiceNow request needs attention" in failed
        assert "Moving on to Test a ServiceNow request" not in failed
        assert "⚙️" not in failed
        assert "We recorded: no answer." in guidance()

        snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="fail",
            failure_category="wrong-content",
        )
        assert "- ❌ Test a ServiceNow request" in progress()
        assert "We can't identify the cause automatically" in guidance()

        snow.record_test_attestation(
            context,
            prompt_category=prompt_category,
            result="pass",
            failure_category=None,
        )
        passed = progress()
        assert "❌" not in passed
        assert "needs attention" not in passed
        assert "We recorded:" not in guidance()


def test_record_test_requires_current_connection_and_binding_proof(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    state = _seed_passing_test(tmp_path, components)
    state["evidence"].pop("test")
    state["evidence"].pop("agentConnection")
    _lifecycle_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="Verify the ServiceNow connection and agent binding",
    ):
        snow.record_test_attestation(
            _context(),
            prompt_category="list-my-open-hr-cases",
            result="pass",
            failure_category=None,
        )


def test_fresh_draft_test_bridges_trustworthy_existing_publish_receipt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    component_hash = snow._component_hash(components)
    state = _seed_passing_test(
        tmp_path,
        components,
        publish={
            "kind": "maker-attestation",
            "status": "completed",
            "recordedAt": "2026-09-28T00:00:00Z",
            "completedAt": "2026-09-28T00:00:00Z",
            "componentHash": component_hash,
            "publishedComponentHash": component_hash,
        },
    )
    _lifecycle_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    loaded = snow._load_lifecycle_state(_context(), components)
    receipt = loaded["evidence"]["publish"]

    assert receipt["testedDraftSemanticHash"] == loaded["draftSemanticHash"]
    assert receipt["publishedSemanticHash"] == loaded["draftSemanticHash"]
    assert receipt["connectionBindingHash"] == loaded["connectionBindingHash"]


@pytest.mark.parametrize(
    ("prompt_category", "result", "failure_category", "message"),
    [
        ("free-form-prompt", "pass", None, "privacy-safe"),
        (
            "list-my-open-hr-cases",
            "pass",
            "permission",
            "cannot have a failure category",
        ),
        (
            "list-my-open-hr-cases",
            "fail",
            "not-supported",
            "failure category is unsupported",
        ),
    ],
)
def test_record_test_attestation_rejects_unbounded_or_inconsistent_evidence(
    prompt_category: str,
    result: str,
    failure_category: str | None,
    message: str,
) -> None:
    with pytest.raises(snow.ServiceNowConnectError, match=message):
        snow.record_test_attestation(
            _context(),
            prompt_category=prompt_category,
            result=result,
            failure_category=failure_category,
        )


def test_legacy_state_migration_is_idempotent_and_preserves_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    legacy_path = (
        tmp_path
        / ".local"
        / "connect"
        / "servicenow"
        / "agents"
        / AGENT_ID
        / "state.json"
    )
    legacy_path.parent.mkdir(parents=True)
    legacy = {
        "schemaVersion": 1,
        "agentId": AGENT_ID,
        "environmentId": ENVIRONMENT_ID,
        "topicEnablement": {
            "customerChoice": "keep-current",
            "before": {"total": 1, "active": 0, "inactive": 1},
        },
        "test": {
            "prompt": "Show my HR cases",
            "result": "pass",
        },
    }
    legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
    components = _components()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: type(
            "FakeAgentBuilder",
            (),
            {"fetch_components": lambda self, _agent_id: components},
        )(),
    )

    first = snow.migrate_state(_context())
    first_bytes = _lifecycle_path(tmp_path).read_bytes()
    second = snow.migrate_state(_context())
    second_bytes = _lifecycle_path(tmp_path).read_bytes()
    state = json.loads(first_bytes)

    assert first["status"] == "migrated"
    assert second["migration"]["legacySha256"] == first["migration"][
        "legacySha256"
    ]
    assert first_bytes == second_bytes
    assert json.loads(legacy_path.read_text(encoding="utf-8")) == legacy
    assert (
        state["evidence"]["topics"]["customerChoice"]
        == "keep-current"
    )
    assert state["evidence"]["test"]["reconfirmRequired"] is True


def test_first_run_initialize_then_migrate_and_inspect_offline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    components = _components(CONNECTION_ID)
    _write_foundation_context(tmp_path, components=components)
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "initialize-state",
            "--contract-revision",
            str(contract["contractRevision"]),
        ]
    ) == 0
    initialized = json.loads(capsys.readouterr().out)
    state_path = _lifecycle_path(tmp_path)
    state = json.loads(state_path.read_text(encoding="utf-8"))

    assert initialized["status"] == "initialized"
    assert state["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert state["provider"] == snow.PROVIDER_KEY
    assert state["profile"] == snow.PROFILE_KEY
    assert state["agentSlug"] == AGENT_SLUG
    assert state["agentId"] == AGENT_ID
    assert state["environmentId"] == ENVIRONMENT_ID
    assert state["attested"] is True
    assert state["acceptedContractRevision"] == contract["contractRevision"]
    expected_phase_ids = [
        phase["id"] for phase in contract["phases"]
    ]
    assert initialized["phaseIds"] == expected_phase_ids
    assert set(state["phases"]) == set(expected_phase_ids)
    assert all(
        phase == {
            "status": "pending",
            "checkpointResults": {},
            "checkpointAcknowledgements": {},
        }
        for phase in state["phases"].values()
    )

    assert snow.main(["migrate-state"]) == 0
    migrated = json.loads(capsys.readouterr().out)
    assert migrated["status"] == "migrated"

    assert snow.main(["inspect", "--offline"]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["mode"] == "offline"
    assert inspected["agentId"] == AGENT_ID
    assert inspected["components"]["serviceNowTopicCount"] == 1


def test_initialize_emits_invoked_only_after_state_persists(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    _write_foundation_context(tmp_path, components=components)
    monkeypatch.chdir(tmp_path)
    context = snow.load_context()
    context["root"] = tmp_path
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    captured: list[dict] = []

    def capture(_state: dict, event: dict) -> None:
        assert snow._lifecycle_state_path(context).is_file()
        captured.append(copy.deepcopy(event))

    monkeypatch.setattr(snow, "emit_servicenow_lifecycle_event", capture)

    snow.initialize_lifecycle_state(
        context,
        contract_revision=contract["contractRevision"],
    )

    assert [event["event"] for event in captured] == ["invoked"]
    saved = json.loads(
        snow._lifecycle_state_path(context).read_text(encoding="utf-8")
    )
    assert saved["telemetry"]["backfillSuppressed"] is False
    assert saved["telemetry"]["correlationId"] == captured[0][
        "correlationId"
    ]


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_persisted_phase_transitions_emit_bounded_service_now_events(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = tmp_path
    contract = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "solutions"
            / "ess-maker-skills"
            / "src"
            / "skills"
            / "connect"
            / product.provider_key
            / "contract.json"
        ).read_text(encoding="utf-8")
    )
    contract_path = tmp_path / product.contract_path
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    captured: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: captured.append(copy.deepcopy(event)),
    )
    with snow.product_profile_context(profile):
        context, completed_state = _seed_complete_dev_state(
            tmp_path,
            profile=profile,
        )
        snow._lifecycle_state_path(context).unlink()
        state = copy.deepcopy(completed_state)
        for phase in state["phases"].values():
            phase["status"] = "pending"
            phase["checkpointResults"] = {}
        snow._write_lifecycle_state(context, state)
        captured.clear()
        state["phases"]["credential"]["status"] = "in-progress"
        snow._write_lifecycle_state(context, state)
        state["phases"]["credential"]["status"] = "blocked"
        state["phases"]["credential"]["checkpointResults"] = {
            f"SN-DA-{profile.upper()}-CREDENTIAL-001": "Failed"
        }
        snow._write_lifecycle_state(context, state)
        state["phases"]["credential"]["status"] = "in-progress"
        snow._write_lifecycle_state(context, state)
        before_noop = len(captured)
        snow._write_lifecycle_state(context, state)
        captured_before_success = len(captured)
        telemetry_projection = copy.deepcopy(state["telemetry"])
        state = copy.deepcopy(completed_state)
        state["telemetry"] = telemetry_projection
        snow._write_lifecycle_state(context, state)

    transition_events = captured[:captured_before_success]
    assert [event["event"] for event in transition_events] == [
        "phase-started",
        "phase-paused",
        "blocked",
        "phase-resumed",
    ]
    assert transition_events[0]["phase"] == "connections"
    assert transition_events[2]["blockerCategory"] == "connection"
    assert transition_events[2]["remediationId"] == (
        f"SN-DA-{profile.upper()}-CREDENTIAL-001"
    )
    assert transition_events[3]["retryCount"] == 1
    assert transition_events[3]["resumeCount"] == 1
    assert captured_before_success == before_noop
    success_events = captured[captured_before_success:]
    assert success_events[-1]["event"] == "completed"
    assert success_events[-1]["outcome"] == "success"
    assert sum(
        event["event"] == "phase-completed"
        for event in success_events
    ) == len(contract["phases"])


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_completed_requires_current_manual_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, completed_state = _seed_complete_dev_state(
        tmp_path,
        profile=profile,
    )
    contract = snow._load_json(
        Path(context["root"])
        / snow.PRODUCT_PROFILES[profile].contract_path
    )
    pending = copy.deepcopy(completed_state)
    for phase in pending["phases"].values():
        phase["status"] = "pending"
        phase["checkpointResults"] = {}
    captured: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: captured.append(copy.deepcopy(event)),
    )
    with snow.product_profile_context(profile):
        snow._lifecycle_state_path(context).unlink()
        snow._write_lifecycle_state(context, pending)
        captured.clear()
        incomplete = copy.deepcopy(completed_state)
        incomplete["telemetry"] = copy.deepcopy(pending["telemetry"])
        incomplete["evidence"].pop("test")
        snow._write_lifecycle_state(context, incomplete)

    assert sum(
        event["event"] == "phase-completed"
        for event in captured
    ) == len(contract["phases"])
    assert all(event["event"] != "completed" for event in captured)


def test_existing_state_telemetry_baseline_does_not_backfill_history(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    state = snow._state_base(_context_at(tmp_path), _components())
    state["phases"] = {
        "preflight": {
            "status": "done",
            "checkpointResults": {
                "SN-DA-HRSD-ADMIN-PREFLIGHT-001": "Passed"
            },
        }
    }
    path = _lifecycle_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    captured: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: captured.append(copy.deepcopy(event)),
    )

    snow._write_lifecycle_state(_context_at(tmp_path), state)

    assert captured == []
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["telemetry"]["backfillSuppressed"] is True
    assert saved["telemetry"]["projectedPhaseStatuses"] == {
        "preflight": "done"
    }


def test_manual_evidence_write_without_phase_transition_emits_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["phases"] = {
        "servicenow-oidc": {
            "status": "in-progress",
            "checkpointResults": {
                "SN-DA-HRSD-OIDC-001": "Manual"
            },
        }
    }
    snow._write_lifecycle_state(context, state)
    captured: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: captured.append(copy.deepcopy(event)),
    )
    state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] = {
        "status": "completed",
        "evidence": {
            "kind": "structured-admin-attestation",
            "recordedAt": "2026-10-23T23:20:00Z",
        },
    }

    snow._write_lifecycle_state(context, state)

    assert captured == []


def test_persist_failure_emits_nothing_and_telemetry_failure_is_fail_open(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    state = snow._state_base(context, _components())
    state["phases"] = {
        "preflight": {"status": "pending", "checkpointResults": {}}
    }
    snow._write_lifecycle_state(context, state)
    captured: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: captured.append(copy.deepcopy(event)),
    )
    state["phases"]["preflight"]["status"] = "in-progress"
    original_write = snow._write_json_atomic
    monkeypatch.setattr(
        snow,
        "_write_json_atomic",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            OSError("disk unavailable")
        ),
    )

    with pytest.raises(OSError, match="disk unavailable"):
        snow._write_lifecycle_state(context, state)
    assert captured == []

    monkeypatch.setattr(snow, "_write_json_atomic", original_write)
    loaded = snow._load_json(_lifecycle_path(tmp_path))
    loaded["phases"]["preflight"]["status"] = "in-progress"
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("telemetry unavailable")
        ),
    )
    snow._write_lifecycle_state(context, loaded)
    persisted = snow._load_json(_lifecycle_path(tmp_path))
    assert persisted["phases"]["preflight"]["status"] == "in-progress"


def test_projection_prepare_failure_warns_and_persists_business_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state = snow._state_base(context, _components())
    state["phases"] = {
        phase["id"]: {"status": "pending", "checkpointResults": {}}
        for phase in contract["phases"]
    }
    snow._write_lifecycle_state(context, state)
    state["phases"]["preflight"]["status"] = "in-progress"
    monkeypatch.setattr(
        snow,
        "prepare_lifecycle_projection",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            ValueError("malformed projection")
        ),
    )

    snow._write_lifecycle_state(context, state)

    persisted = snow._load_json(_lifecycle_path(tmp_path))
    assert persisted["phases"]["preflight"]["status"] == "in-progress"
    error = capsys.readouterr().err
    assert "telemetry projection failed (ValueError)" in error
    assert "malformed projection" not in error


def test_malformed_telemetry_counts_fail_open_without_blocking_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state = snow._state_base(context, _components())
    state["phases"] = {
        phase["id"]: {"status": "pending", "checkpointResults": {}}
        for phase in contract["phases"]
    }
    snow._write_lifecycle_state(context, state)
    state["phases"]["credential"]["status"] = "blocked"
    snow._write_lifecycle_state(context, state)
    state["telemetry"]["retryCount"] = "customer-free-text"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    state["phases"]["credential"]["status"] = "in-progress"

    snow._write_lifecycle_state(context, state)

    persisted = snow._load_json(_lifecycle_path(tmp_path))
    assert persisted["phases"]["credential"]["status"] == "in-progress"
    assert persisted["telemetry"]["retryCount"] == "customer-free-text"
    assert "telemetry projection failed (ValueError)" in (
        capsys.readouterr().err
    )


def test_initialize_state_exact_existing_revision_is_byte_preserving_noop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    components = _components(CONNECTION_ID)
    _write_foundation_context(tmp_path, components=components)
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state = snow._state_base(_context_at(tmp_path), components)
    phase_ids = [phase["id"] for phase in contract["phases"]]
    state.update(
        {
            "attested": True,
            "attestedAt": "2026-10-21T19:27:39.184Z",
            "acceptedContractRevision": contract["contractRevision"],
            "roleAttestations": {"Maker": {"status": "confirmed"}},
            "phases": {
                phase_id: {
                    "status": (
                        "done"
                        if phase_id
                        in {"preflight", "plugin-prerequisites"}
                        else "in-progress"
                        if phase_id == "entra-registration"
                        else "pending"
                    ),
                    "checkpointResults": (
                        {"PRE-001": "Passed"}
                        if phase_id == "preflight"
                        else {}
                    ),
                    "checkpointAcknowledgements": {},
                    **(
                        {"actionApplied": True}
                        if phase_id == "preflight"
                        else {}
                    ),
                }
                for phase_id in phase_ids
            },
            "evidence": {"preserve": {"unknown": True}},
            "transactions": {"topics": {"preserve": {"status": "committed"}}},
            "forwardCompatible": {"keep": ["all", "values"]},
        }
    )
    state_path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(state_path, state)
    before = state_path.read_bytes()
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "initialize-state",
            "--contract-revision",
            str(contract["contractRevision"]),
        ]
    ) == 0
    result = json.loads(capsys.readouterr().out)

    assert result["status"] == "existing-compatible-state"
    assert result["stateExists"] is True
    assert result["preservedExistingState"] is True
    assert state_path.read_bytes() == before

    gated = snow.resume_handoff(
        _context_at(tmp_path),
        verified_phases=frozenset(
            {"preflight", "plugin-prerequisites"}
        ),
    )
    availability = gated["transport"]["businessGroupAvailability"]
    handoff = snow.resume_handoff(
        _context_at(tmp_path),
        verified_phases=frozenset(
            {"preflight", "plugin-prerequisites"}
        ),
        roles_available=True,
        availability_group_id=availability["currentGroup"]["id"],
        availability_context_sha256=availability[
            "contextIdentitySha256"
        ],
    )
    assert handoff["lifecycle"]["decision"] == "run-action"
    assert handoff["lifecycle"]["phase"]["id"] == "entra-registration"
    assert "guide-entra-registration.md" in handoff["action"]["actionDoc"]


@pytest.mark.parametrize(
    ("mutation", "message"),
    (
        ("revision", "requested contract revision"),
        ("provider", "active provider"),
        ("profile", "active profile"),
        ("slug", "active agentSlug"),
        ("agent", "active agentId"),
        ("tenant", "active tenantId"),
        ("environment", "active environmentId"),
        ("ring", "active ring"),
        ("attestation", "not attested"),
    ),
)
def test_initialize_state_rejects_incompatible_existing_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mutation: str,
    message: str,
) -> None:
    components = _components(CONNECTION_ID)
    _write_foundation_context(tmp_path, components=components)
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state = snow._state_base(_context_at(tmp_path), components)
    state.update(
        {
            "attested": True,
            "attestedAt": "2026-10-21T19:27:39.184Z",
            "acceptedContractRevision": contract["contractRevision"],
            "phases": {
                phase["id"]: {
                    "status": "pending",
                    "checkpointResults": {},
                    "checkpointAcknowledgements": {},
                }
                for phase in contract["phases"]
            },
        }
    )
    if mutation == "revision":
        state["acceptedContractRevision"] -= 1
    elif mutation == "provider":
        state["provider"] = "other-provider"
    elif mutation == "profile":
        state["profile"] = "other-profile"
    elif mutation == "slug":
        state["agentSlug"] = "other-agent"
    elif mutation == "agent":
        state["agentId"] = OTHER_AGENT_ID
    elif mutation == "tenant":
        state["tenantId"] = str(uuid.uuid4())
    elif mutation == "environment":
        state["environmentId"] = str(uuid.uuid4())
    elif mutation == "ring":
        state["ring"] = "prod"
    else:
        state["attested"] = False
    state_path = _lifecycle_path(tmp_path)
    snow._write_json_atomic(state_path, state)
    before = state_path.read_bytes()
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "initialize-state",
            "--contract-revision",
            str(contract["contractRevision"]),
        ]
    ) == 1
    error = json.loads(capsys.readouterr().out)

    assert message in error["message"]
    assert state_path.read_bytes() == before


def test_initialize_state_rejects_invalid_json_without_replacement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_foundation_context(
        tmp_path,
        components=_components(CONNECTION_ID),
    )
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    before = b"{not-json\n"
    state_path.write_bytes(before)
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "initialize-state",
            "--contract-revision",
            str(contract["contractRevision"]),
        ]
    ) == 1
    error = json.loads(capsys.readouterr().out)

    assert "Could not read JSON file" in error["message"]
    assert state_path.read_bytes() == before


def test_initialize_state_never_replaces_existing_malformed_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_foundation_context(
        tmp_path,
        components=_components(CONNECTION_ID),
    )
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    malformed = {
        "provider": snow.PROVIDER_KEY,
        "agentSlug": AGENT_SLUG,
    }
    state_path.write_text(json.dumps(malformed), encoding="utf-8")
    before = state_path.read_bytes()
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "initialize-state",
            "--contract-revision",
            str(contract["contractRevision"]),
        ]
    ) == 1
    error = json.loads(capsys.readouterr().out)

    assert error["status"] == "error"
    assert "does not match the active" in error["message"]
    assert state_path.read_bytes() == before


def test_initialize_state_preserves_file_created_during_atomic_publish(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_foundation_context(
        tmp_path,
        components=_components(CONNECTION_ID),
    )
    contract = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
    contract_path = tmp_path / snow.CONTRACT_PATH
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    state_path = _lifecycle_path(tmp_path)
    sentinel = b'{"sentinel":"concurrent-state"}\n'
    original_link = snow.os.link

    def create_concurrent_state_then_link(
        source: str | bytes | Path,
        destination: str | bytes | Path,
        *args,
        **kwargs,
    ) -> None:
        Path(destination).write_bytes(sentinel)
        original_link(source, destination, *args, **kwargs)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow.os,
        "link",
        create_concurrent_state_then_link,
    )

    assert snow.main(
        [
            "initialize-state",
            "--contract-revision",
            str(contract["contractRevision"]),
        ]
    ) == 1
    error = json.loads(capsys.readouterr().out)

    assert error["status"] == "error"
    assert "appeared during initialization" in error["message"]
    assert state_path.read_bytes() == sentinel


def test_migrate_state_cli_returns_nonzero_for_malformed_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_foundation_context(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "provider": snow.PROVIDER_KEY,
                "profile": snow.PROFILE_KEY,
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
            }
        ),
        encoding="utf-8",
    )
    before = state_path.read_bytes()
    monkeypatch.chdir(tmp_path)

    assert snow.main(["migrate-state"]) == 1
    error = json.loads(capsys.readouterr().out)

    assert error["status"] == "error"
    assert error["message"] == (
        "ServiceNow lifecycle schemaVersion must be an integer."
    )
    _assert_recovery_handoff(error["details"]["recoveryHandoff"])
    assert state_path.read_bytes() == before


def test_migrate_state_process_exits_nonzero_for_malformed_state(
    tmp_path: Path,
) -> None:
    _write_foundation_context(tmp_path)
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "provider": snow.PROVIDER_KEY,
                "profile": snow.PROFILE_KEY,
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
            }
        ),
        encoding="utf-8",
    )
    before = state_path.read_bytes()

    completed = subprocess.run(
        [sys.executable, str(_SCRIPT_PATH), "migrate-state"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    error = json.loads(completed.stdout)

    assert completed.returncode == 1
    assert completed.stderr == ""
    assert error["status"] == "error"
    assert error["message"] == (
        "ServiceNow lifecycle schemaVersion must be an integer."
    )
    _assert_recovery_handoff(error["details"]["recoveryHandoff"])
    assert state_path.read_bytes() == before


def test_enable_all_topics_rolls_back_ambiguous_partial_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(json.loads(json.dumps(payload)))
            update = payload["botComponentChanges"][0]["component"]
            topic.update(update)
            topic["version"] = int(topic["version"]) + 1
            components["changeToken"] = f"token-{len(updates) + 1}"
            if len(updates) == 1:
                raise RuntimeError("ambiguous network failure")
            return {}

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="rolled back safely",
    ):
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    assert len(updates) == 2
    assert topic["state"] == "Inactive"
    assert topic["status"] == "Inactive"
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = next(iter(state["transactions"]["topics"].values()))
    assert transaction["status"] == "rolled-back"
    assert list(transaction["topics"].values()) == ["restored"]


def test_enable_all_topics_accepts_server_managed_audit_changes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"
    topic["auditInfo"] = {
        "modifiedAt": "2026-09-28T00:00:00Z",
        "modifiedBy": "before",
    }

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updated = payload["botComponentChanges"][0]["component"]
            topic.update(updated)
            topic["version"] = int(topic["version"]) + 1
            topic["auditInfo"] = {
                "modifiedAt": "2026-09-28T00:01:00Z",
                "modifiedBy": "platform",
            }
            components["changeToken"] = "token-2"
            return {}

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.enable_all_servicenow_topics(
        _context(),
        confirmed=True,
    )

    assert result["transactionStatus"] == "committed"
    assert result["after"] == {"total": 1, "active": 1, "inactive": 0}
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = next(iter(state["transactions"]["topics"].values()))
    target = transaction["targets"][topic["id"]]
    assert target["ownershipStatus"] == "owned"
    assert target["changedByOperation"] is True


def test_enable_all_topics_accepts_unattributed_active_postimage_difference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A successful write plus Active readback outranks full-content drift.

    Non-target differences may be service normalization or an external edit.
    """

    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(json.loads(json.dumps(payload)))
            updated = payload["botComponentChanges"][0]["component"]
            topic.update(updated)
            topic["version"] = int(topic["version"]) + 1
            topic["serverManagedNormalization"] = {
                "kind": "canonicalized",
            }
            components["changeToken"] = "token-2"
            return {}

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.enable_all_servicenow_topics(
        _context(),
        confirmed=True,
    )

    assert len(updates) == 1
    assert result["transactionStatus"] == "committed"
    assert result["after"] == {"total": 1, "active": 1, "inactive": 0}
    assert result["unattributedPostimageTopics"] == [
        {
            "id": topic["id"],
            "displayName": topic["displayName"],
        }
    ]
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = next(iter(state["transactions"]["topics"].values()))
    target = transaction["targets"][topic["id"]]
    assert transaction["status"] == "committed"
    assert transaction["semanticOutcome"] == "target-state-verified"
    assert transaction["unattributedPostimageTargetCount"] == 1
    assert target["ownershipStatus"] == "content-difference"
    assert target["targetStateVerified"] is True
    assert target["changedByOperation"] is None
    assert target["fullPostimageOwned"] is False


def test_enable_all_topics_does_not_accept_content_difference_partial_success(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    first = components["botComponentChanges"][0]["component"]
    first["state"] = "Inactive"
    first["status"] = "Inactive"
    second = copy.deepcopy(first)
    second["id"] = "00000000-0000-4000-8000-000000006666"
    second["displayName"] = "ServiceNow HRSD Get Cases"
    second["schemaName"] = (
        f"{snow.HR_SCHEMA_NAME}.topic.ServiceNowHRSDGetCases"
    )
    components["botComponentChanges"].append(
        {"$kind": "BotComponentInsert", "component": second}
    )
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(json.loads(json.dumps(payload)))
            first.update(payload["botComponentChanges"][0]["component"])
            first["version"] = int(first["version"]) + 1
            first["serverManagedNormalization"] = True
            components["changeToken"] = "token-2"
            return {}

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="rollback is incomplete",
    ) as raised:
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    assert len(updates) == 1
    assert raised.value.details["after"] == {
        "total": 2,
        "active": 1,
        "inactive": 1,
    }
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = state["transactions"]["topics"][
        raised.value.details["operationId"]
    ]
    assert transaction["status"] == "rollback-incomplete"
    assert "semanticOutcome" not in transaction


def test_enable_all_topics_does_not_commit_ambiguous_content_difference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(json.loads(json.dumps(payload)))
            topic.update(payload["botComponentChanges"][0]["component"])
            topic["version"] = int(topic["version"]) + 1
            topic["serverManagedNormalization"] = True
            components["changeToken"] = "token-2"
            raise RuntimeError("ambiguous network failure")

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="rollback is incomplete",
    ) as raised:
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    assert len(updates) == 1
    assert raised.value.details["updateError"] == "RuntimeError"
    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    transaction = state["transactions"]["topics"][
        raised.value.details["operationId"]
    ]
    assert transaction["status"] == "rollback-incomplete"
    assert "semanticOutcome" not in transaction


def test_topic_rollback_does_not_overwrite_concurrent_external_edit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    first = components["botComponentChanges"][0]["component"]
    first["state"] = "Inactive"
    first["status"] = "Inactive"
    second = copy.deepcopy(first)
    second["id"] = "00000000-0000-4000-8000-000000006666"
    second["displayName"] = "ServiceNow HRSD Get Cases"
    second["schemaName"] = (
        f"{snow.HR_SCHEMA_NAME}.topic.ServiceNowHRSDGetCases"
    )
    components["botComponentChanges"].append(
        {"$kind": "BotComponentInsert", "component": second}
    )
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(json.loads(json.dumps(payload)))
            first_update = payload["botComponentChanges"][0]["component"]
            first.update(first_update)
            first["version"] = int(first["version"]) + 1
            first["externalConcurrentEdit"] = "must-survive"
            components["changeToken"] = "token-2"
            raise RuntimeError("ambiguous partial update")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    historical_operation_id = "00000000-0000-4000-8000-000000000001"
    initial_state = snow._state_base(_context(), components)
    _add_current_agent_binding(_context(), initial_state, components)
    initial_state["transactions"]["topics"][historical_operation_id] = {
        "operationId": historical_operation_id,
        "status": "rollback-incomplete",
    }
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps(initial_state), encoding="utf-8")

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="rollback is incomplete",
    ) as raised:
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    assert len(updates) == 1
    assert first["externalConcurrentEdit"] == "must-survive"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    current_operation_id = raised.value.details["operationId"]
    assert current_operation_id != historical_operation_id
    transaction = state["transactions"]["topics"][current_operation_id]
    assert transaction["status"] == "rollback-incomplete"
    assert transaction["topics"][first["id"]] == "conflict"
    assert raised.value.details["transactionStatus"] == "rollback-incomplete"
    assert raised.value.details["before"] == {
        "total": 2,
        "active": 0,
        "inactive": 2,
    }
    target = next(
        item
        for item in raised.value.details["targets"]
        if item["topicId"] == first["id"]
    )
    assert target["ownershipStatus"] == "conflict"
    assert target["rollbackStatus"] == "conflict"
    assert "component" not in json.dumps(raised.value.details)


def test_topic_rollback_treats_ambiguous_applied_restore_as_success(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    preimage = copy.deepcopy(topic)
    preimage["state"] = "Inactive"
    preimage["status"] = "Inactive"
    topic["state"] = "Active"
    topic["status"] = "Active"
    operation_id = "00000000-0000-4000-8000-000000007777"
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {},
                "evidence": {},
                "transactions": {
                    "topics": {
                        operation_id: {
                            "operationId": operation_id,
                            "status": "rollback-required",
                            "targets": {
                                topic["id"]: {
                                    "component": preimage,
                                    "changedByOperation": True,
                                    "ownershipStatus": "owned",
                                    "beforeContentHashExcludingVersion": (
                                        snow._component_content_hash(preimage)
                                    ),
                                    "expectedPostContentHashExcludingVersion": (
                                        snow._component_content_hash(topic)
                                    ),
                                }
                            },
                        }
                    }
                },
                "migration": {},
            }
        ),
        encoding="utf-8",
    )

    class FakeAgentBuilder:
        calls = 0

        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            self.calls += 1
            restored = payload["botComponentChanges"][0]["component"]
            topic.update(restored)
            topic["version"] = int(topic["version"]) + 1
            components["changeToken"] = f"token-{self.calls + 1}"
            if self.calls == 1:
                raise RuntimeError("ambiguous rollback response")
            return {}

    client = FakeAgentBuilder()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: client,
    )

    first = snow.rollback_topic_transaction(
        _context(),
        operation_id,
        confirmed=True,
    )
    second = snow.rollback_topic_transaction(
        _context(),
        operation_id,
        confirmed=True,
    )

    assert first["status"] == "rolled-back"
    assert second["status"] == "rolled-back"
    assert client.calls == 1
    assert topic["state"] == "Inactive"
    assert topic["status"] == "Inactive"


def test_topic_rollback_refuses_unattributed_active_content_difference(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    preimage = copy.deepcopy(topic)
    preimage["state"] = "Inactive"
    preimage["status"] = "Inactive"
    topic["state"] = "Active"
    topic["status"] = "Active"
    topic["unattributedExternalField"] = "must-survive"
    operation_id = "00000000-0000-4000-8000-000000007778"
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "provider": snow.PROVIDER_KEY,
                "profile": "hrsd",
                "agentSlug": AGENT_SLUG,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "phases": {},
                "evidence": {},
                "transactions": {
                    "topics": {
                        operation_id: {
                            "operationId": operation_id,
                            "status": "committed",
                            "targets": {
                                topic["id"]: {
                                    "component": preimage,
                                    "changedByOperation": None,
                                    "ownershipStatus": "content-difference",
                                    "targetStateVerified": True,
                                    "fullPostimageOwned": False,
                                    "beforeContentHashExcludingVersion": (
                                        snow._component_content_hash(preimage)
                                    ),
                                }
                            },
                        }
                    }
                },
                "migration": {},
            }
        ),
        encoding="utf-8",
    )
    updates: list[dict] = []

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            updates.append(payload)
            return {}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.rollback_topic_transaction(
        _context(),
        operation_id,
        confirmed=True,
    )

    assert result["status"] == "rollback-incomplete"
    assert result["topics"][topic["id"]] == "conflict"
    assert updates == []
    assert topic["unattributedExternalField"] == "must-survive"


def test_failed_post_update_refetch_does_not_claim_rollback_ownership(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    topic = components["botComponentChanges"][0]["component"]
    topic["state"] = "Inactive"
    topic["status"] = "Inactive"
    fail_refetch = False
    update_calls = 0

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            nonlocal fail_refetch
            if fail_refetch:
                fail_refetch = False
                raise RuntimeError("post-update fetch failed")
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            nonlocal fail_refetch, update_calls
            update_calls += 1
            update = payload["botComponentChanges"][0]["component"]
            topic.update(update)
            topic["version"] = int(topic["version"]) + 1
            components["changeToken"] = "token-2"
            fail_refetch = True
            return {}

    client = FakeAgentBuilder()
    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: client,
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="post-update refetch failed",
    ):
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    operation_id, transaction = next(
        iter(state["transactions"]["topics"].items())
    )
    assert transaction["status"] == "reconciliation-required"
    target = transaction["targets"][topic["id"]]
    assert "ownershipStatus" not in target

    topic["externalConcurrentEdit"] = "must-survive"
    result = snow.rollback_topic_transaction(
        _context(),
        operation_id,
        confirmed=True,
    )

    assert result["status"] == "rollback-incomplete"
    assert result["topics"][topic["id"]] == "conflict"
    assert topic["externalConcurrentEdit"] == "must-survive"
    assert update_calls == 1


def test_enable_all_topics_rejects_missing_transaction_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components()
    first = components["botComponentChanges"][0]["component"]
    first["state"] = "Inactive"
    first["status"] = "Inactive"
    second = copy.deepcopy(first)
    second["id"] = "00000000-0000-4000-8000-000000006666"
    second["displayName"] = "ServiceNow HRSD Get Cases"
    second["schemaName"] = (
        f"{snow.HR_SCHEMA_NAME}.topic.ServiceNowHRSDGetCases"
    )
    components["botComponentChanges"].append(
        {"$kind": "BotComponentInsert", "component": second}
    )

    class FakeAgentBuilder:
        def fetch_components(self, _agent_id: str) -> dict:
            return json.loads(json.dumps(components))

        def update_components(self, _agent_id: str, payload: dict) -> dict:
            second.update(payload["botComponentChanges"][1]["component"])
            second["version"] = int(second["version"]) + 1
            components["botComponentChanges"] = [
                change
                for change in components["botComponentChanges"]
                if change["component"].get("id") != first["id"]
            ]
            components["changeToken"] = "token-2"
            return {}

    monkeypatch.chdir(tmp_path)
    _seed_current_agent_binding(tmp_path, components)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="rollback is incomplete",
    ) as raised:
        snow.enable_all_servicenow_topics(_context(), confirmed=True)

    state = json.loads(_lifecycle_path(tmp_path).read_text(encoding="utf-8"))
    operation_id = raised.value.details["operationId"]
    transaction = state["transactions"]["topics"][operation_id]
    assert transaction["status"] == "rollback-incomplete"
    assert transaction["topics"][first["id"]] == "missing"
    assert transaction["status"] != "committed"
    target = next(
        item
        for item in raised.value.details["targets"]
        if item["topicId"] == first["id"]
    )
    assert target["ownershipStatus"] == "missing"
    assert target["rollbackStatus"] == "missing"


def test_main_serializes_current_topic_transaction_details(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    operation_id = "00000000-0000-4000-8000-000000009999"
    monkeypatch.setattr(snow, "load_context", lambda: _context())
    monkeypatch.setattr(
        snow,
        "enable_all_servicenow_topics",
        lambda _context, *, confirmed: (_ for _ in ()).throw(
            snow.ServiceNowConnectError(
                "topic update failed",
                details={
                    "operationId": operation_id,
                    "transactionStatus": "rollback-incomplete",
                    "targets": [],
                },
            )
        ),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["connect_servicenow_da.py", "enable-all-topics", "--yes"],
    )

    assert snow.main() == 1
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "error"
    assert output["message"] == "topic update failed"
    assert output["details"]["operationId"] == operation_id
    assert output["details"]["transactionStatus"] == "rollback-incomplete"
    assert output["details"]["targets"] == []
    recovery = output["details"]["recoveryHandoff"]
    _assert_recovery_handoff(recovery)
    assert recovery["owner"] == "ESS Maker / Agent Developer"
    assert recovery["where"].endswith("-> Topics")


_ITSM_IMPORTED_TOPIC_SUFFIXES = (
    "ServiceNowITSMCreateTicket",
    "ServiceNowITSMGetTicketDetails",
    "ServiceNowITSMGetTicketUpdates",
    "ServiceNowITSMGetUserTickets",
    "ServiceNowITSMSetupConfigurations",
    "ServiceNowITSMSystemCommonExecution",
    "ServiceNowITSMSystemCreateTicket",
    "ServiceNowITSMSystemGetTicketDetails",
    "ServiceNowITSMSystemGetTicketsList",
    "ServiceNowITSMSystemResponseMapper",
    "ServiceNowITSMSystemUpdateTicket",
    "ServiceNowITSMSystemUserPermissionCheck",
    "ServiceNowITSMUpdateTicket",
)


def _itsm_components() -> dict:
    components = _components(CONNECTION_ID)
    official = []
    for index, suffix in enumerate(_ITSM_IMPORTED_TOPIC_SUFFIXES):
        component = {
            "$kind": "DialogComponent",
            "id": f"00000000-0000-4000-8000-{7000 + index:012d}",
            "version": 1,
            "displayName": suffix,
            "schemaName": f"{snow.IT_SCHEMA_NAME}.topic.{suffix}",
            "state": "Active",
            "status": "Active",
            "dialog": {"$kind": "TaskDialog"},
        }
        if suffix == "ServiceNowITSMSetupConfigurations":
            component["dialog"] = {
                "$kind": "TaskDialog",
                "actions": [
                    {
                        "$kind": "SetVariable",
                        "displayName": "Set ServiceNow Portal Base URI",
                        "variable": "Global.ServiceNowITSMPortalBaseURI",
                        "value": {
                            "$kind": "PowerFx",
                            "literalValue": (
                                "https://dev123.service-now.com/esc"
                            ),
                        },
                    }
                ],
            }
        official.append(
            {"$kind": "BotComponentInsert", "component": component}
        )
    official.append(
        {
            "$kind": "BotComponentInsert",
            "component": {
                "$kind": "DialogComponent",
                "id": "00000000-0000-4000-8000-000000009999",
                "version": 1,
                "displayName": "Customer ITSM custom topic",
                "schemaName": (
                    f"{snow.IT_SCHEMA_NAME}.topic."
                    "CustomerITSMCustom"
                ),
                "state": "Inactive",
                "status": "Inactive",
                "dialog": {"$kind": "TaskDialog"},
            },
        }
    )
    components["botComponentChanges"] = official
    return components


def _seed_it_setup(
    root: Path,
    *,
    enrolled: bool = True,
    canonical_account: str | None = None,
    operational_account: str | None = None,
) -> tuple[Path, Path]:
    setup_path = root / snow.SETUP_STATE
    config_path = root / snow.ACTIVE_CONFIG
    setup_path.parent.mkdir(parents=True)
    setup_path.write_text(
        json.dumps(
            {
                "schema_version": 4,
                "intent": "DA foundation setup",
                "environment": {
                    "id": ENVIRONMENT_ID,
                    "tenant_id": "00000000-0000-4000-8000-000000009999",
                    "ring": "test",
                    "api_version": "2024-10-01",
                    "power_platform_api_endpoint": (
                        "https://example.environment.api.test.powerplatform.com"
                    ),
                    **(
                        {"account": canonical_account}
                        if canonical_account
                        else {}
                    ),
                },
                "agents": {
                    AGENT_ID: {
                        "setup_source": "existing-dev",
                        "agent": {
                            "id": AGENT_ID,
                            "schema_name": snow.IT_SCHEMA_NAME,
                            **(
                                {"realm": "dev"}
                                if enrolled
                                else {"alm": {"isEnrolled": False}}
                            ),
                            "workspace_slug": "employee-self-service-it",
                        },
                        "workspace": {
                            "folder": "workspace/agents/employee-self-service-it",
                            "agent_path": "agent.mcs.yml",
                        },
                        "steps": {
                            step_id: {"state": "done"}
                            for step_id in AUTHORING_READY_STEPS
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(
            {
                "activeAgent": "employee-self-service-hr",
                "environmentId": ENVIRONMENT_ID,
                "tenantId": "00000000-0000-4000-8000-000000009999",
                "ring": "test",
                "agentBuilderApiVersion": "2024-10-01",
                "powerPlatformApiEndpoint": (
                    "https://example.environment.api.test.powerplatform.com"
                ),
                **(
                    {"account": operational_account}
                    if operational_account
                    else {}
                ),
                "agents": [
                    {
                        "slug": "employee-self-service-it",
                        "botId": AGENT_ID,
                        "agentBuilderChangeSetPath": (
                            "workspace/agents/employee-self-service-it/"
                            ".agentbuilder/components.json"
                        ),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return setup_path, config_path


def test_itsm_profile_uses_exact_official_topics_and_portal_selector() -> None:
    components = _itsm_components()
    official_topic = components["botComponentChanges"][0]["component"]
    official_topic["state"] = "Inactive"
    official_topic["status"] = "Inactive"
    custom_topic = components["botComponentChanges"][-1]["component"]

    with snow.product_profile_context("itsm"):
        summary = snow.summarize_components(components)
        portal = snow.portal_configuration_summary(
            components,
            expected_instance_name="dev123",
        )
        payload = snow.build_enable_all_topics_payload(components)

    assert summary["profile"]["provider"] == "servicenow-da-itsm"
    assert summary["serviceNowTopicCount"] == 13
    assert summary["activeServiceNowTopicCount"] == 12
    assert portal["variable"] == "Global.ServiceNowITSMPortalBaseURI"
    assert portal["valid"] is True
    assert [
        change["component"]["id"]
        for change in payload["botComponentChanges"]
    ] == [official_topic["id"]]
    assert custom_topic["id"] not in {
        change["component"]["id"]
        for change in payload["botComponentChanges"]
    }


def test_itsm_topic_discovery_accepts_new_matching_topic_and_isolates_noise() -> None:
    components = _itsm_components()
    components["botComponentChanges"].extend(
        [
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": "00000000-0000-4000-8000-000000008888",
                    "displayName": "Future ITSM topic",
                    "schemaName": (
                        f"{snow.IT_SCHEMA_NAME}.topic."
                        "ServiceNowITSMFuturePackageTopic"
                    ),
                    "state": "Active",
                    "status": "Active",
                    "dialog": {"$kind": "TaskDialog"},
                },
            },
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": "00000000-0000-4000-8000-000000008889",
                    "displayName": "Opposite provider topic",
                    "schemaName": (
                        f"{snow.IT_SCHEMA_NAME}.topic.ServiceNowHRSDCreateCase"
                    ),
                    "state": "Active",
                    "status": "Active",
                    "dialog": {"$kind": "TaskDialog"},
                },
            },
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "GlobalVariableComponent",
                    "id": "00000000-0000-4000-8000-000000008890",
                    "displayName": "Not a topic",
                    "schemaName": (
                        f"{snow.IT_SCHEMA_NAME}.topic."
                        "ServiceNowITSMNotADialog"
                    ),
                    "dialog": {"$kind": "TaskDialog"},
                },
            },
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": "00000000-0000-4000-8000-000000008891",
                    "displayName": "Missing dialog payload",
                    "schemaName": (
                        f"{snow.IT_SCHEMA_NAME}.topic."
                        "ServiceNowITSMMalformedDialog"
                    ),
                    "state": "Active",
                    "status": "Active",
                },
            },
        ]
    )

    with snow.product_profile_context("itsm"):
        summary = snow.summarize_components(components)

    schemas = {
        topic["schemaName"] for topic in summary["serviceNowTopics"]
    }
    assert summary["serviceNowTopicCount"] == 14
    assert (
        f"{snow.IT_SCHEMA_NAME}.topic.ServiceNowITSMFuturePackageTopic"
        in schemas
    )
    assert all("ServiceNowHRSD" not in schema for schema in schemas)
    assert all("NotADialog" not in schema for schema in schemas)
    assert all("MalformedDialog" not in schema for schema in schemas)


def test_topic_action_handoff_returns_complete_it_question(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _itsm_components()
    for suffix in (
        "ServiceNowITSMSystemReadExecution",
        "ServiceNowITSMSystemWriteExecution",
    ):
        components["botComponentChanges"].append(
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": str(uuid.uuid4()),
                    "displayName": suffix,
                    "schemaName": f"{snow.IT_SCHEMA_NAME}.topic.{suffix}",
                    "state": "Inactive",
                    "status": "Inactive",
                    "dialog": {"$kind": "TaskDialog"},
                },
            }
        )
    for change in components["botComponentChanges"]:
        if "ServiceNowITSM" in str(
            change["component"].get("schemaName") or ""
        ) and not str(change["component"]["schemaName"]).endswith(
            ("SystemReadExecution", "SystemWriteExecution")
        ):
            change["component"]["state"] = "Active"
            change["component"]["status"] = "Active"
    context = {
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {
            "id": ENVIRONMENT_ID,
            "tenant_id": TENANT_ID,
            "ring": "test",
        },
        "snapshotPath": tmp_path / "components.json",
    }
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: SimpleNamespace(
            fetch_components=lambda _agent_id: components
        ),
    )

    with snow.product_profile_context("itsm"):
        result = snow.topic_action_handoff(context)

    assert result["decision"] == "question-required"
    assert result["inventory"]["active"] == 13
    assert result["inventory"]["inactive"] == 2
    assert set(result["question"]) == {
        "topic",
        "header",
        "question",
        "options",
        "allowFreeformInput",
    }
    assert result["question"]["options"] == [
        {"label": "Yes"},
        {"label": "No"},
    ]
    assert "choices" not in result["question"]
    question = result["question"]["question"]
    reply = result["replyBeforeQuestion"]
    assert "ServiceNowITSMSystemReadExecution" in reply
    assert "ServiceNowITSMSystemWriteExecution" in reply
    assert "13 active and 2 inactive" in reply
    for technical in ("Selected agent:", "Environment:", "Component hash"):
        assert technical not in reply
    assert result["componentHash"]
    assert "unrelated topics remain unchanged" in question
    assert "ServiceNowITSMSystemReadExecution" not in question
    for instruction in (
        "Purpose:",
        "Owner:",
        "Open Employee",
        "Copilot Studio",
        "http://",
        "https://",
        "→ Topics",
        "**Phases**",
        "✅",
        "🔄",
        "⬜",
        "❌",
    ):
        assert instruction not in question
    assert not (tmp_path / ".local/connect").exists()


def test_topic_action_handoff_all_active_is_verified_noop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _itsm_components()
    context = {
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {"id": ENVIRONMENT_ID, "ring": "test"},
        "snapshotPath": tmp_path / "components.json",
    }
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: SimpleNamespace(
            fetch_components=lambda _agent_id: components
        ),
    )

    with snow.product_profile_context("itsm"):
        result = snow.topic_action_handoff(context)

    assert result["decision"] == "verified-noop"
    assert result["actionResult"] == "applied"
    assert result["reason"] == "all-topics-active"


def test_topic_action_handoff_has_hr_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _components(CONNECTION_ID)
    components["botComponentChanges"][0]["component"]["state"] = "Inactive"
    components["botComponentChanges"][0]["component"]["status"] = "Inactive"
    context = {
        **_context(),
        "snapshotPath": tmp_path / "components.json",
    }
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: SimpleNamespace(
            fetch_components=lambda _agent_id: components
        ),
    )

    result = snow.topic_action_handoff(context)

    assert result["decision"] == "question-required"
    assert result["profile"] == "hrsd"
    question = result["question"]["question"]
    reply = result["replyBeforeQuestion"]
    assert "Inactive ServiceNow HRSD topics" in reply
    for technical in ("Selected agent:", "Environment:", "Component hash"):
        assert technical not in reply
    assert result["componentHash"]
    assert question == (
        "Only topics in the inventory listed above are in scope; unrelated "
        "topics remain unchanged."
    )
    assert "Selected agent:" not in question
    assert "Current topic inventory:" not in question
    assert "Inactive ServiceNow HRSD topics" not in question
    assert result["question"]["header"] == (
        "Should we enable the inactive ServiceNow topics?"
    )
    assert result["question"]["options"] == [
        {"label": "Yes"},
        {"label": "No"},
    ]
    assert "Purpose:" not in question
    assert "Owner:" not in question
    assert "Copilot Studio" not in question
    assert "https://" not in question


_TECHNICAL_CARD_BLOCKS = (
    "**Current task**",
    "**Where and how**",
    "**Expected nonsecret evidence**",
    "**Completion boundary**",
    "Responsible role:",
    "Realm:",
)


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_maker_phase_lead_ins_bridge_context_before_where_and_how(
    profile: str,
) -> None:
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )

    def state(mapping: dict | None) -> dict:
        evidence: dict = {}
        if mapping is not None:
            evidence["identityMapping"] = mapping
        return {
            "adminSetup": {
                "preflight": {"instanceName": "dev123"},
                "phaseHandoffs": {},
            },
            "evidence": evidence,
        }

    def guidance(phase_id: str, value: dict) -> str:
        return snow._current_task_guidance(
            context,
            value,
            phase_id=phase_id,
            role="ESS Maker / Agent Developer",
        )

    mapping = {
        "serviceNowAdministratorConfirmed": True,
        "tokenClaimName": "employee_id",
        "serviceNowUserField": "employee_number",
    }
    with snow.product_profile_context(profile):
        known = guidance("credential", state(mapping))
        unknown = guidance("credential", state(None))
        with pytest.raises(snow.ServiceNowConnectError):
            guidance("agent-connection", state(None))
        portal = guidance("portal-url", state(None))
        test = guidance("test", state(None))

    audience = "HR" if profile == "hrsd" else "IT"
    saved = (
        "Your ServiceNow administrator has confirmed that the configuration "
        "is saved, using `employee_id` as the User Claim and "
        "**employee_number** as the User Field.\n\n"
        "Next, create the sign-in connection"
    )
    create = (
        f"Next, create the sign-in connection that Employee Self-Service "
        f"{audience} will use to access ServiceNow. This part happens in "
        "Copilot Studio:\n\n1. Open **"
    )
    assert saved in known
    assert known.index(saved) < known.index(create)
    assert "has confirmed that the configuration is saved" not in unknown
    assert create in known and create in unknown
    for text in (known, unknown):
        assert "2. Go to **Settings > Connection Settings > ServiceNow > " in (
            text
        )
        assert "   - **Authentication type:** Microsoft Entra ID User Login\n" in (
            text
        )
        assert "   - **Resource URI:** `" in text
        assert (
            "   - **Instance name:** `dev123`—not the full URL\n"
            "4. Complete the connection creation.\n\n"
            "When you're done, answer the question below. You won't need "
            "to resend the administrator replies.\n\n"
            f"After that, we'll test an {audience} request with your "
            "account to check sign-in and employee matching."
        ) in text
        for technical in _TECHNICAL_CARD_BLOCKS:
            assert technical not in text
        assert "**Expected form values" not in text
        assert "Part 2" not in text
    record_noun = "case" if profile == "hrsd" else "ticket"
    assert portal == (
        f"Next, we'll make sure the agent's {audience} {record_noun} links "
        "open in the right employee portal.\n\n"
        "What is the full HTTPS base URL of your ServiceNow employee "
        "portal? It may differ from the instance URL, so we won't assume "
        "`/sp` or `/esc`."
    )
    assert snow.has_wait_cue(portal)
    if profile == "hrsd":
        expected_test = (
            "We're ready to try an HR request.\n\n"
            "In **Employee Self-Service HR's Test pane**, run a request that "
            "should return your real ServiceNow data—for example, **\"Show "
            "my open HR cases,\"** if you have open cases.\n\n"
            "When you've run it, answer the question below. You don't need "
            "to share case contents.\n\n"
            "You can also finish without testing; the integration will "
            "remain untested."
        )
    else:
        expected_test = (
            "We're ready to try an IT request.\n\n"
            "In **Employee Self-Service IT's Test pane**, run a request that "
            "should return your real ServiceNow data—for example, **\"Show "
            "my open IT tickets,\"** if you have open tickets.\n\n"
            "When you've run it, answer the question below. You don't need "
            "to share ticket contents.\n\n"
            "You can also finish without testing; the integration will "
            "remain untested."
        )
    assert expected_test == test
    assert "Required prompt" not in test


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_portal_url_ask_is_plain_text_per_setup_mode(
    profile: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )

    def state(**extra: Any) -> dict:
        value: dict = {
            "adminSetup": {
                "preflight": {"instanceName": "dev123"},
                "phaseHandoffs": {},
            },
            "evidence": {},
        }
        value.update(extra)
        return value

    custom = state()
    custom["evidence"]["identityMapping"] = {
        "serviceNowAdministratorConfirmed": True,
        "tokenClaimName": "employee_id",
        "serviceNowUserField": "employee_number",
    }
    standard = state()
    standard["evidence"]["identityMapping"] = {
        "serviceNowAdministratorConfirmed": True,
        "tokenClaimName": "upn",
        "serviceNowUserField": "email",
    }
    audience = "HR" if profile == "hrsd" else "IT"
    other = "IT" if profile == "hrsd" else "HR"
    singular = "case" if profile == "hrsd" else "ticket"
    plural = "cases" if profile == "hrsd" else "tickets"

    def guidance(value: dict) -> str:
        return snow._current_task_guidance(
            context,
            value,
            phase_id="portal-url",
            role="ESS Maker / Agent Developer",
        )

    with snow.product_profile_context(profile):
        monkeypatch.setattr(
            snow, "_other_agent_already_connected", lambda *_: False
        )
        first = guidance(standard)
        payroll = guidance(custom)
        existing = guidance(state(existingIdentity={"kind": "knowledge"}))
        monkeypatch.setattr(
            snow, "_other_agent_already_connected", lambda *_: True
        )
        second = guidance(standard)

    assert first.endswith(
        "What is the full HTTPS base URL of your ServiceNow employee "
        "portal? It may differ from the instance URL, so we won't assume "
        "`/sp` or `/esc`."
    )
    assert payroll == (
        f"Next, we'll make sure {audience} {singular} links open in the "
        "employee portal.\n\n"
        "What is the full HTTPS base URL employees should use for "
        f"{audience} {plural}?"
    )
    assert existing == (
        f"Next, we'll make sure the agent's {singular} links open in the "
        "employee portal.\n\n"
        "What is the full HTTPS base URL employees should use for "
        f"{audience} {plural}? It may differ from the ServiceNow instance "
        "URL."
    )
    assert second == (
        f"Next, we'll make sure the {audience} agent's {singular} links "
        "open in the right employee portal.\n\n"
        "What is the full HTTPS base URL of the portal employees should "
        f"use for {audience} {plural}? It may differ from the {other} "
        "portal."
    )
    for text in (first, payroll, existing, second):
        assert snow.has_wait_cue(text)
        assert "ask_user" not in text


def test_portal_url_docs_describe_a_typed_input_card() -> None:
    root = snow.SOLUTION_ROOT / "src" / "skills" / "connect"
    for profile in ("hrsd", "itsm"):
        text = (
            root / f"servicenow-da-{profile}" / "actions"
            / "configure-portal-url.md"
        ).read_text(encoding="utf-8")
        assert "typed input card built by the controller" in text
        assert "visible-handoff-question:v1 -->" not in text
        assert "What is the full HTTPS base URL of your ServiceNow" not in text
        assert "allowFreeformInput\": true" not in text


@pytest.mark.parametrize(
    ("profile", "phase_role"),
    (
        ("hrsd", "ESS Maker / Agent Developer"),
        ("itsm", "ESS Maker / Agent Developer"),
    ),
)
def test_topic_operational_guidance_is_in_ordinary_reply(
    profile: str,
    phase_role: str,
) -> None:
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    state = {
        "adminSetup": {
            "preflight": {"instanceName": "dev123"},
            "phaseHandoffs": {},
        },
        "evidence": {},
    }

    with snow.product_profile_context(profile):
        ordinary = snow._current_task_guidance(
            context,
            state,
            phase_id="topics",
            role=phase_role,
        )
        expected_url = snow.maker_portal_links(context)[
            "copilotStudioAgent"
        ]["url"]

    assert ordinary == (
        f"We'll save that portal URL and turn on the built-in ServiceNow "
        f"{'HR' if profile == 'hrsd' else 'IT'} topics, including system "
        "topics. Unrelated topics will stay unchanged."
    )
    for technical in _TECHNICAL_CARD_BLOCKS:
        assert technical not in ordinary
    assert expected_url not in ordinary
    assert product.provider_key not in ordinary


def test_topic_action_handoff_reuses_only_current_keep_current(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _itsm_components()
    components["botComponentChanges"][0]["component"]["state"] = "Inactive"
    components["botComponentChanges"][0]["component"]["status"] = "Inactive"
    context = {
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {"id": ENVIRONMENT_ID, "ring": "test"},
        "snapshotPath": tmp_path / "components.json",
    }
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: SimpleNamespace(
            fetch_components=lambda _agent_id: components
        ),
    )
    with snow.product_profile_context("itsm"):
        state = snow._state_base(context, components)
        state["evidence"]["topics"] = {
            "kind": "maker-attestation",
            "status": "recorded",
            "customerChoice": "keep-current",
            "makerAttested": True,
            "boundComponentHash": snow._component_hash(components),
        }
        snow._write_json_atomic(snow._lifecycle_state_path(context), state)
        current = snow.topic_action_handoff(context)
        state["evidence"]["topics"]["boundComponentHash"] = "stale"
        snow._write_json_atomic(snow._lifecycle_state_path(context), state)
        stale = snow.topic_action_handoff(context)

    assert current["decision"] == "verified-noop"
    assert current["reason"] == "current-keep-current-attestation"
    assert stale["decision"] == "question-required"


def test_topic_action_handoff_zero_and_fetch_failures_are_explicit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context = {
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {"id": ENVIRONMENT_ID, "ring": "test"},
        "snapshotPath": tmp_path / "components.json",
    }
    empty = _itsm_components()
    empty["botComponentChanges"] = []
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context("itsm"):
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: SimpleNamespace(
                fetch_components=lambda _agent_id: empty
            ),
        )
        with pytest.raises(snow.ServiceNowConnectError, match="no ServiceNow ITSM"):
            snow.topic_action_handoff(context)
        malformed = _itsm_components()
        malformed["botComponentChanges"] = {"invalid": True}
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: SimpleNamespace(
                fetch_components=lambda _agent_id: malformed
            ),
        )
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="invalid topic collection",
        ):
            snow.topic_action_handoff(context)
        monkeypatch.setattr(
            snow,
            "_agentbuilder_client",
            lambda _context: SimpleNamespace(
                fetch_components=lambda _agent_id: (_ for _ in ()).throw(
                    snow.AgentBuilderHTTPError("Component fetch", 403)
                )
            ),
        )
        with pytest.raises(snow.AgentBuilderHTTPError):
            snow.topic_action_handoff(context)


def test_resume_handoff_consumes_controller_and_returns_exact_action(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    components = _itsm_components()
    for suffix in (
        "ServiceNowITSMSystemReadExecution",
        "ServiceNowITSMSystemWriteExecution",
    ):
        components["botComponentChanges"].append(
            {
                "$kind": "BotComponentInsert",
                "component": {
                    "$kind": "DialogComponent",
                    "id": str(uuid.uuid4()),
                    "displayName": suffix,
                    "schemaName": f"{snow.IT_SCHEMA_NAME}.topic.{suffix}",
                    "state": "Inactive",
                    "status": "Inactive",
                    "dialog": {"$kind": "TaskDialog"},
                },
            }
        )
    for change in components["botComponentChanges"]:
        if str(change["component"].get("schemaName") or "").endswith(
            ("SystemReadExecution", "SystemWriteExecution")
        ):
            continue
        if "ServiceNowITSM" in str(
            change["component"].get("schemaName") or ""
        ):
            change["component"]["state"] = "Active"
            change["component"]["status"] = "Active"
    context = {
        "root": tmp_path,
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {
            "id": ENVIRONMENT_ID,
            "tenant_id": TENANT_ID,
            "ring": "test",
        },
        "snapshotPath": tmp_path / "components.json",
    }
    _write_resume_contract_and_state(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: SimpleNamespace(
            fetch_components=lambda _agent_id: components
        ),
    )

    with snow.product_profile_context("itsm"):
        gated = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )
        availability = gated["transport"]["businessGroupAvailability"]
        result = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
            roles_available=True,
            availability_group_id=availability["currentGroup"]["id"],
            availability_context_sha256=availability[
                "contextIdentitySha256"
            ],
        )

    assert result["lifecycle"]["decision"] == "run-action"
    assert result["lifecycle"]["phase"]["id"] == "topics"
    assert result["action"] == {
        "decision": "read-action-doc",
        "actionDoc": (
            "src/skills/connect/servicenow-da-itsm/"
            "actions/prepare-topics.md"
        ),
    }
    assert result["progress"]["currentPhase"]["label"] == (
        "Prepare ServiceNow topics"
    )
    internal = result["progress"]["internal"]
    assert internal["currentPhase"]["startText"] == (
        "Moving on to Turn on the built-in ServiceNow topics"
    )
    assert result["progress"]["completedCount"] == 1
    assert internal["groupedFinalText"] is None
    assert result["transport"]["businessGroupAvailability"][
        "gateRequired"
    ] is False
    assert result["transport"]["businessGroupAvailability"]["question"] is None

    with snow.product_profile_context("itsm"):
        checkpoint_result = snow.resume_handoff(
            context,
            executed_actions=frozenset({"topics"}),
            verified_phases=frozenset({"preflight"}),
        )

    command = checkpoint_result["checkpoints"]["commands"][0]
    assert command["target"] == "SN-DA-ITSM-TOPICS-001"
    assert command["argv"][command["argv"].index("--agent-slug") + 1] == (
        "employee-self-service-it"
    )
    assert command["expectedIdentity"] == {
        "provider": "servicenow-da-itsm",
        "profile": "itsm",
        "agentSlug": "employee-self-service-it",
        "agentId": AGENT_ID,
        "environmentId": ENVIRONMENT_ID,
    }
    assert ".local/config.json.activeAgent" not in command["command"]


@pytest.mark.parametrize(
    ("profile", "agent_id", "agent_slug"),
    (
        ("hrsd", AGENT_ID, "employee-self-service-hr"),
        ("itsm", OTHER_AGENT_ID, "employee-self-service-it"),
    ),
)
def test_resume_handoff_withholds_preflight_checkpoint_for_pending_instance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent_id: str,
    agent_slug: str,
) -> None:
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
    )
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    contract_path = (
        tmp_path
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _components())
        state["attested"] = True
        state["attestedAt"] = "2026-10-29T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": (
                    "in-progress"
                    if phase["id"] == "preflight"
                    else "pending"
                ),
                "checkpointResults": (
                    {
                        phase["checkpoints"][0]: "NotConfigured",
                    }
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        question, choices, manual_question = (
            snow._preflight_instance_question(
                context=context,
                candidates=["dev184242"],
                discovery_error=None,
            )
        )
        state["adminSetup"]["preflight"]["discovery"] = {
            "instanceInputRequired": True,
            "instanceQuestion": question,
            "manualInstanceQuestion": manual_question,
            "instanceChoices": choices,
        }
        snow._write_lifecycle_state(context, state)
        result = snow.resume_handoff(
            context,
            executed_actions=frozenset({"preflight"}),
        )

    assert result["lifecycle"]["decision"] == "run-checkpoints"
    assert "checkpoints" not in result
    assert "action" not in result
    pending = result["pendingInput"]
    assert pending["kind"] == "instance-confirmation"
    assert pending["phase"] == "preflight"
    assert pending["question"] == question
    assert pending["manualQuestion"] == manual_question
    assert pending["choiceValues"] == choices
    body = pending["question"]["question"]
    assert "dev184242" in body
    assert "Progress" not in body
    assert "Connection progress" not in body
    assert "**Phases**" not in body
    assert snow._SETUP_LEAD in (
        result["transport"]["internal"]["ordinaryReply"]["text"]
    )
    assert result["transport"]["businessGroupAvailability"][
        "gateRequired"
    ] is False
    assert result["transport"]["businessGroupAvailability"]["question"] is None
    assert "**Problem**" not in body
    assert "**Category**" not in body
    assert "**Check again and resume**" not in body


def test_resume_handoff_allows_preflight_checkpoint_after_instance_recorded(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = "itsm"
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    contract_path = (
        tmp_path
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _components())
        state["attested"] = True
        state["attestedAt"] = "2026-10-29T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": (
                    "in-progress"
                    if phase["id"] == "preflight"
                    else "pending"
                ),
                "checkpointResults": {},
            }
            for phase in contract["phases"]
        }
        state["adminSetup"]["preflight"]["instanceName"] = "dev184242"
        state["adminSetup"]["preflight"]["discovery"] = {
            "instanceInputRequired": False,
        }
        snow._write_lifecycle_state(context, state)
        result = snow.resume_handoff(
            context,
            executed_actions=frozenset({"preflight"}),
        )

    assert "pendingInput" not in result
    assert result["checkpoints"]["commands"][0]["target"] == (
        "SN-DA-ITSM-ADMIN-PREFLIGHT-001"
    )


@pytest.mark.parametrize(
    ("provider", "has_plugin_phase"),
    [
        ("servicenow-da-hrsd", True),
        ("servicenow-da-itsm", False),
    ],
)
def test_phase_progress_uses_provider_contract_labels_and_order(
    provider: str,
    has_plugin_phase: bool,
) -> None:
    contract = json.loads(
        (
            snow.SOLUTION_ROOT
            / "src"
            / "skills"
            / "connect"
            / provider
            / "contract.json"
        ).read_text(encoding="utf-8")
    )
    state = {
        "phases": {
            phase["id"]: {
                "status": "pending",
                "checkpointResults": {},
            }
            for phase in contract["phases"]
        }
    }
    first = contract["phases"][0]

    progress = snow._build_phase_progress(
        contract,
        state,
        {
            "decision": "run-action",
            "phase": {"id": first["id"]},
        },
        executed_actions=frozenset(),
        verified_phases=frozenset(),
    )

    assert [item["label"] for item in progress["items"]] == [
        phase["label"] for phase in contract["phases"]
    ]
    assert (
        "Confirm HR Service Delivery Core is installed and ready"
        in [item["label"] for item in progress["items"]]
    ) is has_plugin_phase
    expected_customer_labels = [
        "Review the current setup",
        *(
            ["Confirm HR ServiceNow prerequisites"]
            if has_plugin_phase
            else []
        ),
        "Confirm Microsoft Entra identity details",
        "Confirm ServiceNow sign-in and user mapping",
        "Connect ServiceNow to this agent",
        "Turn on the built-in ServiceNow topics",
        "Set the employee portal URL",
        "Test a ServiceNow request",
    ]
    assert [item["customerLabel"] for item in progress["items"]] == (
        expected_customer_labels
    )
    assert progress["headline"] == "SET UP SERVICENOW"


def _real_contract(provider: str) -> dict[str, object]:
    return json.loads(
        (
            snow.SOLUTION_ROOT
            / "src"
            / "skills"
            / "connect"
            / provider
            / "contract.json"
        ).read_text(encoding="utf-8")
    )


def test_phase_progress_distinguishes_reused_manual_recheck_and_blocked() -> None:
    contract = _real_contract("servicenow-da-itsm")
    statuses = {
        "preflight": ("done", {"A": "Manual"}),
        "entra-registration": ("done", {"B": "Manual"}),
        "servicenow-oidc": ("done", {"C": "Passed"}),
        "credential": ("pending", {}),
        "topics": ("blocked", {"E": "Failed"}),
        "portal-url": ("pending", {}),
        "test": ("pending", {}),
    }
    state = {
        "adminSetup": {
            "phaseHandoffs": {
                "preflight": {"status": "reused"},
            }
        },
        "phases": {
            phase_id: {"status": status, "checkpointResults": results}
            for phase_id, (status, results) in statuses.items()
        },
    }

    progress = snow._build_phase_progress(
        contract,
        state,
        {
            "decision": "run-checkpoints",
            "phase": {"id": "servicenow-oidc"},
        },
        executed_actions=frozenset(),
        verified_phases=frozenset({"preflight", "entra-registration"}),
    )

    assert [item["status"] for item in progress["items"]] == [
        "complete-reused",
        "complete-manual",
        "rechecking",
        "pending",
        "needs-attention",
        "pending",
        "pending",
    ]
    assert progress["items"][0]["text"] == "Reused — checked"
    assert progress["items"][1]["text"] == "Complete — admin confirmed"
    internal = progress["internal"]["currentPhase"]
    assert internal["startText"] == (
        "Checking Confirm ServiceNow sign-in and user mapping again"
    )
    assert internal["waitingText"] == (
        "We're waiting for your ServiceNow administrator's "
        "saved-configuration confirmation, User Claim, and User Field.\n\n"
        "When you return, we'll ask for those items. Don't include "
        "employee identifiers or secrets. You won't need to repeat the "
        "Entra values."
    )
    entra_progress = snow._build_phase_progress(
        contract,
        state,
        {
            "decision": "run-checkpoints",
            "phase": {"id": "entra-registration"},
        },
        executed_actions=frozenset(),
        verified_phases=frozenset({"preflight"}),
    )
    assert entra_progress["internal"]["currentPhase"]["waitingText"] == (
        "We're waiting for your Entra administrator's Application (client) ID "
        "and, if they did Part 4, the claim name.\n\n"
        "When you return, we'll ask for their reply. You won't need "
        "to repeat anything you've already sent."
    )
    other_progress = snow._build_phase_progress(
        contract,
        state,
        {"decision": "run-checkpoints", "phase": {"id": "topics"}},
        executed_actions=frozenset(),
        verified_phases=frozenset({"preflight"}),
    )
    other_waiting = other_progress["internal"]["currentPhase"]["waitingText"]
    assert other_waiting.startswith("Waiting — ")
    assert other_waiting.endswith(
        "please provide the requested information to continue."
    )
    grouped = progress["internal"]["groupedText"]
    assert "Review the current setup" not in grouped
    assert "- ✅ Confirm Microsoft Entra identity details" in grouped
    assert "- ❌ Turn on the built-in ServiceNow topics — needs attention" in grouped


def test_hrsd_plugin_waiting_text_is_fixed_in_doc() -> None:
    doc = (
        Path(__file__).resolve().parents[2]
        / "solutions"
        / "ess-maker-skills"
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da-hrsd"
        / "actions"
        / "verify-plugin-prerequisites.md"
    ).read_text(encoding="utf-8")
    assert (
        "HR setup is waiting for your ServiceNow administrator to confirm "
        "that the HR Service Delivery Core plugin is installed and active.\n\n"
        "  When you have that confirmation, we'll continue "
        "with the Entra handoff. You won't need to restart."
    ) in doc.replace("\r\n", "\n")


def test_phase_progress_does_not_complete_after_action_only() -> None:
    contract = _real_contract("servicenow-da-itsm")
    state = {
        "phases": {
            phase["id"]: {"status": "pending", "checkpointResults": {}}
            for phase in contract["phases"]
        }
    }
    state["phases"]["topics"] = {
        "status": "in-progress",
        "actionApplied": True,
        "checkpointResults": {"TOPICS": "NotConfigured"},
    }

    progress = snow._build_phase_progress(
        contract,
        state,
        {
            "decision": "run-checkpoints",
            "phase": {"id": "topics"},
        },
        executed_actions=frozenset({"topics"}),
        verified_phases=frozenset(),
    )

    topics = next(i for i in progress["items"] if i["id"] == "topics")
    assert topics["status"] == "checking"
    assert progress["completedCount"] == 0
    assert progress["internal"]["groupedFinalText"] is None
    assert progress["internal"]["currentPhase"]["startText"] == snow._SETUP_LEAD


def test_phase_progress_grouped_text_follows_transitions_wait_and_error(
) -> None:
    contract = _real_contract("servicenow-da-itsm")
    pending = {
        phase["id"]: {"status": "pending", "checkpointResults": {}}
        for phase in contract["phases"]
    }
    initial_state = {"phases": json.loads(json.dumps(pending))}
    transitioned_state = {"phases": json.loads(json.dumps(pending))}
    transitioned_state["phases"]["preflight"] = {
        "status": "done",
        "checkpointResults": {"PRE": "Passed"},
    }
    transitioned_state["phases"]["entra-registration"]["status"] = (
        "in-progress"
    )

    initial = snow._build_phase_progress(
        contract,
        initial_state,
        {"decision": "run-action", "phase": {"id": "preflight"}},
        executed_actions=frozenset(),
        verified_phases=frozenset(),
    )
    transitioned = snow._build_phase_progress(
        contract,
        transitioned_state,
        {
            "decision": "run-action",
            "phase": {"id": "entra-registration"},
        },
        executed_actions=frozenset(),
        verified_phases=frozenset({"preflight"}),
    )

    assert "- ⬜ Confirm Microsoft Entra identity details" in (
        initial["internal"]["groupedText"]
    )
    assert "- ✅" not in initial["internal"]["groupedText"]
    grouped = transitioned["internal"]["groupedText"]
    assert "Review the current setup" not in grouped
    assert "- ⚙️ Confirm Microsoft Entra identity details" in grouped
    assert "Moving on to Confirm Microsoft Entra identity details" in grouped
    assert "Connection progress:" not in grouped
    assert "questionText" not in transitioned["currentPhase"]
    current = transitioned["internal"]["currentPhase"]
    assert "- ⏳ Confirm Microsoft Entra identity details" in (
        current["groupedWaitingText"]
    )
    assert "⚙️" not in current["groupedWaitingText"]
    assert "- ❌ Confirm Microsoft Entra identity details — needs attention" in (
        current["groupedErrorText"]
    )


def test_phase_progress_final_text_requires_every_current_verified_marker() -> None:
    contract = _real_contract("servicenow-da-itsm")
    state = {
        "phases": {
            phase["id"]: {
                "status": "done",
                "checkpointResults": {"X": "Passed"},
            }
            for phase in contract["phases"]
        }
    }
    state["phases"]["test"]["checkpointResults"] = {"TEST": "Manual"}
    all_ids = frozenset(phase["id"] for phase in contract["phases"])

    incomplete = snow._build_phase_progress(
        contract,
        state,
        {"decision": "complete"},
        executed_actions=frozenset(),
        verified_phases=all_ids - {"portal-url"},
    )
    with snow.product_profile_context("itsm"):
        complete = snow._build_phase_progress(
            contract,
            state,
            {"decision": "complete"},
            executed_actions=frozenset(),
            verified_phases=all_ids,
        )

    assert incomplete["internal"]["groupedFinalText"] is None
    portal = next(i for i in incomplete["items"] if i["id"] == "portal-url")
    assert portal["status"] == "rechecking"
    final = complete["internal"]["groupedFinalText"]
    assert final.endswith(
        "Creating tickets and sign-in for other employees haven't been "
        "verified."
    )
    assert (
        "**Congratulations!**\n\n"
        "Your ServiceNow connection worked for the IT ticket lookup.\n\n"
        "Employee Self-Service IT returned the tickets you expected in the "
        "Test pane."
    ) in final
    assert final.startswith("**SET UP SERVICENOW**")
    assert "Responsible role:" not in final
    assert "Connection progress:" not in final
    assert "- ✅ Test a ServiceNow request\n" in final
    assert "Publish agent" not in final
    assert "- ✅ Set the employee portal URL\n" in final
    assert "- ⬜" not in final


@pytest.mark.parametrize(
    "provider",
    ("servicenow-da-hrsd", "servicenow-da-itsm"),
)
def test_portal_phase_reenters_action_when_checkpoint_is_incomplete(
    tmp_path: Path,
    provider: str,
) -> None:
    source = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / provider
        / "contract.json"
    )
    contract = json.loads(source.read_text(encoding="utf-8"))
    contract_path = (
        tmp_path
        / "src"
        / "skills"
        / "connect"
        / provider
        / "contract.json"
    )
    contract_path.parent.mkdir(parents=True)
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    agent_slug = "employee-self-service-it"
    phases = {}
    verified = set()
    before_portal = True
    for phase in contract["phases"]:
        phase_id = phase["id"]
        if phase_id == "portal-url":
            before_portal = False
            phases[phase_id] = {
                "status": "in-progress",
                "actionApplied": True,
                "checkpointResults": {
                    phase["checkpoints"][0]: "NotConfigured"
                },
            }
        elif before_portal:
            phases[phase_id] = {
                "status": "done",
                "checkpointResults": {
                    phase["checkpoints"][0]: "Passed"
                },
            }
            verified.add(phase_id)
        else:
            phases[phase_id] = {
                "status": "pending",
                "checkpointResults": {},
            }
    state_path = (
        tmp_path
        / ".local"
        / "connect"
        / provider
        / "agents"
        / agent_slug
        / "lifecycle.json"
    )
    state_path.parent.mkdir(parents=True)
    lifecycle_state = {
        "provider": provider,
        "agentSlug": agent_slug,
        "attested": True,
        "acceptedContractRevision": contract["contractRevision"],
        "phases": phases,
    }
    state_path.write_text(json.dumps(lifecycle_state), encoding="utf-8")

    decision = snow.decide_next_step(
        tmp_path,
        provider=provider,
        agent_slug=agent_slug,
        verified_phases=frozenset(verified),
    )

    assert decision["decision"] == "run-action"
    assert decision["phase"]["id"] == "portal-url"
    assert decision["phase"]["resumeActionWhenIncomplete"] is True
    progress = snow._build_phase_progress(
        contract,
        lifecycle_state,
        decision,
        executed_actions=frozenset(),
        verified_phases=frozenset(verified),
    )
    assert progress["currentPhase"]["customerLabel"] == (
        "Set the employee portal URL"
    )
    assert "- ❌ Set the employee portal URL — needs attention" in (
        progress["internal"]["currentPhase"]["groupedErrorText"]
    )


def _write_resume_contract(root: Path) -> None:
    contract_path = (
        root
        / "src/skills/connect/servicenow-da-itsm/contract.json"
    )
    contract_path.parent.mkdir(parents=True, exist_ok=True)
    contract_path.write_text(
        json.dumps(
            {
                "contractRevision": 1,
                "provider": "servicenow-da-itsm",
                "displayName": "ServiceNow ITSM",
                "phases": [
                    {
                        "id": "preflight",
                        "label": "Review the current setup",
                        "checkpoints": ["PRE-001"],
                    },
                    {
                        "id": "topics",
                        "label": "Prepare ServiceNow topics",
                        "checkpoints": ["SN-DA-ITSM-TOPICS-001"],
                        "actionDoc": (
                            "src/skills/connect/servicenow-da-itsm/"
                            "actions/prepare-topics.md"
                        ),
                        "actionExecution": "once",
                        "resumeActionWhenIncomplete": True,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )


def test_resume_handoff_cli_initializes_preflight_without_role_question(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seed_it_setup(tmp_path, enrolled=False)
    product = snow.ITSM_PROFILE
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_bytes(source_contract.read_bytes())
    snapshot = tmp_path / "components.json"
    snapshot.write_text(json.dumps(_itsm_components()), encoding="utf-8")
    context = _profile_context(
        "itsm",
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context["root"] = tmp_path
    context["snapshotPath"] = snapshot
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: context)
    connect_root = tmp_path / ".local" / "connect"
    monkeypatch.chdir(tmp_path)

    assert snow.main(
        [
            "--provider",
            "servicenow-da-itsm",
            "--agent-slug",
            "employee-self-service-it",
            "resume-handoff",
        ]
    ) == 0

    result = json.loads(capsys.readouterr().out)
    assert result["lifecycle"]["decision"] == "run-action"
    assert result["lifecycle"]["phase"]["id"] == "preflight"
    availability = result["transport"]["businessGroupAvailability"]
    assert availability["gateRequired"] is False
    assert availability["question"] is None
    assert "Complete these milestones to finish connecting ServiceNow to this agent." in (
        result["transport"]["internal"]["ordinaryReply"]["text"]
    )
    state_path = (
        connect_root
        / "servicenow-da-itsm"
        / "agents"
        / "employee-self-service-it"
        / "lifecycle.json"
    )
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["attested"] is True
    assert state["acceptedContractRevision"] == 12
    assert state["businessGroupAcknowledgements"] == {}


def test_resume_handoff_cli_preserves_business_group_answer_context(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    captured: list[tuple[bool | None, str | None, str | None]] = []
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: _context())

    def fake_resume(
        _context: dict,
        *,
        executed_actions: frozenset[str],
        verified_phases: frozenset[str],
        roles_available: bool | None,
        availability_group_id: str | None,
        availability_context_sha256: str | None,
    ) -> dict:
        del executed_actions, verified_phases
        captured.append(
            (
                roles_available,
                availability_group_id,
                availability_context_sha256,
            )
        )
        return {
            "rolesAvailable": roles_available,
            "group": availability_group_id,
            "context": availability_context_sha256,
        }

    monkeypatch.setattr(snow, "resume_handoff", fake_resume)

    assert snow.main(["resume-handoff"]) == 0
    assert _cli_output_without_rules(capsys) == {
        "rolesAvailable": None,
        "group": None,
        "context": None,
    }
    assert snow.main(
        [
            "resume-handoff",
            "--roles-available",
            "yes",
            "--business-group-id",
            "maker-configuration",
            "--availability-context-sha256",
            "a" * 64,
        ]
    ) == 0
    assert _cli_output_without_rules(capsys) == {
        "rolesAvailable": True,
        "group": "maker-configuration",
        "context": "a" * 64,
    }
    assert snow.main(
        [
            "resume-handoff",
            "--roles-available",
            "no",
            "--business-group-id",
            "maker-configuration",
            "--availability-context-sha256",
            "a" * 64,
        ]
    ) == 0
    assert _cli_output_without_rules(capsys) == {
        "rolesAvailable": False,
        "group": "maker-configuration",
        "context": "a" * 64,
    }
    assert captured == [
        (None, None, None),
        (True, "maker-configuration", "a" * 64),
        (False, "maker-configuration", "a" * 64),
    ]


@pytest.mark.parametrize(
    "command",
    (
        "validation-realm-handoff",
        "validate-realm",
        "record-realm-deployment",
        "record-realm-runtime-plan",
        "record-realm-binding",
        "record-realm-test",
    ),
)
def test_test_and_prod_realm_cli_commands_are_parked(
    command: str,
) -> None:
    with pytest.raises(SystemExit):
        snow.build_parser().parse_args([command])


def test_resume_handoff_cli_jit_group_no_is_byte_stable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile = "hrsd"
    product = snow.HRSD_PROFILE
    context = _profile_context(
        profile,
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context["root"] = tmp_path
    source_contract = snow.SOLUTION_ROOT / product.contract_path
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _target_profile_components(
            profile,
            instance_name="dev123",
        ))
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        state["adminSetup"]["phaseHandoffs"]["entra-registration"] = {
            "status": "completed",
            "evidence": {
                "kind": "structured-admin-attestation",
                "recordedAt": "2026-11-02T00:00:00Z",
                "clientId": APP_CLIENT_ID,
            },
        }
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] == "preflight" else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        state_path = snow._lifecycle_state_path(context)
        snow._write_lifecycle_state(context, state)
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: context)
    before = state_path.read_bytes()

    assert snow.main(
        [
            "--provider",
            product.provider_key,
            "--agent-slug",
            context["agent"]["workspace_slug"],
            "resume-handoff",
            "--verified-phase",
            "preflight",
        ]
    ) == 0
    first = json.loads(capsys.readouterr().out)
    availability = first["transport"]["businessGroupAvailability"]
    assert first["status"] == "business-group-availability-required"
    assert availability["currentGroup"]["id"] == "hr-prerequisite"
    assert availability["question"]["options"] == [
        {"label": "Yes"},
        {"label": "No"},
    ]

    command = [
        "--provider",
        product.provider_key,
        "--agent-slug",
        context["agent"]["workspace_slug"],
        "resume-handoff",
        "--verified-phase",
        "preflight",
        "--roles-available",
        "no",
        "--business-group-id",
        availability["currentGroup"]["id"],
        "--availability-context-sha256",
        availability["contextIdentitySha256"],
    ]
    assert snow.main(command) == 0
    first_no = json.loads(capsys.readouterr().out)
    assert snow.main(command) == 0
    repeated_no = json.loads(capsys.readouterr().out)

    assert first_no["status"] == "business-group-unavailable"
    assert first_no["transport"]["businessGroupAvailability"][
        "question"
    ] is None
    assert first_no["transport"]["businessGroupAvailability"][
        "questionSha256"
    ] == availability["questionSha256"]
    assert repeated_no["transport"]["businessGroupAvailability"][
        "questionSha256"
    ] == availability["questionSha256"]
    assert first_no["transport"]["businessGroupAvailability"][
        "unavailableReply"
    ] == repeated_no["transport"]["businessGroupAvailability"][
        "unavailableReply"
    ]
    assert first_no["renderBlock"]["text"] == first_no["transport"][
        "businessGroupAvailability"
    ]["unavailableReply"]
    assert state_path.read_bytes() == before


@pytest.mark.parametrize(
    ("profile", "agent_id", "agent_slug"),
    (
        ("hrsd", AGENT_ID, "employee-self-service-hr"),
        ("itsm", OTHER_AGENT_ID, "employee-self-service-it"),
    ),
)
def test_initial_plan_shows_business_groups_without_preflight_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent_id: str,
    agent_slug: str,
) -> None:
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=agent_id,
        agent_slug=agent_slug,
    )
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_bytes(source_contract.read_bytes())
    snapshot = tmp_path / "components.json"
    snapshot.write_text(
        json.dumps(
            _target_profile_components(profile, instance_name="dev123")
        ),
        encoding="utf-8",
    )
    context["snapshotPath"] = snapshot
    monkeypatch.chdir(tmp_path)

    with snow.product_profile_context(profile):
        initial = snow.resume_handoff(context)
        lifecycle_path = snow._lifecycle_state_path(context)

    transport = initial["transport"]
    ordinary = transport["internal"]["ordinaryReply"]["text"]
    availability = transport["businessGroupAvailability"]
    task_count = (
        len(json.loads(source_contract.read_text(encoding="utf-8"))["phases"])
        - 1
    )
    assert initial["lifecycle"]["phase"]["id"] == "preflight"
    assert ordinary.startswith("**SET UP SERVICENOW**")
    assert "Complete these milestones to finish connecting ServiceNow to this agent." in ordinary
    for removed in (
        "Automatic setup",
        "**Phases**",
        "Responsible role:",
        "Review the current setup",
        "Pending",
        "admin confirmed or reused",
    ):
        assert removed not in ordinary
    assert ordinary.count("- ⬜ ") == task_count
    assert "✅" not in ordinary
    assert availability["gateRequired"] is False
    assert availability["currentGroup"] is None
    assert availability["question"] is None
    assert "Ready to start?" not in ordinary
    assert lifecycle_path.exists()


@pytest.mark.parametrize(
    ("profile", "completed_phase", "expected_group", "expected_role"),
    (
        (
            "hrsd",
            "preflight",
            "hr-prerequisite",
            "ServiceNow admin",
        ),
        ("itsm", "preflight", "entra-identity", "Entra admin"),
    ),
)
def test_business_group_question_is_just_in_time_after_preflight(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    completed_phase: str,
    expected_group: str,
    expected_role: str,
) -> None:
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_bytes(source_contract.read_bytes())
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _itsm_components())
        state["attested"] = True
        state["attestedAt"] = "2026-11-02T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": (
                    "done"
                    if phase["id"] == completed_phase
                    else "pending"
                ),
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == completed_phase
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        path = snow._lifecycle_state_path(context)
        snow._write_lifecycle_state(context, state)
        before = path.read_bytes()
        gated = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )
        availability = gated["transport"]["businessGroupAvailability"]
        group_id = availability["currentGroup"]["id"]
        context_sha = availability["contextIdentitySha256"]
        first_no = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
            roles_available=False,
            availability_group_id=group_id,
            availability_context_sha256=context_sha,
        )
        second_no = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
            roles_available=False,
            availability_group_id=group_id,
            availability_context_sha256=context_sha,
        )

    assert availability["gateRequired"] is True
    assert availability["currentGroup"]["id"] == expected_group
    assert availability["currentGroup"]["role"] == expected_role
    expected_questions = {
        "hr-prerequisite": {
            "topic": "Admin availability",
            "header": "Is your ServiceNow administrator available to complete this step?",
            "question": "HR prerequisite",
            "options": [
                {"label": "Yes"},
                {"label": "No"},
            ],
            "allowFreeformInput": False,
        },
        "entra-identity": {
            "topic": "Admin availability",
            "header": "Is your Microsoft Entra administrator available to complete this step?",
            "question": "Entra identity",
            "options": [
                {"label": "Yes"},
                {"label": "No"},
            ],
            "allowFreeformInput": False,
        },
    }
    assert availability["question"] == expected_questions[expected_group]
    assert availability["question"]["question"] == availability[
        "currentGroup"
    ]["label"]
    elicitation = json.dumps(
        availability["question"],
        ensure_ascii=False,
    )
    assert "**Phases**" not in elicitation
    assert all(icon not in elicitation for icon in ("✅", "🔄", "⬜", "❌"))
    assert "Maker" not in availability["question"]["header"]
    assert "action" not in gated
    assert "checkpoints" not in gated
    assert "pendingInput" not in gated
    assert first_no["transport"]["businessGroupAvailability"]["question"] is None
    assert second_no["transport"]["businessGroupAvailability"][
        "question"
    ] is None
    assert first_no["transport"]["businessGroupAvailability"][
        "questionSha256"
    ] == second_no["transport"]["businessGroupAvailability"][
        "questionSha256"
    ]
    assert first_no["transport"]["businessGroupAvailability"][
        "unavailableReply"
    ] == second_no["transport"]["businessGroupAvailability"][
        "unavailableReply"
    ]
    wrapped = snow._with_agent_rules(second_no, "resume-handoff")
    assert wrapped["endTurn"] is True
    assert "pendingCard" not in wrapped
    assert wrapped["chatMessage"] == first_no["transport"][
        "businessGroupAvailability"
    ]["unavailableReply"]
    for jargon in (
        "business group",
        "lifecycle phase",
        "evidence",
        "attestation",
        "contract revision",
        "answer the same question",
    ):
        assert jargon not in wrapped["chatMessage"].lower()
    assert path.read_bytes() == before


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_unavailable_reply_is_plain_waiting_text_for_every_group(
    profile: str,
) -> None:
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    with snow.product_profile_context(profile):
        audience = snow._product_audience()
        agent = snow._display_agent_name(context)
        replies = {
            group_id: snow._availability_unavailable_reply(
                context, {"id": group_id}
            )
            for group_id in (
                "hr-prerequisite",
                "entra-identity",
                "servicenow-sso",
                "maker-configuration",
            )
        }
    assert replies["servicenow-sso"] == (
        f"The Entra values are confirmed for {audience}. Next, we're "
        "waiting for your ServiceNow administrator to confirm the saved "
        f"configuration, User Claim, and User Field for **{agent}**. When "
        "they're ready, answer the questions below. Don't "
        "include employee identifiers or secrets. You won't need to repeat "
        "the Entra values."
    )
    for reply in replies.values():
        lowered = reply.lower()
        for jargon in (
            "business group",
            "lifecycle",
            "evidence",
            "attestation",
            "contract revision",
            "security_admin",
            "answer the same question",
        ):
            assert jargon not in lowered
        assert "tenant" not in lowered


def test_grouped_ordinary_reply_uses_canonical_status_glyphs_without_mutation(
    tmp_path: Path,
) -> None:
    contract = json.loads(
        (
            snow.SOLUTION_ROOT
            / snow.HRSD_PROFILE.contract_path
        ).read_text(encoding="utf-8")
    )
    status_by_phase = {
        "preflight": ("complete-checked", "Complete — checked"),
        "plugin-prerequisites": ("complete-reused", "Reused — checked"),
        "entra-registration": ("current", "In progress"),
        "servicenow-oidc": ("rechecking", "Rechecking"),
        "credential": ("checking", "Checking"),
        "topics": ("needs-attention", "Needs attention"),
        "portal-url": ("pending", "Pending"),
        "test": ("complete-manual", "Complete — admin confirmed"),
    }
    phase_items = [
        {
            "id": phase["id"],
            "customerLabel": snow._phase_customer_label(
                phase["id"],
                phase["label"],
            ),
            "status": status_by_phase[phase["id"]][0],
            "text": status_by_phase[phase["id"]][1],
        }
        for phase in contract["phases"]
    ]
    state = {
        "sentinel": {"unchanged": True},
        "businessGroupAcknowledgements": {},
    }
    state_before = copy.deepcopy(state)
    context = _profile_context(
        "hrsd",
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context["root"] = tmp_path

    with snow.product_profile_context("hrsd"):
        transport = snow._business_group_transport(
            context=context,
            contract=contract,
            state=state,
            title="SET UP SERVICENOW",
            phase_items=phase_items,
            current_group=None,
            roles_available=None,
            availability_group_id=None,
            availability_context_sha256=None,
        )

    ordinary = transport["internal"]["ordinaryReply"]["text"]
    assert ordinary.splitlines()[4:] == [
        "---",
        "",
        "- ✅ Confirm HR ServiceNow prerequisites",
        "- ⚙️ Confirm Microsoft Entra identity details",
        "- ⬜ Confirm ServiceNow sign-in and user mapping",
        "- ⬜ Connect ServiceNow to this agent",
        "- ❌ Turn on the built-in ServiceNow topics — needs attention",
        "- ⬜ Set the employee portal URL",
        "- ✅ Test a ServiceNow request",
        "",
        "---",
    ]
    assert "Responsible role:" not in ordinary
    assert "Pending" not in ordinary
    assert transport["businessGroupAvailability"]["question"] is None
    assert state == state_before


@pytest.mark.parametrize(
    ("profile", "provider", "title", "labels"),
    (
        (
            "hrsd",
            "servicenow-da-hrsd",
            "SET UP SERVICENOW",
            [
                "Confirm HR ServiceNow prerequisites",
                "Confirm Microsoft Entra identity details",
                "Confirm ServiceNow sign-in and user mapping",
                "Connect ServiceNow to this agent",
                "Turn on the built-in ServiceNow topics",
                "Set the employee portal URL",
                "Test a ServiceNow request",
            ],
        ),
        (
            "itsm",
            "servicenow-da-itsm",
            "SET UP SERVICENOW",
            [
                "Confirm Microsoft Entra identity details",
                "Confirm ServiceNow sign-in and user mapping",
                "Connect ServiceNow to this agent",
                "Turn on the built-in ServiceNow topics",
                "Set the employee portal URL",
                "Test a ServiceNow request",
            ],
        ),
    ),
)
def test_flat_setup_checklist_matches_spec_format_for_both_profiles(
    profile: str,
    provider: str,
    title: str,
    labels: list[str],
) -> None:
    contract = _real_contract(provider)
    done = ("preflight", "plugin-prerequisites", "entra-registration")
    state = {
        "phases": {
            phase["id"]: {
                "status": "done" if phase["id"] in done else "pending",
                "checkpointResults": (
                    {"X": "Passed"} if phase["id"] in done else {}
                ),
            }
            for phase in contract["phases"]
        }
    }
    with snow.product_profile_context(profile):
        progress = snow._build_phase_progress(
            contract,
            state,
            {"decision": "run-action", "phase": {"id": "servicenow-oidc"}},
            executed_actions=frozenset(),
            verified_phases=frozenset(done),
        )
    text = progress["internal"]["groupedText"]
    checked = [
        label for label, item in zip(labels, [
            i for i in progress["items"] if i["id"] != "preflight"
        ]) if item["status"].startswith("complete-")
    ]
    current_label = "Confirm ServiceNow sign-in and user mapping"

    def _marker(label: str) -> str:
        if label in checked:
            return "✅"
        return "⚙️" if label == current_label else "⬜"

    expected = [f"- {_marker(label)} {label}" for label in labels]
    assert text.splitlines() == [
        f"**{title}**",
        "",
        f"Moving on to {current_label}",
        "",
        "---",
        "",
        *expected,
        "",
        "---",
    ]
    assert not snow.has_wait_cue(text)


def test_hr_business_groups_are_distinct_and_maker_group_is_reused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = "hrsd"
    product = snow.HRSD_PROFILE
    context = _profile_context(
        profile,
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
    )
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_bytes(source_contract.read_bytes())
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _target_profile_components(
            profile,
            instance_name="dev123",
        ))
        state["attested"] = True
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        state["attestedAt"] = "2026-11-02T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": (
                    "done" if phase["id"] == "preflight" else "pending"
                ),
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        path = snow._lifecycle_state_path(context)
        snow._write_lifecycle_state(context, state)

        def gate(
            verified: frozenset[str],
        ) -> tuple[dict, dict]:
            handoff = snow.resume_handoff(
                context,
                verified_phases=verified,
            )
            availability = handoff["transport"][
                "businessGroupAvailability"
            ]
            return handoff, availability

        _, plugin = gate(frozenset({"preflight"}))
        assert plugin["currentGroup"]["id"] == "hr-prerequisite"
        plugin_yes = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
            roles_available=True,
            availability_group_id="hr-prerequisite",
            availability_context_sha256=plugin["contextIdentitySha256"],
        )
        assert plugin_yes["lifecycle"]["phase"]["id"] == (
            "plugin-prerequisites"
        )
        assert plugin_yes["transport"]["businessGroupAvailability"][
            "question"
        ] is None
        plugin_guidance = plugin_yes["transport"]["internal"]["ordinaryReply"]["text"]
        assert "SET UP SERVICENOW" in plugin_guidance
        assert "First, your ServiceNow administrator needs to confirm" in (
            plugin_guidance
        )
        assert "com.sn_hr_core" in plugin_guidance
        assert "Availability alone never completes this check" not in (
            plugin_guidance
        )
        after_plugin_yes = json.loads(path.read_text(encoding="utf-8"))
        assert after_plugin_yes["phases"]["plugin-prerequisites"][
            "status"
        ] == "pending"
        assert after_plugin_yes["phases"]["plugin-prerequisites"][
            "checkpointResults"
        ] == {}
        assert after_plugin_yes["businessGroupAcknowledgements"][
            "hr-prerequisite"
        ]["status"] == "available"

        state = after_plugin_yes
        state["phases"]["plugin-prerequisites"]["status"] = "done"
        state["phases"]["plugin-prerequisites"]["checkpointResults"] = {
            "SN-DA-HRSD-PLUGIN-001": "Manual"
        }
        path.write_text(json.dumps(state), encoding="utf-8")
        _, entra = gate(
            frozenset({"preflight", "plugin-prerequisites"})
        )
        assert entra["currentGroup"]["id"] == "entra-identity"
        entra_yes = snow.resume_handoff(
            context,
            verified_phases=frozenset(
                {"preflight", "plugin-prerequisites"}
            ),
            roles_available=True,
            availability_group_id="entra-identity",
            availability_context_sha256=entra["contextIdentitySha256"],
        )
        entra_guidance = entra_yes["transport"]["internal"]["ordinaryReply"]["text"]
        # gate() already showed this unchanged checklist, so it is not repeated.
        assert "SET UP SERVICENOW" in entra_guidance
        for technical in _TECHNICAL_CARD_BLOCKS[:4] + (
            "guide-entra-registration.md",
            "does not prove app configuration",
        ):
            assert technical not in entra_guidance

        state = json.loads(path.read_text(encoding="utf-8"))
        state["phases"]["entra-registration"]["status"] = "done"
        state["phases"]["entra-registration"]["checkpointResults"] = {
            "SN-DA-HRSD-ENTRA-SETUP-001": "Manual",
        }
        path.write_text(json.dumps(state), encoding="utf-8")
        _, sso = gate(
            frozenset(
                {
                    "preflight",
                    "plugin-prerequisites",
                    "entra-registration",
                }
            )
        )
        assert sso["currentGroup"]["id"] == "servicenow-sso"
        assert sso["currentGroup"]["role"] == (
            "ServiceNow admin / security_admin"
        )
        assert sso["question"] == {
            "topic": "Admin availability",
            "header": (
                "Is your ServiceNow administrator available to complete "
                "this step?"
            ),
            "question": "ServiceNow SSO and user mapping",
            "options": [
                {"label": "Yes"},
                {"label": "No"},
            ],
            "allowFreeformInput": False,
        }
        sso_yes = snow.resume_handoff(
            context,
            verified_phases=frozenset(
                {
                    "preflight",
                    "plugin-prerequisites",
                    "entra-registration",
                }
            ),
            roles_available=True,
            availability_group_id="servicenow-sso",
            availability_context_sha256=sso["contextIdentitySha256"],
        )
        sso_guidance = sso_yes["transport"]["internal"]["ordinaryReply"]["text"]
        assert "SET UP SERVICENOW" in sso_guidance
        for technical in _TECHNICAL_CARD_BLOCKS[:4] + (
            "guide-servicenow-oidc.md",
            "Manual evidence does not prove a real employee token",
        ):
            assert technical not in sso_guidance

        state = json.loads(path.read_text(encoding="utf-8"))
        state["phases"]["servicenow-oidc"]["status"] = "done"
        state["phases"]["servicenow-oidc"]["checkpointResults"] = {
            "SN-DA-HRSD-OIDC-001": "Manual"
        }
        path.write_text(json.dumps(state), encoding="utf-8")
        verified_admin = frozenset(
            {
                "preflight",
                "plugin-prerequisites",
                "entra-registration",
                "servicenow-oidc",
            }
        )
        _, maker = gate(verified_admin)
        assert maker["currentGroup"]["id"] == "maker-configuration"
        assert maker["question"] == {
            "topic": "Maker availability",
            "header": (
                "Are you available, with the ESS Maker / Agent Developer "
                "role, to complete this step?"
            ),
            "question": "Maker configuration and validation",
            "options": [
                {"label": "Yes"},
                {"label": "No"},
            ],
            "allowFreeformInput": False,
        }
        maker_yes = snow.resume_handoff(
            context,
            verified_phases=verified_admin,
            roles_available=True,
            availability_group_id="maker-configuration",
            availability_context_sha256=maker["contextIdentitySha256"],
        )
        maker_guidance = maker_yes["transport"]["internal"]["ordinaryReply"]["text"]
        assert "SET UP SERVICENOW" in maker_guidance
        auth_index = maker_guidance.index("Authentication type")
        resource_index = maker_guidance.index("Resource URI")
        instance_index = maker_guidance.index("Instance name")
        assert auth_index < resource_index < instance_index

        wrapped = snow._with_agent_rules(maker_yes, "resume-handoff", None)
        completion_title = (
            "Did you create the connection, and does Copilot Studio show it "
            "as Connected for this agent?"
        )
        card = wrapped["pendingCard"]["askUserArguments"]
        field = card["requestedSchema"]["properties"]["response"]
        assert card["message"] == completion_title
        assert field["title"] == completion_title
        assert [item["title"] for item in field["oneOf"]] == ["Yes", "No"]
        assert wrapped["endTurn"] is False
        assert "prepare-credential.md" in wrapped["nextCommand"]
        assert "answer the question below" in wrapped["chatMessage"]

        for phase_id in (
            "credential",
            "topics",
            "portal-url",
        ):
            state = json.loads(path.read_text(encoding="utf-8"))
            state["phases"][phase_id]["status"] = "done"
            state["phases"][phase_id]["checkpointResults"] = {
                contract["phases"][
                    next(
                        index
                        for index, phase in enumerate(contract["phases"])
                        if phase["id"] == phase_id
                    )
                ]["checkpoints"][0]: "Passed"
            }
            path.write_text(json.dumps(state), encoding="utf-8")
            verified_admin = verified_admin | {phase_id}
            resumed, availability = gate(verified_admin)
            assert availability["currentGroup"]["id"] == (
                "maker-configuration"
            )
            assert availability["question"] is None
            assert resumed["lifecycle"]["phase"]["id"] in {
                "topics",
                "portal-url",
                "test",
            }

    acknowledgements = json.loads(path.read_text(encoding="utf-8"))[
        "businessGroupAcknowledgements"
    ]
    assert set(acknowledgements) == {
        "hr-prerequisite",
        "entra-identity",
        "servicenow-sso",
        "maker-configuration",
    }


MAKER_ROLE_QUESTION = (
    "Are you available, with the ESS Maker / Agent Developer role, to "
    "complete this step?"
)


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_maker_role_is_asked_once_at_maker_phase_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    product = snow.PRODUCT_PROFILES[profile]
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = tmp_path
    contract = json.loads(
        (snow.SOLUTION_ROOT / product.contract_path).read_text(
            encoding="utf-8"
        )
    )
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    role = "ESS Maker / Agent Developer"
    with snow.product_profile_context(profile):
        groups = snow._business_groups(contract)
        maker_group = next(
            group for group in groups if group["id"] == "maker-configuration"
        )
        earlier = {"preflight"}
        for group in groups:
            if group["id"] != "maker-configuration":
                earlier.update(group["phaseIds"])
        mutating_maker_phases = [
            phase["id"]
            for phase in contract["phases"]
            if phase["id"] in maker_group["phaseIds"]
            and phase.get("mutates") is True
        ]
        assert {"credential", "topics", "portal-url"} <= set(
            mutating_maker_phases
        )
        assert all(
            phase.get("requiredRole") == role
            for phase in contract["phases"]
            if phase["id"] in mutating_maker_phases
        )
        state = snow._state_base(
            context,
            _target_profile_components(profile, instance_name="dev123"),
        )
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] in earlier else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Manual"}
                    if phase["id"] in earlier
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        snow._write_lifecycle_state(context, state)
        for group in groups:
            if group["id"] == "maker-configuration":
                continue
            snow._record_business_group_acknowledgement(
                context,
                snow._load_lifecycle_state(context),
                contract,
                group,
                context_sha256=snow._canonical_json_hash(
                    snow._business_group_context(context, contract, group)
                ),
            )
        snow._write_lifecycle_state(
            context,
            {
                **snow._load_lifecycle_state(context),
                "roleAttestations": {},
            },
        )

        verified = frozenset(earlier)
        first = snow.resume_handoff(context, verified_phases=verified)
        availability = first["transport"]["businessGroupAvailability"]
        assert availability["currentGroup"]["id"] == "maker-configuration"
        assert availability["question"]["header"] == MAKER_ROLE_QUESTION
        assert availability["question"]["question"] == (
            "Maker configuration and validation"
        )
        assert first["status"] == "business-group-availability-required"
        assert snow._load_lifecycle_state(context)["roleAttestations"] == {}

        declined = snow.resume_handoff(
            context,
            verified_phases=verified,
            roles_available=False,
            availability_group_id="maker-configuration",
            availability_context_sha256=availability["contextIdentitySha256"],
        )
        assert declined["status"] == "business-group-unavailable"
        assert declined["transport"]["businessGroupAvailability"][
            "question"
        ] is None
        saved = snow._load_lifecycle_state(context)
        assert saved["roleAttestations"] == {}
        assert "maker-configuration" not in saved.get(
            "businessGroupAcknowledgements", {}
        )

        accepted = snow.resume_handoff(
            context,
            verified_phases=verified,
            roles_available=True,
            availability_group_id="maker-configuration",
            availability_context_sha256=availability["contextIdentitySha256"],
        )
        assert accepted["transport"]["businessGroupAvailability"][
            "question"
        ] is None
        attestation = snow._load_lifecycle_state(context)[
            "roleAttestations"
        ][role]
        assert attestation["verifiedBy"] == "attested"
        assert attestation["provider"] == product.provider_key
        assert attestation["agentSlug"] == snow._agent_slug(context)

        for phase_id in (
            "credential",
            "topics",
            "portal-url",
        ):
            if phase_id not in maker_group["phaseIds"]:
                continue
            state = snow._load_lifecycle_state(context)
            state["phases"][phase_id]["status"] = "done"
            state["phases"][phase_id]["checkpointResults"] = {
                next(
                    phase["checkpoints"][0]
                    for phase in contract["phases"]
                    if phase["id"] == phase_id
                ): "Passed"
            }
            snow._write_lifecycle_state(context, state)
            verified = verified | {phase_id}
            resumed = snow.resume_handoff(context, verified_phases=verified)
            assert resumed["transport"]["businessGroupAvailability"][
                "question"
            ] is None
            assert MAKER_ROLE_QUESTION not in json.dumps(resumed)
            assert snow._load_lifecycle_state(context)["roleAttestations"][
                role
            ]["verifiedBy"] == "attested"


def test_rechecking_done_phase_requires_group_acknowledgement(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, state = _seed_complete_dev_state(tmp_path, profile="hrsd")
    contract = json.loads(
        (snow.SOLUTION_ROOT / snow.HRSD_PROFILE.contract_path).read_text(
            encoding="utf-8"
        )
    )
    target = tmp_path / snow.HRSD_PROFILE.contract_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(contract), encoding="utf-8")
    state["acceptedContractRevision"] = contract["contractRevision"]
    state["businessGroupAcknowledgements"] = {}
    path = snow._lifecycle_state_path(context)
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context("hrsd"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
        result = snow.resume_handoff(context)

    assert result["lifecycle"]["phase"]["mode"] == "reverify-done"
    assert result["lifecycle"]["phase"]["id"] == "preflight"
    assert result["transport"]["businessGroupAvailability"]["question"] is None
    with snow.product_profile_context("hrsd"):
        plugin = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )
    availability = plugin["transport"]["businessGroupAvailability"]
    assert plugin["lifecycle"]["phase"]["mode"] == "reverify-done"
    assert availability["currentGroup"]["id"] == "hr-prerequisite"
    assert availability["gateRequired"] is True


def test_current_reused_foundation_groups_are_skipped_for_maker_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = "itsm"
    product = snow.ITSM_PROFILE
    context = _profile_context(
        profile,
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context["root"] = tmp_path
    source_contract = snow.SOLUTION_ROOT / product.contract_path
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    verified = {
        "preflight",
        "entra-registration",
        "servicenow-oidc",
    }
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _itsm_components())
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] in verified else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Manual"}
                    if phase["id"] in verified
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        state["adminSetup"]["phaseHandoffs"]["entra-registration"] = {
            "status": "reused"
        }
        state["adminSetup"]["phaseHandoffs"]["servicenow-oidc"] = {
            "status": "reused"
        }
        snow._write_lifecycle_state(context, state)
        result = snow.resume_handoff(
            context,
            verified_phases=frozenset(verified),
        )

    availability = result["transport"]["businessGroupAvailability"]
    assert result["lifecycle"]["phase"]["id"] == "credential"
    assert availability["currentGroup"]["id"] == "maker-configuration"
    assert availability["currentGroup"]["role"] == "Maker"
    assert "Entra admin" not in availability["question"]["question"]
    assert "ServiceNow admin / security_admin" not in (
        availability["question"]["question"]
    )


def test_business_group_acknowledgement_does_not_duplicate_phase_telemetry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = "itsm"
    product = snow.ITSM_PROFILE
    context = _profile_context(
        profile,
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context["root"] = tmp_path
    source_contract = snow.SOLUTION_ROOT / product.contract_path
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    emitted: list[dict] = []
    monkeypatch.setattr(
        snow,
        "emit_servicenow_lifecycle_event",
        lambda _state, event: emitted.append(copy.deepcopy(event)),
    )
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _itsm_components())
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] == "preflight" else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        snow._write_lifecycle_state(context, state)
        emitted.clear()
        availability = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )["transport"]["businessGroupAvailability"]
        snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
            roles_available=True,
            availability_group_id=availability["currentGroup"]["id"],
            availability_context_sha256=availability[
                "contextIdentitySha256"
            ],
        )

    assert emitted == []


def test_stale_business_group_answer_is_rejected_without_ack(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = "itsm"
    product = snow.ITSM_PROFILE
    context = _profile_context(
        profile,
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context["root"] = tmp_path
    source_contract = snow.SOLUTION_ROOT / product.contract_path
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_bytes(source_contract.read_bytes())
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _itsm_components())
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] == "preflight" else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        path = snow._lifecycle_state_path(context)
        snow._write_lifecycle_state(context, state)
        question = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )["transport"]["businessGroupAvailability"]
        before = path.read_bytes()
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="stale or belongs to another group",
        ):
            snow.resume_handoff(
                context,
                verified_phases=frozenset({"preflight"}),
                roles_available=True,
                availability_group_id="servicenow-sso",
                availability_context_sha256=question[
                    "contextIdentitySha256"
                ],
            )
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="stale or belongs to another group",
        ):
            snow.resume_handoff(
                context,
                verified_phases=frozenset({"preflight"}),
                roles_available=True,
                availability_group_id="entra-identity",
                availability_context_sha256="0" * 64,
            )

    assert path.read_bytes() == before
    assert json.loads(path.read_text(encoding="utf-8"))[
        "businessGroupAcknowledgements"
    ] == {}


def test_contract_revision_change_rejects_stale_group_context(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = "itsm"
    product = snow.ITSM_PROFILE
    context = _profile_context(
        profile,
        agent_id=OTHER_AGENT_ID,
        agent_slug="employee-self-service-it",
    )
    context["root"] = tmp_path
    source_contract = snow.SOLUTION_ROOT / product.contract_path
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _itsm_components())
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] == "preflight" else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        snow._write_lifecycle_state(context, state)
        question = snow.resume_handoff(
            context,
            verified_phases=frozenset({"preflight"}),
        )["transport"]["businessGroupAvailability"]
        contract["contractRevision"] += 1
        target_contract.write_text(json.dumps(contract), encoding="utf-8")
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="stale or belongs to another group",
        ):
            snow.resume_handoff(
                context,
                verified_phases=frozenset({"preflight"}),
                roles_available=True,
                availability_group_id=question["currentGroup"]["id"],
                availability_context_sha256=question[
                    "contextIdentitySha256"
                ],
            )
        migrated = json.loads(
            snow._lifecycle_state_path(context).read_text(encoding="utf-8")
        )

    assert migrated["acceptedContractRevision"] == contract["contractRevision"]
    assert migrated["businessGroupAcknowledgements"] == {}


def test_schema_v10_does_not_migrate_global_role_acknowledgements(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, state = _seed_complete_dev_state(tmp_path, profile="hrsd")
    state["schemaVersion"] = 10
    state["roleAttestations"] = {
        "ServiceNow Admin": {
            "status": "confirmed",
            "verifiedBy": "attested",
        }
    }
    state.pop("businessGroupAcknowledgements", None)
    path = snow._lifecycle_state_path(context)
    path.write_text(json.dumps(state), encoding="utf-8")

    with snow.product_profile_context("hrsd"):
        migrated = snow._load_lifecycle_state(context)

    assert migrated["schemaVersion"] == snow.LIFECYCLE_SCHEMA_VERSION
    assert migrated["businessGroupAcknowledgements"] == {}
    assert migrated["migration"]["schemaV11"][
        "legacyRoleAvailabilityMigrated"
    ] is False
    assert migrated["phases"]["entra-registration"]["checkpointResults"] == {
        "SN-DA-HRSD-ENTRA-SETUP-001": "NotConfigured"
    }
    assert migrated["phases"]["entra-registration"]["status"] == "pending"
    assert migrated["migration"]["schemaV12"][
        "completionRecomputedFromCurrentEvidence"
    ] is False


def _write_resume_contract_and_state(root: Path) -> None:
    _write_resume_contract(root)
    state_path = (
        root
        / ".local/connect/servicenow-da-itsm/agents/"
        "employee-self-service-it/lifecycle.json"
    )
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "schemaVersion": snow.LIFECYCLE_SCHEMA_VERSION,
                "provider": "servicenow-da-itsm",
                "profile": "itsm",
                "agentSlug": "employee-self-service-it",
                "agentId": AGENT_ID,
                "agentSchemaName": snow.IT_SCHEMA_NAME,
                "environmentId": ENVIRONMENT_ID,
                "ring": "test",
                "attested": True,
                "acceptedContractRevision": 1,
                "phases": {
                    "preflight": {
                        "status": "done",
                        "checkpointResults": {"PRE-001": "Passed"},
                    },
                    "topics": {
                        "status": "in-progress",
                        "actionApplied": True,
                        "lastActionAt": "2026-10-08T01:20:00Z",
                        "checkpointResults": {
                            "SN-DA-ITSM-TOPICS-001": "NotConfigured"
                        },
                    },
                },
                "transactions": {
                    "topics": {
                        "operation-1": {
                            "status": "committed",
                            "after": {"total": 13, "active": 13},
                        }
                    }
                },
                "evidence": {},
                "adminSetup": snow._empty_admin_setup(),
                "migration": {},
            }
        ),
        encoding="utf-8",
    )


def test_itsm_lifecycle_state_is_isolated_from_hrsd(
    tmp_path: Path,
) -> None:
    context = {
        "root": tmp_path,
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {"id": ENVIRONMENT_ID, "ring": "test"},
    }
    components = _itsm_components()

    with snow.product_profile_context("itsm"):
        state = snow._state_base(context, components)
        path = snow._lifecycle_state_path(context)

    assert state["provider"] == "servicenow-da-itsm"
    assert state["profile"] == "itsm"
    assert path == (
        Path(".local")
        / "connect"
        / "servicenow-da-itsm"
        / "agents"
        / "employee-self-service-it"
        / "lifecycle.json"
    )
    assert "servicenow-da-hrsd" not in str(path)


def test_agent_chooser_lists_prepared_agents_without_remote_discovery(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    setup_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: pytest.fail("chooser must not create a remote client"),
    )

    result = snow.agent_chooser_handoff(tmp_path)

    assert result["status"] == "choice-required"
    assert result["agents"][0]["id"] == AGENT_ID
    assert result["agents"][0]["status"] == "prepared"
    assert result["question"]["header"] == (
        "Connect Employee Self-Service (IT) to ServiceNow?"
    )
    assert result["question"]["allowFreeformInput"] is False
    assert result["question"]["options"] == [
        {"label": "Yes", "selectionKey": f"prepared:{AGENT_ID}"},
        {"label": "No", "selectionKey": "another-agent"},
    ]
    declined = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
    )
    assert declined["status"] == "agent-link-required"
    assert declined["question"]["allowFreeformInput"] is True
    assert declined["question"]["options"] == []
    selected = snow.agent_chooser_handoff(
        tmp_path,
        selection_key=f"prepared:{AGENT_ID}",
    )
    assert selected["status"] == "ready"
    assert selected["selectedAgent"]["provider"] == "servicenow-da-itsm"
    assert setup_path.read_text(encoding="utf-8") == setup_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()


def test_agent_chooser_labels_show_only_names_unless_they_collide() -> None:
    def choice(name: str, product: str) -> dict:
        return {"name": name, "product": product}

    assert snow._chooser_option_labels(
        [
            choice("Employee Self-Service (HR)", "ServiceNow HRSD"),
            choice("Employee Self-Service (IT)", "ServiceNow ITSM"),
        ]
    ) == ["Employee Self-Service (HR)", "Employee Self-Service (IT)"]
    assert snow._chooser_option_labels(
        [
            choice("Contoso Agent", "ServiceNow HRSD"),
            choice("Contoso Agent", "ServiceNow ITSM"),
            choice("Other Agent", "ServiceNow ITSM"),
        ]
    ) == [
        "Contoso Agent — ServiceNow HRSD",
        "Contoso Agent — ServiceNow ITSM",
        "Other Agent",
    ]
    assert snow._chooser_option_labels(
        [
            choice("Contoso Agent", "ServiceNow HRSD"),
            choice("Contoso Agent", "ServiceNow HRSD"),
        ]
    ) == [
        "Contoso Agent — ServiceNow HRSD (1)",
        "Contoso Agent — ServiceNow HRSD (2)",
    ]


def test_agent_chooser_offers_link_when_no_agent_is_prepared(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    setup = json.loads(setup_path.read_text(encoding="utf-8"))
    setup["agents"] = {}
    setup_path.write_text(json.dumps(setup), encoding="utf-8")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["agents"] = []
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: pytest.fail("chooser must not create a remote client"),
    )

    result = snow.agent_chooser_handoff(tmp_path)

    assert result["status"] == "agent-link-required"
    assert result["branch"] == "explicit-agent-link"
    link_question = result
    assert link_question["question"] == {
        "topic": "Agent link",
        "header": "What is the Copilot Studio link for the agent?",
        "question": (
            "Enter the full Copilot Studio link for the existing agent you "
            "want to use."
        ),
        "options": [],
        "allowFreeformInput": True,
        "card": True,
    }
    assert (
        link_question["question"]["header"]
        != link_question["question"]["question"]
    )


def test_agent_chooser_returns_typed_setup_handoff_for_new_workspace_link(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    setup_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")
    hr_id = "00000000-0000-4000-8000-000000009998"
    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"{ENVIRONMENT_ID}/bots/{hr_id}"
    )

    result = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )

    assert result["status"] == "setup-required"
    assert result["branch"] == "explicit-agent-link"
    assert result["setupHandoff"] == {
        "command": "/setup",
        "targetUrl": link,
        "environmentId": ENVIRONMENT_ID,
        "agentId": hr_id,
        "ring": "test",
        "requiresEnvironmentConfirmation": True,
        "requiresAccountConfirmation": True,
    }
    assert setup_path.read_text(encoding="utf-8") == setup_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()


def test_agent_chooser_hands_off_to_setup_when_workspace_is_not_prepared(
    tmp_path: Path,
) -> None:
    result = snow.agent_chooser_handoff(tmp_path)

    assert result["status"] == "setup-required"
    assert result["branch"] == "workspace-not-prepared"
    assert result["setupHandoff"] == {"command": "/setup"}
    assert result["stateChanged"] is False
    assert not (tmp_path / ".local").exists()


def test_agent_chooser_carries_link_into_setup_for_unprepared_workspace(
    tmp_path: Path,
) -> None:
    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"{ENVIRONMENT_ID}/bots/{AGENT_ID}"
    )

    result = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )

    assert result["status"] == "setup-required"
    assert result["branch"] == "workspace-not-prepared"
    assert result["setupHandoff"]["targetUrl"] == link
    assert result["setupHandoff"]["environmentId"] == ENVIRONMENT_ID
    assert result["setupHandoff"]["agentId"] == AGENT_ID
    assert not (tmp_path / ".local").exists()


def test_agent_chooser_unprepared_workspace_still_rejects_bad_link(
    tmp_path: Path,
) -> None:
    with pytest.raises(snow.ServiceNowConnectError, match="full Copilot Studio"):
        snow.agent_chooser_handoff(
            tmp_path,
            selection_key="another-agent",
            agent_link="https://example.com/not-an-agent",
        )
    assert not (tmp_path / ".local").exists()


def test_agent_chooser_resolves_prepared_agent_link_without_duplicate_setup(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    config_before = config_path.read_text(encoding="utf-8")
    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"{ENVIRONMENT_ID}/bots/{AGENT_ID}"
    )

    result = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )

    assert result["status"] == "ready"
    assert result["selectedAgent"]["id"] == AGENT_ID
    assert result["selectedAgent"]["provider"] == "servicenow-da-itsm"
    assert config_path.read_text(encoding="utf-8") == config_before
    assert setup_path.exists()
    assert not (tmp_path / ".local" / "connect").exists()


def _mark_it_setup_pending(setup_path: Path, **agent_overrides: object) -> None:
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    agent = state["agents"][AGENT_ID]
    agent["steps"]["SETUP-02.1"] = {"state": "pending"}
    agent["agent"].update(agent_overrides)
    setup_path.write_text(json.dumps(state), encoding="utf-8")


def test_agent_chooser_reports_setup_incomplete_for_pending_agent(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    _mark_it_setup_pending(setup_path)
    setup_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")

    result = snow.agent_chooser_handoff(
        tmp_path,
        selection_key=f"prepared:{AGENT_ID}",
    )

    assert result["status"] == "setup-incomplete"
    assert result["branch"] == "setup-not-finished"
    assert result["agent"]["id"] == AGENT_ID
    assert result["setupHandoff"]["agentId"] == AGENT_ID
    assert result["stateChanged"] is False
    assert "no longer available" not in result["message"]
    listing = snow.agent_chooser_handoff(tmp_path)
    assert listing["status"] == "agent-link-required"
    assert listing["question"]["allowFreeformInput"] is True
    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"{ENVIRONMENT_ID}/bots/{AGENT_ID}"
    )
    linked = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )
    assert linked["status"] == "setup-incomplete"
    assert linked["setupHandoff"]["targetUrl"] == link
    assert setup_path.read_text(encoding="utf-8") == setup_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()


def test_agent_chooser_reports_unsupported_agent_for_link_to_other_agent_type(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    state["agents"][AGENT_ID]["agent"]["schema_name"] = "cr123_customAgent"
    state["agents"][AGENT_ID]["agent"]["display_name"] = "Contoso Custom Agent"
    setup_path.write_text(json.dumps(state), encoding="utf-8")
    setup_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")
    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"{ENVIRONMENT_ID}/bots/{AGENT_ID}"
    )

    result = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )

    assert result["status"] == "unsupported-agent"
    assert result["agent"] == {"id": AGENT_ID, "name": "Contoso Custom Agent"}
    assert result["stateChanged"] is False
    assert "setupHandoff" not in result
    assert result["message"] == (
        "We can connect **Employee Self-Service HR to ServiceNow HR Service "
        "Delivery** or **Employee Self-Service IT to ServiceNow IT Service "
        "Management**, one agent at a time. The selected agent isn't "
        "supported.\n\nSelect Employee Self-Service HR or IT to continue."
    )
    assert "\u2019" not in result["message"]
    assert setup_path.read_text(encoding="utf-8") == setup_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()


def test_agent_chooser_reports_unsupported_for_a_named_agent_outside_hr_and_it(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    state_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")

    result = snow.agent_chooser_handoff(tmp_path, agent_name="my Benefits agent")

    assert result["status"] == "unsupported-agent"
    assert result["message"] == snow.UNSUPPORTED_AGENT_MESSAGE
    assert result["stateChanged"] is False
    assert "question" not in result
    assert "setupHandoff" not in result
    assert setup_path.read_text(encoding="utf-8") == state_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()

    state["agents"][AGENT_ID]["agent"]["schema_name"] = "cr123_customAgent"
    state["agents"][AGENT_ID]["agent"]["display_name"] = "Contoso Custom Agent"
    setup_path.write_text(json.dumps(state), encoding="utf-8")
    workspace_agent = snow.agent_chooser_handoff(
        tmp_path,
        agent_name="the Contoso custom agent",
    )
    assert workspace_agent["status"] == "unsupported-agent"
    assert workspace_agent["agent"] == {
        "id": AGENT_ID,
        "name": "Contoso Custom Agent",
    }


def _record_promoted_agent(
    root: Path,
    realm: str,
    name: str,
    agent_id: str,
    slug: str = "employee-self-service-it",
    provider: str = "servicenow-da-itsm",
) -> None:
    registry = snow.realms.load_registry(root, provider, slug)
    registry["targets"][realm] = {
        "identity": {
            "environmentId": "00000000-0000-4000-8000-000000005555",
            "agentId": agent_id,
            "agentDisplayName": name,
        }
    }
    snow.realms.save_registry(root, registry)


def _rename_dev_agent(setup_path: Path, name: str) -> None:
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    state["agents"][AGENT_ID]["agent"]["display_name"] = name
    setup_path.write_text(json.dumps(state), encoding="utf-8")


PROD_AGENT_ID = "00000000-0000-4000-8000-000000004445"


def test_agent_chooser_resolves_a_promoted_agent_with_a_different_name(
    tmp_path: Path,
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _rename_dev_agent(setup_path, "Contoso Dev Helpdesk")
    _record_promoted_agent(tmp_path, "prod", "Contoso Service Desk", PROD_AGENT_ID)

    by_name = snow.agent_chooser_handoff(
        tmp_path,
        agent_name="the Contoso Service Desk agent",
    )
    assert by_name["status"] == "ready"
    assert by_name["selectedAgent"]["id"] == AGENT_ID
    assert by_name["resolvedBy"] == "promoted-name"
    assert by_name["realmHint"] == "prod"
    assert by_name["stateChanged"] is False

    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"00000000-0000-4000-8000-000000005555/bots/{PROD_AGENT_ID}"
    )
    by_link = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )
    assert by_link["status"] == "ready"
    assert by_link["selectedAgent"]["id"] == AGENT_ID
    assert by_link["resolvedBy"] == "promoted-link"
    assert by_link["realmHint"] == "prod"


def test_agent_chooser_resolves_a_bare_product_word_to_the_only_agent_of_that_kind(
    tmp_path: Path,
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _rename_dev_agent(setup_path, "Contoso Dev Helpdesk")

    ready = snow.agent_chooser_handoff(tmp_path, agent_name="the IT agent")
    assert ready["status"] == "ready"
    assert ready["selectedAgent"]["id"] == AGENT_ID
    assert ready["resolvedBy"] == "product"
    assert "realmHint" not in ready

    other = snow.agent_chooser_handoff(tmp_path, agent_name="HR")
    assert other["status"] == "agent-link-required"
    assert other["requestedProduct"] == "HR"


@pytest.mark.parametrize(
    ("typed", "realm"),
    [
        ("the IT agent in Prod", "prod"),
        ("IT agent in Production", "prod"),
        ("test the IT agent in Test", "test"),
        ("the IT agent on the Test environment", "test"),
    ],
)
def test_agent_chooser_splits_a_named_destination_and_points_to_discovery(
    tmp_path: Path, typed: str, realm: str
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _rename_dev_agent(setup_path, "Contoso Dev Helpdesk")

    ready = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
    assert ready["status"] == "ready"
    assert ready["selectedAgent"]["id"] == AGENT_ID
    assert ready["realmHint"] == realm
    assert f"discover-realm-target --realm {realm}" in ready["nextStep"]
    assert "Do not ask the maker" in ready["nextStep"]


@pytest.mark.parametrize(
    ("typed", "realm"),
    [
        ("We've now promoted ESS IT to Prod. Check ServiceNow there too.", "prod"),
        ("Help me check ServiceNow after promotion for IT in Test.", "test"),
        ("Prod IT agent", "prod"),
        ("Check the Production environment for the IT agent", "prod"),
        ("We deployed the IT agent to Test. Validate ServiceNow.", "test"),
        ("test the IT agent in Prod", "prod"),
    ],
)
def test_agent_chooser_resolves_whole_sentences_to_agent_and_destination(
    tmp_path: Path, typed: str, realm: str
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _rename_dev_agent(setup_path, "Contoso Dev Helpdesk")

    ready = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
    assert ready["status"] == "ready"
    assert ready["selectedAgent"]["id"] == AGENT_ID
    assert ready["realmHint"] == realm
    assert f"discover-realm-target --realm {realm}" in ready["nextStep"]


@pytest.mark.parametrize(
    ("typed", "realm", "product"),
    [
        ("We've now promoted ESS HR to Prod. Check ServiceNow there too.", "prod", "HR"),
        ("deployed HR to Test", "test", "HR"),
        ("Prod HR agent", "prod", "HR"),
        ("promoted ESS IT to Test, check it", "test", "IT"),
    ],
)
def test_destination_sentences_split_into_realm_and_one_product(
    typed: str, realm: str, product: str
) -> None:
    destination, words = snow._split_destination(typed)
    assert destination == realm
    assert snow._product_word_in_sentence(words) == product


def test_chooser_output_hands_a_skipping_model_the_discovery_command(
    tmp_path: Path,
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _rename_dev_agent(setup_path, "Contoso Dev Helpdesk")

    result = snow.agent_chooser_handoff(
        tmp_path,
        agent_name="We've now promoted ESS IT to Prod. Check ServiceNow there too.",
    )
    wrapped = snow._with_agent_rules(result, "agent-chooser")
    assert wrapped["endTurn"] is False
    command = wrapped["nextCommand"]
    assert "discover-realm-target --realm prod" in command
    assert "--provider servicenow-da-itsm" in command
    assert "--agent-slug employee-self-service-it" in command
    assert "never ask the maker for a link" in command

    plain = snow._with_agent_rules(
        snow.agent_chooser_handoff(tmp_path, agent_name="the IT agent"),
        "agent-chooser",
    )
    assert "nextCommand" not in plain


def test_product_word_never_reads_the_pronoun_or_two_agents() -> None:
    assert snow._product_word_in_sentence("check it in Prod") is None
    assert snow._product_word_in_sentence("Check HR and IT in Prod") is None


_HR_CHOICE = {"id": "hr-id", "name": "Contoso Helpdesk", "profile": "hrsd"}
_IT_CHOICE = {"id": "it-id", "name": "Fabrikam Desk", "profile": "itsm"}


@pytest.mark.parametrize(
    ("typed", "product"),
    [
        ("Connect ServiceNow for my HR agent.", "hrsd"),
        ("Connect ServiceNow for my IT agent.", "itsm"),
        ("Connect ServiceNow to the HR agent", "hrsd"),
        ("connect servicenow for IT", "itsm"),
        ("I want to set up ServiceNow for HR, please", "hrsd"),
        ("my HR agent", "hrsd"),
        ("HR agent", "hrsd"),
        ("hr", "hrsd"),
        ("my IT agent", "itsm"),
        ("IT agent", "itsm"),
        ("it", "itsm"),
        ("ESS HR", "hrsd"),
        ("Employee Self-Service IT", "itsm"),
    ],
)
def test_agent_name_resolves_hr_and_it_phrasings_symmetrically(
    typed: str, product: str
) -> None:
    result = snow._agent_name_result(typed, [_HR_CHOICE, _IT_CHOICE], [], [])

    assert result is not None
    assert result["status"] == "ready"
    assert result["selectedAgent"]["profile"] == product
    assert "realmHint" not in result


@pytest.mark.parametrize(
    "typed",
    [
        "Connect ServiceNow for my Benefits agent.",
        "Connect ServiceNow for my HR Benefits agent",
        "Connect ServiceNow for HR and IT",
        "Connect ServiceNow for it",
    ],
)
def test_agent_name_never_guesses_for_other_names_or_two_products(
    typed: str,
) -> None:
    result = snow._agent_name_result(typed, [_HR_CHOICE, _IT_CHOICE], [], [])

    assert result is None or result["status"] == "unsupported-agent"
    if "Benefits" not in typed:
        assert result is None or "selectedAgent" not in result


def test_agent_chooser_hr_request_never_reports_unsupported_without_an_hr_agent(
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)

    for typed in ("Connect ServiceNow for my HR agent.", "my HR agent", "HR agent"):
        result = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
        assert result["status"] == "agent-link-required"
        assert "selectedAgent" not in result

    for typed in ("Connect ServiceNow for my IT agent.", "my IT agent", "IT agent"):
        result = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
        assert result["status"] == "ready"
        assert result["selectedAgent"]["id"] == AGENT_ID


def _set_only_agent_to_hr(setup_path: Path) -> None:
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    state["agents"][AGENT_ID]["agent"]["schema_name"] = snow.HR_SCHEMA_NAME
    state["agents"][AGENT_ID]["agent"]["workspace_slug"] = (
        "employee-self-service-hr"
    )
    setup_path.write_text(json.dumps(state), encoding="utf-8")


def _add_hr_agent(setup_path: Path, config_path: Path) -> None:
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    hr = json.loads(json.dumps(state["agents"][AGENT_ID]))
    hr["agent"].update(
        {
            "id": OTHER_AGENT_ID,
            "schema_name": snow.HR_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-hr",
        }
    )
    hr["workspace"]["folder"] = "workspace/agents/employee-self-service-hr"
    state["agents"][OTHER_AGENT_ID] = hr
    setup_path.write_text(json.dumps(state), encoding="utf-8")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["agents"].append(
        {
            "slug": "employee-self-service-hr",
            "botId": OTHER_AGENT_ID,
            "agentBuilderChangeSetPath": (
                "workspace/agents/employee-self-service-hr/"
                ".agentbuilder/components.json"
            ),
        }
    )
    config_path.write_text(json.dumps(config), encoding="utf-8")


_IT_REQUESTS = (
    "Connect ServiceNow for my IT agent.",
    "my IT agent",
    "IT agent",
    "IT",
    "the IT agent in Prod",
)
_HR_REQUESTS = (
    "Connect ServiceNow for my HR agent.",
    "my HR agent",
    "HR agent",
    "HR",
    "the HR agent in Prod",
)


@pytest.mark.parametrize(
    ("requests", "product", "only_other"),
    [(_IT_REQUESTS, "IT", "hr"), (_HR_REQUESTS, "HR", "it")],
)
def test_agent_chooser_asks_for_the_link_when_the_named_product_is_not_prepared(
    tmp_path: Path,
    requests: tuple[str, ...],
    product: str,
    only_other: str,
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    if only_other == "hr":
        _set_only_agent_to_hr(setup_path)

    for typed in requests:
        result = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
        assert result["status"] == "agent-link-required"
        assert result["requestedProduct"] == product
        assert "selectedAgent" not in result and "agents" not in result
        question = result["question"]
        assert f"ESS {product} agent" in question["header"]
        assert "Enter the link" in question["question"]
        assert "prepare one first" in question["question"]
        other = "IT" if product == "HR" else "HR"
        assert f"ESS {other}" not in json.dumps(result)

        wrapped = snow._with_agent_rules(result, "agent-chooser")
        assert wrapped["endTurn"] is False
        assert "pendingCard" in wrapped
        assert wrapped["chatMessage"].startswith(
            f"I can't find a prepared ESS {product} agent"
        )
        assert "never offer or select the other" in wrapped["afterReply"]


def test_agent_chooser_keeps_the_named_product_when_both_are_prepared(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    _add_hr_agent(setup_path, config_path)

    for typed in _IT_REQUESTS[:4]:
        result = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
        assert result["status"] == "ready"
        assert result["selectedAgent"]["id"] == AGENT_ID
    for typed in _HR_REQUESTS[:4]:
        result = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
        assert result["status"] == "ready"
        assert result["selectedAgent"]["id"] == OTHER_AGENT_ID


def test_agent_chooser_with_a_destination_never_reports_unsupported(
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)

    for typed in ("the HR agent in Prod", "agent in Prod"):
        result = snow.agent_chooser_handoff(tmp_path, agent_name=typed)
        assert result["status"] != "unsupported-agent"
        assert "realmHint" not in result or result["status"] == "ready"


def test_agent_chooser_never_guesses_between_promoted_or_unknown_names(
    tmp_path: Path,
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _rename_dev_agent(setup_path, "Contoso Dev Helpdesk")
    _record_promoted_agent(tmp_path, "prod", "Contoso Service Desk", PROD_AGENT_ID)

    unknown = snow.agent_chooser_handoff(
        tmp_path,
        agent_name="Fabrikam Service Desk",
    )
    assert unknown["status"] == "unsupported-agent"

    records = snow._promoted_agent_records(
        tmp_path,
        snow._prepared_agent_choices(tmp_path)[1],
    )
    duplicate = {**records[0], "choice": {**records[0]["choice"], "id": "other"}}
    assert (
        snow._agent_name_result(
            "Contoso Service Desk",
            snow._prepared_agent_choices(tmp_path)[1],
            [],
            [],
            [records[0], duplicate],
        )
        is None
    )


def test_agent_chooser_resolves_a_named_ess_agent_without_a_card(
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)

    ready = snow.agent_chooser_handoff(tmp_path, agent_name="the IT agent")
    assert ready["status"] == "ready"
    assert ready["selectedAgent"]["id"] == AGENT_ID

    other = snow.agent_chooser_handoff(tmp_path, agent_name="HR")
    assert other["status"] == "agent-link-required"

    with pytest.raises(snow.ServiceNowConnectError):
        snow.agent_chooser_handoff(
            tmp_path,
            agent_name="IT",
            selection_key=f"prepared:{AGENT_ID}",
        )


def test_agent_chooser_keeps_unavailable_error_for_unknown_or_non_dev_agent(
    tmp_path: Path,
) -> None:
    setup_path, _ = _seed_it_setup(tmp_path)
    _mark_it_setup_pending(setup_path, realm="test")

    for key in (
        f"prepared:{AGENT_ID}",
        "prepared:00000000-0000-4000-8000-000000000001",
    ):
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="no longer available",
        ):
            snow.agent_chooser_handoff(tmp_path, selection_key=key)


def test_agent_chooser_hands_off_to_setup_for_different_environment_link(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    setup_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")
    other_environment = "00000000-0000-4000-8000-000000009997"
    link = (
        "https://copilotstudio.test.microsoft.com/environments/"
        f"{other_environment}/bots/{AGENT_ID}"
    )

    result = snow.agent_chooser_handoff(
        tmp_path,
        selection_key="another-agent",
        agent_link=link,
    )

    assert result["status"] == "setup-required"
    assert result["branch"] == "explicit-agent-link"
    assert result["setupHandoff"]["environmentId"] == other_environment
    assert result["setupHandoff"]["workspaceEnvironmentDiffers"] is True
    assert result["stateChanged"] is False
    assert setup_path.read_text(encoding="utf-8") == setup_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()


def test_agent_chooser_rejects_invalid_or_cross_environment_link_without_write(
    tmp_path: Path,
) -> None:
    setup_path, config_path = _seed_it_setup(tmp_path)
    setup_before = setup_path.read_text(encoding="utf-8")
    config_before = config_path.read_text(encoding="utf-8")

    for link, message in (
        (
            "https://example.com/environments/"
            f"{ENVIRONMENT_ID}/bots/{AGENT_ID}",
            "full Copilot Studio link",
        ),
        (
            "https://copilotstudio.preprod.microsoft.com/environments/"
            f"{ENVIRONMENT_ID}/bots/{AGENT_ID}",
            "different Copilot Studio ring",
        ),
    ):
        with pytest.raises(snow.ServiceNowConnectError, match=message):
            snow.agent_chooser_handoff(
                tmp_path,
                selection_key="another-agent",
                agent_link=link,
            )

    assert setup_path.read_text(encoding="utf-8") == setup_before
    assert config_path.read_text(encoding="utf-8") == config_before
    assert not (tmp_path / ".local" / "connect").exists()


def test_list_agents_exact_fallback_selects_it_without_changing_active(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _setup_path, config_path = _seed_it_setup(tmp_path)
    original = config_path.read_text(encoding="utf-8")

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, agent_id: str) -> dict:
            assert agent_id == AGENT_ID
            return {
                "bot": {
                    "cdsBotId": AGENT_ID,
                    "displayName": "Employee Self-Service (IT)",
                    "schemaName": snow.IT_SCHEMA_NAME,
                }
            }

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"] == [
        {
            "id": AGENT_ID,
            "slug": "employee-self-service-it",
            "name": "Employee Self-Service (IT)",
            "profile": "itsm",
            "provider": "servicenow-da-itsm",
            "product": "ServiceNow ITSM",
            "status": "ready",
            "selectable": True,
        }
    ]
    assert config_path.read_text(encoding="utf-8") == original


def test_list_agents_exact_fallback_accepts_unenrolled_it_authoring(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path, enrolled=False)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, agent_id: str) -> dict:
            assert agent_id == AGENT_ID
            return {
                "bot": {
                    "cdsBotId": AGENT_ID,
                    "displayName": "Employee Self-Service (IT)",
                    "schemaName": snow.IT_SCHEMA_NAME,
                }
            }

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"][0]["id"] == AGENT_ID
    assert result["agents"][0]["profile"] == "itsm"
    assert result["agents"][0]["selectable"] is True
    assert not (tmp_path / ".local" / "connect").exists()


def test_list_agents_exact_fallback_has_hr_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _write_foundation_context(tmp_path)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, agent_id: str) -> dict:
            assert agent_id == AGENT_ID
            return {
                "bot": {
                    "cdsBotId": AGENT_ID,
                    "displayName": "Employee Self-Service (HR)",
                    "schemaName": snow.HR_SCHEMA_NAME,
                }
            }

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"][0]["profile"] == "hrsd"
    assert result["agents"][0]["provider"] == "servicenow-da-hrsd"
    assert result["agents"][0]["selectable"] is True


def test_list_agents_exact_mismatch_is_not_selectable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, _agent_id: str) -> dict:
            return {
                "bot": {
                    "cdsBotId": "00000000-0000-4000-8000-000000009999",
                    "displayName": "Employee Self-Service (IT)",
                    "schemaName": snow.IT_SCHEMA_NAME,
                }
            }

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"] == []
    assert result["discoveryErrors"][0]["status"] == "lookup-failed"
    assert "different agent identity" in result["discoveryErrors"][0]["message"]


def test_list_agents_exact_failure_is_actionable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, _agent_id: str) -> dict:
            raise snow.AgentBuilderHTTPError(
                "Component fetch",
                403,
                request_id="request-id",
            )

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"] == []
    assert result["discoveryErrors"][0]["status"] == "not-authorized"
    assert "request request-id" in result["discoveryErrors"][0]["message"]


@pytest.mark.parametrize(
    ("status_code", "expected_status"),
    [
        (401, "authentication-required"),
        (404, "not-found"),
        (429, "throttled"),
        (503, "service-unavailable"),
    ],
)
def test_list_agents_exact_http_failures_are_explicit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    status_code: int,
    expected_status: str,
) -> None:
    _seed_it_setup(tmp_path, enrolled=False)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, _agent_id: str) -> dict:
            raise snow.AgentBuilderHTTPError(
                "Component fetch",
                status_code,
                request_id="request-id",
            )

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"] == []
    assert result["discoveryErrors"][0]["status"] == expected_status


def test_list_agents_exact_unknown_schema_is_not_selectable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path, enrolled=False)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return []

        def fetch_components(self, _agent_id: str) -> dict:
            return {
                "bot": {
                    "cdsBotId": AGENT_ID,
                    "displayName": "Contoso Help",
                    "schemaName": "gptagent_contosohelp",
                }
            }

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert result["agents"] == []
    assert result["discoveryErrors"][0]["status"] == "lookup-failed"
    assert "supported Employee Self-Service" in (
        result["discoveryErrors"][0]["message"]
    )


def test_list_agents_rejects_environment_mismatch_before_remote_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _setup_path, config_path = _seed_it_setup(tmp_path, enrolled=False)
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["environmentId"] = "00000000-0000-4000-8000-000000009998"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: pytest.fail("remote client must not be created"),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="different environment environmentId values",
    ):
        snow.list_agent_choices(tmp_path)


def test_list_agents_rejects_account_mismatch_before_remote_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(
        tmp_path,
        enrolled=False,
        canonical_account="expected@example.test",
        operational_account="other@example.test",
    )
    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: pytest.fail("remote client must not be created"),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="different Microsoft accounts",
    ):
        snow.list_agent_choices(tmp_path)


def test_load_context_accepts_canonical_unenrolled_authoring(
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path, enrolled=False)

    with snow.product_profile_context("itsm"):
        context = snow.load_context(tmp_path, agent_id=AGENT_ID)

    assert context["agent"]["alm"] == {"isEnrolled": False}
    assert "authoring_ready" not in context["agentSetup"]


def test_list_agents_shows_unconfigured_live_it_agent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)
    other_id = "00000000-0000-4000-8000-000000009999"

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return [
                {
                    "botId": AGENT_ID,
                    "fullBotName": "Employee Self-Service (IT)",
                    "realm": "dev",
                },
                {
                    "botId": other_id,
                    "fullBotName": "Employee Self-Service IT",
                    "realm": "dev",
                },
            ]

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)
    unconfigured = next(
        choice for choice in result["agents"] if choice["id"] == other_id
    )

    assert unconfigured["profile"] == "itsm"
    assert unconfigured["status"] == "setup-required"
    assert unconfigured["selectable"] is False


def test_list_agents_shows_unconfigured_live_hr_agent_without_local_setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)
    hr_id = "00000000-0000-4000-8000-000000009998"

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return [
                {
                    "botId": AGENT_ID,
                    "fullBotName": "Employee Self-Service (IT)",
                    "realm": "dev",
                },
                {
                    "botId": hr_id,
                    "fullBotName": "Employee Self-Service (HR)",
                    "schemaName": snow.HR_SCHEMA_NAME,
                    "realm": "dev",
                },
            ]

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)
    unconfigured = next(
        choice for choice in result["agents"] if choice["id"] == hr_id
    )

    assert unconfigured["profile"] == "hrsd"
    assert unconfigured["status"] == "setup-required"
    assert unconfigured["selectable"] is False


def test_list_agents_deduplicates_collection_without_exact_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path, enrolled=False)

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return [
                {
                    "botId": AGENT_ID,
                    "fullBotName": "Employee Self-Service (IT)",
                    "schemaName": snow.IT_SCHEMA_NAME,
                },
                {
                    "botId": AGENT_ID.upper(),
                    "fullBotName": "Duplicate card",
                    "schemaName": snow.IT_SCHEMA_NAME,
                },
            ]

        def fetch_components(self, _agent_id: str) -> dict:
            pytest.fail("listed canonical identity must not use exact fallback")

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)

    assert [agent["id"] for agent in result["agents"]] == [AGENT_ID]
    assert result["agents"][0]["selectable"] is True
    assert not (tmp_path / ".local" / "connect").exists()


def test_list_agents_uses_live_schema_for_renamed_unconfigured_agent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _seed_it_setup(tmp_path)
    other_id = "00000000-0000-4000-8000-000000009999"

    class FakeAgentBuilder:
        def list_agents(self) -> list[dict]:
            return [
                {
                    "botId": AGENT_ID,
                    "fullBotName": "Employee Self-Service (IT)",
                    "realm": "dev",
                },
                {
                    "botId": other_id,
                    "fullBotName": "Contoso IT Help",
                    "schemaName": snow.IT_SCHEMA_NAME,
                    "realm": "dev",
                },
            ]

    monkeypatch.setattr(
        snow,
        "_agentbuilder_client",
        lambda _context: FakeAgentBuilder(),
    )

    result = snow.list_agent_choices(tmp_path)
    renamed = next(
        choice for choice in result["agents"] if choice["id"] == other_id
    )

    assert renamed["name"] == "Contoso IT Help"
    assert renamed["profile"] == "itsm"
    assert renamed["status"] == "setup-required"
    assert renamed["selectable"] is False


def test_itsm_profile_does_not_import_legacy_hr_state(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = {
        "root": tmp_path,
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {"id": ENVIRONMENT_ID, "ring": "test"},
    }
    legacy = tmp_path / snow._legacy_state_path(AGENT_ID)
    legacy.parent.mkdir(parents=True)
    legacy.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agentId": AGENT_ID,
                "environmentId": ENVIRONMENT_ID,
                "topicEnablement": {"customerChoice": "enable-all"},
            }
        ),
        encoding="utf-8",
    )

    with snow.product_profile_context("itsm"):
        state = snow._load_lifecycle_state(context, _itsm_components())

    assert state["provider"] == "servicenow-da-itsm"
    assert "legacySourcePath" not in state["migration"]
    assert "topics" not in state["evidence"]


def test_itsm_migrate_state_rejects_without_creating_state(
    tmp_path: Path,
) -> None:
    context = {
        "root": tmp_path,
        "agent": {
            "id": AGENT_ID,
            "schema_name": snow.IT_SCHEMA_NAME,
            "workspace_slug": "employee-self-service-it",
        },
        "active": {"slug": "employee-self-service-it"},
        "environment": {"id": ENVIRONMENT_ID, "ring": "test"},
    }

    with snow.product_profile_context("itsm"):
        state_path = snow._lifecycle_state_path(context)
        with pytest.raises(
            snow.ServiceNowConnectError,
            match="supported only for the HRSD provider",
        ):
            snow.migrate_state(context)

    assert not (tmp_path / state_path).exists()


def test_connectivity_discovery_timeout_is_single_attempt_and_actionable() -> None:
    calls = []

    class FakeSession:
        def request(self, *args, **kwargs):
            calls.append((args, kwargs))
            raise snow.requests.Timeout("slow read")

    client = snow.ConnectivityClient(
        "https://example.environment.api.test.powerplatform.com",
        ENVIRONMENT_ID,
        "token",
        ring="test",
        session=FakeSession(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match="60-second HTTP connect/read timeout",
    ) as raised:
        client.list_connections()

    assert len(calls) == 1
    assert calls[0][1]["timeout"] == snow.CONNECTIVITY_READ_TIMEOUT_SECONDS
    assert raised.value.details == {
        "category": "timeout",
        "timeoutSeconds": 60,
        "mutationMayHaveOccurred": False,
        "retryable": True,
    }
    assert "No remote write was attempted" in str(raised.value)
    assert "not a whole-invocation deadline" in str(raised.value)


def test_connectivity_throttle_stops_without_retry_and_preserves_retry_after() -> None:
    calls = []

    class FakeResponse:
        ok = False
        status_code = 429
        headers = {
            "Retry-After": "45",
            "x-ms-request-id": "request-123",
        }

        @staticmethod
        def json():
            return {"error": {"code": "TooManyRequests"}}

    class FakeSession:
        def request(self, *args, **kwargs):
            calls.append((args, kwargs))
            return FakeResponse()

    client = snow.ConnectivityClient(
        "https://example.environment.api.test.powerplatform.com",
        ENVIRONMENT_ID,
        "token",
        ring="test",
        session=FakeSession(),
    )

    with pytest.raises(
        snow.ServiceNowConnectError,
        match=r"HTTP 429.*retry-after 45",
    ) as raised:
        client.list_connections()

    assert len(calls) == 1
    assert raised.value.details == {
        "category": "throttled",
        "statusCode": 429,
        "errorCode": "TooManyRequests",
        "retryAfter": "45",
        "requestId": "request-123",
        "mutationMayHaveOccurred": False,
        "retryable": True,
    }


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
def test_inspect_admin_timeout_preserves_error_and_allows_manual_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context()
    components = _components()
    if profile == "itsm":
        context = {
            **context,
            "agent": {
                **context["agent"],
                "schema_name": snow.IT_SCHEMA_NAME,
                "workspace_slug": "employee-self-service-it",
            },
            "active": {"slug": "employee-self-service-it"},
        }
        components = _itsm_components()
    with snow.product_profile_context(profile):
        state = snow._state_base(context, components)
        state_path = snow._lifecycle_state_path(context)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        class FakeConnectivity:
            def list_connections(self):
                raise snow.ServiceNowConnectError(
                    "ServiceNow connection discovery reached the configured "
                    "60-second HTTP connect/read timeout.",
                    details={
                        "category": "timeout",
                        "mutationMayHaveOccurred": False,
                    },
                )

        monkeypatch.setattr(
            snow,
            "_connectivity_client",
            lambda _context: FakeConnectivity(),
        )

        discovery = snow.inspect_admin_setup(context)

    assert discovery["connectionCandidates"] == []
    assert discovery["instanceCandidates"] == []
    assert discovery["instanceInputRequired"] is True
    assert discovery["instanceQuestion"]["allowFreeformInput"] is True
    assert discovery["discoveryError"]["details"] == {
        "category": "timeout",
        "mutationMayHaveOccurred": False,
    }
    assert "couldn't check your existing connections" in (
        discovery["instanceQuestion"]["question"]
    )
    assert "couldn't check your existing connections" in (
        discovery["manualInstanceQuestion"]["question"]
    )
    assert "**Problem**" not in discovery["instanceQuestion"]["question"]
    assert "ask your ServiceNow administrator" in (
        discovery["instanceQuestion"]["question"]
    )
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["adminSetup"]["preflight"]["discovery"][
        "discoveryError"
    ] == discovery["discoveryError"]
    assert saved["adminSetup"]["phaseHandoffs"]["preflight"] == {
        "status": "pending"
    }


def test_inspect_admin_inventory_marker_describes_transport_not_wall_clock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    state = snow._state_base(_context(), _components())
    state_path = _lifecycle_path(tmp_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state), encoding="utf-8")

    class FakeConnectivity:
        def list_connections(self):
            return []

    monkeypatch.setattr(
        snow,
        "_connectivity_client",
        lambda _context: FakeConnectivity(),
    )

    snow.inspect_admin_setup(_context())

    marker = next(
        line
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("DA_ADMIN_PREFLIGHT_PROGRESS_JSON:")
    )
    progress = json.loads(marker.split(":", 1)[1])
    assert progress == {
        "stage": "connection-inventory",
        "state": "starting",
        "mode": "read-only",
        "httpConnectReadTimeoutSeconds": 60,
        "wholeInvocationDeadline": None,
    }


def test_main_emits_authentication_marker_before_admin_discovery(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(snow, "load_context", lambda: _context())
    monkeypatch.setattr(
        snow,
        "inspect_admin_setup",
        lambda _context: {"status": "ok"},
    )

    assert snow.main(["inspect-admin-setup"]) == 0

    lines = capsys.readouterr().out.splitlines()
    marker = next(
        line
        for line in lines
        if line.startswith("DA_ADMIN_PREFLIGHT_PROGRESS_JSON:")
    )
    assert json.loads(marker.split(":", 1)[1]) == {
        "stage": "authentication",
        "state": "starting",
        "mode": "read-only-preparation",
    }


def test_old_receipts_with_retired_source_hash_still_validate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    context = _context_at(tmp_path)
    _record_test_identity_mapping(tmp_path)

    state = snow._load_lifecycle_state(context)
    current = state["evidence"]["identityMapping"]
    assert "sourceWorkbookSha256" not in current
    assert "sourceWorkbookRole" not in current
    assert snow._servicenow_mapping_receipt_provenance_current(current)

    for key in ("identityClaimCandidates", "identityMapping"):
        receipt = state["evidence"][key]
        receipt["sourceWorkbookSha256"] = "d" * 64
        receipt["sourceWorkbookRole"] = "legacy-handoff"
        receipt["importedFileFormat"] = "xlsx"
        receipt["sheetProtected"] = True
    snow._write_lifecycle_state(context, state)

    reloaded = snow._load_lifecycle_state(context)
    legacy = snow._validated_identity_mapping(context, reloaded)
    assert legacy["sourceWorkbookSha256"] == "d" * 64
    assert snow._servicenow_mapping_receipt_provenance_current(legacy)
    assert snow._validated_claim_candidates(context, reloaded)


def test_servicenow_connect_assets_have_no_retired_identity_file_route() -> None:
    repo = Path(__file__).resolve().parents[2]
    skills = repo / "solutions" / "ess-maker-skills" / "src" / "skills"
    paths = [
        repo
        / "solutions"
        / "ess-maker-skills"
        / "scripts"
        / "connect_servicenow_da.py",
        repo
        / "solutions"
        / "ess-maker-skills"
        / ".github"
        / "prompts"
        / "connect.prompt.md",
        skills / "connect" / "shared" / "lifecycle-runner.md",
    ]
    for folder in ("servicenow-da", "servicenow-da-hrsd", "servicenow-da-itsm"):
        paths.extend(
            path
            for path in (skills / "connect" / folder).rglob("*")
            if path.is_file()
        )
    paths.extend(
        (
            repo
            / "solutions"
            / "ess-maker-skills"
            / "scripts"
            / "flightcheck"
            / "checks"
        ).glob("servicenow_da_*.py")
    )
    retired = (
        "servicenow-identity-claims-entra",
        "servicenow-identity-mapping-servicenow",
        "IDENTITY_WORKBOOK",
        "identity-mapping-handoff",
        "record-identity-mapping",
        "workbookPath",
        ".xlsx",
        "sourceWorkbookSha256",
    )
    assert paths
    offenders = [
        f"{path.name}: {token}"
        for path in paths
        for token in retired
        if token in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
    assert not list(
        (skills / "connect" / "shared" / "templates").glob("servicenow-*")
    )


def _recording_setup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> tuple[dict, dict, str]:
    product = snow.PRODUCT_PROFILES[profile]
    slug = (
        "employee-self-service-hr" if profile == "hrsd" else "employee-self-service-it"
    )
    context = _profile_context(
        profile,
        agent_id=AGENT_ID if profile == "hrsd" else OTHER_AGENT_ID,
        agent_slug=slug,
    )
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT
        / "src"
        / "skills"
        / "connect"
        / product.provider_key
        / "contract.json"
    )
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target = tmp_path / product.contract_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(contract), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(context, _components())
        state["attested"] = True
        state["attestedAt"] = "2026-10-29T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {"status": "pending", "checkpointResults": {}}
            for phase in contract["phases"]
        }
        snow._write_lifecycle_state(context, state)
    return context, contract, profile


def _satisfy_manual_evidence(
    state: dict,
    phase_contract: dict,
) -> None:
    config = phase_contract["manualAcknowledgementEvidence"]
    phase_id = phase_contract["id"]
    record = {"status": config["acceptedRecordStatuses"][0]}
    evidence = {
        "kind": config["requiredEvidenceKind"],
        "recordedAt": "2026-10-29T01:00:00Z",
        **config.get("requiredValues", {}),
    }
    for binding in config.get("bindings", []):
        value = snow._state_dot_value(
            state,
            binding["statePath"],
            phase_id=phase_id,
        )
        if value in {None, ""}:
            value = f"bound-{binding['statePath']}"
            node = state
            parts = binding["statePath"].split(".")
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        node = evidence
        parts = binding["evidencePath"].split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    path = config["path"].replace("{phaseId}", phase_id).split(".")
    if config["evidenceObjectPath"]:
        record[config["evidenceObjectPath"]] = evidence
    else:
        record.update(evidence)
    node = state
    for part in path[:-1]:
        node = node.setdefault(part, {})
    node[path[-1]] = record


def _record_phase(
    context: dict,
    profile: str,
    phase: str,
    *statuses: str,
    ack: list[str] | None = None,
) -> dict:
    with snow.product_profile_context(profile):
        contract = json.loads(
            (context["root"] / snow.CONTRACT_PATH).read_text(encoding="utf-8")
        )
        phase_contract = next(
            item for item in contract["phases"] if item["id"] == phase
        )
        return snow.record_checkpoint_results(
            context,
            phase_id=phase,
            results=[
                f"{target}={status}"
                for target, status in zip(
                    phase_contract["checkpoints"], statuses, strict=True
                )
            ],
            maker_acknowledged=ack,
        )


def _recorded_phase(context: dict, profile: str, phase: str) -> dict:
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
    return state["phases"][phase]


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_record_checkpoint_results_walks_every_phase_without_hand_edits(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    context, contract, _ = _recording_setup(monkeypatch, tmp_path, profile)
    assert contract["checkpointRecording"] == "provider-command-v1"
    walked: list[str] = []
    for phase_contract in contract["phases"]:
        phase = phase_contract["id"]
        status = (phase_contract.get("completionStatuses") or ["Passed"])[0]
        if status == "Manual":
            with snow.product_profile_context(profile):
                state = snow._load_lifecycle_state(context)
                _satisfy_manual_evidence(state, phase_contract)
                snow._write_lifecycle_state(context, state)
        result = _record_phase(
            context,
            profile,
            phase,
            *[status for _ in phase_contract["checkpoints"]],
        )
        assert result["schemaVersion"] == "servicenow.checkpoint-recording.v1"
        assert result["outcome"] == "done", result["reasons"]
        walked.append(phase)
        assert result["resumeArguments"] == [
            item for done_phase in walked for item in ("--verified-phase", done_phase)
        ]
        recorded = _recorded_phase(context, profile, phase)
        assert recorded["status"] == "done"
        assert recorded["lastVerifiedAt"]
        if status == "Manual":
            acknowledgement = next(
                iter(recorded["checkpointAcknowledgements"].values())
            )
            assert acknowledgement["source"] == "matching-action-evidence"
            assert acknowledgement["evidenceKind"]
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
        completed = snow._completed_contract_phase_ids(
            state,
            contract["phases"],
        )
    assert completed == {phase["id"] for phase in contract["phases"]}


@pytest.mark.parametrize("failed", ["Failed", "Error", "Blocked"])
def test_record_checkpoint_results_blocks_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failed: str,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")

    result = _record_phase(context, profile, "preflight", failed)

    assert result["outcome"] == "blocked"
    assert result["resumeArguments"] == []
    assert _recorded_phase(context, profile, "preflight")["status"] == "blocked"


def test_record_checkpoint_results_keeps_phase_open_for_non_completing_status(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")

    result = _record_phase(context, profile, "preflight", "NotConfigured")

    assert result["outcome"] == "in-progress"
    assert "NotConfigured" in result["reasons"][0]
    recorded = _recorded_phase(context, profile, "preflight")
    assert recorded["status"] == "in-progress"
    assert "lastVerifiedAt" not in recorded


def test_record_checkpoint_results_requires_current_evidence_for_manual(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    _record_phase(context, profile, "preflight", "Passed")

    result = _record_phase(
        context,
        profile,
        "plugin-prerequisites",
        "Manual",
    )

    assert result["outcome"] == "in-progress"
    assert "no current provider evidence" in result["reasons"][0]
    recorded = _recorded_phase(context, profile, "plugin-prerequisites")
    assert recorded["status"] == "in-progress"
    assert recorded["checkpointAcknowledgements"] == {}


def test_record_checkpoint_results_accepts_reused_admin_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, contract, profile = _recording_setup(
        monkeypatch,
        tmp_path,
        "hrsd",
    )
    _record_phase(context, profile, "preflight", "Passed")
    phase_contract = next(
        item for item in contract["phases"] if item["id"] == "plugin-prerequisites"
    )
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
        _satisfy_manual_evidence(state, phase_contract)
        state["adminSetup"]["phaseHandoffs"]["plugin-prerequisites"]["status"] = (
            "reused"
        )
        snow._write_lifecycle_state(context, state)

    result = _record_phase(
        context,
        profile,
        "plugin-prerequisites",
        "Manual",
    )

    assert result["outcome"] == "done"
    assert result["acknowledged"] == ["SN-DA-HRSD-PLUGIN-001"]


def test_record_checkpoint_results_requires_explicit_warning_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, contract, profile = _recording_setup(
        monkeypatch,
        tmp_path,
        "hrsd",
    )
    contract["phases"][0]["completionStatuses"] = ["Passed", "Warning"]
    with snow.product_profile_context(profile):
        (tmp_path / snow.CONTRACT_PATH).write_text(
            json.dumps(contract),
            encoding="utf-8",
        )

    unconfirmed = _record_phase(context, profile, "preflight", "Warning")
    confirmed = _record_phase(
        context,
        profile,
        "preflight",
        "Warning",
        ack=["SN-DA-HRSD-ADMIN-PREFLIGHT-001"],
    )

    assert unconfirmed["outcome"] == "in-progress"
    assert confirmed["outcome"] == "done"
    acknowledgement = _recorded_phase(context, profile, "preflight")[
        "checkpointAcknowledgements"
    ]["SN-DA-HRSD-ADMIN-PREFLIGHT-001"]
    assert acknowledgement["source"] == "maker-confirmation"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        (
            {"phase_id": "nope", "results": ["X=Passed"]},
            "not in the lifecycle contract",
        ),
        (
            {
                "phase_id": "preflight",
                "results": ["SN-DA-HRSD-TOPICS-001=Passed"],
            },
            "does not belong",
        ),
        (
            {
                "phase_id": "preflight",
                "results": ["SN-DA-HRSD-ADMIN-PREFLIGHT-001=Great"],
            },
            "unknown status",
        ),
        (
            {
                "phase_id": "preflight",
                "results": [
                    "SN-DA-HRSD-ADMIN-PREFLIGHT-001=Passed",
                    "SN-DA-HRSD-ADMIN-PREFLIGHT-001=Passed",
                ],
            },
            "more than once",
        ),
        (
            {"phase_id": "preflight", "results": ["no-separator"]},
            "CHECKPOINT_ID=Status",
        ),
        (
            {
                "phase_id": "preflight",
                "results": ["SN-DA-HRSD-ADMIN-PREFLIGHT-001=Passed"],
                "maker_acknowledged": ["SN-DA-HRSD-ADMIN-PREFLIGHT-001"],
            },
            "cannot be acknowledged",
        ),
        (
            {
                "phase_id": "credential",
                "results": ["SN-DA-HRSD-CREDENTIAL-001=Passed"],
            },
            "must be done before",
        ),
    ],
)
def test_record_checkpoint_results_rejects_invalid_input(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kwargs: dict,
    message: str,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    state_path = snow._lifecycle_state_path(context)
    with snow.product_profile_context(profile):
        before = (tmp_path / state_path).read_bytes()
        with pytest.raises(snow.ServiceNowConnectError, match=message):
            snow.record_checkpoint_results(context, **kwargs)
        assert (tmp_path / state_path).read_bytes() == before


def test_record_checkpoint_results_requires_accepted_plan(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
        state["acceptedContractRevision"] = 1
        snow._write_lifecycle_state(context, state)
        with pytest.raises(snow.ServiceNowConnectError, match="not accepted"):
            snow.record_checkpoint_results(
                context,
                phase_id="preflight",
                results=["SN-DA-HRSD-ADMIN-PREFLIGHT-001=Passed"],
            )


def test_record_checkpoint_results_loads_state_without_acknowledgements(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    state_path = tmp_path / snow._lifecycle_state_path(context)
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    for phase in raw["phases"].values():
        phase.pop("checkpointAcknowledgements", None)
    state_path.write_text(json.dumps(raw), encoding="utf-8")

    result = _record_phase(context, profile, "preflight", "Passed")

    assert result["outcome"] == "done"


def test_record_checkpoint_results_cli_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    context, _, _ = _recording_setup(monkeypatch, tmp_path, "hrsd")
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: context)

    code = snow.main(
        [
            "--provider",
            "servicenow-da-hrsd",
            "--agent-slug",
            "employee-self-service-hr",
            "record-checkpoint-results",
            "--phase",
            "preflight",
            "--result",
            "SN-DA-HRSD-ADMIN-PREFLIGHT-001=Passed",
        ]
    )

    output = json.loads(capsys.readouterr().out)
    assert code == 0
    assert output["outcome"] == "done"
    assert output["resumeArguments"] == ["--verified-phase", "preflight"]


def test_every_command_output_carries_agent_rules(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    context, _, _ = _recording_setup(monkeypatch, tmp_path, "hrsd")
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: context)

    assert snow.main(
        [
            "--provider",
            "servicenow-da-hrsd",
            "--agent-slug",
            "employee-self-service-hr",
            "record-checkpoint-results",
            "--phase",
            "preflight",
            "--result",
            "SN-DA-HRSD-ADMIN-PREFLIGHT-001=Passed",
        ]
    ) == 0
    output = json.loads(capsys.readouterr().out)
    rules = " ".join(output["agentRules"])
    assert len(output["agentRules"]) <= 8
    assert "launcher resolved by /setup" in rules
    assert "renderBlock.text" in rules
    assert "lifecycle.json by hand" in rules
    assert "*> $null" in rules
    assert "lifecycle-runner.md" in rules
    assert list(output)[:2] == ["endTurn", "nextCommand"]
    assert output["endTurn"] is False
    assert "resume-handoff" in output["nextCommand"]
    assert "--verified-phase preflight" in output["nextCommand"]
    assert list(output).index("agentRules") == 2

    assert snow.main(
        [
            "--provider",
            "servicenow-da-hrsd",
            "--agent-slug",
            "employee-self-service-hr",
            "record-checkpoint-results",
            "--phase",
            "preflight",
            "--result",
            "NOT-A-RESULT",
        ]
    ) == 1
    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "error"
    assert error["agentRules"] == output["agentRules"]


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_record_outputs_carry_exact_resume_flags_so_preflight_does_not_loop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    profile: str,
) -> None:
    context, _, _ = _recording_setup(monkeypatch, tmp_path, profile)
    monkeypatch.setattr(snow, "load_context", lambda **_kwargs: context)
    monkeypatch.setattr(snow, "ACTIVE_PROFILE", snow.ACTIVE_PROFILE)
    provider = context["provider"] if "provider" in context else None
    provider = provider or (
        "servicenow-da-hrsd" if profile == "hrsd" else "servicenow-da-itsm"
    )
    base = ["--provider", provider]
    capsys.readouterr()
    checkpoint = (
        "SN-DA-HRSD-ADMIN-PREFLIGHT-001"
        if profile == "hrsd"
        else "SN-DA-ITSM-ADMIN-PREFLIGHT-001"
    )
    assert snow.main(
        [
            *base,
            "record-checkpoint-results",
            "--phase",
            "preflight",
            "--result",
            f"{checkpoint}=Passed",
        ]
    ) == 0
    recorded = json.loads(capsys.readouterr().out)
    assert recorded["endTurn"] is False
    command = recorded["nextCommand"]
    assert "resume-handoff" in command
    assert "--verified-phase preflight" in command

    flags = command.split("resume-handoff", 1)[1].split()
    assert snow.main([*base, "resume-handoff"]) == 0
    bare = json.loads(capsys.readouterr().out)
    assert bare["lifecycle"]["phase"]["id"] == "preflight"
    assert bare["lifecycle"]["phase"]["mode"] == "reverify-done"

    assert snow.main([*base, "resume-handoff", *flags]) == 0
    followed = json.loads(capsys.readouterr().out)
    assert followed["lifecycle"]["phase"]["id"] != "preflight"


def test_agent_rules_put_chat_message_first_and_skip_adapt_question() -> None:
    result = {"decision": "x", "renderBlock": {"text": "T"}, "progress": {}}

    ordered = snow._with_agent_rules(result, "resume-handoff")

    assert list(ordered)[:2] == ["chatMessage", "endTurn"]
    assert ordered["chatMessage"] == "T"
    assert list(ordered).index("renderBlock") < list(ordered).index(
        "agentRules"
    ) < list(ordered).index("decision")
    assert snow._with_agent_rules(result, "adapt-question") is result


def test_new_state_write_records_integrity_and_tamper_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tamper_check_enabled: None,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    _record_phase(context, profile, "preflight", "Passed")
    state_path = tmp_path / snow._lifecycle_state_path(context)
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    assert len(raw["stateIntegrity"]) == 64

    with snow.product_profile_context(profile):
        assert snow._load_lifecycle_state(context)["phases"]["preflight"]

    raw["checkpointResults"] = {"SN-DA-HRSD-OIDC-001": "Passed"}
    state_path.write_text(json.dumps(raw), encoding="utf-8")
    with snow.product_profile_context(profile):
        with pytest.raises(snow.ServiceNowConnectError) as excinfo:
            snow._load_lifecycle_state(context)
    assert excinfo.value.details == {"decision": "stop-tampered"}
    assert "Do not edit it by hand" in str(excinfo.value)


def test_state_without_integrity_hash_still_loads_and_is_restamped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tamper_check_enabled: None,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    state_path = tmp_path / snow._lifecycle_state_path(context)
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    raw.pop("stateIntegrity")
    state_path.write_text(json.dumps(raw), encoding="utf-8")

    result = _record_phase(context, profile, "preflight", "Passed")

    assert result["outcome"] == "done"
    restamped = json.loads(state_path.read_text(encoding="utf-8"))
    assert connect_lifecycle.state_integrity_digest(restamped) == (
        restamped["stateIntegrity"]
    )


def test_resume_handoff_render_block_is_one_ready_to_emit_message(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
        state["adminSetup"]["preflight"]["instanceName"] = "dev184242"
        state["adminSetup"]["preflight"]["discovery"] = {
            "instanceInputRequired": False,
        }
        snow._write_lifecycle_state(context, state)
        result = snow.resume_handoff(
            context,
            executed_actions=frozenset({"preflight"}),
        )

    block = result["renderBlock"]
    assert block["kind"] == "progress"
    assert result["progress"]["internal"]["groupedText"] in block["text"]
    assert (
        result["progress"]["internal"]["currentPhase"]["startText"]
        in block["text"]
    )
    assert "Next:" not in block["text"]
    assert "assistant message" in block["instruction"]
    assert "Replace the leading `python`" in (result["checkpoints"]["interpreterNote"])


@pytest.mark.parametrize(
    ("profile", "agent", "purpose", "forbidden"),
    [
        ("hrsd", "Employee Self-Service HR", "HR cases", "IT"),
        (
            "itsm",
            "Employee Self-Service IT",
            "ServiceNow IT tickets",
            "HR",
        ),
    ],
)
def test_dev_opening_is_rendered_once_at_fresh_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent: str,
    purpose: str,
    forbidden: str,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, profile)
    context["environment"]["display_name"] = "Contoso Dev"
    with snow.product_profile_context(profile):
        first = snow.resume_handoff(context, executed_actions=frozenset())
        second = snow.resume_handoff(context, executed_actions=frozenset())
        state = snow._load_lifecycle_state(context)

    text = first["renderBlock"]["text"]
    assert text.startswith(
        f"We'll connect **{agent}** to ServiceNow in **Contoso Dev** so "
        f"employees can create and track their own {purpose}."
    )
    assert (
        "You'll need help from your ServiceNow and Microsoft Entra "
        "administrators. We'll confirm their setup, create the connection "
        "in Copilot Studio, then test it with your account."
    ) in text
    assert (
        "We're checking whether your account can configure this agent in "
        "Contoso Dev before setup begins."
    ) in text
    assert "**ServiceNow instance:**" not in text
    assert f"{forbidden} cases" not in text.split("\n\n")[0]
    assert "We'll connect" not in second["renderBlock"]["text"]
    assert state["openingShown"]["shownAt"]


def test_dev_opening_includes_instance_and_omits_unrecorded_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    context["environment"].pop("display_name", None)
    context["environment"].pop("displayName", None)
    context["environment"].pop("name", None)
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
        state["adminSetup"]["preflight"]["instanceName"] = "dev184242"
        text = snow._dev_opening_text(context, state)

    assert "to ServiceNow so employees can" in text
    assert "**ServiceNow instance:** https://dev184242.service-now.com" in text
    assert "can configure this agent before setup begins." in text
    assert context["environment"]["id"] not in text


def test_dev_opening_is_not_shown_on_resume(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    context["environment"]["display_name"] = "Contoso Dev"
    with snow.product_profile_context(profile):
        state = snow._load_lifecycle_state(context)
        state["phases"]["preflight"]["status"] = "done"
        snow._write_lifecycle_state(context, state)
        result = snow.resume_handoff(
            context,
            executed_actions=frozenset({"preflight"}),
        )

    assert result["progress"]["mode"] == "resume"
    assert "We'll connect" not in result["renderBlock"]["text"]


@pytest.mark.parametrize(
    ("profile", "lookup", "records"),
    [("hrsd", "HR case lookup", "cases"), ("itsm", "IT ticket lookup", "tickets")],
)
def test_dev_final_message_follows_spec_and_omits_unrecorded_environment(
    profile: str,
    lookup: str,
    records: str,
) -> None:
    with snow.product_profile_context(profile):
        named = snow._dev_final_message("Contoso Dev")
        unnamed = snow._dev_final_message(None)

    assert named.startswith(
        "**Congratulations!**\n\n"
        f"Your ServiceNow connection worked for the {lookup} in Contoso Dev."
    )
    assert f"returned the {records} you expected in the Test pane." in named
    assert named.endswith(
        f"Creating {records} and sign-in for other employees haven't been "
        "verified."
    )
    assert f"for the {lookup}.\n\n" in unnamed


@pytest.mark.parametrize(
    ("progress", "group_changed", "gate", "waiting", "kind", "expected"),
    [
        ({"mode": "fresh"}, False, False, False, "plan", "PLAN"),
        ({"mode": "resume"}, True, False, False, "plan", "PLAN"),
        ({"mode": "resume"}, False, True, False, "plan", "PLAN"),
        ({"mode": "resume"}, False, False, False, "progress", "G"),
        (
            {"mode": "resume"},
            False,
            False,
            True,
            "waiting",
            f"W\n\nWAIT\n\n{snow._WAITING_RESUME_NOTE}",
        ),
        (
            {"mode": "resume", "currentPhase": {"status": "needs-attention"}},
            False,
            False,
            False,
            "error",
            "E\n\nATTN",
        ),
    ],
)
def test_resume_render_block_kinds(
    progress: dict,
    group_changed: bool,
    gate: bool,
    waiting: bool,
    kind: str,
    expected: str,
) -> None:
    progress = {
        "currentPhase": {"status": "current"},
        **progress,
        "internal": {
            "groupedText": "G",
            "groupedFinalText": None,
            "currentPhase": {
                "startText": "START",
                "groupedWaitingText": "W",
                "waitingText": "WAIT",
                "groupedErrorText": "E",
                "needsAttentionText": "ATTN",
            },
        },
    }
    transport = {
        "businessGroupAvailability": {"gateRequired": gate},
        "internal": {"ordinaryReply": {"text": "PLAN"}},
    }

    block = snow._resume_render_block(
        progress,
        transport,
        group_changed=group_changed,
        waiting=waiting,
    )

    assert block["kind"] == kind
    assert block["text"] == expected


def test_waiting_resume_note_only_on_waiting_blocks() -> None:
    transport = {
        "businessGroupAvailability": {"gateRequired": False},
        "internal": {"ordinaryReply": {"text": "PLAN"}},
    }
    current = {
        "startText": "START",
        "groupedWaitingText": "W",
        "waitingText": "WAIT",
        "groupedErrorText": "E",
        "needsAttentionText": "ATTN",
    }

    def block(progress: dict, **kwargs: bool) -> dict:
        full = {"internal": {"groupedText": "G", "currentPhase": current}, **progress}
        return snow._resume_render_block(
            full, transport, group_changed=False, **kwargs
        )

    waiting = block({"mode": "resume", "currentPhase": {"status": "current"}}, waiting=True)
    assert waiting["text"].endswith(snow._WAITING_RESUME_NOTE)
    for other in (
        block({"mode": "resume", "currentPhase": {"status": "current"}}),
        block({"mode": "resume", "currentPhase": {"status": "needs-attention"}}),
        block({"mode": "fresh", "currentPhase": {"status": "current"}}),
    ):
        assert snow._WAITING_RESUME_NOTE not in other["text"]


def test_resume_render_block_final_is_grouped_final_text() -> None:
    progress = {
        "mode": "resume",
        "currentPhase": None,
        "internal": {"groupedText": "G", "groupedFinalText": "G\n\nDONE"},
    }
    transport = {
        "businessGroupAvailability": {"gateRequired": False},
        "internal": {"ordinaryReply": {"text": "PLAN"}},
    }

    block = snow._resume_render_block(progress, transport, group_changed=False)

    assert block == {
        "kind": "final",
        "text": "G\n\nDONE",
        "instruction": snow._RENDER_INSTRUCTION,
    }


def _assert_grouped_phase_view(text: str, contract: dict) -> None:
    assert text.startswith("**SET UP SERVICENOW")
    assert snow._SETUP_DIVIDER in text.splitlines()
    for removed in (
        "Connection progress:",
        "**Phases**",
        "Responsible role:",
        "Automatic setup",
        "Pending",
        "admin confirmed or reused",
    ):
        assert removed not in text
    task_lines = [line for line in text.splitlines() if line.startswith("- ")]
    expected = sum(
        len(group["phaseIds"]) for group in snow._business_groups(contract)
    )
    assert len(task_lines) == expected


@pytest.mark.parametrize(
    "provider", ["servicenow-da-hrsd", "servicenow-da-itsm"]
)
def test_progress_render_block_is_grouped_and_shows_reused_status(
    provider: str,
) -> None:
    contract = _real_contract(provider)
    done = {"preflight", "plugin-prerequisites", "entra-registration"}
    done |= {"servicenow-oidc", "credential"}
    state = {
        "adminSetup": {"phaseHandoffs": {"credential": {"status": "reused"}}},
        "phases": {
            phase["id"]: {
                "status": "done" if phase["id"] in done else "pending",
                "checkpointResults": (
                    {"X": "Passed"} if phase["id"] in done else {}
                ),
            }
            for phase in contract["phases"]
        },
    }
    progress = snow._build_phase_progress(
        contract,
        state,
        {"decision": "run-action", "phase": {"id": "topics"}},
        executed_actions=frozenset(),
        verified_phases=frozenset(done),
    )
    transport = {
        "businessGroupAvailability": {"gateRequired": False},
        "internal": {"ordinaryReply": {"text": "PLAN"}},
    }

    block = snow._resume_render_block(progress, transport, group_changed=False)

    assert block["kind"] == "progress"
    _assert_grouped_phase_view(block["text"], contract)
    assert "- ✅ Connect ServiceNow to this agent\n" in block["text"]
    assert "Reused" not in block["text"]
    assert "Moving on to Turn on the built-in ServiceNow topics" in block["text"]
    assert "Starting:" not in block["text"]
    assert "Next:" not in block["text"]
    assert "- ⚙️ Turn on the built-in ServiceNow topics\n" in block["text"]
    serialized = json.dumps({"progress": progress, "block": block})
    for removed in (
        "checklistText",
        "waitingChecklistText",
        "errorChecklistText",
        "finalText",
    ):
        assert removed not in serialized
    renderable = {
        key for key in progress if key not in {"internal"}
    }
    assert "groupedText" not in renderable


def test_resume_handoff_moves_flat_ordinary_reply_under_internal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "hrsd")
    with snow.product_profile_context(profile):
        result = snow.resume_handoff(context)

    assert "ordinaryReply" in result["transport"]["internal"]
    assert result["transport"]["internal"]["renderable"] is False
    assert "ordinaryReply" not in result["transport"]
    assert result["renderBlock"]["kind"] == "plan"


@pytest.mark.parametrize("profile_key", ["hrsd", "itsm"])
def test_checkpoint_recording_emits_grouped_waiting_and_error_blocks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile_key: str,
) -> None:
    context, contract, profile = _recording_setup(
        monkeypatch, tmp_path, profile_key
    )
    with snow.product_profile_context(profile):
        done = _record_phase(context, profile, "preflight", "Passed")
        failed = _record_phase(context, profile, "preflight", "Failed")

    assert "renderBlock" not in done
    block = failed["renderBlock"]
    assert block["kind"] == "error"
    _assert_grouped_phase_view(block["text"], contract)
    assert "Review the current setup needs your review" in block["text"]
    assert list(failed)[0] == "renderBlock"


def _profile_words(text: str, profile: str) -> str:
    """Normalise the profile-specific words so HR and IT text can be compared."""
    audience, record, records = (
        ("HR", "case", "cases") if profile == "hrsd" else ("IT", "ticket", "tickets")
    )
    name = "Employee Self-Service " + audience
    text = text.replace(name, "<agent>")
    for word, token in ((records, "<records>"), (record, "<record>")):
        text = text.replace(word, token)
    return text.replace(audience, "<X>")


def test_hr_and_it_maker_messages_share_the_same_wording(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(snow, "ACTIVE_PROFILE", snow.ACTIVE_PROFILE)
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    monkeypatch.setattr(snow, "_other_agent_already_connected", lambda *_: False)
    context = _context()
    context["root"] = tmp_path
    rendered: dict[str, dict[str, str]] = {}
    for profile in ("hrsd", "itsm"):
        with snow.product_profile_context(profile):
            rendered[profile] = {
                "title": snow._setup_title(),
                "ready": snow._dev_test_ready_message(),
                "empty": snow._dev_empty_result_message(),
                "untested": snow._dev_untested_message(),
                "topics": snow._current_task_guidance(
                    context, {}, phase_id="topics", role="Maker"
                ),
                "portal": snow._current_task_guidance(
                    context, {}, phase_id="portal-url", role="Maker"
                ),
                "credential": snow._current_task_guidance(
                    context, {}, phase_id="credential", role="Maker"
                ),
            }
    for key in rendered["hrsd"]:
        assert _profile_words(rendered["hrsd"][key], "hrsd") == _profile_words(
            rendered["itsm"][key], "itsm"
        ), key
    assert rendered["hrsd"]["title"] == "SET UP SERVICENOW"
    assert rendered["itsm"]["title"] == "SET UP SERVICENOW"


@pytest.mark.parametrize("profile", ("hrsd", "itsm"))
@pytest.mark.parametrize("step", snow.REDO_STEPS)
def test_redo_step_notice_gives_safe_step_instructions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    step: str,
) -> None:
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    monkeypatch.setattr(snow, "_other_agent_already_connected", lambda *_: False)
    context = _context()
    context["root"] = tmp_path
    with snow.product_profile_context(profile):
        result = snow.redo_step_notice(context, step)
        wrapped = snow._with_agent_rules(result, "redo-step-notice")
    assert result["status"] == "redo-step-notice"
    assert result["recordsNothing"] is True
    assert wrapped["endTurn"] is True
    text = wrapped["chatMessage"]
    assert text.startswith("That step didn't finish. Here's how to do it again.")
    for forbidden in ("card", "secret:", "password:", "token:"):
        assert forbidden not in text.lower()
    if step == "connection":
        assert "Microsoft Entra ID User Login" in text
        assert "Resource URI" in text and "Instance name" in text
        assert "stays out of this chat" in text
    if step == "topics":
        assert "Reply **Try again**" in text
    assert not list(tmp_path.rglob("*.json"))


def test_redo_step_notice_rejects_unknown_steps(tmp_path: Path) -> None:
    context = _context()
    context["root"] = tmp_path
    with pytest.raises(snow.ServiceNowConnectError, match="Redo step"):
        snow.redo_step_notice(context, "entra")


@pytest.mark.parametrize(
    ("profile", "slug", "title"),
    (
        ("hrsd", "employee-self-service-hr", "SET UP SERVICENOW"),
        ("itsm", "employee-self-service-it", "SET UP SERVICENOW"),
    ),
)
def test_setup_checklist_shows_on_every_resume(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    slug: str,
    title: str,
) -> None:
    product = snow.HRSD_PROFILE if profile == "hrsd" else snow.ITSM_PROFILE
    context = _profile_context(profile, agent_id=AGENT_ID, agent_slug=slug)
    context["root"] = tmp_path
    source_contract = (
        snow.SOLUTION_ROOT / "src" / "skills" / "connect"
        / product.provider_key / "contract.json"
    )
    contract = json.loads(source_contract.read_text(encoding="utf-8"))
    target_contract = tmp_path / product.contract_path
    target_contract.parent.mkdir(parents=True, exist_ok=True)
    target_contract.write_bytes(source_contract.read_bytes())
    monkeypatch.chdir(tmp_path)
    with snow.product_profile_context(profile):
        state = snow._state_base(
            context,
            _target_profile_components(profile, instance_name="dev123"),
        )
        state["attested"] = True
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        state["attestedAt"] = "2026-11-02T00:00:00Z"
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["phases"] = {
            phase["id"]: {
                "status": (
                    "done" if phase["id"] == "preflight" else "pending"
                ),
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
            }
            for phase in contract["phases"]
        }
        snow._write_lifecycle_state(context, state)
        lifecycle_before = snow._lifecycle_state_path(context).read_bytes()

        def resume(verified: set[str]) -> str:
            handoff = snow.resume_handoff(
                context, verified_phases=frozenset(verified)
            )
            # The current question is kept even when the checklist is hidden.
            assert handoff["transport"]["businessGroupAvailability"][
                "question"
            ]
            return "\n".join(
                [
                    str((handoff.get("renderBlock") or {}).get("text") or ""),
                    str(
                        handoff["transport"]["internal"]["ordinaryReply"]
                        ["text"]
                    ),
                ]
            )

        first = resume({"preflight"})
        second = resume({"preflight"})
        assert title in first
        # A repeated resume still shows the checklist; the model may have
        # skipped the earlier output.
        assert title in second
        assert snow._lifecycle_state_path(context).read_bytes() == (
            lifecycle_before
        )

        state = json.loads(
            snow._lifecycle_state_path(context).read_text(encoding="utf-8")
        )
        for phase_id in ("plugin-prerequisites", "entra-registration"):
            if phase_id in state["phases"]:
                state["phases"][phase_id]["status"] = "done"
                state["phases"][phase_id]["checkpointResults"] = {
                    "X": "Manual"
                }
        snow._write_lifecycle_state(context, state)
        changed = resume(
            {"preflight", "plugin-prerequisites", "entra-registration"}
        )
        assert title in changed
        assert "✅" in changed
        again = resume(
            {"preflight", "plugin-prerequisites", "entra-registration"}
        )
        assert title in again
        assert "✅" in again


def test_record_commands_never_carry_a_checklist_block() -> None:
    result = {
        "status": "recorded",
        "ordinaryReply": {"text": "Saved."},
    }
    wrapped = snow._with_agent_rules(
        result, "record-identity-direct", SimpleNamespace(
            provider=None, agent_slug=None, stage="servicenow"
        )
    )
    assert wrapped["chatMessage"].startswith("Saved.")
    assert "SET UP SERVICENOW" not in wrapped["chatMessage"]
    assert "checklistBlock" not in wrapped
    assert "pendingCard" not in wrapped
    assert wrapped["endTurn"] is False
    for removed in (
        "_checklist_due",
        "_checklist_snapshot",
        "_keep_checklist_only_when_turn_final",
        "_with_state_checklist",
        "_CHECKLIST_RECORD_COMMANDS",
    ):
        assert not hasattr(snow, removed)


def test_pasted_admin_reply_is_never_followed_by_an_availability_card() -> None:
    root = snow.SOLUTION_ROOT / "src" / "skills" / "connect"
    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        for guide in ("guide-servicenow-oidc.md", "guide-entra-registration.md"):
            text = " ".join(
                (root / provider / "actions" / guide)
                .read_text(encoding="utf-8")
                .split()
            )
            assert 'never write your own "Are you available' in text
            assert "is evidence, never a reason to ask availability" in text
    entry = " ".join(
        (root / "servicenow" / "entry.md").read_text(encoding="utf-8").split()
    )
    assert "never a trigger for availability" in entry
    assert (
        "Every turn that shows a step update must include the latest "
        "`renderBlock.text` verbatim"
    ) in entry
    assert "never deduplicated" in entry
    assert "counts as shown only when the output ends the turn" not in entry
    assert "every command that records a result carries it" not in entry
    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        skill = " ".join(
            (root / provider / "SKILL.md").read_text(encoding="utf-8").split()
        )
        assert "never deduplicated" in skill
    runner = " ".join(
        (root / "shared" / "lifecycle-runner.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "counts as shown only when the output ends the turn" not in runner
    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        preflight = " ".join(
            (root / provider / "actions" / "admin-preflight.md")
            .read_text(encoding="utf-8")
            .split()
        )
        assert "never repeats the instance question" in preflight

def test_progress_bar_carriers_match_main_and_have_no_dedupe_parameters() -> None:
    import inspect

    for name in ("_resume_render_block", "_checkpoint_render_block"):
        assert "show_checklist" not in inspect.signature(
            getattr(snow, name)
        ).parameters
    assert "dedupe_checklist" not in inspect.signature(
        snow.resume_handoff
    ).parameters
    assert "show_checklist" not in inspect.signature(
        snow._business_group_transport
    ).parameters


def test_record_preflight_output_does_not_repeat_the_saved_instance_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    state = snow._load_lifecycle_state(_context())
    snow._admin_setup(state)["preflight"]["discovery"] = {
        "instanceInputRequired": True,
        "instanceQuestion": {
            "header": "Which ServiceNow instance should Employee Self-Service HR use?",
            "question": "Enter its public HTTPS URL, not credentials.",
            "allowFreeformInput": True,
        },
        "manualInstanceQuestion": {"header": "x", "question": "y"},
        "instanceChoices": {"Yes": "https://dev123.service-now.com"},
        "instanceFollowUps": [],
    }
    snow._write_lifecycle_state(_context(), state)

    recorded = snow.record_preflight_instance(
        _context(), instance_url="https://dev123.service-now.com"
    )
    wrapped = snow._with_agent_rules(
        recorded, "record-preflight", SimpleNamespace(provider=None, agent_slug=None)
    )

    assert recorded["instanceName"] == "dev123"
    assert recorded["discovery"]["instanceInputRequired"] is False
    assert "instanceQuestion" not in recorded["discovery"]
    assert "Which ServiceNow instance" not in wrapped.get("chatMessage", "")
    assert "pendingCard" not in wrapped


@pytest.mark.parametrize(
    "provider", ["servicenow-da-hrsd", "servicenow-da-itsm"]
)
def test_claim_confirmation_skips_the_ask_when_entra_claim_is_recorded(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    context = {"agent": {"workspace_slug": "agent-one"}}
    recorded = {
        "adminSetup": {
            "phaseHandoffs": {
                "entra-registration": {
                    "status": "completed",
                    "evidence": {"selectedClaimName": "payrollid"},
                }
            }
        }
    }
    monkeypatch.setattr(snow, "load_context", lambda **_: context)
    monkeypatch.setattr(snow, "_load_lifecycle_state", lambda _ctx: recorded)
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(
            ["--provider", provider, "--agent-slug", "agent-one",
             "claim-confirmation-handoff"]
        ) == 0
        skipped = json.loads(capsys.readouterr().out)
        # A maker-stated changed claim still gets the custom-claim handoff.
        assert snow.main(
            ["--provider", provider, "--agent-slug", "agent-one",
             "claim-confirmation-handoff", "--custom-claim"]
        ) == 0
        custom = json.loads(capsys.readouterr().out)
        recorded["adminSetup"]["phaseHandoffs"]["entra-registration"][
            "status"
        ] = "pending"
        assert snow.main(
            ["--provider", provider, "--agent-slug", "agent-one",
             "claim-confirmation-handoff"]
        ) == 0
        not_recorded = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous

    assert skipped["status"] == "claim-already-recorded"
    assert skipped["endTurn"] is False
    assert "resume-handoff" in skipped["nextCommand"]
    assert "--agent-slug agent-one" in skipped["nextCommand"]
    assert "administrator to confirm" not in skipped["chatMessage"]
    assert custom["endTurn"] is False
    assert not_recorded["status"] == "claim-confirmation-required"
    assert not_recorded["endTurn"] is False


def test_target_options_are_accepted_after_the_subcommand() -> None:
    assert snow._hoist_global_options(
        ["resume-handoff", "--agent-slug", "ess-it", "--verified-phase", "preflight"]
    ) == [
        "--agent-slug", "ess-it", "resume-handoff",
        "--verified-phase", "preflight",
    ]
    assert snow._hoist_global_options(
        ["--provider", "servicenow-da-itsm", "resume-handoff", "--agent-slug=ess-it"]
    ) == ["--provider", "servicenow-da-itsm", "--agent-slug=ess-it", "resume-handoff"]
    args = snow.build_parser().parse_args(
        snow._hoist_global_options(
            ["resume-handoff", "--provider", "servicenow-da-itsm",
             "--agent-slug", "ess-it"]
        )
    )
    assert (args.provider, args.agent_slug, args.command) == (
        "servicenow-da-itsm", "ess-it", "resume-handoff",
    )


@pytest.mark.parametrize(
    "provider", ["servicenow-da-hrsd", "servicenow-da-itsm"]
)
def test_claim_confirmation_handoff_is_fixed_and_only_custom_claims_get_part_four(
    provider: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(["--provider", provider, "claim-confirmation-handoff", "--custom-claim"]) == 0
        full = json.loads(capsys.readouterr().out)
        assert snow.main(
            [
                "--provider",
                provider,
                "claim-confirmation-handoff",
                "--custom-claim",
                "--claim-name-given",
                "--servicenow-confirmed",
            ]
        ) == 0
        partial = json.loads(capsys.readouterr().out)
        assert snow.main(["--provider", provider, "claim-confirmation-handoff"]) == 0
        plain = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous

    assert full["chatMessage"] == (
        "We need the Entra administrator to confirm the custom claim before "
        "ServiceNow can use it to identify employees.\n\n"
        "Ask them to complete the custom-claim work in Part 4 of their "
        "instructions. Get the exact configured claim name and "
        "confirmation that the setup is complete, including the appropriate "
        "format and populated source attribute for every intended employee.\n\n"
        "Then ask your ServiceNow administrator to confirm that the supported "
        "configuration is saved, with the matching User Claim and User Field. "
        "Don't send employee identifiers or secrets.\n\n"
        "We'll keep the Client ID already supplied."
    )
    for output in (full, partial, plain):
        assert output["endTurn"] is False
        assert output["recordsNothing"] is True
        assert "pendingCard" in output
        assert "email" not in output["chatMessage"].lower()
    assert "Then ask your ServiceNow administrator" not in partial["chatMessage"]
    assert partial["chatMessage"] == snow._custom_identifier_claim_planned_reply()[
        "renderBlock"
    ]["text"]
    assert "exact configured claim name" in partial["chatMessage"]
    assert "complete the custom-claim work in their message" in partial["chatMessage"]
    assert "You don't need to resend the claim name" not in partial["chatMessage"]
    assert "Part 4" not in plain["chatMessage"]
    assert "tenant ID" not in plain["chatMessage"]


_HR = ["--provider", "servicenow-da-hrsd"]


def test_custom_claim_name_alone_is_not_recorded_until_setup_is_confirmed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(snow, "ACTIVE_PROFILE", snow.ACTIVE_PROFILE)
    _write_foundation_context(tmp_path, components=_components())
    context = _context_at(tmp_path)
    with snow.product_profile_context("hrsd"):
        state = snow._state_base(context, _components())
    state["adminSetup"]["preflight"]["instanceName"] = "dev123"
    snow._write_json_atomic(_lifecycle_path(tmp_path), state)
    snow.main([*_HR, "identity-direct-handoff", "--stage", "entra"])
    capsys.readouterr()
    _ack_identity_availability(context, stage="entra")
    snow.main([*_HR, "identity-direct-handoff", "--stage", "entra"])
    snow.main(
        [
            *_HR,
            "identity-direct-handoff",
            "--stage",
            "entra",
            "--client-id",
            APP_CLIENT_ID,
        ]
    )
    capsys.readouterr()

    args = [
        *_HR,
        "record-identity-direct",
        "--stage",
        "entra",
        "--client-id",
        APP_CLIENT_ID,
        "--claim-name",
        "employeeid",
        "--yes",
    ]
    assert snow.main(args) == 0
    pending = json.loads(capsys.readouterr().out)
    assert pending["recordsNothing"] is True
    assert pending["decision"] == "claim-confirmation-required"
    assert pending["endTurn"] is False
    assert pending["chatMessage"].startswith(
        "We have the claim name `employeeid`. Ask your Entra administrator "
        "to confirm that its setup is complete"
    )
    for banned in ("email", "Part 4", "ServiceNow administrator"):
        assert banned not in pending["chatMessage"]
    persisted = json.loads(_lifecycle_path(tmp_path).read_text("utf-8"))
    assert (
        persisted["adminSetup"]["phaseHandoffs"]["entra-registration"].get(
            "status"
        )
        != "completed"
    )

    assert snow.main([*args, "--claim-setup-confirmed"]) == 0
    recorded = json.loads(capsys.readouterr().out)
    assert recorded["candidates"] == ["employeeid"]
    assert recorded["entraAdministratorConfirmed"] is True


_TENANT_PLACEHOLDER = "22222222-2222-4222-8222-222222222222"


@pytest.mark.parametrize(
    "provider", ["servicenow-da-hrsd", "servicenow-da-itsm"]
)
def test_v2_metadata_url_gets_the_fixed_spec_reply(
    provider: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = snow.ACTIVE_PROFILE
    try:
        reported = (
            f"https://login.microsoftonline.com/{_TENANT_PLACEHOLDER}"
            "/v2.0/.well-known/openid-configuration"
        )
        assert snow.main(
            ["--provider", provider, "metadata-url-handoff", "--metadata-url", reported]
        ) == 0
        out = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous
    assert out["endTurn"] is False
    assert out["recordsNothing"] is True
    assert "pendingCard" in out
    assert "any message means they want to continue" in out["afterReply"]
    assert out["chatMessage"] == (
        "That metadata URL contains `/v2.0`, which is a known setup problem "
        "for this connection.\n\n"
        "Ask your ServiceNow administrator to review the saved URL against "
        "the supported ESS metadata URL below, coordinating compatibility "
        "with your Entra administrator before any repair:\n\n"
        f"`https://login.microsoftonline.com/{_TENANT_PLACEHOLDER}"
        "/.well-known/openid-configuration`\n\n"
        "Don't change an existing configuration serving SSO or the Microsoft "
        "Graph connector. If compatibility is unresolved, the administrators "
        "need to resolve it manually.\n\n"
        "Get their non-sensitive confirmation that the supported "
        "configuration is saved and any changed setup values. We'll recheck "
        "the affected setup before you repeat the request in this agent's "
        "Test pane."
    )


@pytest.mark.parametrize(
    "value",
    [
        "https://login.microsoftonline.com/22222222-2222-4222-8222-222222222222/.well-known/openid-configuration",
        "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration",
        "https://example.invalid/22222222-2222-4222-8222-222222222222/v2.0/.well-known/openid-configuration",
        "https://login.microsoftonline.com/22222222-2222-4222-8222-222222222222/v2.0/.well-known/openid-configuration?x=1",
        "the connection failed",
    ],
)
def test_metadata_url_diagnosis_needs_the_actual_v2_url(value: str) -> None:
    result = snow.metadata_url_handoff(value)
    assert result["decision"] == "no-v2-metadata-url"
    assert result["recordsNothing"] is True
    assert "renderBlock" not in result


def test_empty_service_areas_reply_is_hr_only_and_fixed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(
            ["--provider", "servicenow-da-hrsd", "empty-service-areas-handoff"]
        ) == 0
        dev = json.loads(capsys.readouterr().out)
        assert snow.main(
            [
                "--provider",
                "servicenow-da-hrsd",
                "empty-service-areas-handoff",
                "--realm",
                "prod",
            ]
        ) == 0
        prod = json.loads(capsys.readouterr().out)
        assert snow.main(
            ["--provider", "servicenow-da-itsm", "empty-service-areas-handoff"]
        ) == 0
        it = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous
    assert dev["endTurn"] is False and dev["recordsNothing"] is True
    assert "pendingCard" in dev
    assert dev["chatMessage"] == (
        "An empty HR service-area list can occur when the signed-in employee "
        "doesn't have the required ServiceNow HR access.\n\n"
        "Ask your ServiceNow administrator to review the access for the "
        "account used in this request through your organization's normal "
        "process. The administrator instructions identify the applicable "
        "roles: `sn_hr_core.basic`, `sn_hr_core.manager`, or "
        "`sn_hr_core.admin`.\n\n"
        "When any required access work is complete, answer the question "
        "below with their non-sensitive reply. We'll recheck the "
        "applicable setup. Then repeat the HR request in this agent's "
        "Test pane and check whether the service areas appear."
    )
    assert "any message means they want to continue" in dev["afterReply"]
    assert prod["chatMessage"].startswith("The HR service-area list is empty.")
    assert "destination agent's Test pane" in prod["chatMessage"]
    assert it["decision"] == "not-an-hr-agent"
    assert "chatMessage" not in it


def test_target_change_notice_is_fixed_for_every_change_kind() -> None:
    context = {
        "environment": {"id": "env-1", "display_name": "Contoso Dev"},
        "agent": {"id": "agent-1", "display_name": "Employee Self-Service HR"},
    }
    with snow.product_profile_context("hrsd"):
        env = snow.target_change_handoff(context, "environment", "Contoso Dev 2")
        agent = snow.target_change_handoff(context, "agent", "Other Agent")
        user = snow.target_change_handoff(context, "user")
        wrapped = snow._with_agent_rules(env, "target-change-handoff")
        with pytest.raises(snow.ServiceNowConnectError):
            snow.target_change_handoff(context, "environment")
        with pytest.raises(snow.ServiceNowConnectError):
            snow.target_change_handoff(context, "agent", "https://example.test")
    assert env["renderBlock"]["text"] == (
        "That changes the target environment. We'll check your permission for "
        "**Employee Self-Service HR in Contoso Dev 2** and which earlier setup "
        "information still applies.\n\n"
        "We won't reuse evidence from Contoso Dev without those checks."
    )
    assert agent["renderBlock"]["text"].startswith(
        "That changes the target agent. We'll check your permission for "
        "**Other Agent in Contoso Dev**"
    )
    assert user["renderBlock"]["text"].endswith(
        "We won't reuse evidence from the earlier account without those checks."
    )
    assert env["recordsNothing"] is True
    assert wrapped["endTurn"] is False
    assert "resume-handoff" in wrapped["nextCommand"]
    assert "pendingCard" not in wrapped
    assert "Do not reuse evidence from the earlier target" in wrapped["afterReply"]


def test_target_change_notice_follows_payroll_and_second_agent_wording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = {
        "environment": {
            "id": "env-1",
            "display_name": "Contoso Dev",
            "tenant_id": "22222222-2222-4222-8222-222222222222",
        },
        "agent": {"id": "agent-1", "display_name": "Employee Self-Service HR"},
    }
    with snow.product_profile_context("hrsd"):
        monkeypatch.setattr(
            snow, "_custom_identifier_active", lambda state: True
        )
        payroll = snow.target_change_handoff(
            context, "environment", "Contoso Dev 2"
        )
        monkeypatch.setattr(
            snow, "_custom_identifier_active", lambda state: False
        )
        monkeypatch.setattr(
            snow, "_second_agent_audience", lambda ctx, state: "IT"
        )
        second = snow.target_change_handoff(
            context, "environment", "Contoso Dev 2"
        )
    assert payroll["renderBlock"]["text"] == (
        "That changes the target environment. We'll verify your permission "
        "for **Employee Self-Service HR in Contoso Dev 2** and revalidate "
        "which earlier setup information applies.\n\n"
        "We won't assume the connection or test evidence from Contoso Dev "
        "applies there."
    )
    assert second["renderBlock"]["text"] == (
        "We'll use **Employee Self-Service HR in Contoso Dev 2**. We'll "
        "check your permission there and which earlier setup information "
        "still applies before continuing."
    )


_VALIDATION_CONTEXT = {
    "environment": {
        "id": "env-1",
        "display_name": "Contoso Dev",
        "tenant_id": "22222222-2222-4222-8222-222222222222",
        "ring": "dev",
    },
    "agent": {"id": "agent-1", "display_name": "Employee Self-Service HR"},
}
_VALIDATION_CLIENT_ID = "11111111-1111-4111-8111-111111111111"


def _validation_state() -> dict[str, Any]:
    return {
        "adminSetup": {
            "phaseHandoffs": {
                "entra-registration": {
                    "evidence": {"clientId": _VALIDATION_CLIENT_ID}
                }
            },
            "preflight": {"instanceName": "contoso"},
        }
    }


def _notice(
    profile: str,
    situation: str,
    scenario: str | None = None,
    context: dict[str, Any] | None = _VALIDATION_CONTEXT,
    state: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    with snow.product_profile_context(profile):
        if context is not None:
            context = {
                **context,
                "agent": {
                    "id": "agent-1",
                    "display_name": "Employee Self-Service "
                    + ("HR" if profile == "hrsd" else "IT"),
                },
            }
        with mock.patch.object(
            snow, "_load_lifecycle_state", return_value=state or {}
        ):
            return snow.validation_notice(
                context, situation, scenario, **kwargs
            )


def test_validation_notice_context_free_questions_and_exit() -> None:
    first = _notice("hrsd", "agent-chooser", context=None)
    second = _notice("itsm", "agent-chooser", "second-agent", context=None)
    payroll = _notice("hrsd", "agent-chooser", "payroll", context=None)
    exit_ = _notice("itsm", "knowledge-only-exit", context=None)
    assert first["renderBlock"]["text"] == (
        "Which Employee Self-Service HR or IT agent should we connect to "
        "ServiceNow?"
    )
    assert second["renderBlock"]["text"] == (
        "Which Employee Self-Service HR or IT agent are we adding to the "
        "ServiceNow setup?"
    )
    assert payroll["renderBlock"]["text"] == (
        "Which ESS agent should we connect to ServiceNow?"
    )
    assert "Do not show the Choose agent card" in first["afterReply"]
    assert exit_["renderBlock"]["text"] == (
        "We can connect Employee Self-Service HR or IT to ServiceNow, but we "
        "can't configure the ServiceNow Knowledge connector.\n\n"
        "Use the [ServiceNow Knowledge connector guidance]"
        f"({snow._KNOWLEDGE_GUIDANCE_LINK}) for that setup."
    )
    for result in (first, second, payroll, exit_):
        assert result["recordsNothing"] is True
        wrapped = snow._with_agent_rules(result, "validation-notice")
        if result is exit_:
            assert wrapped["endTurn"] is True
            assert "pendingCard" not in wrapped
        else:
            assert wrapped["endTurn"] is False
            assert "pendingCard" in wrapped
    assert "no setup starts" in exit_["afterReply"]


def test_validation_notice_instance_question_is_first_agent_only() -> None:
    result = _notice("itsm", "instance-question", "first-agent")
    assert result["renderBlock"]["text"] == (
        "Which ServiceNow instance should Employee Self-Service IT use? Enter "
        "its public HTTPS URL, not credentials."
    )
    assert "Never ask for or accept credentials" in result["afterReply"]
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("itsm", "instance-question", "second-agent")


@pytest.mark.parametrize(
    ("scenario", "saved"),
    [
        ("first-agent", "saved-configuration confirmation"),
        ("second-agent", "saved-configuration confirmation for HR"),
    ],
)
def test_validation_notice_sso_conflict_wording(
    scenario: str, saved: str
) -> None:
    result = _notice("hrsd", "sso-conflict", scenario)
    assert result["renderBlock"]["text"] == (
        "Send the reported conflict to your Entra and ServiceNow "
        "administrators. Ask them to agree on a supported setup using the "
        "compatibility guidance in their messages.\n\n"
        "We won't change that configuration or troubleshoot the conflict. "
        "Get their non-sensitive compatibility confirmation, "
        f"{saved}, User Claim, User Field, and any changed registration or "
        "claim values.\n\n"
        "We'll recheck the affected setup before continuing. Don't include "
        "employee identifiers or secrets."
    )
    assert "Do not ask a Yes/No question" in result["afterReply"]


def test_validation_notice_payroll_conflict_and_claim_contradiction() -> None:
    conflict = _notice("hrsd", "sso-conflict", "payroll")
    assert conflict["renderBlock"]["text"].startswith(
        "Send the reported conflict to your Entra and ServiceNow "
        "administrators. They need to resolve it manually using the "
        "coexistence guidance in their messages."
    )
    assert "exact saved User Claim and User Field" in (
        conflict["renderBlock"]["text"]
    )
    for profile in ("hrsd", "itsm"):
        result = _notice(
            profile,
            "claim-contradiction",
            "payroll" if profile == "hrsd" else "first-agent",
            entra_claim="claim_a",
            servicenow_claim="claim_b",
        )
        assert result["renderBlock"]["text"].startswith(
            "The administrator replies name different claims: Entra "
            "confirmed `claim_a`, while ServiceNow reported `claim_b`."
        )
        assert result["renderBlock"]["text"].endswith(
            "The confirmed Client ID stays in place."
        )
    with pytest.raises(snow.ServiceNowConnectError):
        _notice(
            "hrsd",
            "claim-contradiction",
            "first-agent",
            entra_claim="claim_a",
            servicenow_claim="CLAIM_A",
        )
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "claim-contradiction", entra_claim="claim_a")
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("itsm", "sso-conflict", "payroll")


def test_validation_notice_blocked_finish_wording_per_scenario() -> None:
    first = _notice("hrsd", "blocked-finish", "first-agent")
    second = _notice("itsm", "blocked-finish", "second-agent")
    payroll = _notice("hrsd", "blocked-finish", "payroll")
    assert first["renderBlock"]["text"] == (
        "**Setup is paused:** we're still waiting for your ServiceNow "
        "administrator's saved-configuration confirmation, User Claim, and "
        "User Field for **Employee Self-Service HR in Contoso Dev**. The "
        "integration remains untested; setup isn't complete.\n\n"
        "Your progress is saved at that handoff. Get their "
        "non-sensitive reply when it's ready. Don't include employee "
        "identifiers or secrets."
    )
    assert second["renderBlock"]["text"].startswith(
        "**Setup is paused:** we're still waiting for your ServiceNow "
        "administrator to confirm the saved configuration, User Claim, and "
        "User Field for **Employee Self-Service IT in Contoso Dev**. IT "
        "remains untested; setup isn't complete."
    )
    assert payroll["renderBlock"]["text"] == (
        "**Setup is paused:** we're still waiting for your Entra "
        "administrator to confirm the completed custom-claim setup and exact "
        "configured claim name for **Employee Self-Service HR in Contoso "
        "Dev**. The integration remains untested; setup isn't complete.\n\n"
        "Your progress is saved at that handoff. Get their "
        "non-sensitive confirmation when it's ready, including the "
        "appropriate format and populated source attribute for every "
        "intended employee. Don't include employee identifiers or secrets."
    )
    assert "Do not claim the integration works" in first["afterReply"]
    # The spec defines no wording for the Entra stage of the S1/S2 flows.
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "blocked-finish", "first-agent", waiting_for="entra-claim")
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "blocked-finish", "payroll", waiting_for="servicenow")


def test_validation_notice_connection_situations() -> None:
    first = _notice(
        "hrsd", "connection-disconnected", "first-agent",
        connection_name="Dev connection",
    )
    second = _notice(
        "itsm", "connection-disconnected", "second-agent",
        connection_name="Dev connection",
    )
    assert first["renderBlock"]["text"].startswith(
        "**Dev connection is disconnected**, so the agent can't use it for "
        "this request.\n\nIn Copilot Studio, open **Employee Self-Service HR "
        "> Settings > Connection Settings > ServiceNow**."
    )
    assert first["renderBlock"]["text"].endswith(
        "The administrator information and portal URL will stay in place."
    )
    assert second["renderBlock"]["text"] == (
        "**Dev connection is disconnected.** This connection is also used by "
        "HR, and IT can't use it while it's disconnected.\n\n"
        "In Copilot Studio, open **Employee Self-Service IT > Settings > "
        "Connection Settings > ServiceNow**. Reconnect the shared "
        "connection, or create a separate supported connection for IT if "
        "you don't want to change the shared connection.\n\n"
        "When you're done, answer the question below."
    )
    for bad in (None, "https://example.test", _VALIDATION_CLIENT_ID):
        with pytest.raises(snow.ServiceNowConnectError):
            _notice(
                "hrsd", "connection-disconnected", "first-agent",
                connection_name=bad,
            )


def test_validation_notice_no_usable_connection_and_resource_uri() -> None:
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("itsm", "no-usable-connection", "second-agent")
    state = _validation_state()
    create = _notice("itsm", "no-usable-connection", "second-agent", state=state)
    assert create["renderBlock"]["text"] == (
        "We can't use an existing ServiceNow connection for this IT setup. "
        "Create a supported connection in Copilot Studio:\n\n"
        "1. Open **Employee Self-Service IT > Settings > Connection "
        "Settings > ServiceNow > Connect > Create new connection**.\n"
        "2. Use:\n"
        "- **Authentication type:** Microsoft Entra ID User Login\n"
        f"- **Resource URI:** `{_VALIDATION_CLIENT_ID}`\n"
        "- **Instance name:** `contoso`\n"
        "3. When you're done, answer the question below.\n\n"
        "You don't need to repeat the administrator setup solely to create "
        "this connection."
    )
    uri = _notice(
        "hrsd", "resource-uri-claim-name", "payroll", state=state,
        claim_name="claim_a",
    )
    assert uri["renderBlock"]["text"].startswith(
        "The connection's **Resource URI** is set to `claim_a`. That field "
        "needs the Entra app's **Client ID**, not the claim name."
    )
    assert f"correct it to `{_VALIDATION_CLIENT_ID}`" in (
        uri["renderBlock"]["text"]
    )
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "no-usable-connection", "first-agent")
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "resource-uri-claim-name", "first-agent",
                claim_name="claim_a")


def test_validation_notice_topic_link_retry_and_consent() -> None:
    topic_it = _notice("itsm", "topic-off", "first-agent")
    topic_pay = _notice("hrsd", "topic-off", "payroll")
    link_first = _notice("hrsd", "agent-not-linked", "first-agent")
    link_second = _notice("itsm", "agent-not-linked", "second-agent")
    link_pay = _notice("hrsd", "agent-not-linked", "payroll")
    retry = _notice("itsm", "retry-request", "second-agent")
    consent = _notice("hrsd", "missing-consent", "first-agent")
    assert topic_it["renderBlock"]["text"] == (
        "A ServiceNow IT topic needed for this request is off. We'll turn on "
        "that built-in topic and leave unrelated topics unchanged."
    )
    assert topic_pay["renderBlock"]["text"] == (
        "A required ServiceNow HRSD topic is off, so Employee Self-Service "
        "HR can't complete that request. We'll enable the affected built-in "
        "topic and leave unrelated topics unchanged."
    )
    assert link_first["renderBlock"]["text"] == (
        "**Employee Self-Service HR** isn't linked to the selected "
        "ServiceNow connection. We'll link it and keep the completed "
        "administrator setup."
    )
    assert link_second["renderBlock"]["text"] == (
        "**Employee Self-Service IT** isn't linked to the selected "
        "ServiceNow connection. We'll link this agent to it and keep the "
        "completed administrator setup."
    )
    assert link_pay["renderBlock"]["text"] == (
        "The selected ServiceNow connection isn't linked to **Employee "
        "Self-Service HR**. We'll link this agent to the selected connection."
    )
    assert retry["renderBlock"]["text"] == (
        "Try the IT request again in the Test pane, then answer the "
        "question below."
    )
    assert consent["renderBlock"]["text"].startswith(
        "The Entra setup is missing the required consent for the ServiceNow "
        "connector, which blocks this sign-in setup."
    )
    assert "never infer it from a generic failure" in consent["afterReply"]
    wrapped = snow._with_agent_rules(topic_it, "validation-notice")
    assert wrapped["endTurn"] is False and "pendingCard" not in wrapped
    assert "Do not wait for the maker" in wrapped["afterReply"]
    retry_wrapped = snow._with_agent_rules(retry, "validation-notice")
    assert retry_wrapped["endTurn"] is False
    assert retry_wrapped["pendingCard"]["canonicalAllowFreeformInput"] is True
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "missing-consent", "payroll")


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_validation_notice_multi_agent_is_the_spec_question(
    profile: str,
) -> None:
    result = _notice(profile, "multi-agent", context=None)
    assert result["renderBlock"]["text"] == (
        "This skill validates one ESS agent per run. Which should we check "
        "first\u2014**Employee Self-Service HR** or **Employee Self-Service "
        "IT**?"
    )
    assert result["recordsNothing"] is True
    wrapped = snow._with_agent_rules(result, "validation-notice")
    assert wrapped["endTurn"] is False
    assert wrapped["chatMessage"] == result["renderBlock"]["text"]
    assert "pendingCard" in wrapped
    assert "no preselected choice" in result["afterReply"]
    assert "start no run" in result["afterReply"]


def test_validation_notice_multi_agent_cli_needs_no_agent(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(
            [
                "--provider", "servicenow-da-hrsd", "validation-notice",
                "--situation", "multi-agent",
            ]
        ) == 0
        out = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous
    assert out["endTurn"] is False and out["recordsNothing"] is True
    assert "pendingCard" in out
    assert out["chatMessage"].startswith(
        "This skill validates one ESS agent per run."
    )
    assert not (tmp_path / ".local").exists()


def test_validation_notice_existing_identity_uses_its_own_command() -> None:
    state = {"existingIdentity": {"kind": "knowledge"}}
    with pytest.raises(snow.ServiceNowConnectError, match="existing-identity"):
        _notice("hrsd", "blocked-finish", state=state)
    with pytest.raises(snow.ServiceNowConnectError):
        _notice("hrsd", "not-a-situation")
    # S3 reuses the context-free texts.
    assert _notice("hrsd", "agent-chooser", "existing-identity", None)[
        "renderBlock"
    ]["text"].startswith("Which Employee Self-Service HR or IT agent")


def test_validation_notice_cli_context_free(
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(
            [
                "--provider", "servicenow-da-itsm", "validation-notice",
                "--situation", "knowledge-only-exit",
            ]
        ) == 0
        out = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous
    assert out["endTurn"] is True and out["recordsNothing"] is True
    assert out["chatMessage"].startswith(
        "We can connect Employee Self-Service HR or IT to ServiceNow"
    )


@pytest.mark.parametrize(
    ("profile", "other", "agent", "audience", "purpose"),
    [
        (
            "itsm",
            "hrsd",
            "Employee Self-Service IT",
            "IT",
            "ServiceNow IT tickets",
        ),
        ("hrsd", "itsm", "Employee Self-Service HR", "HR", "HR cases"),
    ],
)
def test_dev_opening_for_second_agent_uses_reuse_wording(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    other: str,
    agent: str,
    audience: str,
    purpose: str,
) -> None:
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    other_context, _, other_profile = _recording_setup(monkeypatch, tmp_path, other)
    with snow.product_profile_context(other_profile):
        other_state = snow._load_lifecycle_state(other_context)
        other_state["adminSetup"]["phaseHandoffs"] = {
            "entra-registration": {
                "status": "completed",
                "evidence": {"clientId": "11111111-1111-4111-8111-111111111111"},
            }
        }
        snow._write_lifecycle_state(other_context, other_state)
    context, _, selected = _recording_setup(monkeypatch, tmp_path, profile)
    context["environment"]["display_name"] = "Contoso Dev"
    with snow.product_profile_context(selected):
        assert snow._other_agent_already_connected(
            context, snow._load_lifecycle_state(context)
        )
        text = snow.resume_handoff(context, executed_actions=frozenset())[
            "renderBlock"
        ]["text"]

    assert text.startswith(
        f"We'll add **{agent}** in **Contoso Dev** so employees can create "
        f"and track their own {purpose}.\n\n"
        f"Your administrators will confirm whether {audience} can use the "
        f"existing sign-in setup. Then we'll select a connection, configure "
        f"{audience}'s portal and topics, and test an {audience} request "
        "with your account.\n\n"
    )
    assert (
        f"We're checking whether your account can configure {agent} in "
        "Contoso Dev before setup begins."
    ) in text
    assert "We'll connect" not in text


def test_dev_opening_stays_generic_without_another_connected_agent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    other_context, _, _ = _recording_setup(monkeypatch, tmp_path, "hrsd")
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(profile):
        assert not snow._other_agent_already_connected(
            context, snow._load_lifecycle_state(context)
        )
        assert "We'll connect" in snow._dev_opening_text(context, None)
    assert other_context["agent"]["id"] != context["agent"]["id"]


_SAVED_MAPPING_STATE = {
    "evidence": {
        "identityMapping": {
            "tokenClaimName": "email",
            "serviceNowUserField": "email",
        }
    }
}


@pytest.mark.parametrize(
    ("profile", "audience", "records", "record"),
    [
        ("itsm", "IT", "tickets", "ticket"),
        ("hrsd", "HR", "cases", "case"),
    ],
)
def test_test_failure_without_evidence_asks_for_the_specific_error(
    profile: str, audience: str, records: str, record: str
) -> None:
    with snow.product_profile_context(profile):
        result = snow.test_failure_handoff(_SAVED_MAPPING_STATE)
        wrapped = snow._with_agent_rules(result, "test-failure-handoff")
    assert result["recordsNothing"] is True
    assert result["decision"] == "test-failure-information-required"
    assert wrapped["endTurn"] is False
    assert wrapped["nextCommand"]
    card = wrapped["pendingCard"]["canonicalQuestion"]
    assert card["header"] == (
        "Did the Test pane show an error, an empty result, or something else?"
    )
    assert card["allowFreeformInput"] is True and not card.get("options")
    assert wrapped["chatMessage"] == (
        f"The request didn't return the expected {records}. We'll check the "
        "setup information already supplied to narrow down the problem.\n\n"
        "If more information is needed, we'll ask for the specific error or "
        "result\u2014not the whole setup history.\n\n"
        "We haven't identified the cause yet.\n\n"
        "Did the Test pane show an error, an empty result, or something "
        "else? If there was an error, send only its text without "
        f"{record} contents, employee identifiers, tokens, or other secrets."
    )
    assert audience not in wrapped["chatMessage"]
    assert "Never infer a shared identity failure" in result["afterReply"]
    assert "Yes/No" not in wrapped["chatMessage"]


def test_test_failure_never_names_the_other_agent_without_a_connection() -> None:
    for profile in ("itsm", "hrsd"):
        with snow.product_profile_context(profile):
            result = snow.test_failure_handoff(_SAVED_MAPPING_STATE)
        text = result["renderBlock"]["text"]
        assert "HR setup history" not in text
        assert "IT setup history" not in text
        assert "Knowledge" not in text


@pytest.mark.parametrize(
    ("profile", "audience", "other", "records"),
    [("itsm", "IT", "HR", "tickets"), ("hrsd", "HR", "IT", "cases")],
)
def test_test_failure_names_the_other_agent_only_when_it_is_connected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    audience: str,
    other: str,
    records: str,
) -> None:
    other_profile = "hrsd" if profile == "itsm" else "itsm"
    context, selected = _existing_identity_context(
        monkeypatch, tmp_path, profile, other_profile
    )
    with snow.product_profile_context(selected):
        state = snow._load_lifecycle_state(context)
        result = snow.test_failure_handoff(state, context=context)
    assert result["renderBlock"]["text"].startswith(
        f"{audience} didn't return the expected {records}. We'll check the "
        f"{audience} setup information already supplied to narrow down the "
        "problem.\n\n"
        "If more information is needed, we'll ask for the specific error or "
        f"result\u2014not the whole {other} setup history."
    )


@pytest.mark.parametrize(
    ("profile", "audience", "records", "record"),
    [("itsm", "IT", "tickets", "ticket"), ("hrsd", "HR", "cases", "case")],
)
def test_test_failure_existing_identity_uses_the_knowledge_variant(
    profile: str, audience: str, records: str, record: str
) -> None:
    state = {**_SAVED_MAPPING_STATE, "existingIdentity": {"kind": "knowledge"}}
    with snow.product_profile_context(profile):
        result = snow.test_failure_handoff(state)
    assert result["renderBlock"]["text"] == (
        f"{audience} didn't return the expected {records}. We'll check the "
        f"{audience} setup information already supplied to narrow down the "
        "problem.\n\n"
        "If more information is needed, we'll ask for the specific result "
        "or error\u2014not the whole setup history.\n\n"
        "We haven't identified the cause yet.\n\n"
        "Did the Test pane show an error, an empty result, or something "
        "else? If there was an error, send only its text without "
        f"{record} contents, employee identifiers, tokens, or other secrets."
    )


@pytest.mark.parametrize(
    ("profile", "records"), [("hrsd", "cases"), ("itsm", "tickets")]
)
def test_test_failure_custom_claim_uses_the_payroll_variant(
    profile: str, records: str
) -> None:
    state = {
        "evidence": {
            "identityMapping": {
                "tokenClaimName": "employee_id_claim",
                "serviceNowUserField": "employee_number",
            }
        }
    }
    with snow.product_profile_context(profile):
        unknown = snow.test_failure_handoff(state)
        mismatch = snow.test_failure_handoff(
            state, "employee_id_claim", "user_name"
        )
    text = unknown["renderBlock"]["text"]
    assert text.startswith(
        "That doesn't match the result you expected. We'll check the "
        "available setup information before asking you for anything else.\n\n"
        "We can't identify the cause from the information available yet.\n\n"
        "Did the Test pane show an error or only an empty result? "
    )
    assert "tokens, or other secrets." in text
    assert records not in text.split("\n\n")[0]
    assert mismatch["decision"] == "identity-mapping-review-required"
    assert "payroll claim value" in mismatch["renderBlock"]["text"]


def test_test_failure_mismatch_text_for_the_first_agent() -> None:
    with snow.product_profile_context("itsm"):
        mismatch = snow.test_failure_handoff(
            _SAVED_MAPPING_STATE, "employee_id", "employee_number"
        )
        same = snow.test_failure_handoff(_SAVED_MAPPING_STATE, "EMAIL", "Email")
        no_mapping = snow.test_failure_handoff(
            {"evidence": {}}, "employee_id", "employee_number"
        )
        with pytest.raises(snow.ServiceNowConnectError):
            snow.test_failure_handoff(_SAVED_MAPPING_STATE, "employee_id")
        with pytest.raises(snow.ServiceNowConnectError):
            snow.test_failure_handoff(
                _SAVED_MAPPING_STATE, "employee_id", "a secret value"
            )
    assert mismatch["decision"] == "identity-mapping-review-required"
    text = mismatch["renderBlock"]["text"]
    assert text.startswith(
        "The request didn't return the expected tickets. We'll check the "
        "setup information already supplied to narrow down the problem.\n\n"
        "The supplied identity-mapping evidence shows that the token claim "
        "and ServiceNow user field don't match, so ServiceNow can't "
        "identify the signed-in employee."
    )
    assert text.endswith(
        "We'll recheck the affected setup before you repeat the request in "
        "this agent's Test pane."
    )
    assert "ask pendingCard next" in mismatch["afterReply"]
    assert mismatch["question"]["header"] == (
        "Have your administrators confirmed a supported mapping and that "
        "the configuration is saved?"
    )
    assert [o["label"] for o in mismatch["question"]["options"]] == [
        "Yes",
        "No",
    ]
    assert mismatch["recordsNothing"] is True
    for fallback in (same, no_mapping):
        assert fallback["decision"] == "test-failure-information-required"
        assert "We haven't identified the cause yet." in fallback["renderBlock"]["text"]


def test_test_failure_command_runs_after_context_without_a_card(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    context, _, profile = _recording_setup(monkeypatch, tmp_path, "itsm")
    previous = snow.ACTIVE_PROFILE
    try:
        with snow.product_profile_context(profile):
            result = snow.test_failure_handoff(snow._load_lifecycle_state(context))
    finally:
        snow.ACTIVE_PROFILE = previous
    assert result["renderBlock"]["text"].startswith(
        "The request didn't return the expected tickets."
    )


def _existing_identity_context(monkeypatch, tmp_path, profile, other=None):
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    if other:
        other_context, _, other_profile = _recording_setup(
            monkeypatch, tmp_path, other
        )
        with snow.product_profile_context(other_profile):
            other_state = snow._load_lifecycle_state(other_context)
            other_state["adminSetup"]["phaseHandoffs"] = {
                "entra-registration": {
                    "status": "completed",
                    "evidence": {
                        "clientId": "11111111-1111-4111-8111-111111111111"
                    },
                }
            }
            snow._write_lifecycle_state(other_context, other_state)
    context, _, selected = _recording_setup(monkeypatch, tmp_path, profile)
    context["environment"]["display_name"] = "Example Dev"
    with snow.product_profile_context(selected):
        state = snow._load_lifecycle_state(context)
        state.setdefault("adminSetup", {}).setdefault("preflight", {})[
            "instanceName"
        ] = "dev123456"
        snow._write_lifecycle_state(context, state)
    return context, selected


@pytest.mark.parametrize(
    ("profile", "agent", "purpose", "article", "audience"),
    [
        (
            "itsm",
            "Employee Self-Service IT",
            "create and track their own ServiceNow IT tickets",
            "an",
            "IT",
        ),
        (
            "hrsd",
            "Employee Self-Service HR",
            "manage their own ServiceNow HR cases",
            "an",
            "HR",
        ),
    ],
)
def test_existing_identity_opening_uses_s3_text_and_records_only_a_marker(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent: str,
    purpose: str,
    article: str,
    audience: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    with snow.product_profile_context(selected):
        result = snow.existing_identity_handoff(context, "knowledge")
        wrapped = snow._with_agent_rules(result, "existing-identity-handoff")
        state = snow._load_lifecycle_state(context)
        resumed = snow.resume_handoff(context, executed_actions=frozenset())
    text = result["renderBlock"]["text"]
    assert text.startswith(f"We'll connect **{agent}** in **Example Dev** so employees can ")
    assert (
        "Your administrators will confirm whether ESS can use the existing "
        "sign-in setup alongside Knowledge. The Knowledge connection itself "
        "isn't the connection ESS needs.\n\n"
        "We won't change the shared sign-in configuration. After "
        f"administrator confirmation, we'll configure the ESS connection and "
        f"test {article} {audience} request with your account.\n\n"
        "**ServiceNow instance:** https://dev123456.service-now.com\n\n"
        "We're checking whether your account can configure this agent in "
        "Example Dev before setup begins."
    ) in text
    assert state["existingIdentity"]["kind"] == "knowledge"
    assert set(state["existingIdentity"]) == {"kind", "recordedAt"}
    assert state["openingShown"]
    assert result["recordsIdentityValues"] is False
    assert result["changesSharedConfiguration"] is False
    assert wrapped["endTurn"] is False
    assert "resume-handoff" in wrapped["nextCommand"]
    assert "pendingCard" not in wrapped
    assert "We'll connect" not in resumed["renderBlock"]["text"].split("\n\n")[0]


@pytest.mark.parametrize(
    ("kind", "phrase", "retest"),
    [
        ("sso", "alongside single sign-on", "Existing single sign-on wasn't retested."),
        (
            "graph",
            "alongside the Microsoft Graph connector",
            "The Microsoft Graph connector wasn't retested.",
        ),
    ],
)
def test_existing_identity_kinds_reuse_the_same_boundary_wording(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    kind: str,
    phrase: str,
    retest: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        result = snow.existing_identity_handoff(context, kind)
        final = snow._dev_final_message("Example Dev", kind)
    assert phrase in result["renderBlock"]["text"]
    assert "We won't change the shared sign-in configuration." in result[
        "renderBlock"
    ]["text"]
    assert final.endswith(retest)


def test_existing_identity_disclosure_after_opening_returns_only_the_notice(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        snow.resume_handoff(context, executed_actions=frozenset())
        later = snow.existing_identity_handoff(context, "knowledge")
        state = snow._load_lifecycle_state(context)
    text = later["renderBlock"]["text"]
    assert text.startswith("Your administrators will confirm whether ESS can use")
    assert "We'll connect" not in text
    assert state["existingIdentity"]["kind"] == "knowledge"


def test_existing_identity_second_agent_keeps_the_s3_opening(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(
        monkeypatch, tmp_path, "itsm", other="hrsd"
    )
    with snow.product_profile_context(selected):
        text = snow.existing_identity_handoff(context, "knowledge")["renderBlock"][
            "text"
        ]
    assert text.startswith("We'll connect **Employee Self-Service IT**")
    assert "already uses ServiceNow" not in text


def _resume_with_disclosure(context, kind):
    disclosure = snow._record_existing_disclosure(context, kind)
    result = snow.resume_handoff(context, executed_actions=frozenset())
    snow._prepend_existing_disclosure(result, disclosure)
    return result


@pytest.mark.parametrize("profile", ["itsm", "hrsd"])
def test_resume_handoff_existing_flag_leads_with_the_s3_opening_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    with snow.product_profile_context(selected):
        first = _resume_with_disclosure(context, "knowledge")
        again = _resume_with_disclosure(context, "knowledge")
        state = snow._load_lifecycle_state(context)
    text = first["renderBlock"]["text"]
    assert text.startswith("We'll connect **Employee Self-Service")
    assert text.count("Your administrators will confirm whether ESS can use") == 1
    assert "The Knowledge connection itself isn't the connection ESS needs." in text
    assert "https://dev123456.service-now.com" in text
    assert "Your administrators will confirm" not in again["renderBlock"]["text"]
    assert state["existingIdentity"]["kind"] == "knowledge"
    assert set(state["existingIdentity"]) == {"kind", "recordedAt"}


def test_resume_handoff_existing_flag_leads_with_the_notice_after_the_opening(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        snow.resume_handoff(context, executed_actions=frozenset())
        result = _resume_with_disclosure(context, "knowledge")
    text = result["renderBlock"]["text"]
    assert text.startswith("Your administrators will confirm whether ESS can use")
    assert "We'll connect" not in text
    assert result["recordsIdentityValues"] is False
    assert result["changesSharedConfiguration"] is False


def test_resume_handoff_without_existing_flag_is_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        result = _resume_with_disclosure(context, None)
        state = snow._load_lifecycle_state(context)
    assert "Your administrators will confirm" not in result["renderBlock"]["text"]
    assert "existingIdentity" not in state


def test_resume_handoff_parser_accepts_existing_kinds_only() -> None:
    parser = snow.build_parser()
    parsed = parser.parse_args(["resume-handoff", "--existing", "graph"])
    assert parsed.existing == "graph"
    assert parser.parse_args(["resume-handoff"]).existing is None
    with pytest.raises(SystemExit):
        parser.parse_args(["resume-handoff", "--existing", "oidc"])


def _second_agent_context(monkeypatch, tmp_path, profile, other, mapping=True):
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    other_context, _, other_profile = _recording_setup(monkeypatch, tmp_path, other)
    with snow.product_profile_context(other_profile):
        other_state = snow._load_lifecycle_state(other_context)
        other_state["adminSetup"]["phaseHandoffs"] = {
            "entra-registration": {
                "status": "completed",
                "evidence": {"clientId": "11111111-1111-4111-8111-111111111111"},
            }
        }
        if mapping:
            other_state.setdefault("evidence", {})["identityMapping"] = {
                "tokenClaimName": "email",
                "serviceNowUserField": "Email",
            }
        snow._write_lifecycle_state(other_context, other_state)
    context, _, selected = _recording_setup(monkeypatch, tmp_path, profile)
    context["environment"]["display_name"] = "Example Dev"
    with snow.product_profile_context(selected):
        state = snow._load_lifecycle_state(context)
        state.setdefault("adminSetup", {}).setdefault("preflight", {})[
            "instanceName"
        ] = "dev123456"
        snow._write_lifecycle_state(context, state)
    return context, selected


def _second_agent_walkthrough(context, selected, claim_name="email"):
    with snow.product_profile_context(selected):
        _ack_identity_availability(context, stage="entra")
        entra = snow.identity_direct_handoff(context, stage="entra")
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name=claim_name,
            user_field=None,
            confirmed=True,
        )
        _complete_entra_admin(context, client_id=APP_CLIENT_ID)
        _ack_identity_availability(context, stage="servicenow")
        oidc = snow.identity_direct_handoff(context, stage="servicenow")
        snow.record_identity_direct(
            context,
            stage="servicenow",
            client_id=None,
            claim_name=None,
            user_field="Email",
            confirmed=True,
        )
        _complete_servicenow_admin(context)
        guidance = snow._current_task_guidance(
            context,
            snow._load_lifecycle_state(context),
            phase_id="credential",
            role="maker",
        )
    return entra["ordinaryReply"]["text"], oidc["ordinaryReply"]["text"], guidance


@pytest.mark.parametrize(
    ("profile", "other", "agent"),
    [
        ("itsm", "hrsd", "Employee Self-Service IT"),
        ("hrsd", "itsm", "Employee Self-Service HR"),
    ],
)
def test_second_agent_reuse_handoffs_follow_the_s2_review_pattern(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    other: str,
    agent: str,
) -> None:
    audience = "IT" if profile == "itsm" else "HR"
    earlier = "HR" if profile == "itsm" else "IT"
    context, selected = _second_agent_context(monkeypatch, tmp_path, profile, other)
    entra, oidc, guidance = _second_agent_walkthrough(context, selected)
    tenant = context["environment"]["tenant_id"]

    prefix = "The HR prerequisite is confirmed. " if profile == "hrsd" else ""
    assert entra.startswith(
        f"{prefix}{earlier} is already using ServiceNow. Your administrators "
        f"still need to confirm that the shared sign-in setup can also serve "
        f"{audience}. This doesn't necessarily mean creating or changing "
        "anything.\n\n"
        "Send this message to your Microsoft Entra administrator. It "
        f"includes the earlier {earlier} values for review.\n\n"
        "When they reply, answer the questions below without secrets. "
        "They'll coordinate reuse with your ServiceNow administrator; you "
        "don't need to interpret the settings."
    )
    for expected in (
        f"Employee Self-Service {earlier} already uses "
        "**https://dev123456.service-now.com**. We're adding "
        f"**{agent}** so employees can ",
        f"**Earlier {earlier} values\u2014review before using for {audience}**",
        "- **Client ID:** `11111111-1111-4111-8111-111111111111`",
        f"- **Tenant ID:** `{tenant}`",
        "- **Claim setup:** standard email claim; no custom claim",
        f"These are the values confirmed for {earlier}, not yet confirmed for "
        f"{audience}.",
        "**Review the existing setup first**",
        "State whether the configuration was reused or newly created. If "
        "reuse is unresolved, tell us what remains to be agreed.",
        "**Setup instructions\u2014only for work you determine is needed**",
        f"Do not repeat completed steps solely to add {audience}.",
        "**Part 1: Register the app**",
    ):
        assert expected in entra
    assert "Review compatibility before setup" not in entra

    assert oidc.startswith(
        f"The Entra administrator has confirmed that {audience} can use the "
        "existing registration, including its Client ID and "
        "standard email claim.\n\n"
        "Next, send this message to your ServiceNow administrator to "
        f"confirm the saved sign-in setup and employee matching for "
        f"{audience}.\n\n"
        f"It includes the Entra values just confirmed and the earlier "
        f"{earlier} mapping for review. When they reply, answer the "
        "questions below without secrets."
    )
    for expected in (
        f"**Entra values confirmed for {audience}**",
        f"- **Client ID:** `{APP_CLIENT_ID}`",
        "- **Custom claim:** none; standard email claim confirmed",
        f"**Earlier {earlier} mapping\u2014review before using for "
        f"{audience}**",
        "- **User Claim:** `email`",
        "- **User Field:** **Email**",
        f"This mapping was confirmed for {earlier}, not yet confirmed for "
        f"{audience}.",
        "**Review the existing setup first**",
        "**don't change it**",
        "**Setup instructions\u2014only for work you determine is needed**",
        "**Configure ServiceNow**",
        "Select **Submit**.",
    ):
        assert expected in oidc
    assert ("sn_hr_core.basic" in oidc) is (profile == "hrsd")

    assert guidance.startswith(
        "Both administrators have confirmed the shared sign-in setup for "
        f"{audience}, using `email` as the User Claim and **Email** as the "
        "User Field.\n\n"
        f"Next, select a ServiceNow connection for {agent}. We'll then "
        f"configure and test the {audience} agent.\n\n"
        "In Copilot Studio:"
    )
    assert "3. Select an existing ServiceNow connection available for this agent." in guidance
    assert (
        f'The connection may still have "{earlier}" in its name; you don\'t '
        f"need to rename it or create a duplicate solely to add {audience}."
    ) in guidance
    assert "When you're done, answer the question below." in guidance
    assert "Create new connection" not in guidance


def test_second_agent_reuse_tolerates_missing_earlier_mapping(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _second_agent_context(
        monkeypatch, tmp_path, "itsm", "hrsd", mapping=False
    )
    entra, oidc, _ = _second_agent_walkthrough(context, selected)
    assert "**Earlier HR values\u2014review before using for IT**" in entra
    assert "Claim setup" not in entra
    assert "Earlier HR mapping" not in oidc
    assert "**Entra values confirmed for IT**" in oidc


@pytest.mark.parametrize(
    ("profile", "other", "lookup", "records", "earlier"),
    [
        ("itsm", "hrsd", "IT ticket lookup", "tickets", "HR"),
        ("hrsd", "itsm", "HR case lookup", "cases", "IT"),
    ],
)
def test_second_agent_final_message_names_the_agent_that_was_not_retested(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    other: str,
    lookup: str,
    records: str,
    earlier: str,
) -> None:
    context, selected = _second_agent_context(monkeypatch, tmp_path, profile, other)
    with snow.product_profile_context(selected):
        state = snow._load_lifecycle_state(context)
        audience = snow._second_agent_audience(context, state)
        final = snow._dev_final_message("Example Dev", None, audience)
        first_agent = snow._dev_final_message("Example Dev")
    assert audience == earlier
    assert final.startswith(
        "**Congratulations!**\n\n"
        f"Your ServiceNow connection worked for the {lookup} in Example "
        "Dev."
    )
    assert final.endswith(
        f"Creating {records} and sign-in for other employees haven't been "
        f"verified. {earlier} wasn't retested in this setup."
    )
    assert "retested" not in first_agent


def test_second_agent_wording_never_replaces_first_agent_or_s3_flows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    first, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        _ack_identity_availability(first, stage="entra")
        text = snow.identity_direct_handoff(first, stage="entra")["ordinaryReply"][
            "text"
        ]
        assert snow._second_agent_reuse(first, snow._load_lifecycle_state(first)) is None
    assert "already using ServiceNow" not in text
    assert "Earlier HR values" not in text

    context, selected = _second_agent_context(monkeypatch, tmp_path, "hrsd", "itsm")
    with snow.product_profile_context(selected):
        snow.existing_identity_handoff(context, "knowledge")
        state = snow._load_lifecycle_state(context)
        assert snow._second_agent_reuse(context, state) is None
        _ack_identity_availability(context, stage="entra")
        entra = snow.identity_direct_handoff(context, stage="entra")["ordinaryReply"][
            "text"
        ]
    assert "Review compatibility before setup" in entra
    assert "Earlier IT values" not in entra


@pytest.mark.parametrize("profile", ["itsm", "hrsd"])
def test_existing_identity_mode_switches_both_admin_packets_to_compatibility_review(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    with snow.product_profile_context(selected):
        _ack_identity_availability(context, stage="entra")
        before = snow.identity_direct_handoff(context, stage="entra")
        snow.existing_identity_handoff(context, "knowledge")
        entra = snow.identity_direct_handoff(context, stage="entra")
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name="employee_id",
            user_field=None,
            confirmed=True,
        )
        _ack_identity_availability(context, stage="servicenow")
        oidc = snow.identity_direct_handoff(context, stage="servicenow")
    entra_text = entra["ordinaryReply"]["text"]
    oidc_text = oidc["ordinaryReply"]["text"]
    assert before["ordinaryReply"]["text"] != entra_text
    assert "Review compatibility before setup" in entra_text
    assert "not a request to create or overwrite shared configuration" in entra_text
    assert "already uses ServiceNow Knowledge" in entra_text
    assert entra["runtimeInstructionSha256"] == before["runtimeInstructionSha256"]
    assert oidc_text.startswith(
        "The Entra administrator has confirmed the registration for ESS, "
        "including its Client ID and custom claim `employee_id`."
    )
    assert "compatibility" in oidc_text
    assert "Setup reference" in oidc_text
    assert "employee_id" in oidc_text


def test_existing_identity_marker_is_never_cleared_by_later_identity_steps(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        snow.existing_identity_handoff(context, "knowledge")
        snow.existing_identity_handoff(context, "knowledge", "waiting")
        _ack_identity_availability(context, stage="entra")
        snow.identity_direct_handoff(context, stage="entra")
        snow.resume_handoff(context, executed_actions=frozenset())
        state = snow._load_lifecycle_state(context)
    assert snow._existing_identity_kind(state) == "knowledge"


@pytest.mark.parametrize("profile", ["itsm", "hrsd"])
def test_custom_identifier_flag_switches_both_admin_packets_and_persists(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    audience = "HR" if profile == "hrsd" else "IT"
    with snow.product_profile_context(selected):
        _ack_identity_availability(context, stage="entra")
        standard = snow.identity_direct_handoff(context, stage="entra")
        assert "customIdentifier" not in snow._load_lifecycle_state(context)
        entra = snow.identity_direct_handoff(
            context, stage="entra", custom_identifier=True
        )
        state = snow._load_lifecycle_state(context)
        assert set(state["customIdentifier"]) == {"recordedAt"}
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name="payrollid",
            user_field=None,
            confirmed=True,
        )
        _ack_identity_availability(context, stage="servicenow")
        oidc = snow.identity_direct_handoff(context, stage="servicenow")
        resumed = snow._load_lifecycle_state(context)
    entra_text = entra["ordinaryReply"]["text"]
    oidc_text = oidc["ordinaryReply"]["text"]
    assert entra_text != standard["ordinaryReply"]["text"]
    assert "exact configured **custom claim name**" in entra_text
    assert "Review sign-in and employee matching" in entra_text
    assert "do not repeat completed work" in entra_text
    assert f"supports this ESS {audience} setup" in entra_text
    assert "payroll ID" in entra_text
    assert "Confirmed custom claim:** `payrollid`" in oidc_text
    assert "Review sign-in and employee matching" in oidc_text
    assert "Do not substitute `email` or `upn`" in oidc_text
    assert ("sn_hr_core.basic" in oidc_text) is (profile == "hrsd")
    assert "customIdentifier" in resumed
    assert entra["runtimeInstructionSha256"] == standard["runtimeInstructionSha256"]


def test_custom_identifier_is_not_active_for_a_custom_claim_alone(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "hrsd")
    with snow.product_profile_context(selected):
        snow.record_identity_direct(
            context,
            stage="entra",
            client_id=APP_CLIENT_ID,
            claim_name="employee_id",
            user_field=None,
            confirmed=True,
        )
        _ack_identity_availability(context, stage="servicenow")
        oidc = snow.identity_direct_handoff(context, stage="servicenow")
        state = snow._load_lifecycle_state(context)
    assert "customIdentifier" not in state
    assert "Review sign-in and employee matching" not in oidc["ordinaryReply"]["text"]


def test_existing_identity_wins_over_custom_identifier(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        snow.existing_identity_handoff(context, "knowledge")
        _ack_identity_availability(context, stage="entra")
        entra = snow.identity_direct_handoff(
            context, stage="entra", custom_identifier=True
        )
    assert "Review compatibility before setup" in entra["ordinaryReply"]["text"]


@pytest.mark.parametrize("profile", ["itsm", "hrsd"])
def test_custom_identifier_connection_step_selects_or_creates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    with snow.product_profile_context(selected):
        before = snow._current_task_guidance(
            context,
            snow._load_lifecycle_state(context),
            phase_id="credential",
            role="maker",
        )
        _ack_identity_availability(context, stage="entra")
        snow.identity_direct_handoff(context, stage="entra", custom_identifier=True)
        text = snow._current_task_guidance(
            context,
            snow._load_lifecycle_state(context),
            phase_id="credential",
            role="maker",
        )
    assert "Use a supported ESS ServiceNow connection if one is available" in text
    assert "A custom employee identifier doesn't automatically require" in text
    assert "ServiceNow Knowledge connection uses a different connector" in text
    assert "select **Create new connection**" in text
    assert "Use a supported ESS ServiceNow connection" not in before


@pytest.mark.parametrize(
    "provider", ["servicenow-da-hrsd", "servicenow-da-itsm"]
)
def test_custom_claim_planned_but_not_configured_asks_for_the_completed_work(
    provider: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(
            [
                "--provider",
                provider,
                "claim-confirmation-handoff",
                "--custom-claim",
                "--claim-name-given",
            ]
        ) == 0
        output = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous
    assert output["chatMessage"] == (
        "We have the proposed name, but the custom claim isn't confirmed as "
        "configured.\n\n"
        "Ask your Entra administrator to complete the custom-claim work in "
        "their message and return non-sensitive confirmation that the setup "
        "is complete, plus the exact configured claim name. We'll keep the "
        "Client ID while we wait. Don't include employee "
        "identifiers or secrets."
    )
    assert output["endTurn"] is False
    assert output["recordsNothing"] is True
    assert "pendingCard" in output


@pytest.mark.parametrize(
    ("profile", "audience", "records", "lookup"),
    [
        ("hrsd", "HR", "cases", "HR case lookup"),
        ("itsm", "IT", "tickets", "IT ticket lookup"),
    ],
)
def test_payroll_id_messages_follow_the_spec_wording(
    profile: str, audience: str, records: str, lookup: str
) -> None:
    with snow.product_profile_context(profile):
        untested = snow._dev_untested_message(None, True)
        clarify = snow._dev_test_clarifying_question(None, True)
        ready = snow._dev_test_ready_message(custom_identifier=True)
        final = snow._dev_final_message("Contoso Dev", None, None, True)
        standard_untested = snow._dev_untested_message(None)
        second_untested = snow._dev_untested_message(None, False, audience)
        standard_clarify = snow._dev_test_clarifying_question(None)
    assert untested.startswith(
        "**The setup steps are finished, but this integration hasn't been "
        "tested.**"
    )
    assert standard_untested.startswith(
        "**The setup steps are finished, but the integration hasn't been "
        "tested.**"
    )
    assert second_untested.startswith(
        f"**The {audience} setup steps are finished"
    )
    assert clarify == (
        "What did the request return, and was that what you expected?"
    )
    assert "your expected" in standard_clarify
    assert "or your payroll ID." in ready
    assert final.startswith(
        f"**Congratulations!**\n\nYour {lookup} worked in Contoso Dev."
    )
    assert (
        "This confirms the lookup for your tested account, agent, and "
        f"environment\u2014not {records[:-1]} creation or other employees' "
        "sign-in and payroll mapping."
    ) in final


@pytest.mark.parametrize(
    "provider", ["servicenow-da-hrsd", "servicenow-da-itsm"]
)
def test_second_agent_custom_claim_confirmation_keeps_the_existing_values(
    provider: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    previous = snow.ACTIVE_PROFILE
    try:
        assert snow.main(
            [
                "--provider",
                provider,
                "claim-confirmation-handoff",
                "--custom-claim",
                "--second-agent",
            ]
        ) == 0
        output = json.loads(capsys.readouterr().out)
    finally:
        snow.ACTIVE_PROFILE = previous
    audience = "HR" if provider.endswith("hrsd") else "IT"
    message = output["chatMessage"]
    assert f"can serve {audience}" in message
    assert "The Client ID already supplied stays in place." in message
    assert output["recordsNothing"] is True


_EXISTING_SITUATIONS_WITH_TEXT = {
    "setup-incomplete": "waiting",
    "setup-complete": None,
    "entra-incomplete": "waiting",
    "two-client-ids": "waiting",
    "servicenow-incomplete": "waiting",
    "servicenow-fields-unnamed": "waiting",
    "coexistence-conflict": "waiting",
    "replace-configuration": "waiting",
    "waiting": "waiting",
    "resumed": None,
    "resolution-missing-mapping": "waiting",
    "different-registration": "waiting",
    "custom-claim": "waiting",
    "knowledge-connector": "waiting",
    "existing-connection": None,
    "connection-disconnected": "waiting",
    "missing-consent": "waiting",
    "blocked-finish": None,
    "hr-prerequisite-self-confirmed": "waiting",
    "topic-off": None,
    "binding-missing": None,
    "retry-after-fix": "waiting",
}


@pytest.mark.parametrize("situation", sorted(_EXISTING_SITUATIONS_WITH_TEXT))
@pytest.mark.parametrize("profile", ["itsm", "hrsd"])
def test_existing_identity_recovery_messages_are_fixed_text_with_cards_when_waiting(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    situation: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    if situation == "hr-prerequisite-self-confirmed" and profile != "hrsd":
        with snow.product_profile_context(selected):
            with pytest.raises(snow.ServiceNowConnectError):
                snow.existing_identity_handoff(context, "knowledge", situation)
        return
    with snow.product_profile_context(selected):
        result = snow.existing_identity_handoff(
            context, "knowledge", situation, connection_name="Example connection"
        )
        wrapped = snow._with_agent_rules(result, "existing-identity-handoff")
    text = result["renderBlock"]["text"]
    assert text.strip()
    assert "Yes/No" not in text
    assert result["recordsIdentityValues"] is False
    assert result["changesSharedConfiguration"] is False
    for banned in ("record-", "--", "state file", ".json", "ask_user"):
        assert banned not in text
    if situation == "setup-incomplete":
        # Agent-run /setup handoff: nothing for the maker to answer.
        assert wrapped["endTurn"] is True
        assert "pendingCard" not in wrapped
    elif _EXISTING_SITUATIONS_WITH_TEXT[situation] == "waiting":
        assert wrapped["endTurn"] is False
        assert "pendingCard" in wrapped
        assert result["afterReply"]


def test_existing_identity_metadata_url_reuses_the_v2_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    url = (
        "https://login.microsoftonline.com/22222222-2222-4222-8222-222222222222"
        "/v2.0/.well-known/openid-configuration"
    )
    with snow.product_profile_context(selected):
        result = snow.existing_identity_handoff(
            context, "knowledge", "metadata-url", metadata_url=url
        )
        unrelated = snow.existing_identity_handoff(
            context, "knowledge", "metadata-url", metadata_url="not a url"
        )
        wrapped = snow._with_agent_rules(result, "existing-identity-handoff")
    assert "contains `/v2.0`" in result["renderBlock"]["text"]
    assert unrelated["decision"] == "no-v2-metadata-url"
    assert "renderBlock" not in unrelated
    assert wrapped["endTurn"] is False
    assert "pendingCard" in wrapped
    assert "any message means they want to continue" in result["afterReply"]


@pytest.mark.parametrize(
    ("profile", "agent", "audience"),
    [
        ("itsm", "Employee Self-Service IT", "IT"),
        ("hrsd", "Employee Self-Service HR", "HR"),
    ],
)
def test_existing_identity_incomplete_setup_messages_follow_spec(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    agent: str,
    audience: str,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, profile)
    with snow.product_profile_context(selected):
        topic = snow.existing_identity_handoff(context, "knowledge", "topic-off")
        binding = snow.existing_identity_handoff(
            context, "knowledge", "binding-missing"
        )
        retry = snow.existing_identity_handoff(
            context, "knowledge", "retry-after-fix"
        )
    assert topic["renderBlock"]["text"] == (
        f"A ServiceNow {audience} topic needed for this request is off. "
        "We'll turn on that built-in topic and leave unrelated topics "
        "unchanged."
    )
    assert binding["renderBlock"]["text"] == (
        f"**{agent}** isn't linked to the selected ServiceNow connection. "
        "We'll link this agent to it and keep the completed administrator "
        "setup."
    )
    assert retry["renderBlock"]["text"] == (
        f"Try the {audience} request again in the Test pane, then answer "
        "the question below."
    )
    assert "record-test" in retry["afterReply"]


@pytest.mark.parametrize(
    ("profile", "audience", "records"),
    [("itsm", "IT", "tickets"), ("hrsd", "HR", "cases")],
)
def test_existing_identity_portal_confirmation_asks_the_spec_question(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    profile: str,
    audience: str,
    records: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    context, path = _write_shared_target_state(
        tmp_path,
        profile=profile,
        agent_id=AGENT_ID,
        agent_slug="employee-self-service-hr",
        instance_name="dev123",
    )
    state = json.loads(path.read_text(encoding="utf-8"))
    state["existingIdentity"] = {"kind": "knowledge"}
    path.write_text(json.dumps(state), encoding="utf-8")
    with snow.product_profile_context(profile):
        result = snow.portal_url_confirmation(
            context, "dev123.service-now.com/sp"
        )
    assert result["question"] == (
        "Is **https://dev123.service-now.com/sp** the portal employees "
        f"should use for {audience} {records}?"
    )
    assert result["options"] == PORTAL_CONFIRMATION_OPTIONS


def test_target_change_notice_for_existing_identity_uses_the_spec_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        generic = snow.target_change_handoff(context, "environment", "Dev 2")
        snow.existing_identity_handoff(context, "knowledge")
        existing = snow.target_change_handoff(context, "environment", "Dev 2")
    assert generic["renderBlock"]["text"].endswith(
        "without those checks."
    )
    assert existing["renderBlock"]["text"].endswith(
        "We won't assume that the connection or test evidence from Example "
        "Dev applies there."
    )


def test_existing_identity_mode_changes_later_progress_wording(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        generic = snow._dev_test_ready_message()
        existing = snow._dev_test_ready_message("knowledge")
        untested = snow._dev_untested_message("knowledge")
        waiting = snow._existing_waiting_text()
    assert "the integration will remain untested" in generic
    assert "the ESS integration will remain untested" in existing
    assert untested.startswith("**The ESS setup steps are finished")
    assert waiting.startswith(
        "We're waiting for your administrators to confirm a compatible setup for"
    )


def test_existing_identity_command_requires_context_and_valid_choices(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    context, selected = _existing_identity_context(monkeypatch, tmp_path, "itsm")
    with snow.product_profile_context(selected):
        with pytest.raises(snow.ServiceNowConnectError):
            snow.existing_identity_handoff(context, "unknown")
        with pytest.raises(snow.ServiceNowConnectError):
            snow.existing_identity_handoff(context, "knowledge", "unknown")


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_admin_packets_never_ask_for_a_directory_tenant_id(
    profile: str,
) -> None:
    with snow.product_profile_context(profile):
        entra = snow._first_agent_entra_packet("dev123")
        service_now = snow._first_agent_servicenow_packet(
            instance_name="dev123",
            client_id=APP_CLIENT_ID,
            tenant_id=TENANT_ID,
            claim_name="employee_id",
        )
    for text in (entra, service_now):
        assert "Directory (tenant) ID" not in text
        assert "send back the tenant" not in text.lower()
    assert "Application (client) ID" in entra
    assert f"**Tenant ID:** `{TENANT_ID}`" in service_now


def test_typed_questions_are_input_cards_and_do_not_end_the_turn() -> None:
    link = snow._with_agent_rules(
        {"status": "agent-link-required", "question": snow._agent_link_question()},
        "agent-chooser",
    )
    manual = snow._with_agent_rules(
        {
            "status": "ready",
            "question": {
                "topic": "Instance",
                "header": "Which ServiceNow instance should the agent use?",
                "question": "Enter its public HTTPS URL, not credentials.",
                "options": [],
                "allowFreeformInput": True,
                "card": True,
            },
        },
        "instance-discovery",
    )

    for wrapped, header in (
        (link, "What is the Copilot Studio link for the agent?"),
        (manual, "Which ServiceNow instance should the agent use?"),
    ):
        assert wrapped["pendingCard"]["canonicalAllowFreeformInput"] is True
        assert wrapped["pendingCard"]["canonicalQuestion"]["header"] == header
        assert wrapped["endTurn"] is False


def test_yes_no_selection_cards_stay_selection_cards() -> None:
    yes_no = {
        "topic": "Agent choice",
        "header": "Connect the agent to ServiceNow?",
        "question": "Connect the agent to ServiceNow?",
        "options": [{"label": "Yes"}, {"label": "No"}],
        "allowFreeformInput": False,
    }

    wrapped = snow._with_agent_rules({"question": yes_no}, "agent-chooser")

    assert wrapped["pendingCard"]["canonicalQuestion"]["options"] == [
        {"label": "Yes"},
        {"label": "No"},
    ]
    assert wrapped["endTurn"] is False


def test_message_only_stop_outputs_carry_chat_message_and_end_the_turn() -> None:
    unsupported = snow._with_agent_rules(
        snow._unsupported_agent_result({"id": "x", "name": "Benefits"}),
        "agent-chooser",
    )
    open_reply = snow._with_agent_rules(
        {"status": "open", "recorded": False, "message": "Did the test run?"},
        "record-test",
    )
    untested = snow._with_agent_rules(
        {
            "kind": "maker-attestation",
            "result": "untested",
            "message": "Run the test, then tell me the result.",
        },
        "record-test",
    )

    assert unsupported["chatMessage"] == snow.UNSUPPORTED_AGENT_MESSAGE
    assert open_reply["chatMessage"] == "Did the test run?"
    assert untested["chatMessage"] == "Run the test, then tell me the result."
    for wrapped in (unsupported, open_reply, untested):
        assert wrapped["endTurn"] is True


def test_setup_handoffs_are_not_stops_and_messages_are_not_leaked() -> None:
    incomplete = snow._setup_incomplete_result({"id": "x", "name": "HR"})

    wrapped = snow._with_agent_rules(incomplete, "agent-chooser")

    assert wrapped.get("endTurn") is not True
    assert "chatMessage" not in wrapped
    plain = snow._with_agent_rules(
        {"status": "ready", "message": "internal note"}, "topics-status"
    )
    assert "chatMessage" not in plain


def test_explicit_wait_flag_overrides_the_wait_cue_guess() -> None:
    question_but_continue = {
        "renderBlock": {"kind": "progress", "text": "Checking next step?"},
        "waitsForMaker": False,
        "decision": "x",
    }
    stop_without_cue = {
        "renderBlock": {"kind": "progress", "text": "Details are ready."},
        "waitsForMaker": True,
        "decision": "x",
    }

    assert snow._with_agent_rules(question_but_continue, "resume-handoff")[
        "endTurn"
    ] is False
    assert snow._with_agent_rules(stop_without_cue, "resume-handoff")[
        "endTurn"
    ] is True


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_portal_url_question_is_a_typed_input_card(
    profile: str,
    tmp_path: Path,
) -> None:
    context = _profile_context(
        profile,
        agent_id=AGENT_ID,
        agent_slug="employee-self-service",
    )
    context["root"] = tmp_path
    with snow.product_profile_context(profile):
        question = snow._portal_url_question(context, {"adminSetup": {}})
        arguments = snow.adapt_question_to_ask_user(question)[
            "askUserArguments"
        ]
    assert question["card"] is True
    assert question["allowFreeformInput"] is True
    assert question["header"].startswith("What is the full HTTPS base URL")
    assert question["header"].endswith("?")
    field = next(iter(arguments["requestedSchema"]["properties"].values()))
    assert "oneOf" not in field
    assert field["title"] == question["header"] == arguments["message"]


_BANNED_PLAIN_CHAT_WAIT = re.compile(
    r"paste\b.{0,80}\bhere\b|reply here|reply in chat|return here|bring back"
    r"|send (?:those|that|the) .{0,40}\bhere\b|tell us|let us know",
    re.IGNORECASE | re.DOTALL,
)


@pytest.mark.parametrize("profile_key", ("hrsd", "itsm"))
def test_maker_waiting_handoffs_carry_cards_and_no_paste_here_wording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, profile_key: str
) -> None:
    scenario = tmp_path / profile_key
    scenario.mkdir()
    monkeypatch.chdir(scenario)
    context = _profile_context(
        profile_key,
        agent_id=AGENT_ID if profile_key == "hrsd" else OTHER_AGENT_ID,
        agent_slug=(
            "employee-self-service-hr"
            if profile_key == "hrsd"
            else "employee-self-service-it"
        ),
    )
    context["root"] = scenario
    with snow.product_profile_context(profile_key):
        contract = json.loads(
            (snow.SOLUTION_ROOT / snow.CONTRACT_PATH).read_text(encoding="utf-8")
        )
        (scenario / snow.CONTRACT_PATH).parent.mkdir(parents=True, exist_ok=True)
        (scenario / snow.CONTRACT_PATH).write_text(
            json.dumps(contract), encoding="utf-8"
        )
        state = snow._state_base(
            context,
            _components() if profile_key == "hrsd" else _itsm_components(),
        )
        state["attested"] = True
        state["acceptedContractRevision"] = contract["contractRevision"]
        state["adminSetup"]["preflight"]["instanceName"] = "dev123"
        state["phases"] = {
            phase["id"]: {
                "status": "done" if phase["id"] == "preflight" else "pending",
                "checkpointResults": (
                    {phase["checkpoints"][0]: "Passed"}
                    if phase["id"] == "preflight"
                    else {}
                ),
                "checkpointAcknowledgements": {},
            }
            for phase in contract["phases"]
        }
        snow._write_json_atomic(snow._lifecycle_state_path(context), state)
        outputs = []
        ack: dict[str, Any] = {}
        for _ in range(4):
            result = snow.resume_handoff(
                context, verified_phases=frozenset({"preflight"}), **ack
            )
            outputs.append(snow._with_agent_rules(result, "resume-handoff", None))
            if result.get("status") != "business-group-availability-required":
                break
            current = result["transport"]["businessGroupAvailability"][
                "currentGroup"
            ]
            group = next(
                item
                for item in snow._business_groups(contract)
                if item["id"] == current["id"]
            )
            ack = {
                "roles_available": True,
                "availability_group_id": group["id"],
                "availability_context_sha256": snow._canonical_json_hash(
                    snow._business_group_context(context, contract, group)
                ),
            }

    assert len(outputs) >= 2
    for out in outputs:
        chat = re.sub(
            r"\*\*Ready-to-send message\*\*\n(`{3,})text\n.*?\n\1",
            "",
            out["chatMessage"],
            flags=re.DOTALL,
        )
        assert not _BANNED_PLAIN_CHAT_WAIT.search(chat), chat
        if out["endTurn"]:
            assert "pendingCard" in out, chat
        if snow.has_wait_cue(chat):
            assert "pendingCard" in out and out["endTurn"] is False, chat
    final = outputs[-1]
    if profile_key == "hrsd":
        card = final["pendingCard"]["canonicalQuestion"]
        assert card["header"] == (
            "Has your ServiceNow Administrator confirmed that the instance "
            "supports the HR scenarios?"
        )
        assert [item["label"] for item in card["options"]] == ["Yes", "No"]
        assert "Ready-to-send message" in final["chatMessage"]
        assert final["endTurn"] is False

_NO_CARD_EXISTING_SITUATIONS = frozenset(
    {"setup-incomplete", "setup-complete", "disclosure"}
)


def _maker_chat(out: dict[str, Any]) -> str:
    return re.sub(
        r"\*\*Ready-to-send message\*\*\n(`{3,})text\n.*?\n\1",
        "",
        out["chatMessage"],
        flags=re.DOTALL,
    )


def _assert_maker_waiting_card(out: dict[str, Any]) -> None:
    chat = _maker_chat(out)
    assert not _BANNED_PLAIN_CHAT_WAIT.search(chat), chat
    assert not re.search(r"come back|reply with", chat, re.I), chat
    assert out["endTurn"] is False, chat
    assert "pendingCard" in out and out["nextCommand"], chat


@pytest.mark.parametrize("profile_key", ("hrsd", "itsm"))
def test_other_maker_waiting_handoffs_carry_cards_and_no_plain_chat_wording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, profile_key: str
) -> None:
    context, selected = _existing_identity_context(
        monkeypatch, tmp_path, profile_key
    )
    with snow.product_profile_context(selected):
        outputs = [
            snow._with_agent_rules(
                snow.test_failure_handoff(_SAVED_MAPPING_STATE),
                "test-failure-handoff",
            ),
            snow._with_agent_rules(
                snow.test_failure_handoff(
                    _SAVED_MAPPING_STATE,
                    reported_claim="upn",
                    reported_user_field="user_name",
                ),
                "test-failure-handoff",
            ),
            snow._with_agent_rules(
                snow.identity_direct_handoff(
                    context,
                    stage="servicenow",
                    captured_user_field="email",
                ),
                "identity-direct-handoff",
            ),
            snow._with_agent_rules(
                snow.claim_confirmation_handoff(custom_claim=True),
                "claim-confirmation-handoff",
            ),
            snow._with_agent_rules(
                snow.claim_confirmation_handoff(
                    custom_claim=True, claim_name_given=True
                ),
                "claim-confirmation-handoff",
            ),
        ]
        for situation in snow._EXISTING_IDENTITY_SITUATIONS:
            if situation in _NO_CARD_EXISTING_SITUATIONS or (
                situation == "hr-prerequisite-self-confirmed"
                and profile_key != "hrsd"
            ):
                continue
            outputs.append(
                snow._with_agent_rules(
                    snow.existing_identity_handoff(
                        context,
                        "knowledge",
                        situation,
                        connection_name="Example connection",
                        metadata_url=(
                            "https://login.microsoftonline.com/"
                            "00000000-0000-4000-8000-000000000000/v2.0/"
                            ".well-known/openid-configuration"
                        ),
                    ),
                    "existing-identity-handoff",
                )
            )
    for out in outputs:
        if "chatMessage" not in out:
            continue
        if out.get("status") == "existing-identity-notice" and (
            "pendingCard" not in out
        ):
            # Notices that auto-continue never wait on the maker.
            chat = _maker_chat(out)
            assert not _BANNED_PLAIN_CHAT_WAIT.search(chat), chat
            continue
        _assert_maker_waiting_card(out)