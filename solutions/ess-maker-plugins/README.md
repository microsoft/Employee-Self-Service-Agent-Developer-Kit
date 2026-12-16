# ESS maker plugins

Standalone agent plugins for ESS makers. Each subfolder with a `plugin.json` is
one plugin, listed in this repository's marketplace catalogs
(`.github/plugin`, `.claude-plugin` and `.agents/plugins`).

| Plugin | What it does |
|---|---|
| [`starter-package-upgrades`](starter-package-upgrades/) | Review a Dev agent's starter package update and conflicts side by side; applying is not yet available |

Design notes: [how `starter-package-upgrades` signs in and calls the APIs](docs/starter-package-upgrades-authentication.md).

## Build

```text
python scripts/build.py
```

Plugin tooling lives in `scripts/`, separate from the plugins it builds. The
build uses only the Python standard library. It writes to `dist/`, which git
ignores:

| Output | Contents |
|---|---|
| `<plugin-name>-<version>.zip` | One plugin, ready for a host's local plugin folder or Claude **Upload plugin** |
| `ess-maker-plugins-marketplace.zip` | Every plugin under `plugins/`, with the repository's catalogs pointing at them |
| `<plugin-name>-cowork-<version>.zip` | A Copilot Cowork package, only with `--cowork-mcp-url`; a build without it names the plugins that have one |
| `SHA256SUMS` | Checksums of the archives above |

Before writing anything, the build checks that each plugin's `plugin.json`,
`.claude-plugin/plugin.json` and `agency.json` agree on its name and version,
and that every catalog lists every plugin at that version. It also checks each
plugin's own rules. A failed check lists every problem and leaves `dist/` as it
was. Archive writes are staged before replacing the previous distribution, and
checksums are published last. A rebuild then removes superseded archives and leaves
other files alone. Identical input bytes produce identical archives; cross-platform
build identity remains a separate validation gate.

CI builds every plugin and uploads `dist/` as the `ess-maker-plugins` artifact.

## Plugin layout

A plugin ships its host manifests (`plugin.json`, `mcp.json`, `.mcp.json`,
`.claude-plugin/plugin.json`, `agency.json`), `README.md`, `LICENSE`, and its
`agents/`, `commands/`, `hooks/`, `server/` and `skills/` folders, plus reverse-domain
client-extension folders such as `com.github.copilot/`. Plugin names follow
[Agent Plugins 1.0](https://agent-plugins.org/), including period-separated names;
this repository requires semantic release versions for its distribution formats.
Files resolving outside the plugin root are refused. Hidden files except the
listed host manifests, `app/`, other development folders, caches and build output
never ship. The builder's explicit file-type allowlist is a packaging policy,
not a restriction imposed by the standard.

An optional `package.py` in the plugin holds its packaging rules:

- `REQUIRED`: files that must exist, such as a built UI.
- `check(root)`: raises `ValueError` to stop the build, for example when a
  generated file is out of date.
- `COWORK`: names, descriptions, accent color, privacy and terms URLs, and the
  connector for a Cowork package. Without it, the plugin has no Cowork package.

## Copilot Cowork packages

A Cowork plugin is a Microsoft 365 app package. Its connector URL is fixed in
the package, so each maker builds one for the server they run:

```text
python scripts/build.py --cowork-mcp-url https://<tunnel>-8765.<region>.devtunnels.ms/starter-package-upgrades/mcp
```

The package holds a manifest version 1.29 `manifest.json`, generated
`color.png` and `outline.png` icons, the plugin's skills, and one
`remoteMcpServer` connector with `authorization` type `None`. The app ID is
derived from the plugin and the URL, so it stays stable for the same server.
When more than one plugin has a Cowork package, name it:
`--cowork-mcp-url starter-package-upgrades=https://…/starter-package-upgrades/mcp`. The build also checks
the skills against Cowork's rules: kebab-case names that match their folders,
descriptions up to 1024 characters, and at most 20 companion files with safe
names.

See each plugin's README for how its server runs and what's been verified.
