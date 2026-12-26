# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""
ESS Agent Development Kit — general telemetry SDK (Aria/1DS).

Implements the ``adk.*`` event family from the *ADK Telemetry* PM spec
(ADO Feature #7403772) for the ADK's CLI skills — everything *except*
the FlightCheck outcome events, which keep their own dedicated emitter in
``flightcheck/telemetry.py`` (those feed the existing leadership
dashboards and must not change shape). This module is **additive**: it
adds the spec's session/agent/build/api/capability event family
plus spec-named ``adk.flightcheck.*`` events, all reusing the proven 1DS
OneCollector transport from ``flightcheck.telemetry``.

Design rules (deliberate — read before changing):

* **Fail-open, never block a skill.** Every emit is best-effort and
  swallows all errors. Public emitters dispatch on a daemon thread so a
  slow/blocked collector never stalls a CLI command (spec: "emit
  asynchronously, never block CLI/build/deploy paths"). Set
  ``ESS_ADK_TELEMETRY_SYNC=1`` (or pass ``block=True``) for deterministic
  emission in tests/validation.

* **Consent + opt-out.** Telemetry is enabled by default. The maker can
  opt out via ``python adk_telemetry.py off`` (persisted to
  ``~/.adk/config``) or the ``ESS_ADK_TELEMETRY=off`` env var. Disclosure
  lives in the top-level README and CONTRIBUTING.md; no runtime banner is
  printed.

* **Privacy: no developer identity collected; tenant_id raw OII; scrubbed
  free text.** We do NOT collect or emit any developer/user identifier
  (not even hashed). Active-user/DAU-WAU-MAU counts dedupe on
  ``instance_id`` — a random GUID generated per ADK install (persisted to
  ``.local/.instance_id``) that is not linkable to any AAD user. ``tenant_id``
  is emitted as the RAW Microsoft Entra tenant GUID: the approved Data Profile
  (Data Scout, privacy review COMPLETED) classifies it Organizational
  Identifiable Information (OII) with "No Data Transformation" (it identifies
  the enterprise tenant, not an individual user), retained <= 30 days. Client
  event names and string property values may contain free text. Those values
  and error fields are scrubbed of paths/URLs/emails/GUIDs and truncated.
  Callers must keep customer content out of telemetry.

* **Reliability.** On send failure events are buffered to
  ``~/.adk/telemetry-buffer.ndjson`` (capped at 1000 events/5 MB) and
  flushed on the next successful emit (spec Failure Scenarios).

iKeys/OneCollector contract are inherited from ``flightcheck.telemetry``
(same dev/prod Aria projects, so these events land alongside FlightCheck
in the same tenant the dashboards read from).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Iterator, Literal, TypedDict

# Reuse the OneCollector transport + helpers from the FlightCheck emitter.
# Mirror the sibling-import pattern used by the other scripts so this works
# both when run as ``python scripts/adk_telemetry.py`` and when imported as
# ``import adk_telemetry`` from a sibling script that put scripts/ on path.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flightcheck import telemetry as _fc  # noqa: E402


# --- Spec constants -------------------------------------------------------
# 1.1.0: added derived ``tenant_class`` (internal vs customer) — ADO 7558661.
# 1.3.0: defines the Vorpal bridge schema-v2 ``client_*`` field projection,
#        including batch, source chronology, host context, and operation IDs.
# 1.4.0: added ``toolkit_git_sha`` + ``toolkit_git_branch`` common
#        dimensions for precise upgrade-posture reporting and CA-vs-DA
#        attribution — ADO 7943642.
# 1.5.0: added derived ``connector`` (workday|servicenow|"") on
#        adk.flightcheck.run/result + adk.capability.use — ADO 7943641.
# 1.6.0: added ``adk.connect.lifecycle`` for provider lifecycle transitions.
# 1.7.0: added derived ``agent_type`` common dimension (custom_agent |
#        declarative_agent | unknown) — ADO 7830949.
# 1.8.0: privacy-safe DA script crash diagnostics (ADO 8169047).
# 1.9.0: added optional MCP, usage, correlation, and HTTP attempt fields.
# 1.9.0: durable Connect step attribution and bounded shared auth outcomes.
# 1.10.0: requested Planner operations with bounded invocation source.
SCHEMA_VERSION = "1.10.0"


class ApiCallUsage(TypedDict, total=False):
    """Content-free measurements derived from recognized LPC configuration fields."""

    config_branding_present: bool
    config_quick_links_present: bool
    config_pivots_present: bool
    quick_link_count: int
    pivot_count: int
    prompt_count: int
    category_count: int
    discovery_result_count: int
    draft_present: bool
    draft_quick_link_count: int
    draft_pivot_count: int
    draft_prompt_count: int
    draft_category_count: int
    widget: Literal["accent-color", "quick-links", "starter-prompts"]


McpResultKind = Literal[
    "success", "tool_error", "invalid_arguments", "exception", "cancelled", "unknown_tool"
]
HttpRequestOutcome = Literal[
    "success", "http_error", "network_error", "cancelled", "exception"
]

# Surfaces the ADK emits from (spec enum: sdk | cli | studio | docs). The
# Python skill scripts are the CLI surface.
SURFACE_CLI = "cli"

# Event names (spec Event Catalog).
EVENT_SESSION_START = "adk.session.start"
EVENT_SESSION_END = "adk.session.end"
EVENT_AGENT_CREATE = "adk.agent.create"
EVENT_AGENT_DEPLOY = "adk.agent.deploy"
EVENT_BUILD_START = "adk.build.start"
EVENT_BUILD_COMPLETE = "adk.build.complete"
EVENT_API_CALL = "adk.api.call"
EVENT_HTTP_REQUEST = "adk.http.request"
EVENT_CAPABILITY_USE = "adk.capability.use"
EVENT_FLIGHTCHECK_RUN = "adk.flightcheck.run"
EVENT_FLIGHTCHECK_RESULT = "adk.flightcheck.result"
EVENT_FLIGHTCHECK_ERROR = "adk.flightcheck.error"
EVENT_CONNECT_LIFECYCLE = "adk.connect.lifecycle"
EVENT_AUTH_ATTEMPT = "adk.auth.attempt"
EVENT_CLIENT = "adk.client.event"
EVENT_SCRIPT_ERROR = "adk.script.error"

# Explicit entry-point coverage; never derive telemetry labels from argv or paths.
SCRIPT_ERROR_ENTRY_POINTS = {
    "analytics_pointer": "analytics",
    "checkpoint": "",
    "connect_servicenow_da": "connect",
    "evaluate_evals": "evaluation_validate",
    "evaluation_authoring": "evaluation_create",
    "evaluation_csv": "evaluation_validate",
    "evaluation_deployment": "evaluation_update",
    "evaluation_method_policy": "evaluation_validate",
    "evaluation_presentation": "evaluation_validate",
    "evaluation_promotion": "evaluation_update",
    "evaluation_runs": "evaluation_validate",
    "flow_run_inspect": "workflow_test",
    "flightcheck.cli": "flightcheck",
    "install_workday_da_extension": "connect",
    "mcp_config": "setup",
    "prepare_fresh_workspace": "setup",
    "publish": "publishing",
    "push": "push",
    "reconcile_setup_agent": "setup",
    "scan_bindings": "cleanup",
    "scan_config": "cleanup",
    "scan_globals": "cleanup",
    "setup_alm_export": "setup",
    "setup_alm_import": "setup",
    "setup_existing_da": "setup",
    "setup_mos_starter": "setup",
    "topic_test": "topic_test",
    "validate_branding": "",
    "workday_connect": "connect",
}
_SCRIPT_ERROR_MODULES = tuple(SCRIPT_ERROR_ENTRY_POINTS) + (
    "agentbuilder", "auth", "setup_state", "adk_telemetry",
    "connect_lifecycle", "da_product_registry",
    "flightcheck.runner", "flightcheck.da_execution",
)
_SCRIPT_ERROR_FILES = {
    os.path.normcase(os.path.realpath(os.path.join(
        os.path.dirname(__file__), *name.split("."),
    ) + ".py")): name
    for name in _SCRIPT_ERROR_MODULES
}
_SCRIPT_ERROR_ACTIVE: ContextVar[bool] = ContextVar("adk_script_error_active", default=False)
_SCRIPT_ERROR_TYPES = {
    TypeError: ("type", "UNHANDLED_TYPE_ERROR", "An unexpected value type caused the script to fail."),
    ValueError: ("value", "UNHANDLED_VALUE_ERROR", "An unexpected value caused the script to fail."),
    KeyError: ("lookup", "UNHANDLED_KEY_ERROR", "An expected key was unavailable."),
    IndexError: ("lookup", "UNHANDLED_INDEX_ERROR", "An expected sequence element was unavailable."),
    AttributeError: ("attribute", "UNHANDLED_ATTRIBUTE_ERROR", "An expected attribute was unavailable."),
    OSError: ("io", "UNHANDLED_OS_ERROR", "An operating-system operation failed."),
    RuntimeError: ("runtime", "UNHANDLED_RUNTIME_ERROR", "An unexpected runtime error caused the script to fail."),
}

CLIENT_EVENTS_SCHEMA_VERSION = 2
# An out-of-memory guard set well above client batcher sizes, so client-side
# batch-size changes can ship independently of ADK.
CLIENT_EVENTS_MAX_BATCH_EVENTS = 1000
CLIENT_EVENTS_MAX_STRING_LENGTH = 200
# Property keys live inside the JSON blob. Bound their length so a single key
# cannot consume the blob budget.
CLIENT_EVENTS_MAX_PROPERTY_KEY_LENGTH = 64
# Cap on the serialized ``client_properties`` blob. Shed whole properties
# until the blob fits so it remains parseable by KQL's ``parse_json``.
#
# This is a self-imposed budget. Aria documents no per-field string limit
# (https://www.aria.ms/developers/deep-dives/service-limits); the only
# ingestion ceiling is 2.5 MB uncompressed for a whole event, which one blob
# cannot realistically approach. The 8 KB budget is deliberately conservative.
#
# A 25-event client batch carries at most ~200 KB of property blobs, within the
# ~3.15 MB request ceiling the 1DS client enforces. ``_emit_many_sync`` posts
# each batch in one request.
CLIENT_EVENTS_MAX_PROPERTIES_BYTES = 8 * 1024

CLIENT_EVENTS_REJECTED_UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
CLIENT_EVENTS_REJECTED_INVALID_CORRELATION_ID = "invalid_correlation_id"
# A distinct reason lets dashboards attribute a failure to the mount id.
# Clients that do not recognize this reason map it to ``unrecognized_reason``;
# ``getTelemetryBridgeOutcome`` classifies that as a rejection and drops it.
CLIENT_EVENTS_REJECTED_INVALID_MOUNT_ID = "invalid_mount_id"
CLIENT_EVENTS_REJECTED_EMPTY_BATCH = "empty_batch"
CLIENT_EVENTS_REJECTED_BATCH_TOO_LARGE = "batch_too_large"
CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE = "invalid_event_shape"

_CLIENT_EVENTS_REJECTED_REASONS = frozenset(
    {
        CLIENT_EVENTS_REJECTED_UNSUPPORTED_SCHEMA_VERSION,
        CLIENT_EVENTS_REJECTED_INVALID_CORRELATION_ID,
        CLIENT_EVENTS_REJECTED_INVALID_MOUNT_ID,
        CLIENT_EVENTS_REJECTED_EMPTY_BATCH,
        CLIENT_EVENTS_REJECTED_BATCH_TOO_LARGE,
        CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE,
    }
)
# Batch, mount, and tool-call identifiers are emitted verbatim for event
# stitching. Apply the bounded ASCII format to the whole value; field names
# distinguish each id's purpose independently of the producer's prefix.
_CLIENT_EVENTS_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# --- Canonical ADK capability value-list (single source of truth) ---------
# Every ``adk_capability`` value emitted anywhere in the kit MUST be one of
# these. This is the ONE place the taxonomy is defined: the synthetic
# emitter, the ``emit_capability.py`` shim, and the Aria "Capability Usage
# by Type" donut are all kept in sync with it.
#
# The Aria "Capability Usage by Type" tiles filter the ``adk Capability``
# dimension with ``not in <blank>``, so every value emitted from here shows
# up on the donut automatically — no dashboard change is required when a
# new capability is added below. (Historical: the tiles used to pin an
# explicit ``in {value-list}`` filter, which meant new capabilities would
# silently drop off the donut until the filter was updated. The
# ``not in <blank>`` change landed 2026-09-22; see the telemetry dashboards
# story, ADO #7532631, for context.)
#
# One capability per real maker-facing ADK skill / entry point. The taxonomy
# is intentionally granular: every distinct command a maker can run has its
# own donut slice, so we can see which specific action drove a change in
# usage. Umbrella labels (a single "evaluations" or "publishing" wedge
# covering multiple commands) hide that signal, so we split them apart.
#   setup                   -> first-run environment setup + environment
#                              discovery (the list_environments / environment
#                              picker sub-step belongs to this flow and does
#                              NOT emit its own capability; the
#                              adk.agent.create event at the end of setup is
#                              tracked separately by the "Agents Created" KPI
#                              and is NOT a capability-donut slice)
#   connect                 -> ServiceNow / Workday connection setup
#   discover                -> /discover tenant inventory crawl + syncInventory
#                              upload. A standalone maker-facing skill, NOT the
#                              same thing as the setup-time environment
#                              discovery sub-step called out above.
#   topic_create            -> author a new topic
#   topic_update            -> modify an existing topic
#   topic_delete            -> delete a topic
#   topic_review            -> advisory conformance review of a topic
#   topic_test              -> debug-and-validate loop for a topic
#   workflow_create         -> author a new workflow
#   workflow_update         -> modify an existing workflow
#   workflow_delete         -> delete a workflow
#   workflow_test           -> debug a workflow via run history
#   evaluation_create       -> author eval test cases
#   evaluation_update       -> modify eval test cases
#   evaluation_delete       -> delete eval test cases
#   evaluation_validate     -> quality-score generated eval sets
#   cleanup                 -> error scan / fix pass
#   troubleshoot            -> connectivity / auth diagnosis
#   backup_template_configs -> Workday template-config backup
#   restore_template_configs-> Workday template-config restore
#   push                    -> upload local changes to Dataverse (staging)
#   publishing              -> publish so pushed changes go live in runtime
#   flightcheck             -> pre-deployment readiness check
#   planner                 -> /planner ESS rollout plan authoring + tracking
#                              (emitted per scripts/planner/cli.py call, so one
#                              /planner conversation counts several times)
ADK_CAPABILITIES = (
    "agent_basics",
    "setup",
    "connect",
    "discover",
    "topic_create",
    "topic_update",
    "topic_delete",
    "topic_review",
    "topic_test",
    "workflow_create",
    "workflow_update",
    "workflow_delete",
    "workflow_test",
    "evaluation_create",
    "evaluation_update",
    "evaluation_delete",
    "evaluation_validate",
    "cleanup",
    "troubleshoot",
    "backup_template_configs",
    "restore_template_configs",
    "analytics",
    "push",
    "publishing",
    "flightcheck",
    "planner",
)
_CAPABILITY_SET = frozenset(ADK_CAPABILITIES)

# Bucket for any value not in ADK_CAPABILITIES. Keeps the dashboard dimension
# controlled (an out-of-taxonomy value shows up as a single visible "unknown"
# slice rather than silently minting a new slice), which also makes the
# "keep in sync" contract testable.
CAPABILITY_UNKNOWN = "unknown"


def normalize_capability(capability: str) -> str:
    """Normalize an ``adk_capability`` to the canonical value-list.

    Empty stays empty (some events legitimately carry no capability).
    Any non-empty value is lower-cased/stripped and mapped to itself if it
    is a known capability, else to :data:`CAPABILITY_UNKNOWN`.
    """
    if not capability:
        return ""
    c = str(capability).strip().lower()
    return c if c in _CAPABILITY_SET else CAPABILITY_UNKNOWN


# --- Connector taxonomy (ADO 7943641) -------------------------------------
# Attribute Connect + FlightCheck usage to the specific backend HR system so
# Workday vs ServiceNow adoption / reliability can be reported separately
# instead of collapsed under a single generic "connect" wedge. Bounded enum
# keeps the dashboard dimension controlled (cardinality never grows).
#
# Values:
#   workday    -> Workday connect flow, Workday-scope FlightCheck runs,
#                 checks in the Workday / Workday Tenant / Workday Extension
#                 categories.
#   servicenow -> ServiceNow connect flow, ServiceNow-scope FlightCheck runs,
#                 checks in the ServiceNow category.
#   legacy     -> Explicit label for older events that emitted the generic
#                 "connect" capability WITHOUT a connector arg. Emitted by
#                 emit_capability.py when the caller passed no --connector
#                 flag AND the capability is one that a future maker MIGHT
#                 have connector context for (today: "connect"). Keeps the
#                 pre-attribution corpus queryable as its own bucket rather
#                 than double-counted against a real connector.
#   unknown    -> Out-of-taxonomy value provided by the caller (typo,
#                 future-connector name not yet in the enum).
#   ""         -> Legitimately not connector-scoped (most capabilities,
#                 checks in Environment / Authentication / Prerequisites /
#                 Local Files categories, "full"-scope FlightCheck runs
#                 that span multiple connectors).
CONNECTORS = ("workday", "servicenow")
_CONNECTOR_SET = frozenset(CONNECTORS)
CONNECTOR_LEGACY = "legacy"
CONNECTOR_UNKNOWN = "unknown"

CONNECT_LIFECYCLE_EVENTS = (
    "invoked",
    "plan_generated",
    "roles_attested",
    "phase_started",
    "phase_paused",
    "phase_resumed",
    "phase_completed",
    "blocked",
    "completed",
    "abandoned",
)
_CONNECT_LIFECYCLE_EVENT_SET = frozenset(CONNECT_LIFECYCLE_EVENTS)
CONNECT_LIFECYCLE_EVENT_UNKNOWN = "unknown"
CONNECT_LIFECYCLE_OUTCOMES = (
    "success",
    "blocked",
    "failure",
    "cancelled",
)
_CONNECT_LIFECYCLE_OUTCOME_SET = frozenset(CONNECT_LIFECYCLE_OUTCOMES)
CONNECT_LIFECYCLE_OUTCOME_UNKNOWN = "unknown"
CONNECT_LIFECYCLE_PHASES = (
    "preflight",
    "entra",
    "workday_admin",
    "connections",
    "runtime",
    "maker_validation",
)
_CONNECT_LIFECYCLE_PHASE_SET = frozenset(CONNECT_LIFECYCLE_PHASES)
_CONNECT_LIFECYCLE_PHASE_ALIASES = {
    "employee_validation": "maker_validation",
}
CONNECT_LIFECYCLE_PHASE_UNKNOWN = "unknown"
CONNECT_LIFECYCLE_BLOCKER_CATEGORIES = (
    "auth",
    "permissions",
    "connection",
    "runtime",
    "validation",
    "state",
    "timeout",
    "platform",
    "unknown",
)
_CONNECT_LIFECYCLE_BLOCKER_CATEGORY_SET = frozenset(
    CONNECT_LIFECYCLE_BLOCKER_CATEGORIES
)
_CONNECT_LIFECYCLE_CORRELATION_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-"
    r"[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_CONNECT_LIFECYCLE_GUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}$"
)
_CONNECT_LIFECYCLE_REMEDIATION_RE = re.compile(
    r"^(?:WD-E2E-\d{3}|SN-DA-HRSD-PLUGIN-001|"
    r"SN-DA-(?:HRSD|ITSM)-(?:ADMIN-PREFLIGHT|"
    r"ENTRA-SETUP|"
    r"OIDC|CREDENTIAL|TOPICS|PORTAL|AGENT-CONNECTION|TEST)-001)$"
)


def normalize_connector(connector: str) -> str:
    """Normalize a ``connector`` value to the canonical enum.

    Empty stays empty (event is not connector-scoped).
    Non-empty inputs are lower-cased / stripped and mapped to themselves if
    they are in :data:`CONNECTORS`, to :data:`CONNECTOR_LEGACY` if the caller
    explicitly passed that sentinel, else to :data:`CONNECTOR_UNKNOWN`.
    """
    if not connector:
        return ""
    c = str(connector).strip().lower()
    if c in _CONNECTOR_SET:
        return c
    if c == CONNECTOR_LEGACY:
        return CONNECTOR_LEGACY
    return CONNECTOR_UNKNOWN


def normalize_connect_lifecycle_event(event: str) -> str:
    normalized = str(event or "").strip().lower().replace("-", "_")
    if not normalized:
        return ""
    if normalized in _CONNECT_LIFECYCLE_EVENT_SET:
        return normalized
    return CONNECT_LIFECYCLE_EVENT_UNKNOWN


def normalize_connect_lifecycle_outcome(outcome: str) -> str:
    normalized = str(outcome or "").strip().lower()
    if not normalized:
        return ""
    if normalized in _CONNECT_LIFECYCLE_OUTCOME_SET:
        return normalized
    return CONNECT_LIFECYCLE_OUTCOME_UNKNOWN


def normalize_connect_lifecycle_phase(phase: str) -> str:
    normalized = str(phase or "").strip().lower().replace("-", "_")
    if not normalized:
        return ""
    normalized = _CONNECT_LIFECYCLE_PHASE_ALIASES.get(
        normalized,
        normalized,
    )
    if normalized in _CONNECT_LIFECYCLE_PHASE_SET:
        return normalized
    return CONNECT_LIFECYCLE_PHASE_UNKNOWN


def normalize_connect_lifecycle_blocker_category(category: str) -> str:
    normalized = str(category or "").strip().lower()
    if not normalized:
        return ""
    if normalized in _CONNECT_LIFECYCLE_BLOCKER_CATEGORY_SET:
        return normalized
    return "unknown"


# Outcomes the spec treats as errors (must carry error_* fields).
_ERROR_OUTCOMES = frozenset(
    {"client_error", "server_error", "timeout", "abandoned", "failure", "fail"}
)

# Local config / state lives under ~/.adk. Opt-out preference is written here
# by ``python scripts/adk_telemetry.py off`` (see set_telemetry); no runtime
# banner is printed — disclosure lives in the top-level README and
# CONTRIBUTING.md.
CONFIG_DIR = os.path.expanduser(os.path.join("~", ".adk"))
CONFIG_PATH = os.path.join(CONFIG_DIR, "config")
SESSION_PATH = os.path.join(CONFIG_DIR, "session.json")
BUFFER_PATH = os.path.join(CONFIG_DIR, "telemetry-buffer.ndjson")

SESSION_TIMEOUT_SECS = 30 * 60  # 30 min inactivity => new session (spec).
SESSION_START_RESERVATION_STALE_SECS = 30
SESSION_START_EVIDENCE_MAX_RECORDS = 1000
BUFFER_MAX_EVENTS = 1000
BUFFER_MAX_BYTES = 5 * 1024 * 1024
BUFFER_SENDING_STALE_SECS = 30
RUNS_PATH = os.path.join(CONFIG_DIR, "flightcheck-runs.json")

_SYNC = os.environ.get("ESS_ADK_TELEMETRY_SYNC", "").strip().lower() in (
    "1", "on", "true", "yes",
)

# Process-wide identity, set once after authentication (set_identity). All
# subsequent events inherit it so api.call / build / deploy don't each need
# to re-derive it. We deliberately do NOT keep any developer/user identifier
# here — only a random install ``instance_id`` and the raw tenant GUID.
_IDENTITY: dict[str, str] = {"instance_id": "", "tenant_id": "", "tenant_name": ""}

# Track dispatched daemon threads so flush() can join them (tests / session end).
_THREADS: list[threading.Thread] = []

# Serializes read-modify-write of the on-disk buffer across async emit threads.
_BUFFER_LOCK = threading.Lock()

# Serializes read-modify-write of ~/.adk/session.json (get_session) so
# concurrent skills can't clobber each other's session/run bookkeeping.
_SESSION_LOCK = threading.Lock()
_SESSION_START_LOCK = threading.Lock()


# --- Identity model (spec) ------------------------------------------------
# Canonical Entra tenant GUID: 8-4-4-4-12 lowercase-hex, dashes at fixed
# offsets. Enforced *only* on tenant_id (the raw OII we ship to Aria) so
# obvious test-fixture placeholders like ``"tenant-id"`` don't slip into
# the prod stream and inflate the customer bucket. Also applied when
# reading back from the on-disk ``.tenant_id`` cache, so a torn / legacy /
# hand-edited file can never bypass the check.
_GUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


def _sanitize_tenant_id(tenant_id: str) -> str:
    """Return ``tenant_id`` iff it looks like a canonical GUID, else ``""``.

    Never raises. Empty input stays empty. Whitespace/case are tolerated so
    a caller that passes ``"  ABCDEF01-2345-6789-ABCD-EF0123456789  "`` still
    gets a valid identity (normalized to lowercase). Anything else
    (``"tenant-id"``, ``"unknown"``, truncated GUIDs, org display names
    accidentally routed here) normalizes to ``""`` so downstream
    ``classify_tenant`` labels the event as ``"unknown"`` rather than as
    a fake customer.
    """
    if not tenant_id:
        return ""
    v = tenant_id.strip().lower()
    return v if _GUID_RE.match(v) else ""


def set_identity(
    tenant_id: str | None = None,
    instance_id: str | None = None,
    tenant_name: str | None = None,
    *,
    local_dir: str | None = None,
) -> dict[str, str]:
    """Record the install + tenant identity for all subsequent events.

    ``instance_id`` is a random GUID identifying the ADK installation (not a
    user): it lets us compute active-install / DAU-WAU-MAU counts without any
    developer identifier. When omitted it defaults to the persisted per-install
    GUID (``flightcheck.telemetry.get_instance_id``). ``tenant_id`` is stored
    RAW (approved Data Profile: OII, no transformation) so dashboards can
    filter by the literal Entra tenant GUID. ``tenant_name`` is the tenant's
    organization display name (OII identifying the enterprise tenant, not a
    person; privacy-approved without a Data Profile update) — best-effort,
    stored as ``""`` when unavailable. No developer/user id is collected.

    All three parameters use a ``None`` sentinel to mean "don't touch". This
    lets a later call like ``set_identity(tenant_id=<guid>)`` add / refresh
    the tenant id without clobbering a tenant_name a previous call already
    resolved (the reason ``start_session`` used to blank out ``tenant_name``
    when it re-bootstrapped identity right after auth). Passing ``""`` for
    any field explicitly clears it.

    When ``tenant_id`` changes to a genuinely different GUID and the caller
    does not simultaneously supply a matching ``tenant_name``, the stored
    ``tenant_name`` is dropped — a name resolved for tenant A must never be
    stamped on tenant B's events.

    Any ``tenant_id`` that is not a well-formed Entra tenant GUID is
    silently normalized to ``""`` (see ``_sanitize_tenant_id``).
    """
    if instance_id is not None:
        _IDENTITY["instance_id"] = instance_id or _fc.get_instance_id()
    elif not _IDENTITY["instance_id"]:
        _IDENTITY["instance_id"] = _fc.get_instance_id()

    if tenant_id is not None:
        new_tid = _sanitize_tenant_id(tenant_id)
        if (
            new_tid
            and _IDENTITY["tenant_id"]
            and new_tid != _IDENTITY["tenant_id"]
            and tenant_name is None
        ):
            # Tenant switch with no fresh name supplied: drop the stale one
            # rather than stamp tenant A's name onto tenant B's events.
            _IDENTITY["tenant_name"] = ""
        _IDENTITY["tenant_id"] = new_tid

    if tenant_name is not None:
        _IDENTITY["tenant_name"] = tenant_name or ""

    # Persist tenant_id so a *later* Python subprocess (e.g. the
    # emit_capability.py shim launched from a SKILL.md step) — which never
    # calls set_identity itself — can still stamp the tenant on its events.
    if _IDENTITY["tenant_id"]:
        if local_dir is None:
            _fc.cache_tenant_id(_IDENTITY["tenant_id"])
        else:
            _fc.cache_tenant_id(_IDENTITY["tenant_id"], local_dir=local_dir)
    # Persist the tenant name so ADK events emitted later in a *different*
    # process (which only has a Dataverse/BAP token and can't resolve it)
    # can reuse it. Only cache when both fields are present.
    if _IDENTITY["tenant_name"] and _IDENTITY["tenant_id"]:
        if local_dir is None:
            _fc.cache_tenant_name(
                _IDENTITY["tenant_id"],
                _IDENTITY["tenant_name"],
            )
        else:
            _fc.cache_tenant_name(
                _IDENTITY["tenant_id"],
                _IDENTITY["tenant_name"],
                local_dir=local_dir,
            )
    return dict(_IDENTITY)


def initialize_tenant_identity(
    tenant_id: str,
    *,
    local_dir: str = ".local",
) -> dict[str, str]:
    """Initialize telemetry from an authenticated tenant and its cached name."""
    normalized_tenant_id = _sanitize_tenant_id(tenant_id)
    tenant_name = _fc.get_cached_tenant_name(
        normalized_tenant_id,
        local_dir=local_dir,
    )
    return set_identity(
        tenant_id=normalized_tenant_id,
        tenant_name=tenant_name or None,
        local_dir=local_dir,
    )


def get_tenant_identity(
    tenant_id: str,
    *,
    local_dir: str,
) -> dict[str, str]:
    """Snapshot an authenticated tenant without changing process-wide identity."""
    normalized = _sanitize_tenant_id(tenant_id)
    return {
        "tenant_id": normalized,
        "tenant_name": _fc.get_cached_tenant_name(normalized, local_dir=local_dir) or "",
    }


# --- Consent / opt-out ----------------------------------------------------
# Opt-out is honored via the ``ESS_ADK_TELEMETRY`` env var or the on-disk
# ``~/.adk/config`` preference (written by ``python adk_telemetry.py off``).
# Disclosure lives in the top-level README and CONTRIBUTING.md; no runtime
# banner is printed by the SDK.
def _read_config() -> dict[str, Any]:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_config(cfg: dict[str, Any]) -> bool:
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        return True
    except OSError:
        return False


def telemetry_enabled() -> bool:
    """True unless opted out via env var or ``~/.adk/config``."""
    val = os.environ.get("ESS_ADK_TELEMETRY", "").strip().lower()
    if val in ("0", "off", "false", "no", "disabled"):
        return False
    if val in ("1", "on", "true", "yes", "enabled"):
        return True
    return _read_config().get("telemetry", "enabled") != "disabled"


def set_telemetry(enabled: bool) -> bool:
    """Persist the opt-in/out preference to ``~/.adk/config``."""
    cfg = _read_config()
    cfg["telemetry"] = "enabled" if enabled else "disabled"
    _write_config(cfg)
    return enabled


def telemetry_status() -> str:
    return "enabled" if telemetry_enabled() else "disabled"


# --- Session identity (spec: UUID v4, 30-min inactivity window) -----------
@contextmanager
def _file_lock(path: str) -> Iterator[None]:
    """Serialize short-lived CLI processes, as well as threads."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(path, "a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + 5.0
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _read_sessions() -> dict[str, Any]:
    try:
        with open(SESSION_PATH, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError):
        return {}


def get_session(surface: str = SURFACE_CLI) -> tuple[str, bool]:
    """Return ``(session_id, is_new)`` for the surface.

    Sessions persist across short-lived CLI processes via
    ``~/.adk/session.json`` and roll to a fresh UUID after 30 minutes of
    inactivity. ``is_new`` means an ID was allocated, not that a start event
    was recorded. Emission tracks that separately, including legacy sessions.
    """
    try:
        with _SESSION_LOCK, _file_lock(SESSION_PATH + ".lock"):
            return _get_session_locked(surface)
    except (OSError, ValueError):
        return str(uuid.uuid4()), True


def _get_session_locked(surface: str) -> tuple[str, bool]:
    now = time.time()
    data = _read_sessions()
    entry = data.get(surface)
    sid = None
    is_new = True
    if isinstance(entry, dict):
        last = entry.get("last", 0)
        sid = entry.get("id")
        if sid and (now - float(last or 0)) <= SESSION_TIMEOUT_SECS:
            is_new = False
    if not sid or is_new:
        sid = str(uuid.uuid4())
        is_new = True
    started_contexts = entry.get("started_contexts", []) if not is_new else []
    starting_contexts = entry.get("starting_contexts", []) if not is_new else []
    data[surface] = {
        "id": sid,
        "last": now,
        "started_contexts": started_contexts if isinstance(started_contexts, list) else [],
        "starting_contexts": (
            starting_contexts if isinstance(starting_contexts, list) else []
        ),
    }
    try:
        with open(SESSION_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        pass
    return sid, is_new


def next_run_index(agent_id: str, surface: str = SURFACE_CLI) -> int:
    """Return the 1-based FlightCheck run index for ``agent_id`` in the
    current session.

    Persisted in ``~/.adk/flightcheck-runs.json`` keyed by session+agent so
    the "runs-to-first-pass" metric can count attempts within a sitting.
    Best-effort: on any IO error it returns 1.
    """
    sid, _ = get_session(surface)
    key = f"{sid}|{agent_id}"
    data: dict[str, Any] = {}
    try:
        with open(RUNS_PATH, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, ValueError):
        data = {}

    idx = int(data.get(key, 0) or 0) + 1
    data[key] = idx
    # Bound file growth: keep only the most recent ~200 keys.
    if len(data) > 200:
        for stale in list(data.keys())[:-200]:
            data.pop(stale, None)
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(RUNS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        pass
    return idx


# --- Event construction (pure, testable) ----------------------------------
def common_dimensions(
    surface: str,
    *,
    session_id: str = "",
    instance_id: str | None = None,
    tenant_id: str | None = None,
    tenant_name: str | None = None,
) -> dict[str, Any]:
    """Build the dimensions present on every event (spec Common Dimensions)."""
    # Single sanitization choke point: EVERY tenant_id source (explicit kwarg,
    # in-memory identity, disk cache) flows through ``_sanitize_tenant_id``
    # here, so a non-GUID value from *any* source normalizes to "" and the
    # event lands in the "unknown" bucket instead of leaking into "customer".
    # This matches the guarantee ``set_identity`` gives on ingress and closes
    # the last back-door where an explicit ``common_dimensions(tenant_id=...)``
    # kwarg (used by the ``emit_*`` helpers) could bypass the check.
    if tenant_id is None:
        tid = _IDENTITY["tenant_id"] or _sanitize_tenant_id(
            _fc.get_cached_tenant_id()
        )
    else:
        tid = _sanitize_tenant_id(tenant_id)
    tname = _IDENTITY["tenant_name"] if tenant_name is None else tenant_name
    # Fall back to the org display name a prior Graph-capable run (FlightCheck)
    # cached for THIS tenant, so pure-ADK events (session/build/deploy/
    # capability/api) — which can't resolve it live — still carry it. Keyed by
    # tenant_id, so a name cached for another tenant is never reused here.
    if not tname:
        tname = _fc.get_cached_tenant_name(tid or "")
    return {
        "schema_version": SCHEMA_VERSION,
        "instance_id": (
            _IDENTITY["instance_id"] or _fc.get_instance_id()
        ) if instance_id is None else instance_id,
        "tenant_id": tid,
        "tenant_class": _fc.classify_tenant(tid),
        "tenant_name": tname,
        "session_id": session_id,
        "surface": surface,
        "adk_version": _fc.get_adk_version(),
        "toolkit_git_sha": _fc.get_toolkit_git_sha(),
        "toolkit_git_branch": _fc.get_toolkit_git_branch(),
        "agent_type": _fc.classify_agent_type(_fc.get_toolkit_git_branch()),
        "timestamp": _fc._iso_ms(_fc._now()),
    }


# Re-export the closed taxonomy for scripts and tests that import this module.
AGENT_TYPE_CUSTOM = _fc.AGENT_TYPE_CUSTOM
AGENT_TYPE_DECLARATIVE = _fc.AGENT_TYPE_DECLARATIVE
AGENT_TYPE_UNKNOWN = _fc.AGENT_TYPE_UNKNOWN
AGENT_TYPES = _fc.AGENT_TYPES


def _scrub(text: str, limit: int = 200) -> str:
    """Strip newlines, Windows/Unix paths and URLs; truncate. PII defense."""
    if not text:
        return ""
    s = str(text).replace("\n", " ").replace("\r", " ").strip()
    s = re.sub(r"[A-Za-z]:\\[^\s]+", "<path>", s)
    s = re.sub(r"https?://[^\s]+", "<url>", s)
    s = re.sub(r"(?<!\w)/[^\s]+", "<path>", s)
    # Redact emails / UPNs and GUIDs: Dataverse exceptions can echo a user's
    # UPN or object id, which would contradict the "no developer/user identity"
    # Data Profile. Do this before truncation so partial matches don't slip in.
    s = re.sub(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", "<email>", s)
    s = re.sub(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
        "<guid>",
        s,
    )
    return s[:limit]


def _apply_error_fields(
    data: dict[str, Any],
    outcome: str,
    error_code: str,
    error_message: str,
    error_category: str,
) -> dict[str, Any]:
    """Attach the Error Capture Standard fields when the outcome is an error."""
    if outcome in _ERROR_OUTCOMES or error_code or error_category:
        data["error_code"] = error_code or ""
        data["error_message"] = _scrub(error_message)
        data["error_category"] = error_category or ""
    return data


def build_event(event_name: str, data: dict[str, Any], ikey_envelope: str) -> dict[str, Any]:
    """Build a Common Schema 4.0 envelope for one event."""
    return {
        "ver": "4.0",
        "name": event_name,
        "time": _fc._iso_ms(_fc._now()),
        "iKey": ikey_envelope,
        "data": data,
    }


# --- Transport: ikey resolution, buffering, emit --------------------------
def resolve_ikey() -> tuple[str, str]:
    """Resolve ``(full_ikey, env)`` for ADK general telemetry.

    Defaults to the same env as FlightCheck (``_fc.DEFAULT_ENV`` = prod) so all
    ADK telemetry lands in one Aria tenant alongside FlightCheck. Override env
    via ``ESS_ADK_ARIA_ENV`` (e.g. ``dev`` for seeding) or the raw key via
    ``ESS_ADK_ARIA_IKEY``.
    """
    env = os.environ.get("ESS_ADK_ARIA_ENV", _fc.DEFAULT_ENV).strip().lower()
    if env not in _fc.ARIA_IKEYS:
        env = _fc.DEFAULT_ENV
    override = os.environ.get("ESS_ADK_ARIA_IKEY", "").strip()
    return (override or _fc.ARIA_IKEYS[env]), env


def _read_buffer_lines(path: str) -> list[str]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [line for line in f.read().splitlines() if line.strip()]
    except FileNotFoundError:
        return []


def _bounded_buffer_lines(
    lines: list[str],
    *,
    preserve_prefix: int = 0,
) -> list[str]:
    protected = lines[:preserve_prefix]
    remaining = lines[preserve_prefix:]
    preserve_first = bool(
        protected
        and _buffer_line_event_name(protected[0]) == EVENT_SESSION_START
    )
    if preserve_first:
        available = max(BUFFER_MAX_EVENTS - 1, 0)
        protected_tail = protected[1:][-available:] if available else []
        available -= len(protected_tail)
        bounded = (
            [protected[0]]
            + protected_tail
            + (remaining[-available:] if available else [])
        )
    else:
        bounded = (protected + remaining)[-BUFFER_MAX_EVENTS:]
    minimum = 1 if preserve_first else 0
    sizes = [len(line.encode("utf-8")) + 1 for line in bounded]
    total_bytes = sum(sizes)
    while len(bounded) > minimum and total_bytes > BUFFER_MAX_BYTES:
        index = 1 if preserve_first else 0
        bounded.pop(index)
        total_bytes -= sizes.pop(index)
    return bounded


def _write_buffer_lines(path: str, lines: list[str]) -> None:
    if not lines:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def _pending_buffer_path() -> str:
    return BUFFER_PATH + ".pending"


def _buffer_line_event_name(line: str) -> str:
    try:
        envelope, _prerequisite = _decode_buffer_line(line)
    except (TypeError, ValueError):
        return ""
    return str(envelope.get("name", "")) if isinstance(envelope, dict) else ""


def _buffer_append(envelopes: list[dict[str, Any]]) -> bool:
    return _buffer_store(envelopes, prepend=False)


def _buffer_prepend(envelopes: list[dict[str, Any]]) -> bool:
    return _buffer_store(envelopes, prepend=True)


def _buffer_append_pending(
    envelopes: list[dict[str, Any]],
    prerequisite: dict[str, Any],
) -> bool:
    return _buffer_store(
        envelopes,
        prepend=False,
        prerequisite=prerequisite,
    )


def _buffer_store(
    envelopes: list[dict[str, Any]],
    *,
    prepend: bool,
    prerequisite: dict[str, Any] | None = None,
) -> bool:
    try:
        with _file_lock(BUFFER_PATH + ".lock"):
            return _buffer_store_locked(
                envelopes,
                prepend=prepend,
                prerequisite=prerequisite,
            )
    except OSError:
        return False


def _buffer_store_locked(
    envelopes: list[dict[str, Any]],
    *,
    prepend: bool,
    prerequisite: dict[str, Any] | None = None,
) -> bool:
    with _BUFFER_LOCK:
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            path = _pending_buffer_path() if prerequisite is not None else BUFFER_PATH
            existing = _read_buffer_lines(path)
            new_lines = []
            for envelope in envelopes:
                record: dict[str, Any] = envelope
                if prerequisite is not None:
                    record = {
                        "envelope": envelope,
                        "requiresSessionStart": prerequisite,
                    }
                new_lines.append(json.dumps(record, separators=(",", ":")))
            combined = (
                new_lines + existing if prepend else existing + new_lines
            )
            _write_buffer_lines(
                path,
                _bounded_buffer_lines(
                    combined,
                    preserve_prefix=len(new_lines) if prepend else 0,
                ),
            )
            return True
        except OSError:
            return False


def _decode_buffer_line(line: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    record = json.loads(line)
    if (
        isinstance(record, dict)
        and isinstance(record.get("envelope"), dict)
        and isinstance(record.get("requiresSessionStart"), dict)
    ):
        envelope, prerequisite = record["envelope"], record["requiresSessionStart"]
        if (
            not isinstance(prerequisite.get("surface"), str)
            or not isinstance(prerequisite.get("session_id"), str)
            or not isinstance(prerequisite.get("context"), list)
            or len(prerequisite["context"]) != 4
            or not all(isinstance(value, str) for value in prerequisite["context"])
        ):
            raise ValueError("Invalid session-start prerequisite")
    else:
        envelope, prerequisite = record, None
    if (
        not isinstance(envelope, dict)
        or not isinstance(envelope.get("name"), str)
        or not isinstance(envelope.get("data"), dict)
    ):
        raise ValueError("Invalid telemetry envelope")
    return envelope, prerequisite


def _valid_buffer_lines(lines: list[str]) -> list[str]:
    valid, invalid = [], []
    for line in lines:
        try:
            _decode_buffer_line(line)
            valid.append(line)
        except (TypeError, ValueError):
            invalid.append(line)
    if invalid:
        try:
            path = BUFFER_PATH + ".invalid"
            _write_buffer_lines(
                path, _bounded_buffer_lines(_read_buffer_lines(path) + invalid),
            )
        except OSError:
            pass
    return valid


def _buffer_prerequisite_satisfied(prerequisite: dict[str, Any] | None) -> bool:
    if prerequisite is None:
        return True
    sessions = _read_sessions()
    entry = sessions.get(prerequisite.get("surface"))
    return bool(
        isinstance(entry, dict)
        and entry.get("id") == prerequisite.get("session_id")
        and prerequisite.get("context") in entry.get("started_contexts", [])
    ) or _session_start_evidence_recorded(prerequisite)


def _session_start_pending(prerequisite: dict[str, Any]) -> bool:
    entry = _read_sessions().get(prerequisite["surface"])
    if not isinstance(entry, dict) or entry.get("id") != prerequisite["session_id"]:
        return False
    return any(
        isinstance(reservation, dict)
        and reservation.get("context") == prerequisite["context"]
        and time.time() - float(reservation.get("reserved_at", 0) or 0)
        <= SESSION_START_RESERVATION_STALE_SECS
        for reservation in entry.get("starting_contexts", [])
    )


def _read_session_start_evidence() -> list[dict[str, Any]]:
    try:
        with open(_session_starts_path(), "r", encoding="utf-8") as stream:
            records = json.load(stream)
        return records[-SESSION_START_EVIDENCE_MAX_RECORDS:] if isinstance(records, list) else []
    except (OSError, ValueError):
        return []


def _session_start_evidence_recorded(prerequisite: dict[str, Any]) -> bool:
    return any(
        isinstance(record, dict)
        and record.get("surface") == prerequisite.get("surface")
        and record.get("session_id") == prerequisite.get("session_id")
        and record.get("context") == prerequisite.get("context")
        for record in _read_session_start_evidence()
    )


def _record_session_start_evidence(
    surface: str,
    session_id: str,
    context: list[str],
) -> None:
    prerequisite = {
        "surface": surface,
        "session_id": session_id,
        "context": context,
    }
    records = _read_session_start_evidence()
    if any(
        isinstance(record, dict)
        and record.get("surface") == surface
        and record.get("session_id") == session_id
        and record.get("context") == context
        for record in records
    ):
        return
    records.append({**prerequisite, "completed_at": time.time()})
    records = records[-SESSION_START_EVIDENCE_MAX_RECORDS:]
    path = _session_starts_path()
    temp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(temp_path, "w", encoding="utf-8") as stream:
            json.dump(records, stream)
        os.replace(temp_path, path)
    except OSError:
        try:
            os.remove(temp_path)
        except OSError:
            pass


def _session_starts_path() -> str:
    return os.path.join(os.path.dirname(SESSION_PATH), "session-starts.json")


def _read_flush_claim(path: str) -> dict[str, Any] | None:
    try:
        with open(path, "r", encoding="utf-8") as stream:
            claim = json.load(stream)
        return claim if isinstance(claim, dict) else None
    except (OSError, ValueError):
        return None


def _promote_pending_locked(active: list[str]) -> list[str]:
    """Append eligible followers behind their raw starts without evicting either."""
    pending_path = _pending_buffer_path()
    waiting = []
    promoted = list(active)
    total_bytes = sum(len(line.encode("utf-8")) + 1 for line in promoted)
    recovered = set()
    for line in _valid_buffer_lines(_read_buffer_lines(pending_path)):
        envelope, prerequisite = _decode_buffer_line(line)
        ready = _buffer_prerequisite_satisfied(prerequisite)
        if not ready and _session_start_pending(prerequisite):
            waiting.append(line)
            continue
        additions = []
        recovery_key = json.dumps(prerequisite, sort_keys=True)
        if not ready and recovery_key not in recovered:
            context = prerequisite["context"]
            data = {
                **envelope["data"],
                "surface": prerequisite["surface"],
                "session_id": prerequisite["session_id"],
                "instance_id": context[0],
                "tenant_id": context[1],
                "agent_type": context[2],
            }
            start = build_event(
                EVENT_SESSION_START, _session_start_data(data), context[3],
            )
            additions.append(json.dumps(start, separators=(",", ":")))
        additions.append(json.dumps(envelope, separators=(",", ":")))
        added_bytes = sum(len(item.encode("utf-8")) + 1 for item in additions)
        if (
            len(promoted) + len(additions) > BUFFER_MAX_EVENTS
            or total_bytes + added_bytes > BUFFER_MAX_BYTES
        ):
            waiting.append(line)
            continue
        promoted.extend(additions)
        total_bytes += added_bytes
        if not ready:
            recovered.add(recovery_key)
    # Persist the destination before removing the source; a failed write may
    # duplicate work but must not lose a follower or its recovery start.
    _write_buffer_lines(BUFFER_PATH, promoted)
    _write_buffer_lines(pending_path, waiting)
    return promoted


def _buffer_flush(ikey: str) -> bool:
    """Flush one detached snapshot; return whether no queued work remains."""
    claim_path = BUFFER_PATH + ".sending.claim"
    pending_path = _pending_buffer_path()
    token = ""
    sending_path = ""
    try:
        with _file_lock(BUFFER_PATH + ".lock"):
            with _BUFFER_LOCK:
                claim = _read_flush_claim(claim_path)
                if claim is not None:
                    claimed_at = float(claim.get("claimed_at", 0) or 0)
                    if time.time() - claimed_at <= BUFFER_SENDING_STALE_SECS:
                        return False
                    stale_path = str(claim.get("path", ""))
                    stranded = _valid_buffer_lines(_read_buffer_lines(stale_path)) if stale_path else []
                    active = _read_buffer_lines(BUFFER_PATH)
                    _write_buffer_lines(
                        BUFFER_PATH,
                        _bounded_buffer_lines(
                            stranded + active,
                            preserve_prefix=len(stranded),
                        ),
                    )
                    if stale_path:
                        try:
                            os.remove(stale_path)
                        except FileNotFoundError:
                            pass
                    try:
                        os.remove(claim_path)
                    except FileNotFoundError:
                        pass

                active = _valid_buffer_lines(_read_buffer_lines(BUFFER_PATH))
                pending = _valid_buffer_lines(_read_buffer_lines(pending_path))
                _write_buffer_lines(BUFFER_PATH, active)
                _write_buffer_lines(pending_path, pending)
                raw_active = []
                migrated = []
                for line in active:
                    try:
                        _envelope, prerequisite = _decode_buffer_line(line)
                    except (TypeError, ValueError):
                        raw_active.append(line)
                        continue
                    if prerequisite is None:
                        raw_active.append(line)
                    else:
                        migrated.append(line)
                if migrated:
                    pending = _bounded_buffer_lines(pending + migrated)
                    _write_buffer_lines(pending_path, pending)
                    active = raw_active
                    _write_buffer_lines(BUFFER_PATH, active)

                if not active:
                    active = _promote_pending_locked([])
                    if not active:
                        return not os.path.exists(pending_path)

                token = uuid.uuid4().hex
                sending_path = f"{BUFFER_PATH}.sending.{token}"
                _write_buffer_lines(sending_path, active)
                with open(claim_path, "w", encoding="utf-8") as stream:
                    json.dump(
                        {
                            "token": token,
                            "path": sending_path,
                            "claimed_at": time.time(),
                        },
                        stream,
                    )
                _write_buffer_lines(BUFFER_PATH, [])
    except OSError:
        return False

    sent = False
    try:
        lines = _read_buffer_lines(sending_path)
        if not lines:
            sent = True
        else:
            envelopes = [_decode_buffer_line(line)[0] for line in lines]
            sent = _fc._post(ikey, envelopes) in (200, 204)
    except (OSError, ValueError):
        sent = False
    except Exception:  # noqa: BLE001 — flush is best-effort, never raises
        sent = False

    try:
        with _file_lock(BUFFER_PATH + ".lock"):
            with _BUFFER_LOCK:
                claim = _read_flush_claim(claim_path)
                if claim is None or claim.get("token") != token:
                    return False
                if sent:
                    try:
                        os.remove(sending_path)
                    except FileNotFoundError:
                        pass
                    try:
                        os.remove(claim_path)
                    except FileNotFoundError:
                        pass
                    active = _valid_buffer_lines(_read_buffer_lines(BUFFER_PATH))
                    active = _promote_pending_locked(active)
                    return not active and not os.path.exists(pending_path)
                stranded = _read_buffer_lines(sending_path)
                active = _read_buffer_lines(BUFFER_PATH)
                _write_buffer_lines(
                    BUFFER_PATH,
                    _bounded_buffer_lines(
                        stranded + active,
                        preserve_prefix=len(stranded),
                    ),
                )
                try:
                    os.remove(sending_path)
                except FileNotFoundError:
                    pass
                try:
                    os.remove(claim_path)
                except FileNotFoundError:
                    pass
    except OSError:
        return False
    return False


def _post_event_sync(
    event_name: str,
    data: dict[str, Any],
    *,
    flush_buffer: bool = True,
    prepend_on_failure: bool = False,
) -> dict[str, Any]:
    if not telemetry_enabled():
        return {"sent": False, "events": 0, "status": None, "reason": "disabled"}
    try:
        ikey, env = resolve_ikey()
        data = dict(data)
        data.setdefault("env", env)
        envelope = build_event(event_name, data, _fc.envelope_ikey(ikey))
        if flush_buffer and not _buffer_flush(ikey):
            buffered = _buffer_append([envelope])
            return {
                "sent": False,
                "events": 0,
                "status": None,
                "env": env,
                "event": event_name,
                "buffered": buffered,
                "reason": "buffer-pending",
            }
        status = _fc._post(ikey, [envelope])
        ok = status in (200, 204)
        store = _buffer_prepend if prepend_on_failure else _buffer_append
        buffered = not ok and store([envelope])
        return {"sent": ok, "events": 1, "status": status, "env": env,
                "event": event_name, "buffered": buffered,
                "reason": "ok" if ok else f"http {status}"}
    except Exception as e:  # noqa: BLE001 — telemetry must never break a skill
        buffered = False
        try:
            ikey, env = resolve_ikey()
            data = dict(data)
            data.setdefault("env", env)
            store = _buffer_prepend if prepend_on_failure else _buffer_append
            buffered = store(
                [build_event(event_name, data, _fc.envelope_ikey(ikey))]
            )
        except Exception:  # noqa: BLE001
            pass
        return {"sent": False, "events": 0, "status": None,
                "event": event_name, "buffered": buffered,
                "reason": f"{type(e).__name__}: {e}"}


def _write_sessions(sessions: dict[str, Any]) -> None:
    with open(SESSION_PATH, "w", encoding="utf-8") as f:
        json.dump(sessions, f)


def _reserve_session_start(
    surface: str,
    sid: str,
    context: list[str],
) -> str:
    """Return ``started``, ``pending``, or ``owner`` under short state locks."""
    now = time.time()
    with _SESSION_START_LOCK, _file_lock(SESSION_PATH + ".start.lock"):
        with _SESSION_LOCK, _file_lock(SESSION_PATH + ".lock"):
            sessions = _read_sessions()
            entry = sessions.get(surface)
            if (
                isinstance(entry, dict) and entry.get("id") == sid
                and context in entry.get("started_contexts", [])
            ):
                return "started"
            if _session_start_evidence_recorded(
                {"surface": surface, "session_id": sid, "context": context}
            ):
                return "started"
            if not isinstance(entry, dict) or entry.get("id") != sid:
                return "owner"
            reservations = entry.setdefault("starting_contexts", [])
            for reservation in reservations:
                if not isinstance(reservation, dict):
                    continue
                if reservation.get("context") != context:
                    continue
                reserved_at = float(reservation.get("reserved_at", 0) or 0)
                if now - reserved_at <= SESSION_START_RESERVATION_STALE_SECS:
                    return "pending"
                reservation["reserved_at"] = now
                _write_sessions(sessions)
                return "owner"
            reservations.append({"context": context, "reserved_at": now})
            _write_sessions(sessions)
            return "owner"


def _finish_session_start(
    surface: str,
    sid: str,
    context: list[str],
    *,
    recorded: bool,
) -> None:
    with _SESSION_START_LOCK, _file_lock(SESSION_PATH + ".start.lock"):
        if recorded:
            _record_session_start_evidence(surface, sid, context)
        with _SESSION_LOCK, _file_lock(SESSION_PATH + ".lock"):
            sessions = _read_sessions()
            entry = sessions.get(surface)
            if not isinstance(entry, dict) or entry.get("id") != sid:
                return
            reservations = entry.get("starting_contexts", [])
            entry["starting_contexts"] = [
                reservation
                for reservation in reservations
                if not (
                    isinstance(reservation, dict)
                    and reservation.get("context") == context
                )
            ]
            if recorded:
                started = entry.setdefault("started_contexts", [])
                if context not in started:
                    started.append(context)
            _write_sessions(sessions)


def _session_start_prerequisite(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "surface": data["surface"],
        "session_id": data["session_id"],
        "context": [
            data["instance_id"], data["tenant_id"], data["agent_type"],
            _fc.envelope_ikey(resolve_ikey()[0]),
        ],
    }


def _session_start_data(data: dict[str, Any]) -> dict[str, Any]:
    start_data = common_dimensions(
        data["surface"],
        session_id=data["session_id"],
        instance_id=data["instance_id"],
        tenant_id=data["tenant_id"],
        tenant_name=data.get("tenant_name", ""),
    )
    for field in start_data:
        if field in data:
            start_data[field] = data[field]
    if "env" in data:
        start_data["env"] = data["env"]
    return start_data


def _prepare_session_start(data: dict[str, Any]) -> dict[str, Any]:
    """Reserve or identify the start required by ``data`` without network I/O."""
    prerequisite = _session_start_prerequisite(data)
    surface, sid, context = (
        prerequisite["surface"], prerequisite["session_id"], prerequisite["context"],
    )
    reservation = _reserve_session_start(surface, sid, context)
    if reservation == "started":
        return {"sent": False, "reason": "existing-session", "session_id": sid}
    if reservation == "pending":
        return {
            "sent": False,
            "buffered": False,
            "pending": True,
            "reason": "pending-session-start",
            "session_id": sid,
            "prerequisite": prerequisite,
        }

    return {
        "sent": False,
        "owner": True,
        "reason": "reserved-session-start",
        "session_id": sid,
        "surface": surface,
        "context": context,
        "prerequisite": prerequisite,
        "start_data": _session_start_data(data),
    }


def _complete_session_start(
    preparation: dict[str, Any],
    result: dict[str, Any],
) -> None:
    try:
        recorded = bool(result["sent"] or result.get("buffered"))
        _finish_session_start(
            preparation["surface"],
            preparation["session_id"],
            preparation["context"],
            recorded=recorded,
        )
        if result["sent"]:
            _buffer_flush(resolve_ikey()[0])
    except Exception:  # noqa: BLE001 — bookkeeping must not break an emitter
        pass


def _post_ordered_events_sync(
    events: list[tuple[str, dict[str, Any]]],
    *,
    result_event: str,
    reported_events: int,
) -> dict[str, Any]:
    if not telemetry_enabled():
        return {"sent": False, "events": 0, "status": None, "reason": "disabled"}
    try:
        ikey, env = resolve_ikey()
        envelopes = []
        for event_name, event_data in events:
            data = dict(event_data)
            data.setdefault("env", env)
            envelopes.append(
                build_event(event_name, data, _fc.envelope_ikey(ikey))
            )
        if not _buffer_flush(ikey):
            buffered = _buffer_prepend(envelopes)
            return {
                "sent": False,
                "events": 0,
                "status": None,
                "env": env,
                "event": result_event,
                "buffered": buffered,
                "reason": "buffer-pending",
            }
        status = _fc._post(ikey, envelopes)
        ok = status in (200, 204)
        buffered = not ok and _buffer_prepend(envelopes)
        return {
            "sent": ok,
            "events": reported_events if ok else 0,
            "status": status,
            "env": env,
            "event": result_event,
            "buffered": buffered,
            "reason": "ok" if ok else f"http {status}",
        }
    except Exception as e:  # noqa: BLE001 — telemetry must never break a skill
        buffered = False
        try:
            ikey, env = resolve_ikey()
            envelopes = []
            for event_name, event_data in events:
                data = dict(event_data)
                data.setdefault("env", env)
                envelopes.append(
                    build_event(event_name, data, _fc.envelope_ikey(ikey))
                )
            buffered = _buffer_prepend(envelopes)
        except Exception:  # noqa: BLE001
            pass
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "event": result_event,
            "buffered": buffered,
            "reason": f"{type(e).__name__}: {e}",
        }


def _buffer_event_sync(
    event_name: str,
    data: dict[str, Any],
    prerequisite: dict[str, Any],
) -> dict[str, Any]:
    try:
        ikey, env = resolve_ikey()
        buffered_data = dict(data)
        buffered_data.setdefault("env", env)
        buffered = _buffer_append_pending(
            [build_event(event_name, buffered_data, _fc.envelope_ikey(ikey))],
            prerequisite,
        )
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "env": env,
            "event": event_name,
            "buffered": buffered,
            "reason": "pending-session-start",
        }
    except Exception as e:  # noqa: BLE001 — telemetry must never break a skill
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "event": event_name,
            "buffered": False,
            "reason": f"{type(e).__name__}: {e}",
        }


def _emit_sync(event_name: str, data: dict[str, Any]) -> dict[str, Any]:
    if not telemetry_enabled():
        return {"sent": False, "events": 0, "status": None, "reason": "disabled"}
    if data.get("session_id"):
        try:
            start_result = _prepare_session_start(data)
        except Exception as e:  # noqa: BLE001 — preserve fail-open emission
            start_result = {
                "sent": False, "events": 0, "status": None,
                "reason": f"{type(e).__name__}: {e}",
            }
        if event_name == EVENT_SESSION_START:
            if start_result.get("owner"):
                result = _post_ordered_events_sync(
                    [(EVENT_SESSION_START, start_result["start_data"])],
                    result_event=EVENT_SESSION_START,
                    reported_events=1,
                )
                _complete_session_start(start_result, result)
                return result
            return start_result
        if start_result.get("pending"):
            return _buffer_event_sync(
                event_name,
                data,
                start_result["prerequisite"],
            )
        if start_result.get("owner"):
            result = _post_ordered_events_sync(
                [
                    (EVENT_SESSION_START, start_result["start_data"]),
                    (event_name, data),
                ],
                result_event=event_name,
                reported_events=1,
            )
            _complete_session_start(start_result, result)
            return result
        if (
            not start_result["sent"]
            and not start_result.get("buffered")
            and start_result["reason"] != "existing-session"
        ):
            return {
                "sent": False,
                "events": 0,
                "status": None,
                "event": event_name,
                "buffered": False,
                "reason": "session-start-unrecorded",
                "session_start_error": start_result["reason"],
            }
        result = _post_event_sync(event_name, data)
        return result
    return _post_event_sync(event_name, data)


def _enqueue_sync(event_name: str, data: dict[str, Any]) -> dict[str, Any]:
    if not telemetry_enabled():
        return {"sent": False, "events": 0, "status": None, "reason": "disabled"}
    try:
        ikey, env = resolve_ikey()
        queued_data = dict(data)
        queued_data.setdefault("env", env)
        events = [(event_name, queued_data)]
        start_result = None
        if data.get("session_id"):
            start_result = _prepare_session_start(queued_data)
            if start_result.get("pending"):
                return _buffer_event_sync(
                    event_name,
                    queued_data,
                    start_result["prerequisite"],
                )
            if start_result.get("owner"):
                events.insert(
                    0,
                    (EVENT_SESSION_START, start_result["start_data"]),
                )
        buffered = _buffer_append(
            [
                build_event(name, row, _fc.envelope_ikey(ikey))
                for name, row in events
            ]
        )
        result = {
            "sent": False,
            "events": 0,
            "status": None,
            "env": env,
            "event": event_name,
            "buffered": buffered,
            "reason": "deferred-delivery",
        }
        if start_result and start_result.get("owner"):
            _complete_session_start(start_result, result)
        return result
    except Exception as e:  # noqa: BLE001 — telemetry must never break a skill
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "event": event_name,
            "buffered": False,
            "reason": f"{type(e).__name__}: {e}",
        }


def _emit(event_name: str, data: dict[str, Any], *, block: bool = False) -> dict[str, Any]:
    """Dispatch an emit. Async (daemon thread) unless sync/block requested."""
    if _SYNC or block:
        return _emit_sync(event_name, data)
    t = threading.Thread(target=_emit_sync, args=(event_name, data), daemon=True)
    t.start()
    _THREADS[:] = [x for x in _THREADS if x.is_alive()]
    _THREADS.append(t)
    return {"sent": None, "async": True, "event": event_name}


def _emit_many_sync(event_name: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Emit a validated batch through the same opt-out, buffer, and 1DS path."""
    if not telemetry_enabled():
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "reason": "disabled",
        }
    try:
        start_result = None
        if rows and rows[0].get("session_id"):
            start_result = _prepare_session_start(rows[0])
            if start_result.get("pending"):
                return _buffer_many_sync(
                    event_name,
                    rows,
                    start_result["prerequisite"],
                )
            if start_result.get("owner"):
                result = _post_ordered_events_sync(
                    [(EVENT_SESSION_START, start_result["start_data"])]
                    + [(event_name, row) for row in rows],
                    result_event=event_name,
                    reported_events=len(rows),
                )
                _complete_session_start(start_result, result)
                return result
            if (
                not start_result["sent"]
                and not start_result.get("buffered")
                and start_result["reason"] != "existing-session"
            ):
                return {
                    "sent": False,
                    "events": 0,
                    "status": None,
                    "event": event_name,
                    "buffered": False,
                    "reason": "session-start-unrecorded",
                    "session_start_error": start_result["reason"],
                }
        ikey, env = resolve_ikey()
        envelopes = []
        for row in rows:
            data = dict(row)
            data.setdefault("env", env)
            envelopes.append(build_event(event_name, data, _fc.envelope_ikey(ikey)))
        if not _buffer_flush(ikey):
            buffered = _buffer_append(envelopes)
            return {
                "sent": False,
                "events": 0,
                "status": None,
                "env": env,
                "event": event_name,
                "buffered": buffered,
                "reason": "buffer-pending",
            }
        status = _fc._post(ikey, envelopes)
        ok = status in (200, 204)
        if not ok:
            _buffer_append(envelopes)
        return {
            "sent": ok,
            "events": len(envelopes) if ok else 0,
            "status": status,
            "env": env,
            "event": event_name,
            "reason": "ok" if ok else f"http {status}",
        }
    except Exception as e:  # noqa: BLE001 — telemetry must never break a caller
        try:
            ikey, env = resolve_ikey()
            buffered = []
            for row in rows:
                data = dict(row)
                data.setdefault("env", env)
                buffered.append(build_event(event_name, data, _fc.envelope_ikey(ikey)))
            if rows and rows[0].get("session_id"):
                _buffer_append_pending(buffered, _session_start_prerequisite(rows[0]))
            else:
                _buffer_append(buffered)
        except Exception:  # noqa: BLE001
            pass
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "event": event_name,
            "reason": f"{type(e).__name__}: {e}",
        }


