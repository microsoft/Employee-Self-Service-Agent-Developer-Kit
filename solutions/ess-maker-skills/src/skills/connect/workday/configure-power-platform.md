<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Phases 4 and 5 - Connections and runtime

## Maker guidance before questions

Render the applicable numbered walkthrough as a visible chat message before
showing its confirmation or **Check again** question, even though these
walkthroughs are not Message blocks. Include the resolved environment-scoped
link and required values. Do not substitute an empty question detail or a
"once connected, check again" reminder for the walkthrough. If the maker asks
how to perform the step, show the relevant instructions again before asking
another question. Continue only from verified controller evidence.

## Connections

Use the detected template mode; do not ask the maker to choose it.
For non-hybrid, preserve the shared conversation text, walkthrough order,
question headers, options, and unset selections. Omit only the hybrid-only
details identified below; do not replace the remaining guidance with a new
native conversation flow.
For non-hybrid, run the same preparation and discovery commands below, but
preparation records that the package is not applicable without authentication,
installation approval, or a Dataverse query. Only the native Workday physical
connection is required. Reuse the Workday value card, creation walkthrough,
selection, target confirmation, and replacement confirmation below.
Existing Dataverse resources, runtime packages, or unrelated connections may
remain in the environment. Ignore them for non-hybrid: do not require their
absence, validate their readiness, or change or remove them.
Do not request a Dataverse connection, package installation privilege, PAC,
PowerShell authorization, or a Python flow invoker for non-hybrid.
If native discovery fails, show the error and retry that API; do not fall back
to PAC or ask for manual connection evidence.

The package-installation, Dataverse-first gate, shared runtime-reference
constraints, and PAC fallback below apply only to hybrid and remain unchanged.
For non-hybrid, skip those portions and proceed directly to the shared Workday
walkthrough. In the confirmation command, omit `--dataverse-connection-id`;
only Workday must resolve exactly and be connected. Do not collect administrator
values again. After Connections completes, continue to the applicable native
Runtime instructions below; do not report Connect as Ready.

Begin by preparing the selected Power Platform environment. Do not ask the
maker to create physical connections until the supported Workday package is
installed and verified.

Run:

```powershell
python scripts/workday_connect.py prepare-connections
```

When the package already exists, the command verifies it and continues without
an installation approval. When it returns `requiresApproval: true`, show only
its `approvalSummary`, then use:

```json
[
  {
    "header": "Install Workday package",
    "question": "The administrator prerequisites are complete. Install the supported Workday package in this verified Power Platform environment?",
    "options": [{ "label": "Install" }, { "label": "Not now" }],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. If the maker selects **Not now**, leave Connections
waiting without creating either physical connection.

If approved, write the returned `plan` object directly to
`.local/connect/workday-da/connections-package-plan.json`, then run:

```powershell
python scripts/workday_connect.py prepare-connections-approve --plan-file ".local\connect\workday-da\connections-package-plan.json"
python scripts/workday_connect.py prepare-connections --install-plan-hash "{PLAN_HASH}"
```

The apply command rediscovers the exact environment, package, agent, and maker,
rejects stale approval, installs through PAC, and rereads Dataverse. Continue
only after it confirms the package is ready.

The skill does not create physical connector connections or complete connector
OAuth. The maker performs those actions; the skill discovers and verifies the
result.

Dev, Test, or Production targets in the same Power Platform environment share
the package's Workday and Dataverse runtime connection references. Once another
tracked target has applied those bindings, reuse its verified physical
connections with the required access. The controller blocks a conflicting
selection during Connections and rechecks before Runtime writes, including
previously approved plans. Show its recovery guidance; do not reinstall the
package or overwrite the shared references to bypass the block. Different
bindings require a separate environment.

Keep the maker focused on the current connection walkthrough while either
physical connection is missing, disconnected, ambiguous, or awaiting
confirmation. Do not introduce later Copilot Studio pages or warn the maker
not to open them.

Keep this sequencing internal: agent **Connection Settings** belongs to Runtime,
after both Power Platform connections are verified and the Runtime changes
have been applied.
Do not provide the agent Connection Settings link during the Connections phase.
Do not diagnose the flow authorization script as failed when Runtime apply has
not run.

Form direct connection-creation links from the recorded environment ID and
service ring. Resolve `{POWER_AUTOMATE_ORIGIN}` exactly as follows:

- `prod` -> `https://make.powerautomate.com`
- `preprod` -> `https://make.preprod.powerautomate.com`
- `test` -> `https://make.test.powerautomate.com`

