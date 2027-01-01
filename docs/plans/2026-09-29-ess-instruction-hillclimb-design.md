# ESS Agent Instruction Hill-Climb — Design

**Date:** 2026-09-29
**Status:** Proposed — awaiting approval
**Author:** Ramanan Vellore Ramesh (with Claude Code)

## Diagrams

- [Instruction / rubric hill-climb (Approach B)](assets/2026-09-29-ess-instruction-hillclimb.html)
- [Whole-agent hill-climb — instructions *and* weights](assets/2026-09-29-ess-whole-agent-hillclimb.html)

Open either HTML file in a browser; both theme to light/dark automatically.

---

## 1. Problem

The ESS agent's response quality is governed by its **instructions**, its **knowledge
base**, and measured by its **evaluation sets**. Today there is no closed loop that reads
eval results, improves the instructions, confirms the improvement, and tells the maker
*what the agent got right and what it got wrong*. Makers edit instructions by hand and
re-run evals manually, with no guard against **overfitting** — tuning the instructions so
tightly to the eval prompts that real-world quality does not move.

We want a maker skill that closes that loop and, critically, does not overfit.

## 2. Goal & non-goals

**Goal.** A maker skill that lifts the ESS agent's overall response quality by
hill-climbing its instructions (and rubrics) against a **held-out** eval split, reports
per-rubric right/wrong, and ports winning instructions back to Copilot Studio for
re-validation.

**Non-goals.**
- Not an unattended, ungated auto-editor. Every change clears an acceptance gate or is rolled back.
- Not editing the live agent in place. The optimization happens in an offline sandbox; only vetted instruction text (and, per §7, optionally a tuned-model plugin) crosses back.
- Not a new eval engine. We reuse the frontier-tuning platform's evaluate/refine/tune primitives.

## 3. Key finding — the platform already does most of this

The frontier-tuning CLI (`frontier-tuning` / `ftune`, verified against 0.3.6) provides, as
managed primitives, nearly every piece the loop needs:

| Need | Primitive |
|---|---|
| Reward signal / grading | `evaluate start` → per-rubric scores |
| Held-out anti-overfit split | `samples ... --type Training` vs `Evaluation` (docs: mixing them "measures memorisation") |
| **Instruction editing** | **`skills refine start` → `refine detail` (preview) → `refine apply`** |
| Rubric editing (keep reward honest) | `rubrics refine start/detail/apply` |
| Safety net | `versions skill … rollback` (append-only history) |
| Weight fine-tune (see §7) | `tune start` (whole-workspace, no `--skill-id`) |

So the maker skill is primarily an **orchestrator and gate** around these commands, not a
from-scratch RL implementation. The `skills refine` primitive is exactly the
"instruction refinement" capability the loop's edit step needs.

## 4. Core constraints (these shape the whole design)

1. **Runtime mismatch.** The live ESS agent runs on **Copilot Studio** (topic YAML, flows,
   Dataverse). The RLE is a separate **frontier-tuning world**. They are not the same agent.
   The RLE is therefore an *offline optimization sandbox*; winning instructions are ported
   back as text.
2. **Cost & latency.** An evaluation is a full agent run per sample — the reference runbook
   measured **≈55 minutes for 6 samples**, with jobs sitting `NotStarted` for ~15 min.
   Weight tuning runs for **days** on fungible capacity. This forces: smoke-test on
   `--limit 1`, batch operation, explicit budgets, no interactive babysitting.
3. **Silent-failure surface.** The platform drops ungraded samples from the aggregate while
   reporting `FailureRate: 0.0`; rubric edits don't take effect until samples are
   **re-uploaded**; duplicate skill names yield `OverallScore: null`. **No score is trusted
   as reward until a denominator check (graded == sent) passes** — the `eval-report.ps1`
   pattern from the runbook.

## 5. Chosen approach — B: budgeted, agent-wide climb (with an interactive single-skill mode)

The skill treats the whole ESS agent as the target, builds a multi-rubric quality suite
across the agent's task range, and hill-climbs each skill **within an explicit iteration +
wall-clock budget**. Refinements apply automatically **only** when they clear the
acceptance gate; otherwise auto-rollback. A single-skill **interactive mode** (Approach A)
lets a maker watch one climb closely and confirm each apply.

Rejected alternatives: **A alone** (too slow for agent-wide quality — babysits each skill);
**C** (`experiments create` primitive) — deferred to a future spike because that CLI
surface is undocumented and we can't yet verify it honors a controllable held-out set.

### 5.1 Architecture / data flow

See the [instruction hill-climb diagram](assets/2026-09-29-ess-instruction-hillclimb.html).
Left to right: **Copilot Studio** (live agent: instructions, KB, evals) → **mirror into the
RLE** (split evals into train / held-out) → **loop** (`skills refine` → re-upload +
`evaluate` → denominator check → **acceptance gate** → accept-keep-version / reject-rollback,
under a budget) → **quality report** → **port winning instructions back** to Copilot Studio
for re-validation and maker-approved push.

### 5.2 Components

