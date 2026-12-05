---
name: starter-package-upgrades
description: >-
  Review and apply a starter package upgrade for the selected Dev ESS agent,
  including conflicts between the maker's changes and the new template. Use
  for "upgrade the starter package", "update to the latest template",
  "template update available", "starter package conflicts", "resolve upgrade
  conflicts", "keep my version or take the template", a user-typed
  /starter-package-upgrades, and any call to the
  ess-starter-package-upgrades MCP server. Changes the agent's draft only;
  never publishes. Not for editing one topic (/update) or pushing local
  changes (/push).
---

# Starter Package Upgrades

Move the selected Dev agent to the latest starter package version. Clean
changes merge automatically. A **conflict** is a component that both the maker
and the new template changed; each one needs the maker's choice. The upgrade
changes the agent's draft in Copilot Studio only. It doesn't publish, and it
doesn't change Test or Production.

## Choices for each conflict

| Resolution     | Shown as                    | What it does                                                                                                                       |
| -------------- | --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `KeepMaker`    | Keep yours                  | Keeps the maker's current version. The template's change is skipped.                                                               |
| `TakeTemplate` | Take template, or Remove it | Replaces the maker's version with the template's. When the template removes the item, it's deleted with anything nested under it. |
| `UseCustom`    | Merge manually              | Saves the maker's merged text. Only when the conflict's `customAllowed` is `true`.                                                 |

Merged text uses the component's own format: YAML for topics, Markdown for
instructions, and plain YAML for connection references and environment
variables. For connection references only `displayName` can change; for
environment variables only `displayName` and `defaultValue` can change. The
tools reject other edits.

## Setup check

Apply the shared completed-setup gate in `.github/copilot-instructions.md`
before any upgrade tool or command. Upgrades need the selected Dev agent from
`/setup`. If setup isn't ready, show:

> Welcome to the ESS Maker Kit. Before using `/starter-package-upgrades`, type
> `/setup` to set up your environment.

and STOP. Questions about what upgrades do don't need setup; answer them
directly.

## Tool availability

Prefer the `ess-starter-package-upgrades` MCP tools. Check whether
`open_starter_package_upgrade` is available in this conversation.

When it's available, continue to **Open the review**.

When it isn't, and this workspace is the Maker Kit:

1. Run `python scripts/mcp_config.py validate --server ess-starter-package-upgrades`
   and parse `MCP_CONFIG_STATUS_JSON:`.
2. `configured`: show **Start the upgrade server** below.
3. `missing-file` or `missing-server`: run
   `python scripts/mcp_config.py materialize-defaults`, parse
   `MCP_CONFIG_RESULT_JSON:`, and confirm `ess-starter-package-upgrades` is in
   `addedServers` (or validate again and get `configured`). Then show
   **Start the upgrade server**.
4. Any other result or a command failure: show the exact error and stop. Don't
   overwrite an existing configuration.

### Start the upgrade server

> The upgrade server is configured, but its tools aren't available in this chat
> yet.
>
> 1. Press `Ctrl+Shift+P`.
> 2. Run `MCP: List Servers`.
> 3. Select `ess-starter-package-upgrades`.
> 4. Choose `Start`.
>
> Type `done` when the server shows `Running`. You can also say **use the
> command line** to continue without the server.

After `done`, check the tools again. If they're still missing, ask the maker to
run `Developer: Reload Window`, or continue with **Command-line fallback**.

## Open the review

Call `open_starter_package_upgrade` at most once per turn. It only reads; it
never changes the agent.

- `upgrade.updateAvailable` is `false`: show the returned `message` and stop.
- Otherwise, summarize from `upgrade` only: `currentVersion` and
  `targetVersion`, the number of `cleanItems` (automatic changes), the number
  of `conflicts`, and any `actionRequired` items. Then say:

  > If the review panel appeared, make your choices and apply there. Otherwise,
  > I can walk you through each conflict here.

  Then end the turn.

The panel owns the review once it's showing. Don't call
`review_starter_package_upgrade` or `apply_starter_package_upgrade` from chat
for a review the maker is working on in the panel. When the panel reports a
result, answer from that result.

## Chat review

Use this path only when the maker asks to continue in chat or says the panel
didn't appear.

1. Use the open review's `sessionId`; call `get_starter_package_upgrade` if you
   need it again. Don't open a second review. Each conflict is an entry in
   `documents`.
2. For each conflict, show its `displayName`, `kind` and `message`. If
   `templateDeleted` is `true`, warn that taking the template deletes the item
   and anything nested under it. If `customAllowed` is `false`, say manual
   merge isn't available and give `reasonMessage`. When it's `true`, `maker`
   and `template` hold the two versions in the conflict's `language`.
3. Ask for one choice per conflict. For `UseCustom`, the merged text must come
   from the maker: either text they provide, or your proposed merge that they
   explicitly approve. Show it in a fenced block in the component's format.
4. Call `review_starter_package_upgrade` with exactly one decision per
   conflict: `{selectionId, resolution}`, plus `mergedText` only for
   `UseCustom`. If it fails, explain the error, fix that decision with the
   maker, and review again.
5. Show the returned summary: version change, automatic changes, each
   conflict's choice, every deletion, and action-required items. Ask the maker
   to confirm. The confirmation expires after `expiresInSeconds`.
6. Only after an explicit yes for this summary, call
   `apply_starter_package_upgrade` with the `reviewId` and `confirmed: true`.
   Call it once.

