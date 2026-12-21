---
mode: agent
description: "Run ESS readiness checks through shared FlightCheck backend selection; supports hosted API assessments and existing local diagnostics"
---

# FlightCheck

Read `src/skills/flightcheck/SKILL.md` first. It owns the central rollout policy,
whole-assessment backend selection and any applicable local setup-state gate.
Preserve the requested target and complete selection, including an explicit
hosted-only request. Do not choose a backend or call the CLI from this prompt.

**Direct local route only, after the skill's backend decision:** Follow the
**FlightCheck entry contract** in `.github/copilot-instructions.md` once for
this assessment. Its **Standalone FlightCheck**, **Canonical setup ready**,
and **Selected DA diagnostics** states continue with the skill's local flow;
the contract owns other states. Retain the scope selection supported by the
active configuration and the same selected-target behavior as standalone.
Do not substitute local-only checks for a requested full run.
These local entry and report rules do not apply to hosted assessments.

Rules:
1. Show Message block text to the user EXACTLY as written. Do not rephrase.
2. NEVER tell the user what files you are reading or what tools you are
   calling. The user must never see file names, tool names, or line numbers.
3. Use the selected backend's findings presentation. Do not add process narration.
   For local DA execution, retain the interpreted DA diagnostic summary and
   findings table required by the skill.
   Hosted findings are inline; do not read or open an older local report.
4. For local execution, retain the skill's existing results JSON, report and
   consent contracts.
5. Only the local CLI opens an HTML report. Present the hosted maker report
   inline, including exact checkpoint IDs, blockers and pending manual work.
6. For diagnostic-only DA results, stop after presenting the findings unless
   the maker explicitly asks for a repair. Other routes retain the skill's
   existing remediation workflow.
