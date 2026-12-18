# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Preview parsing and apply-request construction for starter package upgrades."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class ComponentType(str, Enum):
    TOPIC = "topic"
    AGENT_INSTRUCTIONS = "instructions"
    # A review part of the agent's configuration conflict: its metadata.gptCapabilities.
    AGENT_CAPABILITIES = "agentCapabilities"
    CONNECTION_REFERENCE = "connectionReference"
    ENVIRONMENT_VARIABLE_VALUE = "environmentVariable"


class Resolution(str, Enum):
    KEEP_MAKER = "KeepMaker"
    TAKE_TEMPLATE = "TakeTemplate"
    USE_CUSTOM = "UseCustom"


def maker_resolution(entry: Any) -> Resolution:
    """Validate the public decision shape, not an arbitrary API change set."""
    if not isinstance(entry, dict) or not isinstance(entry.get("selectionId"), str) or not entry["selectionId"]:
        raise UpgradeContractError("invalid_decision", "Each decision needs a selectionId.")
    if set(entry) - {"selectionId", "resolution", "mergedContent"}:
        raise UpgradeContractError("invalid_decision", "A decision contains unsupported fields.")
    try:
        resolution = Resolution(entry.get("resolution"))
    except (ValueError, TypeError) as exc:
        raise UpgradeContractError("invalid_decision", "Choose KeepMaker, TakeTemplate, or UseCustom.") from exc
    if resolution is Resolution.USE_CUSTOM:
        if not isinstance(entry.get("mergedContent"), (str, dict)):
            raise UpgradeContractError("invalid_decision", "UseCustom requires the reviewed mergedContent.")
    elif "mergedContent" in entry:
        raise UpgradeContractError("invalid_decision", "Only UseCustom can include mergedContent.")
    return resolution


DELETION_CONFLICT_TYPES = frozenset({"DeletedInPackage", "DeletesNestedContent"})

# The custom replacement may carry exactly one of these update rows and nothing else.
CUSTOM_ROW_KINDS = {
    "botComponentChanges": ("BotComponentUpdate", "component"),
    "connectionReferenceChanges": ("ConnectionReferenceUpdate", "connectionReference"),
    "environmentVariableChanges": ("EnvironmentVariableUpdate", "environmentVariable"),
}


class UpgradeContractError(ValueError):
    """A preview or decision set that cannot become a valid apply request."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PreviewItem:
    selection_id: str
    schema_name: str
    display_name: str | None = None
    category: str | None = None
    component_kind: str | None = None
    conflict_type: str | None = None
    action_type: str | None = None
    message: str | None = None

    @property
    def prefix(self) -> str:
        return selection_prefix(self.selection_id)

    def as_dict(self) -> dict[str, Any]:
        result = {
            "selectionId": self.selection_id,
            "schemaName": self.schema_name,
            "displayName": self.display_name,
            "category": self.category,
            "componentKind": self.component_kind,
            "conflictType": self.conflict_type,
            "actionType": self.action_type,
            "message": self.message,
        }
        return {key: value for key, value in result.items() if value is not None}


@dataclass(frozen=True)
class Preview:
    update_available: bool
    package_id: str | None
    current_version: str | None
    target_version: str | None
    template_current_version: str | None
    template_target_version: str | None
    change_token: str | None
    clean_items: tuple[PreviewItem, ...]
    conflict_items: tuple[PreviewItem, ...]
    action_items: tuple[PreviewItem, ...]
    conflict_change_set: dict[str, Any]

    def summary(self) -> dict[str, Any]:
        return {
            "updateAvailable": self.update_available,
            "packageId": self.package_id,
            "currentVersion": self.template_current_version,
            "targetVersion": self.template_target_version,
            "currentRevision": self.current_version,
            "targetRevision": self.target_version,
            "cleanItems": [item.as_dict() for item in self.clean_items],
            "conflicts": [item.as_dict() for item in self.conflict_items],
            "actionRequired": [item.as_dict() for item in self.action_items],
        }


@dataclass(frozen=True)
class Decision:
    resolution: Resolution
    custom_change_set: dict[str, Any] | None = None


def selection_prefix(selection_id: str) -> str:
    prefix, separator, key = selection_id.partition(":")
    if not separator or not prefix or not key:
        raise UpgradeContractError(
            "invalid_preview", f"The upgrade preview returned an unrecognized item id: {selection_id!r}."
        )
    return prefix


def _optional_string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _items(section: Any, *, label: str) -> tuple[PreviewItem, ...]:
    if section is None:
        return ()
    if not isinstance(section, dict):
        raise UpgradeContractError("invalid_preview", f"The upgrade preview {label} section is invalid.")
    raw_items = section.get("items") or []
    if not isinstance(raw_items, list):
        raise UpgradeContractError("invalid_preview", f"The upgrade preview {label} items are invalid.")
    items = []
    seen: set[str] = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise UpgradeContractError("invalid_preview", f"The upgrade preview {label} items are invalid.")
        selection_id = raw.get("selectionId")
        schema_name = raw.get("schemaName")
        if not isinstance(selection_id, str) or not isinstance(schema_name, str) or not schema_name:
            raise UpgradeContractError("invalid_preview", f"An upgrade preview {label} item has no identity.")
        selection_prefix(selection_id)
        folded = selection_id.casefold()
        if folded in seen:
            raise UpgradeContractError("invalid_preview", f"The upgrade preview repeats {selection_id!r}.")
        seen.add(folded)
        items.append(
            PreviewItem(
                selection_id=selection_id,
                schema_name=schema_name,
                display_name=_optional_string(raw.get("displayName")),
                category=_optional_string(raw.get("category")),
                component_kind=_optional_string(raw.get("componentKind")),
                conflict_type=_optional_string(raw.get("conflictType")),
                action_type=_optional_string(raw.get("actionType")),
                message=_optional_string(raw.get("message")),
            )
        )
    return tuple(items)


def parse_preview(payload: Any) -> Preview:
    if not isinstance(payload, dict) or not isinstance(payload.get("updateAvailable"), bool):
        raise UpgradeContractError("invalid_preview", "The upgrade preview returned an invalid shape.")
    source = payload.get("sourcePackage") if isinstance(payload.get("sourcePackage"), dict) else {}
    title = source.get("title") if isinstance(source.get("title"), dict) else {}
    template = source.get("template") if isinstance(source.get("template"), dict) else {}
    conflicts = payload.get("conflicts")
    if payload["updateAvailable"] and not (isinstance(conflicts, dict) and isinstance(conflicts.get("items"), list)):
        raise UpgradeContractError("invalid_preview", "The update preview must list its conflicts, even when there are none.")
    change_set = conflicts.get("changeSet") if isinstance(conflicts, dict) else None
    preview = Preview(
        update_available=payload["updateAvailable"],
        package_id=_optional_string(source.get("packageId")),
        current_version=_optional_string(title.get("currentVersion")),
        target_version=_optional_string(title.get("targetVersion")),
        template_current_version=_optional_string(template.get("currentVersion")),
        template_target_version=_optional_string(template.get("targetVersion")),
        change_token=_optional_string(payload.get("changeToken")),
        clean_items=_items(payload.get("cleanMerge"), label="clean merge"),
        conflict_items=_items(conflicts, label="conflict"),
        action_items=_items(payload.get("actionRequired"), label="action"),
        conflict_change_set=change_set if isinstance(change_set, dict) else {},
    )
    if preview.update_available and (not preview.change_token or not preview.target_version):
        raise UpgradeContractError(
            "invalid_preview", "The upgrade preview has no change token or target version."
        )
    return preview


def custom_content(change_set: Any) -> tuple[str, dict[str, Any]]:
    """Return the single replacement row's list name and content, or raise."""
    if not isinstance(change_set, dict) or change_set.get("bot") is not None or change_set.get("changeToken") is not None:
        raise UpgradeContractError("invalid_custom", "Custom content must be one replacement update.")
    rows = []
    for key, value in change_set.items():
        if value in (None, []):
            continue
        if key not in CUSTOM_ROW_KINDS or not isinstance(value, list):
            raise UpgradeContractError("invalid_custom", "Custom content must be one replacement update.")
        rows.extend((key, row) for row in value)
    if len(rows) != 1:
        raise UpgradeContractError("invalid_custom", "Custom content must be one replacement update.")
    key, row = rows[0]
    kind, field = CUSTOM_ROW_KINDS[key]
    if not isinstance(row, dict) or row.get("$kind") != kind or not isinstance(row.get(field), dict):
        raise UpgradeContractError("invalid_custom", "Custom content must be one replacement update.")
    return key, row[field]


