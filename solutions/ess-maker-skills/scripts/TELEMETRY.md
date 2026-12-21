# ESS ADK / FlightCheck Telemetry — Investigation Guide

This document is the entry point for **investigations** that involve ESS ADK
or FlightCheck telemetry — for example, "was the event from tenant X emitted
by an up-to-date clone of the ADK, and if not, how far behind was it?"

It is written for AI agents (Copilot, Agency, …) and humans troubleshooting
a specific tenant or event. It is **not** documentation for building
dashboards or aggregate reporting.

> **Position on toolkit version dimensions:**
> The `toolkit_git_sha` and `toolkit_git_branch` dimensions added in PR #335
> (and their `agent_type` derivation in PRs #336 / #337) are intended
> **only for reactive per-tenant / per-event investigations** of the kind
> described below. They are **not** meant to back an Aria dashboard tile.
> The ADK is a source-only repo: makers pull `main` / `main-ca` whenever
> they choose, so the SHA has effectively unbounded cardinality and any
> donut split-by SHA would degenerate to a mess of single-count wedges
> within days. Dashboards continue to use `adk_version` (bounded, release-
> cadence) for coarse cohorting; SHA + branch exist here for the
> investigation workflow only.

---

## Where events go

ESS ADK and FlightCheck emit to the 1DS OneCollector pipeline. Every event
lands in two places:

- **Aria RTA cubes** — powers the portal dashboards. Cube-side dimension
  registration is required for tiles to query a field, and RTA has a
  ~30-day hot window. Good for aggregate charts, poor for per-event drill-
  down.
- **Kusto (Asimov)** — every field on every event, stored raw as columns.
  No cube-side dim registration needed; retention is longer than RTA's
  hot window. **This is the surface for investigations.**

Prod project id: `311254257bbc417e860c76781d4863c8`.
Dev project id:  `08e397b2c6c243eeaeb341e111c36167`.

## Planner capability measurement

Planner capability usage is recorded once at admission of a requested planning
operation, not by each `scripts/planner/cli.py` invocation. Incidental
`setup-status`, `snapshot-config`, `capture-setup`, and `capture-discover` calls
from other skills do not emit Planner usage. A genuine maker-approved planning
handoff still counts. Continuations, phases, and retries of the same operation
do not add another capability event; a new independent request does.

Schema 1.10.0 adds optional `invocation_source` to the existing
`adk.capability.use` event: `direct` or `delegated`, with other SDK inputs
normalized to `unknown`. Omitted values leave existing callers' event-specific
properties unchanged. This is bounded technical metadata, not user text, an
identity, a task description, or a calling skill's free-form name. Apply the
existing-table schema/classification review below when rolling out this
optional field; no new event class is introduced.

Historical Planner counts measured CLI calls, including housekeeping, and
cannot be reinterpreted as requested planning operations. The source field is
absent on those historical events; do not infer direct/delegated intent from
its absence. This counting change does not alter session, API, or error
emitters, imply a completed plan, or retroactively correct existing reports.

## Privacy tagging for new event classes

**Every new telemetry event class requires a DataMap privacy-tagging review
for its backing Kusto assets.** Adding an emitter, receiving HTTP 200/204 from
OneCollector, or registering an Aria cube does not classify the stored table.
Missing catalog tags can produce M365 Kusto GDPR Compliance findings in S360
even when event payloads conform to the approved privacy scope.

This is a **maintainer operation**, not a setup step for makers using the kit.
It changes service-side catalog metadata; adding a property to an event
envelope or merging a code-only PR does not remediate missing asset tags.

When adding an event class, or changing the fields in an existing class:

1. **Review the stored data against the approved privacy scope.** Include
   pipeline-added fields, identifiers, error text, and retention, not just
   properties explicitly emitted by the SDK. New or changed data outside that
   scope needs privacy review before collection. Existing approval is not
   blanket approval for future schemas.
2. **Inventory the exact backing tables after ingestion.** Confirm the
   physical cluster, database, table, and service ownership in the catalog.
   The Aria query endpoint is not necessarily the canonical DataMap asset URI.
   Check dev and prod separately; tags on one asset do not establish tags on
   another. If the event reuses a table, revalidate that table's classification
   against the changed schema.
3. **Apply the reviewed classification with authorized DataMap tooling.**
   For an asset confirmed to contain only data covered by the approved
   nonpersonal scope, use `Privacy.Asset.NonPersonal`. If that classification
   does not fit, obtain the appropriate privacy guidance and tags instead.
   Do not tag an entire database or cluster to cover a new event class, and
   preserve existing ownership, residency, lineage, and other metadata.
4. **Read back the exact asset.** Verify that the intended tag is final and
   applies to that table, there are no conflicting final privacy
   classifications, and unrelated metadata is unchanged. Module installation
   or a successful service-level permission check alone does not prove that
   an asset write succeeded.
5. **Verify downstream compliance separately.** Allow the catalog and S360
   evaluator to refresh. Record the table URI, classification basis, write
   and readback timestamps, and refreshed finding status in the appropriate
   internal tracking item. Close a compliance bug only after the refreshed
   finding is confirmed cleared, not merely because the tag write succeeded.
   If access or propagation blocks completion, record an owner and follow-up
   rather than claiming the event is fully onboarded.

### Exact asset lookup does not require RDD discovery

A `403` from the resource-discovery / RDD API does **not** establish that
DataMap tag reads or writes are denied. Discovery and exact-resource tagging
are separate API operations. Try the supported exact-resource read before
declaring tagging blocked; do not request broader discovery access merely
because that optional lookup failed.

Resolve the exact physical catalog location from private deployment records
or an authorized project owner. The URI shape is:

```text
https://<physical-cluster-host>/<database>/<table>
```

`https://kusto.aria.microsoft.com` is the authenticated **query gateway**,
not the canonical asset host. A `404` for a guessed gateway-based asset URI
does not prove the table is absent or its canonical asset inaccessible.
Confirm the table exists using the gateway's database schema, then read the
physical URI and check the returned `URI`, `Store`, and final
`Microsoft.ServiceTree` owner against private service inventory. Resolve dev
and prod independently; do not assume the same physical host for every
project, region, or future deployment.

Keep physical cluster addresses, ServiceTree IDs, package-feed locations,
and verification evidence in private operational records. Public examples
must use placeholders, not actual deployment identifiers.

### Official PowerShell session

Use the official `Microsoft.DataMap` module; the commands below were verified
with version `1.9.4` in PowerShell 7. Obtain the approved organization-scoped
package-feed location from internal installation guidance. An incorrect
project-scoped feed URL can return `FeedIdNotFound` even when the correct
feed is accessible.

On Windows, the validated session setup loads the Microsoft-signed WAM
runtime supplied by an installed `Az.Accounts` module. This avoids mistaking
local broker/assembly-loading errors for denied DataMap permissions. Do not
download an arbitrary replacement DLL or weaken signature checks.

```powershell
$az = Get-Module -ListAvailable Az.Accounts |
    Where-Object { Test-Path (Join-Path $_.ModuleBase 'lib\netstandard2.0\msalruntime.dll') } |
    Sort-Object Version -Descending | Select-Object -First 1
if (-not $az) { throw 'An installed Az.Accounts WAM runtime is required for this Windows setup.' }
$broker = Join-Path $az.ModuleBase 'lib\netstandard2.0\msalruntime.dll'
$signature = Get-AuthenticodeSignature -LiteralPath $broker
if ($signature.Status -ne 'Valid' -or
    $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
    throw 'Microsoft WAM runtime signature verification failed.'
}
[void][System.Runtime.InteropServices.NativeLibrary]::Load($broker)
Import-Module Microsoft.DataMap -RequiredVersion 1.9.4
[void][System.Reflection.Assembly]::Load('System.Text.Encodings.Web')
[void][System.Reflection.Assembly]::Load('System.Text.Json')
Set-DataMapConnectionSettings -Environment Production
```

Use normal corporate sign-in. Never print tokens or commit authentication
state. An optional service-level `Test-UserPermission` check from
`Microsoft.DataMap.Rbac` is not a substitute for the exact read, actual write,
and readback. A real exact-resource `403` or write `TAG_ACCESS_EXCEPTION`
remains an authorization blocker; do not infer success from module setup.

### PipelineInfo_ClientIp: check the value, not just the column name

The presence of `PipelineInfo_ClientIp` alone is **not a reason to block**
the reviewed ADK nonpersonal classification. The stored Aria pipeline IPv4
values checked for ADK have their last octet zeroed, rendered as `.000`;
they are not full client IP addresses. The applicable internal privacy
guidance treats removal of that octet as removing the individual IP
identifier. This is different from hashing a full IP or retaining a raw one.

For auth-attempt telemetry, the diagnostic fields are a random auth-attempt
GUID, GUID-only correlation IDs, bounded authentication outcomes/categories,
and duration, not a token, user account identifier, or raw exception field.
Verify that the current stored schema retains those constraints and the
approved retention. Those checks, together with the verified scrubbed IP
representation, support the existing ADK System Metadata/OII classification;
the column name does not introduce a new privacy blocker.

Recheck the current table rather than treating that observation as a promise
about future data. Run an aggregate-only query through the authenticated
gateway; do not dump IP values into chat, a PR, or a public issue:

```kusto
adk_auth_attempt
| extend ipParts=split(PipelineInfo_ClientIp, ".")
| extend scrubbedIp=PipelineInfo_ClientIp matches regex @"^\d{1,3}\.\d{1,3}\.\d{1,3}\.000$"
    and toint(ipParts[0]) between (0 .. 255)
    and toint(ipParts[1]) between (0 .. 255)
    and toint(ipParts[2]) between (0 .. 255)
| summarize rows=count(),
    populatedIp=countif(isnotempty(PipelineInfo_ClientIp)),
    scrubbedIp=countif(scrubbedIp),
    unexpectedIp=countif(isnotempty(PipelineInfo_ClientIp) and not(scrubbedIp))
```

Replace only the table identifier for another reviewed event class. A
positive populated count with `unexpectedIp == 0` confirms the checked stored
values match the known scrubbed format. An empty table or all-empty IP column
provides no evidence of pipeline scrubbing. Full IPs, IPv6, other unexpected
representations, new identifying fields, or data outside the approved scope
require investigation/privacy guidance before applying `NonPersonal`.
Scrubbed IPs alone do not classify the rest of a table, and this check does
not establish upstream raw-IP processing or retention.

### Read, tag one reviewed table, and independently verify

After confirming the current schema, classification, and aggregate checks,
use the authenticated session above. Replace both placeholders using private
deployment records for the single reviewed table. Do not copy deployment
identifiers or the resulting snapshots into this public repository.

```powershell
$uri = '<canonical table URI from private deployment records>'
$expectedServiceId = '<service owner GUID from private inventory>'
if ($uri.StartsWith('<') -or $expectedServiceId.StartsWith('<')) {
    throw 'Replace both placeholders with the reviewed asset and owner first.'
}
$before = Get-DataMapResourceTag -ResourceUri $uri -IncludeNonFinalTags
if ($before.URI -ne $uri -or $before.Store -ne 'Kusto') {
    throw 'Unexpected catalog asset identity.'
}
$owner = @($before.Tags | Where-Object {
    $_.TagName -eq 'Microsoft.ServiceTree' -and $_.IsFinal -and
    $_.TagProperties['ServiceId'] -eq $expectedServiceId
})
if ($owner.Count -eq 0) { throw 'Expected final ESS ADK ownership is missing.' }
$conflicts = @($before.Tags | Where-Object {
    $_.TagName -like 'Privacy.*' -and $_.IsFinal -and
    $_.TagName -ne 'Privacy.Asset.NonPersonal'
})
if ($conflicts.Count -gt 0) { throw 'Review conflicting final privacy classifications first.' }
Set-DataMapResourceTag -ResourceUri $uri -Store Kusto `
    -TagName Privacy.Asset.NonPersonal -SkipPatternConversion
$after = Get-DataMapResourceTag -ResourceUri $uri -IncludeNonFinalTags
$final = @($after.Tags | Where-Object {
    $_.TagName -eq 'Privacy.Asset.NonPersonal' -and $_.IsFinal -and
    -not $_.IsInherited -and [string]::IsNullOrEmpty($_.Column) -and
    [string]::IsNullOrEmpty($_.InnerField)
})
if ($after.URI -ne $uri -or $after.Store -ne 'Kusto' -or $final.Count -eq 0) {
    throw 'Final direct table-level classification was not verified.'
}
```

Save the before/after snapshots privately and compare all original tag IDs,
properties, and final/inherited flags; preserve ownership, region, residency,
lineage, and scanner suggestions. Repeat the read in a fresh authenticated
process before reporting success. A `DataScan.Detection.IPAddress` detector tag
is not the same as a final `Privacy.Subject.IPAddress` classification; scanner
suggestions alone also do not override the reviewed scope. Do not delete
detector tags or replace other tags to silence a concern or force a result.

In the PR, link the internal tracking item containing the classification and
verification evidence, or an explicitly owned follow-up if the table does not
exist yet. Do not publish raw telemetry or internal investigation details in
public repository content.

## How to connect to Kusto

- Cluster: `https://kusto.aria.microsoft.com`
- Database: the Aria project id (see above)
- Auth: your corp AAD identity
- Access: requires Aria **Event reader** role on the project (the Metric
  reader role for dashboard viewing is not enough).

See [`telemetry_queries.kql`](telemetry_queries.kql) — the self-serve query
pack — for full connection instructions and a canonical set of KQL queries
covering usage, verdicts, categories, per-tenant breakdown, run duration,
Vorpal client events, and (**§9**) toolkit version coverage.

## Column naming reminder

Column casing differs by table family:

| Table family | Casing | Example fields |
|---|---|---|
| `essmakerkit_flightcheck_run` / `_check` | camelCase | `tenantId`, `tenantName`, `instanceId`, `toolkitGitSha`, `toolkitGitBranch` |
| `adk_session_start`, `adk_capability_use`, `adk_agent_create`, `adk_agent_deploy`, `adk_build_complete`, `adk_api_call`, `adk_connect_lifecycle` | snake_case | `tenant_id`, `tenant_name`, `instance_id`, `toolkit_git_sha`, `toolkit_git_branch` |

Time column on every table: `EventInfo_Time` (UTC).

## Connect journey and authentication evidence (schema 1.9)

`adk_connect_lifecycle` retains its existing events and adds prospective fields:

| Fields | Meaning |
|---|---|
| `correlation_id`, `event_id`, `event_sequence`, `event_timestamp`, `journey_started_at` | Durable journey identity, repeat-delivery identity and source chronology, independent of the 30-minute CLI session |
| `step_id`, `step_index`, `step_attempt`, `flow_version`, `journey_schema_version` | Original connector step and comparable flow revision; a zero attempt/index/version is unknown, not a measured zero |
| `environment_id`, `validation_realm`, `target_ring` | Selected environment, dev/test/prod agent validation realm and test/preprod/prod platform realm (API ring), when available |
| `duration_kind` | Phase pause/completion durations are unpaused elapsed time, not measured human effort |

Workday persists per-phase attempts across reloads and resets them for a new journey.
ServiceNow retains original contract steps rather than only their coarse legacy phase
aliases. Truncated legacy histories and migrated journeys do not invent attempt baselines.
Source timestamps and sequences, not upload order, determine transition order.
The API ring in `target_ring` is the runtime service ring. The
`validation_realm` is the separate Dev/Test/Prod agent target. Historical events
are not backfilled, and target changes do not retroactively label old events.
An `abandoned` transition can record target rotation; it is not proof of an explicit
user exit or an inactivity-based abandonment threshold.

`adk_auth_attempt` records one terminal outcome for a complete shared AgentBuilder,
Dataverse or Flow token acquisition. A silent-cache miss followed by interactive
success counts once. Fields are `auth_attempt_id`, `auth_service`, `auth_method`,
`outcome`, `error_category`, `duration_ms`, `adk_capability`, `connector`,
`correlation_id`, `step_id`, `target_ring` and `validation_realm`, plus common
dimensions. Capability attribution is
derived from the bounded SDK entry point or an explicit operation context. Connect
adds its current Workday or ServiceNow journey, step, service ring and agent target
when lifecycle state is available. Categories, services and operation labels are bounded; credentials,
user identity and raw error text are not collected. A failed acquisition must not
inherit another tenant's cached identity. Emission is fail-open and does not change
sign-in return values or exceptions.

This first pass supports observed usage, step progress, cohort completion-to-date,
retries and bounded blockers/sign-in outcomes. It does not instrument every Graph,
ARM, PAC, provider or manual sign-in.
Explicit prompt/wait/exit attribution, full restart linkage, first-ever customer
classification, inactivity/return thresholds, feedback/exit-reason collection
and post-setup runtime use remain follow-up work.
No new maker prompts, approved thresholds or Aria chart changes are introduced.

## Internal test-tenant attribution

FlightCheck and ADK platform events share the explicit tenant-ID allow-list in
`flightcheck/telemetry.py` for their `tenantClass` / `tenant_class` dimensions.
`internal` is the historical reporting bucket for **known non-customer
traffic**. It includes Microsoft corporate and dogfood tenancy as well as
explicitly verified partner, self-service, and demo test tenants; the label
does not assert that every listed tenant is Microsoft-owned. Classification
never uses display-name patterns, so an unrelated customer with a similar name
is not reclassified. `ESS_ADK_INTERNAL_TENANTS` can extend the allow-list
locally.

Hard-coded additions require recorded provenance: confirmation from the tenant
owner, or a production-usage investigation that resolves the tenant through
Microsoft Graph followed by an explicit maintainer decision that it is
non-customer traffic. The six test/demo IDs added in PR #458 followed the latter
path and were also excluded from every externally scoped Aria chart.

Classification happens when an updated clone emits an event. It does not
rewrite historical events or change older clones. External dashboard charts
therefore also need tenant-ID exclusions for previously misclassified test
activity; keep those exclusions when adding tenants to the emitter allow-list.
Raw customer-only queries must apply the canonical
`knownNonCustomerTenantIds` exclusion in
[`telemetry_queries.kql`](telemetry_queries.kql), because historical rows and
events from older clones may still say `tenantClass == "customer"`.

## Diagnostic outcomes are not release readiness

Native DA diagnostic runs retain their diagnostic `overall` in legacy
FlightCheck events. Their `runOutcome` labels describe inspection, never
release approval:

| `overall` | Legacy `runOutcome` | Additive `adk.flightcheck.result` |
|---|---|---|
| `SETUP_CHECKS_PASSED` | Setup checks passed | `pass` |
| `CHECKED_WITH_NOTES` | Checked with notes | `partial` |
| `SOME_CHECKS_UNVERIFIED` | Some checks could not run | `partial` |
| `ISSUES_FOUND` | Setup issues found | `fail` |

A skipped-only diagnostic is unverified even when failure, error, blocked,
and warning counts are zero. Legacy readiness runs and profiles that retain
the `READY` / `READY_WITH_WARNINGS` / `NOT_READY` contract keep their existing
count-based projection.

The time-to-green and per-tenant readiness queries explicitly restrict both
their denominators and verdict predicates to readiness outcomes. Diagnostic
runs remain in usage and outcome distributions, but do not start a readiness
failure clock, end one, or inflate the ready rate. For historical data, use
`overall` for that exclusion: older emitters could label diagnostic
`runOutcome` as `Ready`. This updates emitted payloads and the checked-in query
pack, not deployed dashboards or historical events.

## Sessions and active-install reporting

All SDK activity emitters, including the capability shim and validated client
event batches, ensure `adk.session.start` is recorded before sending activity.
Allocating a session ID (including for a FlightCheck run index) is not evidence
that its start event was recorded. The SDK persists that distinction in
`~/.adk/session.json`, reuses sessions within the 30-minute inactivity window,
and records a missing start for legacy session files on their next activity.
Starts use the activity's session, install, tenant, and agent-type attribution;
they do not carry capability-specific dimensions. Recording is tracked per
install/tenant/agent-type/telemetry-project context within the session, so an
earlier unknown-tenant or other-clone start cannot suppress a start in the
correct dashboard cohort. A session spanning contexts can therefore have a
start in each; use distinct `session_id` when combining cohorts.

A start is marked recorded only after delivery or successful local buffering.
The reservation owner sends the start and its first activity in one ordered
collector batch, so bounded process-exit flushing cannot persist the start
while dropping that activity between two network calls. While another process
owns a pending start, later activity is buffered with that exact
session/context prerequisite instead of being sent ahead of it; unrelated
contexts may continue flushing without releasing the waiting activity.
Completed start evidence is persisted separately from the current 30-minute
session record, so a queued follower remains eligible after session rollover
or after an older clone rewrites `session.json`. The completion ledger retains
the latest 1,000 contexts; current-session starts use the session record without
scanning that history. If a late follower outlives its completion evidence and
has no unexpired start reservation, retry reconstructs a matching recovery start
ahead of it. This can duplicate an older start, so count distinct session IDs,
not start-event rows, even within a cohort.

The legacy `telemetry-buffer.ndjson` compatibility boundary remains a sequence
of raw Common Schema envelopes. Prerequisite-bearing followers use a new
sidecar queue; older clones ignore that sidecar instead of uploading its wrapper
objects as malformed telemetry, and a current clone promotes eligible nested
envelopes back into the legacy queue. Current readers also migrate wrapper rows
written by prerelease revisions of this change. Failed buffered events are
retried by the normal transport. Successful raw-buffer flushes promote eligible
followers before the current activity is appended, so repeated public emissions
do not indefinitely starve the sidecar. Promotion respects the retry-buffer count
and UTF-8 byte budgets; followers that do not fit remain pending. Invalid retry
rows are removed into a bounded local `telemetry-buffer.ndjson.invalid`
quarantine rather than blocking all later valid events.

File locks coordinate overlapping CLI processes; network requests do not hold
the session-state lock or the active retry-buffer lock. A flush atomically
detaches its snapshot under a fresh token and claim timestamp, so concurrent
appends remain active, an aged queue does not create an immediately stale
lease, and an expired owner cannot delete or reconcile a successor's snapshot.
When a start/activity batch exceeds a retry-buffer count or byte budget, the
start is retained and activities are shed until both limits are met.
This remains best-effort telemetry, not exactly-once delivery: process crashes,
unwritable state, and bounded-buffer eviction can still cause loss or duplicates.

The active-user charts deduplicate session starts by `instance_id`; they measure
active installs, not identified people. The fix is prospective: it does not
backfill historical capability events whose session starts were never emitted.

### Validating capability-first session recording

You do not need to reproduce a missing session in a real tenant. From the
**repository root**, run this deterministic, offline check:

```powershell
python -m pytest -q -s tests\test_adk_telemetry.py::test_allocated_session_and_run_index_do_not_suppress_start
```

It allocates a session and FlightCheck run index **without starting telemetry**,
then emits `setup` and `connect` capabilities before calling `start_session`.
Expected: a printed `PASS` explanation and `1 passed`. Assertions require one
start followed by both activities, the same session and attribution/project on
all three, and no duplicate from the later explicit start. The test captures the
real SDK's outgoing envelopes in memory, uses temporary state, and makes no
network requests or changes to your existing `~/.adk` files. It fails if
capability-first activity can bypass recording its start.

Run the transport/session regressions, including Dawn's concurrent-owner failure
case, with:

```powershell
python -m pytest -q tests\test_adk_telemetry.py
```

The public-emission follower regression deliberately holds the first collector
request open, buffers a concurrent capability, returns HTTP 503 for the owner,
then emits more capabilities. It requires the waiting capability to arrive
behind its start without manually draining private queues. Other regressions
cover failed state writes, malformed retry files, legacy state, rollover, and
followers arriving both before and after completion-history eviction.

**Optional live ingestion check:** offline assertions prove emitter behavior,
not collector ingestion or dashboard freshness. This PowerShell command routes
two test capabilities to the **dev project only**, respects your existing
telemetry consent, and prints the session ID and synchronous results. It uses
your normal local session/identity; do not delete session files or disable
consent to run it.

```powershell
@'
import json
import os
import sys
from pathlib import Path

os.environ["ESS_ADK_ARIA_ENV"] = "dev"
os.environ.pop("ESS_ADK_ARIA_IKEY", None)
sys.path.insert(0, str(Path("solutions") / "ess-maker-skills" / "scripts"))
import adk_telemetry as adk

print("session_id:", adk.get_session()[0])
print("setup:", json.dumps(adk.emit_capability_use("setup", block=True)))
print("connect:", json.dumps(adk.emit_capability_use("connect", block=True)))
print("later start:", json.dumps(adk.start_session(block=True)))
'@ | python -
```

`sent: true` with HTTP 200/204 means collector acceptance, not proof that Kusto
or Aria has processed the events. `disabled` means consent is off; `buffered`
means delivery needs a later successful retry. If both capability deliveries
succeed, the later start should report `existing-session`.

In the **dev** Kusto database `08e397b2c6c243eeaeb341e111c36167`, substitute the
printed ID:

```kusto
let validationSession = "<printed-session-id>";
union withsource=EventTable adk_session_start, adk_capability_use
| where session_id == validationSession
| project EventInfo_Time, EventTable, session_id, instance_id, tenant_id,
          tenant_class, agent_type, surface, adk_capability
| order by EventInfo_Time asc
```

After ingestion, verify both capabilities have a matching start for their
session/install/tenant/agent-type/surface. The session may already have a dev
start, so it need not be newly timestamped; recovery can also duplicate starts.
Agent type follows the toolkit's shipped release-line marker, including on
feature branches; local cohort correctness is separately asserted by
`test_first_activity_records_start_with_matching_attribution`.
Do not use production dashboard changes as the immediate pass/fail signal.
The existing `--emit-synthetic` smoke test explicitly starts a session first,
so it is not a reproduction of the capability-first defect.

## What each identifier means

| Field | Meaning |
|---|---|
| `tenant_id` / `tenantId` | Raw Microsoft Entra tenant GUID of the maker (OII per approved Data Profile) |
| `tenant_name` / `tenantName` | Best-effort org display name (OII; may be empty on older events) |
| `instance_id` / `instanceId` | Random GUID pinned per install (`.adk/config`); a single tenant may have many. **This is the unit of "one maker's clone."** |
| `session_id` / `sessionId` | 30-minute session grouping of events from one install |
| `adk_version` / `adkVersion` | The shipped VS Code extension's `package.json` version — coarse, only bumps on manual maintainer commits |
| `toolkit_git_sha` / `toolkitGitSha` | 7-char hex SHA of the clone's local `HEAD` — the precise upgrade posture signal |
| `toolkit_git_branch` / `toolkitGitBranch` | Bounded classification: `main`, `main-ca`, `detached`, `other`, `unknown` |
| `agent_type` / `agentType` | Toolkit release line: `custom_agent` (`ca`) / `declarative_agent` (`da`) / `unknown`. Independent of the selected agent and checkout branch. |

### Toolkit release-line attribution

`src/reference/toolkit-release.json` ships with `releaseLine: "da"` on `main`
and `"ca"` on `main-ca`. It is toolkit metadata, not the selected agent's
workspace `releaseLine`; it is available before setup and survives feature
branches, linked worktrees, detached checkouts and source ZIPs. Both ADK and
FlightCheck use it. Maintainers must preserve the branch-specific value when
porting changes between release lines.

An explicit `ESS_ADK_GIT_BRANCH` override retains priority and uses the legacy
bounded branch classifier. Without an override, a malformed or unreadable
marker produces `unknown`, never a guessed family or an emission failure.
An absent marker retains the legacy branch/source fallback. The separate
`toolkit_git_branch` / `toolkitGitBranch` field still reports the actual bounded
checkout state; a feature branch can correctly emit `other` alongside a known
agent type. This changes future attribution only; historical `unknown` events
are not relabeled.

`adk_connect_lifecycle` records privacy-safe provider lifecycle transitions.
For Workday investigations, filter `connector == "workday"` and stitch one
run using `correlation_id`. Its bounded dimensions include `lifecycle_event`,
`phase`, `outcome`, `duration_ms`, `retry_count`, `resume_count`, and
`blocker_category`. Maker-validation blockers can also carry the bounded
`remediation_id` (`WD-E2E-006`). Legacy `employee_validation` phase input is
normalized to `maker_validation`. `agent_id` is emitted only when it is a
canonical GUID. It does not contain free-form errors, URLs, connection
identifiers, or employee data.

`phase` is restricted to the six Workday phases (normalized with underscores)
or `unknown`. `blocker_category` is restricted to `auth`, `permissions`,
`connection`, `runtime`, `validation`, `state`, `timeout`, `platform`, or
`unknown`. Arbitrary caller values are never slugged into dimensions.

One `invoked` event is recorded per lifecycle when the controller's outer
`status` boundary starts a `/connect` conversation, not for repeated progress
refreshes or internal controller commands. If target reconciliation rotates
the lifecycle, the invocation is carried to the new correlation.
Blocking an active phase records `phase_paused` followed by `blocked`; a later
retry records `phase_resumed`. `phase_completed.duration_ms` is cumulative
active time across all paused/resumed segments for that phase.
Use the lifecycle event's journal timestamp and `duration_ms` for transition
analysis; asynchronous delivery means `EventInfo_Time` can be later.

Changing an existing target environment, agent identity, Entra tenant, or
Workday tenant starts a new correlation ID. An in-progress prior run records
`abandoned` before rotation. Journal records retain their own correlation IDs,
so bounded history can safely contain events from both the previous and current
target without combining them in Kusto.

---

## Blocked verdict: splitting by cause (`blockReason`, schema 1.5)

The run verdict donut shows a single `Blocked (gate)` wedge: an essential
platform capability was unavailable, so the run is release-blocking. That
wedge does not say *why*. `blockReason` splits it by cause so admin-API
authorization denials are countable on their own.

Emitted on both `essmakerkit_flightcheck_run` and
`essmakerkit_flightcheck_check`. Bounded enum (never free-form):

| `blockReason` | Meaning |
|---|---|
| `adminApiAuthorization` | Admin-API call denied by authorization: HTTP 401/403 or an `AADSTS*` error. This is the signal the split exists to count. |
| `adminApiUnavailable` | Required admin API could not be reached for a non-auth reason: 404 wrong-environment, 5xx, timeout, connect error. Kept separate so the known test-ring 404 wrong-host case does not inflate the auth count. |
| `checkpointContract` | A checkpoint contract was missing or unresolved (target context/evidence not provided). |
| `profileCardinality` | A profile family did not emit its required minimum validation rows. |
| `evidenceAmbiguous` | The evidence window held multiple candidate or non-terminal runs, so the result could not be scored. |
| `other` | Blocked for a cause outside the set above (explicit exhaustive fallback). |

Nuances:

- **Check events:** `blockReason` is non-empty only when `status == "Blocked"`.
  It is `""` for every non-blocked check.
- **Run events:** when a run has one or more blocked checks, the run's
  `blockReason` is the highest-precedence cause among them. Precedence
  (highest first): `adminApiAuthorization` > `adminApiUnavailable` >
  `checkpointContract` > `profileCardinality` > `evidenceAmbiguous` >
  `other`. A run with no blocked checks emits `""`.
- **Decoupled from `runOutcome`.** A run can have `blocked > 0` but an overall
  `runOutcome` of `Failed`/`Blocked (check errored)` (errored/failed rank above
  blocked in the donut). The run still emits its `blockReason` whenever any
  blocked check exists, so auth blocks are countable regardless of the final
  donut slice. Count blocked customers/runs from `blockReason`, not from the
  `runOutcome` wedge.
- **Pre-1.5 data:** an empty `blockReason` on a blocked row is an event emitted
  before this field shipped, not a classification of "no reason."

### Coverage boundary (known gap, tracked as follow-up)

`adminApiAuthorization` is emitted only when a required admin-API client
raises on the authorization/binding path, where `cli._classify_client_block`
sees the HTTP 401/403 or `AADSTS*` error. The Graph and Power Platform admin
clients normalize *later* API responses into structured error dicts rather
than raising, so a **post-auth** authorization denial (a 401/403 returned by
a data call after the client already authenticated) may bypass the classifier
and surface as a `Failed` check or `adminApiUnavailable`, not
`adminApiAuthorization`. This path is not exercised by an automated test
because there is no safe test tenant that reliably returns a post-auth
401/403 without side effects. Treat the `adminApiAuthorization` count as a
**lower bound** on admin-API authorization blocks, and track closing this gap
(classify normalized client error dicts, add a tenant-free regression) as
follow-up work.

See `telemetry_queries.kql` section 3b for the customers-and-runs-blocked
queries.



1. **Fetch the (install, SHA, branch) triple for the tenant / event of interest.**
   Use `telemetry_queries.kql` §9a (FlightCheck) or §9b (ADK platform tables).
   The result is one row per install with the SHA it was emitting from and
   the branch classification (`main` = DA, `main-ca` = CA, `other` /
   `detached` / `unknown` = anything else).

2. **Determine "how far behind" via GitHub compare API.** Kusto cannot
   call GitHub, so this step is out-of-band (script, agent, or manual
   `curl`):

   ```
   GET https://api.github.com/repos/microsoft/Employee-Self-Service-Agent-Developer-Kit/compare/{tenant_sha}...{branch_head}
   ```

   where `{branch_head}` is `main` when `toolkitGitBranch == "main"` (DA)
   or `main-ca` when `toolkitGitBranch == "main-ca"` (CA). Response fields
   you care about:

   | Field | Interpretation |
   |---|---|
   | `behind_by` | Exact commits-behind count |
   | `ahead_by` | Non-zero if the maker has local / topic-branch commits not on the shipping branch |
   | `commits[].commit.author.date` | Age of each commit between the emitter and head |
   | `files[]` | Files that changed — useful for "does the delta include the fix I care about?" |

3. **Interpret the answer for the tenant.** A single tenant can have
   many installs on different SHAs simultaneously (each maker on that
   tenant has their own clone). §9d in `telemetry_queries.kql` surfaces
   this case explicitly. If it applies, report per-install rather than
   per-tenant.

## Edge cases and gotchas

- **`toolkit_git_branch == "other"`** — maker is on a topic/fork branch.
  GitHub compare still works, but "behind" is meaningful only relative
  to a chosen base; note the branch is non-standard in the report.
- **`toolkit_git_branch == "detached"`** — SHA is directly a commit;
  compare against `main` or `main-ca` per `agent_type`. Same workflow.
- **`toolkit_git_sha == "unknown"` or `toolkit_git_branch == "unknown"`** —
  the install's `.git` was missing or malformed (e.g., ZIP download,
  not a `git clone`). Nothing to compare; report "version not
  determinable" for those events.
