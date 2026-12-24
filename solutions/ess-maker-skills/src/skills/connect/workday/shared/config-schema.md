<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Workday connect state contract

The only writable lifecycle state is:

```text
.local/connect/workday-da/config.json
```

`scripts/workday_connect_store.py` owns locking, migration backup and
invocation, validation, atomic writes, and durable phase transitions.
`scripts/workday_connect_migrations.py` owns every pure legacy and schema-v2
through schema-v10 transformation; it never reads or writes the state file.
`scripts/workday_connect_state_policy.py` owns shared pure reset, invalidation,
and tenant-foundation comparisons used by persistence and migration. Skills
must use `scripts/workday_connect.py`; they must not edit this file directly
or create a Markdown state mirror.

## Schema version 12

```json
{
  "schemaVersion": 12,
  "provider": "workday",
  "status": "in-progress",
  "activeTargetRealm": "dev",
  "targets": {
    "dev": {},
    "test": null,
    "prod": null
  },
  "scope": {},
  "identifiers": {},
  "endpoints": {},
  "operators": {},
  "tenantFoundation": null,
  "lifecycle": {
    "correlationId": "random UUID",
    "startedAt": "UTC timestamp",
    "retryCount": 0,
    "resumeCount": 0,
    "phaseDurationsMs": {},
    "activePhaseStartedAt": {},
    "eventMarkers": [],
    "journal": []
  },
  "phases": {},
  "migration": null,
  "updatedAt": "UTC timestamp"
}
```

- `scope` contains exact agent, Dataverse environment, architecture, package,
  Entra tenant, and Workday tenant targeting.
- Optional top-level `templateMode` records the Connect-owned Dev observation:
  `mode` (`hybrid`, `non-hybrid`, or `unknown`), `topicSchemas`, `realm: dev`,
  source `agentId`, `schemaName`, `environmentId`, `tenantId`, `ring`, and
  `makerUsername`. `topicSchemas` contains the exact system-topic mode markers
  observed under the selected Dev agent schema. Unknown observations contain
  `topicSchemas: null` and an
  explicit `reason`; they never clear a prerequisite by default.
  A known non-hybrid observation may also carry `reason` when saved hybrid
  progress cannot be migrated. This blocks continuation and historical Ready
  reporting while preserving the original phase evidence.
  Store no configuration response, flow bindings, connection values, or tokens.
  This metadata is outside `scope` and target snapshots. Existing hybrid
  readiness fingerprints exclude it so observing an unchanged hybrid template does not invalidate
  approved plans, completed phases, profile evidence, resume, or Ready state.
  Dev identity changes discard the observation; a saved hybrid observation
  cannot authorize a different Dev target. Test/Prod retain the Dev source
  while continuing to validate their own identity, access, and readiness.
  Existing states without an observation retain legacy lifecycle behavior;
  every Preflight performs explicit native topic-mode detection. Historical
  flow-derived records remain loadable without erasing progress, but require
  a fresh Dev topic inspection before continuing.
  Non-hybrid Preflight leaves `scope.dataverseUrl` empty and `packageFlavor`
  null, marks the package not applicable, and saves only native credential
  provenance. Administrator procedures remain unchanged. Non-hybrid Connections
  records `verify-package` with `outcome: not-applicable` and `required: false`,
  never package installation or a package-readiness profile. The shared
  connection discovery records only the live Workday connection and its
  maker-confirmed target. Dataverse, PAC, flow tooling and shared package
  reference bindings are not required. Non-hybrid Runtime uses the same
  preview/approval commands, rechecks the selected Workday connection, and
  returns `requiresAgentConfiguration` before the shared native topic actions.
  Flow activation, delegated authorization, flow attachment, and the shared
  `agent-parameter-sharing-verified` action are recorded
  as not applicable, never as passed. Agent binding confirmation names the
  exact saved `connectionId` instead of package `flowNames`, with no
  `parameterSharingOutcome` field or parameter-sharing confirmation. The
  shared action IDs and lifecycle pipeline remain unchanged. Runtime completes
  only after native topic/wiring readback and the native post-agent-wiring
  profile. Maker validation reuses the same Test pane evidence, failure/retry
  handling, and completion command. Native final readiness freshly verifies
  the selected Workday connection and applicable native/administrator checks;
  it does not synthesize package, Dataverse, or flow profile successes.
  Non-hybrid readiness fingerprints include the Dev mode, saved Dev scope,
  and active target deployment identity to reject stale evidence.
