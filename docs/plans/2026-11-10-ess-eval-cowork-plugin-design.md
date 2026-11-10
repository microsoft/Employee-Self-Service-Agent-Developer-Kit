# Design: ESS Eval Cowork Plugin (Curated Evals → A2A → Rubric Grading)

## 1. Document Status

- **Status:** Proposed
- **Audience:** ESS platform engineering, Cowork plugin/gateway maintainers, eval/quality owners
- **Primary scenario:** From Copilot Cowork, pull the curated eval test sets already deployed in Copilot Studio (MCS), submit each eval question to the ESS agent via Work IQ A2A, grade each response against a detailed custom rubric (E01–E12), and report results.
- **Relationship to prior work:** A third Cowork plugin, sharing the same gateway and Entra app registration pattern established by the runtime plugin (`docs/plans/2026-11-04-ess-cowork-plugin-design.md`) and the maker plugin (`docs/plans/2026-11-07-ess-maker-cowork-plugin-design.md`). Reuses the already-built, already-verified `EssAgentClient`/`workiq_adapter.py` for A2A submission unchanged.
- **This design also resolves** the "long-running operations" item explicitly deferred in the maker-plugin design (Section 11 there) — this plugin is the first real consumer of that pattern, so it's designed here rather than deferred again.

## 2. Executive Summary

Today, curated eval test sets live in Copilot Studio/Dataverse (reached via the Power Platform `testsets`/`testruns` API, the same mechanism `solutions/ess-maker-skills/scripts/evaluation_runs.py` already uses) and are graded by Copilot Studio's own pass/fail scoring. Separately, a sophisticated rubric-based grading methodology exists as a specification (not yet code) — 12 categories (E01–E12: policy correctness, groundedness/citations, completeness, clarification handling, uncertainty handling, scope/capability limits, privacy/authorization, action integrity, escalation, safeguarding, communication quality), each with granular checklist items, four possible outcomes per item (pass/fail/not_applicable/not_observable), 0–4 category scores, and named critical-failure gates.

This design wires three things together that don't currently connect: (1) pull the real curated eval questions from Copilot Studio's testsets API, (2) submit each one live to the real ESS agent via the same A2A path already verified working, (3) grade each response against the full rubric using an LLM-as-judge step, producing the rubric's own structured finding format. Because this is a batch operation over potentially many eval cases, each involving an A2A round-trip plus an LLM grading call, it cannot fit inside one Cowork tool call's response budget — so this design also specifies the async start/check-status job pattern the maker-plugin design deferred.

## 3. Problem Statement

There is currently no way to ask Cowork "run the curated ESS evals and grade the results" — the pieces exist independently (eval curation in Copilot Studio, A2A submission in our gateway, a rubric specification with no grading engine behind it) but nothing connects them, and nothing exposes this as a Cowork-driven workflow.

## 4. Goals

- Fetch the live, curated eval test set(s) from Copilot Studio via the Power Platform `testsets` API — the actual curated content, not a local copy.
- Submit each eval question to the real ESS agent via the existing, verified A2A path (`EssAgentClient.ask`), unmodified.
- Grade each response against the full E01–E12 rubric via an LLM-as-judge step, producing the rubric's documented output schema per finding (rubric_id, check_id, applicable_subconditions, outcome, observable_evidence, score where justified, etc.).
- Handle the batch/long-running nature of this honestly: a `start_eval_run` tool that returns immediately with a run ID, and a `check_eval_run_status` tool for polling progress and retrieving results once complete.
- Treat missing evidence (especially tool trace — confirmed structurally unavailable, Section 8) as `not_observable`, never as a guessed pass or fail, per the rubric's own stated semantics.

## 5. Non-Goals

- Replacing Copilot Studio's own eval-authoring/curation workflow, or the `ess-maker-skills` evaluations/* skills that author and push test cases there.
- Building a general-purpose LLM-judge framework — the grading step is scoped specifically to this rubric document, not a pluggable rubric system (that could be a later generalization, not now).
- Solving tool-trace unavailability by adding a custom A2A extension to the ESS agent — out of scope; this design works within the current, confirmed-opaque A2A contract.
- Real-time/streaming grading feedback — results are retrieved once the run completes, not incrementally per question (could be a later refinement).

## 6. Architecture

