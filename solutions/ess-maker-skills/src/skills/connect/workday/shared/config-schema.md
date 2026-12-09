<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Workday connect state contract

The only writable lifecycle state is:

```text
.local/connect/workday-da/config.json
```

`scripts/workday_connect_store.py` owns locking, migration backup and
invocation, validation, atomic writes, and durable phase transitions.
`scripts/workday_connect_migrations.py` owns pure state-schema transformations;
it never reads or writes the state file.
`scripts/workday_connect_state_policy.py` owns shared pure reset, invalidation,
and tenant-foundation comparisons used by persistence and migration. Skills
must use `scripts/workday_connect.py`; they must not edit this file directly
or create a Markdown state mirror.

## Schema version 13

```json
{
  "schemaVersion": 13,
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

- `scope` contains exact native agent, Power Platform environment ID and API host, architecture,
  Entra tenant, and Workday tenant targeting.
- `activeTargetRealm` selects the DEV, TEST, or PROD lifecycle projected into
  the top-level `scope`, `operators`, `lifecycle`, `phases`, and `status`
  fields used by controller operations.
- `targets` stores independent DEV, TEST, and PROD identity, deployment
  status, environment, operator, lifecycle, phase, and evidence snapshots.
  TEST and PROD remain `null` until controller-owned AgentBuilder discovery
  proves the promoted sibling, ALM family, supported schema, deployed commit,
  tenant, and exact native Power Platform environment identity.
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
  Native binding and topic verification revalidate the exact active promoted
  target. Promoted topics remain read-only.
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

Preflight is mandatory and verifies native identity/access, Python, Object
Model, workspace, and read-only connection API access.
`connector-binding-confirmed` records the selected Workday connection and
end-user authentication.

Each phase stores status, completed action keys, optional approval metadata,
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
not independent service verification. Accepted answer-sheet names are
`Worksheet - Detailed` and `Worksheet`; a workbook containing both is rejected
as ambiguous.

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
- Development topic mutations require a fresh exact-scope dry-run and explicit
  approval through the corresponding guarded action. Topic activation approval
  does not authorize content wiring. Reread the live target after each update.
- Test and Production inherit promoted topic content and state. Revalidate the
  exact realm, environment, tenant, agent, ALM family, and deployed commit before
  read-only verification; never repair promoted content with a local push.
- A relevant scope, identifier, endpoint, or operator change invalidates the
  owning deployment phase and downstream state, evidence, blockers, and
  approvals. It does not delete a previously captured tenant foundation.
- After a deployment reset, the exact Entra application must be reread.
  Successful Entra sign-off always requires fresh Workday administrator
  confirmation and a completed workbook, even when it matches
  `tenantFoundation`. Existing healthy settings need confirmation, not changes.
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
  native binding checks, as well as readiness profiles. When absent, the native
  client's default is retained. The transport setting is read without changing
  foundation identity, saved lifecycle state, or selected Runtime targets.
- The provider status becomes `ready` only when all six phases are complete.

Before upgrading saved state, the store creates a `config.pre-v13.json`
backup. Connections, Runtime, and Maker validation reopen for each saved
target. Applicable administrator evidence and unrelated maker blockers are
preserved. Readiness requires fresh native connection, topic wiring, binding,
and maker-scenario verification for each target.
