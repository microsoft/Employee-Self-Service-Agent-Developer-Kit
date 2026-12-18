# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Synthetic starter package upgrade previews and fakes shared by the upgrade tests.

The shapes follow the preview and apply contract this kit implements. They are
local fakes; no test in this suite reaches a live service.
"""

from __future__ import annotations

import copy
from typing import Any

TOPIC_ID = "topic:ess.topic.HandleConnectorErrors"
INSTRUCTIONS_ID = "instructions:ess.gpt.default"
CONNECTION_ID = "connection:ess_ServiceNowHRSD"
VARIABLE_ID = "environmentVariable:ess_ServiceNowHRHelpUrl"

CONNECTION_LIVE = {
    "id": "cr-1",
    "connectorId": "/providers/Microsoft.PowerApps/apis/shared_service-now",
    "connectionReferenceLogicalName": "ess_ServiceNowHRSD",
    "displayName": "Contoso employee HR ServiceNow connection",
}
CONNECTION_TEMPLATE = {**CONNECTION_LIVE, "displayName": "ESS HR ServiceNow HRSD Connection"}
VARIABLE_LIVE = {
    "id": "ev-1",
    "schemaName": "ess_ServiceNowHRHelpUrl",
    "displayName": "ServiceNow HR help URL",
    "defaultValue": "https://hr.example.com/help",
    "type": "String",
}
VARIABLE_TEMPLATE = {**VARIABLE_LIVE, "defaultValue": "https://hr.contoso.example/employee-help"}
TOPIC_LIVE = {
    "$kind": "DialogComponent",
    "id": "topic-1",
    "schemaName": "ess.topic.HandleConnectorErrors",
    "displayName": "Handle Connector Errors",
    "dialog": {
        "$kind": "AdaptiveDialog",
        "modelDescription": "Handles errors from the ServiceNow HRSD system connector",
    },
}


def text_segment(value: str) -> dict[str, Any]:
    return {"$kind": "TextSegment", "value": value}


def expression_segment(variable: str) -> dict[str, Any]:
    return {"$kind": "ExpressionSegment", "expression": {"$kind": "ValueExpression", "variableReference": variable}}


def template_line(*segments: dict[str, Any]) -> dict[str, Any]:
    return {"$kind": "TemplateLine", "segments": list(segments), "diagnostics": []}


USER_NAME = expression_segment("System.User.DisplayName")
INSTRUCTIONS_LIVE = {
    "$kind": "GptComponent",
    "id": "gpt-1",
    "schemaName": "ess.gpt.default",
    "displayName": "Employee Self-Service",
    "metadata": {
        "instructions": template_line(text_segment("#Core identity\nMaker instructions for "), USER_NAME),
        "gptCapabilities": {"webBrowsing": False},
    },
}
INSTRUCTIONS_TEMPLATE = {
    **INSTRUCTIONS_LIVE,
    "metadata": {
        "instructions": template_line(text_segment("#Core identity\nTemplate instructions for "), USER_NAME),
        "gptCapabilities": {"webBrowsing": False},
    },
}


def conflict(selection_id: str, schema_name: str, conflict_type: str | None = "ModifiedInBoth") -> dict[str, Any]:
    return {"selectionId": selection_id, "schemaName": schema_name, "conflictType": conflict_type}


CAPABILITIES_ID = f"{INSTRUCTIONS_ID}#agentCapabilities"
TEMPLATE_CAPABILITIES = {"webBrowsing": False, "searchPeople": True}


def people_search_preview(**options: Any) -> dict[str, Any]:
    """A preview whose template also turns on people search, so the agent's capabilities differ."""
    payload = preview_payload(**options)
    for change in payload["conflicts"]["changeSet"]["botComponentChanges"]:
        if change["component"]["$kind"] == "GptComponent":
            change["component"]["metadata"]["gptCapabilities"] = dict(TEMPLATE_CAPABILITIES)
    return payload


def default_conflicts() -> list[dict[str, Any]]:
    return [
        conflict(TOPIC_ID, TOPIC_LIVE["schemaName"], "DeletedInPackage"),
        conflict(INSTRUCTIONS_ID, INSTRUCTIONS_LIVE["schemaName"]),
        conflict(CONNECTION_ID, CONNECTION_LIVE["connectionReferenceLogicalName"]),
        conflict(VARIABLE_ID, VARIABLE_LIVE["schemaName"]),
    ]


def template_change_set() -> dict[str, Any]:
    return {
        "botComponentChanges": [{"$kind": "BotComponentUpdate", "component": copy.deepcopy(INSTRUCTIONS_TEMPLATE)}],
        "connectionReferenceChanges": [
            {"$kind": "ConnectionReferenceUpdate", "connectionReference": copy.deepcopy(CONNECTION_TEMPLATE)}
        ],
        "environmentVariableChanges": [
            {"$kind": "EnvironmentVariableUpdate", "environmentVariable": copy.deepcopy(VARIABLE_TEMPLATE)}
        ],
    }


def live_components(**overrides: dict[str, Any]) -> dict[str, Any]:
    """The agent's current rows; pass topic=, instructions=, connection= or variable= to replace one."""
    rows = {
        "topic": TOPIC_LIVE,
        "instructions": INSTRUCTIONS_LIVE,
        "connection": CONNECTION_LIVE,
        "variable": VARIABLE_LIVE,
        **overrides,
    }
    return {
        "botComponentChanges": [
            {"$kind": "BotComponentUpdate", "component": copy.deepcopy(rows["topic"])},
            {"$kind": "BotComponentUpdate", "component": copy.deepcopy(rows["instructions"])},
        ],
        "connectionReferenceChanges": [
            {"$kind": "ConnectionReferenceUpdate", "connectionReference": copy.deepcopy(rows["connection"])}
        ],
        "environmentVariableChanges": [
            {"$kind": "EnvironmentVariableUpdate", "environmentVariable": copy.deepcopy(rows["variable"])}
        ],
    }


def preview_payload(
    *,
    conflicts: list[dict[str, Any]] | None = None,
    clean: list[dict[str, Any]] | None = None,
    update: bool = True,
    current: str = "rev-1",
    target: str = "rev-2",
) -> dict[str, Any]:
    return {
        "updateAvailable": update,
        "changeToken": "change-token-1" if update else None,
        "sourcePackage": {
            "packageId": "ess-hr",
            "title": {"currentVersion": current, "targetVersion": target if update else current},
            "template": {"currentVersion": "1.0.0", "targetVersion": "1.1.0" if update else "1.0.0"},
        },
        "cleanMerge": {"items": clean if clean is not None else [conflict("topic:ess.topic.New", "ess.topic.New", None)]},
        "conflicts": {
            "items": default_conflicts() if conflicts is None else conflicts,
            "changeSet": template_change_set(),
        },
        "actionRequired": {"items": []},
    }


def variable_change_set(default_value: str = "https://hr.example.com/help-v2") -> dict[str, Any]:
    return {
        "environmentVariableChanges": [
            {"$kind": "EnvironmentVariableUpdate", "environmentVariable": {**VARIABLE_LIVE, "defaultValue": default_value}}
        ]
    }
