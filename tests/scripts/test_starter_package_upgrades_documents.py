# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Side-by-side documents and custom merge rows for starter package upgrades."""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any

import pytest
import yaml

from starter_package_upgrades.contract import parse_preview
from starter_package_upgrades.documents import (
    ConverterUnavailable,
    CustomContentError,
    build_custom_change_set,
    build_documents,
    fingerprint,
    public_document,
)
from tests.scripts.starter_package_upgrade_samples import (
    CONNECTION_ID,
    CONNECTION_LIVE,
    INSTRUCTIONS_ID,
    INSTRUCTIONS_LIVE,
    TOPIC_ID,
    TOPIC_LIVE,
    VARIABLE_ID,
    VARIABLE_LIVE,
    conflict,
    fake_converters,
    live_components,
    preview_payload,
)


def documents(
    payload: dict[str, Any] | None = None,
    components: dict[str, Any] | None = None,
    converters: Any = None,
) -> dict[str, dict[str, Any]]:
    built = build_documents(
        parse_preview(payload or preview_payload()),
        components if components is not None else live_components(),
        converters or fake_converters(),
    )
    return {document["selectionId"]: document for document in built}


def test_documents_project_each_kind_for_its_editor_language() -> None:
    built = documents()

    assert {key: (doc["kind"], doc["language"], doc["customAllowed"]) for key, doc in built.items()} == {
        TOPIC_ID: ("topic", "yaml", True),
        INSTRUCTIONS_ID: ("instructions", "markdown", True),
        CONNECTION_ID: ("connectionReference", "yaml", True),
        VARIABLE_ID: ("environmentVariable", "yaml", True),
    }
    assert built[INSTRUCTIONS_ID]["maker"] == INSTRUCTIONS_LIVE["metadata"]["instructions"]
    assert built[INSTRUCTIONS_ID]["template"] == "#Core identity\nTemplate instructions"
    assert yaml.safe_load(built[CONNECTION_ID]["template"]) == {
        "connectorId": CONNECTION_LIVE["connectorId"],
        "connectionReferenceLogicalName": "ess_ServiceNowHRSD",
        "displayName": "ESS HR ServiceNow HRSD Connection",
    }
    assert yaml.safe_load(built[VARIABLE_ID]["maker"])["defaultValue"] == "https://hr.example.com/help"


def test_deleted_template_item_has_no_template_text_but_can_still_be_merged() -> None:
    topic = documents()[TOPIC_ID]

    assert topic["templateDeleted"] is True
    assert topic["template"] is None
    assert yaml.safe_load(topic["maker"]) == TOPIC_LIVE["dialog"]
    assert topic["customAllowed"] is True


def test_public_document_hides_host_only_fields() -> None:
    public = public_document(documents()[INSTRUCTIONS_ID])

    assert not [key for key in public if key.startswith("_")]
    assert public["maker"] == INSTRUCTIONS_LIVE["metadata"]["instructions"]


def _raises(error: Exception):
    def call(*_args: Any) -> Any:
        raise error
    return call


@pytest.mark.parametrize(
    ("payload", "components", "converters", "selection_id", "reason"),
    [
        (
            preview_payload(conflicts=[conflict("skill:ess_skill", "ess_skill")]),
            None,
            None,
            "skill:ess_skill",
            "custom_unsupported_kind",
        ),
        (
            None,
            live_components(variable={**VARIABLE_LIVE, "schemaName": "ess_Other"}),
            None,
            VARIABLE_ID,
            "live_item_unavailable",
        ),
        (
            preview_payload(conflicts=[conflict("connection:ess_Missing", "ess_Missing")]),
            live_components(connection={**CONNECTION_LIVE, "connectionReferenceLogicalName": "ess_Missing"}),
            None,
            "connection:ess_Missing",
            "template_unavailable",
        ),
        (
            None,
            None,
            replace(fake_converters(), project_agent=_raises(ConverterUnavailable("no converter"))),
            INSTRUCTIONS_ID,
            "converter_unavailable",
        ),
        (
            None,
            live_components(topic={key: value for key, value in TOPIC_LIVE.items() if key != "dialog"}),
            None,
            TOPIC_ID,
            "projection_failed",
        ),
    ],
    ids=["unsupported-kind", "no-live-row", "no-template-row", "no-converter", "unprojectable"],
)
def test_documents_refuse_custom_merge_with_a_reason(
    payload: Any, components: Any, converters: Any, selection_id: str, reason: str
) -> None:
    document = documents(payload, components, converters)[selection_id]

    assert document["customAllowed"] is False
    assert document["reason"] == reason
    assert document["reasonMessage"]
    assert document["maker"] is None and document["template"] is None


