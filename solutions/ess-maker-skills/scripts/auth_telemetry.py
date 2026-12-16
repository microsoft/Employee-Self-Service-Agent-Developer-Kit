# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Bounded, fail-open outcomes for shared Setup/Connect authentication paths."""

from __future__ import annotations

import json
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Callable, Iterator, Mapping

_ATTEMPT: ContextVar[dict | None] = ContextVar("adk_auth_attempt", default=None)
_ATTRIBUTION: ContextVar[
    Mapping[str, str] | Callable[[], Mapping[str, str]] | None
] = ContextVar("adk_auth_attribution", default=None)
_ERROR_CATEGORIES = {
    "invalid_grant": "authentication",
    "invalid_client": "authentication",
    "interaction_required": "authentication",
    "login_required": "authentication",
    "consent_required": "consent",
    "access_denied": "permissions",
    "authorization_declined": "permissions",
}
_SCRIPT_CAPABILITIES = {
    "analytics_pointer.py": "analytics",
    "backup_template_configs.py": "backup_template_configs",
    "connect_servicenow_da.py": "connect",
    "discover.py": "discover",
    "discover_dataverse_platform.py": "discover",
    "discover_inventory.py": "discover",
    "evaluation_deployment.py": "evaluation_update",
    "evaluation_runs.py": "evaluation_validate",
    "fetch_and_setup.py": "setup",
    "flightcheck_setup.py": "setup",
    "flow_run_inspect.py": "workflow_test",
    "list_environments.py": "setup",
    "publish.py": "publishing",
    "push.py": "push",
    "reconcile_setup_agent.py": "setup",
    "restore_template_configs.py": "restore_template_configs",
    "setup.py": "setup",
    "setup_alm_export.py": "setup",
    "setup_alm_import.py": "setup",
    "setup_existing_da.py": "setup",
    "setup_mos_starter.py": "setup",
    "topic_test.py": "topic_test",
    "workday_connect.py": "connect",
    "workday_connect_agent.py": "connect",
    "workday_connect_preflight.py": "connect",
    "workday_connect_realms.py": "connect",
    "workday_connect_runtime.py": "connect",
}
_CA_SERVICENOW_STEPS = (
    "plugin-prerequisites",
    "credential",
    "topics",
    "test",
)


def _ca_connect_attribution() -> dict[str, str]:
    try:
        if Path(sys.argv[0]).name.casefold() != "fetch_and_setup.py":
            return {}
        path = (
            Path.cwd()
            / ".local"
            / "connect"
            / "servicenow"
            / "telemetry.json"
        )
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or state.get("completed"):
            return {}
        completed = min(
            max(0, int(state.get("completed_steps") or 0)),
            len(_CA_SERVICENOW_STEPS) - 1,
        )
        return {
            "adk_capability": "connect",
            "connector": "servicenow",
            "correlation_id": str(state.get("correlation_id") or ""),
            "step_id": _CA_SERVICENOW_STEPS[completed],
        }
    except Exception:  # noqa: BLE001 - auth must not depend on telemetry state
        return {}


def _process_attribution() -> dict[str, str]:
    entry_point = Path(sys.argv[0])
    script = entry_point.name.casefold()
    parents = {part.casefold() for part in entry_point.parts}
    capability = _SCRIPT_CAPABILITIES.get(script, "")
    connector = (
        "servicenow"
        if script in {"connect_servicenow_da.py", "servicenow_connect_realms.py"}
        else "workday"
        if script.startswith("workday_connect")
        else ""
    )
    if script == "topic_authoring.py" and len(sys.argv) > 1:
        operation = str(sys.argv[1]).strip().casefold()
        capability = {
            "create": "topic_create",
            "update": "topic_update",
            "delete": "topic_delete",
        }.get(operation, "")
    if script == "cli.py" and "flightcheck" in parents:
        capability = "flightcheck"
    if script == "cli.py" and "planner" in parents:
        capability = "planner"
    attribution = {
        "adk_capability": capability,
        "connector": connector,
        "correlation_id": "",
        "step_id": "",
        "validation_realm": "",
        "target_ring": "",
    }
    attribution.update(_ca_connect_attribution())
    return attribution


def _current_attribution() -> dict[str, str]:
    attribution = _process_attribution()
    bound = _ATTRIBUTION.get()
    if bound is None:
        return attribution
    try:
        values = bound() if callable(bound) else bound
    except Exception:  # noqa: BLE001 - attribution must not affect auth
        return attribution
    for key in attribution:
        value = values.get(key)
        if value:
            attribution[key] = str(value)
    return attribution


@contextmanager
def auth_context(
    *,
    adk_capability: str = "",
    connector: str = "",
    correlation_id: str = "",
    step_id: str = "",
    validation_realm: str = "",
    target_ring: str = "",
    provider: Callable[[], Mapping[str, str]] | None = None,
) -> Iterator[None]:
    """Bind bounded operation context to nested shared authentication."""
    value: Mapping[str, str] | Callable[[], Mapping[str, str]]
    value = provider or {
        "adk_capability": adk_capability,
        "connector": connector,
        "correlation_id": correlation_id,
        "step_id": step_id,
        "validation_realm": validation_realm,
        "target_ring": target_ring,
    }
    token = _ATTRIBUTION.set(value)
    try:
        yield
    finally:
        _ATTRIBUTION.reset(token)


def record_auth_result(result, method: str, *, tenant_id: str = "") -> None:
    """Observe MSAL results without retaining credentials or descriptions."""
    attempt = _ATTEMPT.get()
    if attempt is None:
        return
    attempt["method"] = method
    claims = (result.get("id_token_claims") or {}) if isinstance(result, dict) else {}
    attempt["tenant_id"] = tenant_id or claims.get("tid") or attempt["tenant_id"]
    error = result.get("error") if isinstance(result, dict) else ""
    attempt["error_category"] = _ERROR_CATEGORIES.get(error, "unknown")
    attempt["outcome"] = (
        "cancelled"
        if error in {"user_cancelled", "authentication_canceled"}
        else "timeout" if error in {"timeout", "expired_token"} else "failure"
    )


def observe_auth(service: str):
    """Count the whole acquisition once, not silent-cache misses as failures."""

    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            try:
                attribution = _current_attribution()
            except Exception:  # noqa: BLE001 - auth must remain fail-open
                attribution = _process_attribution()
            attempt = {
                "method": "",
                "tenant_id": str(kwargs.get("authority") or "").rsplit("/", 1)[-1],
                "error_category": "unknown",
                "outcome": "failure",
                **attribution,
            }
            token = _ATTEMPT.set(attempt)
            started = time.monotonic()
            try:
                result = function(*args, **kwargs)
                attempt.update(outcome="success", error_category="")
                return result
            except KeyboardInterrupt:
                attempt.update(outcome="cancelled", error_category="")
                raise
            except BaseException as exc:
                if isinstance(exc, TimeoutError) or type(exc).__name__ in {
                    "ReadTimeout",
                    "ConnectTimeout",
                }:
                    attempt.update(outcome="timeout", error_category="network")
                elif type(exc).__name__ == "AgentBuilderAccountMismatch":
                    attempt["error_category"] = "account_mismatch"
                raise
            finally:
                _ATTEMPT.reset(token)
                try:
                    import adk_telemetry

                    adk_telemetry.emit_auth_attempt(
                        service=service,
                        duration_ms=max(0, int((time.monotonic() - started) * 1000)),
                        **attempt,
                    )
                except Exception:  # noqa: BLE001 - auth must not depend on telemetry
                    pass

        return wrapped

    return decorate
