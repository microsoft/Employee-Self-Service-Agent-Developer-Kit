<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Hosted checks: compatibility and contracts

WeveNova's `flightcheck_catalog` determines which maker checks are included.
Use the exact checkpoint IDs shared with ESS ADK's
[`da_inventory.csv`](../../../scripts/flightcheck/da_inventory.csv), not a
second ID scheme or a subset derived from local role labels. The table below
explains the reviewed v5 assertions; it is not a selector or an allowlist.
Only automatic **replacement of a legacy assessment** uses
[hosted-equivalence.json](hosted-equivalence.json). Matching IDs or scenario
names do not establish equivalent validation.

Use fresh discovery even during local development. Once hosted is selected,
neither failed nor simulated findings trigger a local fallback.

## Evidence and privacy contract

WeveNova returns the minimum evidence needed for FlightCheck to produce a correct,
actionable report. Enforce that boundary before REST/MCP serialization, not by
asking the skill to redact a richer response. Sensitive inspection and comparison
stay server-side; lack of evidence remains Not verified.

Prefer a versioned backend assertion over returning observed configuration.
Accept only declared, bounded expectations from the retained caller context and
evaluate them against fresh authorized reads. A Pass covers every accepted
condition of that assertion. Unsupported or unverifiable conditions cannot be
silently ignored. The clone supplies expectations, not proof or an upload payload.

Return check state, fixed reason codes, check/catalog versions, observation time,
provenance, dependency/coverage information and actionable role-based guidance.
Include only target identifiers needed to bind the response to the request, not
additional identities. Owner/required-role fields identify operational roles,
not people or contact details. Transaction stages use fixed categories.

Do not return raw components, observed schema/ALM payloads, role inventories,
employee identifiers or records, flow inputs/outputs, secrets or downstream
error bodies. Do not add an open-ended evidence bag. Missing report evidence
requires a stronger assertion contract, not unrestricted diagnostic data.
Keep findings, expectations and manual answers out of service/client logs.

## Catalog inventory

In v5 the `maker-only` and `workday` suites and the `setup` and `connect`
scenarios each select all seventeen entries (sixteen API and one manual).
The `prerequisites` suite selects only readiness prerequisites; the `topics`
scenario selects conversation inventory, Workday topics and wiring. Let the
service expand dependencies.

| Hosted check | Mode | Assertion and required handling |
| --- | --- | --- |
| `DA-AGENT-001` | `api` | Read the exact agent; evaluate declared realm/authoring expectations server-side (C4). |
| `DA-CONTENT-001` | `api` | Verify nonempty, typed authored content for that bot and any declared saved-schema expectation (C1). |
| `DA-AUTH-001` | `api` | Check that the sign-in mode is readable and note trigger availability. This does not test employee sign-in. |
| `DA-INSTRUCTIONS-001` | `api` | Verify nonempty text in supported cloud-authored instruction templates. Empty text fails; an unknown shape or expressions alone cannot prove text. |
| `DA-TOPIC-001` | `api` | Count active, inactive and unknown conversations. Unknown activation remains unverified. Exclude only self-contained SAP topics with unambiguous bindings. |
| `ESS-SOLN-001` | `api` | Establish native ESS HR/IT identity from its canonical schema, not a display label or an environment-wide package. |
| `ENV-001` | `api` | Read the exact selected environment as the maker. |
| `ENV-002` | `api` | Verify explicit successful Dataverse provisioning; a linked URL is insufficient. |
| `WD-DA-PKG-001` | `api` | Verify native HR identity and the `msdyn_EssWorkdayRuntime` package. |
| `WD-DA-TOPIC-001` | `api` | Verify six required system topics exactly once and active. Reviewed optional conversations may be absent or inactive, but must be unique and have known activation when present. |
| `WD-DA-WIRING-001` | `api` | Require unique, active ConversationStart, runtime initialization, User Context V2 and User Context Validate topics. Initialization runs exactly once immediately before Validate and is not repeated in User Context V2. |
| `WD-DA-FLOW-001` | `api` | Verify the three reviewed runtime flows are distinct, present and active. |
| `WD-DA-AUTH-001` | `api` | Verify the exact bot's MCSBot authorization and linked team's WriteAccess on both agent-facing runtime flows; this does not change grants. |
| `WD-DA-ATTACH-001` | `manual` | Verify both Workday connection settings/bindings and Allow permission to share parameters. Apply its completion policy only in the host assessment (C8). |
| `DV-CONN-001` | `api` | Verify one active, bound runtime Dataverse connection reference with the expected connector. |
| `ENV-004` | `api` | Join active, in-scope dependencies to maker-visible physical connection health. Apply the same SAP-only exclusion as conversation inventory. Invisible is unverified, not deleted. |
| `WD-RUN-001` | `api` | Inspect agent-facing responses across active Workday flows by default. Only an explicit `flowId` selects the latest run of one flow (C2/C5). |

