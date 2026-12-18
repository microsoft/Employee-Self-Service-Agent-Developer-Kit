# Changelog

## 0.4.46 (POC)

- The upgrade editor now uses the Microsoft Object Model on the server for
  Copilot Studio YAML, structured instructions and AI drafts. Structured
  comparisons need .NET 10 and the plugin's locked NuGet packages.
- Bundle starter package upgrades plugin 0.3.9. When the agent's capabilities,
  such as people search, differ from the template's, the review shows them as
  their own **Agent capabilities** item next to **Instructions**, and applies
  both choices together. Selecting either shows its comparison right away,
  without a one-item list. The merge editor adds **Suggest with GitHub Copilot**:
  a draft for the conflicts you haven't reviewed. Personal remote servers
  also offer suggestions using the server computer's GitHub Copilot sign-in.
  The editor ignores late replies after you close it. Suggestions never
  apply changes to the agent. Accepts the service's `agentConfiguration:` selection ids.
  Remote previews can use the maker's chosen environment and agent without
  saving a target. Summary-only reviews are marked read-only.

## 0.4.45 (POC)

- Bundle starter package upgrades plugin 0.3.8. Remote mode can run on your own
  computer: `--serve --tunnel devtunnel` publishes it through a persistent
  Microsoft dev tunnel, signed in with your GitHub account, so the connector
  URL stays the same from one start to the next. The connector URL moves to
  `/starter-package-upgrades/mcp`; rebuild Cowork packages made for `/mcp`.
  Opening the server's address in a browser lists its tools.

## 0.4.44 (POC)

- Bundle starter package upgrades plugin 0.3.7. In the merge editor each pane
  now scrolls on its own. Moving to a conflict, or clicking it in either source
  or in the merged result, outlines it in all three panes without moving the
  rest of the review. The result labels each conflict with the choice made so
  far, and the toolbar counts how many have been reviewed.

## 0.4.43 (POC)

- Bundle starter package upgrades plugin 0.3.6. Its server installs
  `cryptography` only from prebuilt wheels, so it starts on Windows ARM64
  without a Rust or Visual C++ toolchain.

## 0.4.42 (POC)

- Remove the legacy upgrade-server migration gate. The bundled plugin's
  readiness now reads only the workspace plugin settings: a local opt-out
  disables it and an explicitly enabled marketplace copy blocks it. Python is no
  longer needed for this check, and `.vscode/mcp.json` changes no longer close
  the gate. Earlier versions can't verify readiness with the current Maker Kit.
- Bundle starter package upgrades plugin 0.3.5. Instructions and topic conflicts
  now open in the side-by-side merge view, and reopening a saved review rebuilds
  that view from its saved rows without a new preview. The plugin build rejects
  a review app that is out of date with its sources.

## 0.4.41 (POC)

- Contribute the separately built starter package upgrades plugin through native
  `chatPlugins` support on VS Code 1.150+. No personal plugin settings are changed.
- Gate discovery on workspace trust, local opt-out, and a read-only legacy
  migration check. Legacy registrations or pending/unreadable attempts block the
  replacement until resolved and the window is reloaded.
- Verify the complete canonical plugin file set before bundling the separately
  built ZIP; reject stale omissions, duplicate paths and source drift.

## 0.4.40 (POC)

- Fetch and fast-forward only the distribution release branch during updates, including in older all-branch clones.
- Recheck the branch before updating, preserve local edits and commits, and distinguish missing Git objects from ordinary update failures.

## 0.4.39 (POC)

- Enable Create and Update topic entry points and align their labels and walkthroughs with native DA Dev authoring. Saving does not activate or publish topics.

## 0.4.38 (POC)

- Added **Post an announcement** to the guided Customization rail. The action
  opens a guided Copilot chat for announcements in the selected deployed ESS
  agent, with setup enforced by the skill.
- Current and archived announcement limits apply per tenant and agent, not
  across every agent in the organization. Audience targeting is optional.
- Retained the guided layout, topic availability gates, and the landing-page
  action and tutorial from the current upstream extension.

## 0.4.37 (POC)

- The landing-page tutorial presents accent colors, categorized starter prompts, quick links, and Stay up to date. ([PR 392 - Stay up to date-only configuration](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/pull/392))

## 0.4.36 (POC)

- Start the Maker guided experience earlier during VS Code startup and retain
  first-run state only after the essential rail, walkthrough, and Chat commands
  succeed.

