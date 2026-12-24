# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Atomic persisted-state operations for the Workday connect lifecycle."""

from __future__ import annotations

from contextlib import contextmanager
import copy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any, Callable, Iterator, Mapping
import uuid

from workday_connect_model import (
    ADMINISTRATOR_PARTIAL_FIELDS,
    ADMINISTRATOR_PHASES,
    ADMINISTRATOR_REQUIRED_FIELDS,
    ADMINISTRATOR_SUBSTAGES,
    LEGACY_PHASE_ROWS as LEGACY_PHASE_ROWS,
    LIFECYCLE_EVENT_TYPES,
    LIFECYCLE_JOURNAL_MAX_EVENTS,
    LIFECYCLE_OUTCOMES,
    PHASE_BY_ID,
    PHASE_DEFINITIONS,
    PHASE_REQUIRED_ACTIONS,
    STATE_SCHEMA_VERSION,
    TARGET_IDENTITY_FIELDS,
    TARGET_REALMS,
    PhaseStatus,
    WorkdayConnectModelError,
    canonical_plan,
    default_administrator_state,
    default_state,
    environment_id_key,
    lifecycle_status,
    next_phase_summary,
    plan_hash,
    progress_text,
    synchronize_active_target,
    target_state_from_active,
    template_mode_matches_scope,
    utc_now,
    validate_state,
)
from workday_connect_migrations import (
    WorkdayConnectMigrationError,
    migrate_state,
)
from workday_connect_mode import is_non_hybrid, validate_mode_record
from workday_connect_state_policy import (
    blocker_category as _blocker_category,
    discard_legacy_workday_admin_authorization,
    foundation_matches_current_entra as _foundation_matches_current_entra,
    has_confirmed_application_id_uri,
    invalidate_after_phase as _invalidate_after_phase,
    invalidate_from_phase as _invalidate_from_phase,
    normalize_lifecycle_history,
    reset_phase as _reset_phase,
    reopen_unconfirmed_application_id_uri,
    tenant_foundation_from_state as _tenant_foundation_from_state,
)
CONFIG_PATH = Path(".local/connect/workday-da/config.json")

_PREFLIGHT_SCOPE_KEYS = {
    "agent",
    "architecture",
    "dataverseUrl",
    "environmentId",
    "packageFlavor",
    "ring",
    "vertical",
}
_ENTRA_SCOPE_KEYS = {"entraTenantId", "workdayTenant"}
_ENTRA_IDENTIFIER_KEYS = {
    "entraAppId",
    "entraAppObjectId",
    "entraServicePrincipalId",
    "entraAppIdUri",
    "microsoftEntraIdentifier",
    "entraLoginUrl",
    "replyUrl",
    "workdaySamlEntityId",
    "scopeGuid",
    "signingCertificate",
}
_WORKDAY_IDENTIFIER_KEYS = {"oauthClientId"}
_OPERATOR_PHASES = {
    "powerPlatformMaker": "preflight",
    "entraAdmin": "entra",
    "workdayAdmin": "workday-admin",
}
_LIFECYCLE_TARGET_SCOPE_KEYS = {
    "agent",
    "dataverseUrl",
    "environmentId",
    "entraTenantId",
    "workdayTenant",
}
def _project_target_into_active_state(
    state: dict[str, Any],
    target: Mapping[str, Any],
) -> None:
    for field in (
        "status",
        "scope",
        "operators",
        "lifecycle",
        "phases",
    ):
        state[field] = copy.deepcopy(target[field])


_REMEDIATION_ID_RE = re.compile(r"^WD-E2E-\d{3}$")
class WorkdayConnectStoreError(RuntimeError):
    """Raised when Workday connect state cannot be persisted safely."""


class WorkdayConnectPlanChangedError(WorkdayConnectStoreError):
    """Raised when an approved plan no longer matches the current plan."""


def _is_runtime_creation_progress(
    plan: Mapping[str, Any],
    approved_plan: Mapping[str, Any] | None,
    approved_hash: str | None,
) -> bool:
    """Allow newly assigned IDs only within an unchanged approved runtime scope."""
    if not isinstance(approved_plan, Mapping):
        return False
    if plan_hash(approved_plan) != approved_hash:
        return False
    current = canonical_plan(plan)
    approved = canonical_plan(approved_plan)
    if current["phase"] != "runtime" or approved["phase"] != "runtime":
        return False
    current_authorization = current.get("delegatedAuthorization")
    approved_authorization = approved.get("delegatedAuthorization")
    if not isinstance(current_authorization, Mapping) or not isinstance(
        approved_authorization, Mapping
    ):
        return False
    if current_authorization.get("teamId") is not None and not current_authorization.get(
        "authorizationId"
    ):
        return False
    authorization = dict(current_authorization)
    changed = False
    for key in ("authorizationId", "teamId"):
        value = authorization.get(key)
        if approved_authorization.get(key) is None and value is not None:
            if not isinstance(value, str):
                return False
            try:
                uuid.UUID(value)
            except ValueError:
                return False
            authorization[key] = None
            changed = True
    current["delegatedAuthorization"] = authorization
    return changed and plan_hash(current) == approved_hash


def _remediation_id(blocker: Mapping[str, Any] | None) -> str:
    if not blocker:
        return ""
    value = str(blocker.get("remediationId") or "").strip().upper()
    return value if _REMEDIATION_ID_RE.fullmatch(value) else ""


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _phase_active_segment_ms(
    state: Mapping[str, Any],
    phase_id: str,
) -> int:
    lifecycle = state.get("lifecycle") or {}
    started = _parse_timestamp(
        (lifecycle.get("activePhaseStartedAt") or {}).get(phase_id)
    )
    finished = _parse_timestamp(utc_now())
    if started is None or finished is None:
        return 0
    return max(0, int((finished - started).total_seconds() * 1000))


def _phase_total_duration_ms(
    state: Mapping[str, Any],
    phase_id: str,
) -> int:
    lifecycle = state.get("lifecycle") or {}
    paused_duration = max(
        0,
        int(
            (lifecycle.get("phaseDurationsMs") or {}).get(phase_id)
            or 0
        ),
    )
    return paused_duration + _phase_active_segment_ms(state, phase_id)


def _append_lifecycle_event(
    state: dict[str, Any],
    event: str,
    *,
    phase: str = "",
    outcome: str = "",
    blocker_category: str = "",
    remediation_id: str = "",
    duration_ms: int = 0,
    increment_retry: bool = False,
    increment_resume: bool = False,
) -> dict[str, Any]:
    if event not in LIFECYCLE_EVENT_TYPES:
        raise WorkdayConnectStoreError(
            f"Unknown Workday lifecycle event: {event}."
        )
    if phase not in {"", *PHASE_BY_ID}:
        raise WorkdayConnectStoreError(
            f"Unknown Workday lifecycle event phase: {phase}."
        )
    if outcome not in LIFECYCLE_OUTCOMES:
        raise WorkdayConnectStoreError(
            f"Unknown Workday lifecycle event outcome: {outcome}."
        )
    lifecycle = state["lifecycle"]
    if increment_retry:
        lifecycle["retryCount"] += 1
    if increment_resume:
        lifecycle["resumeCount"] += 1
    journal = lifecycle["journal"]
    sequence = int(journal[-1]["sequence"]) + 1 if journal else 1
    timestamp = utc_now()
    record = {
        "sequence": sequence,
        "correlationId": lifecycle["correlationId"],
        "event": event,
        "phase": phase,
        "outcome": outcome,
        "blockerCategory": blocker_category,
        "remediationId": remediation_id,
        "durationMs": max(0, int(duration_ms)),
        "retryCount": lifecycle["retryCount"],
        "resumeCount": lifecycle["resumeCount"],
        "timestamp": timestamp,
    }
    attempts = lifecycle.setdefault("stepAttempts", {})
    if phase:
        if phase not in attempts:
            complete_history = (
                not journal
                or journal[0]["sequence"] == 1
                or any(
                    item["correlationId"] == lifecycle["correlationId"]
                    and item["event"] == "invoked"
                    for item in journal
                )
            )
            attempts[phase] = (
                sum(
                    item["phase"] == phase
                    and item["correlationId"] == lifecycle["correlationId"]
                    and item["event"] in {"phase-started", "phase-resumed"}
                    for item in journal
                )
                if complete_history else None
            )
        if event in {"phase-started", "phase-resumed"}:
            if attempts[phase] is not None:
                attempts[phase] += 1
    record["stepAttempt"] = int(attempts.get(phase) or 0)
    if phase:
        active_starts = lifecycle["activePhaseStartedAt"]
        phase_durations = lifecycle["phaseDurationsMs"]
        if event in {"phase-started", "phase-resumed"}:
            active_starts[phase] = timestamp
        elif event == "phase-paused":
            phase_durations[phase] += record["durationMs"]
            active_starts[phase] = None
        elif event == "phase-completed":
            phase_durations[phase] = record["durationMs"]
            active_starts[phase] = None
    journal.append(record)
    lifecycle["journal"] = journal[-LIFECYCLE_JOURNAL_MAX_EVENTS:]
    marker = f"{event}|{phase}"
    if marker not in lifecycle["eventMarkers"]:
        lifecycle["eventMarkers"].append(marker)
    return record


def _has_lifecycle_event(
    state: Mapping[str, Any],
    event: str,
    phase: str,
) -> bool:
    lifecycle = state.get("lifecycle") or {}
    return f"{event}|{phase}" in (lifecycle.get("eventMarkers") or [])