Never send a non-production environment to the production maker portal. If the
ring is missing or unsupported, do not guess; ask the maker to confirm it.

Use these environment-scoped links:

- Workday:
  `{POWER_AUTOMATE_ORIGIN}/environments/{ENVIRONMENT_ID}/connections/available/shared_workdaysoap`
- Microsoft Dataverse:
  `{POWER_AUTOMATE_ORIGIN}/environments/{ENVIRONMENT_ID}/connections/available/shared_commondataserviceforapps`
- Connections list fallback:
  `{POWER_AUTOMATE_ORIGIN}/environments/{ENVIRONMENT_ID}/connections`

Do not begin with a yes/no question asking whether both connections are
already connected. First explain that this phase needs exactly two Power
Platform connections, then discover them:

```powershell
python scripts/workday_connect.py record-connections
```

Discovery first uses the read-only Power Platform connection API for the
selected environment, service ring, tenant, and maker account. If that API is
unavailable, the controller reports the reason and tries PAC with the same
environment and maker account. Account or tenant mismatches remain blocking;
do not bypass them with another identity.

If the PAC fallback reports an unsupported command, show its exact executable
path and the returned upgrade guidance. Update that installation, not merely
another PAC copy on PATH: the kit prefers
`%LOCALAPPDATA%\InternalTools\pac\pac.exe` when it exists. After upgrading,
verify `connectivity list-connections help` using the exact executable shown,
then rerun `record-connections`. Do not substitute `pac connection list`,
invent manual connection evidence, or tell the maker to recreate healthy
connections because a discovery command is unavailable.

When both required connections resolve exactly, this read-only pass returns
`requiresConfirmation: true` with safe connection display names and the saved
non-secret Workday target values. It does not mark the phase complete.

Treat the two physical connections as sequential gates:

1. Create or verify Microsoft Dataverse.
2. Only after Microsoft Dataverse is connected, create or verify Workday.

The controller checks Microsoft Dataverse first. If it is missing,
disconnected, or ambiguous, show only the Microsoft Dataverse guidance below.
Do not show the Workday connection values, link, or confirmation form in the
same response. After the maker returns, rerun `record-connections`; continue
to Workday only when Microsoft Dataverse resolves exactly.

If the Microsoft Dataverse connection is missing or disconnected:

Show these instructions before offering **Check again**:

1. Show a **Create Microsoft Dataverse connection** link using the
   environment-scoped Microsoft Dataverse URL above.
2. If the direct link does not open, use the Connections list fallback or open
   the Power Apps maker portal, select the exact environment, open
   **Connections**, select **New connection**, and choose **Microsoft
   Dataverse**.
3. Create or repair the connection using the selected maker account.
4. Confirm that it shows **Connected**.

After Microsoft Dataverse is connected, rerun `record-connections`.

If the Workday connection is then missing or disconnected, read the already
validated values from `workdayTarget` and show this complete value card in the
same order as the Workday connection form:

| Workday connection field                                 | Value                                                                                                                                                  |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Display name (optional)**                              | Leave blank, or enter a maker-chosen recognizable connection name.                                                                                     |
| **Authentication type**                                  | `Microsoft Entra ID Integrated`                                                                                                                        |
| **Microsoft Entra resource URL (Application ID URI) \*** | For the documented HTTP setup, use the saved Workday SAML Service Provider ID, `http://www.workday.com/{workdayTenant}`. Preserve an existing working connection; do not substitute another URI based only on its prefix. |
| **Workday OAuth token URL \***                           | The exact saved Token Endpoint copied from **View API Client** in Workday.                                                                             |
| **Workday OAuth client ID \***                           | The saved Workday OAuth client ID copied from **View API Client**, not the Microsoft Entra application ID.                                             |
| **SOAP base URL \***                                     | The saved SOAP service base ending at `/ccx/service`, without the tenant name.                                                                         |
| **REST base URL**                                        | The saved REST base ending at `/ccx/api`.                                                                                                              |
| **Tenant name \***                                       | The saved Workday tenant name.                                                                                                                         |