The maker branch of `_check_reviewed_workday_topics` evaluates the six
`_REQUIRED_SYSTEM_TOPIC_SUFFIXES` in `checks/workday_da.py`. The inventory's
seven-topic description is not the executable predicate. ConversationStart
is a separate wiring assertion. Native DA storage and its Dataverse-backed runtime package are
distinct. The old licensing, administrator and automatic-litmus checks are absent;
do not submit their IDs, infer that they passed or remove those requirements from
an existing local/legacy request.

`maker-workday-other-user` combines all seventeen entries with the mandatory
employee handoff. `maker-only` performs all inspections but does not force that
handoff on healthy history. `workday-other-user` is the focused history workflow.
Both handoff scenarios continue with only agent/content/history; C8 governs
retention of the full assessment across that narrower response.

## Hosted assessment handling

### B1 - Backend data acquisition is outside ADK's responsibility

Local WeveNova can use fixtures during development. Do not inspect its data
source or require live dependency wiring as an ADK rollout gate. Consume the
configured service contract. Preserve declared simulation and unavailable
outcomes; simulated findings exercise the workflow but do not sign off a real
deployment. This is expected development behavior, not a per-check correction.

### B2 - FlightCheck owns the caller evidence contract

Hosted target identity is `environmentId`, `agentId` and service `ring`.
The service ring is not the agent's Dev/Test/Prod deployment realm. Version `2`
of the agent and content assertions evaluates optional declared expectations
for realm, authoring/ALM and saved schema. A request that omits an expectation
does not establish that comparison. These stronger assertions still do not
supply a legacy report or automatically admit a complete local selection.

FlightCheck must compare the complete caller contract before selecting hosted
and again before returning completion evidence. The requirements are defined
in [backend-routing.md](backend-routing.md): exact target/account, stronger
assertions, saved expectations, freshness/provenance and caller output evidence.
Setup's maintenance reports and Connect's phase/provider/invocation evidence
remain requirements, not optional formatting. Keep this mapping in the skill;
do not add Python adapters, backend decisions in consumers, forged legacy output
or report persistence in the stateless service.

### B3 - Coverage grows incrementally

Running the maker `setup` or `connect` scenario is a diagnostic, not an
instruction to run the corresponding lifecycle. Setup needs maintenance
reports for agent access and content. Connect needs its complete phase,
including provider-specific checks and invocation evidence. Do not split a
batch or treat an inline maker report as its completion record. ServiceNow
and local-file checks are not in the v5 maker suite. Other local maker checks,
including knowledge, publication, evaluation, additional Workday validations
and manual runtime checks, are not implied by a successful hosted suite.

### B4 - Use the host's configured MCP

Open `solutions/ess-maker-skills` in VS Code. The workspace
[.mcp.json](../../../.mcp.json) registers `FlightCheckService` at the commercial
production endpoint. Use **MCP: List Servers** to check the registration and
start or authenticate the server if prompted. No Python bridge or second
registration in `.vscode/mcp.json` is needed.

