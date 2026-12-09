# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Read-only native Workday connection discovery and verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from agentbuilder import (
    ConnectivityClient,
    DEFAULT_API_VERSION,
    authenticate as authenticate_connections,
    connectivity_read_scopes,
)
from workday_connect_auth import (
    WorkdayConnectIdentityError,
    require_identity,
)


REALM_DISPLAY_NAMES = {
    "dev": "Development",
    "test": "Test",
    "prod": "Production",
}


class WorkdayConnectRuntimeError(RuntimeError):
    """Raised when runtime configuration cannot proceed safely."""

    def __init__(
        self,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.details = dict(details or {})
        self.customer_remediation = message if self.details.get("nextAction") else ""


def _required_text(
    document: Mapping[str, Any],
    key: str,
    label: str,
) -> str:
    value = str(document.get(key) or "").strip()
    if not value:
        raise WorkdayConnectRuntimeError(f"{label} is required.")
    return value


def _powershell_literal(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _connector_name(connection: Mapping[str, Any]) -> str:
    api_id = str((connection.get("properties") or {}).get("apiId") or "")
    return api_id.rstrip("/").rsplit("/", 1)[-1].casefold()


def _connected(connection: Mapping[str, Any]) -> bool:
    statuses = (connection.get("properties") or {}).get("statuses") or []
    return any(
        isinstance(status, Mapping)
        and str(status.get("status") or "").casefold() == "connected"
        for status in statuses
    )


def _select_connection(
    connections: list[dict[str, Any]],
    connector_name: str,
    *,
    explicit_id: str | None,
) -> dict[str, Any]:
    connected_matches = [
        value
        for value in connections
        if _connector_name(value) == connector_name.casefold()
        and _connected(value)
    ]
    matches = [
        value
        for value in connected_matches
        if not explicit_id
        or str(value.get("name") or "").casefold() == explicit_id.casefold()
    ]
    if len(matches) != 1:
        candidates = sorted(
            (
                {
                    "connectionId": str(value.get("name") or ""),
                    "displayName": str(
                        (value.get("properties") or {}).get("displayName")
                        or connector_name
                    ),
                }
                for value in connected_matches
            ),
            key=lambda value: (
                value["displayName"].casefold(),
                value["connectionId"].casefold(),
            ),
        )
        safe = sorted({value["displayName"] for value in candidates})
        raise WorkdayConnectRuntimeError(
            f"Expected exactly one connected {connector_name} connection; "
            f"found {len(matches)}. Connected display names: "
            f"{json.dumps(safe, sort_keys=True)}",
            details={
                "connector": connector_name,
                "candidateConnections": candidates,
            },
        )
    return matches[0]


def configured_connection_api_version(root: Path) -> str:
    config_path = root / ".local" / "config.json"
    if not config_path.exists():
        return DEFAULT_API_VERSION
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise WorkdayConnectRuntimeError(
            "The foundation configuration could not be read for connection discovery."
        ) from exc
    if not isinstance(config, Mapping):
        raise WorkdayConnectRuntimeError(
            "The foundation configuration must be an object."
        )
    version = config.get("agentBuilderApiVersion", DEFAULT_API_VERSION)
    if not isinstance(version, str) or not version.strip():
        raise WorkdayConnectRuntimeError(
            "The configured agentBuilderApiVersion must be a non-empty string."
        )
    return version


def _api_connections(context: Mapping[str, Any]) -> list[dict[str, Any]]:
    environment_id = _required_text(context, "environmentId", "Environment ID")
    tenant_id = _required_text(context, "tenantId", "Microsoft Entra tenant ID")
    ring = str(context["ring"])
    token = authenticate_connections(
        tenant_id,
        ring,
        account_hint=context["maker"],
        scopes=connectivity_read_scopes(ring),
    )
    identity = require_identity(token, preferred_username=context["maker"])
    if identity["tenantId"].casefold() != tenant_id.casefold():
        raise WorkdayConnectIdentityError(
            "Power Platform connection discovery authenticated to a different "
            "Microsoft Entra tenant from the selected Workday target."
        )
    return ConnectivityClient(
        token, ring=ring,
        api_version=context.get("agentBuilderApiVersion", DEFAULT_API_VERSION),
    ).list_connections(environment_id)


def _selected_connection_ids(
    state: Mapping[str, Any],
) -> dict[str, str]:
    phase = (state.get("phases") or {}).get("connections") or {}
    for record in reversed(phase.get("evidence") or []):
        if (
            isinstance(record, Mapping)
            and record.get("action") == "physical-connections-verified"
            and isinstance(record.get("connectionIds"), Mapping)
        ):
            values = record["connectionIds"]
            return {
                "workday": str(values.get("workday") or "").strip(),
            }
    return {"workday": ""}


def _effective_connection_id(
    connector: str,
    requested: str | None,
    recorded: str,
) -> str | None:
    requested_value = str(requested or "").strip()
    recorded_value = str(recorded or "").strip()
    if (
        requested_value
        and recorded_value
        and requested_value.casefold() != recorded_value.casefold()
    ):
        raise WorkdayConnectRuntimeError(
            f"The requested {connector} connection ID differs from the "
            "connection verified during the Connections phase."
        )
    return requested_value or recorded_value or None


def verify_native_workday_connection(
    state: Mapping[str, Any],
    *,
    api_version: str = DEFAULT_API_VERSION,
    workday_connection_id: str | None = None,
) -> dict[str, Any]:
    """Verify the native Workday connection without a Dataverse dependency."""
    try:
        scope = state.get("scope") or {}
        maker = _required_text(
            (state.get("operators") or {}).get("powerPlatformMaker") or {},
            "username", "Power Platform maker account",
        )
        context = {
            "environmentId": _required_text(scope, "environmentId", "Environment ID"),
            "tenantId": _required_text(scope, "entraTenantId", "Microsoft Entra tenant ID"),
            "ring": _required_text(scope, "ring", "Power Platform ring"),
            "maker": maker,
            "agentBuilderApiVersion": api_version,
        }
        selected_ids = _selected_connection_ids(state)
        selected_id = _effective_connection_id(
            "Workday", workday_connection_id, selected_ids["workday"],
        )
        workday = _select_connection(
            _api_connections(context), "shared_workdaysoap",
            explicit_id=selected_id,
        )
    except WorkdayConnectRuntimeError:
        raise
    except (OSError, RuntimeError, ValueError, SystemExit) as exc:
        raise WorkdayConnectRuntimeError(
            f"Power Platform connection discovery failed: {exc}"
        ) from exc
    return {
        "makerUsername": context["maker"],
        "connectionIds": {
            "workday": str(workday.get("name") or ""),
        },
        "connections": [
            {
                "connector": "shared_workdaysoap",
                "displayName": str(
                    (workday.get("properties") or {}).get("displayName") or "Workday"
                ),
            },
        ],
    }
