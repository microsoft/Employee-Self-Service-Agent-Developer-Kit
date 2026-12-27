# ESS Maker Kit

Plan your Employee Self-Service (ESS) rollout and customize your agent using GitHub Copilot in VS Code. Describe what you need in plain English to build a grounded rollout plan and coordinate owners. Review proposed topic or instruction changes and approve a save to the selected editable Dev agent.

> **This repo is intended as an example or learning tool.** It demonstrates how to customize Employee Self-Service (ESS) agents using GitHub Copilot in VS Code. It is not a Microsoft product or a supported service. See [SUPPORT.md](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/blob/main/SUPPORT.md) for the support model and [SECURITY.md](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/blob/main/SECURITY.md) for reporting security issues.

## Why This Kit

The ESS Maker Kit brings topic authoring, relevant integration references, local review, and evaluation authoring into a VS Code workspace. It uses existing integration contracts when they apply. Power Automate authoring, deployment, registration, and repair take place outside ADK.

---

## Features

### ESS Rollout Planning

Run `/planner` to work out which employee scenarios to enable, which systems to
connect, and who owns each part. **Planning does not require a deployed ESS agent
or completed `/setup`.** Unknown systems or owners are saved as pending decisions
instead of blocking the draft.

- **Scenario-first grounding** - captures your goals, researches the relevant
  Microsoft Learn guidance, and distinguishes ESS-native connector paths from
  custom integration work. The proposed HR or IT experience is confirmed with the draft.
- **Dependency-aware tasks** - groups work by workstream, records responsible
  roles, prerequisites, required outputs, and success criteria, and identifies
  ready work without starting it automatically.
- **Editable plans** - imports an existing plan or reconciles edits to the
  generated Markdown view. CSV review produces proposed changes for confirmation,
  not automatic spreadsheet-driven updates.
- **Early evaluation preview** - saves representative employee prompts and
  expected behaviors alongside the scenarios. These are **draft cases, not run
  tests**; the existing authoring and evaluation commands generate actual tests
  when the connected agent and topics are available.

The local draft is saved in `workspace/plan/plan.json`, with an editable view at
`workspace/plan/ESS-scenario-plan.md`. Resume it in the same workspace with
`/planner`. Sharing stores a **shared draft**; activation is a separate, explicit
action that starts execution and archives any previous active plan. Once shared,
the local files are a cache of the shared plan. A local save is not confirmation
that a shared update succeeded.

| Example prompt in Copilot Chat                                                          | Result                                                                      |
| --------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `/planner plan an ESS HR rollout for Workday employee profiles and ServiceNow HR cases` | Capture the scope and build a draft grounded in the relevant documentation  |
| `/planner show my plan status`                                                          | Resume the plan and report progress, pending decisions, and the next action |
| `/planner share this plan`                                                              | Store the reviewed local draft in the shared planner                        |
| `/planner activate this plan`                                                           | Activate the shared draft for execution                                     |
| `/planner what am I assigned?`                                                          | Show the caller's assigned work and its prerequisites                       |

A Power Platform administrator creates the rollout environment in the Power
Platform admin center; `/setup` does not create environments. When a task needs
that environment, its owner runs `/setup` to connect their workspace to the
environment's ESS agent. Other collaborators must connect their own workspace to
the same environment before doing environment-dependent work. The planner
captures verified setup and task outputs back into the plan after you confirm
them; dependent shared work waits for shared confirmation.

For CLI commands, review/export details, and sync behavior, see the
[Planner README](scripts/planner/README.md).

### Rollout Role Attestation

After sharing and activating a plan, run `/roles` to record who holds an
attestable rollout role, such as Workday admin, ServiceNow admin, or Power
Platform administrator. The kit resolves the named person against the directory,
asks you to confirm the match, and records the assignment on the shared plan.
For example: `/roles assign the ServiceNow admin role to <person>`.

Attestation makes the role's work visible to that person. They use
`/planner what am I assigned?` to see and pick up tasks; `/roles` is for assigning,
listing, or revoking role attestations, not for listing personal tasks.
**Attestation does not grant Entra, Power Platform, or external-system
permissions.** Actual access is checked during setup and task execution.

### 🔌 Guided DA-GA Setup

The kit connects VS Code to an existing editable DA Dev agent through the native AgentBuilder API.

- Authenticates with the identity that can open the agent in Copilot Studio
- Validates the selected environment and Dev agent
- Creates a local working copy for safe editing
- Records setup completion after the local workspace is ready

Run `/setup` and follow the prompts.

