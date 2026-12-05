# Starter package upgrade review app

Source for the MCP App that the `ess-starter-package-upgrades` server serves as
`ui://starter-package-upgrades/merge-review.html`. It shows each upgrade
conflict side by side (CodeMirror merge view: YAML for topics, connection
references and environment variables; Markdown for instructions) and lets the
maker keep their version, take the template's, or merge by hand before
confirming the apply.

Makers don't need Node. The built app is committed:

- `../ui/merge-review.html` — one self-contained file. All script and styles are
  inline; it loads nothing from the network at runtime.
- `../ui/THIRD_PARTY_NOTICES.txt` — licenses of the packages bundled into it.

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
stale build fails, and CI rebuilds the app and fails if `../ui/` differs from
what's committed.
