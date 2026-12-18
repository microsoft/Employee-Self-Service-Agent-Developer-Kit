# Starter package upgrade review app

Source for the MCP App that the `ess-starter-package-upgrades` server serves as
`ui://starter-package-upgrades/merge-review.html`. It walks the maker through
an upgrade the way the Copilot Studio update dialog does: what's new, the
conflicts to review, a side-by-side comparison of each conflict (YAML for
topics, connection references and environment variables; text for
instructions), and a summary of the choices. For each conflict the maker keeps
their version, uses the template version, or opens the three-pane merge editor.
The two sources stay read-only above an editable merged result. Conflict
navigation and **Keep your version**, **Use template version**, and **Keep both**
act on the highlighted section; **Use merged version** confirms the edited
content. Each action can be undone without undoing another conflict's choice.

The server uses the [Microsoft Object Model installation](../README.md#install)
for both views. The iframe only highlights text. Topics use `kind: AdaptiveDialog`
YAML, and structured instructions use `TemplateLine` text with expressions in
braces. Plain instructions stay plain text. The read-only, app-only
`parse_starter_package_merge` tool checks structured edits against the caller's
saved review, including the required root, duplicate keys and locked identity
fields. It returns document content, never a component row or change set.
The server validates `UseCustom` again before review. The minimalBots component
read and the starter-package change sets remain JSON; the editor does not
save via a separate component update. Custom merging is unavailable for template deletions, unsupported
kinds, or missing comparison content; the two original choices remain available.

`ComponentType` in `src/model/types.ts` and `server/starter_package_upgrades/contract.py`
is the allowlist for custom editing: topics, agent instructions, agent
capabilities, connection references, and environment-variable values. Existing
wire values stay unchanged. Environment-variable values do not include
global-variable components. Unknown kinds (including skills and a stand-alone
`gptCapabilities` item) stay visible with **Keep your version** / **Use template
version**, even if a saved view incorrectly marks them mergeable.

The service reports the agent's configuration (its GPT component: instructions,
conversation starters and `metadata.gptCapabilities`, such as `searchPeople`) as
one conflict, whether its selection id starts with `instructions:` or
`agentConfiguration:`. When the capabilities differ, the server adds an **Agent
capabilities** item (`<selection id>#agentCapabilities`, with
`parentSelectionId`) so the maker decides instructions and capabilities in
separate sections. Capabilities are shown as YAML; an edited version may set
only settings that either version has, and switches them to `true` or `false`.
The server folds both choices into the one decision the service takes: the same
version for both stays that version, and any other mix becomes one custom
replacement of the maker's row with each part's chosen content, which keeps the
maker's conversation starters. Each part gets its own check after an upgrade.

The review lists items by type. **Instructions** and **Agent capabilities**
hold one item each, so selecting either shows its comparison, version choices
and merge editor in place of a list, named for the setting rather than the
agent, and records a choice as soon as it's made. Other types list their items,
and each opens a comparison with **Confirm choice**.

**Suggest with GitHub Copilot** in the merge editor asks the
`suggest_starter_package_merge` tool (visible to the app only) for a draft. The
server sends both versions of that one item to GitHub Copilot using the server
computer's Copilot CLI sign-in, checks the reply like an edited version, and
returns it. Remote mode assumes a personal server. If the tool answers
`still_working`, the editor polls in the same MCP session for about 3 minutes.
Asking again retrieves the same job while it's running or for 2 minutes after
it finishes if the result hasn't been collected. Closing the editor stops
polling and discards late replies, even if the maker reopens the same item.
The editor fills only conflicts the maker hasn't reviewed, marks them **Suggested**
until reviewed, drops changes outside the highlighted conflicts, and applies the
draft as one undoable step. Nothing is saved or applied until the maker uses the
merged version and confirms the review. The button appears only when the view
reports `suggestionsAvailable: true`.

To support another type, extend both enums and add its content projection, locked
identity fields, custom replacement validation, reconciliation fingerprint, and UI
label. Cover the full document-to-review path and unsupported-kind fallback with
tests before advertising the new type; adding an enum member alone is insufficient.

In this release the summary ends with **Update agent** turned off. The app
reviews choices but never applies them, because the review result reports
`applyAvailable: false`. The progress, success and error screens are in place
for when applying is turned on.

