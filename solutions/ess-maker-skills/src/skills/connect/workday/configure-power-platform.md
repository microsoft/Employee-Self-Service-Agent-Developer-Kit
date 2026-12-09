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

Use the native Workday connector in the selected Power Platform environment.
Preserve the completed Entra and Workday administrator prerequisites.

The skill does not create physical connector connections or complete connector
OAuth. The maker performs those actions; the skill discovers and verifies the
result.

Bind the selected agent's native Workday reference. Never change another
agent or realm's binding.

Keep the maker focused on the current connection walkthrough while the
Workday connection is missing, disconnected, ambiguous, or awaiting
confirmation. Do not introduce later Copilot Studio pages or warn the maker
not to open them.

Keep this sequencing internal: agent **Connection Settings** belongs to Runtime,
after the Workday connection is verified.
Do not provide the agent Connection Settings link during the Connections phase.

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
- Connections list fallback:
  `{POWER_AUTOMATE_ORIGIN}/environments/{ENVIRONMENT_ID}/connections`

Do not begin with a yes/no question asking whether the connection is
already connected. First explain that this phase needs one Workday
connection, then discover it:

```powershell
python scripts/workday_connect.py record-connections
```

Discovery first uses the read-only Power Platform connection API for the
selected environment, service ring, tenant, and maker account. If that API is
unavailable, preserve the precise service, consent, or access error and repair
that access before retrying. Record only live verification evidence and reuse
healthy existing connections.

When the required Workday connection resolves exactly, this read-only pass returns
`requiresConfirmation: true` with safe connection display names and the saved
non-secret Workday target values. It does not mark the phase complete.

If the Workday connection is missing or disconnected, read the already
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

Until Workday shows **Connected** and `record-connections` succeeds,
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
verify the live Workday connection using its internally resolved ID:

```powershell
python scripts/workday_connect.py record-connections --workday-connection-id "{WORKDAY_CONNECTION_ID}" --confirm-workday-target
```

The command discovers connected physical connections in the selected
environment and records the result only after the Workday connection is
live.

The confirmation records the current environment, Workday tenant, REST URL and
selected live Workday connection alongside the maker account. Connect uses this
scoped evidence plus the validated Workday-admin response to reconcile
`WD-REST-001`'s Manual result; a saved REST URL alone is not deployed-target
proof. If an older connection record lacks this target snapshot, repeat this
same comparison and confirmation rather than bypassing the finding.

- If exactly one Workday connection exists, discovery is
  deterministic.
- If more than one exists, show safe display names and ask which connection to
  use. Do not recommend, preselect, or visually favor a connection based on its
  name or owner. Resolve the selected display name to its ID internally, then rerun
  `record-connections` with
  `--workday-connection-id`; never ask the
  maker to paste or repeat an ID.
- If none exists or a connection is not connected, leave the phase waiting and
  show the exact missing connector.

Do not construct or pass manual connection evidence.

## Native runtime and agent binding

After the live Workday connection is verified, continue directly to the
selected agent's native connection settings. Native topic activation and wiring
below retain their own scoped previews, approvals, and live verification.

Apply the diagnostic-handling contract in `SKILL.md` throughout verification.

Only now direct the maker to the selected agent's **Settings** >
**Connection Settings** page. Before they continue, show the exact recorded
Power Platform maker account and tell them to verify that Copilot Studio's
browser profile is signed in as that account. The CLI credential cache and the
Copilot Studio browser session are separate. If the browser shows another
account, the maker must switch accounts or use a separate browser profile
before selecting a connection.

Connect the native **Workday** entry used by this selected agent. Use the
actual returned reference inventory.
Show the supported connection-settings walkthrough before confirmation:

1. Select **Connect**.
2. Select the already-created Workday connection and confirm the selection.
3. Confirm employee-facing Workday actions use end-user authentication.
4. Reopen the settings and verify the binding was retained.

Employees sign in through the native connector using their own credentials
and complete any required consent. Never substitute maker credentials for
employee sign-in or promise that employee consent will be waived.

Show the exact agent name and the safe display name of the selected Workday
connection from verified Connections evidence immediately before this
question. Do not expose internal component identifiers. Use
`vscode_askQuestions`:

```json
[
  {
    "header": "Confirm Workday connection",
    "question": "Is this agent's native Workday connector bound to the connection shown above and configured for end-user authentication?",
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
`.local/connect/workday-da/agent-connection-binding.json` using a structured
file-write tool:

```json
{
  "outcome": "maker-confirmed",
  "botId": "{SELECTED_AGENT_BOT_ID}",
  "connectionId": "{VERIFIED_WORKDAY_CONNECTION_ID}",
  "authenticationMode": "end-user"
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
the activation result by themselves.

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
evaluates the required live coverage after native binding and topic activation.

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

If verification fails, preserve the selected target and verified connection.
Correct the source content in Development and promote it through the normal
ALM process; do not repair a promoted agent with a local authoring push.

For every realm, then run:

```powershell
python scripts/workday_connect.py record-agent-binding --attachment-file ".local\connect\workday-da\agent-connection-binding.json"
```

This command runs automatic readiness checks against the recorded Workday
state and signs in to the native components endpoint as the recorded maker.
Development derives its topic set from `.component-map.json`; Test and
Production use the reviewed inventory with the actual promoted schema and
reread that target's live components, never Development's local component IDs.
It completes the runtime phase only when the target-bound native connector
binding is confirmed, every Workday topic is Active, and the automatic
configuration checks are accepted. It retains any topic
diagnostics for support correlation without presenting them as runtime failure
evidence. The maker's Copilot Studio Test pane scenario remains the functional
confirmation that the Workday runtime works. Do not substitute an unscoped
"done" response for the structured confirmation, run separate readiness
commands, or ask for the native connection confirmation twice.

Topic/business-scenario selection that is not represented by a reviewed
deterministic helper remains a concise manual handoff; do not expand it into a
per-topic internal checklist.
