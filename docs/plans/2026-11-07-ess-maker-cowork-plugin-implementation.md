# Implementation Plan: ESS Maker Skills in the Cowork Plugin Architecture

Design reference: `docs/plans/2026-11-07-ess-maker-cowork-plugin-design.md`
Diagram: `docs/plans/assets/2026-11-07-ess-maker-shared-gateway-architecture.html`

Scope spans three repos/worktrees:

- **Employee-Self-Service-Agent-Developer-Kit** — source of the 31 `ess-maker-skills` (`solutions/ess-maker-skills/`), unchanged; this plan only *packages* them, never edits their content.
- **Employee-Self-Service-Agent-Developer-Kit-coworkplugin** worktree (`users/rarame/Coworkplugin`) — new `tools/ess-maker-plugin/` alongside the existing `tools/ess-cowork-plugin/`.
- **ESSVivaCopilot-ess-mcp-gateway** worktree (`users/rarame/ess-mcp-gateway`) — extends the existing `EssMcpGateway` package with maker tools, auth, and workspace storage.

Explicitly out of scope for this plan: `run_eval` and any other long-running operation (Section 11 of the design) — fast-follow, separate plan later.

## Phase 1 — Confirm the real Dataverse/Power Platform auth surface

Before writing any gateway code, resolve what the design doc flagged as "to be confirmed, not guessed":

1. Read `solutions/ess-maker-skills/scripts/agentbuilder.py`'s MSAL config (`CLIENT_ID`, `RING_CONFIG`, scopes) in full to extract the exact resource/scope string(s) the scripts currently authenticate against.
2. Confirm whether `push.py`'s Dataverse calls (`update_record`, `create_record`, `dataverse_get` in `auth.py`) use the same scope or a different one (Dataverse Web API vs. Power Platform admin API may be separate resources).
3. Register the new delegated permission(s) on the existing shared Entra app registration (`a2388eb3-7d20-43c8-a8b7-fcd02fe3b19f`), get tenant admin consent — same process already done for `WorkIQAgent.Ask`.
4. Spike: confirm an OBO exchange against this new scope actually succeeds end-to-end against a *test* Dataverse/Power Platform environment, before touching any real tenant data.

## Phase 2 — Maker Workspace Store

1. Provision an Azure Files share in `copilot-credits-rg` (or wherever this project's maker-tooling infra lands — confirm resource group with whoever owns Azure subscription decisions, same as was done for the runtime gateway).
2. Define the mount/path convention: `/<share>/<maker-object-id>/<agent-project>/` containing `template-configs/`, `workflows/`, `.component-map.json`, `.baseline/`, `.checkpoints/<N>/` — identical shape to today's local `agent.folder`.
3. Build a small `workspace.py` module in the gateway: given a maker's object ID (from the OBO token) and a project name, resolve/create the mounted path. No cross-maker path ever reachable from a tool-call parameter — always server-derived, per the design's Section 9 safety principle.
4. Unit tests: path resolution, creation-on-first-use, no path traversal possible from project-name input.

## Phase 3 — Wrap the scripts as MCP tools

1. Add `maker_adapter.py` to `EssMcpGateway/ess_mcp_gateway/`, one thin wrapper per script entry point, redirecting each script's file I/O to the Phase 2 workspace path instead of a hardcoded local `agent.folder`. Scripts' internal logic is not rewritten — only the path input changes.
2. Add one MCP tool class per real operation (narrow, not a single passthrough), covering at minimum:
   - `checkpoint_create`, `checkpoint_restore` (wraps `checkpoint.py`)
   - `push_changes` (wraps `push.py`)
   - `run_foundation_setup`
   - `connect_source`, `connect_workday` (wraps `workday_connect.py`)
   - `create_topic`, `update_topic`, `delete_topic`
   - `create_workflow`, `update_workflow`, `delete_workflow`
   - `run_flightcheck`, `run_troubleshoot`, `run_analytics`
   - `evaluations_validate` (the non-long-running eval operations only — not `run_eval`)
3. Annotate each per Section 9: `destructiveHint: true` on anything that calls `push.py`/`checkpoint_restore`/connector or topic/workflow mutation; `readOnlyHint: true` on flightcheck/troubleshoot/analytics/validate.
4. Register all new tools in `app.py`'s tool registry alongside the existing `ask_employee_self_service`, each using `maker_adapter.py`'s OBO scope rather than `workiq_adapter.py`'s.
5. Unit tests per tool: input validation, correct annotation metadata, correct scope selection, error surfacing (no silent fallback) — matching the existing `test_tool.py`/`test_workiq_adapter.py` pattern.

## Phase 4 — ESS Maker Cowork Plugin package

1. Scaffold `tools/ess-maker-plugin/` in the Coworkplugin worktree: `manifest.json` (v1.29, URL-only connector, same pattern as `tools/ess-cowork-plugin/`), `color.png`/`outline.png`.
2. Copy all 31 `ess-maker-skills` `SKILL.md` files (and their reference/script subfolders where the Agent-Skills format allows companion files) from `solutions/ess-maker-skills/src/skills/` into `tools/ess-maker-plugin/skills/`, unmodified.
3. Connector points at the same shared gateway URL as the runtime plugin, but is its own separate Teams Developer Portal OAuth client registration (new `referenceId`), per the design's Section 8 — same underlying Entra app, different Cowork plugin manifest.
4. Validate and sideload via the same `atk install --scope Personal` path already proven for the runtime plugin.

## Phase 5 — Integration & security review

1. End-to-end test: a maker asks Cowork to run `foundation-setup`, `connect`, create a topic, checkpoint, and push — confirm workspace state persists correctly across separate Cowork turns/sessions (not just within one conversation).
2. Confirm mutating tools genuinely prompt for confirmation in the Cowork UI before executing (per Section 9's annotation contract).
3. Adversarial: attempt to pass a crafted project/path parameter to see if another maker's workspace is reachable — must fail.
4. Security review sign-off (new Dataverse/Power Platform permission scope, shared-gateway blast-radius tradeoff explicitly accepted per design Section 6.1) before wider rollout.

## Open items to confirm before coding

- Exact Dataverse/Power Platform scope string(s) `agentbuilder.py`/`push.py` require (Phase 1).
- Azure resource group/subscription for the new Azure Files share.
- Whether all 31 skills' companion files (scripts/reference docs beyond `SKILL.md` itself) fit within Cowork's per-skill companion-file limits (20 files / 5 MB each / 10 MB total per skill, per the Cowork plugin-development doc) — `foundation-setup` and `landing-page-config` are the largest skills and should be checked first.
- Confirmation UX: does Cowork's confirmation prompt give enough context for a maker to understand what a `push_changes` call will actually change before approving it, or does the tool response need a structured "preview" step first.