> **Accounts used during setup:** Sign in to GitHub Copilot to activate Copilot Chat, where you run `/setup`. When `/setup` connects your agent, use the separate Microsoft work account that can access the target Power Platform environment and agent. GitHub Copilot authentication does not grant Power Platform access. See [Authentication prompts](../../setup/README.md#authentication-prompts) for the full sequence and the standalone FlightCheck exception.

### 🎨 Customize the ESS Landing Page

Configure the active agent's tenant landing page directly from chat. Run
`/landing-page`, ask `Customize my landing page`, or use the **Customize landing
page** Quick Action.

- **Categorized starter prompts** help employees understand the agent's
  capabilities and guide them into common scenarios.
- **Accent colors** apply your light/dark brand colors to buttons, links, chat
  bubbles, and loading indicators.
- **Quick links** give employees direct access to important tenant resources.
- **Stay up to date** shows personalized, actionable cards for in-progress
  ticket status, required follow-ups, and time-sensitive tasks.

The agent can apply exact changes directly or open rich editors for exploratory
updates. Landing-page configuration is saved through the production
AgentConfiguration service and does not use the local topic push pipeline.

Landing-page configuration requires the target agent to be published from
Copilot Studio and deployed to the organization. `/setup` installs and extracts
the Power Platform agent; publication, admin approval, and Integrated apps
deployment are separate steps.

### 📢 Post Organization Announcements

Publish announcements for the selected deployed ESS agent and its audiences.
Run `/org-announcements`, ask `Create an announcement`, or use the **Post an
announcement** Quick Action.

- **Standard announcements** carry a title, description, priority, and up to
  two actions.
- **Alerts** carry a single link action for time-sensitive notices.
- **Audiences** are optional. An empty audience applies no additional Security
  Group filtering and reaches everyone who uses the selected agent. Security
  groups, mail-enabled security groups, or classic distribution groups limit
  delivery and are searched by name or email in one combined query.
- **Scheduling** publishes an announcement for a start/end window, and expired
  announcements can be published again through the normal editor after
  reviewing and updating their schedule.
- **Lifecycle** actions archive, unarchive, move back to draft, duplicate, or
  delete an announcement.

Describe the announcement in chat and the kit opens a pre-filled editor for
you to review — nothing is saved until you publish or save a draft in that
editor.

If a save is acknowledged but its refreshed record cannot be read, the editor
reports `CommittedRefreshFailed`: the announcement was saved; refresh rather
than repeating the action. An unreadable acknowledgment for a new announcement
or duplicate reports `IndeterminateWrite`: it may have been created, so refresh
and check before retrying. Neither failure automatically repeats the write.

Org Announcements are **scoped to the authenticated tenant and selected agent
registration's title ID**, not shared across agents or distinct registrations.
The current 100 limit and latest 50 archive window apply per
tenant-and-registration pair. Within that registration, `audience: []` applies
no additional Security Group filtering. There is no cross-agent or legacy
tenant-only API fallback.

**LOB means line-of-business.** Regular and LOB are separate Microsoft 365 app
registrations of the same bot, not different agents or audience groups.
Announcements and landing-page settings belong to the chosen registration;
changes for one do not automatically apply to the other. Choose the registration
your intended users use to open the agent, without guessing its deployment
channel from the label.

Both feature MCP providers expose read-only `resolve_agent_title_id(botId)`
through `src/mcp/agentconfig_core/agent_title_resolution.py`. Native DA discovery
binds the exact bot, environment, ring and tenant from `.local/config.json` and
the locked `.local/setup/config.json`; no Dataverse endpoint is required.
It validates `GET /copilotstudio/minimalBots/api/{botId}?api-version=2024-10-01`,
then reads the regular ID from `bot.teamsAppInformation.microsoft365.titleId`
using the existing component fetch:
`POST /copilotstudio/minimalBots/api/{botId}/components?api-version=2022-03-01-preview`
with `{}`. LOB requires a separate read:
`GET /copilotstudio/agents/{botId}/channels/m365/publish?api-version=2024-10-01`,
with `X-CCI-CdsBotId` set to the exact bot. Its plain `titleId` maps to canonical
`lobTitleId`; components alone do not expose that DA registration. No realm or
channel-root probe is added, and `/publish` is never called with POST.
This Studio frontend route was confirmed by prior read-only probes, not a
public documented contract.

The resolver always returns both registration keys (`null` when unavailable)
and requires at least one valid title. HTTP 404 remains an explicit error, not
proof that a registration is absent or a reason to switch backend. Null/non-object
publish status or a missing `titleId` field is malformed; an explicit null/blank
title means unavailable. These fail-closed failure policies are offline-tested,
not live-established. Authentication, authorization, malformed metadata and
network failures never become empty discovery or registration substitutions.

Both skills follow `src/skills/shared/agent-title-resolution.md`. The verified
pair is retained per agent and active mirror under `registrationTitleIds`;
the legacy scalar `titleId` remains the selected scope. Explicit, verified or
compatible cached selections take precedence. Only when no selection exists
and both IDs are distinct does the skill ask which registration to configure.
A missing requested registration never silently falls back. Setup preserves
the pair and scalar only for the same bot and environment.

Metadata discovery reuses the authoring MSAL cache for the same tenant/account
and requests ring-global MinimalBot.Read and MakerOperations.Read scopes.
Earlier successful probes also had previously granted ReadWrite permissions,
so minimum endpoint permissions have not been established. Power Platform and
Substrate use separate resource tokens. Browser sign-in is bounded to 300
seconds; cancelled lookups remain tracked until their worker finishes.
Neither feature requires the other's MCP process, searches by agent name,
derives IDs from apps/share links, or initializes configuration during discovery.

Announcement authoring requires the Org Announcements feature to be enabled
for your tenant, and audience search requires the `Directory.Read.All`
Microsoft Graph permission to be consented in your tenant. Graph uses a
separate resource token for the same authoring tenant and account. The current
account-context check requires readable `tid` and `oid` claims; opaque tokens
or credentials missing those claims return an explicit authentication failure
rather than using a different account. The API still validates tokens and
authorizes every request.

This development surface requires the matching agent-qualified v1.1 backend
and scoped widget. The MCP rejects unscoped canonical responses instead of
silently consuming records from an older backend.

### 📖 Pre-Loaded ESS Documentation, Samples & Best Practices

The kit ships with a complete reference library that the AI agent reads at task time — you don't need to look anything up yourself.

- **ESS documentation** — Overview, customization patterns, integration guides for ServiceNow (HRSD/ITSM), Workday (HCM/Payroll/Absence), and more
- **Official samples** — Real topic YAMLs, template config XMLs, and workflow JSON from the [CopilotStudioSamples](https://github.com/microsoft/CopilotStudioSamples) repo, covering Workday employee/manager scenarios, ServiceNow HRSD/ITSM/Catalog, and Facilities
- **Best practices** — Evaluation strategies, conversational design patterns, responsible AI test sets, and the ESS template config + shared flow architecture
- **Integration-specific guidance** — Connector setup, SOAP/REST template patterns, and extensibility docs for each supported system

The agent uses this knowledge when drafting topics or evaluation sets and inspecting existing integration contracts.

### Manage topics

Run `/manage-topics` to enable or disable whole ISV-based topic sets on the
selected ESS agent, or list their current states. The skill recognizes
**Workday HR Topics**, **Workday IT Topics**, **ServiceNow HR Topics**, and
**ServiceNow IT Topics**, and offers only the sets present in your agent.
`/topic-actions` remains a compatibility alias.

Use Copilot Chat in the `solutions/ess-maker-skills` workspace. Your agent must
already be selected and its local workspace prepared through `/setup`; a
completed Workday or ServiceNow connection is not required.

Choose **Enable**, **Disable**, or **List**, then select one or more available
sets when prompted. Listing is read-only. For enable or disable, review the
agent, account, current topic states, and planned changes before approving.
Choose **Not now** to make no changes. If all selected topics already match
the requested state, the skill reports that without asking for approval.
After a change, it reads back the topic states and reports the result.

| Example prompt in Copilot Chat                                      | Result                                                   |
| ------------------------------------------------------------------- | -------------------------------------------------------- |
| `/manage-topics list topic sets`                                    | Show available sets, topic counts, and current states    |
| `/manage-topics enable Workday HR Topics`                           | Review and approve enabling that set                     |
| `/manage-topics disable ServiceNow HR Topics`                       | Review and approve disabling that set                    |
| `/manage-topics disable Workday HR Topics and ServiceNow HR Topics` | Review both sets in one request, when both are available |

This changes topic states on the selected agent, not just local files. It does
not configure ISV connections. See the
[Manage topics walkthrough](src/skills/manage-topics/SKILL.md) for the detailed
flow.

### ✏️ Create, Update and Delete Topics

Describe the intended conversation or supply relevant evaluation cases. Copilot reads current topics, drafts ordinary `.mcs.yml` content, and previews the proposed behavior for approval.

- **Create** (`/create`): save one new inactive topic to the selected editable Dev agent after approval.
- **Update** (`/update`): read and save the selected mapped topic while preserving its identity, active state, and unrelated behavior.
- **Delete** (`/delete`): review and approve deletion of a selected editable Dev topic, keep its deletion local for a later Push, or discard a never-pushed local draft. Review any routing-instruction correction separately before approving its save.
- **Instructions**: preview and approve matching instruction-section changes separately from topic changes.

Save/readback verification is not activation, publication, or conversation acceptance. Supported conversation testing is offered when installed and the saved topic meets its conditions; otherwise acceptance remains pending.

Existing evaluation intent and thresholds remain unchanged by a topic save. Separately requested evaluation work retains its own authoring, review, deployment, and execution flow.

### ⚡ Power Automate Boundary

Create, update, deploy, register, and repair flows outside ADK. Topic authoring may use an existing integration's verified contract; it does not create that integration or provide general backend conversation testing. Product-owned setup and read-only inspection retain their separate supported paths.

### 🔍 Error Scanning & Cleanup

Catch and fix compile errors before they reach production. The `/scan` command analyzes your entire agent for issues and walks you through fixes interactively.

- Detects broken variable references, missing workflow bindings, malformed YAML, and dependency conflicts
- Groups errors by severity and type
- Proposes fixes and applies them with your confirmation
- Re-scans after each fix to verify resolution

### 📊 Generate Evaluation Test Sets

Create Copilot Studio-native evaluation sets from configured agent topics, or
generate catalogue-grounded starter sets for named ESS scenarios before an
agent is configured. Each set produces synchronized `.mcs.yml` and CSV
artifacts from the same test cases.

- **Topic Triggering** — Verifies each topic fires on its trigger phrases plus paraphrased variants
- **Responsible AI** — Standard guardrail tests for harmful, adversarial, and policy-bypass prompts
- **Sensitive Topics** — Escalation scenarios for harassment, discrimination, and workplace safety
- **Emotional Intelligence** — Empathy and tone tests for emotionally charged requests
- **Ambiguous Prompts** — Verifies the agent clarifies vague requests instead of guessing
- **Integration Data** — Validates external system data retrieval with placeholder-based expected responses
- **General Knowledge** — Open-ended quality checks against loaded knowledge sources

Catalogue-grounded sets are staged under `workspace/evaluations/`; configured
agent sets live under the agent's `evaluations/` folder. New evaluation sets
use **Compare Meaning** only and require an expected response for every prompt.
Multi-turn generation is not supported by this single-response feature.

Generated previews show full prompts and expected responses, with separate
in-scope and out-of-scope sections and a downloadable CSV. Returning to an
existing set offers editing or adding cases without replacing the original.
Quality review assesses the authored test set; it does not prove that the
deployed agent passes the tests in your tenant.

After quality review, choose to request human review, run in Copilot Studio,
edit the set, or run another quality review. **Run** and **Request Review**
include their required scoped deployment, with confirmation and the existing
review/connection prerequisites. A separate push command is not required;
explicit evaluation push remains available outside this menu. Successful run
initiation includes the current run's Copilot Studio link.

These flows use the existing AgentBuilder push APIs for evaluations. New or changed
YAML uploads a **new copy with a new deployed ID**, retaining the old remote copy;
unchanged YAML reuses its verified copy. Native review-only changes update the
existing parent description without changing set or case IDs. The preview explains
this before consent. Removing cases from a new native copy does not delete
them from the old remote set.

AgentBuilder publishes requested/completed review status in the parent description,
preserving human-authored text. They verify the marker before recording the
deployed baseline or reporting shared review availability. Native review discovery
retrieves shared sets and review status for another authorized reviewer while
protecting unsynchronized local edits. Request Review and reviewer completion
remain scoped push operations; neither sends notifications or starts a run.
Files are retained when preparation or deployment cannot complete. Run
`/evaluate` to create or manage sets and `/run` to prepare a selected set for
execution or inspect its history/results.

### 🚀 Local-First Authoring

Draft locally, review the exact requested change, and approve its supported save:

```text
Local draft -> Review and preview -> Scoped approval -> AgentBuilder save and readback
```

General `/push` first shows local pending changes, then delegates selected topics, separately approved instructions, and evaluation sets to their owners. Each owner acknowledges only its submitted content; later edits and unsupported changes remain pending. A local baseline is not a remote mirror.

This release supports DA authoring and Push operations. General Push no longer deploys Dataverse-based agent components. Connect Workday's Dataverse-backed runtime setup and topic wiring and activation remain supported through its separate lifecycle. For legacy/custom-engine guidance, see [`main-ca`](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/tree/main-ca).

Explicit evaluation push retains its selected-set flow and AgentBuilder new-copy behavior. Topic deletion uses its owning operation with an impact preview and explicit destructive approval, including when selected in a Push batch. Workflow and template-config deployment, activation, and publication are not part of general Push. Publication remains separately approved.

### ✈️ FlightCheck — Agent Setup Diagnostics

Run `/flightcheck` to inspect the selected agent's setup and find what needs
attention. Checks cover agent configuration, connections, environment and
licensing observations, knowledge sources, and applicable integrations.
Workday and ServiceNow checks depend on what the agent uses; an unused
integration is not a setup problem. The number of checks varies with the
agent's configuration.

DA diagnostics are read-only: they do not change your agent or environment.
You can run them before connection setup is complete. Use `local` scope when
you want to check only the agent files in your ADK workspace, without signing
in to remote services.

**Hosted maker diagnostics in VS Code:** Open `solutions/ess-maker-skills`
and ask for a check such as `/flightcheck DA-AUTH-001`, or use
`/flightcheck hosted maker-only` for the hosted suite. The workspace
[.mcp.json](.mcp.json) registers **FlightCheckService** against the commercial
production endpoint. No server URL, Python bridge or separate registration
is needed. Use **MCP: List Servers** to check the connection. When prompted,
approve the server and sign in with the selected maker account. Access depends
on the service rollout and your organization's permissions.

The service checks the selected agent and returns findings in chat. A Dev
agent does not change the service endpoint. If the service is unavailable,
the assessment stops rather than retrying on another server or in Python.
The hosted suite does not cover every check in the full report.

**Setup or a setup diagnostic?** After attaching an agent, `/setup` uses
Python to check agent access (`DA-AGENT-001`) and authored content
(`DA-CONTENT-001`). It needs fresh reports for that agent to record readiness.
To inspect just those checks through the service, run
`/flightcheck hosted DA-AGENT-001 DA-CONTENT-001`. The hosted `setup`
scenario covers a broader set of checks. Neither diagnostic updates Setup.

**Full or local reports:** Run `/flightcheck` and choose a scope in Copilot
Chat, or run the full command directly from this solution's directory:

```bash
cd solutions/ess-maker-skills
python scripts/flightcheck/cli.py --scope full
```

Local chat and standalone runs use the same checks for the same selected agent and
scope. Both save a browser report (`report.html`) and detailed results
(`results.json`). The terminal prints the full path to each saved file.

| Scope        | What it checks                                               |
| ------------ | ------------------------------------------------------------ |
| `full`       | The selected agent and its applicable setup checks (default) |
| `workday`    | Applicable Workday setup checks                              |
| `servicenow` | Applicable ServiceNow setup checks                           |
| `local`      | Agent files in the ADK workspace only; no remote API calls   |

For example: `python scripts/flightcheck/cli.py --scope local`.

**Standalone install (no VS Code or Copilot required):**

For a Declarative Agent (DA) on Windows, this command installs dependencies,
signs you in, and runs the latest DA setup diagnostics. Paste the agent's
Copilot Studio URL or choose its environment and native agent:

```powershell
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1)
```

Re-run the same command to change your environment or agent. This Windows
entrypoint is DA-only; it does not fall back to legacy or environment-only
checks. Dataverse and completed foundation setup are not required.
See [`setup/README.md`](../../setup/README.md) for details.

**Reading your report:** The summary identifies the agent and environment
checked and separates passed checks, problems, warnings and items needing
manual verification. Findings that need attention explain the next step and
who can help. Search or filter the report to focus on those items.

Some settings require inspection in Copilot Studio or help from an
administrator. Missing access means a setting could not be verified, not
necessarily that it is configured incorrectly. Follow the specific finding;
you do not need administrator approval just to start diagnostics.

The **Technical details** appendix and JSON results provide supporting
information for administrators and support. FlightCheck does not publish the
agent, execute employee tasks, or certify production readiness. Local-file
checks do not prove that the deployed agent has the same content.

For a focused Workday history check in chat, use `/flightcheck WD-RUN-001`.
For the local litmus report, explicitly request the local runner or run the
CLI from the maker-kit directory:

```powershell
python scripts/flightcheck/cli.py --checkpoint WD-RUN-001
```

For the same focused check through the Windows standalone script (no manual
Python invocation):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1))) -Checkpoint WD-RUN-001
```

Omit `-Checkpoint` for the full suite. The focused Workday report is saved to
`workspace\flightcheck\workday-litmus\report.html`, separately from the full
report. Supporting prerequisites still run to verify the selected target.

This reads recent Workday flow history. If there is no recent response to
inspect, the report guides you through a read-only question in the Copilot
Studio Test pane and a rerun. A passed observation is not a guarantee that
every employee scenario works.

For the detailed check inventory, coverage limits and contributor guidance,
see the [FlightCheck validation matrix](src/reference/ess-docs/flightcheck/validation-matrix.md#da-maker-diagnostic-scope).
For help with a finding, see the
[remediation guide](src/reference/ess-docs/flightcheck/remediation-guide.md).
Legacy/custom-engine documentation is available on
[`main-ca`](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/tree/main-ca).

---

## Supported scenarios

This toolkit is designed for:

- **Planning ESS rollouts before environment setup**, with grounded scenarios,
  dependency-ordered tasks, role ownership, and shared progress
- **Connecting to an existing editable DA Dev agent**
- **Listing, enabling, and disabling ISV-based topic sets on the selected agent**
- **Authoring supported Copilot Studio components locally**
- **Generating evaluation files**
- **Local validation** via `/flightcheck`, `/scan`, and `/review`
- **Browser-driving the currently deployed agent for runtime observation**

## Unsupported scenarios

This toolkit does NOT:

- Replace Copilot Studio's own validation, evaluation, or runtime safety controls
- Provide hosted runtime, SLAs, or ongoing operations for the agents you build
- Manage cross-tenant or cross-environment promotion (no built-in CI/CD for Copilot Studio)
- Ship a production-ready packaged agent — you are authoring components in your own tenant
- Provision arbitrary product extensions or create connector credentials on the maker's behalf
- Provide official Microsoft support beyond what is described in [SUPPORT.md](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/blob/main/SUPPORT.md)

---

## Integrations

Run `/connect` to choose an available integration, or start Workday directly
with `/connect workday` or `/connect-workday`.

### Workday (HCM / Payroll / Absence)

Connect your agent to Workday for employee data, compensation, time off and org
lookups. For Declarative Agents, this release supports the **ESS HR Agent**.
Workday integration with the ESS IT Agent is not supported in this release.

The guided experience helps you:

- Prepare the agent's local workspace if needed, then continue the same
  connection request without asking you to restart.
- Share setup workbooks with your Microsoft Entra and Workday administrators
  and check their completed responses.
- Install or verify the Workday package, guide you through connection and
  sharing settings, and apply approved runtime configuration.
- Complete a signed-in end-to-end Workday scenario in the Copilot Studio Test
  pane before finishing the connection.

The skill explains the access needed at each stage and saves your progress.
Administrators make the Entra and Workday changes; the kit does not create
connector credentials for you. DA Workday uses employee sign-in through
Microsoft Entra ID and does not require ISU service accounts.

FlightCheck readiness checks run at the relevant stages. Settings that cannot
be verified automatically require maker or administrator confirmation.

**Test and Production:** Promote the agent using your organization's approved
process, then return to `/connect workday` for the promoted target. The skill
reuses verified administrator setup and guides the remaining connections,
permissions, sharing and maker validation for that target. Topic enabling and
content changes happen only in Development; Test and Production verify the
promoted content without changing it.

Connecting Workday does not publish or promote the agent. See the
[Workday walkthrough](src/skills/connect/workday/SKILL.md) for the guided
procedure and the [runtime authorization guide](scripts/alm/README.md) for
administrator details. Custom-engine Workday guidance is maintained on
[`main-ca`](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/tree/main-ca).

### ServiceNow (HRSD / ITSM)

Connect your agent to ServiceNow for HR cases (HRSD) or IT tickets (ITSM). For
Declarative Agents, this release supports the **ESS DA HR** and **ESS DA IT**
agents. Run `/connect servicenow` to start. Connect shows the supported
ServiceNow agents, lets you pick one or paste its Copilot Studio link, and
resumes the saved progress for the selected agent.

Before you start:

- Open the `solutions/ess-maker-skills` folder in VS Code and start a **new**
  Copilot chat.
- Sign in with the Microsoft work account that can access the target Power
  Platform environment and agent. This is separate from your GitHub Copilot
  sign-in; see
  [Authentication prompts](../../setup/README.md#authentication-prompts).
- You do not need to run `/setup` first. If the workspace or the agent is not
  prepared yet, Connect hands off to Setup automatically, then returns to the
  ServiceNow connection without Setup's final summary or menu. `/setup` itself
  is unchanged.
- If VS Code asks to approve local commands, you can select **Allow all** for
  the chat session to avoid repeated prompts. These approvals do not grant
  Power Platform access.

The guided experience helps you:

- Share requests with your Microsoft Entra and ServiceNow administrators and
  check their confirmations. Administrators make those changes; the kit does
  not create Entra applications or ServiceNow sign-in objects for you.
- Create the ServiceNow connection in Copilot Studio and verify that it is
  connected and used by the agent.
- Review and enable the ServiceNow topics, and save the employee portal URL.
  The skill asks for the full portal URL, never assumes a path such as `/sp` or
  `/esc`, and asks you to confirm it before saving anything.
- Run a real request in the Copilot Studio Test pane (for example, "Show my
  open HR cases" or "Show my open IT tickets"), then tell the skill what it
  returned: the expected results, an empty result, an error, or finish without
  testing. Your answer decides pass, fail or untested; an empty result never
  counts as a pass.

Settings without a reliable DA-scoped API require explicit maker or
administrator confirmation. These items are reported as human-verified
("Confirmed by the administrator", "Confirmed by the Maker") rather than as
passing Connect checks.

**Test and Production:** Test and Production are read-only for topics and the
portal URL. Publish the Dev agent, deploy it to Test using your organization's
approved process, copy the Test agent's Copilot Studio link, and paste it into
`/connect servicenow`. The skill reuses verified administrator setup from Dev
where it applies, checks that environment's own connection, topics and portal
URL, and asks you to confirm with a Test pane request. If something needs a
fix, change it in Dev, publish again, deploy again, then tell the skill
"Done". Production is a separate run with the Prod agent link.

Connecting ServiceNow does not publish or promote the agent. See the
[ServiceNow walkthrough](src/skills/connect/servicenow/entry.md) for the guided
procedure, the [HR](src/skills/connect/servicenow-da-hrsd/SKILL.md) and
[IT](src/skills/connect/servicenow-da-itsm/SKILL.md) Dev lifecycles, and the
[Test and Production guide](src/skills/connect/servicenow/realms.md).

### Developer integration tools

The repository also includes [Workday](src/mcp/workday/) and
[ServiceNow](src/mcp/servicenow/) MCP tools for separate development tasks.
These are not required by the guided DA Workday connection.

**Local FlightCheck service development only:** In a private development
checkout, change only `mcpServers.FlightCheckService.url` in
[.mcp.json](.mcp.json) to your local WeveNova HTTPS endpoint ending in
`/weveb2/mcp/flightCheck`. Restart **FlightCheckService** from
**MCP: List Servers** and verify the address before signing in. Restore the
production URL and restart the server when finished. Never commit the override
or add a second server. Selecting `local` in FlightCheck runs Python instead.

### Planner and WorkIQ MCP Servers

Planner prepares the solution's `.vscode/mcp.json` from the committed
`.vscode/mcp.defaults.json`, preserving custom server entries. Configuration
alone does not approve shared access or share a plan.

| Server           | Purpose                                                                                         | Requirements                                                                                               |
| ---------------- | ----------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `ess-planner`    | Read and update shared plans, tasks, and role attestations through the WeveNova planner service | Host trust approval, Microsoft sign-in, and shared-plan access                                             |
| `workiq-preview` | Resolve people when the tenant blocks the normal directory lookup                               | Node.js with `npx`, Microsoft 365 Copilot, and WorkIQ access; the workspace pins `@microsoft/workiq@1.0.0` |

Person resolution first uses Microsoft Graph's `User.ReadBasic.All` permission.
If tenant policy prevents that sign-in or consent, the guided flow can use
WorkIQ as a fallback and still confirms the person before assigning them.
WorkIQ is not needed for local drafting. You can keep a draft local without
approving shared access; shared saves and assignments require the planner service.

---

## Getting Started

### Prerequisites

- [VS Code](https://code.visualstudio.com/) (latest version)
- [GitHub Copilot](https://marketplace.visualstudio.com/items?itemName=GitHub.copilot-chat) extension (with an active subscription)
- Python and the kit's [script dependencies](scripts/requirements.txt), installed by the one-shot installer
- Compatible Power Platform CLI (PAC) for automated Workday package installation, provisioned and checked by the full one-shot installer or Codespace. Existing managed copies are preserved; review any installation warnings. See [PAC installation and recovery](../../setup/README.md#power-platform-cli-pac) for SDK/runtime needs, effective executable checks, and VS Code restart guidance.
- Access to a Power Platform environment with an editable DA Dev agent
- Permission to open that agent in Copilot Studio

Local rollout planning needs no existing environment or deployed agent. See
[Planner and WorkIQ MCP Servers](#planner-and-workiq-mcp-servers) for the
additional requirements for sharing plans and resolving owners.

### Recommended Models

This kit relies on structured instructions and multi-step tool use. Not all models handle this reliably. Behaviors below were observed during kit development; results may change as models are updated.

The solution's `.vscode/settings.json` keeps thinking and grouped tool activity
collapsed and disables the experimental persistent-progress display. These are
display defaults only: they do not change the selected model, reasoning effort,
or token usage, and do not hide approval prompts or every file/tool affordance.
Open `solutions/ess-maker-skills` as the workspace to use them; adjust the
workspace settings if you prefer the expanded display. Older VS Code versions
may not support these experimental settings.

**Last tested:** 2026-05-04

| Model                 | Status             | Notes                                                                             |
| --------------------- | ------------------ | --------------------------------------------------------------------------------- |
| **Claude Sonnet 4.6** | ✅ Recommended     | Reliable tool use, follows multi-step instructions accurately                     |
| **Claude Opus 4.6**   | ✅ Recommended     | Reliable tool use, follows multi-step instructions accurately                     |
| **Codex 5.4 Medium**  | ✅ Recommended     | Successfully handles MCP tool detection and setup flows                           |
| **GPT-4o**            | ⚠️ Not recommended | Fails to detect MCP tools reliably, struggles with multi-step setup flows         |
| **GPT-4.1**           | ⚠️ Not recommended | Unreliable string substitution, fails MCP tool detection, produces malformed URLs |
| **GPT 5.4**           | ⚠️ Not recommended | Unreliable MCP tool detection, inconsistent multi-step instruction following      |
| **Codex 5.3 High**    | ⚠️ Not recommended | Inconsistent MCP tool detection, unreliable multi-step setup flows                |
| **Codex 5.3**         | ⚠️ Not recommended | Inconsistent MCP tool detection, false negatives on server connectivity           |
| **Codex 5.3 Medium**  | ⚠️ Not recommended | Fails MCP tool detection, insufficient reasoning for multi-step setup flows       |
| **Claude Sonnet 4**   | ⚠️ Not recommended | Fails MCP tool detection, insufficient reasoning for multi-step setup flows       |

### Quick Start

**Option A: One-shot Windows installer** (installs VS Code, Python, Git, and everything else):

```powershell
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap.ps1)
```

**Option B: GitHub Codespaces** (no local install — runs in your browser; [60 free hours/month](https://github.com/features/codespaces#pricing)):

👉 [**Create Codespace**](https://github.com/codespaces/new?repo=microsoft/Employee-Self-Service-Agent-Developer-Kit&ref=main&devcontainer_path=.devcontainer%2Fdevcontainer.json)

Select the 2-core machine type. Once it starts, open `solutions/ess-maker-skills` (File → Open Folder) and run `/setup` in Copilot Chat.

**Option C: Manual setup** — clone the repo and open `solutions/ess-maker-skills` in VS Code yourself.

Then **run `/setup`** in GitHub Copilot Chat to configure your environment. To
plan your rollout before connecting an agent, choose **Plan my ESS rollout
first** when setup offers it, or run **`/planner`** directly.

---

## Available Commands

| Command                     | What it does                                                                                                  |
| --------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `/setup`                    | Connect this workspace to an existing editable DA Dev agent                                                   |
| `/planner`                  | Create, import, edit, share, activate, and track an ESS rollout plan; view assigned tasks                     |
| `/roles`                    | Attest who holds a rollout role on a shared plan; list or revoke attestations                                 |
| `/discover`                 | Inventory tenant environments, agents, and integrations to ground the rollout in actual configuration         |
| `/landing-page`             | Configure landing-page branding and content                                                                   |
| `/org-announcements`        | Create and manage announcements for the selected ESS agent                                                    |
| `/connect`                  | Choose an available integration                                                                               |
| `/connect-workday`          | Connect the ESS HR agent to Workday                                                                           |
| `/manage-topics`            | List current ISV topic-set states, or review and approve enabling or disabling sets                           |
| `/topic-actions`            | Compatibility alias for `/manage-topics`                                                                      |
| `/create`                   | Draft and approve a topic save, or separately author evaluation sets; flow authoring is outside ADK           |
| `/update`                   | Read and approve a mapped topic save, or separately edit evaluation sets                                      |
| `/delete`                   | Review and approve a selected Dev topic deletion, stage it locally, or discard a never-pushed local draft     |
| `/scan`                     | Scan your agent for compile errors and fix them                                                               |
| `/review`                   | Review local topics or evaluation test sets tagged for review                                                 |
| `/evaluate`                 | Generate evaluation test sets for your agent                                                                  |
| `/run`                      | Prepare and run selected evaluation sets, or inspect history and results                                      |
| `/test`                     | Use installed bounded saved-topic testing when compatible and ready; otherwise report acceptance pending      |
| `/flightcheck`              | Check the selected agent's setup and show what needs attention                                                |
| `/push`                     | Inspect pending changes and compose selected topic, instruction, and evaluation saves with separate approvals |
| `/backup-template-configs`  | Capture hybrid Workday reference-data template configs before an extension update                             |
| `/restore-template-configs` | Restore hybrid Workday reference-data template configs after an extension update                              |
| `/menu`                     | See all available commands                                                                                    |

You can also describe what you want in plain English — the agent will figure out the right approach.

---

## How It Works

Start with `/planner` when rollout scope or ownership is not settled. It saves
the plan and hands ready work to the existing setup and authoring experience
below; presenting a plan does not execute its tasks.

For local authoring:

```text
You describe what you need
        ↓