def _current_phase_id(state: Mapping[str, Any]) -> str:
    phases = state.get("phases") or {}
    for definition in PHASE_DEFINITIONS:
        phase_id = definition.identifier.value
        if (phases.get(phase_id) or {}).get("status") != PhaseStatus.COMPLETE.value:
            return phase_id
    return ""


def _target_scope_changed(
    state: Mapping[str, Any],
    values: Mapping[str, Any],
    changed_keys: set[str],
) -> bool:
    scope = state.get("scope") or {}
    for key in changed_keys & _LIFECYCLE_TARGET_SCOPE_KEYS:
        previous = scope.get(key)
        if previous in (None, "", (), [], {}):
            continue
        if key == "agent":
            previous_agent = previous if isinstance(previous, Mapping) else {}
            next_value = values.get(key)
            next_agent = next_value if isinstance(next_value, Mapping) else {}
            previous_identity = (
                str(previous_agent.get("slug") or "").casefold(),
                str(previous_agent.get("botId") or "").casefold(),
                str(previous_agent.get("schemaName") or "").casefold(),
            )
            next_identity = (
                str(next_agent.get("slug") or "").casefold(),
                str(next_agent.get("botId") or "").casefold(),
                str(next_agent.get("schemaName") or "").casefold(),
            )
            if previous_identity != next_identity:
                return True
            continue
        return True
    return False


def _rotate_lifecycle(state: dict[str, Any]) -> None:
    lifecycle = state["lifecycle"]
    was_invoked = _has_lifecycle_event(state, "invoked", "")
    has_progress = bool(lifecycle["journal"]) or any(
        phase["status"] != PhaseStatus.PENDING.value
        for phase in state["phases"].values()
    )
    if state.get("status") != "ready" and has_progress:
        _append_lifecycle_event(
            state,
            "abandoned",
            phase=_current_phase_id(state),
            outcome="cancelled",
        )
    lifecycle["correlationId"] = str(uuid.uuid4())
    lifecycle["startedAt"] = utc_now()
    lifecycle["retryCount"] = 0
    lifecycle["resumeCount"] = 0
    lifecycle["stepAttempts"] = {phase_id: 0 for phase_id in PHASE_BY_ID}
    lifecycle["phaseDurationsMs"] = {
        phase_id: 0 for phase_id in PHASE_BY_ID
    }
    lifecycle["activePhaseStartedAt"] = {
        phase_id: None for phase_id in PHASE_BY_ID
    }
    lifecycle["eventMarkers"] = []
    if was_invoked:
        _append_lifecycle_event(state, "invoked")


def _reopen_unconfirmed_workday_administrator(state: dict[str, Any]) -> None:
    phase = (state.get("phases") or {}).get("workday-admin") or {}
    reuse = next(
        (
            record
            for record in reversed(phase.get("evidence") or [])
            if isinstance(record, Mapping)
            and record.get("action") == "tenant-foundation-reused"
        ),
        {},
    )
    if reuse.get("provenance") != "stored-tenant-foundation":
        return
    _invalidate_from_phase(state, "workday-admin")
    state["status"] = "in-progress"
    if "deploymentStatus" in state:
        state["deploymentStatus"] = "partially-configured"
    state["updatedAt"] = utc_now()


def _normalize_current_state(
    document: Mapping[str, Any],
) -> dict[str, Any]:
    state = copy.deepcopy(dict(document))
    discard_legacy_workday_admin_authorization(state)
    normalize_lifecycle_history(state)
    _reopen_unconfirmed_workday_administrator(state)
    reopen_unconfirmed_application_id_uri(state, state.get("identifiers") or {})
    targets = state.get("targets")
    if isinstance(targets, dict):
        for target in targets.values():
            if isinstance(target, dict):
                normalize_lifecycle_history(target)
                _reopen_unconfirmed_workday_administrator(target)
                reopen_unconfirmed_application_id_uri(
                    target, state.get("identifiers") or {}
                )
    synchronize_active_target(state)
    return state


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkdayConnectStoreError(
            f"Workday connect state could not be read: {path}: {exc}"
        ) from exc
    if not isinstance(document, dict):
        raise WorkdayConnectStoreError(
            f"Workday connect state must contain an object: {path}"
        )
    return document


def _atomic_write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(document, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


@contextmanager
def _file_lock(path: Path, timeout: float) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b"\0")
        stream.flush()
    deadline = time.monotonic() + timeout
    locked = False
    try:
        while not locked:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    raise WorkdayConnectStoreError(
                        "Another /connect workday session is updating state. "
                        "Wait for it to finish, then retry."
                    )
                time.sleep(0.05)
        yield
    finally:
        if locked:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()



def _clear_maker_validation_evidence(phase: dict[str, Any]) -> None:
    phase["completedActions"] = [
        action
        for action in phase.get("completedActions") or []
        if action not in {"maker-smoke-test", "signed-in-scenario"}
    ]
    phase["evidence"] = [
        record
        for record in phase.get("evidence") or []
        if record.get("action") not in {"maker-smoke-test", "signed-in-scenario"}
    ]


def _transition_phase_state(
    state: dict[str, Any],
    phase_id: str,
    status: str,
    *,
    blocker: Mapping[str, Any] | None = None,
    invalidate_downstream: bool = True,
) -> None:
    definition = PHASE_BY_ID[phase_id]
    prerequisite = definition.prerequisite
    if status == PhaseStatus.COMPLETE.value and prerequisite:
        prerequisite_status = state["phases"][prerequisite.value]["status"]
        if prerequisite_status != PhaseStatus.COMPLETE.value:
            raise WorkdayConnectStoreError(
                f"Complete '{prerequisite.value}' before '{phase_id}'."
            )
    phase = state["phases"][phase_id]
    if (
        invalidate_downstream
        and phase["status"] == PhaseStatus.COMPLETE.value
        and status != PhaseStatus.COMPLETE.value
    ):
        _invalidate_after_phase(state, phase_id)
    if status == PhaseStatus.COMPLETE.value:
        required = PHASE_REQUIRED_ACTIONS[phase_id]
        completed = set(phase["completedActions"])
        evidence_actions = {
            str(record.get("action") or "") for record in phase["evidence"]
        }
        missing = sorted((required - completed) | (required - evidence_actions))
        if missing:
            raise WorkdayConnectStoreError(
                f"Phase '{phase_id}' is missing required verified actions: "
                + ", ".join(missing)
                + "."
            )
        if phase_id in ADMINISTRATOR_PHASES:
            administrator = phase["administrator"]
            administrator["substage"] = "evidence-validated"
            administrator["invalidFields"] = []
            administrator["updatedAt"] = utc_now()
    previous_status = phase["status"]
    if phase_id == "preflight":
        phase.pop("addressRecovery", None)
    phase["status"] = status
    phase["blocker"] = dict(blocker) if blocker else None
    phase["updatedAt"] = utc_now()
    if status == PhaseStatus.BLOCKED.value:
        if previous_status == PhaseStatus.PENDING.value:
            _append_lifecycle_event(state, "phase-started", phase=phase_id)
            previous_status = PhaseStatus.ACTIVE.value
        if previous_status == PhaseStatus.ACTIVE.value:
            _append_lifecycle_event(
                state,
                "phase-paused",
                phase=phase_id,
                outcome="blocked",
                duration_ms=_phase_active_segment_ms(state, phase_id),
            )
        _append_lifecycle_event(
            state,
            "blocked",
            phase=phase_id,
            outcome="blocked",
            blocker_category=_blocker_category(blocker),
            remediation_id=_remediation_id(blocker),
        )
    elif (
        status == PhaseStatus.ACTIVE.value
        and previous_status == PhaseStatus.BLOCKED.value
    ):
        _append_lifecycle_event(
            state,
            "phase-resumed",
            phase=phase_id,
            increment_retry=True,
            increment_resume=True,
        )
    elif (
        status == PhaseStatus.ACTIVE.value
        and previous_status != PhaseStatus.ACTIVE.value
    ):
        _append_lifecycle_event(state, "phase-started", phase=phase_id)
    elif (
        status == PhaseStatus.COMPLETE.value
        and previous_status != PhaseStatus.COMPLETE.value
    ):
        _append_lifecycle_event(
            state,
            "phase-completed",
            phase=phase_id,
            outcome="success",
            duration_ms=_phase_total_duration_ms(state, phase_id),
        )
        if all(
            item["status"] == PhaseStatus.COMPLETE.value
            for item in state["phases"].values()
        ):
            _append_lifecycle_event(state, "completed", outcome="success")


def _block_validation_state(
    state: dict[str, Any],
    *,
    phase_id: str,
    error_type: str,
    message: str,
    customer_remediation: str,
    remediation_id: str,
) -> None:
    reached_owner = False
    for definition in PHASE_DEFINITIONS:
        current_id = definition.identifier.value
        if current_id == phase_id:
            reached_owner = True
        if not reached_owner:
            continue
        current = state["phases"][current_id]
        current["validationProfiles"] = {}
        if current_id == phase_id:
            profile_blocker = {
                "operation": "readiness-validation",
                "errorType": error_type,
                "message": message,
                "remediation": customer_remediation,
                **(
                    {"remediationId": remediation_id}
                    if remediation_id
                    else {}
                ),
            }
            _transition_phase_state(
                state,
                current_id,
                PhaseStatus.BLOCKED.value,
                blocker=profile_blocker,
                invalidate_downstream=False,
            )
        else:
            if current_id == "maker-validation":
                _clear_maker_validation_evidence(current)
            current["status"] = PhaseStatus.PENDING.value
            current["blocker"] = None
        current["updatedAt"] = utc_now()
    state["status"] = "in-progress"


