# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Maker and template content for each conflict.

Each document carries the JSON the service holds for a conflict: a topic's dialog, the
agent's instructions template line, or a connection reference's or environment
variable's fields. The review app compares those read-only sources and can submit
maker-reviewed custom content. The host binds edits to the trusted live row,
preserving its identity, and checks the chosen content after an upgrade.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from starter_package_upgrades.contract import ComponentType, DELETION_CONFLICT_TYPES, Preview, PreviewItem, UpgradeContractError

REASON_MESSAGES = {
    "projection_failed": (
        "This item's content couldn't be read. You can still keep your version or take the template."
    ),
    "live_item_unavailable": (
        "Your current version of this item wasn't found. Refresh the upgrade preview."
    ),
    "template_unavailable": (
        "The template version of this item wasn't included in the preview. "
        "You can still keep your version or take the template."
    ),
    "comparison_unsupported_kind": (
        "A side-by-side comparison isn't available for this kind of item. "
        "You can still keep your version or take the template."
    ),
}

# Validation output and condition-builder structures the service derives again when it saves.
SERVER_GENERATED_FIELDS = frozenset({"diagnostics", "structuredCondition"})

_CONNECTION_FIELDS = ("connectorId", "connectionReferenceLogicalName", "displayName")
_VARIABLE_FIELDS = ("displayName", "schemaName", "defaultValue", "type")

# Selection-id prefixes that can be compared, and the component type each one names.
# A generic "component" prefix takes its type from the row's $kind. Any other prefix
# (skills, files, future families) stays choose-a-version only.
_PREFIX_TYPES: dict[str, ComponentType | None] = {
    "topic": ComponentType.TOPIC,
    "instructions": ComponentType.AGENT_INSTRUCTIONS,
    "component": None,
    "connection": ComponentType.CONNECTION_REFERENCE,
    "environmentVariable": ComponentType.ENVIRONMENT_VARIABLE_VALUE,
}


def _family(prefix: str) -> str:
    if prefix == "connection":
        return "connection"
    if prefix == "environmentVariable":
        return "environmentVariable"
    return "component"


