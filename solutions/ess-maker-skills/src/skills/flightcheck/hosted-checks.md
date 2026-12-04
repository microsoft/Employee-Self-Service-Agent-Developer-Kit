<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Hosted checks: compatibility and corrections

This inventories the 17 P0 catalog entries, including the selected-flow history
contract in WeveNova catalog `v2`. It does not establish deployment availability.
Use the service catalog at invocation time and
[hosted-equivalence.json](hosted-equivalence.json) for automatic admission.
Matching IDs or scenario names do not establish equivalent validation.

**Mock-backed development, incremental coverage and host-local MCP configuration
are supported P0 conditions, not defects.** Hosted diagnostics can run through
the configured tools. Automatic replacement of legacy assessments still needs
assertion and caller-contract equivalence; that admission list remains empty.
Once hosted is selected, neither failed nor simulated findings trigger a local
fallback.

**Open backend corrections:** C1, C5, C6, C7 and C9. **Caller-contract extension:**
C4. **Assessment-contract gap:** C8. C2's input/provider/identity
correction is implemented in the local backend; C3 is defined in the skill.
The requirements below do not establish support in the deployed API.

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

**CORRECT** identifies a remaining validation mismatch. **CONTRACT** identifies
caller evidence that the skill must preserve. **HOSTED ONLY**, **MANUAL** and
**DEFERRED** are intentional scope/modes, not implementation defects.

| Hosted check | Mode | Flag | Correction or required handling |
| --- | --- | --- | --- |
| `DA-AGENT-001` | `api` | **CONTRACT B2/C4** | Exact-agent access does not prove the caller's realm or authoring/ALM requirements. Evaluate declared expectations server-side and return their bounded verdict, not raw agent metadata. |
| `DA-CONTENT-001` | `api` | **CORRECT C1; CONTRACT B2** | Reject missing/empty component `$kind` and verify a declared saved-schema expectation server-side. Return the assertion outcome, not the live schema or component payload. |
| `PRE-MAKER-LICENSE-001` | `api` | **HOSTED ONLY** | Maker entitlement is a distinct assertion from tenant licensing (`PRE-002`). An unsettled observation or manual answer is not an API pass. |
| `PRE-ENVIRONMENT-MAKER-001` | `api` | **CORRECT C7; HOSTED ONLY** | The adapter identifies the role by its name alone. Establish canonical Environment Maker role identity; a writable label does not prove membership in the intended built-in role. |
| `PRE-001` | `adminDeferred` | **DEFERRED - intentional** | Tenant Microsoft 365 Copilot licensing/usage remains Not verified with its owner. It cannot replace a local tenant licensing check or prove individual assignment. |
| `PRE-002` | `adminDeferred` | **DEFERRED - intentional** | Tenant Copilot Studio licensing remains Not verified. Keep it separate from the maker entitlement check. |
| `PRE-004` | `adminDeferred` | **DEFERRED - intentional** | Capacity allocation/headroom is not evaluated. Do not count a catalog entry as capacity evidence. |
| `PRE-008` | `adminDeferred` | **DEFERRED - intentional** | Availability of a deployment-team Global Administrator is not evaluated; do not require the maker to acquire that role. |
| `PRE-009` | `adminDeferred` | **DEFERRED - intentional** | The deployment administrator's Power Platform Administrator role is not evaluated. Preserve the required owner without elevating the maker. |
| `PRE-005` | `adminDeferred` | **DEFERRED - intentional** | PayG linkage/subscription/budget is not evaluated. Sufficient prepaid capacity remains an alternative, not an additional requirement. |
| `PRE-006` | `adminDeferred` | **DEFERRED - intentional** | Purchased capacity/allocation is not evaluated. PayG remains an alternative. |
| `PRE-WORKDAY-ADMIN-001` | `manual` | **MANUAL - intentional; C8** | Confirm that an integration administrator and contact route exist, without collecting contact details. Keep the observation in the host and apply its declared completion policy to assessment readiness, not to API check state. |
| `PRE-INFOSEC-001` | `manual` | **MANUAL - intentional; C8** | Confirm approval or conditional approval with action items. Do not upload approval documents or turn the observation into an API pass. |
| `PRE-CHANGE-001` | `manual` | **MANUAL - intentional; C8** | Confirm the change request/window when the customer's process requires it. Follow the returned observation contract. |
| `PRE-CAPACITY-PLAN-001` | `manual` | **MANUAL - intentional; C8** | Confirm a capacity plan, including PayG versus prepaid. A planning attestation does not verify actual capacity. |
| `WD-FLOW-HISTORY-001` | `api` | **CORRECT C5; HOSTED ONLY; C2 contract** | Catalog `v2` requires `flowId` and verifies agent attachment plus Workday connector identity. That does not establish eligibility for the OOB response-branch classifier; unknown branches must not become failures. |
| `WD-LITMUS-001` | `api` | **CORRECT C9; HOST GATE C3; HOSTED ONLY** | Require fresh host-side employee confirmation before execution. Employee eligibility must not become a rollout prerequisite; an unrun or unmatched litmus must not create a required-check coverage gap. |

