# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Maker and template documents for each conflict, and custom replacement rows.

Topics are edited as topic YAML, agent instructions as Markdown, and connection
references and environment variables as a small plain YAML mapping. A custom
result is always written back onto a copy of the live row so identity, version
and parent ids never change.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Callable

import yaml

from starter_package_upgrades.contract import (
    DELETION_CONFLICT_TYPES,
    Preview,
    PreviewItem,
    UpgradeContractError,
)


class ConverterUnavailable(RuntimeError):
    """The local Copilot Studio YAML converter cannot run on this machine."""


class CustomContentError(UpgradeContractError):
    def __init__(self, message: str) -> None:
        super().__init__("invalid_custom", message)


@dataclass(frozen=True)
class Converters:
    project_topic: Callable[[dict[str, Any]], str]
    topic_from_yaml: Callable[[str, str], dict[str, Any]]
    project_agent: Callable[[dict[str, Any]], str]
    agent_from_yaml: Callable[[str, str], dict[str, Any]]


def default_converters() -> Converters:
    from starter_package_upgrades.converters import _metadata_from_yaml, _project_metadata, _convert_topic_yaml, _project_topic
    from starter_package_upgrades.object_model import ObjectModelConverterError

    def guarded(function: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any) -> Any:
            try:
                return function(*args)
            except ObjectModelConverterError as exc:
                raise ConverterUnavailable(str(exc)) from exc
        return call

    return Converters(
        project_topic=guarded(_project_topic),
        topic_from_yaml=guarded(_convert_topic_yaml),
        project_agent=guarded(
            lambda component: _project_metadata(
                {**component["metadata"], "displayName": component.get("displayName")}, "agent"
            )
        ),
        agent_from_yaml=guarded(_metadata_from_yaml),
    )


REASON_MESSAGES = {
    "converter_unavailable": (
        "Side-by-side editing needs the local Copilot Studio YAML converter. "
        "You can still keep your version or take the template."
    ),
    "projection_failed": (
        "This item couldn't be shown as text. You can still keep your version or take the template."
    ),
    "live_item_unavailable": (
        "Your current version of this item wasn't found. Refresh the upgrade preview."
    ),
    "template_unavailable": (
        "The template version of this item wasn't included in the preview. "
        "You can still keep your version or take the template."
    ),
    "custom_unsupported_kind": (
        "Custom merge isn't available for this kind of item. Keep your version or take the template."
    ),
}

_CONNECTION_FIELDS = ("connectorId", "connectionReferenceLogicalName", "displayName")
_CONNECTION_EDITABLE = ("displayName",)
_VARIABLE_FIELDS = ("displayName", "schemaName", "defaultValue", "type")
_VARIABLE_EDITABLE = ("displayName", "defaultValue")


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


def _dump_yaml(value: dict[str, Any]) -> str:
    return yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=4096)


def _plain_projection(row: dict[str, Any], fields: tuple[str, ...]) -> str:
    return _dump_yaml({field: row.get(field) for field in fields})


def _instructions_text(agent_yaml: str) -> str:
    document = yaml.safe_load(agent_yaml)
    if not isinstance(document, dict) or not isinstance(document.get("instructions"), str):
        raise ValueError("The agent YAML has no instructions text.")
    return document["instructions"]


def _project(kind: str, row: dict[str, Any], converters: Converters) -> tuple[str, str | None]:
    """Return the editor text and, for instructions, the full agent YAML it came from."""
    if kind == "topic":
        if not isinstance(row.get("dialog"), dict):
            raise ValueError("The topic has no dialog.")
        return converters.project_topic(row), None
    if kind == "instructions":
        if not isinstance(row.get("metadata"), dict):
            raise ValueError("The instructions component has no metadata.")
        agent_yaml = converters.project_agent(row)
        return _instructions_text(agent_yaml), agent_yaml
    if kind == "connectionReference":
        return _plain_projection(row, _CONNECTION_FIELDS), None
    return _plain_projection(row, _VARIABLE_FIELDS), None


def _language(kind: str) -> str | None:
    return {"instructions": "markdown", "component": None}.get(kind, "yaml")


def build_documents(
    preview: Preview,
    components: dict[str, Any],
    converters: Converters,
) -> list[dict[str, Any]]:
    """Build one document per conflict. Keys starting with '_' never leave the host."""
    live_rows = _index_rows(components)
    template_rows = _index_rows(preview.conflict_change_set)
    return [
        _document(item, live_rows, template_rows, converters)
        for item in preview.conflict_items
    ]


