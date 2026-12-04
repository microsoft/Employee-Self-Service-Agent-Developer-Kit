# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Read-only local compatibility and connection-access probes for Connect."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Mapping

import requests

from agentbuilder import AgentBuilderError
from agentbuilder_object_model import (
    ObjectModelConverterError,
    validate_object_model_runtime,
)
from workday_connect_agent import (
    WorkdayConnectAgentError,
    verify_local_runtime_workspace,
)
from workday_connect_auth import WorkdayConnectIdentityError
from workday_connect_runtime import (
    WorkdayConnectRuntimeError,
    configured_connection_api_version,
    _api_connections,
    _powershell_literal,
)


class PrerequisiteProbeError(RuntimeError):
    """Raised when a bounded local compatibility probe fails."""


def _result(
    check_id: str,
    name: str,
    status: str,
    detail: str,
    impact: str,
    steps: list[str],
    *,
    kind: str = "local",
    commands: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "name": name,
        "status": status,
        "detail": detail,
        "impact": impact,
        "remediation": {
            "kind": kind,
            "steps": steps,
            "commands": commands or [],
            "requiresApproval": (
                kind in {"local", "workspace"} and status in {"blocked", "warning"}
            ),
        },
    }


def _run(
    command: list[str],
    root: Path,
    runner: Callable[..., subprocess.CompletedProcess],
) -> str:
    try:
        completed = runner(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PrerequisiteProbeError(
            f"Could not complete the local compatibility check ({type(exc).__name__})."
        ) from exc
    if completed.returncode != 0:
        raise PrerequisiteProbeError(
            (completed.stderr or completed.stdout or "The local check failed.")[:2000]
        )
    return completed.stdout or ""


def check_prerequisites(
    root: Path,
    state: Mapping[str, Any],
    *,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> list[dict[str, Any]]:
    """Inspect prerequisites without installing, changing profiles, or writing."""
    root = root.resolve()
    scripts = Path(__file__).parent
    checks = []
    try:
        probe = (
            "import sys,json; "
            f"sys.path.insert(0,{str(scripts)!r}); "
            "import agentbuilder,workday_connect_auth; "
            "print(json.dumps({'executable':sys.executable,"
            "'version':list(sys.version_info[:2])}))"
        )
        output = _run(
            [sys.executable, "-c", probe], root, runner,
        )
        identity = json.loads(output)
        if (
            not isinstance(identity, dict)
            or not isinstance(identity.get("executable"), str)
            or identity.get("version") != list(sys.version_info[:2])
            or Path(identity["executable"]).resolve() != Path(sys.executable).resolve()
        ):
            raise PrerequisiteProbeError(
                "The runtime Python does not match the Python running Connect."
            )
    except (PrerequisiteProbeError, ValueError) as exc:
        checks.append(_result(
            "python", "Runtime Python and authentication dependencies", "blocked", str(exc),
            "Native agent and connector operations cannot use Connect's authentication environment.",
            [
                "Activate the same Python environment in this terminal and VS Code, then recheck.",
                "If authentication dependencies are missing, install the kit requirements after approval.",
            ],
            commands=[
                f"& {_powershell_literal(sys.executable)} -m pip install -r "
                f"{_powershell_literal(scripts / 'requirements.txt')}"
            ],
        ))
    else:
        checks.append(_result(
            "python", "Runtime Python and authentication dependencies", "verified",
            f"{sys.executable} can import the authentication helpers.",
            "Runtime uses the same Python environment as Connect.", [],
        ))

    try:
        validate_object_model_runtime()
    except ObjectModelConverterError as exc:
        checks.append(_result(
            "object-model", "Agent serialization runtime", "blocked", str(exc),
            "Local Workday topic conversion and agent wiring cannot run.",
            [
                "Follow setup/README.md to repair Python.NET and a .NET 10 runtime "
                "matching Python's architecture, then restore the pinned Object Model packages.",
                "Recheck after the repair; restart the Python process if a runtime was already loaded.",
            ],
            commands=[
                f"& {_powershell_literal(sys.executable)} "
                f"{_powershell_literal(scripts / 'install_agentbuilder_object_model.py')}"
            ],
        ))
    else:
        checks.append(_result(
            "object-model", "Agent serialization runtime", "verified",
            "Python.NET, the matching .NET runtime and Microsoft assemblies loaded.",
            "The local topic-conversion runtime is available.", [],
        ))

    try:
        verify_local_runtime_workspace(root, state)
    except (WorkdayConnectAgentError, OSError, ValueError) as exc:
        checks.append(_result(
            "workspace", "Selected agent's local runtime components", "blocked", str(exc),
            "Runtime wiring cannot safely identify the selected agent's required topics.",
            [
                "Return to /setup for the same selected agent and repair or refresh its local workspace.",
                "Preserve local edits; confirm before replacing any customized files, then recheck.",
            ],
            kind="workspace",
        ))
    else:
        checks.append(_result(
            "workspace", "Selected agent's local runtime components", "verified",
            "Required topic mappings and YAML match the selected agent and environment.",
            "The local runtime components can be inspected safely.", [],
        ))

    if any(check["status"] == "blocked" for check in checks):
        checks.append(_result(
            "connection-api", "Power Platform connection API access", "pending",
            "Deferred until local prerequisites are repaired.",
            "No extra service sign-in was started while local checks are blocked.",
            ["Repair the local prerequisites, then recheck."], kind="service",
        ))
        return checks
    scope = state["scope"]
    maker = state["operators"]["powerPlatformMaker"]["username"]
    api_version = configured_connection_api_version(root)
    try:
        _api_connections({
            "environmentId": scope["environmentId"],
            "tenantId": scope["entraTenantId"],
            "ring": scope["ring"],
            "maker": maker,
            "agentBuilderApiVersion": api_version,
        })
    except WorkdayConnectIdentityError as exc:
        checks.append(_result(
            "connection-api", "Power Platform connection API access", "blocked", str(exc),
            "Discovery cannot continue under a different or unverifiable identity.",
            [
                f"Retry Microsoft sign-in using the maker selected in Step 1: {maker}.",
                "Keep the same selected environment and tenant; do not create another connection.",
            ],
            kind="sign-in",
        ))
    except (AgentBuilderError, requests.RequestException, OSError, ValueError,
            WorkdayConnectRuntimeError) as exc:
        checks.append(_result(
            "connection-api", "Power Platform connection API access",
            "blocked", str(exc),
            "Native Power Platform connection discovery is unavailable.",
            [
                "Review the reported service, consent or network error with the environment administrator.",
                "Repair native API access, then recheck. "
                "Do not reinstall Python to fix a service-permission error.",
            ],
            kind="service",
        ))
    else:
        checks.append(_result(
            "connection-api", "Power Platform connection API access", "verified",
            "Read-only connection inventory succeeded for the selected maker, tenant and ring.",
            "This verifies discovery access, not that Workday connections already exist.", [],
        ))
    return checks