GitHub Copilot reads the kit's reference docs and templates
        ↓
The agent drafts topic YAML or separately requested evaluation cases
        ↓
Files are written to your local agent folder
        ↓
Review and approve a supported save, then inspect its verified outcome
```

## Repository Structure

```text
solutions/ess-maker-skills/
  .github/             Per-solution copilot-instructions and prompt files
  .vscode/             VS Code workspace settings + recommended extensions
  scripts/             Python automation: setup, checkpoints, local checks, flightcheck/, planner/, roles/
  src/
    reference/         ESS docs, integration guides, customization patterns
    skills/            Step-by-step instructions the agent follows for each command
    mcp/               Workday, ServiceNow, and shared planner/config MCP servers
    templates/         Starting points for topics and workflows
  workspace/           Your files (gitignored): agents/, tests/, flightcheck/history/, plan/
  .local/              Kit-internal state (gitignored): .baseline/, .checkpoints/,
                       .token_cache.bin, .component-map.json, config.json
```

`workspace/` and `.local/` scaffold dirs are committed (just `.gitkeep` files); contents are gitignored. Reference samples (topic YAMLs, template configs, evaluation test sets) live at the repo root in [`samples/`](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/tree/main/samples), peer to `solutions/`.

## Telemetry & Privacy

The ADK collects **pseudonymous** usage telemetry to help us understand which
capabilities are used and where they fail, so we can improve the product. It is
**enabled by default**; you can opt out at any time (see below).

**What is collected**

- A random **instance ID** (a GUID generated per installation) — used to count
  active installs and DAU/WAU/MAU. It is **not** tied to your identity.
- Your **tenant ID** (the Entra tenant GUID) — identifies the enterprise tenant,
  not an individual user.
- The **tenant display name** (organization display name for that tenant ID) —
  resolved best-effort via a Microsoft Graph lookup on the auth path. Tries
  `/organization` under `Organization.Read.All` (silent) first; if that isn't
  admin-consented, falls back to `/me?$select=companyName`, which reads the
  **signed-in user's Entra profile `companyName` attribute** (a user-profile
  field, not tenant metadata — enterprise admins routinely populate it with the
  tenant display name, so it is a useful label when the authoritative
  `/organization` call is blocked). This is org-level Organization Identifiable
  Information (OII), not a personal identifier. Left blank when neither call
  succeeds silently. See
  [Service dependencies](../../CONTRIBUTING.md#service-dependencies) for the
  Graph call details.
- A derived **tenant class** (`internal`, `customer`, or `unknown`) — a coarse,
  three-value flag computed from the tenant ID so we can report Microsoft-internal
  dogfood usage separately from external customer usage. It is non-identifying and
  lower sensitivity than the tenant ID it is derived from.
- Non-identifying context: ADK version, surface, session ID, event name, and
  per-event enums/metrics (e.g. FlightCheck verdicts, durations, check categories).
- A short **toolkit git SHA** (7-char) and a **toolkit branch classification** —
  System Metadata that lets us distinguish "install is on latest bits" from
  "install is on an older tree at the same extension version". The SHA is
  validated as hex before emission (non-SHA overrides become `unknown`). The
  branch is collapsed to a **bounded set** — one of `main`, `main-ca`, `detached`,
  `other`, or `unknown` — so raw branch names (which could otherwise carry
  personal / customer labels) are never emitted.
- Scrubbed, non-sensitive **error categories** when something fails.
- For unhandled exceptions in supported **DA scripts**, a fixed script/module
  identifier, numeric source line, random error-event ID, and a bounded error
  code/category with a developer-authored diagnostic sentence. The original
  exception message, traceback text, source text, paths, arguments, and locals
  are **not emitted**. See the [investigation queries](scripts/telemetry_queries.kql).
- Bounded **Connect lifecycle transitions** for instrumented providers:
  connector, lifecycle event, broad phase, outcome, duration, retry/resume
  counts, blocker category, bounded remediation/checkpoint ID, correlation ID,
  and agent ID. ServiceNow HRSD/ITSM project their persisted phase transitions
  through the same fail-open event and transport as Workday; nested
  FlightCheck checkpoints remain excluded from lifecycle capability counts.
- During **installation**, the one-shot installers (which run before Python is
  available) emit the same kind of event natively from PowerShell/bash: an
  install **start**, **per-step** progress, and a **completion**
  (`success` / `failure` / `cancelled`) carrying the installer variant
  (ADK or FlightCheck — the ADK-lite installer is not instrumented), platform,
  which step failed, and a scrubbed
  error category. This measures setup reliability. It is fail-open (a telemetry
  problem never breaks your install) and honors the same opt-out below.

**What is _not_ collected**

- No developer, user, or account identifier (no AAD OID, email, or name).
- No agent content, prompts, credentials, file contents, or personal data.
- No Connect tokens, employee values, prompt/response text, instance URLs,
  workbook content, connection secrets, or full lifecycle-state documents.

**How to opt out**

Run from the `solutions/ess-maker-skills` directory:

```bash
python scripts/adk_telemetry.py off      # disable telemetry
python scripts/adk_telemetry.py on       # re-enable telemetry
python scripts/adk_telemetry.py status   # show current setting
```

You can also set an environment variable, which takes precedence over the
config file. Syntax varies by shell:

```bash
# bash / zsh — one-shot inline, current session, or persistent in ~/.bashrc:
ESS_ADK_TELEMETRY=off python scripts/adk_telemetry.py status
export ESS_ADK_TELEMETRY=off
```

```powershell
# PowerShell — current session (add to $PROFILE to persist):
$env:ESS_ADK_TELEMETRY = "off"
```

```cmd
:: cmd.exe — current session; use `setx` to persist across new shells:
set ESS_ADK_TELEMETRY=off
```

**Storage, retention & deletion**

- Your preference is stored per-machine in `~/.adk/config`. Delete that file to
  reset to the default (enabled).
- Opting out stops all future collection immediately; it does not delete data
  already collected.
- Collected telemetry is retained for at most **30 days**.
- For full details and data-deletion requests, see
  [https://aka.ms/adk-telemetry](https://aka.ms/adk-telemetry).

---

## Contributing

See the repository [Contributing Guide](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/blob/main/CONTRIBUTING.md) for the contribution model, the Microsoft CLA process, security maintenance commitments, scope policy, and validation guide.

## License

This project is licensed under the [MIT License](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/blob/main/LICENSE).

## Trademarks

This project may contain trademarks or logos for projects, products, or services. Authorized use of Microsoft trademarks or logos is subject to and must follow [Microsoft's Trademark & Brand Guidelines](https://www.microsoft.com/en-us/legal/intellectualproperty/trademarks/usage/general). Use of Microsoft trademarks or logos in modified versions of this project must not cause confusion or imply Microsoft sponsorship. Any use of third-party trademarks or logos are subject to those third-party's policies.