These values were collected during the Workday administrator phase. Do not ask
the maker or administrator to provide them again. If any value is missing,
return to the affected Workday administrator step rather than guessing.

The resource URL selects the Entra resource used for the SAML token exchange.
Do not assume HTTP and `api://` values are interchangeable or that every alias
is unsupported. Alternative arrangements require API Hub owner confirmation
of resource resolution and SAML audience behavior. After configuration, verify
fresh connection authentication and an authorized employee Workday operation
in approved non-production; **Connected** alone does not establish success.

Then give the maker this creation process:

1. Show a **Create Workday connection** link using the environment-scoped
   Workday URL above. It opens the correct connector in the already selected
   environment.
2. If the direct link does not open, use the Connections list fallback or open
   the Power Apps maker portal, select the exact environment, open
   **Connections**, select **New connection**, and choose **Workday**.
3. Select **Microsoft Entra ID Integrated** authentication.
4. Enter the displayed values in the matching connection fields, preserving
   their order and keeping the tenant separate from the SOAP base URL.
5. Select **Create** and complete the Workday sign-in window. A separate
   Workday sign-in may be required even if you've already signed in to
   Microsoft.
6. Return to **Connections** and confirm that the Workday connection shows
   **Connected**.

Do not request or collect a Workday password, client secret, access token,
refresh token, or cookie. The maker completes authentication in the connector
sign-in window.

Reuse a healthy existing connection when one already exists. Do not create
duplicates merely to satisfy the phase, and do not ask the maker to paste
connection IDs.

Until both connections show **Connected** and `record-connections` succeeds,
keep the customer in the Power Apps **Connections** page. Ask them to return to
the skill for another check; do not redirect them to the agent's Connection
Settings page.

Show the safe display name of the selected Workday connection and the complete
saved non-secret Workday value card. Use `vscode_askQuestions`:

