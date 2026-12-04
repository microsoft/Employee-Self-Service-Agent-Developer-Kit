# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Runtime and Maker validation evidence contracts for Workday Connect."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from workday_connect_model import WorkdayConnectModelError


class WorkdayConnectContractError(WorkdayConnectModelError):
    """Raised when a Workday Connect evidence contract is invalid."""


def required_text(
    document: Mapping[str, Any],
    key: str,
    label: str,
) -> str:
    value = str(document.get(key) or "").strip()
    if not value:
        raise WorkdayConnectContractError(f"{label} is required.")
    return value


MAKER_VALIDATION_REMEDIATIONS: dict[str, dict[str, str]] = {
    "WD-E2E-006": {
        "failureCategory": "workday-access",
        "failureSurface": "workday-response",
        "remediation": (
            "Ask a Workday administrator to correct the affected domain "
            "security policy, then have the maker retest the same scenario."
        ),
    },
}


def _normalized_timestamp(value: str, label: str) -> str:
    normalized = value.replace("Z", "+00:00")
    try:
        observed_at = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise WorkdayConnectContractError(
            f"{label} must be ISO-8601."
        ) from exc
    if observed_at.tzinfo is None:
        raise WorkdayConnectContractError(
            f"{label} must include a timezone."
        )
    return observed_at.astimezone(timezone.utc).isoformat().replace(
        "+00:00",
        "Z",
    )