def _document(
    item: PreviewItem,
    live_rows: dict[tuple[str, str], dict[str, Any]],
    template_rows: dict[tuple[str, str], dict[str, Any]],
    converters: Converters,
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
        "language": _language(kind),
        "displayName": item.display_name or (live or {}).get("displayName") or item.schema_name,
        "schemaName": item.schema_name,
        "conflictType": item.conflict_type,
        "message": item.message,
        "maker": None,
        "template": None,
        "templateDeleted": template_deleted,
        "customAllowed": False,
        "reason": None,
        "_live": copy.deepcopy(live),
        "_template": copy.deepcopy(template),
        "_makerAgentYaml": None,
    }

    def refuse(reason: str) -> dict[str, Any]:
        document.update(reason=reason, reasonMessage=REASON_MESSAGES[reason], maker=None, template=None)
        return document

    if kind == "component" or item.prefix in ("skill", "fileAttachment", "knowledgeSource"):
        return refuse("custom_unsupported_kind")
    if live is None:
        return refuse("live_item_unavailable")
    if template is None and not template_deleted:
        return refuse("template_unavailable")
    try:
        document["maker"], document["_makerAgentYaml"] = _project(kind, live, converters)
        if template is not None:
            document["template"] = _project(kind, template, converters)[0]
    except ConverterUnavailable:
        return refuse("converter_unavailable")
    except (ValueError, TypeError, KeyError, yaml.YAMLError):
        return refuse("projection_failed")
    document["customAllowed"] = True
    return document


def public_document(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if not key.startswith("_")}


def _plain_mapping(text: str, fields: tuple[str, ...], editable: tuple[str, ...], live: dict[str, Any]) -> dict[str, Any]:
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CustomContentError("The merged result isn't valid YAML.") from exc
    if not isinstance(value, dict) or set(value) != set(fields):
        raise CustomContentError("The merged result must contain exactly: " + ", ".join(fields) + ".")
    for field in fields:
        if field not in editable and value[field] != live.get(field):
            raise CustomContentError(f"{field} can't be changed in a custom merge.")
    if not isinstance(value.get("displayName"), str) or not value["displayName"].strip():
        raise CustomContentError("displayName must be non-empty text.")
    return value


def build_custom_change_set(
    document: dict[str, Any],
    text: str,
    converters: Converters,
) -> dict[str, Any]:
    """Turn the maker's merged text into one update row on a copy of the live row."""
    if not document.get("customAllowed") or not isinstance(document.get("_live"), dict):
        raise CustomContentError("Custom merge isn't available for this item.")
    if not isinstance(text, str) or not text.strip():
        raise CustomContentError("The merged result is empty.")
    kind = document["kind"]
    clone = copy.deepcopy(document["_live"])
    try:
        if kind == "topic":
            clone["dialog"] = converters.topic_from_yaml(text, str(clone.get("id") or "topic"))
            return {"botComponentChanges": [{"$kind": "BotComponentUpdate", "component": clone}]}
        if kind == "instructions":
            agent = yaml.safe_load(document["_makerAgentYaml"])
            if not isinstance(agent, dict):
                raise CustomContentError("Your current instructions couldn't be read.")
            agent["instructions"] = text
            metadata = converters.agent_from_yaml(_dump_yaml(agent), "agent")
            clone["metadata"]["instructions"] = metadata["instructions"]
            return {"botComponentChanges": [{"$kind": "BotComponentUpdate", "component": clone}]}
    except ConverterUnavailable as exc:
        raise CustomContentError(REASON_MESSAGES["converter_unavailable"]) from exc
    except (ValueError, TypeError, KeyError, yaml.YAMLError) as exc:
        if isinstance(exc, CustomContentError):
            raise
        raise CustomContentError(f"The merged result couldn't be converted: {exc}") from exc
    if kind == "connectionReference":
        value = _plain_mapping(text, _CONNECTION_FIELDS, _CONNECTION_EDITABLE, clone)
        clone["displayName"] = value["displayName"]
        return {"connectionReferenceChanges": [{"$kind": "ConnectionReferenceUpdate", "connectionReference": clone}]}
    if kind == "environmentVariable":
        value = _plain_mapping(text, _VARIABLE_FIELDS, _VARIABLE_EDITABLE, clone)
        if value["defaultValue"] is not None and not isinstance(value["defaultValue"], str):
            raise CustomContentError('Quote defaultValue as text, for example defaultValue: "42".')
        clone["displayName"] = value["displayName"]
        if value["defaultValue"] is None:
            clone.pop("defaultValue", None)
        else:
            clone["defaultValue"] = value["defaultValue"]
        return {"environmentVariableChanges": [{"$kind": "EnvironmentVariableUpdate", "environmentVariable": clone}]}
    raise CustomContentError("Custom merge isn't available for this item.")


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
            if key not in {"diagnostics", "structuredCondition"}
        }
    if isinstance(value, list):
        return [_without_server_generated_fields(child) for child in value]
    return value