## Results

Report the returned `status` and `message`. Never say the upgrade was applied
unless `status` is `applied`.

| Status                     | What to do                                                                                                                                                |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `applied`                  | Show `nextSteps` in order: refresh the workspace through `/setup` (Checkpoint and refresh), then test the draft in Copilot Studio and publish when ready. |
| `not_applied`              | The template version didn't change. Show the message; a new review is needed if the maker still wants the upgrade.                                       |
| `unknown` or `unconfirmed` | Don't apply again. Follow **Uncertain results**.                                                                                                          |
| `nothing_pending`          | There's no unconfirmed upgrade to check.                                                                                                                  |
| `dismissed`                | The unconfirmed attempt was cleared. A new review can start.                                                                                              |

`itemChecks` are advisory: `differs` can come from the service normalizing
saved content. Mention them only as something to look at in Copilot Studio.

### Uncertain results

An upgrade that was sent but not confirmed locks new reviews for this agent
until it's settled. Never retry the apply.

1. Call `check_starter_package_upgrade`. It reads the agent back and settles
   the attempt when the result is clear. Right after an apply, the service may
   still be saving, so the first readback stays `unknown` unless the upgrade
   already shows as applied. When the maker asks to check again, call it again.
2. If it's still `unknown`, ask the maker to check the agent in Copilot Studio.
   Only after they confirm they checked and explicitly ask to dismiss, call
   `dismiss_starter_package_upgrade` with `confirmed: true`. Dismissing
   doesn't change the agent.

## Errors

Errors come back as `{"error": {"code", "message", "retryable"}}`. Show the
`message`, then guide the maker:

| Code                                                           | Guidance                                                                                                                      |
| -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `setup_required`, `workspace_unavailable`                      | Run `/setup` for the selected Dev agent.                                                                                      |
| `workspace_baseline_missing`                                   | Refresh the workspace with `/setup` (Checkpoint and refresh) before upgrading.                                                |
| `local_changes`                                                | List `details.files`. Push them with `/push` or set them aside first; refreshing after an upgrade replaces local agent files. |
| `attempt_pending`                                              | An earlier upgrade isn't confirmed. Follow **Uncertain results**.                                                             |
| `invalid_decision`, `duplicate_selection`, `unknown_selection` | Fix the decision for `details.selectionId` when present, then review again.                                                   |
| `confirmation_required`                                        | Ask for explicit confirmation first.                                                                                          |
| `review_expired`, `review_unavailable`, `review_invalid`       | Review the choices again to get a new confirmation.                                                                           |
| `session_unavailable`, `stale_preview`, `target_changed`       | Start a new review; the agent or template changed.                                                                            |
| `not_sent`                                                     | Nothing was applied. Review again when the connection is back.                                                                |
| `permission_denied`                                            | The account needs editor access with read-write permission, or a fresh sign-in through `/setup`.                              |
| `upgrade_unavailable`                                          | Upgrades, or this kind of choice, aren't available for this agent. Try another choice or try later.                           |
| `agent_unavailable`                                            | The agent or template version isn't available. Start a new review later.                                                      |
| `apply_invalid`, `apply_rejected`                              | Nothing was applied. Start a new review.                                                                                      |
| `preview_failed`, `connection_failed`, `readback_failed`       | If `retryable` is `true`, try again in a moment. A failed read never retries an apply.                                        |
| `kit_incompatible`                                             | The Maker Kit is older than the upgrade tools. Update the Maker Kit to the latest version, then try again.                    |
| `dependencies_missing`                                         | Install the Maker Kit requirements for the Python that runs the upgrade tools, then restart the server.                       |
| `storage_unavailable`, `workspace_required`, `internal_error`  | Show the message and stop.                                                                                                    |

## Command-line fallback

Use this when the MCP tools aren't available or the maker prefers it. Run from
the kit root; each command prints one JSON object with the same fields as the
tools.

1. `python scripts/starter_package_upgrades/cli.py open` reads the review and
   writes each mergeable conflict's `maker`, `template` and editable `merged`
   files under `.local/starter-package-upgrades/<sessionId>/`.
2. The maker edits the `merged` files they want to use. Write a decisions JSON
   list in that same folder, one entry per conflict:
   `{"selectionId": "...", "resolution": "KeepMaker"}`, or
   `{"selectionId": "...", "resolution": "UseCustom", "mergedFile": "<path from the kit root>"}`.
3. `python scripts/starter_package_upgrades/cli.py review --session-id <id> --decisions <file>`
   returns the summary. Show it and get explicit confirmation.
4. `python scripts/starter_package_upgrades/cli.py apply --review-id <id> --yes`
   applies it once, only after confirmation.
5. For an uncertain result, run
   `python scripts/starter_package_upgrades/cli.py reconcile`. Only after the
   maker checks the agent and asks to dismiss, run
   `python scripts/starter_package_upgrades/cli.py dismiss --yes`.

## Rules

- Never invent a `sessionId`, `reviewId`, `selectionId`, version, status or
  result.
- Never apply without the maker's explicit confirmation of the current summary.
- Never call apply twice for the same upgrade, and never retry it after an
  error or uncertain result.
- Never choose a resolution for the maker. Recommend only when asked.
- Don't drive the same review from chat and the panel at once.
- Don't describe the upgrade as published or live; it changes the draft only.