The agent's Dev realm, its Power Platform ring, a missing tool or a failed
call never selects a development server. Only an explicit
[developer setup](../../../README.md#developer-integration-tools) may use a
developer-supplied endpoint in a private checkout. Never
rewrite the registration during an assessment or fall back to another host.

Sign in through VS Code with the selected maker account and delegated
`EmployeeSelfService.Configuration.Read`. The separate ESS ADK app identity
and ReadWrite alone are not admitted. Keep the selected Power Platform ring;
live reads currently require `prod`, not an inferred change of target.
If tools are missing, distinguish server registration or sign-in from a
disabled endpoint. If a check is absent from a successful catalog, report
its ID and the returned version. If a call fails, retain its safe status and
request/correlation ID when available. Never switch to the local runner.

## Check-specific contracts

### C1 - Content shape and schema parity

`FlightCheckDependencyClient.ReadComponentsAsync` validates each nonempty string
`$kind`, selected-bot identity and schema before counting components.
`AuthoredComponentsCheck` compares content with the fresh agent schema where
available and with a declared `expectedSchema`. The catalog bounds that input to
1-256 ASCII letters, digits or underscores, starting with a letter or underscore.
Keep the comparison server-side and case-insensitive; do not return live schema
or raw component payloads.

When a caller requires its saved schema, send that declared expectation. Agreement
between two live reads alone is not proof of the saved expectation. Pass means
the accepted assertion was verified; an established mismatch fails and missing
or malformed evidence stays Not verified. Keep Core/SDK inputs, catalog schemas
and the receiving service validation aligned; never infer proof from the clone.

**Verification cases:** both live reads agree with each other but disagree with
the clone; missing/blank/non-string `$kind`; missing schema evidence in the backend
read. A known schema mismatch must not pass; missing or malformed evidence stays
Not verified without disclosing the underlying values.

### C2 - Workday history selection and verdict

Catalog v5, `WD-RUN-001` version `2`, uses the local DA
any-recent-scoreable-success rule by default. Omit its input to discover
active invocations. The service checks up to 16 distinct flows against
`shared_workdaysoap` and skips verified non-Workday flows. A complete inventory
with none applicable is Not applicable. Incomplete or oversized discovery,
missing binding evidence or a partial history window stays Not verified.

For an explicit subset, `flowIds` uses that aggregate rule. Each selected flow
must be attached and verified as Workday before any history is read. For a
single-flow **latest-run** diagnostic use `flowId` instead. Never send both.
A success followed by a failure can pass the aggregate and fail the latest-run
diagnostic. A pending latest run in the latter must not fall back to an older
success. In either mode the 60-minute window is clipped by the original
`notBefore` on a recheck.

Keep hosted definition verification (C5) and completeness checks. Never
count an unnamed child response as an agent-facing success. Because the
service validates the binding and response contract independently of local
admin and Dataverse reads, matching IDs do not imply full equivalence.

### C3 - The employee transaction stays outside FlightCheck

An initial maker test uses the selected agent's Copilot Studio Test pane.
For the other-user handoff, the maker asks the intended employee to use the
deployed ESS HR agent. In either case the person running the test uses their
own Workday connection and an approved read-only question. The answer stays
private. FlightCheck neither invokes that transaction nor impersonates the employee.
The host records only the returned manual action's nonsensitive fields and waits
for completion or an explicit retry. A declined or unfinished action does not
authorize a history continuation. `flowInProgress` means wait and recheck the
same run, not start another transaction. Keep connection-settings verification
and the employee-test action separate, as [hosted.md](hosted.md) specifies.

### C4 - Declared realm and authoring requirements

`AgentAccessCheck` evaluates optional `expectedRealm` (`dev`, `test`, `prod`)
and `authoringMode` (`devEnrolled`, `devOrUnenrolled`) against fresh native-agent
evidence. The service ring `prod` does not mean the agent's realm is Prod.
Use the retained caller's requirements; do not impose Dev eligibility on every
diagnostic or equate read access with authoring eligibility. Missing/unknown
evidence stays unverified and established mismatches fail. Return bounded
findings, never the underlying realm or ALM payload.

### C5 - A Workday connector does not establish response-branch semantics

`ReadWorkdayFlowBindingAsync` establishes connector identity, not response
classifier applicability. The acquisition boundary must separately verify that
the selected flow definitions for the scored window implement the reviewed
response semantics. Unknown branches remain Not verified, not Fail or Pass;
top-level Succeeded alone is insufficient. Definite terminal run failures remain
failures. A failed classifier read retains its dependency status instead of
blaming an unverified flow definition. Return fixed reasons, not action names or
payloads. Mock classifier evidence is explicitly simulated, not live verification.

### C6 - Planning preserves classified dependency failures

`FlightCheckService.PlanAsync` maps access denial/not-found to nondisclosing 403,
unavailability/dependency cancellation to 503, timeout to 504, and invalid or
identity-mismatched responses to 502. Malformed input returns the bounded 400
contract before dependency reads. Caller cancellation remains cancellation.
Preserve these categories through MCP instead of describing every error as a
permission problem. Do not expose downstream bodies or identifiers and do not
switch an already hosted assessment to local after failure.

### C7 - Maker-visible access is not a role or entitlement assertion

Catalog v5 checks access to the selected resources; it does not select the legacy
Environment Maker or licensing handlers. Role labels, retained adapter fixtures
and catalog presence are not proof of authorization or employee rights. Preserve
any additional legacy caller requirements as unverified, not implicit passes.

### C8 - Per-call coverage and accumulated assessment are separate

Catalog v5 publishes `assessmentPolicy.version: "1"`; every response declares
`coverage.scope: "currentCall"`. The service is stateless and keeps manual rows
Not verified. A history continuation therefore lists earlier maker checks as
unassessed for that call, not necessarily absent from the host assessment.

The host retains the original target/account, selector, catalog/check versions,
applicable inputs (including flow), handoff and original observation timestamps.
Replace rerun findings even when they fail or become unverified. Keep unrechecked
findings with their original freshness, but invalidate older findings and manual
observations throughout the transitive dependent closure of any prerequisite
that no longer passes. Never refresh old timestamps to make evidence look current.

Apply `requiredForReadiness`, `failureBlocksReadiness` and each manual completion
policy. The connection-settings action satisfies its manual prerequisite only
with the declared required value/outcome and valid dependencies. Employee-test
confirmation does not satisfy an API prerequisite. API prerequisites require
fresh nonsimulated service evidence. Blocking failures mean Not ready;
missing, unverified, invalidated or simulated prerequisites mean Coverage gap;
completed prerequisites reach at most Runtime test required. Full Workday
coverage remains false.

For example, the combined scenario can return seventeen checks and two manual
actions. Its history recheck returns three checks. Keep the other fourteen
findings and the connection-settings observation in the report, replacing only
the three rerun findings and applying prerequisite invalidation. Do not present
the three-check response as the complete maker assessment.

Keep raw service states, current-call coverage and composed readiness separately
visible. Send neither manual answers nor earlier findings to the service and add
no service store. Unsupported/missing policy means pending assessment requirements,
not an invented readiness verdict. The service's contract tests do not establish
that a particular host has correctly rendered or retained this composition.

### C9 - Passive history is supporting evidence, not employee attribution

`WD-RUN-001` has `requiredForReadiness: false` and
`failureBlocksReadiness: false`. Its pending or failed result remains visible,
but it cannot clear other failures or make an employee record a maker prerequisite.
A fresh success does not prove which employee ran the flow or verify their
returned data. The manual workflow needs no new employee-identity attribution.
Automatic selected-DA execution is absent from v5; its endpoint/audience/scope
contract is a separate unresolved dependency, not permission to substitute a
generic chat API or administrative reads.

## Automatic admission

Only reviewed equivalents belong under `checks` in hosted-equivalence.json;
`blockedChecks` documents exclusions from legacy replacement, not a prohibition
on explicit hosted diagnostics. `hostedOnly` means no reviewed legacy equivalent;
C2 records history selection and evidence limits. Before adding an equivalent,
verify the complete assertion/dependency closure, target constraints and caller
result contract. Exercise malformed components,
schema/realm mismatch, mixed/multiple-flow history, missing coverage and
hosted failures. An intentional assertion change needs a distinct identity
or a version change plus a new equivalence review.

Source locations in WeveNova are relative to `sources\dev\WeveNova`:
`core\compute\FlightCheck\` contains the named handlers, catalog, planner,
findings and service; `core\core\FlightCheck\` contains the observation/input/result
models; `services\app\FlightCheck\FlightCheckDependencyClient.cs` owns the projections.
ADK comparisons are under `solutions\ess-maker-skills\scripts\`:
`flightcheck\maker_diagnostics.py`, `flightcheck\checks\da_validation.py`,
`flightcheck\checks\native_agent.py`, `flightcheck\checks\workday.py` and
`setup_existing_da.py`. The current service/host composition contract is documented in WeveNova's
`docs\Design\flightcheck-assessment.md`. The PM employee-test requirement is
`ideas-exp\specs\ess\flightcheck\spec.md` FR-67/68. Source and the discovered
catalog establish implemented behavior; design intent alone does not.