def _index_rows(change_set: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """Index the content rows of a change set by family and folded logical name."""
    index: dict[tuple[str, str], dict[str, Any]] = {}
    if not isinstance(change_set, dict):
        return index
    for list_name, field, name_field, family in (
        ("botComponentChanges", "component", "schemaName", "component"),
        ("connectionReferenceChanges", "connectionReference", "connectionReferenceLogicalName", "connection"),
        ("environmentVariableChanges", "environmentVariable", "schemaName", "environmentVariable"),
    ):
        for row in change_set.get(list_name) or []:
            content = row.get(field) if isinstance(row, dict) else None
            name = content.get(name_field) if isinstance(content, dict) else None
            if isinstance(name, str) and name:
                index[(family, name.casefold())] = content
    return index


def _kind(family: str, row: dict[str, Any] | None) -> ComponentType | None:
    if family == "connection":
        return ComponentType.CONNECTION_REFERENCE
    if family == "environmentVariable":
        return ComponentType.ENVIRONMENT_VARIABLE_VALUE
    component_kind = row.get("$kind") if isinstance(row, dict) else None
    if component_kind == "DialogComponent":
        return ComponentType.TOPIC
    if component_kind == "GptComponent":
        return ComponentType.AGENT_INSTRUCTIONS
    return None


def _content(kind: ComponentType, row: dict[str, Any]) -> Any:
    """The JSON the maker compares for this kind of item."""
    if kind is ComponentType.TOPIC:
        if not isinstance(row.get("dialog"), dict):
            raise ValueError("The topic has no dialog.")
        return _without_server_generated_fields(row["dialog"])
    if kind is ComponentType.AGENT_INSTRUCTIONS:
        metadata = row.get("metadata")
        instructions = metadata.get("instructions") if isinstance(metadata, dict) else None
        if not isinstance(instructions, (str, dict)):
            raise ValueError("The agent has no instructions.")
        return _without_server_generated_fields(instructions)
    if kind is ComponentType.CONNECTION_REFERENCE:
        return {field: row.get(field) for field in _CONNECTION_FIELDS}
    if kind is ComponentType.ENVIRONMENT_VARIABLE_VALUE:
        return {field: row.get(field) for field in _VARIABLE_FIELDS}
    raise ValueError("This component type has no content projection.")


def build_documents(preview: Preview, components: dict[str, Any]) -> list[dict[str, Any]]:
    """Build one document per conflict. Keys starting with '_' never leave the host."""
    return _build(preview, _index_rows(components))


def rebuild_documents(preview: Preview, saved: Any) -> list[dict[str, Any]]:
    """Build a saved review's documents again from the maker rows captured when it opened.

    The captured rows and the saved preview don't change, so a reopened review follows
    the current comparison rules without reading the agent again.
    """
    live: dict[tuple[str, str], dict[str, Any]] = {}
    for document in saved if isinstance(saved, list) else []:
        if not isinstance(document, dict):
            continue
        selection_id, schema_name, row = document.get("selectionId"), document.get("schemaName"), document.get("_live")
        if isinstance(selection_id, str) and isinstance(schema_name, str) and isinstance(row, dict):
            live[(_family(selection_id.partition(":")[0]), schema_name.casefold())] = row
    return _build(preview, live)


def _build(preview: Preview, live_rows: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    template_rows = _index_rows(preview.conflict_change_set)
    return [_document(item, live_rows, template_rows) for item in preview.conflict_items]


def _document(
    item: PreviewItem,
    live_rows: dict[tuple[str, str], dict[str, Any]],
    template_rows: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    family = _family(item.prefix)
    key = (family, item.schema_name.casefold())
    live = live_rows.get(key)
    template_deleted = item.conflict_type in DELETION_CONFLICT_TYPES
    template = None if template_deleted else template_rows.get(key)
    kind = _kind(family, live or template) if item.prefix in _PREFIX_TYPES else None
    if _PREFIX_TYPES.get(item.prefix) not in (None, kind):
        kind = None
    if template is not None and _kind(family, template) is not kind:
        kind = None
    document: dict[str, Any] = {
        "selectionId": item.selection_id,
        "kind": kind.value if kind is not None else "component",
        "displayName": item.display_name or (live or {}).get("displayName") or item.schema_name,
        "schemaName": item.schema_name,
        "conflictType": item.conflict_type,
        "message": item.message,
        "makerContent": None,
        "templateContent": None,
        "templateDeleted": template_deleted,
        "comparable": False,
        "mergeable": False,
        "reason": None,
        "_live": copy.deepcopy(live),
        "_template": copy.deepcopy(template),
    }

    def refuse(reason: str) -> dict[str, Any]:
        document.update(
            reason=reason, reasonMessage=REASON_MESSAGES[reason], makerContent=None, templateContent=None,
        )
        return document

    if kind is None:
        return refuse("comparison_unsupported_kind")
    if live is None:
        return refuse("live_item_unavailable")
    if template is None and not template_deleted:
        return refuse("template_unavailable")
    try:
        document["makerContent"] = _content(kind, live)
        if template is not None:
            document["templateContent"] = _content(kind, template)
    except (ValueError, TypeError, KeyError):
        return refuse("projection_failed")
    document["comparable"] = True
    document["mergeable"] = not template_deleted
    return document


def custom_change_set(document: dict[str, Any], content: Any) -> dict[str, Any]:
    """Bind edited content to its previewed row; identities never come from the UI."""
    if not document.get("mergeable") or not isinstance(document.get("_live"), dict):
        raise UpgradeContractError("custom_unsupported", "Custom merging isn't available for this item. Choose a version.")
    try:
        kind = ComponentType(document.get("kind"))
    except (ValueError, TypeError) as exc:
        raise UpgradeContractError(
            "custom_unsupported", "Custom merging isn't available for this item. Choose a version.",
        ) from exc
    try:
        json.dumps(content, allow_nan=False)
    except (ValueError, TypeError, RecursionError) as exc:
        raise UpgradeContractError("invalid_custom", "Merged content must contain valid JSON values.") from exc
    if content != _without_server_generated_fields(content):
        raise UpgradeContractError("invalid_custom", "Remove server-generated diagnostics and structuredCondition fields.")
    row = copy.deepcopy(document["_live"])
    if kind is ComponentType.TOPIC:
        if not isinstance(content, dict) or content.get("$kind") != row["dialog"].get("$kind"):
            raise UpgradeContractError("invalid_custom", "The merged topic must retain its root $kind.")
        row["dialog"] = copy.deepcopy(content)
    elif kind is ComponentType.AGENT_INSTRUCTIONS:
        if not isinstance(content, str) and not (
            isinstance(content, dict) and content.get("$kind") == "TemplateLine"
            and isinstance(content.get("segments"), list)
            and all(isinstance(segment, dict) and isinstance(segment.get("$kind"), str) for segment in content["segments"])
        ):
            raise UpgradeContractError("invalid_custom", "Instructions must be text or a TemplateLine with segments.")
        row["metadata"]["instructions"] = copy.deepcopy(content)
    elif kind in (ComponentType.CONNECTION_REFERENCE, ComponentType.ENVIRONMENT_VARIABLE_VALUE):
        fields = _CONNECTION_FIELDS if kind is ComponentType.CONNECTION_REFERENCE else _VARIABLE_FIELDS
        editable = {"displayName"} if kind is ComponentType.CONNECTION_REFERENCE else {"displayName", "defaultValue"}
        if not isinstance(content, dict) or set(content) != set(fields):
            raise UpgradeContractError("invalid_custom", "Retain the fields shown in the comparison.")
        for field in set(fields) - editable:
            if content[field] != row.get(field) or type(content[field]) is not type(row.get(field)):
                raise UpgradeContractError("invalid_custom", f"The merged item cannot change {field}.")
        if not isinstance(content["displayName"], str) or isinstance(content.get("defaultValue"), (dict, list)):
            raise UpgradeContractError("invalid_custom", "Use a text displayName and a scalar defaultValue.")
        for field in editable:
            row[field] = copy.deepcopy(content[field])
    if kind in (ComponentType.TOPIC, ComponentType.AGENT_INSTRUCTIONS):
        return {"botComponentChanges": [{"$kind": "BotComponentUpdate", "component": row}]}
    if kind is ComponentType.CONNECTION_REFERENCE:
        return {"connectionReferenceChanges": [{"$kind": "ConnectionReferenceUpdate", "connectionReference": row}]}
    if kind is ComponentType.ENVIRONMENT_VARIABLE_VALUE:
        return {"environmentVariableChanges": [{"$kind": "EnvironmentVariableUpdate", "environmentVariable": row}]}
    raise UpgradeContractError("custom_unsupported", "Custom merging isn't available for this item. Choose a version.")


def public_document(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if not key.startswith("_")}


def _canonical(value: Any) -> str:
    payload = json.dumps(_without_server_generated_fields(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def fingerprint(kind: str, row: dict[str, Any] | None) -> str | None:
    """A digest of the content a decision controls, or None when it isn't checked."""
    if row is None:
        return "absent"
    if kind == ComponentType.TOPIC:
        return _canonical(row.get("dialog"))
    if kind == ComponentType.AGENT_INSTRUCTIONS:
        return _canonical((row.get("metadata") or {}).get("instructions"))
    if kind == ComponentType.CONNECTION_REFERENCE:
        return _canonical({"displayName": row.get("displayName")})
    if kind == ComponentType.ENVIRONMENT_VARIABLE_VALUE:
        return _canonical({"displayName": row.get("displayName"), "defaultValue": row.get("defaultValue")})
    return None


def live_rows(components: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return _index_rows(components)


def row_key(document: dict[str, Any]) -> tuple[str, str]:
    from starter_package_upgrades.contract import selection_prefix

    return (_family(selection_prefix(document["selectionId"])), document["schemaName"].casefold())


def _without_server_generated_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_server_generated_fields(child)
            for key, child in value.items()
            if key not in SERVER_GENERATED_FIELDS
        }
    if isinstance(value, list):
        return [_without_server_generated_fields(child) for child in value]
    return value
