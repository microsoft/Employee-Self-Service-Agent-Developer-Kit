<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# FlightCheck backend routing

This is the ADK adapter for the shared FlightCheck entry point. It owns rollout,
target handoff, compatibility and local execution. The portable hosted workflow
is [hosted.md](hosted.md). Do not delegate backend decisions to consuming skills
or start a second agent merely to invoke FlightCheck.

## 1. Accept one assessment request

Retain the caller's complete request before looking at hosted availability:

| Input | Contract |
| --- | --- |
| `target` | The already selected environment, agent, ring and account context. Preserve agent slug, provider/profile and target-specific inputs when supplied. |
| `selection` | All checkpoints for this assessment, or the existing scope/profile. A Setup readiness batch and a Connect phase's checkpoint batch are each one assessment. |
| `resultContract` | `diagnostic` for inline findings; `setup-maintenance` for Setup's existing reports; `connect-checkpoint` for a lifecycle's existing report/compact-output contract. |
| `localExecution` | Existing checkpoint arguments, output destinations, invocation IDs and provider-owned argv, if the caller requires them. These are execution recipes, not permission to run before selection. |

### Caller evidence requirements

FlightCheck owns compatibility with the **complete caller evidence contract**,
not just its check IDs or output format. Derive these requirements from the
caller's existing contract and retained target; do not require Setup or Connect
to implement another adapter or add another Python script.

| Requirement | Preserve and verify |
| --- | --- |
| Identity | Exact environment, agent, account and service ring; the caller's deployment realm and editable-Dev/ALM requirements when applicable. Service ring is not deployment realm. |
| Assertions | Every selected assertion, provider/profile, dependency and requested diagnostic window; an ID or scenario name is not proof of matching semantics. |
| Expected facts | Saved schema and other selected-agent expectations from the existing local clone/context. Reuse that context without cloning again or changing the selected deployment. |
| Freshness and provenance | Current invocation, timestamps, check/catalog versions, API versus manual observations, and any declared simulation. Old files and manual answers cannot become fresh API evidence. |
| Completion evidence | Setup's target-bound maintenance reports; Connect's phase/provider identity and invocation-bound compact evidence where required; the caller's existing status and approval rules. |

For each requirement, identify the versioned backend assertion that proves it.
Prefer server-side comparison of declared, bounded expectations over returning
observed schema, role or ALM data. A generic `pass` proves only that check's
declared assertion and accepted conditions. The local clone supplies expectations,
not observed evidence or a payload to upload. A proved server-side comparison
needs no raw value in the response. An unsupported or unverified requirement
remains **Not verified**; never infer it from the clone or add undeclared inputs.
See C1 in [hosted-checks.md](hosted-checks.md) for the schema/content example.

Apply this comparison before backend selection and again to the fresh results
before returning completion evidence. In `auto`, a known contract gap selects
the complete local assessment. In hosted-only mode, preserve the gap without
fabricating legacy reports or relaxing the caller's requirements. FlightCheck
returns that disposition; consuming skills keep their existing completion rules.

Do not replace required checkpoints with a similarly named hosted scenario.
Do not split a batch into individually routed checkpoints. A scope, wildcard or
profile means its complete existing coverage, not the subset present in the
hosted catalog. Do not infer an empty selection from missing information.

Distinguish a **maker diagnostic** from a **legacy assessment** before routing.
A direct request for all maker checks, a service scenario such as "run FlightCheck
for setup", a suite, or specific maker check IDs asks for an inline diagnostic.
It does not ask Setup to run or certify its maintenance batch. A directed
request for a local scope/profile, a legacy report or a caller requiring
maintenance files or compact evidence retains its entire legacy contract.
An unqualified `/flightcheck` keeps the existing scope picker. Do not narrow
the full assessment to the hosted maker suite.
If the distinction changes the requested assertion and is unclear, clarify it
before executing. Never infer a legacy workflow just from a shared check ID.

## 2. Read the central rollout policy

