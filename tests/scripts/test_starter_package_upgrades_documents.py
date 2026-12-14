# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Conflict documents and custom merge rows for starter package upgrades."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from starter_package_upgrades.contract import UpgradeContractError, custom_content, parse_preview
from starter_package_upgrades.documents import build_documents, custom_change_set, fingerprint, public_document
from tests.scripts.starter_package_upgrade_samples import (
    CONNECTION_ID,
    CONNECTION_LIVE,
    INSTRUCTIONS_ID,
    INSTRUCTIONS_LIVE,
    INSTRUCTIONS_TEMPLATE,
    TOPIC_ID,
    TOPIC_LIVE,
    USER_NAME,
    VARIABLE_ID,
    VARIABLE_LIVE,
    conflict,
    live_components,
    preview_payload,
)


def documents(
    payload: dict[str, Any] | None = None, components: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    built = build_documents(
        parse_preview(payload or preview_payload()),
        components if components is not None else live_components(),
    )
    return {document["selectionId"]: document for document in built}


def without_diagnostics(line: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in line.items() if key != "diagnostics"}


def test_documents_carry_each_kinds_json() -> None:
    built = documents()

    assert {key: (doc["kind"], doc["comparable"]) for key, doc in built.items()} == {
        TOPIC_ID: ("topic", True),
        INSTRUCTIONS_ID: ("instructions", True),
        CONNECTION_ID: ("connectionReference", True),
        VARIABLE_ID: ("environmentVariable", True),
    }
    assert built[INSTRUCTIONS_ID]["makerContent"] == without_diagnostics(INSTRUCTIONS_LIVE["metadata"]["instructions"])
    assert built[INSTRUCTIONS_ID]["templateContent"] == without_diagnostics(
        INSTRUCTIONS_TEMPLATE["metadata"]["instructions"]
    )
    assert built[CONNECTION_ID]["templateContent"] == {
        "connectorId": CONNECTION_LIVE["connectorId"],
        "connectionReferenceLogicalName": "ess_ServiceNowHRSD",
        "displayName": "ESS HR ServiceNow HRSD Connection",
    }
    assert built[VARIABLE_ID]["makerContent"]["defaultValue"] == "https://hr.example.com/help"


def test_deleted_template_item_has_no_template_content_but_can_still_be_compared() -> None:
    topic = documents()[TOPIC_ID]

    assert topic["templateDeleted"] is True
    assert topic["templateContent"] is None
    assert topic["makerContent"] == TOPIC_LIVE["dialog"]
    assert topic["comparable"] is True


def test_documents_leave_out_fields_the_service_generates() -> None:
    dialog = {
        "$kind": "AdaptiveDialog",
        "diagnostics": [{"message": "stale"}],
        "condition": {"$kind": "BoolExpression", "expressionText": "=Topic.A", "structuredCondition": {"left": 1}},
    }

    topic = documents(components=live_components(topic={**TOPIC_LIVE, "dialog": dialog}))[TOPIC_ID]

    assert topic["makerContent"] == {
        "$kind": "AdaptiveDialog", "condition": {"$kind": "BoolExpression", "expressionText": "=Topic.A"},
    }


def test_public_document_hides_host_only_fields() -> None:
    public = public_document(documents()[INSTRUCTIONS_ID])

    assert not [key for key in public if key.startswith("_")]
    assert public["makerContent"]["segments"][1] == USER_NAME


@pytest.mark.parametrize(
    ("payload", "components", "selection_id", "reason"),
    [
        (preview_payload(conflicts=[conflict("skill:ess_skill", "ess_skill")]), None, "skill:ess_skill",
         "comparison_unsupported_kind"),
        (None, live_components(variable={**VARIABLE_LIVE, "schemaName": "ess_Other"}), VARIABLE_ID,
         "live_item_unavailable"),
        (
            preview_payload(conflicts=[conflict("connection:ess_Missing", "ess_Missing")]),
            live_components(connection={**CONNECTION_LIVE, "connectionReferenceLogicalName": "ess_Missing"}),
            "connection:ess_Missing",
            "template_unavailable",
        ),
        (None, live_components(topic={key: value for key, value in TOPIC_LIVE.items() if key != "dialog"}),
         TOPIC_ID, "projection_failed"),
    ],
    ids=["unsupported-kind", "no-live-row", "no-template-row", "unreadable"],
)
def test_documents_without_a_comparison_give_a_reason(
    payload: Any, components: Any, selection_id: str, reason: str
) -> None:
    document = documents(payload, components)[selection_id]

    assert document["comparable"] is False
    assert document["reason"] == reason
    assert document["reasonMessage"]
    assert document["makerContent"] is None and document["templateContent"] is None


def test_fingerprint_tracks_only_the_content_a_decision_controls() -> None:
    renamed = {**VARIABLE_LIVE, "id": "ev-2", "type": "Number"}
    changed = {**VARIABLE_LIVE, "defaultValue": "https://hr.example.com/other"}

    assert fingerprint("environmentVariable", None) == "absent"
    assert fingerprint("environmentVariable", renamed) == fingerprint("environmentVariable", VARIABLE_LIVE)
    assert fingerprint("environmentVariable", changed) != fingerprint("environmentVariable", VARIABLE_LIVE)
    assert fingerprint("instructions", copy.deepcopy(INSTRUCTIONS_LIVE)) == fingerprint("instructions", INSTRUCTIONS_LIVE)
    assert fingerprint("component", TOPIC_LIVE) is None


@pytest.mark.parametrize("selection_id", [TOPIC_ID, INSTRUCTIONS_ID, CONNECTION_ID, VARIABLE_ID])
def test_custom_content_is_bound_to_the_original_row(selection_id: str) -> None:
    payload = preview_payload()
    payload["conflicts"]["items"][0]["conflictType"] = "ModifiedInBoth"
    payload["conflicts"]["changeSet"]["botComponentChanges"].append(
        {"$kind": "BotComponentUpdate", "component": copy.deepcopy(TOPIC_LIVE)})
    document = documents(payload)[selection_id]
    edited = copy.deepcopy(document["makerContent"])
    if selection_id == TOPIC_ID:
        edited["modelDescription"] = "Merged topic"
    elif selection_id == INSTRUCTIONS_ID:
        edited["segments"][0]["value"] = "Merged instructions for "
    else:
        edited["displayName"] = "Merged display name"
    before = copy.deepcopy(document)

    replacement = custom_content(custom_change_set(document, edited))[1]

    assert replacement["id"] == document["_live"]["id"]
    assert document == before
    assert fingerprint(document["kind"], replacement) != fingerprint(document["kind"], document["_live"])
    if selection_id == INSTRUCTIONS_ID:
        assert replacement["metadata"]["gptCapabilities"] == INSTRUCTIONS_LIVE["metadata"]["gptCapabilities"]
        assert replacement["metadata"]["instructions"]["segments"][1] == USER_NAME


@pytest.mark.parametrize("field", ["schemaName", "type", "id"])
def test_custom_content_cannot_retarget_or_retype_a_variable(field: str) -> None:
    document = documents()[VARIABLE_ID]
    edited = {**document["makerContent"], field: "another-value"}
    with pytest.raises(UpgradeContractError, match="cannot change|Retain the fields"):
        custom_change_set(document, edited)


def test_deleted_or_uncomparable_items_do_not_offer_custom_merging() -> None:
    document = documents()[TOPIC_ID]
    assert document["mergeable"] is False
    with pytest.raises(UpgradeContractError, match="isn't available"):
        custom_change_set(document, document["makerContent"])


@pytest.mark.parametrize("kind", ["skill", "gptCapabilities", "component", "futureType", None])
def test_unknown_saved_document_cannot_gain_custom_editing_from_a_mergeable_flag(kind: str | None) -> None:
    document = {**documents()[VARIABLE_ID], "kind": kind, "mergeable": True}

    with pytest.raises(UpgradeContractError) as raised:
        custom_change_set(document, {**document["makerContent"], "defaultValue": "changed"})

    assert raised.value.code == "custom_unsupported"


@pytest.mark.parametrize("kind", ["GlobalVariableComponent", "KnowledgeSourceComponent", "GptCapabilitiesComponent"])
@pytest.mark.parametrize("side", ["maker", "template"])
def test_unsupported_component_rows_remain_visible_without_custom_editing(kind: str, side: str) -> None:
    payload, components = preview_payload(), live_components()
    rows = (components if side == "maker" else payload["conflicts"]["changeSet"])["botComponentChanges"]
    row = next(change["component"] for change in rows if change["component"]["schemaName"] == INSTRUCTIONS_LIVE["schemaName"])
    row["$kind"] = kind

    document = documents(payload, components)[INSTRUCTIONS_ID]

    assert document["kind"] == "component"
    assert document["reason"] == "comparison_unsupported_kind"
    assert document["mergeable"] is False
    assert document["comparable"] is False
    assert document["makerContent"] is None and document["templateContent"] is None


@pytest.mark.parametrize("prefix", ["skill", "gptCapabilities", "futureType"])
def test_unknown_selection_family_cannot_alias_a_supported_component(prefix: str) -> None:
    name = INSTRUCTIONS_LIVE["schemaName"]
    selection_id = f"{prefix}:{name}"
    document = documents(preview_payload(conflicts=[conflict(selection_id, name)]))[selection_id]

    assert document["kind"] == "component"
    assert document["reason"] == "comparison_unsupported_kind"
    assert document["mergeable"] is False


@pytest.mark.parametrize(
    ("prefix", "row", "kind"),
    [
        ("component", INSTRUCTIONS_LIVE, "instructions"),
        ("component", TOPIC_LIVE, "topic"),
        ("topic", INSTRUCTIONS_LIVE, None),
        ("instructions", TOPIC_LIVE, None),
    ],
    ids=["generic-instructions", "generic-topic", "topic-id-on-instructions", "instructions-id-on-topic"],
)
def test_component_selection_prefix_must_agree_with_the_row_type(prefix: str, row: dict, kind: str | None) -> None:
    name = row["schemaName"]
    selection_id = f"{prefix}:{name}"
    conflict_type = "DeletedInPackage" if row is TOPIC_LIVE else "ModifiedInBoth"

    document = documents(preview_payload(conflicts=[conflict(selection_id, name, conflict_type)]))[selection_id]

    if kind is None:
        assert (document["kind"], document["reason"], document["comparable"]) == (
            "component", "comparison_unsupported_kind", False)
    else:
        assert (document["kind"], document["comparable"], document["reason"]) == (kind, True, None)


@pytest.mark.parametrize("content", [
    {"$kind": "TemplateLine", "segments": [], "diagnostics": []},
    {"$kind": "TemplateLine", "segments": [{"value": "Missing segment kind"}]},
    {"$kind": "TemplateLine", "segments": [], "value": float("nan")},
])
def test_custom_content_rejects_invalid_instructions_and_service_owned_fields(content: dict) -> None:
    with pytest.raises(UpgradeContractError):
        custom_change_set(documents()[INSTRUCTIONS_ID], content)
