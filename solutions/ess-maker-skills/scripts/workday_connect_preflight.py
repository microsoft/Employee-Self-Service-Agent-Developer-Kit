# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Identity-aware preflight for the Workday connect lifecycle."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
from typing import Any, Callable
from urllib.parse import urlparse

from agentbuilder import (
    AgentBuilderError,
    authenticate_agent_inventory,
    list_environments,
)
from auth import authenticate, query_all
from install_workday_da_extension import (
    PacCliError,
    install_workday_package,
    resolve_pac_executable,
)
from workday_connect_auth import (
    WorkdayConnectIdentityError,
    authentication_plan,
    require_identity,
)
from workday_connect_model import (
    default_state,
    environment_id_key,
    load_catalog,
    plan_hash,
    template_mode_matches_scope,
    validate_state,
)
from workday_connect_prerequisites import check_prerequisites
from workday_connect_mode import WorkdayConnectModeError, is_non_hybrid, read_dev_template_mode
from workday_connect_store import WorkdayConnectStore, _atomic_write_json


class WorkdayConnectPreflightError(RuntimeError):
    """Raised when the Workday target cannot be proven safely."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


SUPPORTED_POWER_PLATFORM_RINGS = frozenset({"prod", "preprod", "test"})
SETUP_REFRESH_GUIDANCE = (
    "Use the explicit Workday repair-dataverse-target command for the same "
    "Development agent, environment, tenant, ring, and maker. Do not rerun "
    "Setup or choose 'Add or change an external HR or IT system' to repair "
    "a saved Dataverse address."
)


@dataclass(frozen=True)
class PreflightTarget:
    agent: dict[str, Any]
    environment_id: str | None
    architecture: str
    package_flavor: str
    dataverse_url: str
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


def _cached_dataverse_urls(
    workspace_root: Path,
    *,
    environment_id: str,
    ring: str,
    tenant_id: str | None,
) -> list[str]:
    if not environment_id:
        return []
    inventory = _read_json(
        workspace_root
        / ".local"
        / "setup"
        / f"environment-list-{ring}.json"
    )
    if not inventory:
        return []
    return _inventory_dataverse_urls(
        inventory, environment_id=environment_id, ring=ring, tenant_id=tenant_id,
    )


def _inventory_dataverse_urls(
    inventory: dict[str, Any],
    *,
    environment_id: str,
    ring: str,
    tenant_id: str | None,
) -> list[str]:
    environments = inventory.get("environments")
    if not isinstance(environments, list):
        raise WorkdayConnectPreflightError(
            f"Environment inventory is malformed. {SETUP_REFRESH_GUIDANCE}"
        )
    matches = [
        environment
        for environment in environments
        if isinstance(environment, dict)
        and environment_id_key(environment.get("id"))
        == environment_id_key(environment_id)
    ]
    if len(matches) > 1:
        raise WorkdayConnectPreflightError(
            "Setup environment inventory contains duplicate records for "
            f"environment {environment_id}."
        )
    if not matches:
        raise WorkdayConnectPreflightError(
            f"Environment inventory is missing the selected environment. {SETUP_REFRESH_GUIDANCE}"
        )
    match = matches[0]
    properties = match.get("properties")
    if not isinstance(properties, dict):
        properties = {}
    linked = properties.get("linkedEnvironmentMetadata")
    if not isinstance(linked, dict):
        linked = {}
    metadata_sources = (inventory, match, properties, linked)
    for key, expected in (("tenantId", tenant_id), ("ring", ring)):
        if not expected or not any(metadata.get(key) for metadata in metadata_sources):
            raise WorkdayConnectPreflightError(
                f"Environment inventory {key} is missing. {SETUP_REFRESH_GUIDANCE}"
            )
        for metadata in metadata_sources:
            if metadata.get(key) and str(metadata[key]).casefold() != expected.casefold():
                raise WorkdayConnectPreflightError(
                    f"Environment inventory entry has a conflicting {key}. {SETUP_REFRESH_GUIDANCE}"
                )
    urls = [
        value.strip()
        for value in (
            match.get("url"),
            match.get("instanceUrl"),
            match.get("instanceApiUrl"),
            linked.get("instanceApiUrl"),
            linked.get("instanceUrl"),
        )
        if isinstance(value, str) and value.strip()
    ]
    for url in urls:
        try:
            parsed = urlparse(url)
            valid = (
                parsed.scheme.casefold() == "https"
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and parsed.port in (None, 443)
                and parsed.path in ("", "/")
                and not parsed.params and not parsed.query and not parsed.fragment
            )
        except ValueError:
            valid = False
        if not valid:
            raise WorkdayConnectPreflightError(
                f"Environment inventory contains an invalid Dataverse URL. {SETUP_REFRESH_GUIDANCE}"
            )
    return urls


def _pac_dataverse_url(
    environment_id: str,
    *,
    pac_resolver: Callable[[], Path],
    runner: Callable[..., subprocess.CompletedProcess],
) -> str:
    if not environment_id:
        return ""
    try:
        pac = pac_resolver()
    except PacCliError:
        return ""
    try:
        result = runner(
            [
                str(pac),
                "org",
                "who",
                "--environment",
                environment_id,
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorkdayConnectPreflightError(
            "PAC did not resolve the setup environment within one minute."
        ) from exc
    if result.returncode != 0:
        return ""
    try:
        identity = json.loads(result.stdout or "")
    except json.JSONDecodeError as exc:
        raise WorkdayConnectPreflightError(
            "PAC returned invalid environment identity JSON."
        ) from exc
    if not isinstance(identity, dict):
        raise WorkdayConnectPreflightError(
            "PAC returned an invalid environment identity result."
        )
    observed_id = str(identity.get("EnvironmentId") or "").strip()
    if environment_id_key(observed_id) != environment_id_key(environment_id):
        raise WorkdayConnectPreflightError(
            "PAC resolved a different environment than setup recorded."
        )
    return str(identity.get("OrgUrl") or "").strip()


def _normalize_dataverse_url(value: str | None) -> str:
    return str(value or "").strip().rstrip("/").casefold()


def _foundation_target(
    foundation: dict[str, Any],
    setup_state: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
) -> PreflightTarget:
    active_catalog = catalog or load_catalog()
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
    setup_ring = str((setup_state.get("environment") or {}).get("ring") or "").casefold()
    if setup_ring and setup_ring != foundation_ring:
        raise WorkdayConnectPreflightError(
            "Foundation and setup state record different Power Platform rings."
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
        and environment_id_key(foundation_environment_id)
        != environment_id_key(setup_environment_id)
    ):
        raise WorkdayConnectPreflightError(
            "Foundation and setup state record different Power Platform "
            "environment IDs. Reconcile the selected Setup target before continuing."
        )
    environment_id = environment_id_key(foundation_environment_id or setup_environment_id)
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
            "Reconcile the selected Setup target before continuing."
        )
    return PreflightTarget(
        agent={
            key: agent[key]
            for key in ("slug", "botId", "schemaName", "name")
            if agent.get(key)
        },
        environment_id=environment_id,
        architecture=supported["architecture"],
        package_flavor=supported["packageFlavor"],
        dataverse_url="",
        foundation_ring=foundation_ring,
        tenant_id=foundation_tenant or setup_tenant or None,
    )


def resolve_target(
    workspace_root: Path,
    *,
    dataverse_url: str | None,
    state: dict[str, Any],
    catalog: dict[str, Any] | None = None,
    pac_resolver: Callable[[], Path] = resolve_pac_executable,
    pac_runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> PreflightTarget:
    foundation = _read_json(workspace_root / ".local" / "config.json")
    setup_state = _read_json(workspace_root / ".local" / "setup" / "config.json")
    target = _foundation_target(foundation, setup_state, catalog=catalog)
    environment_id = target.environment_id

    foundation_url = str(
        foundation.get("dataverseEndpoint") or ""
    ).strip()
    recovery = {
        "targetRecovery": {
            "kind": "dataverse-address-refresh",
            "agentId": target.agent["botId"],
            "environmentId": environment_id,
            "tenantId": target.tenant_id,
            "ring": target.foundation_ring,
        },
    }
    try:
        inventory_urls = _cached_dataverse_urls(
            workspace_root,
            environment_id=environment_id,
            ring=target.foundation_ring,
            tenant_id=target.tenant_id,
        )
    except WorkdayConnectPreflightError as exc:
        raise WorkdayConnectPreflightError(str(exc), details=recovery) from exc
    state_scope = state.get("scope") or {}
    stored_environment_id = str(
        state_scope.get("environmentId") or ""
    ).strip()
    stored_url = (
        str(state_scope.get("dataverseUrl") or "").strip()
        if environment_id_key(stored_environment_id) == environment_id_key(environment_id)
        else ""
    )
    supplied_url = str(dataverse_url or "").strip()

    verified_urls = {
        _normalize_dataverse_url(value) for value in inventory_urls
    }
    exact_url = foundation_url or next(iter(inventory_urls), "")
    if not verified_urls:
        pac_url = _pac_dataverse_url(
            environment_id,
            pac_resolver=pac_resolver,
            runner=pac_runner,
        )
        if not pac_url:
            raise WorkdayConnectPreflightError(
                "PAC could not prove the Dataverse URL for the recorded "
                "environment ID. Refresh Power Platform authentication and "
                f"try again. {SETUP_REFRESH_GUIDANCE}",
                details=recovery,
            )
        verified_urls.add(_normalize_dataverse_url(pac_url))
        exact_url = exact_url or pac_url
    if foundation_url and _normalize_dataverse_url(foundation_url) not in verified_urls:
        raise WorkdayConnectPreflightError(
            "Foundation setup and environment inventory or PAC identity disagree on the "
            f"Dataverse URL for the recorded environment ID. {SETUP_REFRESH_GUIDANCE}",
            details=recovery,
        )
    for candidate, source in (
        (stored_url, "stored Workday state"),
        (supplied_url, "supplied Dataverse URL"),
    ):
        if candidate and (
            _normalize_dataverse_url(candidate) not in verified_urls
        ):
            raise WorkdayConnectPreflightError(
                f"The {source} does not match the URL proven for the setup "
                "environment ID."
            )
    # Keep an already verified alias stable so rechecking does not reset handoffs.
    exact_url = (stored_url or exact_url).rstrip("/")
    if not exact_url:
        raise WorkdayConnectPreflightError(
            "The setup environment does not have a resolved Dataverse URL. "
            "Refresh environment inventory for the recorded environment ID "
            "or provide that environment's exact Dataverse URL."
        )
    if not exact_url.casefold().startswith("https://"):
        raise WorkdayConnectPreflightError(
            "The Workday Dataverse environment URL must use HTTPS."
        )
    return PreflightTarget(
        agent=target.agent,
        environment_id=environment_id or None,
        architecture=target.architecture,
        package_flavor=target.package_flavor,
        dataverse_url=exact_url,
        foundation_ring=target.foundation_ring,
        tenant_id=target.tenant_id,
    )


def repair_dataverse_target(
    workspace_root: Path,
    *,
    store: WorkdayConnectStore,
    agent_id: str,
    environment_id: str,
    tenant_id: str,
    ring: str,
    maker_username: str,
    authenticator: Callable[..., Any] = authenticate_agent_inventory,
    environment_loader: Callable[..., Any] = list_environments,
) -> dict[str, Any]:
    """Refresh address evidence only; never reset Setup or Workday progress."""
    config_path = workspace_root / ".local" / "config.json"
    setup_path = workspace_root / ".local" / "setup" / "config.json"
    foundation, setup = _read_json(config_path), _read_json(setup_path)
    saved_state = _read_json(store.config_path)
    state = validate_state(saved_state) if saved_state else default_state()
    target = _foundation_target(foundation, setup)
    canonical_ring = target.foundation_ring
    environment_id = environment_id_key(environment_id)
    if any(
        not expected or str(actual or "").casefold() != expected.casefold()
        for actual, expected in (
            (target.agent["botId"], agent_id),
            (target.tenant_id, tenant_id),
            (target.foundation_ring, ring),
            ((setup.get("environment") or {}).get("tenant_id"), tenant_id),
            ((setup.get("environment") or {}).get("ring"), ring),
        )
    ) or not environment_id or any(
        environment_id_key(actual) != environment_id
        for actual in (target.environment_id, (setup.get("environment") or {}).get("id"))
    ):
        raise WorkdayConnectPreflightError(
            "Repair requires the unchanged canonical agent, environment, tenant, and ring."
        )
    scope = state.get("scope") or {}
    maker = (state.get("operators") or {}).get("powerPlatformMaker") or {}
    if state.get("activeTargetRealm") != "dev" or any(
        actual and str(actual).casefold() != str(expected).casefold()
        for actual, expected in (
            (scope.get("entraTenantId"), tenant_id),
            (scope.get("ring"), ring),
            ((scope.get("agent") or {}).get("botId"), agent_id),
            ((scope.get("agent") or {}).get("slug"), target.agent["slug"]),
            ((scope.get("agent") or {}).get("schemaName"), target.agent["schemaName"]),
            (maker.get("username"), maker_username),
            (maker.get("tenantId"), tenant_id),
        )
    ) or (
        scope.get("environmentId")
        and environment_id_key(scope["environmentId"]) != environment_id
    ):
        raise WorkdayConnectPreflightError(
            "Repair cannot change the active Workday target or maker. Existing evidence is preserved."
        )
    if not maker_username.strip():
        raise WorkdayConnectPreflightError("Repair requires the selected maker account.")
    mode = state.get("templateMode")
    if mode is not None and (
        mode["mode"] != "hybrid"
        or "topicSchemas" not in mode
        or str(mode.get("makerUsername") or "").casefold() != maker_username.casefold()
        or not template_mode_matches_scope(mode, {
            "agent": target.agent,
            "environmentId": target.environment_id,
            "entraTenantId": target.tenant_id,
            "ring": target.foundation_ring,
        })
    ):
        raise WorkdayConnectPreflightError(
            "Address repair requires verified hybrid mode for the unchanged "
            "Dev target and maker. Retry Workday Preflight."
        )
    inventory_path = workspace_root / ".local" / "setup" / f"environment-list-{canonical_ring}.json"
    inventory_before = inventory_path.read_bytes() if inventory_path.exists() else None
    try:
        token, observed_tenant, observed_maker = authenticator(
            canonical_ring,
            tenant_id=tenant_id,
            account_hint=maker_username,
            cache_path=workspace_root / ".local" / ".agentbuilder_token_cache.bin",
            return_account_identity=True,
            require_account_identity=True,
        )
        if (
            observed_tenant.casefold() != tenant_id.casefold()
            or str(observed_maker or "").casefold() != maker_username.casefold()
        ):
            raise WorkdayConnectPreflightError(
                "Repair sign-in does not match the selected tenant and maker."
            )
        environments = environment_loader(token, canonical_ring)
    except WorkdayConnectPreflightError:
        raise
    except (AgentBuilderError, OSError, RuntimeError, ValueError, SystemExit) as exc:
        raise WorkdayConnectPreflightError(
            "Repair discovery failed; saved configuration and progress are unchanged. "
            "Retry after resolving Power Platform sign-in or inventory access."
        ) from exc
    inventory = {"tenantId": tenant_id, "ring": canonical_ring, "environments": environments}
    urls = _inventory_dataverse_urls(
        inventory, environment_id=environment_id, tenant_id=tenant_id, ring=canonical_ring,
    )
    verified = {_normalize_dataverse_url(url) for url in urls}
    stored_url = str(scope.get("dataverseUrl") or "")
    if not urls or (stored_url and _normalize_dataverse_url(stored_url) not in verified):
        raise WorkdayConnectPreflightError(
            "Discovery cannot prove the existing Workday organization. "
            "Address repair cannot transfer administrator evidence to another organization."
        )
    endpoint = str(foundation.get("dataverseEndpoint") or "")
    updated = dict(foundation)
    if endpoint and _normalize_dataverse_url(endpoint) not in verified:
        updated["dataverseEndpoint"] = stored_url or urls[0]
    selected = next(
        entry for entry in environments
        if isinstance(entry, dict)
        and environment_id_key(entry.get("id")) == environment_id
    )
    scoped_inventory = {**inventory, "environments": [selected]}
    try:
        cached = json.loads(inventory_before) if inventory_before is not None else {}
    except (ValueError, UnicodeDecodeError):
        cached = {}
    if (
        isinstance(cached, dict)
        and str(cached.get("tenantId") or "").casefold() == tenant_id.casefold()
        and str(cached.get("ring") or "").casefold() == canonical_ring
        and isinstance(cached.get("environments"), list)
    ):
        scoped_inventory = {
            **cached,
            "environments": [
                entry for entry in cached["environments"]
                if not (
                    isinstance(entry, dict)
                    and environment_id_key(entry.get("id")) == environment_id
                )
            ],
        }
        selected_index = next(
            (
                index for index, entry in enumerate(cached["environments"])
                if isinstance(entry, dict)
                and environment_id_key(entry.get("id")) == environment_id
            ),
            len(scoped_inventory["environments"]),
        )
        scoped_inventory["environments"].insert(selected_index, selected)
    if (
        _read_json(config_path) != foundation
        or _read_json(setup_path) != setup
        or _read_json(store.config_path) != saved_state
        or (inventory_path.read_bytes() if inventory_path.exists() else None) != inventory_before
    ):
        raise WorkdayConnectPreflightError("Workspace target changed during discovery; retry repair.")
    # Publish verified inventory first: an interrupted repair stays fail-closed.
    _atomic_write_json(
        inventory_path,
        scoped_inventory,
    )
    if updated != foundation:
        _atomic_write_json(config_path, updated)
    return {
        "repaired": updated != foundation,
        "inventoryRefreshed": True,
        "environmentId": environment_id,
        "agentId": agent_id,
        "ring": canonical_ring,
        "nextAction": "Retry preflight for the same Development target and maker.",
    }


def _installed_solutions(
    environment_url: str,
    token: str,
    *,
    query: Callable[..., list[dict[str, Any]]],
    catalog: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    schemas = [
        package["solutionSchemaName"]
        for package in catalog["packages"].values()
    ]
    filter_expression = " or ".join(
        f"uniquename eq '{schema}'" for schema in schemas
    )
    rows = query(
        environment_url,
        token,
        "solutions",
        "solutionid,uniquename,friendlyname,ismanaged,version",
        filter_expression,
    )
    return {
        str(row.get("uniquename") or "").casefold(): row
        for row in rows
        if isinstance(row, dict)
    }


def run_preflight(
    workspace_root: Path,
    *,
    dataverse_url: str | None,
    maker_username: str | None,
    store: WorkdayConnectStore | None = None,
    token_provider: Callable[..., str] = authenticate,
    query: Callable[..., list[dict[str, Any]]] = query_all,
    identity_provider: Callable[..., dict[str, str]] = require_identity,
    catalog: dict[str, Any] | None = None,
    pac_resolver: Callable[[], Path] = resolve_pac_executable,
    pac_runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    defer_completion: bool = False,
    hybrid_baseline: Callable[[], None] | None = None,
    template_mode_only: bool = False,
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
    foundation = _read_json(workspace_root / ".local" / "config.json")
    setup_state = _read_json(workspace_root / ".local" / "setup" / "config.json")
    native_target = _foundation_target(foundation, setup_state, catalog=active_catalog)
    if state.get("activeTargetRealm", "dev") != "dev":
        raise WorkdayConnectPreflightError(
            "Run Workday Preflight for Development. Promoted targets reuse the Dev-derived mode."
        )
    mode_source = {
        "agentId": native_target.agent["botId"],
        "schemaName": native_target.agent["schemaName"],
        "environmentId": native_target.environment_id,
        "tenantId": native_target.tenant_id,
        "ring": native_target.foundation_ring,
        "realm": "dev",
    }
    try:
        observation = read_dev_template_mode(
            workspace_root, agent=native_target.agent,
            environment_id=native_target.environment_id,
            tenant_id=native_target.tenant_id,
            ring=native_target.foundation_ring,
            maker_username=intended_maker,
            foundation=foundation,
        )
        if observation.get("mode") not in {"hybrid", "non-hybrid"}:
            raise WorkdayConnectModeError("Dev system topics did not establish a known template mode.")
    except (AgentBuilderError, OSError, RuntimeError, ValueError, SystemExit) as exc:
        state_store.record_template_mode({
            **mode_source, "mode": "unknown", "topicSchemas": None,
            "makerUsername": intended_maker,
            "reason": "The selected Dev agent's Workday system topics could not be verified.",
        })
        error = WorkdayConnectPreflightError(
            "Workday template mode is unknown. Verify the selected Dev agent and "
            "its Workday system topics, then retry Preflight; no Dataverse or package "
            f"discovery was attempted. {exc}",
            details={"templateMode": "unknown"},
        )
        error.suppress_blocker_persistence = any(
            phase.get("status") == "complete" for phase in state["phases"].values()
        )
        raise error from exc
    hybrid = observation["mode"] == "hybrid"
    intended_maker = intended_maker or observation["identity"]["username"]
    mode_evidence = {
        **mode_source, "mode": observation["mode"],
        "topicSchemas": observation["topicSchemas"],
        "makerUsername": observation["identity"]["username"],
    }
    if not hybrid:
        # Preserve native progress across unknown-mode retries without converting hybrid evidence.
        native_progress = any(
            evidence.get("templateMode") == "non-hybrid"
            and str(evidence.get("agentId") or "").casefold()
            == native_target.agent["botId"].casefold()
            and environment_id_key(evidence.get("environmentId"))
            == native_target.environment_id
            for evidence in state["phases"]["preflight"]["evidence"]
        )
        legacy_progress = (
            not native_progress
            and any(
                phase.get("status") == "complete" or phase.get("completedActions")
                for phase in state["phases"].values()
            )
        )
        if legacy_progress:
            message = (
                "The Dev template is non-hybrid, but this lifecycle already has "
                "hybrid progress. That progress was preserved; this build cannot "
                "migrate it to a non-hybrid lifecycle."
            )
            state_store.record_template_mode({
                **mode_evidence,
                "reason": message,
            })
            error = WorkdayConnectPreflightError(message)
            error.suppress_blocker_persistence = True
            raise error
    if template_mode_only:
        state_store.record_template_mode(mode_evidence)
        return {
            "templateMode": observation["mode"],
            "detectionOnly": True,
            "status": state_store.status(),
        }
    if not hybrid:
        target = native_target
        identity = observation["identity"]
        required_schema = None
        package_installed = False
    else:
        state_store.record_template_mode(mode_evidence)
        if hybrid_baseline is not None:
            hybrid_baseline()
            state = state_store.load()
        target, identity, required_schema, package_installed = _hybrid_preflight_target(
            workspace_root, dataverse_url=dataverse_url, state=state,
            active_catalog=active_catalog, pac_resolver=pac_resolver,
            pac_runner=pac_runner, intended_maker=intended_maker,
            token_provider=token_provider, identity_provider=identity_provider,
            query=query,
        )

    existing_operator = (
        state_store.load().get("operators", {}).get("powerPlatformMaker") or {}
    )
    existing_credential_stores = (
        existing_operator.get("credentialStores") or {}
        if isinstance(existing_operator, dict)
        else {}
    )
    pac_status = existing_credential_stores.get("pac") or "not-required"
    state_store.merge_section(
        "scope",
        {
            "agent": target.agent,
            "dataverseUrl": target.dataverse_url,
            "environmentId": target.environment_id,
            "architecture": target.architecture,
            "packageFlavor": target.package_flavor if hybrid else None,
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
                "credentialStores": (
                    {"dataverse-msal": "verified", "pac": pac_status}
                    if hybrid else {"agentbuilder-msal": "verified"}
                ),
            }
        },
    )
    state_store.record_template_mode(mode_evidence)
    prerequisite_checks = check_prerequisites(
        workspace_root,
        state_store.load(),
        package_installed=package_installed,
        pac_resolver=pac_resolver,
        runner=pac_runner,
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
            **(
                {"environmentUrl": target.dataverse_url}
                if hybrid else {
                    "environmentId": target.environment_id,
                    "agentId": target.agent["botId"],
                    "templateMode": "non-hybrid",
                }
            ),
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
        "package": (
            {
                "flavor": target.package_flavor,
                "schemaName": required_schema,
                "installed": package_installed,
                "action": "unchanged" if package_installed else "deferred",
            }
            if hybrid else {"required": False, "action": "not-applicable"}
        ),
        "verificationChecks": [
            {
                "name": "Selected ESS HR agent and Power Platform environment",
                "status": "verified",
            },
            {
                "name": (
                    "Dataverse access, maker account, and Entra tenant"
                    if hybrid else "Native agent access, maker account, and Entra tenant"
                ),
                "status": "verified",
            },
            *prerequisite_checks,
        ],
        "authenticationPlan": (
            authentication_plan() if hybrid else [
                plan for plan in authentication_plan()
                if plan["store"] not in {"pac", "dataverse-msal"}
            ]
        ),
        "status": state_store.status(),
    }


def _hybrid_preflight_target(
    workspace_root: Path, *,
    dataverse_url: str | None,
    state: dict[str, Any],
    active_catalog: dict[str, Any],
    pac_resolver: Callable[[], Path],
    pac_runner: Callable[..., subprocess.CompletedProcess],
    intended_maker: str | None,
    token_provider: Callable[..., str],
    identity_provider: Callable[..., dict[str, str]],
    query: Callable[..., list[dict[str, Any]]],
) -> tuple[PreflightTarget, dict[str, str], str, bool]:
    target = resolve_target(
        workspace_root,
        dataverse_url=dataverse_url,
        state=state,
        catalog=active_catalog,
        pac_resolver=pac_resolver,
        pac_runner=pac_runner,
    )
    try:
        token = token_provider(
            target.dataverse_url,
            preferred_username=intended_maker,
        )
    except SystemExit as exc:
        raise WorkdayConnectPreflightError(
            "Dataverse authentication did not complete."
        ) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise WorkdayConnectPreflightError(
            f"Dataverse authentication failed: {exc}"
        ) from exc
    try:
        identity = identity_provider(
            token,
            preferred_username=intended_maker,
        )
    except WorkdayConnectIdentityError as exc:
        raise WorkdayConnectPreflightError(str(exc)) from exc
    if (
        target.tenant_id
        and target.tenant_id.casefold() != identity["tenantId"].casefold()
    ):
        raise WorkdayConnectPreflightError(
            "The Microsoft sign-in returned a different tenant from Step 1. "
            "Retry sign-in for the same selected environment and tenant."
        )
    try:
        installed = _installed_solutions(
            target.dataverse_url,
            token,
            query=query,
            catalog=active_catalog,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise WorkdayConnectPreflightError(
            f"Dataverse package discovery failed: {exc}"
        ) from exc
    package = active_catalog["packages"][target.package_flavor]
    required_schema = package["solutionSchemaName"]
    package_installed = required_schema.casefold() in installed
    return target, identity, required_schema, package_installed


def prepare_connections_package(
    workspace_root: Path,
    *,
    store: WorkdayConnectStore | None = None,
    approved_install_hash: str | None = None,
    plan_verifier: Callable[[dict[str, Any], str], Any] | None = None,
    token_provider: Callable[..., str] = authenticate,
    query: Callable[..., list[dict[str, Any]]] = query_all,
    installer: Callable[..., dict[str, Any]] = install_workday_package,
    identity_provider: Callable[..., dict[str, str]] = require_identity,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Install and verify the selected package at the start of Connections."""
    active_catalog = catalog or load_catalog()
    state_store = store or WorkdayConnectStore(workspace_root)
    state = state_store.load()
    state_store.require_supported_template_mode(phase_id="connections")
    if state["phases"]["workday-admin"]["status"] != "complete":
        raise WorkdayConnectPreflightError(
            "Complete the Microsoft Entra and Workday administrator phases "
            "before installing the Workday package."
        )
    if is_non_hybrid(state):
        if approved_install_hash:
            raise WorkdayConnectPreflightError(
                "Package installation approval does not apply to a non-hybrid template."
            )
        state_store.complete_action(
            "connections", "verify-package",
            evidence={"outcome": "not-applicable", "required": False},
        )
        return {
            "requiresApproval": False,
            "verified": True,
            "package": {"required": False, "action": "not-applicable"},
            "status": state_store.status(),
        }
    scope = state.get("scope") or {}
    maker = (
        (state.get("operators") or {}).get("powerPlatformMaker") or {}
    )
    environment_url = str(scope.get("dataverseUrl") or "").strip().rstrip("/")
    environment_id = str(scope.get("environmentId") or "").strip()
    package_flavor = str(scope.get("packageFlavor") or "").strip()
    ring = str(scope.get("ring") or "prod").casefold()
    maker_username = str(maker.get("username") or "").strip()
    if not all(
        (
            environment_url,
            environment_id,
            package_flavor,
            maker_username,
        )
    ):
        raise WorkdayConnectPreflightError(
            "Preflight target evidence is incomplete. Rerun Preflight before "
            "preparing Connections."
        )
    package = active_catalog["packages"].get(package_flavor)
    if not isinstance(package, dict):
        raise WorkdayConnectPreflightError(
            f"Unsupported Workday package flavor: {package_flavor}."
        )
    required_schema = str(package["solutionSchemaName"])
    try:
        token = token_provider(
            environment_url,
            preferred_username=maker_username,
        )
    except SystemExit as exc:
        raise WorkdayConnectPreflightError(
            "Dataverse authentication did not complete."
        ) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise WorkdayConnectPreflightError(
            f"Dataverse authentication failed: {exc}"
        ) from exc
    try:
        identity = identity_provider(
            token,
            preferred_username=maker_username,
        )
        installed = _installed_solutions(
            environment_url,
            token,
            query=query,
            catalog=active_catalog,
        )
    except WorkdayConnectIdentityError as exc:
        raise WorkdayConnectPreflightError(str(exc)) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise WorkdayConnectPreflightError(
            f"Dataverse package discovery failed: {exc}"
        ) from exc

    install_plan = {
        "phase": "connections",
        "scope": {
            "environmentId": environment_id,
            "dataverseUrl": environment_url,
            "agent": {
                key: (scope.get("agent") or {}).get(key)
                for key in ("slug", "botId", "schemaName")
            },
            "makerUsername": identity["username"],
        },
        "package": {
            "flavor": package_flavor,
            "schemaName": required_schema,
        },
        "actions": [
            "Install the supported Workday runtime package",
            "Reread Dataverse to verify the package installation",
        ],
    }
    package_action = "unchanged"
    pac_identity = None
    if required_schema.casefold() not in installed:
        if not approved_install_hash:
            return {
                "requiresApproval": True,
                "plan": {
                    **install_plan,
                    "planHash": plan_hash(install_plan),
                },
                "approvalSummary": {
                    "environmentUrl": environment_url,
                    "agent": (
                        (scope.get("agent") or {}).get("name")
                        or (scope.get("agent") or {}).get("slug")
                    ),
                    "makerAccount": identity["username"],
                    "packageSchema": required_schema,
                    "actions": install_plan["actions"],
                },
                "status": state_store.status(),
            }
        if plan_verifier is None:
            raise WorkdayConnectPreflightError(
                "Package installation requires a stored approved plan."
            )
        plan_verifier(install_plan, approved_install_hash)
        try:
            install_result = installer(
                environment_url,
                package_flavor,
                ring=("preprod" if ring in {"test", "preprod"} else "prod"),
                preferred_username=identity["username"],
            )
        except (OSError, PacCliError, RuntimeError) as exc:
            raise WorkdayConnectPreflightError(
                f"Workday package installation failed: {exc}"
            ) from exc
        pac_identity = str(
            install_result.get("authenticatedAccount") or ""
        ).strip()
        if pac_identity.casefold() != identity["username"].casefold():
            raise WorkdayConnectPreflightError(
                "PAC package installation did not prove the intended "
                "Environment Maker account."
            )
        try:
            installed = _installed_solutions(
                environment_url,
                token,
                query=query,
                catalog=active_catalog,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            raise WorkdayConnectPreflightError(
                f"Post-install package verification failed: {exc}"
            ) from exc
        if required_schema.casefold() not in installed:
            raise WorkdayConnectPreflightError(
                "PAC completed, but the required Workday package was not "
                "found during post-install verification."
            )
        package_action = "installed"

    if pac_identity:
        state_store.record_operator_credential_store(
            "powerPlatformMaker",
            "pac",
            "verified",
        )
    state_store.complete_action(
        "connections",
        "verify-package",
        evidence={
            "outcome": "passed",
            "packageSchema": required_schema,
            "packageInstalled": True,
            "pacAccount": pac_identity or None,
        },
    )
    return {
        "requiresApproval": False,
        "verified": True,
        "package": {
            "flavor": package_flavor,
            "schemaName": required_schema,
            "action": package_action,
        },
        "status": state_store.status(),
    }