C6 affects planning for every selection. C8 also affects accumulated coverage
after a continuation, not just the four manual checks.

## Shared P0 handling

### B1 - Backend data acquisition is outside ADK's responsibility

Local WeveNova can use fixtures during development. Do not inspect its data
source or require live dependency wiring as an ADK rollout gate. Consume the
configured service contract. Preserve declared simulation and unavailable
outcomes; simulated findings exercise the workflow but do not sign off a real
deployment. This is expected development behavior, not a per-check correction.

### B2 - FlightCheck owns the caller evidence contract

Hosted target identity is `environmentId`, `agentId` and service `ring`.
The service ring is not the agent's Dev/Test/Prod deployment realm. Current
agent observations do not establish the local caller's expected realm or
editable-Dev/ALM assertions. Current content observations do not establish a
match to a caller's previously selected schema.

FlightCheck must compare the complete caller contract before selecting hosted
and again before returning completion evidence. The requirements are defined
in [backend-routing.md](backend-routing.md): exact target/account, stronger
assertions, saved expectations, freshness/provenance and caller output evidence.
Setup's maintenance reports and Connect's phase/provider/invocation evidence
remain requirements, not optional formatting. Keep this mapping in the skill;
do not add Python adapters, backend decisions in consumers, forged legacy output
or report persistence in the stateless service.

### B3 - Coverage grows incrementally

P0 intentionally omits `DA-CONN-*` and provider/phase-specific Connect checks.
Setup's complete access/connection/content batch and Connect's full phase
batches therefore remain local. The hosted `setup`, `connect` and `workday`
selectors are narrower service selections, not migration mappings for the
existing scopes/profiles. ServiceNow and local-file checks are not covered.
This is planned scope, not a defect. Do not split a batch or drop missing checks
to make it fit; supported hosted-only diagnostics can run independently.

### B4 - Use the host's configured MCP

The backend exposes native MCP at `/mcp/flightCheck`; a host-local configuration
can already supply it. Discover those tools and use the retained maker account.
Absence from ADK's default registration is not a defect or reason to add a
Python bridge. Keep transport configuration outside Setup/Connect. If the actual
configured tool is unavailable, report that host error without switching an
already selected hosted assessment to local.

## Check-specific corrections

### C1 - Content shape and schema parity

`FlightCheckDependencyClient.ReadComponentsAsync` checks that an entry has a
component object, but counts it without requiring a nonempty string `$kind`.
The local DA diagnostic in `checks/native_agent.py` rejects that malformed
component. Add equivalent validation before counting authored content.

`AuthoredComponentsCheck` compares against the freshly read agent schema only
when it exists. The local content check also compares against the saved selected
agent's schema. Preserve that assertion when required, or expose a separately
scoped diagnostic rather than silently weakening the same checkpoint.

For example, the clone can record expected schema `msdyn_esshr`, while the live
agent and its component response both use another schema. The hosted comparison
can pass because those two live responses agree. Its result includes an excerpt
such as `{"checkId":"DA-CONTENT-001","state":"pass","reasonCode":"verified"}`.
That assertion has not compared the saved expectation. The missing comparison,
not the absence of a disclosed schema value, is the gap. FlightCheck must preserve
the narrower service finding and mark the caller's schema requirement Not verified.

**Backend correction:** validate nonempty string `$kind` before counting any
component; `{ "component": {} }` is not valid authored content. Define a bounded
expected-schema input and verify it server-side. Return Pass only for a verified
match, Fail for an established mismatch, or Not verified when the comparison
cannot be made. A fixed reason code is sufficient; do not return the live schema
or raw component payload. Absence of a raw schema value is not a gap when the
versioned backend assertion proves the requested comparison.

Keep Core/SDK models, catalog input schema, planner validation and MCP schema
consistent, and version the changed assertion. The current `FlightCheckInput`
and planner accept only the history `flowId` input. Do not send an undeclared
`expectedSchema` field, infer the comparison from the clone, or label an existing
narrow content Pass as proof of the stronger assertion.

