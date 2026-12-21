# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Dev-derived template mode for the shared Workday Connect lifecycle."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping
import uuid


class WorkdayConnectModeError(ValueError):
    """Raised when the selected Dev template's mode cannot be established."""


def classify_dev_configuration(
    configuration: object, *, agent_id: str, schema_name: str,
) -> dict[str, Any]:
    if not isinstance(configuration, dict):
        raise WorkdayConnectModeError("Dev configuration is not an object.")
    try:
        matches = uuid.UUID(str(configuration.get("cdsBotId") or "")) == uuid.UUID(agent_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise WorkdayConnectModeError("Dev configuration has an invalid agent ID.") from exc
    if not matches:
        raise WorkdayConnectModeError("Dev configuration belongs to a different agent.")
    if str(configuration.get("schemaName") or "").casefold() != schema_name.casefold():
        raise WorkdayConnectModeError("Dev configuration has a different or missing schema.")
    if str(configuration.get("realm") or "").casefold() != "dev":
        raise WorkdayConnectModeError("Template mode requires the Dev configuration.")
    flows = configuration.get("flows")
    if not isinstance(flows, dict):
        raise WorkdayConnectModeError("Dev configuration must contain an explicit flows object.")
    return {"mode": "hybrid" if flows else "non-hybrid", "flowCount": len(flows)}


def is_non_hybrid(state: Mapping[str, Any]) -> bool:
    return (state.get("templateMode") or {}).get("mode") == "non-hybrid"


def validate_mode_record(record: object) -> None:
    if not isinstance(record, dict) or record.get("mode") not in {
        "hybrid", "non-hybrid", "unknown",
    }:
        raise WorkdayConnectModeError("Workday template mode is invalid.")
    for key in ("agentId", "environmentId", "schemaName", "tenantId", "ring"):
        if key == "tenantId" and record["mode"] == "unknown" and record.get(key) is None:
            continue
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise WorkdayConnectModeError(f"Workday template mode lacks {key}.")
    if record.get("realm") != "dev" or record["ring"] not in {"prod", "preprod", "test"}:
        raise WorkdayConnectModeError("Workday template mode has an invalid source.")
    count = record.get("flowCount")
    if record["mode"] == "unknown":
        if count is not None or not isinstance(record.get("reason"), str) or not record["reason"]:
            raise WorkdayConnectModeError("Unknown template mode requires an explicit diagnostic.")
    elif (
        type(count) is not int or count < 0
        or (count == 0) != (record["mode"] == "non-hybrid")
        or not isinstance(record.get("makerUsername"), str)
        or not record["makerUsername"].strip()
    ):
        raise WorkdayConnectModeError("Workday template mode lacks valid flow or maker evidence.")


def read_dev_template_mode(
    root: Path,
    *,
    agent: Mapping[str, Any],
    environment_id: str,
    tenant_id: str,
    ring: str,
    maker_username: str | None,
    foundation: Mapping[str, Any],
    authenticator: Callable[..., Any] | None = None,
    client_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    from agentbuilder import (
        DEFAULT_API_VERSION,
        AgentBuilderClient,
        authenticate_flightcheck,
        derive_environment_host,
        environment_id_from_host,
        validate_environment_host,
    )

    if not tenant_id:
        raise WorkdayConnectModeError(
            "Native template detection requires the selected Setup tenant."
        )
    host_value = str(foundation.get("powerPlatformApiEndpoint") or "").strip()
    host = (
        validate_environment_host(host_value, ring)
        if host_value else derive_environment_host(environment_id, ring)
    )
    if uuid.UUID(environment_id_from_host(host, ring)) != uuid.UUID(
        environment_id.removeprefix("Default-").removeprefix("default-")
    ):
        raise WorkdayConnectModeError("The native host belongs to a different environment.")
    intended_maker = maker_username or str(foundation.get("account") or "").strip() or None
    token, observed_tenant, account = (authenticator or authenticate_flightcheck)(
        ring,
        cache_path=root / ".local" / ".agentbuilder_token_cache.bin",
        account_hint=intended_maker,
        return_account_identity=True,
        require_account_identity=True,
        emit_account_identity=False,
    )
    if not observed_tenant or observed_tenant.casefold() != tenant_id.casefold():
        raise WorkdayConnectModeError("Native sign-in returned a different or unverified tenant.")
    if not account or (
        intended_maker and account.casefold() != intended_maker.casefold()
    ):
        raise WorkdayConnectModeError("Native sign-in returned a different or unverified maker.")
    client = (client_factory or AgentBuilderClient)(
        host, token, ring=ring, tenant_id=observed_tenant,
        api_version=foundation.get("agentBuilderApiVersion") or DEFAULT_API_VERSION,
    )
    mode = classify_dev_configuration(
        client.get_dev_configuration(str(agent["botId"])),
        agent_id=str(agent["botId"]),
        schema_name=str(agent["schemaName"]),
    )
    return {**mode, "identity": {"username": account, "tenantId": observed_tenant}}
