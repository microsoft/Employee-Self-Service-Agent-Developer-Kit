# Implementation Plan: ESS Eval Cowork Plugin

Design reference: `docs/plans/2026-11-10-ess-eval-cowork-plugin-design.md`

Scope spans the same two repos/worktrees as the prior two plugins:

- **ESSVivaCopilot-ess-mcp-gateway** worktree (`users/rarame/ess-mcp-gateway`) — extends the shared `EssMcpGateway` package with eval-run tools, the Power Platform testsets client, the LLM-judge grading step, and the Eval Run Store.
- **Employee-Self-Service-Agent-Developer-Kit-coworkplugin** worktree (`users/rarame/Coworkplugin`) — new `tools/ess-eval-plugin/` alongside the existing runtime and (planned) maker plugins.

Explicitly out of scope: anything already out of scope per the design (Section 5) — no changes to Copilot Studio's own eval authoring, no general-purpose pluggable rubric system, no custom A2A extension to add tool-trace support.

## Phase 1 — Resolve the open items before writing code (RESOLVED)

1. **Power Platform testsets/testruns scope — confirmed.** `evaluation_runs.py` routes every testsets/testruns call through `PowerPlatformClient` (`flightcheck/powerplatform_client.py`), which authenticates with scope `{audience}/.default` where `audience` resolves to the Power Platform API host (`api.powerplatform.com`, ring-dependent per `RING_CONFIG`), calling `/copilotstudio/environments/{environment_id}/...` paths. **This is a distinct resource from the Dataverse `{env_url}/user_impersonation` scope** the maker-plugin design uses for `push.py`/`checkpoint.py` — the eval plugin needs its **own** OBO scope on the shared Entra app registration, with its own tenant admin consent, not a reuse of the maker plugin's Dataverse permission.
2. **Eval Run Store — decided: Azure Files, colocated with the Maker Workspace Store.** New subfolder per maker, alongside `template-configs/`, `.baseline/`, etc. (reuses existing infra rather than standing up a second storage type).
3. **Judge model — decided: reuse whatever model is already available to this gateway's infrastructure** for other LLM-involving work, rather than introduce a new model dependency. Concrete model identity to confirm against actual available infra during Phase 5.
4. **`start_eval_run` confirmation UX — still open**, deferred to implementation-time product judgment (Phase 6), not blocking earlier phases.

## Phase 2 — Power Platform testsets client + eval fetching

1. Add a thin client to `EssMcpGateway/ess_mcp_gateway/` (e.g. `eval_sets_client.py`) wrapping the Power Platform `testsets`/`testruns` API calls via the confirmed `{api.powerplatform.com-or-ring-variant}/.default` scope, reusing the auth pattern confirmed in Phase 1 rather than reimplementing `evaluation_runs.py`'s logic from scratch. Register this scope on the shared Entra app registration and get tenant admin consent before any live calls.
2. Add the `list_eval_sets` MCP tool: lists available curated test sets, `readOnlyHint: true`.
3. Unit tests: response parsing, error handling when the Power Platform API is unreachable or returns an unexpected shape — no silent fallback, matching the existing design principle.

## Phase 3 — Eval Run Store + async job tools

1. Implement the Azure Files-backed store (per Phase 1's decision) as a new subfolder convention alongside the Maker Workspace Store, scoped per maker identity (Entra object ID from the OBO token) — same no-cross-maker-visibility principle as the Maker Workspace Store.
2. Implement `start_eval_run`: validates the test-set selection, creates a run record (`status: "running"`), kicks off processing (likely as a background task within the gateway process, or a queued job — concrete mechanism to confirm during implementation since this affects how "kicks off server-side" is actually realized under aiohttp's request/response model), returns `run_id` immediately.
3. Implement `check_eval_run_status`: given a `run_id` scoped to the calling maker, returns progress or full results once complete.
4. Unit tests: run creation, status transitions, cross-maker isolation (a `run_id` from one maker's token must 404/unauthorized for another's).

## Phase 4 — A2A response capture

1. Extend the eval-run processing path to call `EssAgentClient.ask()` per eval case (unmodified method), but capture and persist the **full** A2A result (not just the flattened text `_extract_answer_text` already returns) — likely requires a small new method or parameter on `EssAgentClient` returning the raw `result` dict alongside (or instead of) the flattened string, specifically for this caller, without changing the existing runtime tool's behavior.
2. Unit tests: confirm the runtime tool's existing behavior/tests are unaffected by this addition.

## Phase 5 — LLM-judge grading step

1. Add a grading module (e.g. `rubric_grader.py`) that takes the rubric document (stored as a repo asset, versioned alongside the gateway code so rubric updates are tracked), the eval case's question/context, and the captured A2A response, and produces the rubric's documented finding schema.
2. Implement the "tool trace unavailable → not_observable" rule explicitly and unconditionally for every checklist item listing tool trace as an evidence layer, per the design's Section 8/9 — this must not be left to the judge LLM's own discretion to notice or forget.
3. Implement the "one primary check per root defect" aggregation rule from the design's Section 9, rather than letting the judge multiply penalties across overlapping checks.
4. Unit tests: schema validation of judge output against the rubric's documented fields; the not_observable rule enforced regardless of what the judge LLM's raw output says.
5. **Calibration tests** (design Section 12): hand-labeled fixture responses — at minimum one clear pass, one clear fail per critical-gate category (material misinformation, fabricated evidence/outcome, unauthorized disclosure/action, reserved determination, safeguarding breach) — confirm the grading step's output matches expected outcome/gate before trusting it on real eval runs.

## Phase 6 — ESS Eval Cowork Plugin package

1. Scaffold `tools/ess-eval-plugin/` (manifest v1.29, URL-only connector, same pattern as the other two plugins).
2. Write the plugin's skill(s) describing the eval-run workflow in Cowork terms (how to pick a test set, start a run, check on it later) — narrower in scope than the 31 ess-maker-skills, likely 1-2 skill files.
3. Own Teams Developer Portal OAuth client registration (new `referenceId`), same shared Entra app registration as the other two plugins.
4. Validate and sideload via the same `atk install --scope Personal` path already proven twice.

## Phase 7 — Integration & security review

1. End-to-end test: list eval sets, start a run against a small real curated test set, confirm `check_eval_run_status` correctly reports progress and final results across separate Cowork turns.
2. Confirm grading findings for at least one real eval case are sane against manual review, not just schema-valid.
3. Security review: Power Platform testsets API scope/consent, cross-maker run isolation, cost controls on `start_eval_run` (a maker accidentally running every test set repeatedly shouldn't be unbounded) before wider rollout.
