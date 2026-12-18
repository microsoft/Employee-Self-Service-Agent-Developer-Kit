# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Project the legacy CA ServiceNow checklist into Connect lifecycle events."""

from __future__ import annotations

import argparse
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import adk_telemetry

_PHASES = (
    ("preflight", "plugin-prerequisites"),
    ("entra", "credential"),
    ("runtime", "topics"),
    ("maker_validation", "test"),
)
_CHECKED_STEP_RE = re.compile(r"^- \[[xX]\]\s+", re.MULTILINE)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    temporary.write_text(
        json.dumps(value, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _paths(root: Path) -> tuple[Path, Path, Path]:
    connect_dir = root / ".local" / "connect" / "servicenow"
    return (
        connect_dir / "steps.md",
        connect_dir / "telemetry.json",
        root / ".local" / "config.json",
    )


def _identity(config_path: Path) -> dict[str, str]:
    config = _read_json(config_path)
    local_dir = config_path.parent
    setup = _read_json(local_dir / "setup" / "config.json")
    environment = setup.get("environment")
    if not isinstance(environment, dict):
        environment = {}
    tenant_cache = _read_json(local_dir / ".tenant_id")
    agent = config.get("agent")
    if not isinstance(agent, dict):
        agent = {}
    environment_type = str(environment.get("type") or "").casefold()
    tenant_id = str(
        config.get("tenantId")
        or tenant_cache.get("tenant_id")
        or ""
    )
    if not tenant_id:
        try:
            tenant_id = (local_dir / ".tenant_id").read_text(
                encoding="utf-8"
            ).strip()
        except OSError:
            pass
    environment_id = str(
            config.get("environmentId")
            or environment.get("id")
            or ""
    )
    if environment_id.casefold().startswith("default-"):
        environment_id = environment_id[len("Default-"):]
    identity = {
        "environment_id": environment_id,
        "environment_url": str(config.get("dataverseEndpoint") or "").rstrip("/"),
        "agent_id": str(agent.get("botId") or ""),
        "validation_realm": str(
            agent.get("realm")
            or ("dev" if environment_type == "developer" else "")
        ),
        "target_ring": str(config.get("ring") or "prod"),
    }
    if tenant_id:
        identity["tenant_id"] = tenant_id
    return identity


def _checked_steps(steps_path: Path) -> int:
    try:
        content = steps_path.read_text(encoding="utf-8")
    except OSError:
        return 0
    return min(len(_CHECKED_STEP_RE.findall(content)), len(_PHASES))


def _emit(
    state: dict[str, Any],
    identity: dict[str, str],
    lifecycle_event: str,
    *,
    phase_index: int | None = None,
    outcome: str = "",
    duration_ms: int = 0,
) -> None:
    state["sequence"] = int(state.get("sequence") or 0) + 1
    phase = ""
    step_id = ""
    step_index = 0
    if phase_index is not None:
        phase, step_id = _PHASES[phase_index]
        step_index = phase_index + 1
    adk_telemetry.emit_connect_lifecycle(
        lifecycle_event,
        connector="servicenow",
        phase=phase,
        outcome=outcome,
        duration_ms=duration_ms,
        resume_count=int(state.get("resume_count") or 0),
        correlation_id=str(state["correlation_id"]),
        step_id=step_id,
        step_index=step_index,
        step_attempt=1,
        flow_version=1,
        event_sequence=int(state["sequence"]),
        event_timestamp=_iso(_now()),
        journey_started_at=str(state["started_at"]),
        environment_id=identity["environment_id"],
        agent_id=identity["agent_id"],
        validation_realm=identity["validation_realm"],
        target_ring=identity["target_ring"],
        tenant_id=identity.get("tenant_id"),
        block=True,
    )


def start(root: Path, *, emit_capability: bool = True) -> dict[str, Any]:
    steps_path, state_path, config_path = _paths(root)
    state = _read_json(state_path)
    identity = _identity(config_path)
    if emit_capability:
        adk_telemetry.emit_capability_use(
            "connect",
            connector="servicenow",
            block=True,
        )

    if _checked_steps(steps_path) == len(_PHASES):
        target_matches = bool(
            state
            and state.get("target_agent_id") == identity["agent_id"]
            and state.get("target_environment_url") == identity["environment_url"]
        )
        if state and not state.get("completed") and target_matches:
            return sync(root)
        return state

    observed = _checked_steps(steps_path)
    if (
        state
        and not state.get("completed")
        and observed >= int(state.get("completed_steps") or 0)
    ):
        phase_started = datetime.fromisoformat(str(state["phase_started_at"]))
        state["phase_elapsed_ms"] = int(
            state.get("phase_elapsed_ms") or 0
        ) + max(0, int((_now() - phase_started).total_seconds() * 1000))
        state["resume_count"] = int(state.get("resume_count") or 0) + 1
        state["phase_started_at"] = _iso(_now())
        current = min(
            int(state.get("completed_steps") or 0),
            len(_PHASES) - 1,
        )
        _emit(state, identity, "phase_resumed", phase_index=current)
        _write_json(state_path, state)
        return state

    started = _now()
    state = {
        "correlation_id": str(uuid.uuid4()),
        "started_at": _iso(started),
        "sequence": 0,
        "resume_count": 0,
        "completed_steps": observed,
        "phase_started_at": _iso(started),
        "phase_elapsed_ms": 0,
        "completed": False,
        "target_agent_id": identity["agent_id"],
        "target_environment_url": identity["environment_url"],
    }
    _emit(state, identity, "invoked")
    _emit(state, identity, "phase_started", phase_index=observed)
    _write_json(state_path, state)
    return state


def sync(root: Path) -> dict[str, Any]:
    steps_path, state_path, config_path = _paths(root)
    state = _read_json(state_path)
    if not state or state.get("completed"):
        return state

    identity = _identity(config_path)
    completed = int(state.get("completed_steps") or 0)
    observed = _checked_steps(steps_path)
    while completed < observed:
        phase_started = datetime.fromisoformat(str(state["phase_started_at"]))
        duration_ms = int(state.get("phase_elapsed_ms") or 0) + max(
            0,
            int((_now() - phase_started).total_seconds() * 1000),
        )
        _emit(
            state,
            identity,
            "phase_completed",
            phase_index=completed,
            outcome="success",
            duration_ms=duration_ms,
        )
        completed += 1
        state["completed_steps"] = completed
        if completed < len(_PHASES):
            state["phase_started_at"] = _iso(_now())
            state["phase_elapsed_ms"] = 0
            _emit(state, identity, "phase_started", phase_index=completed)

    if completed == len(_PHASES):
        journey_started = datetime.fromisoformat(str(state["started_at"]))
        duration_ms = max(
            0,
            int((_now() - journey_started).total_seconds() * 1000),
        )
        _emit(
            state,
            identity,
            "completed",
            outcome="success",
            duration_ms=duration_ms,
        )
        state["completed"] = True
    _write_json(state_path, state)
    return state


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("capability", "start", "sync"))
    parser.add_argument("--connector", choices=("servicenow",), required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--no-capability", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "capability":
            adk_telemetry.emit_capability_use(
                "connect",
                connector=args.connector,
                defer_delivery=True,
            )
            adk_telemetry.flush_deferred(timeout=5.0)
        elif args.action == "start":
            start(args.root, emit_capability=not args.no_capability)
        else:
            sync(args.root)
    except Exception:  # noqa: BLE001 - telemetry must never fail Connect
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
