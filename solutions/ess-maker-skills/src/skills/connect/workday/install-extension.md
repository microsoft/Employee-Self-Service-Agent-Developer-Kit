<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Phase 1 - Preflight

## Foundation-only scope

This guide and its recovery apply only to Setup's initial Development
foundation, including retries for that same foundation target. Before every
`preflight` invocation or retry, read controller status. For an existing
target, require `activeTargetRealm: dev` and the same agent and environment
recorded by canonical Setup. With no captured Connect target, use Setup's
verified Development selection.

If the active realm is `test` or `prod`, or the existing target cannot be
verified as that Development foundation, do not run `preflight`. Preserve the
active realm, scope, and phase evidence; return to `SKILL.md` for promoted-target
discovery or the current phase's supported recovery. If no target-preserving
recovery is available, show the exact blocker and stop. Do not switch or reset
the active target to enter this guide.

`preflight` resolves the Setup foundation; it is not an active-target-preserving
recheck across realms. It may invalidate saved progress when the resolved
foundation target or maker changes. The handoff-preservation guidance below
applies only while that Development foundation target and maker are unchanged.

Explain only credential stores that may prompt during this phase:

- Native Power Platform authentication verifies the maker account and tenant.
  A browser opens only when there is no valid cached session. If no browser
  appears, the controller still validates the cached token's account and tenant;
  silent reuse does not mean the checks were skipped.
- Read-only Power Platform connection access reuses the selected maker and
  tenant. Explain any additional Microsoft consent/sign-in required for this
  API audience before running; do not ask the maker to choose the known
  environment or account again. Local compatibility checks never authenticate.

Run read-only preflight discovery:

```powershell
python scripts/workday_connect.py preflight
```

Native setup's exact environment ID is authoritative. Preflight cross-checks
foundation and canonical setup identity, then verifies live native-agent
access. Reuse that verified target for the remaining checks.

Use `--maker-username` only to pin an intended maker account or resolve account
ambiguity. On resume, the controller reuses the previously verified maker
identity automatically.

Before Preflight completes, the controller reuses the setup-complete
environment selection and runs automatic live readiness checks for the
selected agent.
If that evaluation is not ready, show the controller's customer-safe blocker
and keep Preflight open. Do not ask the maker to run a separate readiness
command or expose internal validation identifiers.

The completed phase:

- verifies the selected setup-complete native ESS HR agent;
- verifies the authenticated account and Entra tenant;
- verifies that Connect's Python can import its authentication helpers;
- loads the existing Python.NET, architecture-matched .NET runtime, and pinned
  Microsoft Object Model assemblies through the shared validator;
- verifies required local runtime topic mappings and YAML for this agent;
- checks read-only native Power Platform connection API access. An empty
  connection inventory is valid at this
  stage and does not mean connection creation has failed.

If the native connection API is unavailable, keep Preflight blocked and show
the exact service, consent, or access remediation.
These probes do not prove runtime write permissions or employee Workday sign-in.

After success, show **Preflight checks completed** and render every
`verificationChecks` entry as a plain-language result. This evidence must make
clear that the environment and agent were queried even when authentication
reused a cached session and no browser appeared.

Preflight is read-only. The maker still performs any browser or device-code
sign-in and chooses the environment when discovery cannot resolve one exact
target.

## Guided recovery

On failure, read `details.verificationChecks` from the structured error or the
saved current-phase blocker. Results also persist in Preflight's
`prerequisiteChecks`. For the unchanged Development foundation target and
maker, a tooling failure blocks the current unfinished phase
without reopening completed administrator phases. Show each blocked check's observed `detail`, the
later operation affected in `impact`, and its specific `remediation.steps`.
Keep warnings distinct from blockers. Never say only that a prerequisite is
broken or tell the maker to start setup again.

Use `vscode_askQuestions` with these choices, all initially unset:

```json
[
  {
    "header": "Prerequisites",
    "question": "How would you like to resolve these prerequisite checks?",
    "options": [
      { "label": "Help me fix it" },
      { "label": "Check again" },
      { "label": "Not now" }
    ],
    "allowFreeformInput": false
  }
]
```

- **Help me fix it:** work through the blocked checks, using their returned
  repair steps and existing supported installers. Explain the exact repair
  and request explicit approval before executing any installation, update,
  dependency restoration, or file replacement. Selecting help alone is not
  approval to change the machine. Never install an unrelated dependency.
  For a workspace repair, preserve local edits and offer a separate `/setup`
  repair for the same agent only when needed and explicitly requested. Never
  invoke Setup automatically between Workday phases. Obtain separate approval
  before replacing customized files.
- For `service` remediation, use the actual returned API/consent/network
  error to prepare an environment-administrator handoff. Do not infer missing
  privileges, request passwords, or offer tooling reinstallation as a permission
  fix. For `sign-in`, retain the Step 1 maker and tenant and explain the
  observed mismatch before retrying that identity.
- **Check again:** recheck the foundation-only boundary before every retry,
  then rerun `preflight` for the same Development foundation target and maker.
  After an approved repair, do this automatically only within that boundary.
  Reuse cached sign-ins;
  do not clear credential caches, restart the lifecycle, or repeat completed
  administrator handoffs. Local prerequisite results are persisted separately
  so repairing tooling does not discard those handoffs.
- **Not now** or a dismissed question: leave the recorded blocker and saved
  progress intact and finish.

For errors without per-check details, preserve the precise authentication,
target, or readiness error and its supported remediation. Offer the same
recovery choices; do not substitute a generic reinstall instruction.

Offer optional repair help for non-blocking warnings. After all required
checks and live agent readiness pass, return to `SKILL.md` and continue the
saved lifecycle at its next incomplete step.
