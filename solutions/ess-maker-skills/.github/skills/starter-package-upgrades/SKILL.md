---
name: starter-package-upgrades
description: >-
  Review and apply a starter package upgrade for the selected Dev ESS agent,
  including conflicts between the maker's changes and the new template — the
  CLI equivalent of the kit's /starter-package-upgrades command. Use when the
  user says "upgrade the starter package", "update to the latest template",
  "is a template update available?", "resolve upgrade conflicts", or types
  /starter-package-upgrades. Changes the agent's draft only; it does NOT
  publish, edit a single topic (/update), or push local changes (/push).
---

# ESS Maker Kit — Starter package upgrades (CLI)

CLI-native entry point for the kit's `/starter-package-upgrades`. In VS Code
`/starter-package-upgrades` is a prompt file; the Copilot CLI has no typed
command, so this skill provides the same flow, invoked by intent ("upgrade my
agent to the latest starter package", "resolve the template conflicts"). The
name matches the VS Code command so the two surfaces stay consistent.

This skill ships **inside** the kit; the kit root is the `ess-maker-skills`
folder that contains this skill's `.github/skills/` directory. Make it the
working directory before running anything.

## Steps

1. **Honor the kit rules first.** Read `.github/copilot-instructions.md` at the
   kit root and follow it (persona, communication rules, completed-setup gate).
2. **Follow the upgrade flow.** Read `src/skills/starter-package-upgrades/SKILL.md`
   at the kit root and follow it. It opens the upgrade review, hands conflicts
   to the review panel or walks through them in chat, and applies only after
   the maker confirms. When the `ess-starter-package-upgrades` MCP tools aren't
   available, use its command-line fallback from the kit root
   (`uv run --python 3.12 --script ../ess-maker-plugins/starter-package-upgrades/server/server.py --cli ...`).

## What a starter package upgrade does

It moves the selected Dev agent to the latest starter package version. Changes
only the template made merge automatically. For each conflict, a component both
the maker and the template changed, the maker keeps their version, takes the
template's, or saves a manual merge. The upgrade changes the agent's draft in
Copilot Studio; the maker tests and publishes it there.
