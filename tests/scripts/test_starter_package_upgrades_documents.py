# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Conflict documents and custom merge rows for starter package upgrades."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from starter_package_upgrades.contract import parse_preview
from starter_package_upgrades.documents import build_documents, fingerprint, public_document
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