- **Short-SHA ambiguity.** 7 hex chars against a repo with a few
  thousand reachable commits per branch → collision probability is
  vanishingly small. If GitHub returns 422 "ambiguous", the SHA
  transport truncated something legitimately unique; investigate the
  emitter rather than assuming ambiguity.
- **Force-pushed / GC'd SHAs.** A topic branch that was squash-merged
  and deleted may leave the maker's SHA unreachable from any current
  branch. Rare for `main` / `main-ca` (which are protected). If it
  happens, GitHub compare returns 404.

## Why not just build a dashboard?

Because SHA cardinality grows every time anyone merges to `main` or
`main-ca`. Within a 30-day window there can easily be dozens of distinct
SHAs across a modest install base — a donut becomes unreadable, and the
"tenants by SHA" measure double-counts any tenant with multiple installs
on different versions.

The right dashboard-side aggregation of "upgrade posture" would need an
emit-time age signal (e.g., a `toolkit_git_commit_date` dimension), which
is a follow-up ADO task, not part of PRs #335 / #336 / #337. Until that
lands, this document + `telemetry_queries.kql` §9 is the sanctioned way
to consume the SHA and branch dimensions.

## Related files

- [`telemetry_queries.kql`](telemetry_queries.kql) — PM self-serve KQL
  pack. §9 covers toolkit version coverage investigations.
- [`adk_telemetry.py`](adk_telemetry.py) — the emitter for ADK platform
  events. `common_dimensions()` is where `toolkit_git_sha` /
  `toolkit_git_branch` / `agent_type` are stamped onto every event.
- [`flightcheck/telemetry.py`](flightcheck/telemetry.py) — the emitter
  for FlightCheck run / check events. `_run_data()` and the selftest
  event stamp the camelCase `toolkitGitSha` / `toolkitGitBranch` /
  `agentType` fields.