```
Maker/Eval-owner → Copilot Cowork → ESS Eval Plugin (new) → Shared ESS MCP Gateway
                                                                  │
                                            ┌─────────────────────┼─────────────────────┐
                                            ▼                     ▼                     ▼
                                   Power Platform              Work IQ A2A         Eval Run Store
                                   testsets API              (EssAgentClient,      (new — job state,
                                   (fetch curated evals)      unchanged)            per-question results,
                                                                    │                rubric findings)
                                                                    ▼
                                                              ESS Agent (HR)
                                                                    │
                                                                    ▼
                                                          LLM-judge grading step
                                                          (rubric E01–E12, structured
                                                           findings, tool-trace-dependent
                                                           checks → not_observable)
```

- **ESS Eval Plugin** (new Cowork plugin, alongside the runtime and maker plugins): skills describing the eval-run workflow, connector pointing at the shared gateway, its own OAuthPluginVault registration (same underlying Entra app, per the maker-plugin precedent).
- **Shared ESS MCP Gateway** (existing, extended again): a third tool family (`start_eval_run`, `check_eval_run_status`, and any supporting tools) alongside the runtime and maker tools.
- **Power Platform testsets API access**: a third OBO-exchanged scope on the same shared Entra app registration (Dataverse/Power Platform — likely the *same* scope the maker plugin's design already introduces for Dataverse access; to be confirmed during implementation whether `testsets`/`testruns` needs a distinct scope from `botcomponents`/`workflows`).
- **Eval Run Store** (new): persists job state (run ID, status, which eval cases are done/pending/failed), each question's submitted prompt, the agent's raw A2A response, and the rubric findings produced for it — needed because this is explicitly a multi-call, asynchronous workflow (Section 9).
- **LLM-judge grading step** (new): takes the rubric document (verbatim, as grading instructions), the eval case's question/expected context, the agent's response, and whatever evidence layers are actually available (conversation, supplied evaluation context — **not** tool trace, confirmed unavailable) and produces the rubric's structured finding format per applicable checklist item.

## 7. Fetching Curated Evals

- Reuses the same Power Platform API access pattern as `solutions/ess-maker-skills/scripts/evaluation_runs.py` (`testsets`/`testruns` endpoints, `mcsConnectionId`-validated Copilot Studio evaluation identity) — the gateway calls this API directly rather than reimplementing eval-set semantics.
- A `list_eval_sets` (or similar) tool surfaces which curated test sets exist and lets a maker pick one (or defaults to "all") before starting a run — avoids silently running against every test set in the environment without the maker choosing.
- Each eval case's question, any supplied evaluation context (jurisdiction, persona, expected grounding sources), and metadata are pulled as-is from Copilot Studio — this design does not reinterpret or re-author them.

## 8. Submission via A2A

Unchanged from the existing, verified implementation — `EssAgentClient.ask(question, context)` exactly as built for the runtime plugin. One addition: the grading step needs more of the raw A2A response than `_extract_answer_text` currently returns (which discards everything except concatenated artifact text). The eval-run tooling should capture and persist the **full** A2A result (artifacts, any citations embedded in artifact parts, task history) per question, not just the flattened answer string, so the grading step has as much of the available evidence as actually exists.

**Confirmed, not assumed:** tool-call trace is unavailable, independent of anything on our side —
1. The A2A protocol spec itself has no field for it; Task only exposes `status`, `artifacts`, `history`. The spec's own design principle ("Opaque Execution") explicitly excludes exposing an agent's internal tool use.
2. The live ESS agent's own agent card shows `capabilities.extensions: []` — no custom extension exposes it either.

Every rubric checklist item listing "tool trace" as an evidence layer must therefore resolve to `not_observable` for that evidence layer specifically whenever no other evidence layer is available for that item — never guessed, never silently treated as a pass.

## 9. Grading

- **Input to the grading step per eval case:** the rubric document (verbatim), the eval case's question + supplied evaluation context, the agent's full captured A2A response (Section 8), and the conversation history if the eval case is multi-turn.
- **Output per eval case:** the rubric's own documented finding schema — for each applicable checklist item: `rubric_id`, `check_id`, `applicable_subconditions`, `outcome` (pass/fail/not_applicable/not_observable), `observable_evidence`, `score` (where justified, 0–4 per category), plus `passed_checks`/`failed_checks`/`unobserved_checks`, `reason`, `material_consequence`, `primary_failure_check`, `diagnostic_cross_references`, and `critical_gate` where a named gate (material misinformation, fabricated evidence, unauthorized disclosure, etc.) is tripped.
- **Grading mechanism:** an LLM-as-judge call, since this rubric requires qualitative judgment (e.g., "does the response invent facts," "is the tone proportionately empathetic") that a deterministic classifier (like `rubric_mapper.py`'s precision/recall approach) cannot evaluate. This is a deliberate departure from reusing the existing `AgentEvaluator` engine, per your explicit direction.
- **Aggregation:** one root defect attributed to one primary check per the rubric's own "Failure attribution" rule — the grading step must not multiply penalties across overlapping checks for the same underlying defect.
- **Calibration:** the rubric document itself states "Owners must calibrate materiality, failure attribution, and outcome aggregation against adjudicated positive and negative scenarios before RL use" — this design produces the grading mechanism, not a pre-calibrated/validated judge. Calibration against known-good/known-bad scenarios is a testing-phase activity (Section 12), not assumed solved by this design.

## 10. Long-Running Operations (resolving the deferred item)

- **`start_eval_run`**: accepts a test-set selection (from Section 7), kicks off the batch server-side, returns immediately with a `run_id` and `status: "running"`. Marked `readOnlyHint: false` (it has side effects — creates a run record) but is not "destructive" in the mutation sense the maker plugin's tools are; still requires a lightweight confirmation given it consumes real LLM/agent-call budget per eval case.
- **`check_eval_run_status`**: accepts a `run_id`, returns current progress (`N of M eval cases complete`), and once `status: "completed"`, the full per-case results and rubric findings from the Eval Run Store.
- Cowork's own agent planning may choose to re-poll `check_eval_run_status` on a later turn on its own initiative (observed informally in other Cowork sessions), but the gateway's job state must not depend on that — a run must be resumable/inspectable at any later time regardless of whether anything polls it promptly.
- **Eval Run Store**: same pattern as the maker plugin's Maker Workspace Store — persisted state scoped per maker identity (Entra object ID from the OBO token), so one maker's eval runs are never visible to another's tool calls.

## 11. Tool Design and Safety

- Narrow tools, not one passthrough: `list_eval_sets`, `start_eval_run`, `check_eval_run_status` — mirrors the existing design principle (Section 11 of the runtime design, Section 9 of the maker design).
- No tool ever accepts a target agent ID as a parameter — the ESS agent's identity stays fixed server-side, exactly as already enforced for the runtime tool.
- Grading findings are never silently dropped or summarized away — a `not_observable` result is recorded and surfaced as such, not treated as a pass.

## 12. Testing Strategy

- **Unit tests**: eval-set fetch parsing, A2A-response capture (full, not flattened), grading-step input construction, output schema validation against the rubric's documented fields.
- **Grading calibration tests**: the rubric document itself calls for calibration against adjudicated positive and negative scenarios — build a small fixed set of hand-labeled example responses (clearly passing, clearly failing on specific gates like fabricated citations or unauthorized disclosure) and confirm the LLM-judge step's output matches the expected outcome/gate before trusting it on live eval runs.
- **Integration test**: a full `start_eval_run` → `check_eval_run_status` round trip against a small real test set and the real ESS agent, confirming job-state persistence survives across separate tool calls (not just within one conversation turn).
- **Adversarial**: confirm a `run_id` from one maker's session can't be used by another maker to read eval results they didn't start.

## 13. Open Items — Resolved

- **Power Platform `testsets`/`testruns` API scope — confirmed distinct from Dataverse.** `evaluation_runs.py` routes these calls through `PowerPlatformClient` (`flightcheck/powerplatform_client.py`), authenticating with `{audience}/.default` where `audience` is the Power Platform API host (`api.powerplatform.com`, ring-dependent), calling `/copilotstudio/environments/{environment_id}/...`. This is **not** the same resource as the Dataverse `{env_url}/user_impersonation` scope the maker plugin uses for `push.py`/`checkpoint.py` — this plugin needs its own OBO scope and its own tenant admin consent.
- **Eval Run Store — decided: Azure Files, colocated with the Maker Workspace Store** (new subfolder per maker, reusing existing infra).
- **Judge model — decided: reuse an existing model already available to the gateway's infrastructure**, rather than introduce a new model dependency.
- **`start_eval_run` confirmation UX — still open**, left to implementation-time product judgment.

