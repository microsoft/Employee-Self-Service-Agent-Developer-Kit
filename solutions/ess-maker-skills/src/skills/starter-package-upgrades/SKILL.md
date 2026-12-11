---
name: starter-package-upgrades
description: Review starter package upgrades using the standalone plugin, with optional protection for this Maker Kit's local workspace.
---

# Starter package upgrades

The implementation and canonical skill live in
`../ess-maker-plugins/starter-package-upgrades` relative to the Maker Kit root.
Read that plugin's `skills/starter-package-upgrades/SKILL.md` and follow it.
It owns sign-in, environment and agent selection; completed ADK setup is not
required for standalone operation.

Do not load both the plugin and this workspace's server at the same time:
they expose the same upgrade tool names. The workspace adapter protects a
materialized selected Dev agent's unpushed files; the standalone plugin
does not read or refresh local agent files.