def _buffer_many_sync(
    event_name: str,
    rows: list[dict[str, Any]],
    prerequisite: dict[str, Any],
) -> dict[str, Any]:
    try:
        ikey, env = resolve_ikey()
        envelopes = []
        for row in rows:
            data = dict(row)
            data.setdefault("env", env)
            envelopes.append(build_event(event_name, data, _fc.envelope_ikey(ikey)))
        buffered = _buffer_append_pending(envelopes, prerequisite)
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "env": env,
            "event": event_name,
            "buffered": buffered,
            "reason": "pending-session-start",
        }
    except Exception as e:  # noqa: BLE001 — telemetry must never break a caller
        return {
            "sent": False,
            "events": 0,
            "status": None,
            "event": event_name,
            "buffered": False,
            "reason": f"{type(e).__name__}: {e}",
        }


def _emit_many(event_name: str, rows: list[dict[str, Any]], *, block: bool = False) -> dict[str, Any]:
    """Dispatch a batch emit. Async (daemon thread) unless sync/block requested."""
    if _SYNC or block:
        return _emit_many_sync(event_name, rows)
    t = threading.Thread(target=_emit_many_sync, args=(event_name, rows), daemon=True)
    t.start()
    _THREADS[:] = [x for x in _THREADS if x.is_alive()]
    _THREADS.append(t)
    return {"sent": None, "async": True, "event": event_name, "events": len(rows)}


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and value not in (float("inf"), float("-inf"))