def validate_maker_evidence(
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(evidence, Mapping):
        raise WorkdayConnectContractError(
            "Maker validation evidence must contain a JSON object."
        )
    allowed = {"scenarioName", "testUserCategory", "timestamp", "outcome"}
    unexpected = sorted(set(evidence) - allowed)
    if unexpected:
        raise WorkdayConnectContractError(
            "Maker validation evidence contains unsupported fields: "
            + ", ".join(unexpected)
        )
    required = {"testUserCategory", "timestamp", "outcome"}
    result = {key: required_text(evidence, key, key) for key in required}
    scenario_name = str(evidence.get("scenarioName") or "").strip()
    if scenario_name:
        result["scenarioName"] = scenario_name
    if result["outcome"].casefold() not in {"passed", "verified"}:
        raise WorkdayConnectContractError(
            "Maker validation outcome must be passed or verified."
        )
    result["timestamp"] = _normalized_timestamp(
        result["timestamp"],
        "Maker validation timestamp",
    )
    if result["testUserCategory"].casefold() != "maker":
        error = WorkdayConnectContractError(
            "Maker validation requires testUserCategory 'maker'. Signed-in "
            "non-maker validation is a post-skill activity."
        )
        error.suppress_blocker_persistence = True
        raise error
    return result


def validate_maker_failure_evidence(
    evidence: Mapping[str, Any],
) -> dict[str, str]:
    if not isinstance(evidence, Mapping):
        raise WorkdayConnectContractError(
            "Maker validation failure must contain a JSON object."
        )
    allowed = {
        "remediationId",
        "timestamp",
        "scenarioName",
        "affectedDomain",
    }
    unexpected = sorted(set(evidence) - allowed)
    if unexpected:
        raise WorkdayConnectContractError(
            "Maker validation failure contains unsupported fields: "
            + ", ".join(unexpected)
        )
    timestamp = _normalized_timestamp(
        required_text(evidence, "timestamp", "timestamp"),
        "Maker validation failure timestamp",
    )
    remediation_id = required_text(
        evidence,
        "remediationId",
        "remediationId",
    ).upper()
    contract = MAKER_VALIDATION_REMEDIATIONS.get(remediation_id)
    if contract is None:
        raise WorkdayConnectContractError(
            "Maker validation remediationId must be WD-E2E-006."
        )
    scenario_name = required_text(evidence, "scenarioName", "scenarioName")
    affected_domain = required_text(
        evidence,
        "affectedDomain",
        "affectedDomain",
    )
    result = {
        "remediationId": remediation_id,
        "failureCategory": contract["failureCategory"],
        "failureSurface": contract["failureSurface"],
        "timestamp": timestamp,
        "remediation": contract["remediation"],
        "scenarioName": scenario_name,
        "affectedDomain": affected_domain,
    }
    return result


def validate_agent_binding_evidence(
    state: Mapping[str, Any],
    evidence: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(evidence, Mapping):
        raise WorkdayConnectContractError(
            "Agent binding evidence must contain a JSON object."
        )
    allowed = {
        "environmentId",
        "botId",
        "makerUsername",
        "connectionBinding",
        "workdayTopics",
    }
    unexpected = sorted(set(evidence) - allowed)
    if unexpected:
        raise WorkdayConnectContractError(
            "Agent binding evidence contains unsupported fields: "
            + ", ".join(unexpected)
        )
    scope = state.get("scope") or {}
    agent = scope.get("agent") or {}
    expected_environment = required_text(
        scope,
        "environmentId",
        "Workday environment ID",
    )
    expected_bot = required_text(agent, "botId", "Workday agent bot ID")
    observed_environment = required_text(
        evidence,
        "environmentId",
        "Verified environment ID",
    )
    observed_bot = required_text(
        evidence,
        "botId",
        "Verified agent bot ID",
    )
    if observed_environment.casefold() != expected_environment.casefold():
        raise WorkdayConnectContractError(
            "Agent binding verification targeted a different environment."
        )
    if observed_bot.casefold() != expected_bot.casefold():
        raise WorkdayConnectContractError(
            "Agent binding verification targeted a different agent."
        )
    expected_maker = required_text(
        (state.get("operators") or {}).get("powerPlatformMaker") or {},
        "username",
        "Recorded Power Platform maker",
    )
    observed_maker = required_text(
        evidence,
        "makerUsername",
        "Verified Power Platform maker",
    )
    if observed_maker.casefold() != expected_maker.casefold():
        raise WorkdayConnectContractError(
            "Agent binding verification used a different Power Platform maker."
        )
    connection_binding = evidence.get("connectionBinding")
    if not isinstance(connection_binding, Mapping):
        raise WorkdayConnectContractError(
            "Agent binding evidence must contain the maker-confirmed native Workday connection."
        )
    attachment_allowed = {
        "outcome",
        "botId",
        "connectionId",
        "authenticationMode",
    }
    attachment_unexpected = sorted(
        set(connection_binding) - attachment_allowed
    )
    if attachment_unexpected:
        raise WorkdayConnectContractError(
            "Workday connection binding evidence contains unsupported fields: "
            + ", ".join(attachment_unexpected)
        )
    if connection_binding.get("outcome") != "maker-confirmed":
        raise WorkdayConnectContractError(
            "Workday connection binding must be explicitly confirmed by the maker."
        )
    attachment_bot = required_text(
        connection_binding,
        "botId",
        "Workday connection binding agent bot ID",
    )
    if attachment_bot.casefold() != expected_bot.casefold():
        raise WorkdayConnectContractError(
            "Workday connection binding confirmation targeted a different agent."
        )
    if (
        connection_binding.get("authenticationMode") != "end-user"
    ):
        raise WorkdayConnectContractError(
            "Native Workday connections must use end-user authentication."
        )
    connection_id = required_text(connection_binding, "connectionId", "Workday connection ID")
    connections = state["phases"]["connections"]
    physical = next((
        record for record in reversed(connections.get("evidence") or [])
        if record.get("action") == "physical-connections-verified"
    ), {})
    if connection_id != (physical.get("connectionIds") or {}).get("workday"):
        raise WorkdayConnectContractError(
            "Native Workday binding must use the live connection verified during Connections."
        )
    topics = evidence.get("workdayTopics")
    if not isinstance(topics, Mapping):
        raise WorkdayConnectContractError(
            "Agent binding evidence must contain Workday topic verification."
        )
    expected_count = topics.get("expected")
    verified_count = topics.get("verified")
    active_count = topics.get("active")
    diagnostics = topics.get("blockingDiagnostics")
    if (
        not isinstance(expected_count, int)
        or isinstance(expected_count, bool)
        or expected_count <= 0
        or not isinstance(verified_count, int)
        or isinstance(verified_count, bool)
        or not isinstance(active_count, int)
        or isinstance(active_count, bool)
        or verified_count != expected_count
        or active_count != expected_count
        or not isinstance(diagnostics, list)
        or any(not isinstance(diagnostic, Mapping) for diagnostic in diagnostics)
    ):
        raise WorkdayConnectContractError(
            "Every mapped Workday topic must be active and verified, and "
            "reported topic diagnostics must be structured."
        )
    return {
        "environmentId": observed_environment,
        "botId": observed_bot,
        "makerUsername": observed_maker,
        "connectionBinding": {
            "outcome": "maker-confirmed",
            "botId": attachment_bot,
            "connectionId": connection_id,
            "authenticationMode": "end-user",
        },
        "workdayTopics": {
            "expected": expected_count,
            "verified": verified_count,
            "active": active_count,
            "blockingDiagnostics": [
                dict(diagnostic) for diagnostic in diagnostics
            ],
        },
    }