Read only `flightcheck.mode` in ADK's `.local/config.json`, alongside the target
context already needed for this invocation. The optional setting is:

```json
{"flightcheck": {"mode": "auto"}}
```

| Mode | Direct maker diagnostic | Legacy assessment with a contract gap |
| --- | --- | --- |
| Absent | `hosted` | `local` |
| `local` | `local` | `local` |
| `auto` | `hosted` | `local` |
| `hosted` | `hosted` | `blocked` |

An absent setting means `auto`. A direct maker diagnostic such as
`/flightcheck DA-AUTH-001` uses the workspace's `FlightCheckService`.
`local` uses the Python runner, not a local WeveNova server.
`hosted` uses the service catalog and authenticated host tools. `blocked`
leaves the request unverified without executing either backend. A legacy
assessment in `auto` can use hosted only when the complete coverage and
output contract are equivalent, as defined below.

A malformed setting or unreadable/invalid configuration is an error, not a
default. Do not write this setting during ordinary Setup or Connect. A direct
request explicitly saying **hosted FlightCheck**, `/flightcheck hosted` or
requesting the hosted `maker-only` suite
selects hosted-only for that assessment without changing the saved policy.
An explicit direct local request similarly selects local. Consuming skills
must not pass a mode, inspect this setting, or select a service version.

For a host other than ADK, inject the policy and selected target through host
context. The shared hosted workflow requires neither a workspace nor Python.

## 3. Resolve compatibility before executing

1. For `local`, keep the existing local scope picker and prerequisites. Never
   substitute local `full` for a service-only suite.
2. For a maker diagnostic in `auto` or `hosted`, go straight to step 3.
   WeveNova owns membership, dependencies, inputs and modes. Use the exact
   published checkpoint IDs; do not filter by local roles, profiles or the
   legacy equivalence list. For a **legacy assessment in auto** only, consult
   [hosted-equivalence.json](hosted-equivalence.json).
   Only its `checks` entries admit equivalents; `blockedChecks` never does.
   It is an admission list, not the service catalog. A missing equivalence,
   unsupported result contract, legacy-only option, scope, profile, wildcard,
   stronger target assertion, or non-DA target selects local for the **entire**
   request before any checks or hosted target validation.
   Local-file inspection and mutating runtime probes remain local-only.
   A hosted-only caller requiring an unimplemented result contract is blocked,
   not rerouted; return without executing checks.
3. For a hosted candidate, validate one exact DA target as described below.
   In ADK use only the [workspace FlightCheckService](../../../.mcp.json).
   Discover its tools and call `flightcheck_catalog`. Keep that server for
   planning, execution and rechecks. Never select a different server by a
   matching tool name. Use the actual tool schema; do not invent a service
   address, attach credentials, or start a Python bridge. Native MCP is
   implemented in the backend; an approved host REST adapter may expose the
   same operations. Missing tools, sign-in errors, catalog failures, and invalid
   catalog responses are errors, not evidence of a coverage gap.
4. For legacy replacement in `auto`, for each check and dependency compare the returned
   `checkVersion`, `mode`, `assertion` and `dependsOn` with the admission list.
   All must match. A missing check, changed definition or `adminDeferred`
   replacement is a known coverage gap: select local for the entire request.
   For maker diagnostics and hosted-only requests, validate the complete selection
   against the service catalog without requiring legacy equivalents. Missing
   checks remain unverified; never silently drop one or switch to Python;
   do not reinterpret an existing local scope as a narrower hosted scenario.
   For a hosted `WD-RUN-001` diagnostic, use the catalog's aggregate by default.
   Do not narrow it to a single flow unless the caller requests that diagnostic.
   The service verifies response definitions and bounds discovery; the aggregate
   is not automatic admission for a legacy run. The removed
   `WD-FLOW-HISTORY-001` and `WD-LITMUS-001` are not aliases.
5. Pin the chosen backend, full original selection, target, account and, for
   hosted, catalog version in the current assessment. Only then execute.
   A plan must agree with the admitted selection and dependency closure.