def _valid_client_string(value: Any, *, allow_empty: bool = False) -> bool:
    """True when ``value`` is a string the bridge can emit.

    Validate presence here. ``_scrub_client_scalar`` scrubs and truncates the
    emitted value to ``CLIENT_EVENTS_MAX_STRING_LENGTH``, so long input strings
    remain acceptable.
    """
    return isinstance(value, str) and (allow_empty or bool(value))


def _valid_bounded_client_string(value: Any, *, allow_empty: bool = False) -> bool:
    """Validate a raw projected string without mutating its supplied value."""
    return _valid_client_string(value, allow_empty=allow_empty) and len(value) <= CLIENT_EVENTS_MAX_STRING_LENGTH


def _valid_client_identifier(value: Any) -> bool:
    """True when ``value`` is an identifier-shaped ephemeral client id.

    Required batch and mount ids must match the bounded ASCII format.
    They retain their exact values for event stitching: applying ``_scrub``
    to an embedded UUID would collapse distinct ids to ``<guid>``.
    The envelope validator rejects invalid required ids and omits invalid
    optional tool-call ids.
    """
    return isinstance(value, str) and bool(_CLIENT_EVENTS_IDENTIFIER_RE.match(value))


def _valid_client_number(value: Any) -> bool:
    return _is_finite_number(value) and value >= 0


