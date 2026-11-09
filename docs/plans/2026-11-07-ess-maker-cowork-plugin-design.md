# Design: Incorporating ESS Maker Skills into the Cowork Plugin Architecture

## 1. Document Status

- **Status:** Proposed
- **Audience:** ESS platform engineering, Cowork plugin/gateway maintainers
- **Primary scenario:** A maker uses Copilot Cowork to author/operate ESS Declarative Agents (foundation setup, connectors, topics, workflows, template configs) using the same 31 `ess-maker-skills` that exist today as a local Agent Developer Kit (ADK) CLI tool.
- **Relationship to prior work:** Extends the existing ESS Cowork plugin + gateway (`docs/plans/2026-11-04-ess-cowork-plugin-design.md`, `docs/plans/2026-11-04-ess-cowork-plugin-implementation.md`) rather than replacing it.
- **Explicitly deferred:** long-running operations (`run_eval` and anything else that can exceed a single Cowork tool-call's response budget) are **out of scope for this doc** and tracked as a fast-follow (Section 11).

## 2. Executive Summary

This repo (`Employee-Self-Service-Agent-Developer-Kit`) *is* the ADK. Its agent-authoring tooling lives in `solutions/ess-maker-skills/src/skills/` — 31 `SKILL.md` files (foundation-setup, connect, topics, workflows, evaluations, analytics, troubleshoot, flightcheck, landing-page-config, instructions/curate-hr, instructions/curate-it, etc.), backed by `solutions/ess-maker-skills/scripts/` (`checkpoint.py`, `push.py`, `agentbuilder.py`, `eval_scenario.py`, `flow_run_inspect.py`, `workday_connect.py`, and more). Today these run as a local CLI against a maker's own machine: scripts persist state as plain files in a maker-owned `agent.folder` (`.component-map.json`, `.baseline/`, `.checkpoints/<N>/`, an MSAL token cache), and talk directly to Dataverse/Power Platform REST APIs. There is no git involvement anywhere — persistence is bespoke file-copy snapshotting, not version control.

The proposal: expose these same skills through a **second Cowork plugin** ("ESS Maker Plugin"), sharing the **same gateway service** already built for the runtime ESS employee-assistant plugin, rather than standing up an entirely separate service. The skills' `SKILL.md` files need no rewriting — they're already Agent-Skills-standard instruction files. What needs building is a backend: the scripts' local-file-based operations get wrapped as MCP tools, and their local working-directory state gets relocated to a new **Maker Workspace Store** (Azure Files) so it persists across Cowork sessions the same way it persists across local CLI invocations today.

## 3. Problem Statement

A maker using Copilot Cowork today has no way to run the ADK's agent-authoring workflows — they're a local Python CLI, invoked from a cloned repo on the maker's own machine, with state (checkpoints, component maps, template configs) living in that machine's filesystem. To make this available through Cowork, the same two boundaries this project already solved for the runtime ESS agent apply again: a plugin needs an executable connector (not just a skill), and Cowork's MCP connector model is stateless per-call — there is no "the maker's machine" to persist against anymore.

## 4. Goals

- Package all 31 `ess-maker-skills` as Cowork-compatible skills (no rewrite needed — they're already Agent-Skills-standard).
- Build the backend that makes each skill's underlying script operations (checkpoint, push, agentbuilder calls, connector setup, topic/workflow CRUD, template config edits) callable as MCP tools.
- Reuse the existing runtime ESS gateway deployment and its Entra app registration, rather than building and operating a second standalone service.
- Replace each maker's local `agent.folder` with a cloud-backed workspace that behaves the same way (same subdirectories, same checkpoint/baseline/component-map semantics) so the authoring workflow itself doesn't change shape.
- Preserve the existing design's safety posture: mutating operations require explicit confirmation, never execute silently.

## 5. Non-Goals

- Rewriting or restructuring the 31 skills' instructional content.
- Replacing Dataverse/Power Platform as the system of record — the scripts' actual API calls are unchanged, only *where* they run (gateway, not local machine) and *what* they operate on (cloud workspace, not local disk).
- Solving long-running operations (`run_eval`, and any other operation that can't complete inside one bounded tool call) — deferred to a fast-follow (Section 11).
- Multi-tenant hosting of the maker tooling — same single-tenant-per-deployment limitation already documented for the runtime gateway applies here too.
- Introducing git or any version-control system — none exists in the current tool, and this design doesn't add one. The existing bespoke checkpoint/baseline scheme is preserved as-is, just relocated.

## 6. Architecture

```
Maker → Copilot Cowork → ESS Maker Plugin (new) ─┐
                                                   ├─→ Shared ESS MCP Gateway → Maker Workspace Store (new, Azure Files)
Employee → Copilot Cowork → ESS Runtime Plugin ──┘         │                  → Dataverse / Power Platform APIs
                                                             └→ Work IQ A2A → ESS Agent (HR)
```

- **ESS Maker Plugin** (new Cowork plugin package, alongside the existing `tools/ess-cowork-plugin/`): bundles all 31 `ess-maker-skills` `SKILL.md` files unmodified under `agentSkills[]`, plus a connector pointing at the shared gateway.
- **ESS Runtime Plugin** (existing, unchanged): the employee-facing `ask_employee_self_service` tool.
- **Shared ESS MCP Gateway** (existing service, extended): the same `app.py`/`protocol.py` JSON-RPC dispatch gains a second family of tool handlers alongside the existing `ask_employee_self_service`. One deployment, one `/mcp` endpoint, one Entra app registration.
- **Maker Workspace Store** (new): Azure Files, mounted by the gateway, standing in for each maker's local `agent.folder`.
- **Dataverse / Power Platform APIs** (existing, unchanged target): what `push.py`/`agentbuilder.py`/etc. already call — only the caller moves (gateway, not local machine).

### 6.1 Why share the gateway rather than build a second one

Both tool families can use the same Entra app registration via OBO — a single app can hold multiple delegated permissions (`WorkIQAgent.Ask` for the runtime tool, a Dataverse/Power Platform scope for maker tools) and trade an inbound token for whichever downstream scope a given tool call needs. This avoids standing up and operating a second Azure App Service, second ACR image, second app registration, and second OAuthPluginVault registration — all of which this project already has direct, hard-won experience provisioning once.

**Accepted tradeoff:** blast radius. The runtime tool only reads and answers questions; several maker tools (`push`, checkpoint restore) mutate a tenant's live Dataverse agent configuration. Sharing one process means a flaw in either surface shares the same credentials and network path as the other. This is mitigated, not eliminated, by per-tool authorization checks and mandatory confirmation on mutating operations (Section 9) — not by physical separation.

## 7. Maker Workspace Store

- **Storage choice:** Azure Files, not Blob. The scripts do plain `shutil.copytree`/`shutil.rmtree`/`shutil.copy2` and `open()`-style file I/O expecting an ordinary mounted directory tree — Azure Files lets the gateway mount a maker's workspace as a normal filesystem path, so the scripts' internal logic doesn't need rewriting to a blob SDK.
- **Scoping:** one path per maker identity, keyed by the Entra object ID carried in the OBO token; one subfolder per agent/project underneath, mirroring today's `agent.folder` concept exactly.
- **Contents:** `template-configs/`, `workflows/`, topic `.mcs.yml` files, `.component-map.json`, `.baseline/`, `.checkpoints/<N>/` — unchanged structure. Only the *location* changes (cloud mount vs. local disk), not the shape.
- **Concurrency:** no distributed locking in v1 — Cowork tool calls from a single maker within one conversation are inherently sequential, and workspaces are strictly scoped per maker, so two makers can never contend for the same path.
- **Lifecycle:** no TTL or cleanup in v1. Checkpoints are meant to persist indefinitely across days (that's the entire point of the checkpoint/baseline mechanism) — storage cost/staleness management is an operational concern for later, not a functional requirement now.
- **What's explicitly removed:** the local MSAL token cache file (`.local/.agentbuilder_token_cache.bin`). That file is a credential artifact, not project state, and it's fully replaced by the gateway's own OBO flow — it must never be written into the shared workspace.

## 8. Auth

Two downstream scopes, one app registration, same per-request OBO pattern already built (`auth.py`'s `ObOTokenProvider`), just parameterized by which scope a given tool needs:

- **Leg A (Cowork → Gateway):** unchanged mechanism (`OAuthPluginVault`), same exposed scope (`access_as_user`) on the same Entra app, requested by both the runtime and maker Cowork plugins. The maker plugin needs its own Teams Developer Portal OAuth client registration (separate `referenceId`, since it's a distinct Cowork plugin manifest), even though it points at the same underlying app registration.
- **Leg B (Gateway → downstream API), runtime tools:** unchanged — `WorkIQAgent.Ask`, admin-consented, as already deployed.
- **Leg B (Gateway → downstream API), maker tools:** new delegated permission for whatever Dataverse/Power Platform API scope `agentbuilder.py`/`push.py` actually require (to be confirmed against the real API during implementation — the scripts currently authenticate via MSAL directly, so the exact scope string needs pulling from their existing auth config, not guessed). Requires its own one-time tenant admin consent, same process as `WorkIQAgent.Ask` was.
- The gateway selects which scope to request per tool call based on which tool was invoked — `maker_adapter.py`'s tools request the Dataverse/Power Platform scope; `workiq_adapter.py`'s tool is unchanged and keeps requesting `WorkIQAgent.Ask`.

## 9. Tool Design and Safety

- One MCP tool per script-level operation that today's local CLI exposes (not one giant passthrough tool) — mirrors the existing design's narrow-tool principle (`ask_employee_self_service` rather than `invoke_agent(agent_id)`). Concretely: `checkpoint_create`, `checkpoint_restore`, `push_changes`, `run_foundation_setup`, `connect_source` (and its `workday`-specific variant), `create_topic`, `update_topic`, `create_workflow`, etc. — one per real operation the 31 skills' scripts already perform.
- **Annotations:** every tool that mutates Dataverse/Power Platform state (`push_changes`, `checkpoint_restore`, anything under `connect/`, `topics/`, `workflows/`) is marked `destructiveHint: true` and `readOnlyHint: false`, per the MCP annotation contract Cowork already reads to decide whether to prompt for confirmation (`docs/plans/2026-11-04-ess-cowork-plugin-design.md` already documents this pattern for the existing connector). Read-only tools (`analytics`, `troubleshoot`, `flightcheck`, `evaluations/validate`) are marked `readOnlyHint: true` and auto-run without a confirmation prompt.
- **No silent fallback or guessing:** if a tool's underlying script fails, the real error (Dataverse API error body, filesystem error) is surfaced, not swallowed — same principle already applied in `workiq_adapter.py` (`HttpResponseError` carrying status + body, `TASK_STATE_FAILED` surfacing the agent's own message rather than returning blank).

## 10. Testing Strategy

- **Unit tests** per new tool: input validation, correct scope selection for OBO, response normalization — same shape as the existing `test_tool.py`/`test_workiq_adapter.py` suite.
- **Workspace store tests:** mount/read/write against a test Azure Files share (or a local filesystem substitute in unit tests, matching how `FakeHttpClient` substitutes for real HTTP today), verifying checkpoint/restore round-trips correctly relocate without changing on-disk shape.
- **Integration tests against a non-production Dataverse/Power Platform environment** before any mutating tool (`push_changes`, `checkpoint_restore`) is allowed to touch a real tenant — mirrors how the runtime gateway's OBO flow was validated against a real test tenant before going further.
- **Adversarial:** confirm a maker's workspace path can never be influenced by tool-call parameters (always derived server-side from the OBO token's object ID), same "never accept agent_id/path as a parameter" principle as the runtime design's Section 16.

## 11. Deferred: Long-Running Operations (Fast-Follow)

`run_eval` (and likely others — `flow_run_inspect`, bulk `flightcheck` runs) can take minutes, well past what a single Cowork MCP tool call can block on (the platform's own connector guidance targets well under a minute per call). Cowork's MCP connector contract gives no built-in long-running-job orchestration — each tool call is expected to complete and return within its own bounded window, the same constraint already designed around for Work IQ's `GetTask` polling.

The intended future pattern (not designed in detail here): a `start_*` tool that kicks off the job server-side and returns immediately with a job ID and status, plus a paired `check_*_status` tool Cowork can call on a later turn. Cowork's own agent planning may choose to follow up and re-check on its own (observed informally in testing), but that's model behavior, not a platform guarantee, so the gateway must track job state itself (status store, likely colocated with the Maker Workspace Store) regardless of whether Cowork happens to re-poll.

This is intentionally left as a fast-follow rather than designed now, so the rest of the maker-tooling surface isn't blocked on solving it.
