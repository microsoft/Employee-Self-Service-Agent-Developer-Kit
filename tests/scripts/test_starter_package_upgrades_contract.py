# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Preview parsing and apply-request construction for starter package upgrades."""

from __future__ import annotations

from typing import Any

import pytest

from starter_package_upgrades.contract import (
    Decision,
    Resolution,
    UpgradeContractError,
    build_apply_body,
    custom_content,
    parse_preview,
)
from tests.scripts.starter_package_upgrade_samples import (
    CONNECTION_ID,
    CONNECTION_LIVE,
    INSTRUCTIONS_ID,
    TOPIC_ID,
    VARIABLE_ID,
    VARIABLE_LIVE,
    conflict,
    preview_payload,
    variable_change_set,
)


def test_apply_body_sends_each_resolution_and_custom_content_only_for_use_custom() -> None:
    preview = parse_preview(preview_payload())
    custom = variable_change_set()

    body = build_apply_body(
        preview,
        {
            TOPIC_ID: Decision(Resolution.TAKE_TEMPLATE),
            INSTRUCTIONS_ID.upper(): Decision(Resolution.KEEP_MAKER),
            CONNECTION_ID: Decision(Resolution.TAKE_TEMPLATE),
            VARIABLE_ID: Decision(Resolution.USE_CUSTOM, custom),
        },
    )

    assert body == {
        "targetTitleVersion": "rev-2",
        "changeToken": "change-token-1",
        "selection": {
            "cleanMerge": {"mode": "All"},
            "conflicts": {
                "mode": "Selected",
                "items": [
                    {"selectionId": TOPIC_ID, "resolution": "TakeTemplate"},
                    {"selectionId": INSTRUCTIONS_ID, "resolution": "KeepMaker"},
                    {"selectionId": CONNECTION_ID, "resolution": "TakeTemplate"},
                    {"selectionId": VARIABLE_ID, "resolution": "UseCustom", "customChangeSet": custom},
                ],
            },
        },
    }


def test_apply_body_without_conflicts_takes_all_clean_changes() -> None:
    preview = parse_preview(preview_payload(conflicts=[]))

    body = build_apply_body(preview, {})

    assert body["selection"] == {
        "cleanMerge": {"mode": "All"},
        "conflicts": {"mode": "All", "allResolution": "KeepMaker"},
    }


@pytest.mark.parametrize("section", [None, {}, {"items": None}, {"items": {}}, []])
def test_update_cannot_take_clean_path_without_an_explicit_list(section: Any) -> None:
    with pytest.raises(UpgradeContractError, match="must list its conflicts"):
        parse_preview({**preview_payload(), "conflicts": section})


@pytest.mark.parametrize(
    ("decisions", "code"),
    [
        ({"component:ess.topic.Unknown": Decision(Resolution.KEEP_MAKER)}, "unknown_selection"),
        (
            {TOPIC_ID: Decision(Resolution.KEEP_MAKER), TOPIC_ID.upper(): Decision(Resolution.TAKE_TEMPLATE)},
            "duplicate_selection",
        ),
        ({TOPIC_ID: "KeepMaker"}, "invalid_decision"),
        ({VARIABLE_ID: Decision(Resolution.KEEP_MAKER, variable_change_set())}, "invalid_decision"),
        ({VARIABLE_ID: Decision(Resolution.USE_CUSTOM, None)}, "invalid_custom"),
        ({TOPIC_ID: Decision(Resolution.KEEP_MAKER)}, "decisions_incomplete"),
    ],
)
def test_apply_body_rejects_invalid_decisions(decisions: dict[str, Any], code: str) -> None:
    with pytest.raises(UpgradeContractError) as raised:
        build_apply_body(parse_preview(preview_payload()), decisions)

    assert raised.value.code == code


@pytest.mark.parametrize("prefix", ["skill", "fileAttachment"])
def test_custom_content_is_refused_for_skills_and_file_attachments(prefix: str) -> None:
    preview = parse_preview(preview_payload(conflicts=[conflict(f"{prefix}:ess_item", "ess_item")]))

    with pytest.raises(UpgradeContractError) as raised:
        build_apply_body(preview, {f"{prefix}:ess_item": Decision(Resolution.USE_CUSTOM, variable_change_set())})

    assert raised.value.code == "custom_unsupported"


def test_apply_body_needs_an_available_update() -> None:
    with pytest.raises(UpgradeContractError) as raised:
        build_apply_body(parse_preview(preview_payload(update=False, conflicts=[])), {})

    assert raised.value.code == "no_update"


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"updateAvailable": "yes"},
        {**preview_payload(), "changeToken": None},
        {**preview_payload(), "conflicts": {"items": [conflict("no-prefix", "ess_item")]}},
        {**preview_payload(), "conflicts": {"items": [conflict(TOPIC_ID, "a"), conflict(TOPIC_ID.upper(), "b")]}},
        {**preview_payload(), "cleanMerge": {"items": [{"selectionId": TOPIC_ID}]}},
    ],
    ids=["not-object", "no-flag", "no-token", "bad-selection-id", "repeated-id", "no-schema-name"],
)
def test_parse_preview_rejects_invalid_previews(payload: Any) -> None:
    with pytest.raises(UpgradeContractError) as raised:
        parse_preview(payload)

    assert raised.value.code == "invalid_preview"


def test_custom_content_returns_the_single_replacement_row() -> None:
    assert custom_content({**variable_change_set("x"), "botComponentChanges": []}) == (
        "environmentVariableChanges",
        {**VARIABLE_LIVE, "defaultValue": "x"},
    )


@pytest.mark.parametrize(
    "change_set",
    [
        {**variable_change_set(), "bot": {"id": "bot"}},
        {**variable_change_set(), "changeToken": "token"},
        {"environmentVariableChanges": variable_change_set()["environmentVariableChanges"] * 2},
        {**variable_change_set(), "connectionReferenceChanges": [
            {"$kind": "ConnectionReferenceUpdate", "connectionReference": CONNECTION_LIVE}
        ]},
        {"environmentVariableChanges": [{"$kind": "EnvironmentVariableCreate", "environmentVariable": VARIABLE_LIVE}]},
        {"knowledgeSourceChanges": [{"$kind": "KnowledgeSourceUpdate"}]},
    ],
    ids=["bot", "change-token", "two-rows", "two-kinds", "wrong-kind", "unknown-list"],
)
def test_custom_content_rejects_anything_but_one_update_row(change_set: dict[str, Any]) -> None:
    with pytest.raises(UpgradeContractError) as raised:
        custom_content(change_set)

    assert raised.value.code == "invalid_custom"