def build_apply_body(preview: Preview, decisions: Mapping[str, Decision]) -> dict[str, Any]:
    if not preview.update_available:
        raise UpgradeContractError("no_update", "No starter package update is available.")
    by_folded = {item.selection_id.casefold(): item for item in preview.conflict_items}
    resolved: dict[str, Decision] = {}
    for selection_id, decision in decisions.items():
        item = by_folded.get(str(selection_id).casefold())
        if item is None:
            raise UpgradeContractError(
                "unknown_selection", f"{selection_id!r} is not a conflict in this preview."
            )
        if item.selection_id in resolved:
            raise UpgradeContractError("duplicate_selection", f"{selection_id!r} is decided more than once.")
        if not isinstance(decision, Decision) or not isinstance(decision.resolution, Resolution):
            raise UpgradeContractError("invalid_decision", f"{selection_id!r} has no valid resolution.")
        if decision.resolution is Resolution.USE_CUSTOM:
            if item.prefix in ("skill", "fileAttachment"):
                raise UpgradeContractError(
                    "custom_unsupported", f"{item.display_name or item.schema_name} cannot use custom content."
                )
            custom_content(decision.custom_change_set)
        elif decision.custom_change_set is not None:
            raise UpgradeContractError(
                "invalid_decision", "Only a custom resolution can carry custom content."
            )
        resolved[item.selection_id] = decision
    missing = [item.selection_id for item in preview.conflict_items if item.selection_id not in resolved]
    if missing:
        raise UpgradeContractError(
            "decisions_incomplete", "Every conflict needs a decision: " + ", ".join(missing)
        )

    if preview.conflict_items:
        conflicts: dict[str, Any] = {
            "mode": "Selected",
            "items": [
                {
                    "selectionId": item.selection_id,
                    "resolution": resolved[item.selection_id].resolution.value,
                    **(
                        {"customChangeSet": resolved[item.selection_id].custom_change_set}
                        if resolved[item.selection_id].resolution is Resolution.USE_CUSTOM
                        else {}
                    ),
                }
                for item in preview.conflict_items
            ],
        }
    else:
        conflicts = {"mode": "All", "allResolution": Resolution.KEEP_MAKER.value}
    return {
        "targetTitleVersion": preview.target_version,
        "changeToken": preview.change_token,
        "selection": {"cleanMerge": {"mode": "All"}, "conflicts": conflicts},
    }
