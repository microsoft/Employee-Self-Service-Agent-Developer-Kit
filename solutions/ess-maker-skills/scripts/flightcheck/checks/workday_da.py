# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Independent Workday readiness checks for the selected ESS HR DA.

This module owns native topic, runtime-template wiring, and connector-binding
contracts used by the Workday DA profiles.
"""

from __future__ import annotations

from typing import Any
import uuid

import requests

from agentbuilder import AgentBuilderError
from minimalbot_evaluation import (
    blocking_diagnostics,
    reviewed_workday_topic_schemas,
)

from ..agent_scope import active_agent, validate_agent_slug
from ..runner import CheckResult, Priority, Role, Status


_DOC_LINK = (
    "https://learn.microsoft.com/en-us/microsoft-365/copilot/"
    "employee-self-service/declarative-agent-workday"
)

# Portal display names differ from these existing reviewed schema suffixes.
# https://learn.microsoft.com/en-us/microsoft-365/copilot/employee-self-service/declarative-agent-workday-reference#system-topics
_REQUIRED_SYSTEM_TOPIC_SUFFIXES = frozenset({
    "WorkdaySystemSetRuntimeTemplateConfigurations",
    "WorkdaySystemGetUserContextV2",
    "WorkdaySystemReadSOAPExecution",
    "WorkdaySystemWriteSOAPExecution",
    "WorkdayManagerCheck",
    "WorkdayOnError",
})


def _safe_error_summary(exc: Exception) -> str:
    """Return a stable error summary without backend response text."""
    if isinstance(exc, ValueError):
        return str(exc)
    status_code = getattr(
        getattr(exc, "response", None),
        "status_code",
        None,
    )
    status_hint = (
        f" (HTTP {status_code})" if status_code is not None else ""
    )
    return f"{type(exc).__name__}{status_hint}"


def run_workday_da_checks(runner, *, include_manual: bool = True) -> list[CheckResult]:
    """Emit every independent DA-specific Workday validation row."""
    checks = (
        ("WD-DA-TOPIC-001", _check_reviewed_workday_topics),
        ("WD-DA-WIRING-001", _check_runtime_template_wiring),
        ("WD-DA-ATTACH-001", _check_agent_connector_binding),
    )
    results: list[CheckResult] = []
    should_execute = getattr(runner, "should_execute", lambda _id: True)
    for checkpoint_id, check in checks:
        if not include_manual and checkpoint_id == "WD-DA-ATTACH-001":
            continue
        if should_execute(checkpoint_id):
            results.extend(check(runner))
    return results


def _validation_realm(runner) -> str:
    context = getattr(runner, "validation_context", None)
    return str(
        (context.get("realm") if isinstance(context, dict) else None)
        or (getattr(runner, "config", {}) or {}).get("realm")
        or ""
    ).strip().casefold()


def _selected_agent(runner) -> tuple[str, dict] | None:
    """Resolve the exact selected agent without environment-wide inference."""
    config = getattr(runner, "config", {}) or {}
    if not isinstance(config, dict):
        return None

    legacy_agent = config.get("agent")
    legacy_agent = legacy_agent if isinstance(legacy_agent, dict) else {}
    slug = (
        getattr(runner, "agent_slug", None)
        or config.get("activeAgent")
        or legacy_agent.get("slug")
    )
    if not slug:
        return None
    try:
        selected_slug = validate_agent_slug(str(slug))
    except ValueError:
        return None

    selected = active_agent(config, selected_slug)
    return (selected_slug, selected) if selected else None


def _selected_agent_identity(
    runner,
) -> tuple[str, str, str] | None:
    selected = _selected_agent(runner)
    if selected is None:
        return None
    slug, agent = selected
    schema = str(
        agent.get("schemaName")
        or agent.get("schema_name")
        or ""
    ).strip()
    bot_id = str(
        agent.get("botId")
        or agent.get("cdsBotId")
        or agent.get("id")
        or ""
    ).strip()
    if not schema or not bot_id:
        return None
    try:
        bot_id = str(uuid.UUID(bot_id))
    except ValueError:
        return None
    return slug, schema, bot_id


def _da_result(
    checkpoint_id: str,
    status: str,
    description: str,
    result: str,
    *,
    remediation: str = "",
    roles: list[str] | None = None,
    priority: str = Priority.CRITICAL.value,
    automation_type: str = "automated",
    evidence: dict[str, Any] | None = None,
) -> CheckResult:
    return CheckResult(
        checkpoint_id=checkpoint_id,
        category="Workday DA",
        priority=priority,
        status=status,
        description=description,
        result=result,
        remediation=remediation,
        doc_link=_DOC_LINK,
        roles=roles or [Role.ESS_MAKER.value],
        automation_type=automation_type,
        evidence=evidence or {},
    )


def _dialog_components(payload: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    changes = payload.get("botComponentChanges")
    if not isinstance(changes, list):
        raise ValueError(
            "AgentBuilder component response has no botComponentChanges list."
        )
    components: dict[str, list[dict[str, Any]]] = {}
    for change in changes:
        if not isinstance(change, dict):
            continue
        component = change.get("component")
        if (
            not isinstance(component, dict)
            or component.get("$kind") != "DialogComponent"
        ):
            continue
        schema = str(component.get("schemaName") or "").strip()
        if schema:
            components.setdefault(schema.casefold(), []).append(component)
    return components


def _fetch_selected_components(
    runner,
) -> tuple[str, str, str, dict[str, list[dict[str, Any]]]]:
    identity = _selected_agent_identity(runner)
    if identity is None:
        raise ValueError(
            "The selected agent's schema and bot ID could not be resolved."
        )
    client = getattr(runner, "agentbuilder", None)
    if client is None:
        raise RuntimeError("AgentBuilder client is unavailable.")
    slug, schema, bot_id = identity
    cache = getattr(runner, "_workday_da_component_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        runner._workday_da_component_cache = cache
    components = cache.get(bot_id)
    if components is None:
        snapshot = getattr(runner, "_da_native_snapshot", None)
        if (
            getattr(runner, "maker_diagnostics", False) is True
            and isinstance(snapshot, dict)
            and snapshot.get("agentId") == bot_id
            and snapshot.get("environmentId") == getattr(runner, "env_id", None)
        ):
            payload = snapshot["changeset"]
        else:
            payload = client.fetch_components(bot_id)
        components = _dialog_components(payload)
        cache[bot_id] = components
    return slug, schema, bot_id, components


def _check_reviewed_workday_topics(runner) -> list[CheckResult]:
    checkpoint_id = "WD-DA-TOPIC-001"
    description = "Reviewed OOB Workday topic inventory and active state"
    if getattr(runner, "agentbuilder", None) is None:
        return [_da_result(
            checkpoint_id,
            Status.SKIPPED.value,
            description,
            "AgentBuilder access is unavailable, so live Workday topics "
            "could not be verified.",
            remediation="Authenticate to AgentBuilder and rerun.",
        )]
    try:
        slug, schema, _bot_id, components = _fetch_selected_components(runner)
        expected = reviewed_workday_topic_schemas(
            schema, realm=_validation_realm(runner),
        )
        if not expected:
            raise ValueError(
                f"No reviewed Workday topic inventory exists for {schema!r}."
            )
    except (
        AgentBuilderError,
        requests.RequestException,
        RuntimeError,
        ValueError,
    ) as exc:
        return [_da_result(
            checkpoint_id,
            Status.ERROR.value,
            description,
            _safe_error_summary(exc),
            remediation=(
                "Select the supported ESS HR DA and restore live component "
                "access, then rerun."
            ),
        )]

    missing: list[str] = []
    duplicates: list[str] = []
    inactive: list[str] = []
    diagnostics: list[str] = []
    if getattr(runner, "maker_diagnostics", False) is True:
        present = {
            name: components[name.casefold()]
            for name in expected if components.get(name.casefold())
        }
        required = {f"{schema}.topic.{suffix}" for suffix in _REQUIRED_SYSTEM_TOPIC_SUFFIXES}
        missing = sorted(required - present.keys())
        inactive = sorted(
            name for name in required & present.keys()
            if any(item.get("status") == "Inactive" for item in present[name])
        )
        duplicates = sorted(name for name, matches in present.items() if len(matches) != 1)
        unknown = sorted(
            name for name, matches in present.items()
            if any(item.get("status") not in {"Active", "Inactive"} for item in matches)
        )
        active = sum(item.get("status") == "Active" for matches in present.values() for item in matches)
        inactive_count = sum(item.get("status") == "Inactive" for matches in present.values() for item in matches)
        if missing or inactive or duplicates:
            status = Status.FAILED.value
        elif unknown:
            status = Status.BLOCKED.value
        else:
            status = Status.PASSED.value
        findings = [
            f"{label}: {', '.join(values)}"
            for label, values in (
                ("missing required system topics", missing),
                ("inactive required system topics", inactive),
                ("duplicate schemas", duplicates),
                ("unknown activation", unknown),
            )
            if values
        ]
        return [_da_result(
            checkpoint_id, status, "Required Workday system topics and optional conversation inventory",
            f"Inspected {len(present)} present reviewed conversation(s): {active} active, "
            f"{inactive_count} inactive, {len(unknown)} with unknown activation. "
            f"Verified {len(required) - len(missing)} of {len(required)} required system topics present. "
            + ("; ".join(findings) + ". " if findings else "")
            + "Unused optional conversations are not required; required system topics must remain active.",
            remediation=(
                "In Copilot Studio > the selected HR agent > Topics > All or System, "
                "restore missing Microsoft-provided system topics through /connect workday, "
                "turn on required system topics, resolve duplicate schemas and verify unknown activation. "
                "Do not edit or disable system topics; enable only the intended optional scenarios. "
                "Refresh the snapshot and rerun."
                if status != Status.PASSED.value else ""
            ),
            evidence={
                "present": len(present), "active": active, "inactive": inactive_count,
                "requiredSystemTopics": sorted(required),
                "missingSystemTopics": missing, "inactiveSystemTopics": inactive,
                "duplicates": duplicates, "unknownActivation": unknown,
                "unselectedCatalogEntries": len(expected) - len(present),
            },
        )]
    for expected_schema in sorted(expected):
        matches = components.get(expected_schema.casefold()) or []
        if not matches:
            missing.append(expected_schema)
            continue
        if len(matches) != 1:
            duplicates.append(expected_schema)
            continue
        component = matches[0]
        if str(component.get("status") or "").casefold() != "active":
            inactive.append(expected_schema)
        if blocking_diagnostics(component):
            diagnostics.append(expected_schema)
    if missing or duplicates or inactive:
        findings = []
        for label, values in (
            ("missing", missing),
            ("duplicates", duplicates),
            ("inactive", inactive),
        ):
            if values:
                findings.append(f"{label}: {', '.join(values)}")
        return [_da_result(
            checkpoint_id,
            Status.FAILED.value,
            description,
            "The reviewed OOB Workday topic inventory is not ready ("
            + "; ".join(findings)
            + ").",
            remediation=(
                "Restore the Microsoft-shipped Workday topics, activate each "
                "topic, resolve blocking diagnostics, and rerun."
            ),
            evidence={
                "expected": len(expected),
                "missing": missing,
                "duplicates": duplicates,
                "inactive": inactive,
                "blockingDiagnostics": diagnostics,
            },
        )]
    return [_da_result(
        checkpoint_id,
        Status.PASSED.value,
        description,
        f"All {len(expected)} reviewed OOB Workday topics are present exactly "
        f"once and active for '{slug}'. Dependency diagnostics are retained "
        "as evidence but do not determine topic activation state.",
        evidence={
            "expected": len(expected),
            "verified": len(expected),
            "diagnosticTopics": diagnostics,
        },
    )]


def _begin_dialog_target(action: dict[str, Any]) -> str:
    target = action.get("dialog")
    if isinstance(target, str):
        return target.strip()
    if isinstance(target, dict):
        return str(
            target.get("literalValue")
            or target.get("expressionText")
            or target.get("value")
            or ""
        ).strip()
    return ""


def _begin_dialog_targets(value: Any) -> list[str]:
    targets: list[str] = []
    if isinstance(value, dict):
        kind = str(value.get("$kind") or value.get("kind") or "")
        if kind == "BeginDialog":
            target = _begin_dialog_target(value)
            if target:
                targets.append(target)
        for child in value.values():
            targets.extend(_begin_dialog_targets(child))
    elif isinstance(value, list):
        for child in value:
            targets.extend(_begin_dialog_targets(child))
    return targets


def _single_component(
    components: dict[str, list[dict[str, Any]]],
    schema: str,
) -> dict[str, Any]:
    matches = components.get(schema.casefold()) or []
    if len(matches) != 1:
        raise ValueError(
            f"Live component {schema!r} is missing or duplicated."
        )
    return matches[0]


def _check_runtime_template_wiring(runner) -> list[CheckResult]:
    checkpoint_id = "WD-DA-WIRING-001"
    description = "Conversation Start to Workday runtime-template wiring"
    if getattr(runner, "agentbuilder", None) is None:
        return [_da_result(
            checkpoint_id,
            Status.SKIPPED.value,
            description,
            "AgentBuilder access is unavailable, so live topic wiring could "
            "not be verified.",
            remediation="Authenticate to AgentBuilder and rerun.",
        )]
    try:
        _slug, schema, _bot_id, components = _fetch_selected_components(runner)
        conversation_schema = f"{schema}.topic.ConversationStart"
        runtime_schema = (
            f"{schema}.topic."
            "WorkdaySystemSetRuntimeTemplateConfigurations"
        )
        user_context_schema = (
            f"{schema}.topic.WorkdaySystemGetUserContextV2"
        )
        validation_schema = (
            f"{schema}.topic.System-UserContext-Validate"
        )
        conversation = _single_component(components, conversation_schema)
        runtime = _single_component(components, runtime_schema)
        user_context = _single_component(components, user_context_schema)
        begin_dialog = (conversation.get("dialog") or {}).get("beginDialog")
        actions = (
            begin_dialog.get("actions")
            if isinstance(begin_dialog, dict)
            else None
        )
        all_targets = _begin_dialog_targets(conversation.get("dialog"))
        top_level_targets = [
            _begin_dialog_target(action)
            if (
                isinstance(action, dict)
                and str(action.get("$kind") or action.get("kind"))
                == "BeginDialog"
            )
            else ""
            for action in actions or []
        ]
        validation_positions = [
            index
            for index, target in enumerate(top_level_targets)
            if target == validation_schema
        ]
        runtime_precedes_validation = (
            len(validation_positions) == 1
            and validation_positions[0] > 0
            and top_level_targets[validation_positions[0] - 1]
            == runtime_schema
        )
        user_context_targets = _begin_dialog_targets(
            user_context.get("dialog")
        )
        diagnostics = (
            blocking_diagnostics(conversation)
            + blocking_diagnostics(runtime)
            + blocking_diagnostics(user_context)
        )
        inactive_components = [
            component_schema
            for component_schema, component in (
                (conversation_schema, conversation),
                (runtime_schema, runtime),
                (user_context_schema, user_context),
            )
            if str(component.get("status") or "").casefold() != "active"
        ]
    except (
        AgentBuilderError,
        requests.RequestException,
        RuntimeError,
        ValueError,
    ) as exc:
        return [_da_result(
            checkpoint_id,
            Status.ERROR.value,
            description,
            _safe_error_summary(exc),
            remediation=(
                "Restore the reviewed live topic components and rerun."
            ),
        )]

    if (
        all_targets.count(runtime_schema) != 1
        or not runtime_precedes_validation
        or runtime_schema in user_context_targets
        or inactive_components
    ):
        return [_da_result(
            checkpoint_id,
            Status.FAILED.value,
            description,
            "Conversation Start must call the Workday runtime-template topic "
            "exactly once immediately before User Context Validate; User "
            "Context V2 must not call it, and all three topics must be active.",
            remediation=(
                "Restore the reviewed Conversation Start initialization chain "
                "and remove the obsolete User Context V2 nested call."
            ),
            evidence={
                "runtimeTargetCount": all_targets.count(runtime_schema),
                "runtimePrecedesValidation": runtime_precedes_validation,
                "validationTargetCount": len(validation_positions),
                "userContextContainsTarget": (
                    runtime_schema in user_context_targets
                ),
                "blockingDiagnostics": diagnostics,
                "inactiveComponents": inactive_components,
            },
        )]
    return [_da_result(
        checkpoint_id,
        Status.PASSED.value,
        description,
        "Conversation Start initializes Workday runtime templates exactly "
        "once immediately before User Context Validate, and User Context V2 "
        "has no obsolete nested initialization. All three topics are active; "
        "dependency diagnostics are retained for runtime validation.",
        evidence={
            "conversationStart": conversation_schema,
            "runtimeTemplate": runtime_schema,
            "userContext": user_context_schema,
            "blockingDiagnostics": diagnostics,
        },
    )]


def _check_agent_connector_binding(runner) -> list[CheckResult]:
    steps = [
        "In Copilot Studio, open the selected HR agent > Settings > Connection Settings.",
        "Select the native Workday connection verified during Connections.",
        "Confirm employee-facing Workday actions use end-user authentication.",
        "Reopen the settings to confirm the binding and authentication settings were retained.",
    ]
    missing_action = (
        "Use /connect workday to repair only the selected agent's native Workday "
        "binding and end-user authentication. If you cannot inspect or change "
        "these settings, ask the agent owner. Leave sibling agents and unrelated "
        "connections unchanged."
    )
    return [_da_result(
        "WD-DA-ATTACH-001",
        Status.MANUAL.value,
        "Native Workday connector binding and employee authentication",
        "FlightCheck cannot automatically prove the selected agent's retained "
        "portal authentication settings. A person must confirm the native "
        "Workday binding and end-user authentication; this is not a confirmed "
        "configuration defect.",
        remediation=(
            "\n".join(f"{index}. {step}" for index, step in enumerate(steps, 1))
            + "\nIf missing or incorrect: " + missing_action
        ),
        priority=Priority.HIGH.value,
        automation_type="manual",
        evidence={
            "expectedConnector": "shared_workdaysoap",
            "expectedAuthentication": "end-user",
            "manualVerificationSteps": steps, "ifMissingOrIncorrect": missing_action,
            "verificationBoundary": "portal_settings_not_automatically_verified",
        },
    )]
