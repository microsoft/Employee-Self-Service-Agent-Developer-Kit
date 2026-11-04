# Implementation Plan: ESS Cowork Plugin + MCP Gateway

Design reference: `docs/plans/2026-11-04-ess-cowork-plugin-design.md`

Scope spans two repos:

- **Employee-Self-Service-Agent-Developer-Kit** (worktree `users/rarame/Coworkplugin`, branch `users/rarame/Coworkplugin`) — the Cowork plugin (skill + manifest + connector config).
- **ESSVivaCopilot** — the new ESS MCP Gateway service, deployed alongside the existing ESS Declarative Agent.

The gateway is a prerequisite for an end-to-end test of the plugin, so Phase 1 happens in ESSVivaCopilot before the plugin can be validated against a live tool call. The plugin's manifest/skill authoring can happen in parallel since it only depends on the gateway's contract (Section 12/13 of the design), not its implementation.

## Phase 1 — ESS MCP Gateway (ESSVivaCopilot)

1. **Scaffold the gateway service**
   - New folder, e.g. `sources/dev/tools/EssMcpGateway/` (or sibling to existing `tools/`), following the repo's existing service conventions.
   - Stand up a minimal MCP server (Streamable HTTP, JSON-RPC 2.0) supporting `initialize`, `tools/list`, `tools/call`.
2. **Work IQ adapter (Section 14)**
   - Implement `EssAgentClient` wrapping `WorkIQClientImpl.for_agent_id(...)`, validated against the actual Work IQ SDK version available in-tenant (names/signatures in the design are conceptual — confirm before coding).
   - Confirm delegated/OBO auth flow end-to-end against a test ESS agent ID (Work IQ Technical Spike, design Section 29 Phase 1).
3. **Tool implementation: `ask_employee_self_service` (Sections 11–16)**
   - Input validation, context-size limits, fixed server-side agent ID (never accepted as a parameter).
   - Response normalization matching the contract in Section 13; no fabricated fields.
4. **Auth & authorization (Sections 17–19)**
   - `OAuthPluginVault`-compatible auth surface for Cowork; delegated identity passthrough to Work IQ.
   - Tenant/user authorization checks before invoking Work IQ.
5. **Reliability & observability (Sections 22–26)**
   - Retry policy, timeouts, structured telemetry (no prompt/body/token logging by default).
6. **Tests**
   - Unit tests for validation, context construction, response parsing, error classification.
   - Integration tests against a dev/test ESS agent instance for auth, agent resolution, A2A invocation, timeouts.
7. **Dev environment deployment**
   - Deploy the gateway to a dev endpoint reachable over HTTPS (needed for plugin testing — devtunnel or an actual dev deployment).

## Phase 2 — Cowork Plugin (this repo, worktree `users/rarame/Coworkplugin`)

1. **Plugin scaffold**
   - `appPackage/manifest.json` (M365 Unified App Manifest), `color.png`/`outline.png` icons.
   - Decide manifest version (1.28 hand-authored vs. 1.29 via `wiqd`); prefer `wiqd plugin create` if the CLI is available, else hand-author per the design's package layout (Section 9).
2. **Skill: `skills/employee-self-service/SKILL.md` (Section 10)**
   - Author per the example guidance in the design: when to invoke, context minimization rules, response-handling rules, confirmation requirements.
3. **Connector config (`agentConnectors[]`)**
   - Point `mcpServerUrl` at the Phase 1 dev gateway endpoint.
   - Configure `authorization` (`OAuthPluginVault`, `referenceId` from an OAuth client registration — set usage to "Any Microsoft 365 Organization").
4. **Validate**
   - `wiqd plugin validate --mode deep` if using wiqd, else manual check against the validation rules in the design/doc (ASKILL-* codes, connector rules).
5. **Sideload & manual test**
   - `wiqd plugin provision` + `wiqd plugin share --scope users` (or `atk install` for a hand-assembled package).
   - Exercise: Cowork discovers the plugin, selects the ESS tool for a relevant HR/IT question, invokes it, and incorporates the response.

## Phase 3 — Integration & Security Review

1. End-to-end test per design Section 30 (discovery, correct tool selection, context minimization, citation preservation, consequential-action confirmation).
2. Adversarial tests: prompt injection via retrieved content, attempts to override the fixed agent ID, cross-tenant requests.
3. Security review sign-off (token delegation, least privilege, tenant isolation) before any wider sharing.

## Phase 4 — Pilot & Hardening

1. Share with a restricted pilot group (`wiqd plugin share --scope users`).
2. Track success metrics from design Section 33 (invocation success, latency, tool-selection precision, user correction rate).
3. Harden: dashboards, alerts, throttling, rollback procedure, before admin-center tenant-wide publish (Section 8 of the plugin-dev doc).

## Open items to confirm before coding

- Exact Work IQ SDK package/version available in ESSVivaCopilot's environment (design's Python sketch is illustrative only).
- Target manifest version (1.28 vs. 1.29) and whether `wiqd` CLI is available/approved for use.
- Where the ESS Agent's production agent ID is sourced from for gateway configuration.
- OAuth client registration process/ownership for the plugin's `authorization.referenceId`.
