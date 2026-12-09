# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Identity-aware preflight for the Workday connect lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable

from agentbuilder import (
    AgentBuilderError,
    authenticate_agent_inventory,
    derive_environment_host,
)
from workday_connect_auth import (
    WorkdayConnectIdentityError,
    authentication_plan,
    require_identity,
)
from workday_connect_model import load_catalog
from workday_connect_prerequisites import check_prerequisites
from workday_connect_store import WorkdayConnectStore


class WorkdayConnectPreflightError(RuntimeError):
    """Raised when the Workday target cannot be proven safely."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


SUPPORTED_POWER_PLATFORM_RINGS = frozenset({"prod", "preprod", "test"})


@dataclass(frozen=True)
class PreflightTarget:
    agent: dict[str, Any]
    environment_id: str | None
    architecture: str
    foundation_ring: str
    tenant_id: str | None = None


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkdayConnectPreflightError(
            f"Required workspace state could not be read: {path}: {exc}"
        ) from exc
    if not isinstance(document, dict):
        raise WorkdayConnectPreflightError(
            f"Required workspace state must contain an object: {path}"
        )
    return document


def _active_agent(config: dict[str, Any]) -> dict[str, Any]:
    active_slug = str(config.get("activeAgent") or "").strip()
    candidates = config.get("agents")
    if isinstance(candidates, list) and active_slug:
        matches = [
            agent
            for agent in candidates
            if isinstance(agent, dict)
            and str(agent.get("slug") or "") == active_slug
        ]
        if len(matches) == 1:
            return matches[0]
    legacy = config.get("agent")
    if (
        isinstance(legacy, dict)
        and str(legacy.get("slug") or "") == active_slug
    ):
        return legacy
    raise WorkdayConnectPreflightError(
        "Select one setup-complete ESS HR agent before connecting Workday."
    )


def _require_materialized_workspace(
    setup_state: dict[str, Any],
    agent: dict[str, Any],
) -> None:
    if setup_state.get("schema_version") != 4:
        raise WorkdayConnectPreflightError(
            "The selected agent workspace is not on the supported setup schema."
        )
    bot_id = str(agent.get("botId") or "").casefold()
    slug = str(agent.get("slug") or "")
    agents = setup_state.get("agents")
    if not bot_id or not slug or not isinstance(agents, dict):
        raise WorkdayConnectPreflightError(
            "The selected agent is missing canonical workspace identity."
        )
    candidate = next(
        (
            value
            for key, value in agents.items()
            if isinstance(value, dict)
            and (
                str(key).casefold() == bot_id
                or str((value.get("agent") or {}).get("id") or "").casefold()
                == bot_id
            )
            and str(
                (value.get("agent") or {}).get("workspace_slug") or ""
            )
            == slug
        ),
        None,
    )
    if not isinstance(candidate, dict):
        raise WorkdayConnectPreflightError(
            "The selected agent does not have canonical workspace evidence."
        )
    steps = candidate.get("steps")
    setup_07 = steps.get("SETUP-07") if isinstance(steps, dict) else None
    if not isinstance(setup_07, dict) or setup_07.get("state") != "done":
        raise WorkdayConnectPreflightError(
            "Finish the selected agent's workspace setup before connecting "
            "Workday."
        )


def resolve_target(
    workspace_root: Path,
    *,
    catalog: dict[str, Any] | None = None,
) -> PreflightTarget:
    active_catalog = catalog or load_catalog()
    foundation = _read_json(workspace_root / ".local" / "config.json")
    setup_state = _read_json(
        workspace_root / ".local" / "setup" / "config.json"
    )
    agent = _active_agent(foundation)
    schema = str(agent.get("schemaName") or "").casefold()
    supported = active_catalog["supportedAgents"].get(schema)
    if supported is None:
        if schema in set(active_catalog["unsupportedAgents"]):
            raise WorkdayConnectPreflightError(
                "This Workday lifecycle supports the native ESS HR agent "
                "only. Classic DA and ESS IT agents are not supported."
            )
        raise WorkdayConnectPreflightError(
            "The selected agent is not a supported ESS HR architecture."
        )
    _require_materialized_workspace(setup_state, agent)

    foundation_ring = str(foundation.get("ring") or "prod").casefold()
    if foundation_ring not in SUPPORTED_POWER_PLATFORM_RINGS:
        raise WorkdayConnectPreflightError(
            f"Unsupported Power Platform ring: {foundation.get('ring')!r}."
        )
    foundation_environment_id = str(
        foundation.get("environmentId") or ""
    ).strip()
    setup_environment_id = str(
        (setup_state.get("environment") or {}).get("id") or ""
    ).strip()
    if (
        foundation_environment_id
        and setup_environment_id
        and foundation_environment_id.casefold()
        != setup_environment_id.casefold()
    ):
        raise WorkdayConnectPreflightError(
            "Foundation and setup state record different Power Platform "
            "environment IDs. Refresh setup before continuing."
        )
    environment_id = foundation_environment_id or setup_environment_id
    if not environment_id:
        raise WorkdayConnectPreflightError(
            "The setup state does not contain an exact Power Platform "
            "environment ID."
        )
    foundation_tenant = str(foundation.get("tenantId") or "").strip()
    setup_tenant = str(
        (setup_state.get("environment") or {}).get("tenant_id") or ""
    ).strip()
    if (
        foundation_tenant and setup_tenant
        and foundation_tenant.casefold() != setup_tenant.casefold()
    ):
        raise WorkdayConnectPreflightError(
            "Foundation and setup state record different Microsoft Entra tenants. "
            "Refresh setup for the selected agent before continuing."
        )

    return PreflightTarget(
        agent={
            key: agent[key]
            for key in ("slug", "botId", "schemaName", "name")
            if agent.get(key)
        },
        environment_id=environment_id or None,
        architecture=supported["architecture"],
        foundation_ring=foundation_ring,
        tenant_id=foundation_tenant or setup_tenant or None,
    )


def run_preflight(
    workspace_root: Path,
    *,
    maker_username: str | None,
    store: WorkdayConnectStore | None = None,
    identity_provider: Callable[..., dict[str, str]] = require_identity,
    catalog: dict[str, Any] | None = None,
    defer_completion: bool = False,
    authenticator: Callable[..., tuple[str, str]] = authenticate_agent_inventory,
) -> dict[str, Any]:
    active_catalog = catalog or load_catalog()
    state_store = store or WorkdayConnectStore(workspace_root)
    state = state_store.initialize()
    stored_maker = str(
        (
            state.get("operators", {}).get("powerPlatformMaker") or {}
        ).get("username")
        or ""
    ).strip()
    intended_maker = str(
        maker_username or stored_maker or ""
    ).strip() or None
    target = resolve_target(
        workspace_root,
        catalog=active_catalog,
    )
    try:
        token, tenant_id = authenticator(
            target.foundation_ring,
            account_hint=intended_maker,
            cache_path=workspace_root / ".local" / ".agentbuilder_token_cache.bin",
        )
    except SystemExit as exc:
        raise WorkdayConnectPreflightError(
            "Power Platform authentication did not complete."
        ) from exc
    except (AgentBuilderError, OSError, RuntimeError, ValueError) as exc:
        raise WorkdayConnectPreflightError(
            f"Power Platform authentication failed: {exc}"
        ) from exc
    try:
        identity = identity_provider(
            token,
            preferred_username=intended_maker,
        )
    except WorkdayConnectIdentityError as exc:
        raise WorkdayConnectPreflightError(str(exc)) from exc
    if (
        tenant_id.casefold() != identity["tenantId"].casefold()
        or (
            target.tenant_id
            and target.tenant_id.casefold() != identity["tenantId"].casefold()
        )
    ):
        raise WorkdayConnectPreflightError(
            "The Microsoft sign-in returned a different tenant from Step 1. "
            "Retry sign-in for the same selected environment and tenant."
        )
    state_store.merge_section(
        "scope",
        {
            "agent": target.agent,
            "environmentId": target.environment_id,
            "environmentUrl": derive_environment_host(
                target.environment_id, target.foundation_ring,
            ),
            "architecture": target.architecture,
            "ring": target.foundation_ring,
            "vertical": "hr",
            "entraTenantId": identity["tenantId"],
        },
    )
    state_store.merge_section(
        "operators",
        {
            "powerPlatformMaker": {
                "username": identity["username"],
                "tenantId": identity["tenantId"],
                "credentialStores": {
                    "agentbuilder-msal": "verified",
                },
            }
        },
    )
    prerequisite_checks = check_prerequisites(
        workspace_root,
        state_store.load(),
    )
    state_store.record_preflight_checks(prerequisite_checks)
    blocked = [
        check for check in prerequisite_checks if check["status"] == "blocked"
    ]
    if blocked:
        error = WorkdayConnectPreflightError(
            "Workday prerequisites need attention: "
            + "; ".join(check["name"] for check in blocked)
            + ". Choose Help me fix it or recheck after repair.",
            details={"verificationChecks": prerequisite_checks},
        )
        error.suppress_blocker_persistence = True
        raise error
    state_store.complete_action(
        "preflight",
        "verify-target",
        evidence={
            "outcome": "passed",
            "environmentId": target.environment_id,
            "account": identity["username"],
        },
    )
    state_store.record_lifecycle_event(
        "roles-attested",
        phase="preflight",
        outcome="success",
        once_per_lifecycle=True,
    )
    if not defer_completion:
        state_store.set_phase_status("preflight", "complete")
    final_state = state_store.load()
    return {
        "scope": final_state["scope"],
        "operator": final_state["operators"]["powerPlatformMaker"],
        "verificationChecks": [
            {
                "name": "Selected ESS HR agent and Power Platform environment",
                "status": "verified",
            },
            {
                "name": "Power Platform access, maker account, and Entra tenant",
                "status": "verified",
            },
            *prerequisite_checks,
        ],
        "authenticationPlan": authentication_plan(),
        "status": state_store.status(),
    }