| Component | Responsibility |
|---|---|
| **Mirror exporter** | Read the configured Copilot Studio agent (`.local/config.json`, `workspace/agents/{slug}/`), emit `env.md` + `skill.md` + sample JSONL; split evals into Training / Evaluation. |
| **Loop orchestrator** | Drive baseline → refine → re-upload → evaluate per skill within budget; smoke-test `--limit 1` first. |
| **Acceptance gate** | The load-bearing guard. Accept a candidate iff: held-out delta > 0 **AND** no per-rubric regression beyond tolerance **AND** denominator intact (graded == sent). Else `versions skill rollback`. |
| **Denominator checker** | Port of `eval-report.ps1` logic; fails loudly when a sample was graded on nothing. Gates every score before it's read as reward. |
| **Reporter** | Consolidated per-rubric right/wrong, baseline → best delta, per-skill outcome; the "what improved / what didn't" deliverable. |
| **Port-back** | Take accepted instruction text and hand it to the existing `/update` topic flow (checkpoint → edit → scan → push → publish) for maker-approved deployment. |

### 5.3 The acceptance gate (the overfit guard)

This is the heart of the design and the answer to the original "don't overfit" concern:

- **Held-out split** is the primary axis. `skills refine` and the train samples optimize
  one set; the gate judges only on the **held-out** set the refiner never saw. An edit that
  memorizes eval phrasings improves train but not held-out, and is rejected.
- **No-regression check.** A candidate that lifts one rubric while dropping another below
  tolerance is rejected — prevents narrow wins that degrade overall quality.
- **Denominator equality.** graded == sent, or the score is void and the candidate is
  rejected regardless of its apparent number.
- **Regularization (optional, phase 2).** Penalize instruction-length growth and edits that
  hard-code specific eval strings, layered on top of the split.

### 5.4 Error handling

- **Retrieval / grading failure** (empty `FileRetrievalDetails`, `OverallScore: null`): treat
  as *void*, not as a bad score. Do not feed to the gate. Surface to the maker with the raw error.
- **Rubric-staleness trap:** always re-upload samples after any rubric change; assert the
  uploaded rubric snapshot matches before reading scores.
- **Budget exhaustion:** stop cleanly, report best-so-far per skill, leave the last accepted
  version in place.
- **Port-back push failure:** reuse the existing `/update` flow's checkpoint/revert path.

### 5.5 Testing

- Unit: gate logic (accept/reject truth table), denominator checker against fixtures
  including the "graded on nothing" case, mirror exporter output shape.
- Integration (mock mode): `FRONTIER_TUNING_MOCK_MODE=1` to exercise the orchestration
  without real jobs.
- End-to-end (manual, budgeted): one skill through a full climb against a real RLE, verified
  against a known ground-truth world.

## 6. Rollout

1. **Phase 0 — spike:** confirm `skills refine` preview/apply semantics and that held-out
   scoring behaves as documented, in mock mode then one real world.
2. **Phase 1 — single-skill interactive mode (A):** the loop with a human confirm at each apply.
3. **Phase 2 — budgeted agent-wide batch (B):** auto-apply behind the gate, consolidated report.
4. **Phase 3 — regularization penalties** layered onto the gate.

## 7. Optional extension — whole-agent hill climb including weights

Originally, weight fine-tuning (`tune start`) was ruled out: a tuned *frontier model* had
nowhere to run. **Under the assumption that a fine-tuned model is exposed as an MCP server**
— one shared tool available to **both** the published M365 Copilot Declarative Agent and the
Copilot Studio agent — that changes: the tuned model gets a single landing spot both runtime
surfaces call into.

Note the publish topology this corrects: the ESS agent is **authored in Copilot Studio** and
**published to M365 Copilot as a Declarative Agent (DA)**, which is the live runtime surface.
The tuned-model MCP tool is called by the DA and by the Copilot Studio agent alike.

See the [whole-agent diagram](assets/2026-09-29-ess-whole-agent-hillclimb.html). The same
mirrored world feeds **two climbs sharing one gate**: Climb 1 (instructions — ports back as
text to the Studio author, then publishes to the DA) and Climb 2 (`tune start`
whole-workspace → tuned model → **exposed as an MCP server both the DA and Studio invoke at
inference time**). The maker reads one report comparing an instruction-delta against a
weight-delta (and token cost) and chooses what to port back.

**Caveats that must live in the report, from the runbook:**
- Tuning is **whole-workspace** — no `--skill-id`; isolate a skill by disabling the others.
- It runs for **days** on fungible capacity; there is no completion notification.
- The baseline model is **not** the tuned base (disjoint model lists), so the comparison is
  **not like-for-like** and must be labelled as such wherever it's shown.
- Synthetic-world gains prove the *mechanism*, not accuracy on real ESS content —
  re-validate against real evals after porting back.

This extension is **out of scope for the initial build** (Phases 0–3) and named here as a
follow-on once the MCP tool surface is confirmed.

## 8. Open questions

- Exact `.local/config.json` → `env.md`/`skill.md` field mapping for the mirror exporter.
- Whether `skills refine` accepts a held-out constraint natively or the gate must enforce it externally (assume the latter).
- Whether `experiments create` (Approach C) can later replace hand-rolled orchestration — needs a spike.
- MCP contract for the tuned model (§7): server endpoint shape, auth, and how the Declarative Agent and the Copilot Studio agent each declare and call the shared tool.