**Verification cases:** both live reads agree with each other but disagree with
the clone; missing/blank/non-string `$kind`; missing schema evidence in the backend
read. A known schema mismatch must not pass; missing or malformed evidence stays
Not verified without disclosing the underlying values.

### C2 - Selected-flow history has a distinct hosted contract

This correction belongs in WeveNova because every API/MCP caller needs the same
input and provider validation. Catalog `v2` uses `WD-FLOW-HISTORY-001` instead of
reusing the local `WD-RUN-001` ID:

- **Provider binding:** after verifying agent attachment, read the selected
  flow's metadata and require the Workday connector identity
  `shared_workdaysoap`. Missing, denied or malformed metadata and a non-Workday
  flow remain Not verified; do not read their history or ask to repeat a test.
- **Selection and verdict:** retain the P0 latest-completed agent-facing
  response verdict for one selected flow over 60 minutes. Local `WD-RUN-001`
  keeps its discovered-flow-set/any-recent-scoreable-success verdict. An earlier
  success followed by a failure can pass the local aggregate and fail this
  hosted diagnostic; the distinct IDs prevent an accidental replacement.
- **Required input:** publish `required: ["flowId"]` in `apiInputSchema`.
  A missing selection remains `flowSelectionRequired`, not a request to start
  another test. ADK collects only the declared flow selection.

Keep agent-facing response-branch validation. Top-level `Succeeded` alone,
history access denial, incomplete history and an employee-path transaction
must not be conflated.

### C3 - Employee confirmation is a host gate

The service treats an explicit checks selector containing `WD-LITMUS-001` as
authorization to attempt execution. The FlightCheck host must gate that call
on fresh confirmation and keep the answer out of `checkInputs`.
[hosted.md](hosted.md) specifies this for first runs, retries and effective
continuation selectors, with no default answer and no run after refusal.
An immediately preceding manual-action confirmation can authorize that one run,
not a later transaction. This gate lives in the skill; the API does not enforce
it or accept employee identity/manual submissions as proof.

### C4 - Exact-agent access loses realm and authoring evidence

**Type:** caller-contract extension, not a defect in the narrow access assertion.
`ReadAgentAsync` projects only agent ID and optional schema; `AgentAccessCheck`
passes on matching identity. ADK's `checks/native_agent.py` also checks an
expected realm and, where required, the direct authoring/ALM identity.

**Example:** Setup requires a Dev authoring agent. A readable selected Prod
agent still produces an access Pass without verifying that requirement.
The service ring `prod` does not mean the agent's realm is Prod.

**Backend correction:** evaluate optional declared realm/authoring expectations
in the check and return bounded match/mismatch/unverifiable findings. Do not
return the underlying realm/ALM payload or equate read access with authoring
eligibility. Apply a Dev requirement only when the caller requires it, not to
all Test/Prod diagnostics. Preserve unknown states and cover realm mismatch,
unknown enrollment and valid caller-allowed unenrolled authoring.

### C5 - A Workday connector does not establish response-branch semantics

**Type:** incorrect finding for a flow outside the reviewed classifier contract.
`ReadFlowHistoryAsync` treats a `Succeeded` run with any non-null response name
other than `Respond_to_Copilot_with_Success` as failed. The local Workday scorer
documents that assumption for the reviewed ESS shared flow, which has one
success branch. `ReadWorkdayFlowBindingAsync` establishes only connector identity,
not that shared flow's definition/version.

**Example:** an agent-bound custom Workday flow succeeds through
`Return_Workday_Result`. The backend reports `recentFlowFailure` even though
it has no evidence that this response action denotes failure.

**Backend correction:** use reviewed success/failure branch semantics and verify
the classifier's applicability. Unknown response branches stay Not verified,
not Fail or Pass. Return a fixed classification reason, not the observed action
name or run payload. Keep definite terminal run failures as failures. Cover known
OOB success/failure branches and an unrecognized branch on a custom Workday flow.

### C6 - Planning loses classified dependency failures

**Type:** service error-contract correction.
`FlightCheckService.PlanAsync` turns every unsuccessful target observation, null
value or identity mismatch into `DeclinedOperationErrorCode.Forbidden`.
`FlightCheckFindings.Unavailable` already distinguishes these outcomes for runs.

**Example:** a target read returns `TimedOut` or `Unavailable`; the preview looks
like a permission problem rather than an unavailable dependency. The skill
cannot select the right sign-in/access versus service-retry guidance.