The review uses the space the host grants it. **Review conflicts** requests
fullscreen when the host offers it (Cowork's inline view is at most 720 by 640
CSS pixels). At 720 pixels wide or less, or 480 pixels tall or less, a
component picker replaces the category sidebar. At 560 pixels wide or less
the comparison becomes one unified diff and the categories become a row of
chips. In fullscreen, the dialog screens keep a 784-pixel column. Shrinking a
fullscreen review across the compact threshold requests inline mode if the
host offers it. Resizing never resets the maker's pending choice. Closing with
**Not now**, **Cancel**, **X**, or **Escape** before applying discards the
reviewed choices; reopening starts at the update introduction. The comparison's
own **Cancel** returns to the list without committing the pending choice.
The merge editor's **Cancel** discards only its unconfirmed draft and returns to
comparison. Previously confirmed merged content remains available for editing.
Changing it from the summary requires a new review and confirmation.

Closing while applying does not cancel the server operation. A compact message
bar retains the current progress, confirmed result or error and reopens the
dialog. Success also reminds the maker to review, test and publish the draft.
Setup requirements remain separate warnings, not failed updates.

`src/model/constants.ts` exports `ERROR_MESSAGES`, `ERROR_TITLES` and
`API_ERROR_CODES`. The dictionary covers preview and apply failures, including
400/403/404/405/409/412/413/500 and sign-in failures. Recovery never repeats an
apply: 409/412 require a fresh review; non-retryable errors offer **Close**;
uncertain outcomes offer **Check result**. Local adapter diagnostics and
request/correlation IDs remain available. Each ID uses the top-level error
details when present, falling back to `details.outcome` for apply rejections.

The widget follows the update dialog's visual language inside the MCP host.
It cannot lock the host's editor or publish actions, and does not invent
publisher release notes, historical update descriptions or setup-flow links
that the tool result does not provide. A custom decision sends only
`selectionId`, `resolution: "UseCustom"` and `mergedContent`. The server binds
that content to the previewed row and preserves its identity and other metadata;
the browser cannot supply an arbitrary API change set.

The app talks only to the host: it reads the opened review from the tool
result and calls the server's tools through the host. It never calls Copilot
Studio or Power Platform, and its content security policy allows no network
origins. If the host withholds the result's data (Cowork passes at most
64 KiB), the app opens the review itself. That call only reads. When a remote
read answers `still_working`, the app repeats the same call. That joins the
running work instead of starting it again. An apply that's still running
(`apply_pending`, `apply_in_progress`) offers only **Check result**. Even an
unexpected `still_working` response to apply is treated as unconfirmed, never
retried.

Makers don't need Node. The built app is committed:

- `../server/ui/merge-review.html` — one self-contained file. All script and styles are
  inline; it loads nothing from the network at runtime.
- `../server/ui/THIRD_PARTY_NOTICES.txt` — licenses of the packages bundled into it.

Both are generated. Don't edit them by hand.

## Rebuild

After changing anything in this folder, rebuild and commit the output:

```text
npm ci
npm run typecheck
npm run build
```

The app uses React, TypeScript, Vite and Fluent UI React v9 with the M365
themes. The views are authored in TSX and styles in TypeScript through Fluent's
styling APIs; there are no author-maintained HTML or CSS files. `build.mjs`
generates the document shell and inlines the bundled app into
`../server/ui/merge-review.html`. The server reads that local artifact when
serving the MCP App resource; host-side caching is not assumed.

Only the CodeMirror comparison and merge editor use React lazy loading and Suspense;
the rest of the interface loads eagerly. The single-file bundle includes the
editor code, so this defers editor loading and mounting, not its download, and
requires no additional network requests. Dependencies are pinned
to exact versions in `package.json` and `package-lock.json`; Node
`^20.19.0 || >=22.12.0` is required.

The generated marker in `merge-review.html` records a `source-sha256` of the app
sources (`build.mjs`, `package.json`, the versions and integrity hashes in
`package-lock.json`, `tsconfig.json`, and everything under `src/` and
`licenses/`). A test recomputes it so a
stale build fails, and CI rebuilds the app and fails if `../server/ui/` differs from
what's committed.

The pinned `@fluentui/react-icons` package omits its license file. The copy
in `licenses/` is the [upstream MIT license at the corresponding release
commit](https://github.com/microsoft/fluentui-system-icons/blob/e85490c6edec49b91c5e8a5afc0a6d20bb60ece0/LICENSE).