```json
[
  {
    "header": "Confirm Workday connection",
    "question": "Was this exact Workday connection created with all of the displayed Workday target values?",
    "options": [
      { "label": "Yes, confirm this connection" },
      { "label": "No, review or repair it" }
    ],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. This is target evidence, not a suggested answer.

If the maker does not confirm, leave Connections waiting. After confirmation,
verify both live connections using the internally resolved connection IDs:

```powershell
python scripts/workday_connect.py record-connections --workday-connection-id "{WORKDAY_CONNECTION_ID}" --dataverse-connection-id "{DATAVERSE_CONNECTION_ID}" --confirm-workday-target
```

The command discovers connected physical connections in the selected
environment and records the result only after both required connections are
live.

The confirmation records the current environment, Workday tenant, REST URL and
selected live Workday connection alongside the maker account. Connect uses this
scoped evidence plus the validated Workday-admin response to reconcile
`WD-REST-001`'s Manual result; a saved REST URL alone is not deployed-target
proof. If an older connection record lacks this target snapshot, repeat this
same comparison and confirmation rather than bypassing the finding.

- If exactly one connection exists for each connector, discovery is
  deterministic.
- If more than one exists, show safe display names and ask which connection to
  use. Do not recommend, preselect, or visually favor a connection based on its
  name or owner. Resolve the selected display name to its ID internally, then rerun
  `record-connections` with
  `--workday-connection-id` and/or `--dataverse-connection-id`; never ask the
  maker to paste or repeat an ID.
- If none exists or a connection is not connected, leave the phase waiting and
  show the exact missing connector.

Do not construct or pass manual connection evidence.

### Replace a deleted or unusable verified connection

A previously verified connection is not permanent. If the maker deleted it or
must replace it, keep their completed administrator setup and package evidence.
Do not delete local state, restart Setup, retry a deleted ID indefinitely, or
create another connection when a usable replacement already exists.

Discovery errors include connected candidates for the affected connector.
Show their safe display names and ask the maker which connection to use, even
when there is only one replacement. Resolve its ID internally and rerun
`record-connections` with that explicit selection. Without an explicit selection,
the controller deliberately keeps using the saved ID rather than switching
connections silently. A replacement must pass the same environment, tenant,
maker, connector and Connected-state checks as the original.

If the preview returns `requiresConnectionReplacementConfirmation: true`,
show the selected connection display names and explain that replacing the
connectors listed in `replacedConnectors` clears the previous Runtime approval
and employee-validation results. It does not update deployed bindings yet.
Use `vscode_askQuestions`:

```json
[
  {
    "header": "Replace verified connection",
    "question": "Use the displayed replacement connections and review the affected Runtime changes again?",
    "options": [
      { "label": "Yes, use these replacements" },
      { "label": "Not now" }
    ],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. On denial or dismissal, do not record a replacement.
Retain the existing Workday target-value confirmation above. Only after both
confirmations, rerun the verification with the exact selected IDs:

```powershell
python scripts/workday_connect.py record-connections --workday-connection-id "{WORKDAY_CONNECTION_ID}" --dataverse-connection-id "{DATAVERSE_CONNECTION_ID}" --confirm-workday-target --confirm-connection-replacement
```

The controller rechecks both live connections before recording the replacement.
Continue through a fresh Runtime preview and approval, then employee validation;
do not reuse an old plan or mark the integration ready based only on Connected.
If another target in the same environment already uses the shared runtime
bindings, retain the shared-binding conflict guidance. This replacement path
does not authorize independently rebinding those shared references.

## Runtime approval and apply

Use the detected mode and the same `runtime-plan`, exact-plan approval form,
`runtime-approve`, and `runtime-apply` commands below for both modes.
Non-hybrid rechecks the one Workday connection recorded in Connections and
previews the selected agent's connection confirmation, topic activation, and
employee-context wiring. It does not authenticate to Dataverse, query a
package, bind Dataverse connection references, activate or authorize flows,
or run PowerShell/Python flow invokers.

The package/flow discovery, authorization preview, and three Dataverse apply
stages below remain hybrid-only. For non-hybrid, show the native
`approvalSummary` and reuse the exact **Apply Workday changes** form and
commands. After apply returns `requiresAgentConfiguration: true`, proceed to
the shared agent-binding, topic-activation, and wiring instructions; skipped
flow stages are not applicable, not passed. No agent binding or topic change
has been performed by that return value.

Preserve the shared review presentation and summary-field order; omit only
the inapplicable Dataverse connection, flows, and authorization-team details
for non-hybrid. For non-hybrid, render every `approvalSummary.actions` entry
as proposed changes before the existing **Apply Workday changes** question,
alongside the selected target and connection details. Do not show only a
target table and then ask to apply unspecified changes; do not claim these
pending actions are already applied. Development reviews include topic and
employee-context configuration; Test and Production reviews must describe
inherited content as read-only, not promise activation or content edits.
Keep the connection and topic walkthrough after approval, with its existing
confirmations. Keep the existing approval question, options, and sequence
below unchanged.

For non-hybrid, render `approvalSummary.agentUrl` as a clickable link labelled
with `approvalSummary.agentName`. It uses the verified Setup-derived environment,
agent, and ring for the active target; it is not a Dataverse URL. Reuse this link
when directing the maker to **Settings** > **Connection Settings** after apply.
Do not substitute a ring-only portal link or ask the maker to reselect the agent.

Run runtime discovery. The controller reuses the exact connection IDs recorded
in the Connections phase:

```powershell
python scripts/workday_connect.py runtime-plan
```

This discovers the installed connection references, supported package flows,
selected agent, active DEV/TEST/PROD realm, and the realm-specific
authorization team. It also runs the checked-in authorization script once with
`-WhatIf` and all reviewed Workday flows in the same process. Employee-context
topic wiring is verified later in this phase.

The preview may report either:

- `already-configured` when the exact authorization, access team, and every
  reviewed flow share already verify; or
- `changes-required` when the recognized `-WhatIf` result would create or
  repair only the expected realm-specific records.

The controller accepts the first-time nonzero `-WhatIf` result only when it
would create the expected authorization and access team, would share every
expected flow, and reports only the verification failures caused by those
not-yet-created records. Wrong environment, wrong agent, missing flow,
duplicate or ambiguous records, permission failures, and unrecognized output
remain blocking.

For a package with a reviewed runtime flow catalog, the controller performs the
following writes after exact-plan approval. These are real automated changes,
not instructions for the maker:

Show only the returned `approvalSummary`, not raw connection, application,
workflow, or bot identifiers. Then use `vscode_askQuestions`:

```json
[
  {
    "header": "Apply Workday changes",
    "question": "Apply the Workday changes shown above to this environment and agent?",
    "options": [{ "label": "Apply changes" }, { "label": "Not now" }],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. Do not represent mutation approval as recommended.

If the maker selects **Not now**, leave Runtime waiting and do not call
`runtime-approve` or `runtime-apply`.

If the maker approves, write the returned `plan` object directly to
`.local/connect/workday-da/runtime-plan.json` using a structured file-write
tool. Do not serialize it into a generated shell command. The combined runtime
plan will:

- bind the two reviewed connection references;
- activate only the checked-in Workday flow catalog;
- authorize the exact active-realm agent to invoke all reviewed workflows
  through one environment-specific access team;
- reread every changed record.

If the setup topic contains custom content, stop and preserve it. Do not
overwrite or approximate the topic.

Approve the exact plan:

```powershell
python scripts/workday_connect.py runtime-approve --plan-file ".local\connect\workday-da\runtime-plan.json"
```

Apply using the returned hash and the same disambiguating connection IDs, if
any:

```powershell
python scripts/workday_connect.py runtime-apply --plan-hash "{hash}"
```

For Test and Production, the controller first rereads the exact AgentBuilder
sibling, ALM family, deployment commit, tenant, environment, and BotId. It then
rediscovers the Dataverse runtime target, rejects stale approval, reuses one
Dataverse token for Python mutations, and invokes
`alm/Enable-CosmosDAFlowAuthorization.ps1` exactly once with every reviewed
workflow ID and the reviewed agent-specific team name:

- Development: `ESS DA HR Workday - Development - {full canonical BotId}`
- Test: `ESS DA HR Workday - Test - {full canonical BotId}`
- Production: `ESS DA HR Workday - Production - {full canonical BotId}`

These are internal Dataverse access teams, not collaboration teams the maker
must create. A valid team already linked to this exact agent is reused without
renaming it, including legacy names. Planning and apply check authorization
ownership and proposed-name availability in the exact business unit before
the first runtime write. An unrelated old agent's records are never adopted,
deleted, renamed, or relinked.

If authorization fails, show the controller's safe cause and supported next
action. For a name conflict, refresh the runtime plan; if the conflict
remains, ask the Dataverse administrator to inspect ownership. Preserve
completed stages and administrator evidence. Do not reset healthy connections
or require the maker to repeat Workday administrator setup. Resume Runtime
after correction. Authorization preflight failures also retain their safe cause
and next action for later status and resume. Records created for the approved
agent and team during a partial attempt do not themselves require reapproval;
the controller checks their ownership again and preserves verified stages.
Use a freshly reviewed plan if any other approved scope changed, including
replacement or removal of previously approved authorization or team IDs.

The script verifies the delegated authorization, one linked access team, and
WriteAccess sharing for every reviewed flow before the stage is recorded.
Connection-reference bindings and flow state are also reread after mutation.
User Context V2 and selected-agent flow attachment are verified separately
below. The existing Dataverse readiness coverage for the selected agent runs
after that attachment is confirmed, when the agent connection reference can
be evaluated accurately. The controller records each verified stage
immediately, so a later failure resumes from durable evidence rather than
hiding earlier successful changes. A retry may safely rerun idempotent stages;
an exact no-op rerun remains verified.

Report permission issues only from an explicit forbidden response, `[FAIL]`
marker, ambiguity result, or nonzero script exit. Do not show BotIds, workflow
IDs, connection IDs, team IDs, or plan hashes to the maker.

Do not direct the maker to agent Connection Settings unless `runtime-apply`
returns `applied.verified: true` and confirms all three verified stages:
`connection-references-bound`, `runtime-flows-active`, and
`delegated-authorization-configured`. If Runtime apply has not run or any stage
is incomplete, keep Runtime active and show the controller's actual blocker.

## Agent binding after flow activation

For non-hybrid, enter here after the approved native Runtime plan returns
`requiresAgentConfiguration: true`; the three hybrid flow-stage prerequisites
do not apply. Reuse the browser-account instructions, Workday connection
walkthrough, value card, confirmation form, and guarded topic actions below.
Use the one Workday entry exposed by the selected native agent, not the
two hybrid flow names. In the shared **Confirm Workday connection** form,
use this question: **Is the Workday entry connected to the connection
shown above?** Keep the header,
options, ordering, and unset selection unchanged. Connect only this one
Workday entry using the previously verified Workday connection; leave any
ServiceNow or other unrelated connection entries untouched.
Reuse only steps 1 and 2 of the walkthrough below. The See details,
Connection parameters, and parameter-sharing steps apply only to hybrid;
do not show them or ask for parameter sharing in non-hybrid.

For non-hybrid, use the same attachment-file command and target-bound evidence
below, replacing `flowNames` with `connectionId` and omitting
`parameterSharingOutcome`. Populate the connection ID internally
from the verified Workday connection ID in Connections. Never ask the maker
to provide an ID. The controller rechecks that exact connection and the
approved plan before accepting the confirmation. It does not claim that a
portal binding was automatically inspected.

The same native topic activation, Conversation Start initialization, and
User Context redirect actions below apply. Their checkpoints, exact scoped
preview/push, custom-content preservation, live readback, and maker
confirmation remain required. Non-hybrid final Runtime verification runs
only the native post-agent-wiring checks, including a live User Context
redirect readback; it does not run Dataverse/package/flow readiness profiles.
After Runtime completes, continue to `verify-connection.md` for Maker
validation and native final readiness. Do not report Connect as Ready before
those pass, or run a flow invoker.

The current non-hybrid template uses `WorkdaySystemReadSOAPExecution` and
`WorkdaySystemWriteSOAPExecution` instead of the hybrid Common/REST execution
topics. Use the complete reviewed non-hybrid inventory, including both SOAP
execution topics. The Runtime Template Configurations and User Context V2
topic schemas, Conversation Start initialization order, and guarded Admin
User Context redirect still apply unchanged.

Topic metadata can report stale or transient component-reference diagnostics
even when the installed package and runtime flows are functioning. Record those
diagnostics for support, but do not treat them alone as proof of a broken
package, tell the customer to repair the installation, or block this phase.
Continue with the supported live checkpoints, topic-state verification, and
employee scenario. Do not recreate, clone, reselect, or rewrite packaged flows
in response to topic metadata alone.

Only now direct the maker to the selected agent's **Settings** >
**Connection Settings** page. Before they continue, show the exact recorded
Power Platform maker account and tell them to verify that Copilot Studio's
browser profile is signed in as that account. The CLI credential cache and the
Copilot Studio browser session are separate. If the browser shows another
account, the maker must switch accounts or use a separate browser profile
before selecting a connection.

Connect both maker-visible entries displayed as **Workday**. Do not show the
maker the internal flow or component names.

For each **Workday** entry:

Show this complete click path before asking whether sharing is enabled:

1. Select **Connect**.
2. Select the already-created Workday connection and confirm the selection.
3. Select **See details**.
4. Open **Connection parameters**.
5. Enable **Allow permission to share parameters**.

This prevents each employee from receiving an unexpected first-use connection
prompt.

Internal execution note—never show this implementation detail to the customer:
the two maker-visible **Workday** entries map internally to **ESS Workday
Runtime** and **ESS Workday Runtime REST Execution**. The reviewed native agent
contract marks **ESS Workday Runtime References** as `EmbeddedOnly`; it is not
expected to require a separate maker-selected connection.
`connectionType: EmbeddedOnly` is separate from the Dataverse
`delegatedauthorization` records created earlier. The former controls the
agent-facing connection contract; the latter grants the Cosmos-backed agent
principal access to the reviewed Dataverse workflows. Do not skip or scope the
authorization stage solely from `connectionType`.

Show the exact agent name and the safe display name of the selected Workday
connection from verified Connections evidence immediately before this
question. Refer only to the two entries displayed as **Workday**. Do not
expose their internal flow or component names. Use
`vscode_askQuestions`:

```json
[
  {
    "header": "Confirm Workday connection",
    "question": "Are both Workday entries connected to the connection shown above, with Allow permission to share parameters enabled for both?",
    "options": [
      { "label": "Yes, confirmed" },
      { "label": "No, review the Workday connection settings" }
    ],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. This confirmation must reflect what the maker
observed in the selected agent.

If the maker does not confirm, leave Runtime active. If confirmed, write this
target-bound evidence to
`.local/connect/workday-da/agent-flow-attachment.json` using a structured
file-write tool:

```json
{
  "outcome": "maker-confirmed",
  "botId": "{SELECTED_AGENT_BOT_ID}",
  "flowNames": ["ESS Workday Runtime", "ESS Workday Runtime REST Execution"],
  "parameterSharingOutcome": "enabled-for-exposed-connections"
}
```

For `activeTargetRealm: dev`, run internally:
`src/skills/connect/workday/actions/activate-workday-topics.md`. That action
derives the complete Workday dialog list from the selected agent's
`.component-map.json`, previews the exact scope, and uses the native components
endpoint to set both `state` and `status` to `Active` for every Workday topic.
Do not activate only the two User Context setup topics. After the live update
verifies, the action must ask the maker to refresh Copilot Studio and confirm
that every Workday topic visibly shows as **On** before recording activation.
This refreshed-page confirmation is a UX gate, not a substitute for the
controller's live reread.

For `activeTargetRealm: test` or `prod`, skip that activation action entirely.
Promotion carries the topic enabled/disabled states from the source realm.
Do not run an activation push, ask **Enable Workday topics**, or ask the maker
to refresh Copilot Studio and confirm that topics show as **On**.

Record the enabled state with the read-only verification below. In Development,
the activation action already runs it; do not repeat it:

```powershell
python scripts/workday_connect.py record-topic-activation
```

This command verifies the existing enabled state; it does not enable topics.
In Test and Production, do not replace a failed verification with local
activation. Preserve the target blocker; correct topic state in Development
and promote the corrected content through the normal ALM process.
Topic diagnostics are retained as supporting detail but do not change
the activation result or create a package-repair blocker by themselves.

Only after topic activation is verified, continue with the realm-specific
wiring step below.

**Development only:** Initialize the Workday runtime
templates from the native agent's Conversation Start by running the guarded
action in
`src/skills/connect/workday/actions/wire-runtime-template-config.md`.
This scoped action must complete and
`record-runtime-template-wiring` must record
`runtime-template-configured` before changing the Admin User Context topic.
The guarded action runs this live verification command itself; do not invoke
it a second time here:

```powershell
python scripts/workday_connect.py record-runtime-template-wiring
```

Then wire the native agent's local `[Admin] - User Context - Setup` topic to
`Workday [System] - 1: Set User Context V2` using the existing guarded
checkpoint, scoped dry-run, approval, and push pattern in
`src/skills/connect/workday/actions/wire-user-context-redirect.md`. Pass the
recorded Power Platform maker as `--preferred-username` so the native push
cannot silently reuse another cached account. This scoped push changes only
the setup redirect and preserves the already verified Workday topic activation
state. Do not run a separate readiness checkpoint here; the controller
evaluates the required live coverage after attachment and topic activation.

Continue only when the redirect action returns `ACTION_RESULT = "applied"`.
On cancellation or failure, stop before recording agent binding and keep the
Runtime phase incomplete.

**Test and Production:** Do not run either content-editing action above,
push Development's local files into the promoted agent, or change its topic
activation states. The conversation-start initialization and User Context
redirect are carried by promotion. Verify the actual promoted runtime-template
wiring read-only:

```powershell
python scripts/workday_connect.py record-runtime-template-wiring
```

If verification fails, preserve the selected target and applied permissions.
Correct the source content in Development and promote it through the normal
ALM process; do not repair a promoted agent with a local authoring push.

For every realm, then run:

```powershell
python scripts/workday_connect.py record-agent-binding --attachment-file ".local\connect\workday-da\agent-flow-attachment.json"
```

This command runs automatic readiness checks against the recorded Workday
state and signs in to the native components endpoint as the recorded maker.
Development derives its topic set from `.component-map.json`; Test and
Production use the reviewed inventory with the actual promoted schema and
reread that target's live components, never Development's local component IDs.
It completes the runtime phase only when the target-bound flow
attachment is confirmed, every Workday topic is Active, and the automatic
configuration checks are accepted. It retains any topic
diagnostics for support correlation without presenting them as runtime failure
evidence. The maker's Copilot Studio Test pane scenario remains the functional
confirmation that the Workday runtime works. Do not substitute an unscoped
"done" response for the structured confirmation, run separate readiness
commands, or ask for the flow-connection confirmation twice.

If runtime discovery reports that the selected package has no reviewed flow
catalog, record a manual handoff. Do not claim that connection references,
flows, authorization, or topics were changed.

Topic/business-scenario selection that is not represented by a reviewed
deterministic helper remains a concise manual handoff; do not expand it into a
per-topic internal checklist.