- `activeTargetRealm` selects the DEV, TEST, or PROD lifecycle projected into
  the top-level `scope`, `operators`, `lifecycle`, `phases`, and `status`
  fields for backward-compatible controller operations.
- `targets` stores independent DEV, TEST, and PROD identity, deployment
  status, environment, operator, lifecycle, phase, and evidence snapshots.
  TEST and PROD remain `null` until controller-owned AgentBuilder discovery
  proves the promoted sibling, ALM family, supported schema, deployed commit,
  tenant, and exact environment. Hybrid also requires the exact environment
  ID-to-Dataverse URL mapping; non-hybrid permits an empty `environmentUrl`.
  Product validation requires a supported Dev source. The promoted schema must
  be that canonical schema or the same schema with the exact requested `_test`
  or `_prod` suffix; arbitrary prefix matches and another realm's suffix are
  rejected. Persist the actual promoted schema in target identity and scope,
  not the canonical Dev name. Sibling, family, tenant, agent and deployment
  checks remain mandatory before accepting either form.
  Discovery first searches the maker's visible environments automatically. If
  it cannot prove exactly one target, the maker selects a friendly environment
  name or URL; the maker is never asked for BotIds, flow IDs, team names, or
  copied internal identifiers. Dev and its promoted sibling may share a
  Power Platform environment; realm and ALM-family verification, not a
  different environment ID, distinguish them. Explicit environment selection
  is applied before unrelated inventory identifiers are validated. Automatic
  discovery logs and skips non-GUID inventory entries, but rejects duplicate
  candidate IDs rather than selecting an arbitrary record.
  Readiness uses `activeTargetRealm` and a temporary full target projection
  passed to FlightCheck with `--profile-config`. It validates the selected
  realm's actual agent and environment without rewriting the Development
  workspace in `.local/config.json`. The snapshot preserves the foundation's
  configured `agentBuilderApiVersion` for native agent and connection
  diagnostics; an absent override keeps the clients' existing default.
  The separate `--connect-config` option
  remains a provider-only overlay and cannot retarget the configured agent.
  Runtime apply converts the CLI workspace root to a filesystem path before
  revalidating the exact active promoted target; revalidation still precedes
  every Runtime write.
- `identifiers` contains non-secret Entra and Workday identifiers.
- `endpoints` contains validated non-secret Workday endpoints.
- `operators` contains safe account and tenant provenance.
- `tenantFoundation` contains reusable Entra and Workday administrator
  evidence scoped to one exact Entra tenant, Workday tenant, application,
  signing certificate, and endpoint set.
- `lifecycle` contains the bounded privacy-safe transition journal and its
  random current correlation ID. Each journal record retains the correlation
  ID active when that event occurred. Changing an existing target environment,
  agent identity, Entra tenant, or Workday tenant rotates the current ID while
  preserving bounded prior history. Cumulative phase durations, active segment
  starts, and once-per-lifecycle markers are retained separately so trimming
  the journal cannot change lifecycle behavior. Blocked events may retain a
  bounded `WD-E2E-NNN` remediation ID. The journal never contains free-form
  errors or customer data.
- `phases` contains exactly the six controller phases.

Each phase stores status, completed action keys, optional runtime approval,
evidence, current blocker, and updated time. The Entra and Workday
administrator phases also store:

```json
{
  "administrator": {
    "substage": "not-started",
    "partialEvidence": {},
    "invalidFields": [],
    "updatedAt": null
  }
}
```