def test_custom_topic_replaces_only_the_dialog() -> None:
    merged = {"modelDescription": "Checks captured connector results and routes failures."}

    change_set = build_custom_change_set(documents()[TOPIC_ID], yaml.safe_dump(merged), fake_converters())

    component = change_set["botComponentChanges"][0]["component"]
    assert change_set["botComponentChanges"][0]["$kind"] == "BotComponentUpdate"
    assert component == {**TOPIC_LIVE, "dialog": merged}


def test_custom_instructions_keep_the_other_agent_settings() -> None:
    text = "#Core identity\nMerged instructions"

    change_set = build_custom_change_set(documents()[INSTRUCTIONS_ID], text, fake_converters())

    component = change_set["botComponentChanges"][0]["component"]
    assert component["metadata"] == {**INSTRUCTIONS_LIVE["metadata"], "instructions": text}
    assert {key: value for key, value in component.items() if key != "metadata"} == {
        key: value for key, value in INSTRUCTIONS_LIVE.items() if key != "metadata"
    }


def test_custom_connection_reference_changes_only_its_display_name() -> None:
    text = yaml.safe_dump({**{key: CONNECTION_LIVE[key] for key in (
        "connectorId", "connectionReferenceLogicalName")}, "displayName": "Merged connection"})

    change_set = build_custom_change_set(documents()[CONNECTION_ID], text, fake_converters())

    assert change_set == {
        "connectionReferenceChanges": [
            {
                "$kind": "ConnectionReferenceUpdate",
                "connectionReference": {**CONNECTION_LIVE, "displayName": "Merged connection"},
            }
        ]
    }


def variable_text(**changes: Any) -> str:
    value = {key: VARIABLE_LIVE[key] for key in ("displayName", "schemaName", "defaultValue", "type")}
    value.update(changes)
    return yaml.safe_dump(value, sort_keys=False)


def test_custom_environment_variable_sets_default_value() -> None:
    change_set = build_custom_change_set(
        documents()[VARIABLE_ID], variable_text(defaultValue="https://hr.example.com/merged"), fake_converters()
    )

    row = change_set["environmentVariableChanges"][0]
    assert row["$kind"] == "EnvironmentVariableUpdate"
    assert row["environmentVariable"] == {**VARIABLE_LIVE, "defaultValue": "https://hr.example.com/merged"}


def test_custom_environment_variable_with_null_default_removes_it() -> None:
    change_set = build_custom_change_set(documents()[VARIABLE_ID], variable_text(defaultValue=None), fake_converters())

    assert "defaultValue" not in change_set["environmentVariableChanges"][0]["environmentVariable"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (variable_text(schemaName="ess_Renamed"), "schemaName can't be changed"),
        (variable_text(type="Number"), "type can't be changed"),
        (variable_text(defaultValue=42), "Quote defaultValue as text"),
        (variable_text(displayName="  "), "displayName must be non-empty text"),
        ("displayName: only\n", "must contain exactly"),
        ("displayName: [unclosed\n", "isn't valid YAML"),
        ("   ", "The merged result is empty"),
    ],
    ids=["schema-name", "type", "non-text-default", "blank-name", "missing-fields", "bad-yaml", "empty"],
)
def test_custom_environment_variable_rejects_invalid_merges(text: str, message: str) -> None:
    with pytest.raises(CustomContentError) as raised:
        build_custom_change_set(documents()[VARIABLE_ID], text, fake_converters())

    assert raised.value.code == "invalid_custom"
    assert message in str(raised.value)


def test_custom_merge_is_refused_for_documents_without_custom_support() -> None:
    document = documents(preview_payload(conflicts=[conflict("skill:ess_skill", "ess_skill")]))["skill:ess_skill"]

    with pytest.raises(CustomContentError):
        build_custom_change_set(document, "anything", fake_converters())


def test_custom_topic_converter_failure_is_reported_as_invalid_custom() -> None:
    converters = replace(fake_converters(), topic_from_yaml=_raises(ConverterUnavailable("no converter")))

    with pytest.raises(CustomContentError) as raised:
        build_custom_change_set(documents()[TOPIC_ID], "kind: AdaptiveDialog\n", converters)

    assert "converter" in str(raised.value)


def test_fingerprint_tracks_only_the_content_a_decision_controls() -> None:
    renamed = {**VARIABLE_LIVE, "id": "ev-2", "type": "Number"}
    changed = {**VARIABLE_LIVE, "defaultValue": "https://hr.example.com/other"}

    assert fingerprint("environmentVariable", None) == "absent"
    assert fingerprint("environmentVariable", renamed) == fingerprint("environmentVariable", VARIABLE_LIVE)
    assert fingerprint("environmentVariable", changed) != fingerprint("environmentVariable", VARIABLE_LIVE)
    assert fingerprint("instructions", copy.deepcopy(INSTRUCTIONS_LIVE)) == fingerprint("instructions", INSTRUCTIONS_LIVE)
    assert fingerprint("component", TOPIC_LIVE) is None