def _legacy_validation_input_fingerprint(
    state: Mapping[str, Any],
    profile_name: str,
) -> str:
    from workday_connect_readiness_policy import PROFILE_POLICIES

    legacy_phase_order = (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
        "employee-validation",
    )
    policy = PROFILE_POLICIES.get(profile_name)
    policy_phase = (
        "employee-validation"
        if policy is not None and policy.phase_id == "maker-validation"
        else (policy.phase_id if policy is not None else "")
    )
    phases = state.get("phases") or {}
    phase_inputs = {}
    for phase_id in legacy_phase_order:
        phase = phases.get(phase_id) or {}
        status = phase.get("status")
        required_phase = (
            "maker-validation"
            if phase_id == "employee-validation"
            else phase_id
        )
        if (
            phase_id == policy_phase
            and PHASE_REQUIRED_ACTIONS[required_phase]
            <= set(phase.get("completedActions") or [])
            and phase.get("blocker") is None
        ):
            status = "complete"
        phase_inputs[phase_id] = {
            "status": status,
            "completedActions": list(
                phase.get("completedActions") or []
            ),
            "approvedPlanHash": phase.get("approvedPlanHash"),
            "approvedPlan": phase.get("approvedPlan"),
            "evidence": list(phase.get("evidence") or []),
            "administrator": phase.get("administrator"),
            "employeeTestAttempt": phase.get("employeeTestAttempt"),
        }
    operators = state.get("operators") or {}
    payload = {
        "profile": profile_name,
        "scope": state.get("scope") or {},
        "identifiers": state.get("identifiers") or {},
        "endpoints": state.get("endpoints") or {},
        "powerPlatformMaker": operators.get("powerPlatformMaker") or {},
        "tenantFoundation": state.get("tenantFoundation"),
        "phases": phase_inputs,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _refresh_migrated_profile_fingerprints(
    workspace_root: Path,
    source: Mapping[str, Any],
    migrated: dict[str, Any],
) -> None:
    from workday_connect_flightcheck import (
        effective_validation_state,
        validation_input_fingerprint,
    )

    def projected_state(
        base: Mapping[str, Any],
        target: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        projected = copy.deepcopy(dict(base))
        if target is not None:
            _project_target_into_active_state(projected, target)
        return projected

    def refresh_profiles(
        source_state: Mapping[str, Any],
        migrated_state: Mapping[str, Any],
        source_phases: Mapping[str, Any],
        migrated_phases: Mapping[str, Any],
    ) -> None:
        legacy_effective = effective_validation_state(
            workspace_root,
            source_state,
        )
        current_effective = effective_validation_state(
            workspace_root,
            migrated_state,
        )
        for phase_id, current_phase in migrated_phases.items():
            if not isinstance(current_phase, dict):
                continue
            legacy_phase_id = (
                "employee-validation"
                if phase_id == "maker-validation"
                else phase_id
            )
            legacy_phase = source_phases.get(legacy_phase_id)
            if not isinstance(legacy_phase, Mapping):
                continue
            legacy_profiles = legacy_phase.get("validationProfiles")
            current_profiles = current_phase.get("validationProfiles")
            if not isinstance(legacy_profiles, Mapping) or not isinstance(
                current_profiles,
                dict,
            ):
                continue
            for profile_name, current_summary in current_profiles.items():
                legacy_summary = legacy_profiles.get(profile_name)
                if not isinstance(legacy_summary, Mapping) or not isinstance(
                    current_summary,
                    dict,
                ):
                    continue
                source_profile = str(
                    legacy_summary.get("sourceProfile") or profile_name
                )
                if legacy_summary.get(
                    "inputFingerprint"
                ) != _legacy_validation_input_fingerprint(
                    legacy_effective,
                    source_profile,
                ):
                    continue
                current_summary["inputFingerprint"] = (
                    validation_input_fingerprint(
                        current_effective,
                        source_profile,
                    )
                )

    source_phases = source.get("phases")
    migrated_phases = migrated.get("phases")
    if isinstance(source_phases, Mapping) and isinstance(
        migrated_phases,
        Mapping,
    ):
        refresh_profiles(
            source,
            migrated,
            source_phases,
            migrated_phases,
        )

    synchronize_active_target(migrated)
    active_realm = str(migrated.get("activeTargetRealm") or "")
    source_targets = source.get("targets")
    migrated_targets = migrated.get("targets")
    if not isinstance(source_targets, Mapping) or not isinstance(
        migrated_targets,
        Mapping,
    ):
        return
    for realm, current_target in migrated_targets.items():
        if realm == active_realm or not isinstance(current_target, dict):
            continue
        legacy_target = source_targets.get(realm)
        if not isinstance(legacy_target, Mapping):
            continue
        legacy_phases = legacy_target.get("phases")
        current_phases = current_target.get("phases")
        if not isinstance(legacy_phases, Mapping) or not isinstance(
            current_phases,
            Mapping,
        ):
            continue
        refresh_profiles(
            projected_state(source, legacy_target),
            projected_state(migrated, current_target),
            legacy_phases,
            current_phases,
        )


def _upgrade_or_migrate_state(
    document: Mapping[str, Any],
    workspace_root: Path,
) -> dict[str, Any]:
    try:
        state = _normalize_current_state(migrate_state(document))
        _refresh_migrated_profile_fingerprints(
            workspace_root,
            document,
            state,
        )
        return validate_state(state)
    except (WorkdayConnectMigrationError, WorkdayConnectModelError) as exc:
        raise WorkdayConnectStoreError(
            "The persisted Workday state could not be migrated safely. "
            "Review config.pre-v12.json before retrying. "
            f"{exc}"
        ) from exc


def _scope_invalidation_phase(changed_keys: set[str]) -> str:
    if changed_keys & _PREFLIGHT_SCOPE_KEYS:
        return "preflight"
    if changed_keys and changed_keys <= _ENTRA_SCOPE_KEYS:
        return "entra"
    return "preflight"


def _section_invalidation_phase(
    section: str,
    changed_keys: set[str],
) -> str | None:
    if not changed_keys:
        return None
    if section == "scope":
        return _scope_invalidation_phase(changed_keys)
    if section == "identifiers":
        if changed_keys & _ENTRA_IDENTIFIER_KEYS:
            return "entra"
        if changed_keys <= _WORKDAY_IDENTIFIER_KEYS:
            return "workday-admin"
        return "entra"
    if section == "endpoints":
        return "workday-admin"
    if section == "operators":
        phases = {_OPERATOR_PHASES.get(key, "preflight") for key in changed_keys}
        return min(
            phases,
            key=lambda phase_id: next(
                index
                for index, definition in enumerate(PHASE_DEFINITIONS)
                if definition.identifier.value == phase_id
            ),
        )
    return None


def _record_target_discovery_in_state(
    state: dict[str, Any],
    realm: str,
    identity: Mapping[str, Any],
    ring: str,
) -> None:
    if not identity["environmentUrl"] and not is_non_hybrid(state):
        raise WorkdayConnectStoreError(
            "Workday target discovery must contain complete non-secret identity evidence."
        )
    existing = state["targets"].get(realm)
    same_target = (
        isinstance(existing, Mapping)
        and all(
            str((existing.get("identity") or {}).get(key) or "").casefold()
            == str(identity[key]).casefold()
            for key in TARGET_IDENTITY_FIELDS
        )
    )
    if same_target:
        target = copy.deepcopy(dict(existing))
        target["identity"] = copy.deepcopy(dict(identity))
        target["discoveredAt"] = utc_now()
        target["provenance"] = "agentbuilder-realm-discovery"
        if target["deploymentStatus"] != "ready":
            target["deploymentStatus"] = "detected"
        target["updatedAt"] = utc_now()
        target["scope"].update(
            {
                "environmentId": identity["environmentId"],
                "dataverseUrl": identity["environmentUrl"],
                "entraTenantId": identity["tenantId"],
                "ring": ring,
                "agent": {
                    "slug": identity["agentSlug"],
                    "botId": identity["agentId"],
                    "schemaName": identity["agentSchemaName"],
                },
            }
        )
        state["targets"][realm] = target
        if state["activeTargetRealm"] == realm:
            _project_target_into_active_state(state, target)
        return

    target_state = default_state()
    current_scope = state.get("scope") or {}
    target_state["scope"] = {
        key: copy.deepcopy(value)
        for key, value in current_scope.items()
        if key
        in {
            "architecture",
            "packageFlavor",
            "vertical",
            "workdayTenant",
        }
    }
    target_state["scope"].update(
        {
            "environmentId": identity["environmentId"],
            "dataverseUrl": identity["environmentUrl"],
            "entraTenantId": identity["tenantId"],
            "ring": ring,
            "agent": {
                "slug": identity["agentSlug"],
                "botId": identity["agentId"],
                "schemaName": identity["agentSchemaName"],
            },
        }
    )
    maker = (state.get("operators") or {}).get("powerPlatformMaker")
    target_state["operators"] = (
        {"powerPlatformMaker": copy.deepcopy(maker)}
        if isinstance(maker, Mapping)
        else {}
    )
    target_state["updatedAt"] = utc_now()
    state["targets"][realm] = target_state_from_active(
        target_state,
        realm,
        identity=identity,
        deployment_status="detected",
        discovered_at=utc_now(),
        provenance="agentbuilder-realm-discovery",
    )
    if state["activeTargetRealm"] == realm:
        _project_target_into_active_state(state, state["targets"][realm])


def _initialize_promoted_target_from_foundation_in_state(
    state: dict[str, Any],
) -> bool:
    realm = state["activeTargetRealm"]
    if realm == "dev":
        return False
    foundation = state.get("tenantFoundation")
    if not isinstance(foundation, Mapping):
        return False
    if not has_confirmed_application_id_uri(
        foundation, foundation.get("identifiers") or {}
    ):
        raise WorkdayConnectStoreError(
            "Confirm the Application ID URI on the existing Workday Entra "
            "handoff before reusing this legacy tenant foundation. Keep "
            "the existing identifiers unchanged."
        )
    target = state["targets"].get(realm)
    identity = (
        target.get("identity")
        if isinstance(target, Mapping)
        and isinstance(target.get("identity"), Mapping)
        else {}
    )
    if (
        str(identity.get("tenantId") or "").casefold()
        != str(
            (foundation.get("scope") or {}).get("entraTenantId") or ""
        ).casefold()
        or not _foundation_matches_current_entra(state, foundation)
    ):
        raise WorkdayConnectStoreError(
            "The promoted target does not match the recorded Workday "
            "tenant foundation."
        )
    if (
        state.get("identifiers") != foundation.get("identifiers")
        or state.get("endpoints") != foundation.get("endpoints")
    ):
        raise WorkdayConnectStoreError(
            "The recorded Workday tenant foundation changed before "
            "the promoted target could be initialized."
        )
    already_initialized = all(
        state["phases"][phase_id]["status"]
        == PhaseStatus.COMPLETE.value
        for phase_id in ("preflight", "entra", "workday-admin")
    )
    if already_initialized:
        return True

    preflight = state["phases"]["preflight"]
    _reset_phase(preflight)
    preflight["status"] = PhaseStatus.COMPLETE.value
    preflight["completedActions"] = ["verify-target"]
    preflight["evidence"] = [
        {
            "action": "verify-target",
            "outcome": "verified",
            "realm": realm,
            "provenance": "agentbuilder-realm-discovery",
            "capturedAt": utc_now(),
        }
    ]
    preflight["updatedAt"] = utc_now()

    snapshots = foundation.get("phases") or {}
    for phase_id in ("entra", "workday-admin"):
        snapshot = snapshots.get(phase_id)
        if not isinstance(snapshot, Mapping):
            raise WorkdayConnectStoreError(
                "The recorded Workday tenant foundation is missing "
                f"{phase_id} evidence."
            )
        phase = state["phases"][phase_id]
        _reset_phase(phase)
        phase["status"] = PhaseStatus.COMPLETE.value
        phase["completedActions"] = copy.deepcopy(
            list(snapshot.get("completedActions") or [])
        )
        phase["evidence"] = copy.deepcopy(
            list(snapshot.get("evidence") or [])
        )
        phase["evidence"].append(
            {
                "action": "tenant-foundation-reused",
                "outcome": "verified",
                "realm": realm,
                "provenance": "verified-promoted-target",
                "foundationCapturedAt": foundation["capturedAt"],
                "capturedAt": utc_now(),
            }
        )
        administrator = snapshot.get("administrator")
        phase["administrator"] = (
            copy.deepcopy(dict(administrator))
            if isinstance(administrator, Mapping)
            else default_administrator_state()
        )
        phase["administrator"]["substage"] = "evidence-validated"
        phase["administrator"]["invalidFields"] = []
        phase["administrator"]["updatedAt"] = utc_now()
        phase["updatedAt"] = utc_now()
    return True



class WorkdayConnectStore:
    """Own the single durable Workday connect state file."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        lock_timeout: float = 5.0,
        event_sink: (
            Callable[[Mapping[str, Any], Mapping[str, Any]], None] | None
        ) = None,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.config_path = self.workspace_root / CONFIG_PATH
        self.lock_path = self.config_path.with_name("state.lock")
        self.migration_lock_path = self.config_path.with_name(
            "flightcheck-migration.lock"
        )
        self.maker_validation_lock_path = self.config_path.with_name(
            "maker-validation.lock"
        )
        self.operation_lock_path = self.config_path.with_name(
            "operation.lock"
        )
        self.backup_path = self.config_path.with_name(
            f"config.pre-v{STATE_SCHEMA_VERSION}.json"
        )
        self.lock_timeout = lock_timeout
        self.event_sink = event_sink

    def _ensure_migration_backup(
        self,
        existing: Mapping[str, Any],
    ) -> None:
        backup_valid = False
        if self.backup_path.exists():
            try:
                backup = _read_json(self.backup_path)
                backup_valid = backup == dict(existing)
            except WorkdayConnectStoreError:
                backup_valid = False
        if not backup_valid:
            _atomic_write_json(self.backup_path, existing)

    def _refresh_validation_profile_fingerprints(
        self,
        state: dict[str, Any],
    ) -> None:
        from workday_connect_flightcheck import (
            effective_validation_state,
            validation_input_fingerprint,
        )

        effective_state = effective_validation_state(
            self.workspace_root,
            state,
        )
        for phase in state["phases"].values():
            for profile_name, summary in phase[
                "validationProfiles"
            ].items():
                summary["inputFingerprint"] = (
                    validation_input_fingerprint(
                        effective_state,
                        str(
                            summary.get("sourceProfile")
                            or profile_name
                        ),
                    )
                )

    @contextmanager
    def migration_guard(self) -> Iterator[None]:
        lock = _file_lock(self.migration_lock_path, self.lock_timeout)
        try:
            lock.__enter__()
        except WorkdayConnectStoreError as exc:
            exc.profile_blocker_persisted = True
            raise
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    @contextmanager
    def maker_validation_guard(self) -> Iterator[None]:
        lock = _file_lock(
            self.maker_validation_lock_path,
            self.lock_timeout,
        )
        try:
            lock.__enter__()
        except WorkdayConnectStoreError as exc:
            exc.profile_blocker_persisted = True
            raise
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    @contextmanager
    def operation_guard(self) -> Iterator[None]:
        lock = _file_lock(self.operation_lock_path, self.lock_timeout)
        try:
            lock.__enter__()
        except WorkdayConnectStoreError as exc:
            exc.profile_blocker_persisted = True
            raise
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    def initialize(self) -> dict[str, Any]:
        with _file_lock(self.lock_path, self.lock_timeout):
            existing = _read_json(self.config_path)
            if not existing:
                state = default_state()
                _atomic_write_json(self.config_path, state)
                return state
            if existing.get("schemaVersion") == STATE_SCHEMA_VERSION:
                state = _normalize_current_state(existing)
                validate_state(state)
                if state != existing:
                    _atomic_write_json(self.config_path, state)
                return state
            self._ensure_migration_backup(existing)
            state = _upgrade_or_migrate_state(
                existing,
                self.workspace_root,
            )
            _atomic_write_json(self.config_path, state)
            return state

    def load(self) -> dict[str, Any]:
        if not self.config_path.exists():
            return self.initialize()
        current = _read_json(self.config_path)
        if current.get("schemaVersion") != STATE_SCHEMA_VERSION:
            return self.initialize()
        normalized = _normalize_current_state(current)
        if normalized != current:
            return self.initialize()
        return validate_state(normalized)

    def _mutate(self, mutation) -> dict[str, Any]:
        new_events: list[dict[str, Any]] = []
        with _file_lock(self.lock_path, self.lock_timeout):
            current = _read_json(self.config_path)
            if not current:
                current = default_state()
            elif current.get("schemaVersion") != STATE_SCHEMA_VERSION:
                self._ensure_migration_backup(current)
                current = _upgrade_or_migrate_state(
                    current,
                    self.workspace_root,
                )
            else:
                current = _normalize_current_state(current)
            state = copy.deepcopy(validate_state(current))
            journal = state["lifecycle"]["journal"]
            previous_sequence = int(journal[-1]["sequence"]) if journal else 0
            mutation(state)
            state["status"] = lifecycle_status(state["phases"])
            state["updatedAt"] = utc_now()
            synchronize_active_target(state)
            validate_state(state)
            _atomic_write_json(self.config_path, state)
            new_events = [
                copy.deepcopy(record)
                for record in state["lifecycle"]["journal"]
                if int(record["sequence"]) > previous_sequence
            ]
        self._publish_events(state, new_events)
        return state

    def _publish_events(
        self,
        state: Mapping[str, Any],
        events: list[Mapping[str, Any]],
    ) -> None:
        if self.event_sink is None:
            return
        for event in events:
            try:
                self.event_sink(state, event)
            except Exception:  # noqa: BLE001 - telemetry cannot break lifecycle
                continue

    def record_lifecycle_event(
        self,
        event: str,
        *,
        phase: str = "",
        outcome: str = "",
        blocker_category: str = "",
        remediation_id: str = "",
        duration_ms: int = 0,
        once_per_lifecycle: bool = False,
    ) -> dict[str, Any]:
        def mutation(state: dict[str, Any]) -> None:
            if (
                once_per_lifecycle
                and _has_lifecycle_event(state, event, phase)
            ):
                return
            _append_lifecycle_event(
                state,
                event,
                phase=phase,
                outcome=outcome,
                blocker_category=blocker_category,
                remediation_id=remediation_id,
                duration_ms=duration_ms,
            )

        return self._mutate(mutation)

    def merge_section(
        self,
        section: str,
        values: Mapping[str, Any],
        *,
        verified_phase: str | None = None,
    ) -> dict[str, Any]:
        if section not in {"scope", "identifiers", "endpoints", "operators"}:
            raise WorkdayConnectStoreError(
                f"Unsupported Workday state section: {section}."
            )
        if not isinstance(values, Mapping):
            raise WorkdayConnectStoreError(
                f"Workday state section '{section}' must be an object."
            )
        if verified_phase is not None and verified_phase not in PHASE_BY_ID:
            raise WorkdayConnectStoreError(
                f"Unknown verified Workday phase: {verified_phase}."
            )

        def mutation(state: dict[str, Any]) -> None:
            changed_keys = {
                key for key, value in values.items() if state[section].get(key) != value
            }
            if (
                section == "scope"
                and "environmentId" in changed_keys
                and environment_id_key(state[section].get("environmentId"))
                == environment_id_key(values["environmentId"])
            ):
                changed_keys.remove("environmentId")
            invalidation_phase = _section_invalidation_phase(
                section,
                changed_keys,
            )
            if (
                section == "scope"
                and _target_scope_changed(state, values, changed_keys)
            ):
                _rotate_lifecycle(state)
            if (
                section == "scope" and state.get("activeTargetRealm") == "dev"
                and changed_keys & {"agent", "environmentId", "entraTenantId", "ring"}
            ):
                state.pop("templateMode", None)
            if invalidation_phase:
                if verified_phase == invalidation_phase:
                    _invalidate_after_phase(state, invalidation_phase)
                else:
                    _invalidate_from_phase(state, invalidation_phase)
            if (
                (section == "scope" and "workdayTenant" in changed_keys)
                or (
                    section == "identifiers"
                    and bool(changed_keys & _WORKDAY_IDENTIFIER_KEYS)
                )
                or (section == "endpoints" and bool(changed_keys))
            ):
                state["tenantFoundation"] = None
            state[section].update(dict(values))
            if section == "operators":
                phases = {
                    _OPERATOR_PHASES.get(key, "preflight")
                    for key in changed_keys
                }
                for definition in PHASE_DEFINITIONS:
                    phase_id = definition.identifier.value
                    if (
                        phase_id in phases
                        and not _has_lifecycle_event(
                            state,
                            "roles-attested",
                            phase_id,
                        )
                    ):
                        _append_lifecycle_event(
                            state,
                            "roles-attested",
                            phase=phase_id,
                            outcome="success",
                        )

        return self._mutate(mutation)

    def record_template_mode(self, evidence: Mapping[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy(dict(evidence))
        validate_mode_record(record)

        def mutation(state: dict[str, Any]) -> None:
            state["templateMode"] = record

        return self._mutate(mutation)

    def require_supported_template_mode(self, *, phase_id: str | None = None) -> None:
        state = self.load()
        record = state.get("templateMode") or {}
        mode = record.get("mode")
        if mode is None:
            return
        if mode in {"hybrid", "non-hybrid"} and "topicSchemas" not in record:
            message = (
                "Saved template mode requires a fresh Dev system-topic inspection. "
                "Retry Workday Preflight for the same selected Development agent."
            )
        elif mode in {"hybrid", "non-hybrid"}:
            dev_scope = (
                state["scope"] if state["activeTargetRealm"] == "dev"
                else (state["targets"].get("dev") or {}).get("scope", {})
            )
            matches = template_mode_matches_scope(record, dev_scope)
            if matches and mode == "hybrid":
                return
            if matches and mode == "non-hybrid":
                from workday_connect_mode import validate_native_mode_target, WorkdayConnectModeError

                maker = (state.get("operators") or {}).get("powerPlatformMaker") or {}
                try:
                    validate_native_mode_target(
                        record, dev_scope if phase_id is None else state["scope"],
                        realm="dev" if phase_id is None else state["activeTargetRealm"],
                        maker_username=str(maker.get("username") or ""), dev_scope=dev_scope,
                        target_identity=(state["targets"].get(state["activeTargetRealm"]) or {}).get("identity"),
                    )
                except WorkdayConnectModeError as exc:
                    error = WorkdayConnectStoreError(str(exc))
                    error.suppress_blocker_persistence = True
                    raise error from exc
                else:
                    return
            message = (
                "Saved template mode belongs to a different Dev target. "
                "Retry Workday Preflight for the selected Development agent."
            )
        else:
            message = (
                "Dev template mode could not be established. Retry Workday Preflight."
                if mode == "unknown" else
                "The saved Workday template mode is not supported."
            )
        error = WorkdayConnectStoreError(
            message
        )
        error.suppress_blocker_persistence = True
        raise error

    def record_target_discovery(
        self,
        realm: str,
        identity: Mapping[str, Any],
        *,
        ring: str,
    ) -> dict[str, Any]:
        if realm not in TARGET_REALMS:
            raise WorkdayConnectStoreError(
                f"Unknown Workday target realm: {realm!r}."
            )
        if (
            not isinstance(identity, Mapping)
            or set(identity) != TARGET_IDENTITY_FIELDS
            or any(
                not isinstance(value, str) or (
                    not value and key != "environmentUrl"
                )
                for key, value in identity.items()
            )
        ):
            raise WorkdayConnectStoreError(
                "Workday target discovery must contain complete non-secret "
                "identity evidence."
            )
        if ring not in {"prod", "preprod", "test"}:
            raise WorkdayConnectStoreError(
                f"Unsupported Power Platform ring: {ring!r}."
            )

        def mutation(state: dict[str, Any]) -> None:
            _record_target_discovery_in_state(
                state,
                realm,
                identity,
                ring,
            )

        return self._mutate(mutation)

    def record_and_initialize_promoted_target(
        self,
        realm: str,
        identity: Mapping[str, Any],
        *,
        ring: str,
    ) -> tuple[dict[str, Any], bool]:
        """Atomically record, activate, and initialize a promoted target."""
        if realm not in {"test", "prod"}:
            raise WorkdayConnectStoreError(
                "Only Test or Prod can be initialized as promoted targets."
            )
        if (
            not isinstance(identity, Mapping)
            or set(identity) != TARGET_IDENTITY_FIELDS
            or any(
                not isinstance(value, str) or (
                    not value and key != "environmentUrl"
                )
                for key, value in identity.items()
            )
        ):
            raise WorkdayConnectStoreError(
                "Workday target discovery must contain complete non-secret "
                "identity evidence."
            )
        if ring not in {"prod", "preprod", "test"}:
            raise WorkdayConnectStoreError(
                f"Unsupported Power Platform ring: {ring!r}."
            )
        reused = False

        def mutation(state: dict[str, Any]) -> None:
            nonlocal reused
            _record_target_discovery_in_state(
                state,
                realm,
                identity,
                ring,
            )
            state["activeTargetRealm"] = realm
            _project_target_into_active_state(state, state["targets"][realm])
            reused = _initialize_promoted_target_from_foundation_in_state(
                state
            )

        state = self._mutate(mutation)
        return state, reused

    def activate_target(self, realm: str) -> dict[str, Any]:
        if realm not in TARGET_REALMS:
            raise WorkdayConnectStoreError(
                f"Unknown Workday target realm: {realm!r}."
            )

        def mutation(state: dict[str, Any]) -> None:
            target = state["targets"].get(realm)
            if not isinstance(target, Mapping):
                raise WorkdayConnectStoreError(
                    f"Workday target realm '{realm}' has not been discovered."
                )
            state["activeTargetRealm"] = realm
            _project_target_into_active_state(state, target)

        return self._mutate(mutation)

    def record_administrator_progress(
        self,
        phase_id: str,
        substage: str,
        *,
        valid_fields: Mapping[str, Any] | None = None,
        invalid_fields: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        if phase_id not in ADMINISTRATOR_PHASES:
            raise WorkdayConnectStoreError(
                "Administrator progress is supported only for Entra and "
                "Workday administrator phases."
            )
        if substage not in ADMINISTRATOR_SUBSTAGES:
            raise WorkdayConnectStoreError(
                f"Unknown administrator substage: {substage}."
            )
        safe_fields = dict(valid_fields or {})
        unsupported = sorted(
            set(safe_fields) - ADMINISTRATOR_PARTIAL_FIELDS[phase_id]
        )
        if unsupported:
            raise WorkdayConnectStoreError(
                "Administrator evidence contains unsupported fields: "
                + ", ".join(unsupported)
            )
        requested_invalid = list(invalid_fields or [])
        if any(not isinstance(field, str) for field in requested_invalid):
            raise WorkdayConnectStoreError(
                "Administrator invalid fields must contain field names."
            )
        invalid_unsupported = sorted(
            set(requested_invalid) - ADMINISTRATOR_PARTIAL_FIELDS[phase_id]
        )
        if invalid_unsupported:
            raise WorkdayConnectStoreError(
                "Administrator invalid fields contain unsupported names: "
                + ", ".join(invalid_unsupported)
            )

        def mutation(state: dict[str, Any]) -> None:
            definition = PHASE_BY_ID[phase_id]
            prerequisite = definition.prerequisite
            if (
                prerequisite is not None
                and state["phases"][prerequisite.value]["status"]
                != PhaseStatus.COMPLETE.value
            ):
                raise WorkdayConnectStoreError(
                    f"Complete '{prerequisite.value}' before recording "
                    f"'{phase_id}' administrator progress."
                )
            phase = state["phases"][phase_id]
            administrator = phase["administrator"]
            current_index = ADMINISTRATOR_SUBSTAGES.index(
                administrator["substage"]
            )
            requested_index = ADMINISTRATOR_SUBSTAGES.index(substage)
            if requested_index not in {current_index, current_index + 1}:
                raise WorkdayConnectStoreError(
                    "Administrator substages cannot move backward or skip "
                    "the supported sequence. Invalidate the affected phase "
                    "before restarting its handoff."
                )
            if substage == "evidence-validated" and (
                phase["status"] != PhaseStatus.COMPLETE.value
            ):
                raise WorkdayConnectStoreError(
                    "Complete the administrator phase before marking its "
                    "evidence validated."
                )
            incoming = copy.deepcopy(safe_fields)
            partial = administrator["partialEvidence"]
            if phase_id == "entra":
                if any(
                    key in incoming
                    and key in partial
                    and incoming[key] != partial[key]
                    for key in ("applicationId", "selectedDirectoryId")
                ):
                    partial.clear()
                retained_checks = partial.get("entraChecks") or {}
                if (
                    {"applicationIdUri", "entraChecks"}
                    & set(administrator["invalidFields"])
                    or partial.get("applicationIdUri")
                    != (retained_checks.get("applicationIdUri") or {}).get("observedValue")
                ):
                    retained_checks.pop("applicationIdUri", None)
                if isinstance(incoming.get("entraChecks"), Mapping):
                    incoming["entraChecks"] = {
                        **(partial.get("entraChecks") or {}),
                        **incoming["entraChecks"],
                    }
            partial.update(incoming)
            for field in requested_invalid:
                administrator["partialEvidence"].pop(field, None)
            outstanding = list(requested_invalid)
            if phase_id == "entra":
                checks = partial.get("entraChecks") or {}
                uri_check = checks.get("applicationIdUri") or {}
                uri_invalid = (
                    "applicationIdUri" in requested_invalid
                    or (
                        "applicationIdUri" in administrator["invalidFields"]
                        and "applicationIdUri" not in incoming
                    )
                )
                if (
                    uri_invalid
                    or (
                        uri_check
                        and (
                            not partial.get("applicationIdUri")
                            or partial["applicationIdUri"]
                            != uri_check.get("observedValue")
                        )
                    )
                ):
                    checks.pop("applicationIdUri", None)
                if uri_invalid:
                    outstanding.append("applicationIdUri")
            administrator["invalidFields"] = list(dict.fromkeys(outstanding))
            administrator["substage"] = substage
            administrator["updatedAt"] = utc_now()
            if phase["status"] in {
                PhaseStatus.PENDING.value,
                PhaseStatus.BLOCKED.value,
            }:
                previous_status = phase["status"]
                phase["status"] = PhaseStatus.ACTIVE.value
                phase["blocker"] = None
                phase["updatedAt"] = utc_now()
                if previous_status == PhaseStatus.BLOCKED.value:
                    _append_lifecycle_event(
                        state,
                        "phase-resumed",
                        phase=phase_id,
                        increment_retry=True,
                        increment_resume=True,
                    )
                else:
                    _append_lifecycle_event(
                        state,
                        "phase-started",
                        phase=phase_id,
                    )

        return self._mutate(mutation)

    def record_operator_credential_store(
        self,
        operator_key: str,
        credential_store: str,
        status: str,
    ) -> dict[str, Any]:
        if operator_key not in _OPERATOR_PHASES:
            raise WorkdayConnectStoreError(
                f"Unknown Workday operator: {operator_key}."
            )
        if not credential_store.strip() or not status.strip():
            raise WorkdayConnectStoreError(
                "Credential store name and status are required."
            )

        def mutation(state: dict[str, Any]) -> None:
            operator = state["operators"].get(operator_key)
            if not isinstance(operator, Mapping):
                raise WorkdayConnectStoreError(
                    f"Workday operator '{operator_key}' is not recorded."
                )
            credential_stores = dict(operator.get("credentialStores") or {})
            credential_stores[credential_store] = status
            state["operators"][operator_key] = {
                **dict(operator),
                "credentialStores": credential_stores,
            }

        return self._mutate(mutation)

    def capture_tenant_foundation(self) -> dict[str, Any]:
        """Persist reusable Entra and Workday tenant configuration evidence."""

        def mutation(state: dict[str, Any]) -> None:
            foundation = _tenant_foundation_from_state(state)
            if foundation is None:
                raise WorkdayConnectStoreError(
                    "Complete Entra and Workday administrator verification "
                    "before capturing reusable tenant configuration."
                )
            state["tenantFoundation"] = foundation

        return self._mutate(mutation)

    def initialize_promoted_target_from_foundation(
        self,
    ) -> tuple[dict[str, Any], bool]:
        """Start a promoted target after verified tenant setup phases."""
        reused = False

        def mutation(state: dict[str, Any]) -> None:
            nonlocal reused
            reused = _initialize_promoted_target_from_foundation_in_state(
                state
            )

        state = self._mutate(mutation)
        return state, reused

    def record_preflight_checks(
        self,
        checks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Persist local compatibility results without discarding target work."""
        def mutation(state: dict[str, Any]) -> None:
            state["phases"]["preflight"]["prerequisiteChecks"] = copy.deepcopy(checks)
            blocked = [check for check in checks if check["status"] == "blocked"]
            phase_id = next(
                (
                    definition.identifier.value
                    for definition in PHASE_DEFINITIONS
                    if state["phases"][definition.identifier.value]["status"]
                    != PhaseStatus.COMPLETE.value
                ),
                PHASE_DEFINITIONS[-1].identifier.value,
            )
            phase = state["phases"][phase_id]
            previous = phase.get("blocker") or {}
            is_prerequisite_blocker = (
                previous.get("errorType") == "WorkdayConnectPrerequisiteError"
            )
            if blocked:
                _transition_phase_state(
                    state, phase_id, PhaseStatus.BLOCKED.value,
                    blocker={
                        "operation": "preflight",
                        "errorType": "WorkdayConnectPrerequisiteError",
                        "message": "; ".join(check["name"] for check in blocked),
                        "details": {"verificationChecks": copy.deepcopy(checks)},
                        "resumeStatus": (
                            previous["resumeStatus"] if is_prerequisite_blocker
                            else phase["status"]
                        ),
                        "previousBlocker": copy.deepcopy(
                            previous.get("previousBlocker") if is_prerequisite_blocker
                            else phase.get("blocker")
                        ),
                    },
                    invalidate_downstream=False,
                )
            elif is_prerequisite_blocker:
                _transition_phase_state(
                    state, phase_id, previous["resumeStatus"],
                    blocker=previous.get("previousBlocker"),
                    invalidate_downstream=False,
                )

        return self._mutate(mutation)

    def record_address_recovery(
        self,
        blocker: Mapping[str, Any],
        *,
        maker_username: str | None = None,
    ) -> bool:
        recorded = False

        def mutation(state: dict[str, Any]) -> None:
            nonlocal recorded
            phase = state["phases"]["preflight"]
            previous = phase.get("addressRecovery") or {}
            recovery = blocker.get("targetRecovery") or previous.get("targetRecovery")
            scope = state["scope"]
            maker = state["operators"].get("powerPlatformMaker") or {}
            if (
                phase["status"] != PhaseStatus.COMPLETE.value
                or state["activeTargetRealm"] != "dev"
                or not isinstance(recovery, Mapping)
                or recovery.get("kind") != "dataverse-address-refresh"
                or not maker.get("username")
                or (
                    maker_username
                    and maker_username.casefold() != str(maker["username"]).casefold()
                )
                or not environment_id_key(scope.get("environmentId"))
                or environment_id_key(scope.get("environmentId"))
                != environment_id_key(recovery.get("environmentId"))
                or any(
                    not expected or str(actual or "").casefold() != str(expected).casefold()
                    for actual, expected in (
                        (recovery.get("agentId"), (scope.get("agent") or {}).get("botId")),
                        (recovery.get("tenantId"), scope.get("entraTenantId")),
                        (maker.get("tenantId"), scope.get("entraTenantId")),
                        (recovery.get("makerUsername") or maker["username"], maker["username"]),
                        (recovery.get("ring"), scope.get("ring")),
                    )
                )
            ):
                return
            phase["addressRecovery"] = {
                **copy.deepcopy(dict(blocker)),
                "targetRecovery": {
                    **dict(recovery),
                    "ring": str(scope["ring"]).casefold(),
                    "makerUsername": maker["username"],
                },
                "remediation": (
                    "Refresh the saved Dataverse address for the same Development "
                    "target and maker, then retry Preflight."
                ),
            }
            _append_lifecycle_event(
                state, "blocked", phase="preflight", outcome="blocked",
                blocker_category="state",
            )
            recorded = True

        self._mutate(mutation)
        return recorded

    def require_address_recovery_resolved(self) -> None:
        recovery = self.load()["phases"]["preflight"].get("addressRecovery")
        if recovery:
            error = WorkdayConnectStoreError(
                "Run repair-dataverse-target and retry Preflight for the same "
                "Development target and maker before continuing."
            )
            error.suppress_blocker_persistence = True
            raise error

    def set_phase_status(
        self,
        phase_id: str,
        status: str,
        *,
        blocker: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if phase_id not in PHASE_BY_ID:
            raise WorkdayConnectStoreError(f"Unknown Workday phase: {phase_id}.")
        if status not in {value.value for value in PhaseStatus}:
            raise WorkdayConnectStoreError(f"Unknown Workday phase status: {status}.")

        def mutation(state: dict[str, Any]) -> None:
            _transition_phase_state(
                state,
                phase_id,
                status,
                blocker=blocker,
            )

        return self._mutate(mutation)

    def complete_action(
        self,
        phase_id: str,
        action: str,
        *,
        evidence: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if phase_id not in PHASE_BY_ID:
            raise WorkdayConnectStoreError(f"Unknown Workday phase: {phase_id}.")
        if not action or not isinstance(action, str):
            raise WorkdayConnectStoreError(
                "Workday completed action must be a non-empty string."
            )

        def mutation(state: dict[str, Any]) -> None:
            prerequisite = PHASE_BY_ID[phase_id].prerequisite
            if (
                prerequisite is not None
                and state["phases"][prerequisite.value]["status"]
                != PhaseStatus.COMPLETE.value
            ):
                raise WorkdayConnectStoreError(
                    f"Complete '{prerequisite.value}' before recording "
                    f"'{phase_id}' evidence."
                )
            phase = state["phases"][phase_id]
            existing_evidence = next(
                (
                    record
                    for record in phase["evidence"]
                    if record.get("action") == action
                ),
                None,
            )
            evidence_changed = evidence is not None and (
                not isinstance(existing_evidence, Mapping)
                or {
                    key: value
                    for key, value in existing_evidence.items()
                    if key not in {"action", "capturedAt"}
                }
                != dict(evidence)
            )
            if (
                action in phase["completedActions"]
                and not evidence_changed
                and evidence is not None
            ):
                return
            if evidence_changed:
                phase["validationProfiles"] = {}
                previous_checks = (existing_evidence or {}).get("checks") or {}
                new_checks = (evidence or {}).get("checks") or {}
                uri_confirmation_only = (
                    phase_id == "entra"
                    and action == "administrator-configuration-verified"
                    and any(
                        record.get("action") == "legacy-application-uri-unconfirmed"
                        for record in phase["evidence"]
                    )
                    and {
                        key: value for key, value in previous_checks.items()
                        if key != "applicationIdUri"
                    } == {
                        key: value for key, value in new_checks.items()
                        if key != "applicationIdUri"
                    }
                    and (new_checks.get("applicationIdUri") or {}).get("observedValue")
                    == state["identifiers"].get("entraAppIdUri")
                )
                if not uri_confirmation_only:
                    _invalidate_after_phase(state, phase_id)
                if phase["status"] == PhaseStatus.COMPLETE.value:
                    _transition_phase_state(
                        state,
                        phase_id,
                        PhaseStatus.ACTIVE.value,
                        invalidate_downstream=False,
                    )
            if action not in phase["completedActions"]:
                phase["completedActions"].append(action)
            if evidence is not None:
                phase["evidence"] = [
                    record
                    for record in phase["evidence"]
                    if record.get("action") != action
                ]
                phase["evidence"].append(
                    {
                        **dict(evidence),
                        "action": action,
                        "capturedAt": utc_now(),
                    }
                )
            previous_status = phase["status"]
            if phase["status"] in {
                PhaseStatus.PENDING.value,
                PhaseStatus.BLOCKED.value,
            }:
                phase["status"] = PhaseStatus.ACTIVE.value
            phase["blocker"] = None
            phase["updatedAt"] = utc_now()
            if previous_status == PhaseStatus.BLOCKED.value:
                _append_lifecycle_event(
                    state,
                    "phase-resumed",
                    phase=phase_id,
                    increment_retry=True,
                    increment_resume=True,
                )
            elif previous_status == PhaseStatus.PENDING.value:
                _append_lifecycle_event(
                    state,
                    "phase-started",
                    phase=phase_id,
                )

        return self._mutate(mutation)

    def record_validation_profile(
        self,
        phase_id: str,
        summary: Mapping[str, Any],
    ) -> dict[str, Any]:
        if phase_id not in PHASE_BY_ID:
            raise WorkdayConnectStoreError(f"Unknown Workday phase: {phase_id}.")
        profile_name = str(summary.get("profile") or "")
        if not profile_name.startswith("workday-da:"):
            raise WorkdayConnectStoreError(
                "Workday validation profile summary is missing its profile."
            )

        def mutation(state: dict[str, Any]) -> None:
            from workday_connect_flightcheck import (
                effective_validation_state,
                validation_input_fingerprint,
            )

            expected_fingerprint = str(
                summary.get("inputFingerprint") or ""
            )
            source_profile = str(
                summary.get("sourceProfile") or profile_name
            )
            current_fingerprint = validation_input_fingerprint(
                effective_validation_state(self.workspace_root, state),
                source_profile,
            )
            if current_fingerprint != expected_fingerprint:
                raise WorkdayConnectStoreError(
                    "Workday lifecycle state changed while readiness "
                    "validation was running. Retry the current operation."
                )
            phase = state["phases"][phase_id]
            if phase["status"] == PhaseStatus.BLOCKED.value:
                phase["status"] = PhaseStatus.ACTIVE.value
                phase["blocker"] = None
                _append_lifecycle_event(
                    state,
                    "phase-resumed",
                    phase=phase_id,
                    increment_retry=True,
                    increment_resume=True,
                )
            persisted_summary = copy.deepcopy(dict(summary))
            persisted_summary["inputFingerprint"] = (
                validation_input_fingerprint(
                    effective_validation_state(self.workspace_root, state),
                    source_profile,
                )
            )
            phase["validationProfiles"][profile_name] = {
                **persisted_summary,
                "validatedAt": utc_now(),
            }
            phase["updatedAt"] = utc_now()

        return self._mutate(mutation)

    def block_validation_profile(
        self,
        phase_id: str,
        profile_name: str,
        *,
        error_type: str,
        message: str,
        customer_remediation: str,
        input_fingerprint: str,
        source_profile: str,
        remediation_id: str = "",
    ) -> dict[str, Any]:
        if phase_id not in PHASE_BY_ID:
            raise WorkdayConnectStoreError(f"Unknown Workday phase: {phase_id}.")

        def mutation(state: dict[str, Any]) -> None:
            from workday_connect_flightcheck import (
                effective_validation_state,
                validation_input_fingerprint,
            )

            current_fingerprint = validation_input_fingerprint(
                effective_validation_state(self.workspace_root, state),
                source_profile,
            )
            if current_fingerprint != input_fingerprint:
                raise WorkdayConnectStoreError(
                    "Workday lifecycle state changed while readiness "
                    "validation was running. Retry the current operation."
                )
            _block_validation_state(
                state,
                phase_id=phase_id,
                error_type=error_type,
                message=message,
                customer_remediation=customer_remediation,
                remediation_id=remediation_id,
            )

        return self._mutate(mutation)

    def finalize_maker_validation_success(self) -> dict[str, Any]:
        def mutation(state: dict[str, Any]) -> None:
            phase = state["phases"]["maker-validation"]
            maker_evidence = next(
                (
                    record
                    for record in phase["evidence"]
                    if record.get("action") == "maker-smoke-test"
                ),
                None,
            )
            if not isinstance(maker_evidence, Mapping):
                raise WorkdayConnectStoreError(
                    "Record the successful maker smoke test before completing "
                    "the Workday connection lifecycle."
                )
            _transition_phase_state(
                state,
                "maker-validation",
                PhaseStatus.COMPLETE.value,
                invalidate_downstream=False,
            )
            self._refresh_validation_profile_fingerprints(state)

        return self._mutate(mutation)

    def complete_flightcheck_migration(self) -> dict[str, Any]:
        def mutation(state: dict[str, Any]) -> None:
            phase = state["phases"]["maker-validation"]
            migration = dict(state.get("migration") or {})
            legacy_ready = migration.get("legacyReady") is True
            if legacy_ready and phase["status"] != PhaseStatus.COMPLETE.value:
                raise WorkdayConnectStoreError(
                    "Complete maker validation before accepting the migrated "
                    "Workday Ready state."
                )
            completed_actions = set(phase["completedActions"])
            if (
                phase["status"] != PhaseStatus.COMPLETE.value
                and PHASE_REQUIRED_ACTIONS["maker-validation"]
                <= completed_actions
            ):
                _transition_phase_state(
                    state,
                    "maker-validation",
                    PhaseStatus.COMPLETE.value,
                    invalidate_downstream=False,
                )
            self._refresh_validation_profile_fingerprints(state)
            migration["flightcheckBaselineRequired"] = False
            migration["flightcheckBaselineOutcome"] = (
                "legacy-ready-preserved" if legacy_ready else "accepted"
            )
            migration["flightcheckBaselineAt"] = utc_now()
            state["migration"] = migration

        return self._mutate(mutation)

    def block_flightcheck_migration(
        self,
        phase_id: str,
        *,
        error_type: str,
        message: str,
        customer_remediation: str,
        input_fingerprint: str,
        source_profile: str,
    ) -> dict[str, Any]:
        def mutation(state: dict[str, Any]) -> None:
            from workday_connect_flightcheck import (
                effective_validation_state,
                validation_input_fingerprint,
            )

            current_fingerprint = validation_input_fingerprint(
                effective_validation_state(self.workspace_root, state),
                source_profile,
            )
            if current_fingerprint != input_fingerprint:
                raise WorkdayConnectStoreError(
                    "Workday lifecycle state changed while readiness "
                    "validation was running. Retry the current operation."
                )
            _block_validation_state(
                state,
                phase_id=phase_id,
                error_type=error_type,
                message=message,
                customer_remediation=customer_remediation,
                remediation_id="",
            )
            migration = dict(state.get("migration") or {})
            migration["flightcheckBaselineRequired"] = False
            migration["flightcheckBaselineOutcome"] = "remediation-required"
            migration["flightcheckBaselineAt"] = utc_now()
            state["migration"] = migration

        return self._mutate(mutation)

    def approve_plan(
        self,
        phase_id: str,
        plan: Mapping[str, Any],
    ) -> tuple[dict[str, Any], str]:
        if phase_id not in {"preflight", "connections", "runtime"}:
            raise WorkdayConnectStoreError(
                "Exact apply-plan approval is supported only for package "
                "installation and controller-owned runtime changes."
            )
        if plan.get("phase") != phase_id:
            raise WorkdayConnectStoreError(
                "Workday plan phase does not match the requested phase."
            )
        approved_hash = plan_hash(plan)

        def mutation(state: dict[str, Any]) -> None:
            prerequisite = PHASE_BY_ID[phase_id].prerequisite
            if (
                prerequisite is not None
                and state["phases"][prerequisite.value]["status"]
                != PhaseStatus.COMPLETE.value
            ):
                raise WorkdayConnectStoreError(
                    f"Complete '{prerequisite.value}' before approving '{phase_id}'."
                )
            phase = state["phases"][phase_id]
            previous_status = phase["status"]
            plan_changed = phase.get("approvedPlanHash") != approved_hash
            creation_progress = (
                phase_id == "runtime"
                and plan_changed
                and _is_runtime_creation_progress(
                    plan, phase.get("approvedPlan"), phase.get("approvedPlanHash")
                )
            )
            if (
                phase["status"] == PhaseStatus.COMPLETE.value
                or (plan_changed and not creation_progress)
            ):
                _invalidate_after_phase(state, phase_id)
            if plan_changed and not creation_progress:
                _reset_phase(phase)
            phase["approvedPlan"] = dict(plan)
            phase["approvedPlanHash"] = approved_hash
            phase["status"] = PhaseStatus.ACTIVE.value
            phase["blocker"] = None
            phase["updatedAt"] = utc_now()
            if previous_status == PhaseStatus.BLOCKED.value:
                _append_lifecycle_event(
                    state,
                    "phase-resumed",
                    phase=phase_id,
                    increment_retry=True,
                    increment_resume=True,
                )
            elif previous_status != PhaseStatus.ACTIVE.value:
                _append_lifecycle_event(
                    state,
                    "phase-started",
                    phase=phase_id,
                )

        return self._mutate(mutation), approved_hash

    def verify_plan(
        self,
        phase_id: str,
        current_plan: Mapping[str, Any],
        approved_hash: str,
    ) -> str:
        state = self.load()
        phase = state["phases"].get(phase_id)
        if phase is None:
            raise WorkdayConnectStoreError(f"Unknown Workday phase: {phase_id}.")
        current_hash = plan_hash(current_plan)
        stored_hash = phase.get("approvedPlanHash")
        if stored_hash != approved_hash or (
            current_hash != approved_hash
            and not (
                phase_id == "runtime"
                and _is_runtime_creation_progress(
                    current_plan, phase.get("approvedPlan"), stored_hash
                )
            )
        ):
            raise WorkdayConnectPlanChangedError(
                "The Workday change plan or target changed after approval. "
                "Review and approve the current plan before applying it."
            )
        return approved_hash

    def status(self) -> dict[str, Any]:
        from workday_connect_flightcheck import (
            effective_validation_state,
            validation_input_fingerprint,
        )
        from workday_connect_readiness_policy import required_profiles

        state = self.load()
        address_recovery = state["phases"]["preflight"].get("addressRecovery")
        mode = (state.get("templateMode") or {}).get("mode")
        mode_blocker = (
            {
                "summary": (
                    "Dev template mode could not be established."
                ),
                "nextAction": (
                    "Retry native Preflight for the same selected Development agent."
                ),
            }
            if mode == "unknown" else (
                {
                    "summary": state["templateMode"]["reason"],
                    "nextAction": (
                        "Preserve the existing lifecycle; do not convert saved hybrid progress "
                        "or continue native configuration using that evidence."
                    ),
                }
                if mode == "non-hybrid" and state["templateMode"].get("reason") else None
            )
        )
        if mode in {"hybrid", "non-hybrid"} and "topicSchemas" not in state["templateMode"]:
            mode_blocker = {
                "summary": "Saved template mode requires a fresh Dev system-topic inspection.",
                "nextAction": "Retry Workday Preflight for the same selected Development agent.",
            }
        effective_state = effective_validation_state(
            self.workspace_root,
            state,
        )
        phases = []
        next_phase = None
        for definition in PHASE_DEFINITIONS:
            phase = state["phases"][definition.identifier.value]
            profiles = list(phase["validationProfiles"].values())
            profile_names = {
                str(profile.get("profile") or "") for profile in profiles
            }
            native_connections = mode == "non-hybrid" and definition.identifier.value == "connections"
            required_profile_names = set(required_profiles(state, definition.identifier.value))
            current_profiles = {
                str(profile.get("profile") or ""): profile
                for profile in profiles
            }
            profiles_current = all(
                current_profiles[profile_name].get("inputFingerprint")
                == validation_input_fingerprint(
                    effective_state,
                    str(
                        current_profiles[profile_name].get(
                            "sourceProfile"
                        )
                        or profile_name
                    ),
                )
                for profile_name in required_profile_names
                if profile_name in current_profiles
            )
            readiness_accepted = (
                not address_recovery
                and
                (bool(required_profile_names) or native_connections)
                and
                phase["status"] == PhaseStatus.COMPLETE.value
                and required_profile_names <= profile_names
                and profiles_current
            )
            phase_status = {
                "id": definition.identifier.value,
                "title": definition.title,
                "status": phase["status"],
                "readiness": {
                    "accepted": readiness_accepted,
                    "summary": (
                        f"{definition.title} readiness checks passed."
                        if readiness_accepted
                        else None
                    ),
                    "validatedAt": (
                        max(profile["validatedAt"] for profile in profiles)
                        if profiles
                        else None
                    ),
                    "migrationBaseline": any(
                        profile["migrationBaseline"] for profile in profiles
                    ),
                },
            }
            administrator = phase.get("administrator")
            if isinstance(administrator, Mapping):
                required_fields = set(
                    ADMINISTRATOR_REQUIRED_FIELDS[
                        definition.identifier.value
                    ]
                )
                captured_fields = set(administrator["partialEvidence"])
                if definition.identifier.value == "entra":
                    partial = administrator["partialEvidence"]
                    uri_check = (partial.get("entraChecks") or {}).get(
                        "applicationIdUri"
                    ) or {}
                    if partial.get("applicationIdUri") != uri_check.get("observedValue"):
                        captured_fields.discard("applicationIdUri")
                phase_status["administrator"] = {
                    "substage": administrator["substage"],
                    "capturedFields": sorted(
                        administrator["partialEvidence"]
                    ),
                    "invalidFields": list(
                        administrator["invalidFields"]
                    ),
                    "outstandingFields": sorted(
                        required_fields - captured_fields
                    ),
                }
            phases.append(phase_status)
            if next_phase is None and phase["status"] != PhaseStatus.COMPLETE.value:
                next_phase = definition.identifier.value
        return {
            "schemaVersion": 1,
            "provider": "workday",
            "status": (
                "blocked" if mode_blocker and state["status"] == "ready"
                else state["status"]
            ),
            "activeTargetRealm": state["activeTargetRealm"],
            "targets": [
                {
                    "realm": realm,
                    "status": (
                        state["targets"][realm]["deploymentStatus"]
                        if isinstance(state["targets"][realm], Mapping)
                        else "not-deployed"
                    ),
                    "active": realm == state["activeTargetRealm"],
                }
                for realm in TARGET_REALMS
            ],
            "phases": phases,
            "nextPhaseId": "preflight" if address_recovery else next_phase,
            "nextPhaseSummary": next_phase_summary(state),
            "progressText": progress_text(state),
            "blocker": self._customer_safe_blocker(
                "preflight" if address_recovery else next_phase,
                address_recovery or (
                    state["phases"][next_phase]["blocker"]
                    if next_phase is not None
                    else None
                ),
            ) or mode_blocker,
            **(
                {"templateMode": mode, "continuationBlocked": bool(mode_blocker)}
                if mode_blocker or mode in {"unknown", "non-hybrid"} else {}
            ),
            **(
                {"targetRecovery": dict(address_recovery["targetRecovery"])}
                if address_recovery else {}
            ),
        }

    @staticmethod
    def _customer_safe_blocker(
        phase_id: str | None,
        blocker: Mapping[str, Any] | None,
    ) -> dict[str, Any] | None:
        if not isinstance(blocker, Mapping) or phase_id is None:
            return None
        next_action = str(blocker.get("remediation") or "").strip()
        if not next_action:
            next_action = (
                f"Review the {PHASE_BY_ID[phase_id].title} guidance, correct "
                "the reported issue, and retry this phase."
            )
        return {
            "summary": (
                f"{PHASE_BY_ID[phase_id].title} needs attention before "
                "setup can continue."
            ),
            **({"nextAction": next_action} if next_action else {}),
        }
