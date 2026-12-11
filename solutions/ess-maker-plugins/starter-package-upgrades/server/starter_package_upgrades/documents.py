# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Maker and template content for each conflict.

Each document carries the JSON the service holds for a conflict: a topic's dialog, the
agent's instructions template line, or a connection reference's or environment
variable's fields. The review app shows that JSON side by side, read only, so the maker
can choose between their version and the template. The live and template rows stay on
the host to check the result after an upgrade.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from starter_package_upgrades.contract import DELETION_CONFLICT_TYPES, Preview, PreviewItem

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


def _kind(family: str, row: dict[str, Any] | None) -> str:
    if family == "connection":
        return "connectionReference"
    if family == "environmentVariable":
        return "environmentVariable"
    component_kind = row.get("$kind") if isinstance(row, dict) else None
    if component_kind == "DialogComponent":
        return "topic"
    if component_kind == "GptComponent":
        return "instructions"
    return "component"


def _content(kind: str, row: dict[str, Any]) -> Any:
    """The JSON the maker compares for this kind of item."""
    if kind == "topic":
        if not isinstance(row.get("dialog"), dict):
            raise ValueError("The topic has no dialog.")
        return _without_server_generated_fields(row["dialog"])
    if kind == "instructions":
        metadata = row.get("metadata")
        instructions = metadata.get("instructions") if isinstance(metadata, dict) else None
        if not isinstance(instructions, (str, dict)):
            raise ValueError("The agent has no instructions.")
        return _without_server_generated_fields(instructions)
    if kind == "connectionReference":
        return {field: row.get(field) for field in _CONNECTION_FIELDS}
    return {field: row.get(field) for field in _VARIABLE_FIELDS}


def build_documents(preview: Preview, components: dict[str, Any]) -> list[dict[str, Any]]:
    """Build one document per conflict. Keys starting with '_' never leave the host."""
    live_rows = _index_rows(components)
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
    kind = _kind(family, live or template)
    document: dict[str, Any] = {
        "selectionId": item.selection_id,
        "kind": kind,
        "displayName": item.display_name or (live or {}).get("displayName") or item.schema_name,
        "schemaName": item.schema_name,
        "conflictType": item.conflict_type,
        "message": item.message,
        "makerContent": None,
        "templateContent": None,
        "templateDeleted": template_deleted,
        "comparable": False,
        "reason": None,
        "_live": copy.deepcopy(live),
        "_template": copy.deepcopy(template),
    }

    def refuse(reason: str) -> dict[str, Any]:
        document.update(
            reason=reason, reasonMessage=REASON_MESSAGES[reason], makerContent=None, templateContent=None,
        )
        return document

    if kind == "component" or item.prefix in ("skill", "fileAttachment", "knowledgeSource"):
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
    return document


def public_document(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if not key.startswith("_")}


def _canonical(value: Any) -> str:
    payload = json.dumps(_without_server_generated_fields(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def fingerprint(kind: str, row: dict[str, Any] | None) -> str | None:
    """A digest of the content a decision controls, or None when it isn't checked."""
    if row is None:
        return "absent"
    if kind == "topic":
        return _canonical(row.get("dialog"))
    if kind == "instructions":
        return _canonical((row.get("metadata") or {}).get("instructions"))
    if kind == "connectionReference":
        return _canonical({"displayName": row.get("displayName")})
    if kind == "environmentVariable":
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