Backend data acquisition, including development fixtures, is a WeveNova
concern. Use the configured host tools without inspecting backend mock
settings. Preserve any simulation declared
by the response, but do not reject hosted diagnostics merely because they are
simulated. Missing configured tools remain an explicit host error.

The empty admission list applies only to **legacy replacement**, not to
[hosted maker checks](hosted-checks.md). In `auto`, Setup's
maintenance reports and Connect's provider/phase evidence are not interchangeable
with the hosted response. Their adapters are not admitted in this rollout.

Adding an equivalent requires verifying both the assertion and the caller's
result contract against the backend, then extending this one admission list.
No consuming skill needs another backend/version branch. New hosted-only
checks can be selected from the service catalog without a legacy equivalent;
they cannot silently replace an existing caller's checks.

Only when `auto` selects local for a legacy coverage gap, retain the reason and say once:
**The hosted service does not yet cover all of these validations. I'll run the
existing checks for this assessment.** Do not present this as an API failure.

After selecting hosted, authentication/authorization failure, timeout, malformed
data, partial execution or a failed check **never** triggers local execution.
A retry remains hosted. Changing backend requires a separately requested new
assessment; do not combine its findings with the earlier assessment.

## 4. Bind the target once

Prefer the caller's already resolved target; do not reread a default agent over
it. For a direct ADK request, resolve `.local/config.json`'s `activeAgent` to
exactly one matching `agents[].slug`, not the first record or a stale `agent`
copy. Use that record's `botId`, the selected `environmentId` and explicit
`ring`. When canonical setup context is needed, match `agent.workspace_slug`
and use canonical `environment.id` and `environment.ring`; conflicting
identities are an error. Preserve the caller-selected Test/Prod target.

Hosted requires nonzero environment/agent GUIDs and `prod`, `preprod` or `test`.
The environment ID is the Power Platform ID, not Dataverse OrganizationId, and
the agent ID is botId, not titleId. Do not strip prefixes, infer a ring, change
targets or borrow another account. Missing context requires only the missing
selection/sign-in, not completed connection readiness or workspace setup.
The host must use the retained maker account for authentication. Never send
the account, tenant identity, tokens or `--preferred-username` in the API body.
If the host cannot bind that account, stop for sign-in instead of switching it.

For local execution, preserve the existing target validation and supported
legacy identifiers. Apply the existing local entry contract only to a direct
local invocation, not to a caller already inside Setup or Connect.

## 5. Execute and return to the caller

**Local, delegated:** execute the caller's unchanged recipes in order, under
the single pinned local decision. Preserve every account/target flag, output
path, compact invocation marker and provider-generated argv. Do not add a
scope picker, run a full suite, open another report, or change telemetry.
Return each fresh output to the caller's existing validator/progress handling
before the next recipe, including nonzero exits. Do not manufacture a missing
result or substitute an old file. Continue independent checks only while their prerequisites remain
available. The caller retains its current maintenance, completion and mutation
rules; FlightCheck does not write canonical setup or lifecycle state.

**Local, direct:** continue at **Start** in SKILL.md with the existing local
scope/target/consent/result behavior. A direct explicit checkpoint uses the
existing CLI's `--checkpoint`, selected target and requested output options;
do not silently run a broader scope. Existing WD-RUN-001 behavior is unchanged.

**Hosted:** follow hosted.md. Return its inline assessment, including exact
service findings, pending work and coverage. Never pass it to
`setup_existing_da.py maintain-flightcheck`, relabel it as a legacy report,
forge compact invocation evidence, or write it to a legacy `results.json`.
If a hosted-only caller requires an unimplemented result contract, return a
blocked assessment before executing checks; leave its existing state unchanged.

The backend choice is assessment metadata, not a new check status. The caller
may continue only on the evidence required by its existing contract. HTTP/tool
success, a smaller selection, a manual answer or a mock result is not completion.
