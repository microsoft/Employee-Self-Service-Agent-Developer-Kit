---
mode: agent
description: "Type Enter to see what you can do"
---

# Menu

Show the user this menu of available commands:

---

Here's what I can help you with:

| Command                     | What it does                                                                                         |
| --------------------------- | ---------------------------------------------------------------------------------------------------- |
| `/planner`                  | Type Enter to plan an ESS rollout: grounded scenarios, tasks, and owners (works before setup)        |
| `/roles`                    | Assign a rollout role (Workday/ServiceNow admin) to a person so they can see and pick up their tasks |
| `/agent-basics`             | View or change the selected ESS agent's name and logo in authoring; does not publish                 |
| `/landing-page`             | Configure the branding and content employees see when they open the ESS agent                        |
| `/org-announcements`        | Create and manage announcements for the selected deployed ESS agent                                  |
| `/connect-workday`          | Connect the active ESS HR agent to Workday                                                           |
| `/connect`                  | Choose an available integration                                                                      |
| `/create`                   | Draft and approve a topic save, or separately author evaluation sets                                 |
| `/update`                   | Read and approve a topic update, or separately edit evaluation sets                                  |
| `/delete`                   | Review a topic deletion, keep it local, or push it to the agent                                      |
| `/scan`                     | Type Enter to scan your agent for compile errors and fix them                                        |
| `/review`                   | Type Enter to review a topic or evaluation test sets tagged for review                               |
| `/test`                     | Use installed bounded topic testing when ready; otherwise report acceptance pending                  |
| `/evaluate`                 | Type Enter to create, update, tag, review, run, view results, or delete evaluation test sets         |
| `/run`                      | Type Enter to run evaluation test sets or view run results                                           |
| `/flightcheck`              | Type Enter to validate local agent files                                                             |
| `/push`                     | Inspect pending changes and approve selected topic, instruction, or evaluation saves                 |
| `/backup-template-configs`  | Back up hybrid Workday reference-data template configs                                               |
| `/restore-template-configs` | Restore hybrid Workday reference-data template configs                                               |
| `/troubleshoot`             | Show DA-GA integration troubleshooting availability                                                  |

Tip: Switch to **Plan** mode (type `/plan`) if you'd like to brainstorm or discuss changes before making them.

When the ESS starter package upgrades plugin is enabled, ask whether a starter package update is available, or type `/ess-starter-package-upgrades:starter-package-upgrades`. If it isn't available, see **Starter package upgrades** in `README.md` for installation requirements.

Note: `/setup` is intentionally not listed here - it runs once during initial environment setup. To re-run it (which replaces your local agent files), type `/setup` directly.

Type `/menu` anytime to see this again, or just describe what you'd like to do in plain English.

---

If the user asks a follow-up question or describes a task, help them. Do NOT just repeat the menu.
