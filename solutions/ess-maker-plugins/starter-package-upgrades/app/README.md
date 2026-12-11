# Starter package upgrade review app

Source for the MCP App that the `ess-starter-package-upgrades` server serves as
`ui://starter-package-upgrades/merge-review.html`. It walks the maker through
an upgrade the way the Copilot Studio update dialog does: what's new, the
conflicts to review, a side-by-side comparison of each conflict (YAML for
topics, connection references and environment variables; text for
instructions), and a summary of the choices. For each conflict the maker keeps
their version or uses the template version. Both versions are read-only. This
release has no merge editor.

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
host offers it. Resizing never resets the maker's pending choice.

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
