# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Dev-derived template mode for the shared Workday Connect lifecycle."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping
import uuid


class WorkdayConnectModeError(ValueError):
    """Raised when the selected Dev template's mode cannot be established."""


def _validate_dev_agent(metadata: object, agent_id: str, schema_name: str) -> None:
    if not isinstance(metadata, dict):
        raise WorkdayConnectModeError("Dev agent lookup is not an object.")
    try:
        matches = uuid.UUID(str(metadata.get("botId") or "")) == uuid.UUID(agent_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise WorkdayConnectModeError("Dev agent lookup has an invalid agent ID.") from exc
    if not matches:
        raise WorkdayConnectModeError("Dev agent lookup belongs to a different agent.")
    if "schemaName" in metadata and (
        str(metadata["schemaName"] or "").casefold() != schema_name.casefold()
    ):
        raise WorkdayConnectModeError("Dev agent lookup has a different schema.")
    if str(metadata.get("realm") or "").casefold() != "dev":
        raise WorkdayConnectModeError("Template mode requires the selected Development agent.")


def _classify_topic_schemas(topic_schemas: object, schema_name: str) -> dict[str, Any]:
    if not isinstance(topic_schemas, list) or not all(
        isinstance(name, str) and name.strip() for name in topic_schemas
    ):
        raise WorkdayConnectModeError("Workday template mode lacks valid topic evidence.")
    markers = {
        suffix: f"{schema_name}.topic.{suffix}"
        for suffix in (
            "WorkdaySystemReadSOAPExecution", "WorkdaySystemWriteSOAPExecution",
            "WorkdaySystemGetCommonExecution",
        )
    }
    counts = {
        suffix: sum(name.casefold() == schema.casefold() for name in topic_schemas)
        for suffix, schema in markers.items()
    }
    if any(count > 1 for count in counts.values()):
        raise WorkdayConnectModeError("Dev Workday system topics contain duplicate mode markers.")
    read = counts["WorkdaySystemReadSOAPExecution"]
    write = counts["WorkdaySystemWriteSOAPExecution"]
    common = counts["WorkdaySystemGetCommonExecution"]
    if read and write and not common:
        mode = "non-hybrid"
    elif common and not read and not write:
        mode = "hybrid"
    else:
        raise WorkdayConnectModeError(
            "Dev Workday system topics are missing, incomplete, or conflicting. "
            "Non-hybrid requires both ReadSOAPExecution and WriteSOAPExecution; "
            "hybrid requires GetCommonExecution without either native marker."
        )
    return {
        "mode": mode,
        "topicSchemas": sorted(schema for suffix, schema in markers.items() if counts[suffix]),
    }


def classify_dev_topics(
    components: object, *, agent_id: str, schema_name: str,
) -> dict[str, Any]:
    if not isinstance(components, dict) or not isinstance(
        components.get("botComponentChanges"), list,
    ):
        raise WorkdayConnectModeError("Dev topic inventory lacks botComponentChanges.")
    schemas = []
    for change in components["botComponentChanges"]:
        component = change.get("component") if isinstance(change, dict) else None
        if not isinstance(component, dict):
            raise WorkdayConnectModeError("Dev topic inventory contains a malformed component.")
        kind = component.get("$kind")
        if not isinstance(kind, str) or not kind.strip():
            raise WorkdayConnectModeError("Dev topic inventory contains a component without a kind.")
        if kind != "DialogComponent":
            continue
        parent_id = component.get("parentBotId")
        if parent_id is not None and str(parent_id).casefold() != agent_id.casefold():
            raise WorkdayConnectModeError("Dev topic inventory belongs to a different agent.")
        schema = component.get("schemaName")
        if not isinstance(schema, str) or not schema.strip():
            raise WorkdayConnectModeError("Dev topic inventory contains a topic without a schema.")
        schemas.append(schema)
    return _classify_topic_schemas(schemas, schema_name)


def is_non_hybrid(state: Mapping[str, Any]) -> bool:
    return (state.get("templateMode") or {}).get("mode") == "non-hybrid"


def validate_native_mode_target(
    record: Mapping[str, Any], scope: Mapping[str, Any], *,
    realm: str, maker_username: str, dev_scope: Mapping[str, Any] | None = None,
    target_identity: Mapping[str, Any] | None = None,
) -> None:
    from workday_connect_model import template_mode_matches_scope

    validate_mode_record(record)
    if record.get("reason"):
        raise WorkdayConnectModeError(record["reason"])
    if (
        record["mode"] != "non-hybrid"
        or not template_mode_matches_scope(record, scope if realm == "dev" else dev_scope or {})
        or record["makerUsername"].casefold() != maker_username.casefold()
    ):
        raise WorkdayConnectModeError(
            "Workday template mode does not match the selected Dev target and maker."
        )
    if realm == "dev":
        return
    identity = target_identity or {}
    agent = scope.get("agent") or {}
    if (
        realm not in {"test", "prod"}
        or str(identity.get("sourceAgentId") or "").casefold() != record["agentId"].casefold()
        or str(identity.get("tenantId") or "").casefold() != record["tenantId"].casefold()
        or not identity.get("almFamilyId") or not identity.get("commitSha")
        or str(agent.get("schemaName") or "").casefold() not in {
            record["schemaName"].casefold(), f'{record["schemaName"]}_{realm}'.casefold(),
        }
        or any(
            str(observed or "").casefold() != str(identity.get(key) or "").casefold()
            or not observed
            for key, observed in (
                ("environmentId", scope.get("environmentId")),
                ("tenantId", scope.get("entraTenantId")),
                ("agentId", agent.get("botId")),
                ("agentSchemaName", agent.get("schemaName")),
            )
        )
    ):
        raise WorkdayConnectModeError(
            "The promoted target does not match the Dev-derived template mode and deployment identity."
        )


def validate_mode_record(record: object, *, allow_legacy: bool = False) -> None:
    if not isinstance(record, dict) or record.get("mode") not in {
        "hybrid", "non-hybrid", "unknown",
    }:
        raise WorkdayConnectModeError("Workday template mode is invalid.")
    if "reason" in record and (
        not isinstance(record["reason"], str) or not record["reason"].strip()
    ):
        raise WorkdayConnectModeError("Workday template mode has an invalid diagnostic.")
    for key in ("agentId", "environmentId", "schemaName", "tenantId", "ring"):
        if key == "tenantId" and record["mode"] == "unknown" and record.get(key) is None:
            continue
        if not isinstance(record.get(key), str) or not record[key].strip():
            raise WorkdayConnectModeError(f"Workday template mode lacks {key}.")
    if record.get("realm") != "dev" or record["ring"] not in {"prod", "preprod", "test"}:
        raise WorkdayConnectModeError("Workday template mode has an invalid source.")
    if record["mode"] == "unknown":
        if (
            record.get("topicSchemas") is not None or record.get("flowCount") is not None
            or not isinstance(record.get("reason"), str) or not record["reason"]
        ):
            raise WorkdayConnectModeError("Unknown template mode requires an explicit diagnostic.")
        return
    if not isinstance(record.get("makerUsername"), str) or not record["makerUsername"].strip():
        raise WorkdayConnectModeError("Workday template mode lacks valid maker evidence.")
    if allow_legacy and "topicSchemas" not in record:
        count = record.get("flowCount")
        if (
            type(count) is int and count >= 0
            and (count == 0) == (record["mode"] == "non-hybrid")
        ):
            return
    if "flowCount" in record:
        raise WorkdayConnectModeError(
            "Refresh saved template mode from Dev system topics, without flow-count evidence."
        )
    observed = _classify_topic_schemas(record.get("topicSchemas"), record["schemaName"])
    if observed["mode"] != record["mode"]:
        raise WorkdayConnectModeError("Saved template mode conflicts with its Dev system topics.")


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
    _validate_dev_agent(
        client.get_agent(str(agent["botId"])), str(agent["botId"]), str(agent["schemaName"]),
    )
    mode = classify_dev_topics(
        client.fetch_components(str(agent["botId"])),
        agent_id=str(agent["botId"]),
        schema_name=str(agent["schemaName"]),
    )
    return {**mode, "identity": {"username": account, "tenantId": observed_tenant}}