The bounded substages are `not-started`, `administrator-engaged`,
`handoff-presented`, `awaiting-completion`, `completion-confirmed`,
`collecting-evidence`, and `evidence-validated`. Each transition advances by
at most one substage; exact replay is allowed. Only allow-listed, non-secret
fields may enter
`partialEvidence`. Invalid fields are removed from partial evidence and
reopened without discarding valid sibling values.

## Workbook corrections and completion handoff

The authoritative administrator workbooks live under
`src/skills/connect/workday/assets/` as `entra-admin-workbook.xlsx` and
`workday-admin-workbook.xlsx`. Each has one `Worksheet - Detailed` sheet with
row-by-row instructions and blank **Your tenant values** cells. Edit these
authored assets directly; do not regenerate them from the shorter controller
handoff packet. Confirmations must use the successful answers shown beside
the cells and accepted by the parsers. They remain administrator attestation,
not independent service verification. Previously issued workbooks with a
`Worksheet` sheet remain accepted; a workbook containing both answer-sheet
formats is rejected as ambiguous.

After structural and secret-material validation, worksheet parsing collects
independent answer and endpoint errors into the controller error payload's
`details.fieldErrors` list. Each entry contains a canonical worksheet `label`
and a safe correction `message`; `details.nextAction` requests correction of
those cells in the same workbook. No rejected answers are returned as
validated evidence. Encrypted or protected workbooks are rejected with
approved-readable-copy guidance, never a request for a password.

When status is `ready`, the status response and maker-validation completion
both include realm-specific `postSkillNextSteps`. These steps are a manual
promotion or deployment handoff, not authorization for Connect to promote
or publish the agent. Returning to configure a promoted realm still requires
fresh controller-owned sibling and deployment verification.

## Identifier invariant

These fields have different roles, but their strings may match. Do not derive
one from the other or reject a configuration solely because they match:

| Field                             | Meaning                                                     | Format                            |
| --------------------------------- | ----------------------------------------------------------- | --------------------------------- |
| `identifiers.workdaySamlEntityId` | Workday SAML Service Provider ID and connector resource URL | `http://www.workday.com/{tenant}` |
| `identifiers.entraAppIdUri`       | Entra exposed API Application ID URI                        | Exact administrator/Graph-observed URI; no forced prefix |

`entraChecks.applicationIdUri` records `observedValue`, `provenance`, and
`outcome` for the selected application and directory. An administrator
attestation uses `administrator-attestation` / `confirmed`; a Graph
observation uses `microsoft-graph` / `verified`. When an identifier URI list
is supplied, it must contain the observed value. Missing evidence stays
unknown and blocks Entra verification; never generate a URI or URI list.
Multiple aliases do not authorize guessing which resource the connector uses.

Legacy saved identifiers remain unchanged until confirmed. Missing URI
provenance reopens Entra confirmation and downstream completion, retaining
existing evidence for revalidation. Tenant-foundation reuse requires the
same confirmed URI evidence. An actual identifier change still invalidates
dependent state through the existing drift rules.

## Persistence rules

- Never persist passwords, client secrets, access or refresh tokens, cookies,
  certificate bodies, private keys, or employee data.
- Persist account usernames and tenant IDs only as authentication provenance.
- Controller-owned runtime mutations must carry an exact plan hash.
- Runtime plans include the active realm, environment, tenant, agent, ALM
  family, deployed commit, reviewed flows, physical connections, and
  agent-specific authorization team, exact existing authorization/team IDs,
  and business unit. Newly assigned IDs for authorization records absent at
  approval are accepted only after live ownership checks prove the same agent,
  team name, business unit, and otherwise unchanged plan. This expected creation
  progress does not require reapproval or discard verified Runtime stages.
  Explicit approval of that refreshed plan also preserves those stages.
  Removal or replacement of an existing approved ID, or any other plan drift,
  still requires a new approval. A valid exact-agent
  legacy team is reused without renaming. New names include the realm and full
  canonical BotId. Foreign or ambiguous records block before runtime writes;
  they are never adopted, deleted, renamed, or relinked.