**Backend correction:** preserve bounded error categories for access denial,
unavailability, timeout and invalid responses, with approved non-disclosing
resource handling. Do not expose downstream bodies or identifiers. Cover each
classified outcome through REST/MCP, not only the successful plan path. This
does not authorize local fallback after a hosted failure.

### C7 - A writable role name is not canonical role identity

**Type:** insufficient evidence for the explicit Environment Maker assertion.
`ReadEnvironmentMakerRoleAsync` compares only `value[].name` to
`Environment Maker`; it does not establish the role's canonical identity.
The [Dataverse Role reference](https://learn.microsoft.com/en-us/power-apps/developer/data-platform/reference/entities/role#name)
defines `roleid` as the primary identity and lists `Name` as writable.

**Example:** a response row named `Environment Maker` with a different role
identity still passes the matcher; the identity is never read. The projection
does not distinguish that row from canonical membership evidence.

**Backend correction:** establish the intended built-in role through authoritative
role/template identity, or an equivalent canonical role-kind observation, before
returning a bounded membership verdict. Keep role IDs, inventories and acquisition
inside WeveNova; do not make ADK query roles. Distinguish confirmed nonmembership
from missing identity evidence, which stays Not verified. Cover a matching name
with a different identity and a verified identity with a different label.

### C8 - Per-response coverage cannot represent the composed assessment

**Type:** service/FlightCheck assessment-contract gap, not a missing-catalog bug.
`FlightCheckCatalogProvider.Manual` marks the four manual prerequisites required;
`FlightCheckService` always returns their rows as Not verified. `Coverage` evaluates
only the current response. A continuation therefore also lists earlier completed
checks absent from its response as unassessed. The service receives neither the
host's manual observations nor earlier findings, by design.

**Example:** both maker API prerequisites pass, the four manual observations are
completed, and the employee litmus passes on continuation. The response still
reports Coverage gap. Merely leading with that response's readiness cannot show
completion of the current P0 assessment. This is separate from the intentional
absence of full Workday coverage, which still forbids Ready.

**Contract correction:** distinguish per-call API coverage from in-session
assessment readiness. The catalog identifies required prerequisites and which
manual completion policies satisfy a manual requirement. API assertions still
need fresh service evidence; an attestation does not turn them into API Pass.
FlightCheck composes current, version/target/account-bound findings and eligible
manual observations under that policy, preserving raw service states and coverage.
An earlier check absent from a continuation is not automatically an assessment
gap, but an absent, invalidated or unverified requirement still is. A failed
prerequisite invalidates older dependent findings.

Keep manual answers/previous findings out of API requests and add no service
store. Verify completed P0 prerequisites, unfinished manual work, a real API
failure and invalidating continuations. Until the returned contract supports
that composition, show the per-call coverage and pending assessment requirements
separately; do not invent a successful assessment.

### C9 - Employee eligibility is not a rollout prerequisite

**Type:** catalog/readiness correction, separate from the C3 execution gate.
The catalog sets `RequiredForReadiness = true` for `WD-LITMUS-001`, and `Coverage`
requires that check to pass or be Not applicable. An unrun or unmatched litmus
therefore contributes a required-check gap. Both the design's P0 behavior and
PM FR-68 say that missing or ambiguous employee matches stay Not verified without
changing system state, and a maker who does not confirm must not run the test.

**Example:** once prerequisite evidence is complete, a non-employee maker can
be ready to roll out (`Runtime test required`). The catalog still requires
their employee litmus to pass, making employee eligibility an unintended gate.
This remains a problem even after the manual/continuation composition in C8.

**Backend correction:** model the litmus as employee-path evidence rather than
a required rollout prerequisite. Missing confirmation or no unique employee
match must not introduce a prerequisite gap; an actual transaction failure
still means Not ready. A pass cannot clear other failures/gaps or grant Ready
before full coverage. Return only the bounded match/outcome reason and stage,
never employee identity or transaction data. Cover no confirmation, zero/multiple
matches, a failed transaction and a pass with an unrelated missing prerequisite.

## Automatic admission

Only reviewed equivalents belong under `checks` in hosted-equivalence.json;
`blockedChecks` documents exclusions from legacy replacement, not a prohibition
on explicit hosted diagnostics. `hostedOnly` means no reviewed legacy equivalent;
C2 denotes intentionally different history semantics. Before adding an equivalent,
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
`flightcheck\checks\native_agent.py`, `flightcheck\checks\workday.py`, and
`setup_existing_da.py`. The P0 design's manual/continuation contract is in
`ideas-exp\specs\ess\flightcheck\plan.md` (Run response, Skill and host integration);
the PM readiness contract is `spec.md` FR-41, FR-43 and FR-68.