## 0.4.35 (POC)

- **Topic actions stop at the DA capability gate.** **Create a topic** and
  **Update a topic** now send explicit topic intent so direct and legacy
  commands show the applicable "not yet available" message instead of entering
  retained legacy authoring flows. Their extension labels include **(Coming
  Soon)** so availability is clear before the maker selects either action.

## 0.4.34 (POC)

- **Customize landing page** opens `/landing-page` and appears immediately after **Push to Copilot Studio** at the bottom of the **Customization** tree. Customization actions are always clickable; the Getting started walkthrough asks users to complete setup first. The detailed tutorial follows the same action order. ([PR 311 - Align landing-page quick action](https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/pull/311))

## 0.4.33 (POC)

- **Honor the current installer mode on every activation.** The extension now
  resolves `essMaker.mode` fresh on each activation and dispatches on it, so
  re-running the installer in another mode (or opening a workspace with a
  different selected mode) takes effect immediately. Global state is used only
  for first-run tracking and legacy back-compat, never as the source of truth.
- **Migrate legacy chat-only installs to the guided layout.** A one-time,
  versioned migration silently restores the pre-chat-only chrome (menus, status
  bar, tabs, title bar, etc.) that older Maker installs hid, then lets the
  minimal guided layout re-snapshot the restored originals. Upgraders no longer
  retain globally hidden chrome that contradicts the guided-layout contract.
- **Removed obsolete chat-only commands.** `essMaker.applyMakerLayout` and
  `essMaker.startChatOnly` are gone; the guided layout is applied via
  `essMaker.openGuidedLayout`, and `essMaker.restoreStandardLayout` still
  restores the default VS Code layout.
- **Docs match the user-driven setup flow.** Installer scripts, `setup/README.md`,
  the extension description, and this changelog no longer claim `/setup` is
  requested automatically or describe the old chat-only toggle layout.

## 0.4.32 (POC)

- **Rail + walkthrough UX overhaul.** The **Quick start** panel is now a simple
  tree (matching Customization and Help) with **Tutorial** then **Start setup**;
  once setup completes, **Start setup** turns green and shows the connected
  account. **Customization** lists Customize landing page, Create a topic,
  Update a topic, Scan for issues, Run a flightcheck, Generate tests, and Push
  to Copilot Studio — all always clickable, with a one-line "complete setup
  first" nudge shown above them until setup is done. **Help** is trimmed to
  **Documentation** only. The three panels open at ~20% / 70% / 10% height. The
  getting-started walkthrough is reduced to two steps — **What ADK does** and
  **Getting started** — with clearer onboarding copy and prompt guidance.
- **Customization onboarding guidance moved to the Getting started walkthrough.**
  The "complete setup first" guidance now lives in the Getting started step in
  the editor area, keeping the **Customization** panel a clean list of options.
