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

This is a standalone plugin. It requires no repository or other skills.
Call `get_upgrade_connection`. If no target is selected, follow the bundled
`../connect/SKILL.md` flow: Microsoft sign-in, explicit environment selection,
then explicit Dev agent selection. Never invoke an ADK setup workflow.
Show the selected account, environment and agent before previewing.
Questions about upgrades do not require sign-in.

When `mergePackagesInstalled` is false, explain that manual topic/instructions
merges require the .NET 10 SDK and the plugin's Object Model dependencies.
With the user's agreement call `prepare_upgrade_merge_tools` before opening
the review. If unavailable or declined, continue with KeepMaker/TakeTemplate;
explain the custom-merge limitation rather than hiding it.

## Tool availability

Prefer the `ess-starter-package-upgrades` MCP tools. Check whether
`open_starter_package_upgrade` is available in this conversation.

When it's available, continue to **Open the review**.

When it isn't, ask the user to enable the installed plugin's MCP server in
the host's customization settings, or use **Command-line fallback**. In a
remote host such as Copilot Cowork, the tools come from the server the maker
runs in their own codespace: ask them to start it (`server.py --serve`) and
check the connector. The command-line fallback isn't available there.

### Start the upgrade server

The plugin's manifest starts its own server with `uv` and plugin-owned dependencies.
No host-specific commands are assumed. If startup fails, show the reported
error and the missing prerequisite; never install or search for an ADK checkout.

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

The panel starts with the available update and its preview details. **Next**
goes straight to confirmation only if the preview explicitly lists zero
conflicts. Otherwise the maker opens **Review conflicts**, compares items by
component type, and selects **Review changes** after deciding every item.
The comparison sources are read-only. **Open merge editor** adds an editable
result below them. After reviewing the highlighted blocks, **Use merged
version** selects that result and **Confirm choice** records it for the item.
Canceling either screen discards its unconfirmed choice.
Only **Update agent** submits the reviewed update. Setup steps can be present
on either path. Closing the dialog hides it; it does not apply or undo an update.
**Not now** or **Cancel** clears unsubmitted choices and confirmation in the panel.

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
| `applied`                  | Show the returned `nextSteps`: test the draft in Copilot Studio and publish when ready. Only an explicitly linked workspace adapter may add a local refresh step. |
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
| `connection_required`, `agent_required`, `environment_required`, `sign_in_required` | Follow the bundled connection skill. Never select a target automatically. |
| `identity_mismatch`, `target_changed` | Reconnect or reselect the intended target, then start a fresh preview and review. |
| `credential_store_unavailable` | The plugin's private data folder couldn't hold the sign-in cache. Ask the user to make that folder writable for their account only. Never request tokens in chat or switch data folders to work around it. |
| `workspace_unavailable`, `workspace_baseline_missing` | An explicitly linked local workspace needs attention. Follow the adapter's message; standalone use has no workspace prerequisite. |
| `local_changes`                                                | List `details.files`. Push them with `/push` or set them aside first; refreshing after an upgrade replaces local agent files. |
| `attempt_pending`                                              | An earlier upgrade isn't confirmed. Follow **Uncertain results**.                                                             |
| `invalid_decision`, `duplicate_selection`, `unknown_selection` | Fix the decision for `details.selectionId` when present, then review again.                                                   |
| `confirmation_required`                                        | Ask for explicit confirmation first.                                                                                          |
| `review_expired`, `review_unavailable`, `review_invalid`       | Review the choices again to get a new confirmation.                                                                           |
| `stale_preview` (412 on apply)                                 | The change token expired. In chat, open a fresh preview once (CLI: `open`) and show all automatic changes, conflicts and follow-up items again. Do not reuse the previous decisions, merged payload or confirmation. If the panel owns the review, it reloads the preview itself. If loading fails, handle the new error; never retry apply. |
| `plan_conflict` (409)                                          | The recomputed plan has unresolved conflicts or the origin of a component couldn't be verified. Start a new review; if it persists, contact the package owner. |
| `session_unavailable`, `target_changed`                        | Start a new review for the selected agent.                                                                                    |
| `not_sent`                                                     | Nothing was applied. Review again when the connection is back.                                                                |
| `permission_denied`                                            | For 403, ask the tenant administrator for environment and agent editor access, or ask a maker with that access to run the upgrade. For 401, use `connect_upgrade_account` again. |
| `upgrade_unavailable` (405)                                    | Starter package upgrades are disabled. Check availability with the administrator; changing a resolution won't help. |
| `agent_unavailable` (404)                                      | Check the selected agent, starter package and pinned revision before opening another review. |
| `apply_invalid` (400), `apply_rejected`                        | The request was rejected. Check the selection mode and referenced items in a new review. |
| `package_limit_exceeded` (413)                                 | The package or transaction is too large. Ask the package owner to reduce it; don't split or retry the apply. |
| `preview_failed`, `connection_failed`, `readback_failed`       | If `retryable` is `true`, try again in a moment. A failed read never retries an apply.                                        |
| `merge_runtime_missing` | YAML merge needs the .NET 10 SDK and the plugin's locked Object Model packages. With the user's agreement, call `prepare_upgrade_merge_tools`. |
| `dependencies_missing` | Restart the plugin through its `uv` launch command to provision its own Python dependencies. |
| `storage_unavailable`, `workspace_required`, `internal_error`  | Show the message and stop.                                                                                                    |

A 200 can mean the target revision was already applied; report the readback
result rather than claiming this attempt made the changes. A 500 can mean
malformed package content or an unexpected server error. After an apply, use
**Uncertain results** if readback didn't confirm the outcome; don't resubmit.

## Command-line fallback

Local hosts only. Use this when MCP tools aren't available or the maker
prefers it. Resolve the plugin folder from this skill's installed location,
not the workspace. Prefix each command below with:
`uv run --python 3.12 --script <plugin-folder>/server/server.py --cli`.
Each command prints JSON with the same fields as the tools.

1. `open` reads the review and
   writes each mergeable conflict's `maker`, `template` and editable `merged`
   files under the private per-user data directory's `.local/starter-package-upgrades/<sessionId>/`.
2. The maker edits the `merged` files they want to use. Write a decisions JSON
   list in that same folder, one entry per conflict:
   `{"selectionId": "...", "resolution": "KeepMaker"}`, or
   `{"selectionId": "...", "resolution": "UseCustom", "mergedFile": "<absolute path to merged file>"}`.
3. `review --session-id <id> --decisions <file>`
   returns the summary. Show it and get explicit confirmation.
4. `apply --review-id <id> --yes`
   applies it once, only after confirmation.
5. For an uncertain result, run
   `reconcile`. Only after the
   maker checks the agent and asks to dismiss, run
   `dismiss --yes`.

## Rules

- Never invent a `sessionId`, `reviewId`, `selectionId`, version, status or
  result.
- Never apply without the maker's explicit confirmation of the current summary.
- Never call apply twice for the same upgrade, and never retry it after an
  error or uncertain result.
- Never choose a resolution for the maker. Recommend only when asked.
- Don't drive the same review from chat and the panel at once.
- Don't describe the upgrade as published or live; it changes the draft only.
