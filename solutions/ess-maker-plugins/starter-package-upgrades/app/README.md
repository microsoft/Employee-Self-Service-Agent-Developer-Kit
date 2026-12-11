# Starter package upgrade review app

Source for the MCP App that the `ess-starter-package-upgrades` server serves as
`ui://starter-package-upgrades/merge-review.html`. It shows each upgrade
conflict side by side (CodeMirror merge view: YAML for topics, connection
references and environment variables; Markdown for instructions) and lets the
maker keep their version, take the template's, or merge by hand before
confirming the apply.

The review uses the editor space the host grants it. At 720 CSS pixels wide
or less, or 480 pixels tall or less, a component picker replaces the sidebar
so the diff has more room. Shrinking a roomy fullscreen review across either
threshold requests inline mode if the host offers it. The compact layout
also works if the host stays fullscreen; growing the editor does not force
fullscreen or reset the maker's choices.

Comparison keeps both sources read-only. **Open merge editor** requests the
full host viewport and opens a third, editable pane beneath them. Up revisits
the previous difference; Down seeks the next unreviewed difference, wrapping
in document order. Both source panes and the result scroll to the block.
Choosing a source, keeping both (maker first), or editing the block reviews it.
**Use merged version** returns the bottom pane's text to comparison as a
pending choice; **Confirm choice** records it locally. Neither button applies
the update. Only the final confirmed review can send the custom component.

The app talks only to the host: it reads the opened review from the tool
result and calls the server's tools through the host. It never calls Copilot
Studio or Power Platform, and its content security policy allows no network
origins. If the host withholds the result's data (Cowork passes at most
64 KiB), the app opens the review itself. That call only reads. When a remote
server answers `still_working`, the app repeats the same call. That joins the
running work instead of starting it again. An apply that's still running
(`apply_pending`, `apply_in_progress`) offers only **Check result**.

Makers don't need Node. The built app is committed:

- `../server/ui/merge-review.html` — one self-contained file. All script and styles are
  inline; it loads nothing from the network at runtime.
- `../server/ui/THIRD_PARTY_NOTICES.txt` — licenses of the packages bundled into it.

Both are generated. Don't edit them by hand.

## Rebuild

After changing anything in this folder, rebuild and commit the output:

```text
npm ci
npm run build
```

Dependencies are pinned to exact versions in `package.json` and
`package-lock.json`.

The first line of `merge-review.html` records a `source-sha256` of the app
sources (`build.mjs`, `package.json`, the versions and integrity hashes in
`package-lock.json`, and everything under `src/`). A test recomputes it so a
stale build fails, and CI rebuilds the app and fails if `../server/ui/` differs from
what's committed.