- **Developer mode no longer auto-runs `/setup`.** `/setup` is now user-driven
  in both modes. The installer opens the workspace (no `code chat "/setup"`),
  and the extension no longer re-injects `/setup` on Developer-mode reopens —
  it just re-shows the rendered README preview. Run `/setup` yourself in
  Copilot Chat (or via the guided rail's **Start setup**) when ready.
- **Reveal the rail → guided welcome (Developer mode).** Clicking the "Agent
  Developer Kit" activity-bar icon in Developer mode now closes the static
  README preview and opens the getting-started walkthrough (the welcome
  panel), transitioning into the guided experience on demand. Fires once per
  session and only for a genuine user reveal — Maker mode's first-run layout
  and passive launch-time restores are unaffected.
- **Guided layout for Maker mode.** Maker mode now opens the "Agent
  Developer Kit" activity-bar rail — a **Quick start** panel, a
  **Customization** list of every skill, and a **Help** view — alongside a
  native VS Code walkthrough (`essMaker.gettingStarted`) and Copilot Chat,
  instead of the chat-only welcome rail. The terminal installer still owns
  the Maker/Developer choice and writes `essMaker.mode`; the extension reads
  the resolved value (canonical `maker`/`developer`, legacy `lite`/`standard`
  normalized via `normalizeInstallerMode`) and dispatches Maker → guided
  layout, Developer → default VS Code + README preview. New commands:
  `essMaker.openGuidedLayout`, `essMaker.openIntroduction`,
  `essMaker.openDocs`, `essMaker.runUpdate`.
- **Developer mode README preview.** Developer mode opens the rendered README
  preview on first launch and re-shows it on every later reopen. `/setup` is
  user-driven — neither the installer nor the extension runs or re-sends it.
- **"New to VS Code?" onboarding** added to the root README with screenshots
  pointing to the rocket icon and the guided view.

## 0.4.28 (POC)

- **Mode prompt lives in the installer CLI.** The consolidated installer
  (`setup/Install-EssAdk.ps1` on Windows, `setup/install-ess-adk.sh` on
  macOS) asks the Maker/Developer question in the terminal before it
  launches VS Code, and writes the resolved mode to `essMaker.mode` in
  `settings.json`. The extension trusts that value: blank / `prompt`
  values silently default to Maker on first activation, so a stray VS
  Code window that never went through the installer still lands
  deterministically without any first-launch modal.

## 0.4.27 (POC)

- **Modes renamed: Lite -> Maker (default), Standard -> Developer.**
  User research showed "Lite" undersold the mode (it is a full,
  streamlined chat-first UX, not a cut-down one) and "Standard" was not
  really standard (it still opens Copilot Chat and runs `/setup` on
  first launch). A new `setup/bootstrap-dev.ps1` shortcut mirrors the
  existing `bootstrap-lite.ps1`. The `essMaker.mode` setting accepts
  the new values (`maker`, `developer`) and still accepts the legacy
  values (`lite`, `standard`) so pinned CI, docs, and previously-
  installed users are not disrupted; legacy values are normalized on
  read at the top of `firstInstallDispatch`. The
  `essMaker.restoreStandardLayout` command ID is preserved (its
  user-facing title is now "Restore Developer Layout"). The persisted
  on-disk key `essMaker.liteMode.v1` is likewise preserved so existing
  users do not lose their layout preference. macOS gets a matching
  `bootstrap-dev-mac.sh` shortcut; `bootstrap-lite-mac.sh` continues
  to work and pins Maker mode. The installer emits an additional
  `installMode` telemetry dimension (maker | developer | prompt, or
  legacy lite | standard).

## 0.4.26 (POC)

- **Windows installer consolidation.** One `bootstrap.ps1` drives both
  experiences (see ADO #7895603) and forwards the chosen mode into the
  extension via the `essMaker.mode` global setting so subsequent
  launches skip any prompt. Legacy invocations that pin
  `essMaker.mode` to `lite` or `standard` (including the back-compat
  `bootstrap-lite.ps1` shim) bypass the terminal prompt.

## 0.4.25 (POC)

- **Customize landing page** is available in Quick Actions. The setup-gated action opens a guided Copilot chat for branding, quick links, starter prompts, and insight cards.

## 0.4.24 (POC)

- **Auto-update nudge.** On VS Code startup, the extension now checks
  whether the local ESS ADK clone is behind `origin/main` (via
  `git ls-remote` vs the local `HEAD`) and, if so, shows a non-blocking
  notification. When the number of commits behind can be determined it
  is shown ("Your ESS ADK is N commits behind. Please update now to get
  the latest."); otherwise it falls back to a generic
  "A newer version of the ESS ADK is available." message, always with
  **Update now** and **Later** actions.
  - **Update now** runs `git pull --ff-only` and offers a window reload.
  - **Later** (or dismissing) re-asks on the next startup — there is
    intentionally no permanent per-user "don't ask again", so makers
    stay on the latest ADK. The check also re-runs every 4 hours within
    a long-lived session, so leaving VS Code open doesn't defer the
    nudge indefinitely.
  - Only fires when the clone is on `main` (developers on feature
    branches are never nagged), and degrades gracefully when offline,
    on a dirty tree, or on a diverged (non-fast-forward) clone.
  - Detects when the pulled repo ships a newer extension than the
    installed VSIX (a code pull doesn't refresh the extension) and
    prompts reinstall/reload instead.
  - A new `essMaker.autoUpdateCheck` setting (default `true`) lets IT
    disable the nudge on managed boxes (the only supported opt-out).

## 0.4.22 (POC)

- **Tutorial is now a custom webview panel** — no checkboxes, no step
  indicators. All tutorial content renders as a single scrollable page
  with a table-of-contents nav bar.
- **Tutorial opens beside the chat** instead of replacing it. On first
  install the tutorial appears on the left with `/setup` chat on the
  right. The "View tutorial" button opens it next to whatever is
  currently focused.
- Removed VS Code walkthrough registration from `package.json`.

## 0.4.21 (POC)

- **Getting Started walkthrough + chat side-by-side on first install.**
  New users land on a split-editor layout: the Getting Started
  walkthrough ("Customize your ESS agent") on the left, and a `/setup`
  chat already running on the right. The walkthrough explains each
  stage (Connect → Create → Scan → FlightCheck → Push) with buttons
  that open the corresponding slash command. On subsequent VS Code
  launches, the extension skips the walkthrough and goes directly to
  the full-screen `/setup` chat as before.
- Bumps `APPLIED_KEY` to `v6` so existing installs see the walkthrough
  once on upgrade.

## 0.4.20 (POC)

- **The fix that finally worked.** The installer now launches `code .`
  (workspace only) instead of `code chat /setup` when this extension
  is installed, and the extension itself opens the chat in the editor
  area and submits /setup. This produces ONE full-width chat in the
  center editor area — no narrow aux-bar chat, no empty side-effect
  chat editor, no menu bar, no activity bar. Just Quick Actions on
  the left and a full-screen `/setup` chat in the middle.
- Implementation: after a 2s wait for VS Code to settle, the extension
  closes all editor tabs via the `tabGroups` API (the side-effect
  empty chat editor is a chat tab — `closeAllEditors` doesn't touch
  it, but `tabGroups.close(tabs)` does), then opens a fresh chat in
  the editor area, focuses its input, and injects `/setup` via
  clipboard paste (the most reliable way — `chat.open({query,
  location:'editor'})` silently drops the query and the `type`
  command isn't always honoured by the chat input). Aux bar is then
  hidden for cleanliness.
- Bumps `APPLIED_KEY` to `v4` so existing installs re-run the layout
  once.

## 0.4.8 (POC)

- Try the `type` command to inject `/setup` into a freshly-opened
  chat-in-editor. The various `chat.open` shapes with `{ query, location }`
  opened a chat editor but silently dropped the query — using the
  built-in `type` keystroke handler is the same path VS Code itself
  uses for "Run Selection in Terminal" and works on any focused input.
- Close the aux bar TWICE — before and after the chat-in-editor opens —
  because some VS Code builds reopen it when a new chat session is
  created.

## 0.4.7 (POC)

- New strategy: let the installer's `code chat /setup` create the chat
  session (this part has always worked — /setup gets pre-filled and
  submitted), and have the extension MOVE that session to the editor
  area instead of creating its own. Sequence: wait 600 ms for the chat
  to be wired up, focus the chat view, call
  `workbench.action.chat.openInEditor` (which moves the active chat to
  an editor tab), then close the aux bar. End result: one full-screen
  chat in the editor with /setup running.
- Reverts the 0.4.5 installer takeover (extension was opening a parallel
  empty chat) — installer keeps invoking `code chat /setup`.

## 0.4.6 (POC)

- Try `workbench.action.chat.open` with the documented
  `location: 'editor'` option first when opening the /setup chat — this
  is the public API path that reliably opens chat in the editor area
  with a pre-filled query. Falls through to several alternative shapes
  (mode='editor', open-then-move, clipboard paste) on older VS Code
  builds so we don't lose /setup if the public shape changes again.
- Reorder the layout-apply: close all editors -> open chat with /setup
  in editor -> close aux bar (so the stock GH Copilot Chat aux-bar view
  doesn't reappear after our chat is opened).

## 0.4.5 (POC)

- **Eliminate duplicate chat panels.** The one-shot installer now skips
  its own `code chat /setup` invocation when this extension is present,
  so the extension owns chat-opening end-to-end. Result: exactly one
  full-screen chat in the editor area with `/setup` pre-filled and
  submitted, instead of one chat from the CLI launch + one from the
  extension racing each other.

## 0.4.4 (POC)

- **Coalesce to ONE full-screen chat with /setup auto-running.** The
  previous build was non-destructive to avoid killing the chat from
  `code chat /setup`, but that left the user with two chats: the one
  from the launch (in the aux bar or chat editor depending on prefs)
  AND any other chat surfaces that VS Code restored. Now, on first
  apply, the extension closes the aux bar + all editors and opens
  exactly one chat in the editor area with `/setup` pre-filled and
  submitted. /setup just shows sign-in instructions so re-running it
  costs nothing.

## 0.4.3 (POC)

- **Stop killing the installer's `/setup` chat.** The previous layout-apply
  did `closeAuxiliaryBar` + `closeAllEditors` + `openChatInEditor` on
  every activation, which destroyed the chat that the one-shot installer
  opens via `code chat /setup` and replaced it with an empty chat. Made
  the layout-apply non-destructive: it now only applies the settings,
  collapses the explorer tree, and focuses the Quick Actions container
  — no editor / panel / sidebar closing.
- Dropped `workbench.action.resetViewLocations` from 0.4.2 — it was too
  aggressive (would reset every customized view location, not just ours)
  and didn't actually pull Quick Actions back to the aux bar reliably.
  Quick Actions now opens wherever the user last had it (default per
  package.json is the aux bar).

## 0.4.2 (POC)

- Force the Quick Actions view back to the **auxiliary bar** on every
  layout apply via `workbench.action.resetViewLocations`. It can drift
  into the primary sidebar (via user drag or cached layout-state
  restore), where it ends up stacked under Explorer + Outline + Timeline
  and the action buttons get cut off below the fold. With this fix,
  Quick Actions lives in a dedicated pane on the right, completely
  separate from the file explorer.
- Hardened the explorer-collapse fallback: focus the explorer view,
  yield 150 ms so VS Code finishes mounting it, then send both
  `workbench.files.action.collapseExplorerFolders` and
  `list.collapseAll`. Without the yield, the collapse command was
  firing before the tree existed and silently no-op'd.

## 0.4.1 (POC)

- Collapse the file explorer tree on layout apply so the workspace folder
  (e.g. `ess-maker-skills`) doesn't sit expanded with every top-level file
  taking sidebar space and pushing the Quick Actions buttons below the
  fold. Runs on first install AND every subsequent activation, so the
  collapse sticks across VS Code restarts even if VS Code restores the
  sidebar to its previous expanded state.

## 0.4.0 (POC)

- Quick Action buttons are now **state-aware**: only the next applicable
  step is enabled; later steps are greyed out with a "locked" badge and
  a tooltip explaining which prerequisites they're waiting on.
- Sequence: `Connect` → `Create` → (`Update`/`Scan`/`Flightcheck`/`Evaluate`) → `Push`.
- Completed actions get a green ✓ badge so the user can see where they
  are in the flow.
- State is inferred from the workspace (presence of topic yaml files or
  connection config files) plus what the user has clicked, persisted
  across sessions in globalState.
- New "Reset progress" secondary button to re-lock the steps.

## 0.3.1 (POC)

- Fix: clicking a Quick Action button now actually drives Copilot Chat.
  The previous build called `workbench.action.chat.openInEditor` with a
  `{query}` payload that some builds silently ignored. We now try a
  cascade: `chat.open` with `{query, isPartialQuery:false}` →
  `chat.open(query)` → editor variant → focus-then-open, and explicitly
  call `chat.submit` after. On total failure the slash command is
  copied to the clipboard with a *modal* warning so the failure is
  impossible to miss.

## 0.3.0 (POC)

- Apply chrome-hiding settings at **global (user) scope** instead of
  workspace so menu bar, custom title bar, and activity bar actually
  disappear after reload (workspace-scope was getting overridden by
  user defaults).
- Close the **auxiliary (right) side bar** on apply so Copilot's own
  side chat goes away — chat lives only in the editor center now.
- Re-apply the layout silently on every activation so VS Code's
  restored sidebars/panels get closed again after a reopen.
- Prompt the user to reload the window on first apply (required for
  the menu bar to vanish on Windows).
- Add `window.titleBarStyle: 'custom'` + zen-mode hide settings to the
  bundle for tighter chrome control.

## 0.2.0 (POC)

- Chat-only layout: chat opens in the editor area; explorer, menu bar,
  status bar, tabs, activity bar all hidden.
- New right-hand button rail (Webview view in the secondary side bar)
  with seven big buttons mapped to the ESS slash commands
  (`/setup`, `/create`, `/update`, `/scan`, `/flightcheck`,
  `/evaluate`, `/push`) plus quick "re-apply layout" and
  "switch to standard VS Code" controls.
- `ESS Maker: Start Chat-Only Layout` command to re-trigger the
  apply on demand.
- Walkthrough kept as a fallback; the button rail is the primary surface.

## 0.1.0 (POC)

- Initial proof-of-concept.
- Apply / restore maker layout (workspace scope).
- Welcome walkthrough with five big-button steps mapped to ESS slash commands.
- Auto-apply layout + open walkthrough on first activation.