- Runtime planning invokes the authorization script once with `-WhatIf` and
  every reviewed workflow. Runtime apply rereads the promoted AgentBuilder
  identity, invokes the script once for the realm, and accepts completion only
  after the script verifies one delegated authorization, one access team, and
  every flow share.
- A relevant scope, identifier, endpoint, or operator change invalidates the
  owning deployment phase and downstream state, evidence, blockers, and
  approvals. It does not delete a previously captured tenant foundation.
- After a deployment reset, the exact Entra application must be reread.
  Successful Entra sign-off always requires fresh Workday administrator
  confirmation and a completed workbook, even when it matches
  `tenantFoundation`. Existing healthy settings need confirmation, not changes.
- On resume, older regular-flow `stored-tenant-foundation` reuse evidence
  reopens Workday administrator and downstream phases. Entra evidence and the
  saved foundation are retained; verified promotion reuse remains valid.
- Tenant-foundation evidence is never reused across a different Entra tenant,
  Workday tenant, application, SAML Service Provider ID, signing certificate,
  or endpoint set.
- A verified Test or Production sibling in the same ALM family and Entra
  tenant starts with Preflight, Entra, and Workday administrator phases
  complete from the recorded tenant foundation. Connections, runtime wiring,
  topic-state verification, and Maker Test pane validation remain independent
  in each realm. Topic enabling and its maker confirmations are Development-only;
  Test and Production preserve promoted topic states and verify them read-only.
  Promoted topic and runtime-template verification revalidates the recorded
  sibling/deployment identity, then reads that exact target through AgentBuilder
  with verified maker/tenant read-only authentication. It uses the actual target
  schema and reviewed inventory, never Development's local component IDs or
  converted local topic bodies. Missing optional foundation `tenantId` or initial
  Dev ALM-family metadata is not a target mismatch: the recorded promoted identity
  and fresh native revalidation still require the exact tenant and family.
  Local topic enabling and wiring pushes remain Development-only. No foundation
  retargeting or copying of Dev topic-readiness evidence is permitted.
- The required `WD-REST-002` check remains in post-agent-wiring and final
  readiness. Development checks its selected local component map and YAML.
  Test and Production read the exact selected native agent's active User Context
  setup and Workday UserContextV2 topics and require the former's `OnRedirect`
  to call the latter in that promoted namespace. Development-local edits cannot
  pass or block this promoted check. Repair a confirmed defect in Development
  and promote the correction; never push Development-local content into a
  promoted realm. Native authored-content inspection is not publication or
  employee runtime proof.
- A phase is complete only after the target has been reread and matching
  evidence exists for every compact required action.
- Connection discovery uses the foundation configuration's optional
  `agentBuilderApiVersion` for prerequisites, Connections verification, and
  Runtime preview/apply, as well as readiness profiles. When absent, the native
  client's default is retained. The transport setting is read without changing
  foundation identity, saved lifecycle state, or approved Runtime targets.
- The provider status becomes `ready` only when all six phases are complete.

Schema-v2 through schema-v11, or legacy row-based state, is backed up to
`config.pre-v12.json` before one-time migration. Schema-v6 administrator
evidence is preserved as safe partial evidence, while Entra and downstream
phases reopen for the expanded directory, application-pairing, federation, and
least-privilege checks. A previously complete runtime phase is reopened when
it lacks live Workday runtime-template wiring or topic-activation evidence.
Schema-v8 package verification evidence moves from Preflight to Connections
so an existing installation is reused without repeating package installation.
Schema-v9 completed employee evidence with a valid timezone-qualified
timestamp is converted to a grandfathered `maker-smoke-test` completion
record. Schema-v11 `employee-validation` state is renamed to
`maker-validation`; retired runtime-evidence attempts are discarded and
resume at Maker validation.
Legacy Markdown task files, when present, are historical snapshots and are
never rewritten.
