---
name: starter-package-upgrades
description: >-
  Review a starter package upgrade for the selected Dev ESS agent, including
  conflicts between the maker's changes and the new template. Use
  for "upgrade the starter package", "update to the latest template",
  "template update available", "starter package conflicts", "resolve upgrade
  conflicts", "keep my version or take the template", a user-typed
  /starter-package-upgrades, and any call to the
  ess-starter-package-upgrades MCP server. Applying from the plugin isn't
  available yet, so nothing changes the agent. Not for editing one topic
  (/update) or pushing local changes (/push).
---

# Starter Package Upgrades

Preview moving the selected Dev agent to the latest starter package version.
Clean changes merge automatically. A **conflict** is a component that both the
maker and the new template changed; each one needs the maker's choice.

**Applying isn't available yet.** The maker can preview the update, compare
each conflict side by side and choose a version, and see the summary of what
the update would do. **Update agent** stays off, there's no apply tool or
command, and nothing changes the agent. Never say the agent was updated.

## Choices for each conflict

| Resolution     | Shown as                    | What it does                                                                                                                       |
| -------------- | --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `KeepMaker`    | Keep yours                  | Keeps the maker's current version. The template's change is skipped.                                                               |
| `TakeTemplate` | Take template, or Remove it | Replaces the maker's version with the template's. When the template removes the item, it's deleted with anything nested under it. |
| `UseCustom` | Use merged version | Uses the maker-reviewed merged content for a document marked `mergeable`. |

Custom merging supports topics, instructions, agent capabilities, connection
references and environment variables when both versions are available. Template
deletions and unsupported kinds retain only KeepMaker/TakeTemplate.

The agent's configuration is one conflict in the service (its selection id
starts with `instructions:` or `agentConfiguration:`). When its capabilities,
such as people search (`searchPeople`), differ from the template's, the review
adds an **Agent capabilities** entry with `parentSelectionId` set to that
conflict. The maker decides it separately; the plugin applies both choices
together.

## Setup check

This is a standalone plugin. It requires no repository or other skills.
Call `get_upgrade_connection`. If sign-in is pending, no target is selected,
or the maker wants a different target, follow the bundled
`../connect/SKILL.md` flow: Microsoft sign-in, explicit environment selection,
then explicit Dev agent selection. Never invoke an ADK setup workflow.
Show the selected account, environment and agent before previewing.
For a remote preview, pass the maker's chosen `environmentId` directly
to `list_upgrade_agents` and both chosen IDs to `open_starter_package_upgrade`
when those inputs are available. Skip the two selection writes. This does
not save a target; use the returned `sessionId` for the rest of that review.
Questions about upgrades do not require sign-in.

## Tool availability

Prefer the `ess-starter-package-upgrades` MCP tools. Check whether
`open_starter_package_upgrade` is available in this conversation.

When it's available, continue to **Open the review**.

When it isn't, ask the user to enable the installed plugin's MCP server in
the host's customization settings, or use **Command-line fallback**. In a
remote host such as Copilot Cowork, the tools come from the server the maker
runs on their own computer or in their own codespace: ask them to start it
(`server.py --serve`) and check the connector. The command-line fallback isn't
available there.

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

  > If the review panel appeared, compare the conflicts and make your choices
  > there. Otherwise, I can walk you through each conflict here.

  Then end the turn.

The panel owns the review once it's showing. Don't call
`review_starter_package_upgrade` from chat for a review the maker is working
on in the panel.

The panel starts with the available update and its preview details. **Next**
goes straight to the summary only if the preview explicitly lists zero
conflicts. Otherwise the maker opens **Review conflicts**, compares items by
component type, and selects **Review changes** after deciding every item. Both
versions are shown side by side, read only: YAML for topics, connection
references and environment variables, and text for instructions. **Confirm
choice** records the maker's version or the template for the item; canceling
discards the unconfirmed choice. The summary shows **Update agent** turned off
and says nothing changed. In hosts that offer it, the review opens full screen.
**Open merge editor** keeps both sources read-only above an editable merged
result. The maker can choose each highlighted section or edit the result, then
select **Use merged version**. Moving to a conflict, or clicking it in either
pane, shows it in both sources and the result. Each conflict in the result is
labeled with the choice made so far, and the toolbar counts how many have been
reviewed. Structured instructions show expressions in braces. The server's
Microsoft Object Model parses edits back into structured content. Only the
panel calls `parse_starter_package_merge`; never call it from chat.
Canceling the merge editor discards only its unconfirmed edits.
Where the panel offers **Suggest with GitHub Copilot**, the maker can ask for a
draft of the item they're merging. It runs with the maker's own GitHub Copilot
sign-in, fills only conflicts they haven't reviewed, and is never saved or
applied until they use the merged version. Only the panel calls
`suggest_starter_package_merge`; never call it from chat.
Closing the whole dialog with **Not now**, **X**, or **Escape** before applying
discards all choices and merge drafts. Reopening starts at the introduction.

## Chat review

Use this path only when the maker asks to continue in chat or says the panel
didn't appear.

