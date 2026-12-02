# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Read-only readiness checks for AgentBuilder-native declarative agents."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from agentbuilder import AgentBuilderHTTPError
from da_product_registry import resolve_product_setup
from setup_existing_da import (
    ExistingDASetupError,
    inspect_agent_route,
    validate_existing_dev_connection,
)

from ..runner import BLOCK_REASON_CHECKPOINT_CONTRACT, CheckResult, Priority, Role, Status
from ..agent_scope import active_agent
from ..da_checks import resolve_setup_checkpoint
from .connections import get_connection_status


def _result(
    checkpoint_id: str,
    status: str,
    description: str,
    result: str,
    remediation: str = "",
) -> CheckResult:
    return CheckResult(
        checkpoint_id=checkpoint_id,
        category="Native Agent",
        priority=Priority.HIGH.value,
        status=status,
        description=description,
        result=result,
        remediation=remediation,
        roles=[
            Role.ESS_MAKER.value,
            Role.POWER_PLATFORM_ADMIN.value,
        ],
        block_reason=BLOCK_REASON_CHECKPOINT_CONTRACT if status == Status.BLOCKED.value else "",
    )


def _normalize_connector_id(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.rstrip("/").rsplit("/", 1)[-1].casefold()


def _connection_references(changeset: dict[str, Any]) -> list[dict[str, str]]:
    references: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    changes = changeset.get("connectionReferenceChanges")
    if changes is None:
        return references
    if not isinstance(changes, list):
        raise ValueError(
            "Component fetch returned invalid connectionReferenceChanges."
        )
    for change in changes:
        item = change.get("connectionReference") if isinstance(change, dict) else None
        if not isinstance(item, dict):
            continue
        connector = _normalize_connector_id(item.get("connectorId"))
        if not connector:
            continue
        connection_id = str(item.get("connectionId") or "").strip()
        key = (connector, connection_id.casefold())
        if key in seen:
            continue
        seen.add(key)
        references.append(
            {
                "connector": connector,
                "connection_id": connection_id,
            }
        )
    return references


def _matching_connections(
    connections: list[dict[str, Any]],
    connector: str,
) -> list[dict[str, Any]]:
    return [
        connection
        for connection in connections
        if _normalize_connector_id(
            (connection.get("properties") or {}).get("apiId")
        )
        == connector
    ]


def _classify_reference(
    reference: dict[str, str],
    connections: list[dict[str, Any]],
    checkpoint_id: str,
) -> CheckResult:
    connector = reference["connector"]
    expected_id = reference["connection_id"]
    candidates = _matching_connections(connections, connector)

    if expected_id:
        exact = next(
            (
                candidate
                for candidate in candidates
                if str(candidate.get("name") or "").casefold()
                == expected_id.casefold()
            ),
            None,
        )
        if exact is None:
            return _result(
                checkpoint_id,
                Status.FAILED.value,
                f"Native connection reference: {connector}",
                "The agent names a physical connection that is not visible in "
                "this environment.",
                "Repair the agent connection, then rerun FlightCheck.",
            )
        status = get_connection_status(exact)
        display_name = (exact.get("properties") or {}).get(
            "displayName", connector
        )
        return _result(
            checkpoint_id,
            (
                Status.PASSED.value
                if status == "Connected"
                else Status.FAILED.value
            ),
            f"Native connection reference: {connector}",
            f"Exact mapped connection '{display_name}' status: {status}.",
            (
                f"Re-authenticate '{display_name}' in Power Platform."
                if status != "Connected"
                else ""
            ),
        )

    connected = [
        candidate
        for candidate in candidates
        if get_connection_status(candidate) == "Connected"
    ]
    if not candidates:
        return _result(
            checkpoint_id,
            Status.NOT_CONFIGURED.value,
            f"Native connection reference: {connector}",
            "The agent declares this logical connector, but no matching "
            "physical connection is visible in the environment.",
            "Create and authenticate a matching Power Platform connection, "
            "then rerun FlightCheck.",
        )
    if not connected:
        return _result(
            checkpoint_id,
            Status.FAILED.value,
            f"Native connection reference: {connector}",
            f"{len(candidates)} matching environment connection(s) were found, "
            "but none is Connected. AgentBuilder did not expose an exact "
            "physical mapping.",
            "Re-authenticate a matching Power Platform connection, then rerun "
            "FlightCheck.",
        )
    if len(connected) == 1:
        display_name = (connected[0].get("properties") or {}).get(
            "displayName", connector
        )
        return _result(
            checkpoint_id,
            Status.PASSED.value,
            f"Native connection reference: {connector}",
            f"One Connected environment candidate ('{display_name}') is ready. "
            "AgentBuilder did not expose the agent-to-physical-connection "
            "mapping, so exact binding remains unverified.",
        )
    return _result(
        checkpoint_id,
        Status.WARNING.value,
        f"Native connection reference: {connector}",
        f"{len(connected)} Connected environment candidates were found. "
        "AgentBuilder did not expose the agent-to-physical-connection mapping, "
        "so FlightCheck cannot identify which candidate the agent uses.",
        "Review the agent's Connection settings if an exact binding attestation "
        "is required.",
    )


def _connection_summary(details: list[CheckResult]) -> CheckResult:
    statuses = {detail.status for detail in details}
    if Status.FAILED.value in statuses:
        status = Status.FAILED.value
    elif Status.ERROR.value in statuses:
        status = Status.ERROR.value
    elif Status.WARNING.value in statuses:
        status = Status.WARNING.value
    elif Status.NOT_CONFIGURED.value in statuses:
        status = Status.NOT_CONFIGURED.value
    else:
        status = Status.PASSED.value
    exact = sum("Exact mapped connection" in detail.result for detail in details)
    unverified = len(details) - exact
    return _result(
        "DA-CONN-001",
        status,
        "Native agent connection readiness",
        f"{len(details)} logical connector reference(s): {exact} exact mapping(s), "
        f"{unverified} mapping(s) not exposed by AgentBuilder.",
        (
            "Resolve the actionable connection rows below, then rerun "
            "FlightCheck."
            if status
            in {
                Status.FAILED.value,
                Status.ERROR.value,
                Status.NOT_CONFIGURED.value,
            }
            else ""
        ),
    )


def run_foundation_connection_checks(runner) -> list[CheckResult]:
    """Inspect only the exact product's registry-required native connector."""
    snapshot = runner._da_native_snapshot
    bot = snapshot["changeset"]["bot"]
    product = resolve_product_setup(
        catalog_name=bot.get("displayName"),
        agent_schema_name=bot["schemaName"],
    )
    requirement = product["requiredConnection"] if product is not None else None
    checkpoint = resolve_setup_checkpoint("foundation-connection")
    if requirement is None:
        row = _result(
            checkpoint, Status.NOT_CONFIGURED.value,
            "Foundation connection readiness",
            "No registry-declared foundation connection requirement was resolved for this agent.",
        )
        row.evidence = {"applicability": "not_applicable"}
        return [row]

    connector = requirement["connectorApiName"]
    references = [
        reference for reference in _connection_references(snapshot["changeset"])
        if reference["connector"] == connector
    ]
    evidence = {"connectorApiName": connector}
    if not references:
        row = _result(
            checkpoint, Status.NOT_CONFIGURED.value,
            f"Native connection reference: {connector}",
            f"The selected agent does not declare its required {requirement['displayName']} connector.",
            "Inspect the required connection on this exact agent in Copilot Studio.",
        )
        row.evidence = evidence
        return [row]

    if runner.connectivity is None:
        raise RuntimeError("Power Platform connection inventory authentication is unavailable.")
    connections = runner.connectivity.list_connector_connections(runner.env_id, connector)
    details = [
        _classify_reference(reference, connections, checkpoint)
        for reference in references
    ]
    summary = _connection_summary(details)
    status = summary.status
    if status == Status.PASSED.value and any(
        not reference["connection_id"] for reference in references
    ):
        status = Status.WARNING.value
    row = replace(
        summary, checkpoint_id=checkpoint, status=status,
        description=f"Native connection reference: {connector}",
        result=" ".join(detail.result for detail in details),
        remediation="\n".join(dict.fromkeys(
            detail.remediation for detail in details if detail.remediation
        )),
        evidence={
            **evidence,
            "inventorySource": "connector_scoped",
            "references": [
                {**reference, "status": detail.status, "result": detail.result}
                for reference, detail in zip(references, details)
            ],
        },
    )
    return [row]


def run_native_agent_checks(runner) -> list[CheckResult]:
    """Validate exact Dev-agent access, content, and native connections."""
    config = getattr(runner, "config", {}) or {}
    environment_id = getattr(runner, "env_id", None) or config.get(
        "environmentId"
    )
    agent = active_agent(
        config,
        str(getattr(runner, "agent_slug", "") or "").strip() or None,
    )
    agent_id = agent.get("botId")
    client = getattr(runner, "agentbuilder", None)
    connectivity = getattr(runner, "connectivity", None)

    if not environment_id or not agent_id:
        return [
            _result(
                resolve_setup_checkpoint("agent-access"),
                Status.FAILED.value,
                "Native agent access",
                "The native environment or active agent identity is missing "
                "from .local/config.json.",
                "Run /setup again to attach the exact native agent.",
            )
        ]
    if client is None:
        return [
            _result(
                resolve_setup_checkpoint("agent-access"),
                Status.ERROR.value,
                "Native agent access",
                "AgentBuilder authentication is unavailable.",
                "Sign in to the native Power Platform environment and rerun "
                "FlightCheck.",
            ),
            _result(
                resolve_setup_checkpoint("agent-content"),
                Status.ERROR.value,
                "Native agent component footprint",
                "AgentBuilder authentication is unavailable.",
                "Sign in to the native Power Platform environment and rerun "
                "FlightCheck.",
            ),
            _result(
                "DA-CONN-001",
                Status.ERROR.value,
                "Native agent connection readiness",
                "AgentBuilder authentication is unavailable.",
                "Sign in to the native Power Platform environment and rerun "
                "FlightCheck.",
            ),
        ]

    try:
        route = inspect_agent_route(
            client,
            environment_id=environment_id,
            agent_id=agent_id,
        )
        da_full = getattr(runner, "maker_diagnostics", False) is True
        expected_realm = (getattr(runner, "validation_context", None) or {}).get("realm")
        if expected_realm and route.get("realm") != expected_realm:
            raise ExistingDASetupError(
                "Direct agent lookup resolved a different deployment realm "
                "than the requested assessment target."
            )
        route_alm = route.get("alm")
        is_enrolled = (
            route_alm.get("isEnrolled")
            if isinstance(route_alm, dict)
            else None
        )
        if da_full:
            allow_unenrolled_authoring = False
        elif is_enrolled is False:
            allow_unenrolled_authoring = True
        elif is_enrolled is True and route.get("realm") == "dev":
            allow_unenrolled_authoring = False
        else:
            raise ExistingDASetupError(
                "Direct agent lookup did not identify an editable Dev or "
                "unenrolled authoring target."
            )
        if da_full:
            # inspect_agent_route verifies the exact ID in this environment.
            connection = {"agent": {"name": agent.get("name") or agent.get("schemaName")}}
        else:
            connection = validate_existing_dev_connection(
                client,
                environment_id=environment_id,
                agent_id=agent_id,
                selection_source="flightcheck",
                require_alm_family=False,
                expected_schema_name=str(agent.get("schemaName") or "") or None,
                allow_missing_schema=True,
                allow_unenrolled_authoring=allow_unenrolled_authoring,
            )
    except AgentBuilderHTTPError as exc:
        status = (
            (Status.MANUAL.value if exc.status_code == 403 else Status.BLOCKED.value if exc.status_code == 404 else Status.ERROR.value)
            if getattr(runner, "da_strict_errors", False)
            else Status.BLOCKED.value if getattr(runner, "maker_diagnostics", False)
            else Status.FAILED.value if exc.status_code in {403, 404}
            else Status.ERROR.value
        )
        return [
            _result(
                resolve_setup_checkpoint("agent-access"),
                status,
                "Native agent access",
                str(exc),
                "Verify access to the exact native agent, then rerun FlightCheck.",
            )
        ]
    except (ValueError, RuntimeError) as exc:
        return [
            _result(
                resolve_setup_checkpoint("agent-access"),
                Status.FAILED.value,
                "Native agent access",
                str(exc),
                "Repair the saved native agent identity with /setup, then "
                "rerun FlightCheck.",
            )
        ]

    results = [
        _result(
            resolve_setup_checkpoint("agent-access"),
            Status.PASSED.value,
            "Native agent access",
            f"Exact native agent '{connection['agent']['name']}' is "
            + ("accessible through the native read API." if da_full else "accessible for authoring."),
        )
    ]
    if da_full:
        results[0].evidence.update({
            "agentId": route["agentId"],
            "environmentId": route["environmentId"],
            "realm": route.get("realm"),
            "evidenceBoundary": "exact_native_access_not_employee_publication",
        })

    should_execute = getattr(runner, "should_execute", lambda _checkpoint_id: True)
    if not should_execute(resolve_setup_checkpoint("agent-content")) and not should_execute("DA-CONN-001"):
        return results

    try:
        changeset = client.fetch_components(str(uuid.UUID(str(agent_id))))
        bot = changeset.get("bot")
        if not isinstance(bot, dict):
            raise ValueError("Component fetch did not return an exact bot.")
        fetched_id = bot.get("cdsBotId")
        if str(uuid.UUID(str(fetched_id))).casefold() != str(
            uuid.UUID(str(agent_id))
        ).casefold():
            raise ValueError(
                "Component fetch returned content for a different agent."
            )
        expected_schema = str(agent.get("schemaName") or "").strip()
        fetched_schema = bot.get("schemaName")
        if not isinstance(fetched_schema, str) or not fetched_schema.strip():
            raise ValueError(
                "Component fetch did not return a non-empty schemaName."
            )
        if (
            expected_schema
            and fetched_schema.casefold() != expected_schema.casefold()
        ):
            raise ValueError(
                "Component fetch returned a different agent schema."
            )
        components = changeset.get("botComponentChanges")
        if not isinstance(components, list):
            raise ValueError(
                "Component fetch did not return botComponentChanges."
            )
        if da_full and any(
            not isinstance(change, dict)
            or not isinstance(change.get("component"), dict)
            or not isinstance(change["component"].get("$kind"), str)
            or not change["component"]["$kind"].strip()
            for change in components
        ):
            raise ValueError("Component fetch returned a malformed authored component.")
    except AgentBuilderHTTPError as exc:
        results.append(
            _result(
                resolve_setup_checkpoint("agent-content"),
                Status.MANUAL.value if getattr(runner, "da_strict_errors", False) and exc.status_code == 403 else Status.ERROR.value,
                "Native agent component footprint",
                str(exc),
                "Retry the read-only component fetch after verifying service "
                "availability and access.",
            )
        )
        return results
    except (TypeError, ValueError) as exc:
        results.append(
            _result(
                resolve_setup_checkpoint("agent-content"),
                Status.ERROR.value if getattr(runner, "da_strict_errors", False) else Status.FAILED.value,
                "Native agent component footprint",
                str(exc),
                "Run /setup again to refresh the exact native agent workspace.",
            )
        )
        return results

    results.append(
        _result(
            resolve_setup_checkpoint("agent-content"),
            (
                Status.PASSED.value
                if components
                else Status.FAILED.value
            ),
            "Native agent component footprint",
            f"Fetched {len(components)} authored component(s) for the exact agent.",
            (
                "Add or restore the agent's authored components before "
                "continuing."
                if not components
                else ""
            ),
        )
    )

    if da_full:
        results[-1].evidence.update({
            "agentId": str(agent_id), "agentSchemaName": fetched_schema,
            "componentCount": len(components),
            "evidenceBoundary": "authored_components_not_employee_execution",
        })
        runner._da_native_snapshot = {
            "agentId": str(uuid.UUID(str(agent_id))),
            "environmentId": environment_id,
            "changeset": changeset,
        }

    if da_full or not should_execute("DA-CONN-001"):
        return results

    try:
        references = _connection_references(changeset)
    except ValueError as exc:
        results.append(
            _result(
                "DA-CONN-001",
                Status.ERROR.value,
                "Native agent connection readiness",
                str(exc),
                "Refresh the agent content and rerun FlightCheck.",
            )
        )
        return results

    connector_filter = {
        _normalize_connector_id(value)
        for value in (
            getattr(runner, "native_connector_filter", None) or ()
        )
        if _normalize_connector_id(value)
    }
    if connector_filter:
        references = [
            reference
            for reference in references
            if reference["connector"] in connector_filter
        ]
    if not references:
        explicit_target = bool(connector_filter)
        results.append(
            _result(
                "DA-CONN-001",
                (
                    Status.NOT_CONFIGURED.value
                    if explicit_target
                    else Status.SKIPPED.value
                ),
                "Native agent connection readiness",
                (
                    "The agent does not declare a logical reference for the "
                    "selected connector."
                    if explicit_target
                    else "The agent declares no native logical connector "
                    "references."
                ),
                (
                    "Add the selected integration to the agent, then rerun "
                    "FlightCheck."
                    if explicit_target
                    else ""
                ),
            )
        )
        return results
    if connectivity is None:
        results.append(
            _result(
                "DA-CONN-001",
                Status.ERROR.value,
                "Native agent connection readiness",
                "Power Platform connection inventory authentication is "
                "unavailable.",
                "Sign in with access to the environment's connections, then "
                "rerun FlightCheck.",
            )
        )
        return results

    try:
        connections = connectivity.list_connections(environment_id)
    except AgentBuilderHTTPError as exc:
        status = (
            Status.FAILED.value
            if exc.status_code in {401, 403}
            else Status.ERROR.value
        )
        results.append(
            _result(
                "DA-CONN-001",
                status,
                "Native agent connection readiness",
                str(exc),
                "Verify connection-read access to the environment, then rerun "
                "FlightCheck.",
            )
        )
        return results
    except RuntimeError as exc:
        results.append(
            _result(
                "DA-CONN-001",
                Status.ERROR.value,
                "Native agent connection readiness",
                str(exc),
                "Retry the read-only connection inventory operation.",
            )
        )
        return results

    details = [
        _classify_reference(reference, connections, f"DA-CONN-{index:03d}")
        for index, reference in enumerate(references, start=2)
    ]
    results.append(_connection_summary(details))
    results.extend(details)
    return results
