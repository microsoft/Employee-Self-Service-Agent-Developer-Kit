# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Runtime and Maker validation evidence contracts for Workday Connect."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from workday_connect_model import WorkdayConnectModelError, load_catalog
from workday_connect_mode import is_non_hybrid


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
        "flowAttachment",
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
    flow_attachment = evidence.get("flowAttachment")
    non_hybrid = is_non_hybrid(state)
    attachment_label = "Workday connection binding" if non_hybrid else "Workday flow attachment"
    if not isinstance(flow_attachment, Mapping):
        raise WorkdayConnectContractError(
            f"Agent binding evidence must contain the maker-confirmed {attachment_label}."
        )
    attachment_allowed = {
        "outcome",
        "botId",
    } | ({"connectionId"} if non_hybrid else {"flowNames", "parameterSharingOutcome"})
    attachment_unexpected = sorted(
        set(flow_attachment) - attachment_allowed
    )
    if attachment_unexpected:
        raise WorkdayConnectContractError(
            f"{attachment_label} evidence contains unsupported fields: "
            + ", ".join(attachment_unexpected)
        )
    if flow_attachment.get("outcome") != "maker-confirmed":
        raise WorkdayConnectContractError(
            f"{attachment_label} must be explicitly confirmed by the maker."
        )
    attachment_bot = required_text(
        flow_attachment,
        "botId",
        f"{attachment_label} agent bot ID",
    )
    if attachment_bot.casefold() != expected_bot.casefold():
        raise WorkdayConnectContractError(
            f"{attachment_label} confirmation targeted a different agent."
        )
    if not non_hybrid and (
        flow_attachment.get("parameterSharingOutcome")
        != "enabled-for-exposed-connections"
    ):
        raise WorkdayConnectContractError(
            "Workday flow attachment must confirm parameter sharing for every "
            "connection exposed by the agent."
        )
    if non_hybrid:
        records = state["phases"]["connections"]["evidence"]
        connection = next(
            (row for row in records if row.get("action") == "physical-connections-verified"),
            {},
        )
        expected_connection = (connection.get("connectionIds") or {}).get("workday")
        connection_id = required_text(
            flow_attachment, "connectionId", "Confirmed Workday connection",
        )
        if (
            not expected_connection
            or connection.get("outcome") != "verified"
            or connection.get("source") != "live-power-platform-discovery"
            or connection_id.casefold() != str(expected_connection).casefold()
        ):
            raise WorkdayConnectContractError(
                "Agent binding must confirm the exact Workday connection verified in Connections."
            )
        attachment_selection = {"connectionId": connection_id}
    else:
        package_flavor = required_text(
            scope,
            "packageFlavor",
            "Workday package flavor",
        )
        package = (load_catalog().get("packages") or {}).get(package_flavor)
        if not isinstance(package, Mapping):
            raise WorkdayConnectContractError(
                f"Unsupported Workday package flavor: {package_flavor}."
            )
        expected_flow_names = {
            str(name)
            for name in package.get("agentConnectionFlowNames") or []
        }
        if not expected_flow_names:
            raise WorkdayConnectContractError(
                "The selected Workday package does not define agent-facing flows."
            )
        supplied_flow_names = flow_attachment.get("flowNames")
        if (
            not isinstance(supplied_flow_names, list)
            or any(
                not isinstance(name, str) or not name
                for name in supplied_flow_names
            )
            or len(supplied_flow_names) != len(expected_flow_names)
            or set(supplied_flow_names) != expected_flow_names
        ):
            raise WorkdayConnectContractError(
                "Workday flow attachment confirmation must name exactly the "
                "reviewed agent-facing Workday flows."
            )
        attachment_selection = {"flowNames": sorted(expected_flow_names)}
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
        "flowAttachment": {
            "outcome": "maker-confirmed",
            "botId": attachment_bot,
            **attachment_selection,
            **({} if non_hybrid else {
                "parameterSharingOutcome": "enabled-for-exposed-connections",
            }),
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