1. Use the open review's `sessionId`; call `get_starter_package_upgrade` if you
   need it again. Don't open a second review. Each entry in `documents` needs
   a decision, including an **Agent capabilities** entry (it has
   `parentSelectionId`).
2. For each conflict, show its `displayName`, `kind` and `message`. If
   `templateDeleted` is `true`, warn that taking the template deletes the item
   and anything nested under it. When `comparable` is `true`, `makerContent`
   and `templateContent` hold the two versions as JSON; summarize the
   difference in plain words rather than pasting raw JSON. When it's `false`,
   give `reasonMessage`.
3. Ask for one choice per conflict: keep your version, use the template
   version, or (only when `mergeable` is true) use merged content the maker
   has reviewed explicitly. Never silently generate or approve a custom merge.
4. Call `review_starter_package_upgrade` with exactly one decision per
   entry in `documents`: `{selectionId, resolution}`. Only `UseCustom` also includes
   `mergedContent`: the reviewed document's JSON object or plain instruction
   text, never component IDs or an API change set. Preserve `$kind` and identity
   fields; do not flatten structured instructions. If it fails, explain the error, fix
   that decision with the maker, and review again.
5. Show the returned summary: version change, automatic changes, each
   conflict's choice, every deletion, and action-required items. When
   `applyAvailable` is `false`, say that updating from the plugin isn't
   available yet and nothing in the agent changed.

## Results

These statuses come from settling an upgrade that an earlier version of the
plugin sent. Report the returned `status` and `message`. Never say the upgrade
was applied unless `status` is `applied`.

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

An upgrade an earlier version sent but didn't confirm locks new reviews for
this agent until it's settled. Never retry the apply.

Check and dismiss use the connection's saved target, not the IDs supplied
for a remote preview. First verify `get_upgrade_connection` matches the
intended account, tenant, environment and agent (`details.target` for a
blocked preview). If not, follow the connection skill's saved-target flow
with the maker before checking or dismissing anything.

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
| `invalid_decision`, `duplicate_selection`, `unknown_selection` | Use one selectionId and resolution per conflict. Only UseCustom includes the reviewed mergedContent. Fix it with the maker, then review again. |
| `invalid_custom`, `custom_unsupported` | Fix the merged content without changing identity fields, or choose the maker/template version. Never bypass validation. |
| `session_unavailable`, `target_changed`                        | Start a new review for the selected agent.                                                                                    |
| `permission_denied`                                            | For 403, ask the tenant administrator for environment and agent editor access, or ask a maker with that access to run the upgrade. For 401, use `connect_upgrade_account` again. |
| `upgrade_unavailable` (405)                                    | Starter package upgrades are disabled. Check availability with the administrator. |
| `agent_unavailable` (404)                                      | Check the selected agent, starter package and pinned revision before opening another review. |
| `preview_failed`, `connection_failed`, `readback_failed`       | If `retryable` is `true`, try again in a moment. Show `details.requestId` and `details.correlationId` when present so the package owner can trace the failure. |
| `apply_unavailable`                                            | Updating from the plugin isn't available yet. Nothing changed; don't look for another way to apply. |
| `dependencies_missing` | Restart the plugin through its `uv` launch command to provision its own Python dependencies. |
| `suggestion_unavailable`, `suggestion_sign_in_required`, `suggestion_busy`, `suggestion_timeout`, `suggestion_failed`, `suggestion_invalid` | Shown in the panel's merge editor. The maker can try again, sign in to GitHub Copilot, or merge the item themselves. Never generate a merge in chat instead. |
| `storage_unavailable`, `workspace_required`, `internal_error`  | Show the message and stop.                                                                                                    |

## Command-line fallback

Local hosts only. Use this when MCP tools aren't available or the maker
prefers it. Resolve the plugin folder from this skill's installed location,
not the workspace. Prefix each command below with:
`uv run --python 3.12 --script <plugin-folder>/server/server.py --cli`.
Each command prints JSON with the same fields as the tools.

1. `open` reads the review, with each conflict's two versions as JSON.
2. Write a decisions JSON list, one entry per conflict:
   `{"selectionId": "...", "resolution": "KeepMaker"}` or
   `{"selectionId": "...", "resolution": "TakeTemplate"}`.
   For a supported custom merge, use
   `{"selectionId": "...", "resolution": "UseCustom", "mergedContent": ...}`.
   Obtain the maker's explicit review of that content before submitting.
3. `review --session-id <id> --decisions <file>`
   returns the summary. Show it; nothing in the agent changes.
4. For an uncertain result left by an earlier version, run `reconcile`. Only
   after the maker checks the agent and asks to dismiss, run `dismiss --yes`.

## Rules

- Never invent a `sessionId`, `reviewId`, `selectionId`, version, status or
  result.
- Applying isn't available yet. Never claim the agent was updated, and never
  look for another way to change it.
- Never retry an earlier apply after an error or uncertain result.
- Never choose a resolution for the maker. Recommend only when asked.
- Don't drive the same review from chat and the panel at once.
- Don't describe the upgrade as published or live; it changes the draft only.