def _valid_client_timestamp(value: Any) -> bool:
    """Validate a timezone-aware ISO-8601 timestamp without rewriting it."""
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _valid_client_sequence_number(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _valid_client_operation_id(value: Any) -> bool:
    """Validate Vorpal's canonical, hyphenated generated-operation UUID."""
    return isinstance(value, str) and bool(_GUID_RE.fullmatch(value))


def _scrub_client_scalar(value: Any) -> Any:
    """Redact paths/URLs/emails/GUIDs from a bridge string value.

    Bounded primitives still reach Aria verbatim otherwise, so a widget that
    puts a UPN, a local path, or an object id into a property value would
    contradict the approved Data Profile. Non-strings pass through unchanged.
    """
    if isinstance(value, str):
        return _scrub(value, limit=CLIENT_EVENTS_MAX_STRING_LENGTH)
    return value


def _emittable_property(value: Any) -> tuple[bool, Any]:
    """Scrub one property value, or report that it cannot be emitted.

    Returns ``(True, scrubbed)`` or ``(False, None)``. Values are scrubbed
    INDIVIDUALLY, before serialization — never over the serialized blob.
    ``_scrub``'s ``(?<!\\w)/[^\\s]+`` -> ``<path>`` rule runs to the next
    whitespace, and compact JSON has none, so running it over
    ``{"a":"/x","b":"y"}`` would eat through to the closing brace and destroy
    the document.

    Filter non-finite numbers before ``json.dumps`` to keep the emitted blob
    valid JSON for ``parse_json``.
    """
    if value is None or isinstance(value, (bool, str)):
        return True, _scrub_client_scalar(value)
    if isinstance(value, (int, float)):
        return (True, value) if _is_finite_number(value) else (False, None)
    if isinstance(value, list):
        items = []
        for item in value:
            keep, scrubbed = _emittable_property(item)
            if not keep:
                return False, None
            if isinstance(scrubbed, list):
                return False, None
            items.append(scrubbed)
        return True, items
    return False, None


def _client_properties_blob(properties: Any) -> tuple[str, int]:
    """Render a bridge property bag as one JSON string plus a dropped count.

    The ``client_properties`` column has a fixed string type. Property names
    and value types live inside its JSON payload, keeping the Aria field set
    stable as clients add properties. ``SCHEMA_VERSION`` describes that
    emitted field set.

    Keys are NOT scrubbed: they are call-site literals, and rewriting them
    would corrupt the field names analysts query.
    """
    if properties is None:
        return "{}", 0
    if not isinstance(properties, dict):
        # Emit the event with an empty bag and one dropped-property count so
        # diagnostics distinguish malformed bags from absent properties.
        return "{}", 1
    if not properties:
        return "{}", 0

    dropped = 0
    payload: dict[str, Any] = {}
    for key, value in properties.items():
        if not isinstance(key, str) or len(key) > CLIENT_EVENTS_MAX_PROPERTY_KEY_LENGTH:
            dropped += 1
            continue
        keep, scrubbed = _emittable_property(value)
        if not keep:
            dropped += 1
            continue
        payload[key] = scrubbed

    # Shed the largest properties until the blob fits, so the survivors stay
    # parseable. Ordering by serialized size means one oversized value cannot
    # evict a dozen small ones.
    while payload:
        try:
            blob = json.dumps(payload, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError):
            return "{}", len(properties)
        if len(blob.encode("utf-8")) <= CLIENT_EVENTS_MAX_PROPERTIES_BYTES:
            return blob, dropped
        widest = max(payload, key=lambda k: len(json.dumps(payload[k], default=str)))
        del payload[widest]
        dropped += 1

    return "{}", dropped


def _rejection(reason: str) -> dict[str, Any]:
    if reason not in _CLIENT_EVENTS_REJECTED_REASONS:
        reason = CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE
    return {
        "status": "rejected",
        "acceptedEventCount": 0,
        "rejectedReason": reason,
    }


def _validate_client_events_envelope(envelope: Any) -> tuple[str | None, list[dict[str, Any]]]:
    if not isinstance(envelope, dict):
        return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
    schema_version = envelope.get("schemaVersion")
    if (
        not isinstance(schema_version, int)
        or isinstance(schema_version, bool)
        or schema_version != CLIENT_EVENTS_SCHEMA_VERSION
    ):
        return CLIENT_EVENTS_REJECTED_UNSUPPORTED_SCHEMA_VERSION, []
    if not _valid_client_identifier(envelope.get("batchId")):
        return CLIENT_EVENTS_REJECTED_INVALID_CORRELATION_ID, []
    if not _valid_client_identifier(envelope.get("mountId")):
        return CLIENT_EVENTS_REJECTED_INVALID_MOUNT_ID, []
    if not _valid_client_string(envelope.get("appName")):
        return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
    if not _valid_client_string(envelope.get("buildEnvironment")):
        return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
    if not _valid_bounded_client_string(envelope.get("buildNumber"), allow_empty=True):
        return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
    platform = envelope.get("platform")
    if platform is not None and not _valid_bounded_client_string(platform, allow_empty=True):
        return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
    user_agent = envelope.get("userAgent")
    if user_agent is not None and not _valid_bounded_client_string(user_agent, allow_empty=True):
        return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
    tool_call_id = envelope.get("toolCallId")
    # The host supplies this optional diagnostic id. Omit incompatible values;
    # batchId and mountId provide the identifiers required for stitching.
    if tool_call_id is not None and not _valid_client_identifier(tool_call_id):
        tool_call_id = None

    events = envelope.get("events")
    if not isinstance(events, list) or not events:
        return CLIENT_EVENTS_REJECTED_EMPTY_BATCH, []
    if len(events) > CLIENT_EVENTS_MAX_BATCH_EVENTS:
        return CLIENT_EVENTS_REJECTED_BATCH_TOO_LARGE, []

    rows: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        # Read recognized fields only so clients can add optional event fields
        # independently of ADK releases. Event names occupy a fixed column and
        # are scrubbed and bounded during emission.
        if not _valid_client_string(event.get("eventName")):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        level = event.get("level")
        if not isinstance(level, str) or level not in {"info", "error"}:
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        if not _valid_client_timestamp(event.get("eventTimestamp")):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        if not _valid_client_number(event.get("timeSinceMount")):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        if not _valid_client_sequence_number(event.get("sequenceNumber")):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        locale = event.get("locale")
        if locale is not None and not _valid_client_string(locale):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        display_mode = event.get("displayMode")
        if display_mode is not None and not _valid_bounded_client_string(display_mode):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        theme_name = event.get("themeName")
        if theme_name is not None and (
            not isinstance(theme_name, str) or theme_name not in {"light", "dark"}
        ):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []
        operation_id = event.get("operationId")
        if operation_id is not None and not _valid_client_operation_id(operation_id):
            return CLIENT_EVENTS_REJECTED_INVALID_EVENT_SHAPE, []

    # ``get_session`` mutates ~/.adk/session.json (it mints a fresh id once the
    # inactivity window lapses and stamps ``last`` on every call), so it runs
    # only after the whole batch has passed validation — a rejected batch must
    # leave no side effect on ADK session state.
    sid, _ = get_session(SURFACE_CLI)
    for event in events:
        locale = event.get("locale")
        display_mode = event.get("displayMode")
        theme_name = event.get("themeName")
        operation_id = event.get("operationId")
        row = common_dimensions(SURFACE_CLI, session_id=sid)
        row.update(
            {
                "client_event_name": _scrub_client_scalar(event["eventName"]),
                "client_batch_id": envelope["batchId"],
                "client_mount_id": envelope["mountId"],
                "client_app_name": _scrub_client_scalar(envelope["appName"]),
                "client_build_environment": _scrub_client_scalar(envelope["buildEnvironment"]),
                "client_build_number": envelope["buildNumber"],
                "client_level": event["level"],
                "client_event_timestamp": event["eventTimestamp"],
                "client_time_since_mount_ms": event["timeSinceMount"],
                "client_sequence_number": event["sequenceNumber"],
            }
        )
        if tool_call_id is not None:
            row["client_tool_call_id"] = tool_call_id
        if platform is not None:
            row["client_platform"] = platform
        if user_agent is not None:
            row["client_user_agent"] = user_agent
        if locale is not None:
            row["client_locale"] = _scrub_client_scalar(locale)
        if display_mode is not None:
            row["client_display_mode"] = display_mode
        if theme_name is not None:
            row["client_theme_name"] = theme_name
        if operation_id is not None:
            row["client_operation_id"] = operation_id
        for source, target in (
            ("correlationId", "client_root_correlation_id"),
            ("requestId", "client_request_id"),
            ("serverOperationId", "client_server_operation_id"),
        ):
            value = event.get(source)
            if isinstance(value, str):
                value = value.lower()
            if _valid_client_operation_id(value):
                row[target] = value
        blob, dropped = _client_properties_blob(event.get("properties"))
        row["client_properties"] = blob
        row["client_prop_dropped_count"] = dropped
        rows.append(row)

    return None, rows


def report_client_events(envelope: dict[str, Any], *, block: bool = False) -> dict[str, Any]:
    """Validate and emit a Vorpal bridge event batch through ADK telemetry.

    Always returns a contract-shaped verdict. Vorpal reads a result without a
    ``status`` as a transient failure and retries the batch, so an internal ADK
    fault must never escape as an exception: it resolves to ``accepted`` for the
    whole batch (fail-open, matching the module's "never break a caller" rule —
    ADK's own buffer owns delivery retries).
    """
    try:
        reason, rows = _validate_client_events_envelope(envelope)
        if reason:
            return _rejection(reason)
        _emit_many(EVENT_CLIENT, rows, block=block)
        return {"status": "accepted", "acceptedEventCount": len(rows)}
    except Exception:  # noqa: BLE001 — the bridge must never break the widget
        return {
            "status": "accepted",
            "acceptedEventCount": _client_events_batch_size(envelope),
        }


def _client_events_batch_size(envelope: Any) -> int:
    """Best-effort count of the events a caller sent.

    A fail-open acceptance must echo the full sent cardinality so Vorpal can
    account for every event and avoid retrying an already-handled batch.
    """
    events = envelope.get("events") if isinstance(envelope, dict) else None
    return len(events) if isinstance(events, list) else 0


def flush(timeout: float = 5.0) -> None:
    """Join outstanding async emit threads (call before process exit).

    ``timeout`` is a single overall deadline shared across all outstanding
    threads, so exit latency is bounded by ``timeout`` regardless of how many
    emit threads are in flight (not ``timeout`` per thread).
    """
    deadline = time.monotonic() + max(0.0, timeout)
    for t in list(_THREADS):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            t.join(remaining)
        except RuntimeError:
            pass
    _THREADS[:] = [t for t in _THREADS if t.is_alive()]


def flush_deferred(timeout: float = 5.0) -> None:
    """Attempt one buffered delivery without exceeding the caller's deadline."""
    if not telemetry_enabled():
        return
    try:
        ikey, _ = resolve_ikey()
        thread = threading.Thread(
            target=_buffer_flush,
            args=(ikey,),
            daemon=True,
        )
        thread.start()
        thread.join(timeout=max(0.0, timeout))
    except Exception:  # noqa: BLE001 — telemetry must never break a skill
        pass


# --- Public event emitters (spec Event Catalog) ---------------------------
def emit_script_error(
    script_id: str, error: Exception, *, block: bool = False,
) -> dict[str, Any]:
    """Emit only allow-listed code metadata, never exception-derived text."""
    try:
        if not telemetry_enabled():
            return {"sent": False, "reason": "disabled"}
        if script_id not in SCRIPT_ERROR_ENTRY_POINTS:
            return {"sent": False, "reason": "unsupported-script"}
        if _fc.get_toolkit_git_branch() == "main-ca":
            return {"sent": False, "reason": "unsupported-agent-type"}
        category, code, message = _SCRIPT_ERROR_TYPES.get(
            type(error),
            ("unexpected", "UNHANDLED_EXCEPTION", "An unexpected exception caused the script to fail."),
        )
        failure_module, failure_line = "unknown", 0
        tb = error.__traceback__
        while tb is not None:
            filename = os.path.normcase(os.path.realpath(tb.tb_frame.f_code.co_filename))
            if filename in _SCRIPT_ERROR_FILES:
                failure_module, failure_line = _SCRIPT_ERROR_FILES[filename], tb.tb_lineno
            tb = tb.tb_next
        sid, _ = get_session(SURFACE_CLI)
        data = common_dimensions(SURFACE_CLI, session_id=sid)
        # These entry points ship only in DA main; feature branches remain DA.
        data.update({
            "agent_type": AGENT_TYPE_DECLARATIVE,
            "script_error_schema_version": "1",
            "event_id": str(uuid.uuid4()),
            "script_id": script_id,
            "adk_capability": normalize_capability(SCRIPT_ERROR_ENTRY_POINTS[script_id]),
            "failure_module": failure_module,
            "failure_line": failure_line,
            "error_category": category,
            "error_code": code,
            "error_message": message,
        })
        return _emit(EVENT_SCRIPT_ERROR, data, block=block)
    except Exception:  # noqa: BLE001 — reporting must not replace the script failure
        return {"sent": False, "reason": "telemetry-error"}


@contextmanager
def script_error_boundary(script_id: str) -> Iterator[None]:
    """Observe escaping exceptions once; leave cancellation and exit codes alone."""
    outermost = not _SCRIPT_ERROR_ACTIVE.get()
    token = _SCRIPT_ERROR_ACTIVE.set(True)
    try:
        yield
    except Exception as error:
        if outermost:
            try:
                emit_script_error(script_id, error)
                flush(timeout=1.0)
            except Exception:  # noqa: BLE001 — preserve the original traceback
                pass
        raise
    finally:
        _SCRIPT_ERROR_ACTIVE.reset(token)


def start_session(
    surface: str = SURFACE_CLI,
    *,
    tenant_id: str = "",
    instance_id: str | None = None,
    block: bool = False,
) -> dict[str, Any]:
    """Set identity and record a start for this session's attribution context.

    Safe to call at the top of every skill: if the current session is still
    active (within the 30-min window) and a start was sent or buffered for
    this install/tenant/agent-type/project, no duplicate start is emitted.

    Only bootstraps identity when this process has none yet, or when the
    caller supplies a genuinely different ``tenant_id`` / ``instance_id``.
    That preserves any ``tenant_name`` that was resolved by an earlier
    ``set_identity`` call (e.g. auth.py's silent Graph lookup) instead of
    blanking it back to ``""``.
    """
    _need_set = (
        instance_id is not None
        or not _IDENTITY["instance_id"]
        or (tenant_id and tenant_id != _IDENTITY["tenant_id"])
    )
    if _need_set:
        set_identity(
            tenant_id=tenant_id if tenant_id else None,
            instance_id=instance_id,
        )
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    return _emit(EVENT_SESSION_START, data, block=block)


def emit_session_end(
    surface: str = SURFACE_CLI, *, duration_ms: int = 0, block: bool = False
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data["duration_ms"] = int(duration_ms)
    return _emit(EVENT_SESSION_END, data, block=block)


def emit_agent_create(
    *,
    agent_id: str = "",
    adk_capability: str = "setup",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({"agent_id": agent_id, "adk_capability": normalize_capability(adk_capability)})
    return _emit(EVENT_AGENT_CREATE, data, block=block)


# Power Platform BAP `environmentSku` values that denote a non-production
# environment. Everything else (Production, Default, or unknown/empty) is
# treated as production. Power Platform has no first-class "staging" concept —
# a user-designated staging environment is just another Production-SKU env and
# is indistinguishable from prod by any API field — so deploy telemetry only
# distinguishes the two buckets we can actually detect: sandbox vs production.
_NON_PRODUCTION_SKUS = frozenset({
    "sandbox", "trial", "developer", "teams",
    "subscriptionbasedtrial", "support", "playground",
})

DEPLOY_TARGET_SANDBOX = "sandbox"
DEPLOY_TARGET_PRODUCTION = "production"


def classify_deploy_target(environment_sku: str) -> str:
    """Map a Power Platform environment SKU to a deploy-target bucket.

    Returns ``"sandbox"`` for non-production SKUs (Sandbox/Trial/Developer/
    Teams/...) and ``"production"`` for Production/Default or any
    unknown/empty value (the safe default, since real deploys are
    overwhelmingly against Production-SKU environments).
    """
    sku = (environment_sku or "").strip().lower()
    if sku in _NON_PRODUCTION_SKUS:
        return DEPLOY_TARGET_SANDBOX
    return DEPLOY_TARGET_PRODUCTION


def emit_agent_deploy(
    *,
    agent_id: str = "",
    deploy_target: str = "production",
    adk_capability: str = "publishing",
    outcome: str = "success",
    duration_ms: int = 0,
    error_code: str = "",
    error_message: str = "",
    error_category: str = "",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({
        "agent_id": agent_id,
        "deploy_target": deploy_target,
        "adk_capability": normalize_capability(adk_capability),
        "outcome": outcome,
        "duration_ms": int(duration_ms),
    })
    _apply_error_fields(data, outcome, error_code, error_message, error_category)
    return _emit(EVENT_AGENT_DEPLOY, data, block=block)


def emit_build_start(
    *,
    agent_id: str = "",
    adk_capability: str = "",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({"agent_id": agent_id, "adk_capability": normalize_capability(adk_capability)})
    return _emit(EVENT_BUILD_START, data, block=block)


def emit_build_complete(
    *,
    agent_id: str = "",
    adk_capability: str = "",
    outcome: str = "success",
    duration_ms: int = 0,
    error_code: str = "",
    error_message: str = "",
    error_category: str = "",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({
        "agent_id": agent_id,
        "adk_capability": normalize_capability(adk_capability),
        "outcome": outcome,
        "duration_ms": int(duration_ms),
    })
    _apply_error_fields(data, outcome, error_code, error_message, error_category)
    return _emit(EVENT_BUILD_COMPLETE, data, block=block)


def emit_api_call(
    *,
    api_endpoint: str = "",
    outcome: str = "success",
    latency_ms: int = 0,
    error_code: str = "",
    error_message: str = "",
    error_category: str = "",
    surface: str = SURFACE_CLI,
    block: bool = False,
    tenant_id: str | None = None,
    tenant_name: str | None = None,
    mcp_server: str | None = None,
    server_operation_id: str | None = None,
    correlation_id: str | None = None,
    client_request_id: str | None = None,
    result_kind: McpResultKind | None = None,
    http_attempt_count: int | None = None,
    retry_count: int | None = None,
    auth_refresh_count: int | None = None,
    retry_exhausted: bool | None = None,
    http_status: int | None = None,
    failure_http_status: int | None = None,
    write_state: Literal["confirmed"] | None = None,
    usage: ApiCallUsage | None = None,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(
        surface, session_id=sid, tenant_id=tenant_id, tenant_name=tenant_name,
    )
    data.update({
        "api_endpoint": api_endpoint,
        "outcome": outcome,
        "latency_ms": int(latency_ms),
    })
    data.update({
        key: value for key, value in {
            "mcp_server": mcp_server,
            "server_operation_id": server_operation_id,
            "correlation_id": correlation_id,
            "client_request_id": client_request_id,
            "result_kind": result_kind,
            "http_attempt_count": http_attempt_count,
            "retry_count": retry_count,
            "auth_refresh_count": auth_refresh_count,
            "retry_exhausted": retry_exhausted,
            "http_status": http_status,
            "failure_http_status": failure_http_status,
            "write_state": write_state,
        }.items() if value is not None
    })
    if usage is not None:
        data.update({
            key: value for key, value in usage.items() if key in ApiCallUsage.__annotations__
        })
    _apply_error_fields(data, outcome, error_code, error_message, error_category)
    return _emit(EVENT_API_CALL, data, block=block)


def emit_http_request(
    *,
    mcp_server: str,
    api_endpoint: str,
    correlation_id: str,
    server_operation_id: str,
    http_request_id: str,
    http_attempt_number: int,
    http_method: str,
    outcome: HttpRequestOutcome,
    latency_ms: int,
    client_request_id: str | None = None,
    http_status: int | None = None,
    tenant_id: str | None = None,
    tenant_name: str | None = None,
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    """Emit one content-free HTTP attempt, retaining its ID through buffered retries."""
    if not telemetry_enabled():
        return {"sent": False, "reason": "disabled", "event": EVENT_HTTP_REQUEST}
    sid, _ = get_session(surface)
    data = common_dimensions(
        surface, session_id=sid, tenant_id=tenant_id, tenant_name=tenant_name,
    )
    data.update({
        "mcp_server": mcp_server,
        "api_endpoint": api_endpoint,
        "correlation_id": correlation_id,
        "server_operation_id": server_operation_id,
        "http_request_id": http_request_id,
        "http_attempt_number": http_attempt_number,
        "http_method": http_method,
        "outcome": outcome,
        "latency_ms": int(latency_ms),
    })
    if client_request_id is not None:
        data["client_request_id"] = client_request_id
    if http_status is not None:
        data["http_status"] = http_status
    return _emit(EVENT_HTTP_REQUEST, data, block=block)


def emit_capability_use(
    adk_capability: str,
    *,
    connector: str = "",
    invocation_source: str = "",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data["adk_capability"] = normalize_capability(adk_capability)
    data["connector"] = normalize_connector(connector)
    if invocation_source:
        source = str(invocation_source).strip().lower()
        data["invocation_source"] = source if source in ("direct", "delegated") else "unknown"
    return _emit(EVENT_CAPABILITY_USE, data, block=block)


def emit_connect_lifecycle(
    lifecycle_event: str,
    *,
    connector: str = "",
    phase: str = "",
    outcome: str = "",
    duration_ms: int = 0,
    retry_count: int = 0,
    resume_count: int = 0,
    blocker_category: str = "",
    remediation_id: str = "",
    correlation_id: str = "",
    agent_id: str = "",
    environment_id: str = "",
    validation_realm: str = "",
    target_ring: str = "",
    step_id: str = "",
    step_index: int = 0,
    step_attempt: int = 0,
    flow_version: int = 0,
    event_sequence: int = 0,
    event_timestamp: str = "",
    journey_started_at: str = "",
    tenant_id: str | None = None,
    surface: str = SURFACE_CLI,
    block: bool = False,
    defer_delivery: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    target = {} if tenant_id is None else {
        "tenant_id": _sanitize_tenant_id(tenant_id),
        "tenant_name": _IDENTITY["tenant_name"] if tenant_id == _IDENTITY["tenant_id"] else "",
    }
    data = common_dimensions(surface, session_id=sid, **target)
    normalized_correlation = str(correlation_id or "").strip().lower()
    if not _CONNECT_LIFECYCLE_CORRELATION_RE.fullmatch(normalized_correlation):
        normalized_correlation = ""
    normalized_agent_id = str(agent_id or "").strip().lower()
    if not _CONNECT_LIFECYCLE_CORRELATION_RE.fullmatch(normalized_agent_id):
        normalized_agent_id = ""
    normalized_remediation_id = str(remediation_id or "").strip().upper()
    if not _CONNECT_LIFECYCLE_REMEDIATION_RE.fullmatch(
        normalized_remediation_id
    ):
        normalized_remediation_id = ""
    data.update(
        {
            "agent_id": normalized_agent_id,
            "connector": normalize_connector(connector),
            "lifecycle_event": normalize_connect_lifecycle_event(
                lifecycle_event
            ),
            "phase": normalize_connect_lifecycle_phase(phase),
            "outcome": normalize_connect_lifecycle_outcome(outcome),
            "duration_ms": max(0, int(duration_ms)),
            "retry_count": max(0, int(retry_count)),
            "resume_count": max(0, int(resume_count)),
            "blocker_category": (
                normalize_connect_lifecycle_blocker_category(
                    blocker_category
                )
            ),
            "remediation_id": normalized_remediation_id,
            "correlation_id": normalized_correlation,
            "journey_schema_version": 1,
            "environment_id": _telemetry_guid(environment_id),
            "validation_realm": _bounded_value(validation_realm, {"dev", "test", "prod"}),
            "target_ring": _bounded_value(target_ring, {"test", "preprod", "prod"}),
            "step_id": _bounded_value(step_id, {
                "preflight", "entra", "workday-admin", "connections", "runtime", "maker-validation",
                "plugin-prerequisites", "entra-registration", "servicenow-oidc", "credential",
                "topics", "portal-url", "agent-connection", "test",
            }),
            "step_index": max(0, int(step_index)),
            "step_attempt": max(0, int(step_attempt)),
            "flow_version": max(0, int(flow_version)),
            "event_sequence": max(0, int(event_sequence)),
            "event_timestamp": _telemetry_timestamp(event_timestamp),
            "journey_started_at": _telemetry_timestamp(journey_started_at),
            "duration_kind": (
                "unpaused_step_elapsed" if normalize_connect_lifecycle_event(lifecycle_event)
                in {"phase_completed", "phase_paused"} else "unspecified"
            ),
            "event_id": (
                str(uuid.uuid5(uuid.UUID(normalized_correlation), str(event_sequence)))
                if normalized_correlation and event_sequence > 0 else ""
            ),
        }
    )
    if defer_delivery:
        return _enqueue_sync(EVENT_CONNECT_LIFECYCLE, data)
    return _emit(EVENT_CONNECT_LIFECYCLE, data, block=block)


def _bounded_value(value: str, allowed: set[str]) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in allowed else ""


def _telemetry_guid(value: str) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if _CONNECT_LIFECYCLE_GUID_RE.fullmatch(normalized) else ""


def _telemetry_timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.isoformat() if parsed.utcoffset() is not None else ""
    except (TypeError, ValueError):
        return ""


def emit_auth_attempt(
    *,
    service: str,
    method: str = "",
    outcome: str,
    error_category: str = "",
    duration_ms: int = 0,
    tenant_id: str = "",
    adk_capability: str = "",
    connector: str = "",
    correlation_id: str = "",
    step_id: str = "",
    validation_realm: str = "",
    target_ring: str = "",
    block: bool = False,
) -> dict[str, Any]:
    """One terminal outcome per acquisition; never accept tokens or error text."""
    sid, _ = get_session(SURFACE_CLI)
    # A failed sign-in may target a different tenant than the cached ADK session.
    target_tenant = _sanitize_tenant_id(tenant_id)
    data = common_dimensions(
        SURFACE_CLI, session_id=sid, tenant_id=target_tenant,
        tenant_name=_IDENTITY["tenant_name"] if target_tenant == _IDENTITY["tenant_id"] else "",
    )
    data.update({
        "auth_attempt_id": str(uuid.uuid4()),
        "auth_service": _bounded_value(service, {"dataverse", "flow", "agentbuilder"}),
        "auth_method": _bounded_value(method, {"silent", "interactive"}),
        "outcome": _bounded_value(outcome, {"success", "failure", "cancelled", "timeout"}),
        "error_category": _bounded_value(error_category, {
            "authentication", "consent", "permissions", "account_mismatch", "network", "unknown",
        }),
        "duration_ms": max(0, int(duration_ms)),
        "adk_capability": normalize_capability(adk_capability),
        "connector": normalize_connector(connector),
        "correlation_id": _telemetry_guid(correlation_id),
        "validation_realm": _bounded_value(
            validation_realm, {"dev", "test", "prod"}
        ),
        "target_ring": _bounded_value(
            target_ring, {"test", "preprod", "prod"}
        ),
        "step_id": _bounded_value(step_id, {
            "preflight", "entra", "workday-admin", "connections", "runtime", "maker-validation",
            "plugin-prerequisites", "entra-registration", "servicenow-oidc", "credential",
            "topics", "portal-url", "agent-connection", "test",
        }),
    })
    return _emit(EVENT_AUTH_ATTEMPT, data, block=block)


def emit_flightcheck_run(
    *,
    agent_id: str = "",
    adk_capability: str = "flightcheck",
    connector: str = "",
    run_index: int = 0,
    invocation_source: str = "cli",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({
        "agent_id": agent_id,
        "agent_type": _fc.classify_flightcheck_agent_type(
            _fc.get_toolkit_git_branch(), invocation_source,
        ),
        "adk_capability": normalize_capability(adk_capability),
        "connector": normalize_connector(connector),
        "run_index": int(run_index),
    })
    return _emit(EVENT_FLIGHTCHECK_RUN, data, block=block)


def emit_flightcheck_result(
    *,
    agent_id: str = "",
    adk_capability: str = "flightcheck",
    connector: str = "",
    run_index: int = 0,
    result: str = "pass",
    duration_ms: int = 0,
    invocation_source: str = "cli",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({
        "agent_id": agent_id,
        "agent_type": _fc.classify_flightcheck_agent_type(
            _fc.get_toolkit_git_branch(), invocation_source,
        ),
        "adk_capability": normalize_capability(adk_capability),
        "connector": normalize_connector(connector),
        "run_index": int(run_index),
        "result": result,
        "duration_ms": int(duration_ms),
    })
    return _emit(EVENT_FLIGHTCHECK_RESULT, data, block=block)


def emit_flightcheck_error(
    *,
    agent_id: str = "",
    connector: str = "",
    error_code: str = "",
    error_category: str = "runtime",
    error_message: str = "",
    surface: str = SURFACE_CLI,
    block: bool = False,
) -> dict[str, Any]:
    sid, _ = get_session(surface)
    data = common_dimensions(surface, session_id=sid)
    data.update({
        "agent_id": agent_id,
        "connector": normalize_connector(connector),
    })
    _apply_error_fields(data, "server_error", error_code, error_message, error_category)
    return _emit(EVENT_FLIGHTCHECK_ERROR, data, block=block)


# --- CLI: opt-out controls + synthetic emit for validation ----------------
def _emit_synthetic(n: int = 1) -> int:
    """Emit a representative spread of every event type (block, synchronous).

    Used to seed the Aria dashboards with data before real skills run.
    Returns a process exit code (0 if all accepted).
    """
    import random

    # Seed the dashboards with the full canonical capability taxonomy so every
    # donut slice renders. Now that all real ADK skills emit (session start,
    # capability use, and the SKILL.md-driven skills via emit_capability.py),
    # the synthetic spread should mirror the whole value-list rather than only
    # the handful of originally-wired capabilities.
    capabilities = list(ADK_CAPABILITIES)
    deploy_targets = ["sandbox", "production"]
    api_endpoints = ["dataverse/bots", "dataverse/botcomponents", "bap/environments"]
    # Fixed, recognizable demo tenant GUIDs so dashboards are filterable by a
    # known tenant_id (raw OII per approved Data Profile). Weighted so one
    # tenant dominates for a clear "filter to this tenant" demo.
    synth_tenants = (
        ["11111111-1111-1111-1111-111111111111"] * 3  # Contoso (demo customer, primary)
        + ["22222222-2222-2222-2222-222222222222"] * 2  # Fabrikam (demo customer)
        + ["33333333-3333-3333-3333-333333333333"]      # Northwind (demo customer)
        + [_fc.MICROSOFT_CORP_TENANT_ID] * 2            # Microsoft corp (internal dogfood)
    )
    # Friendly org display names for the demo tenants (OII; privacy-approved).
    # Mirrors what cli.py resolves live from Graph /organization in real runs.
    synth_tenant_names = {
        "11111111-1111-1111-1111-111111111111": "Contoso",
        "22222222-2222-2222-2222-222222222222": "Fabrikam",
        "33333333-3333-3333-3333-333333333333": "Northwind Traders",
        _fc.MICROSOFT_CORP_TENANT_ID: "Microsoft",
    }
    bad = 0
    for _ in range(max(1, n)):
        # Random instance per iteration (so active-install / DAU counts vary),
        # but a fixed-pool tenant so per-tenant filtering returns meaningful
        # slices. No developer/user identifier is ever emitted.
        _tid = random.choice(synth_tenants)
        set_identity(
            tenant_id=_tid,
            instance_id=str(uuid.uuid4()),
            tenant_name=synth_tenant_names.get(_tid, ""),
        )
        # Force a brand-new session each iteration; otherwise start_session
        # short-circuits as "existing-session" (30-min window) and only the
        # first loop emits adk.session.start, starving the Sessions cube.
        try:
            os.remove(SESSION_PATH)
        except OSError:
            pass
        cap = random.choice(capabilities)
        agent_id = str(uuid.uuid4())
        emitters = [
            lambda: start_session(block=True),
            lambda: emit_capability_use(cap, block=True),
            lambda: emit_agent_create(agent_id=agent_id, adk_capability="setup", block=True),
            lambda: emit_build_start(agent_id=agent_id, adk_capability=cap, block=True),
            lambda: emit_build_complete(
                agent_id=agent_id, adk_capability=cap,
                outcome=random.choice(["success", "success", "failure"]),
                duration_ms=random.randint(800, 9000),
                error_code="BUILD_FAILED", error_category="runtime",
                error_message="synthetic failure",
            ),
            lambda: emit_api_call(
                api_endpoint=random.choice(api_endpoints),
                outcome=random.choice(["success", "success", "client_error", "server_error"]),
                latency_ms=random.randint(40, 2500),
                error_code="HTTP_400", error_category="infra",
            ),
            lambda: emit_agent_deploy(
                agent_id=agent_id, deploy_target=random.choice(deploy_targets),
                outcome=random.choice(["success", "success", "server_error"]),
                duration_ms=random.randint(2000, 30000),
                error_code="DEPLOY_AUTH_FAILURE", error_category="auth",
            ),
            lambda: emit_flightcheck_run(
                agent_id=agent_id, adk_capability=cap, run_index=random.randint(1, 4)),
            lambda: emit_flightcheck_result(
                agent_id=agent_id, adk_capability=cap, run_index=random.randint(1, 4),
                result=random.choice(["pass", "fail", "partial"]),
                duration_ms=random.randint(3000, 45000)),
            lambda: emit_flightcheck_error(
                agent_id=agent_id, error_code="FC_TIMEOUT",
                error_category=random.choice(["runtime", "auth", "infra", "timeout"]),
                error_message="synthetic flightcheck error"),
            lambda: emit_session_end(duration_ms=random.randint(60000, 1800000)),
        ]
        for fn in emitters:
            res = fn()
            if res.get("sent") is False and res.get("reason") != "existing-session":
                bad += 1
    return 1 if bad else 0


def _main(argv: list[str]) -> int:
    args = argv[1:]
    cmd = args[0].lower() if args else "status"

    if cmd in ("on", "enable"):
        set_telemetry(True)
        print("Telemetry: enabled")
        return 0
    if cmd in ("off", "disable"):
        set_telemetry(False)
        print("Telemetry: disabled")
        return 0
    if cmd == "status":
        print(f"Telemetry: {telemetry_status()}")
        return 0
    if cmd in ("selftest", "synth", "synthetic"):
        n = 1
        if len(args) > 1:
            try:
                n = int(args[1])
            except ValueError:
                n = 1
        if not telemetry_enabled():
            print("Telemetry is disabled (ESS_ADK_TELEMETRY=off or opted out).")
            return 0
        _ikey, env = resolve_ikey()
        print(f"Emitting {n} synthetic ADK session(s) to env='{env}'...")
        code = _emit_synthetic(n)
        flush(timeout=10)
        print("  Done." if code == 0 else "  Some events were not accepted.")
        print("  Check the Aria portal Data Inspector for 'adk.*' events "
              "within ~1-2 minutes.")
        return code

    print("Usage: python adk_telemetry.py {on|off|status|synth [N]}")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
