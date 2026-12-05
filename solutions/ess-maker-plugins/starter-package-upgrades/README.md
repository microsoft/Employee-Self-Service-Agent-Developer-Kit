# Starter Package Upgrades plugin

A GitHub Copilot plugin that moves a Dev ESS agent to the latest starter
package version. Changes only the template made merge automatically. For each
conflict, a component that both the maker and the template changed, the maker
keeps their version, takes the template's, or merges by hand in a side-by-side
review panel. Nothing is applied until the maker confirms the summary.

The upgrade changes the agent's draft in Copilot Studio only. It doesn't
publish, and it doesn't change Test or Production.

The plugin packages the same skill, MCP server and review app that ship in the
ESS Maker Kit (`solutions/ess-maker-skills`). Inside the Maker Kit in VS Code
you don't need the plugin: type `/starter-package-upgrades`.

## What's in the plugin

| Path                                    | What it is                                                                                                       |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `plugin.json`                           | Plugin manifest ([Agent Plugins 1.0](https://agent-plugins.org)).                                                |
| `mcp.json`                              | Starts the `ess-starter-package-upgrades` MCP server over stdio.                                                 |
| `skills/starter-package-upgrades/`      | The `starter-package-upgrades` skill. Generated from the Maker Kit skill.                                        |
| `server/server.py`                      | The MCP server: six tools and the review app.                                                                    |
| `server/starter_package_upgrades/`      | The upgrade workflow and its command-line tool, `cli.py`.                                                        |
| `server/ui/merge-review.html`           | The review app ([MCP App](https://modelcontextprotocol.io/extensions/apps/overview)). One file, no network loads. |
| `server/ui/THIRD_PARTY_NOTICES.txt`     | Licenses of the packages bundled into the review app.                                                            |

## Before you start

- A clone of this repository with the ESS Maker Kit set up: open
  `solutions/ess-maker-skills` in VS Code and run `/setup` to select a Dev
  agent. The plugin uses the kit's sign-in, agent selection and workspace
  checks, so it works only with a Maker Kit folder.
- [GitHub Copilot CLI](https://docs.github.com/copilot/how-tos/copilot-cli).
- Python 3.11 or later with the Maker Kit requirements and the server's
  requirements, for the same Python the plugin starts. From the repository
  root:

  ```text
  python -m pip install -r solutions/ess-maker-skills/scripts/requirements.txt -r solutions/ess-maker-skills/src/mcp/starter_package_upgrades/requirements.txt
  ```

  The plugin starts `python` (Windows) or `python3` from `PATH`. Copilot CLI
  passes its own `PATH` to the server, so to use a virtual environment,
  activate it before you start `copilot`, or build with `--python` set to
  another name on `PATH`.

## Build

From this folder:

```text
python build.py --kit-root ../../ess-maker-skills
```

This writes `dist/ess-starter-package-upgrades/`, bound to your Maker Kit
folder: the folder's absolute path is saved in the bundle's `mcp.json` as
`ESS_MAKER_KIT_ROOT`. A bound bundle is for this machine only, so no ZIP is
written.

Without `--kit-root`, the build is portable and also writes
`dist/ess-starter-package-upgrades-<version>.zip`. A portable server looks for
the Maker Kit in the workspace folders the host shares with it, then in the
folder it was started in. Plugin servers start in the plugin's own folder by
default, and Copilot CLI doesn't pass your shell's environment variables to
them, so for Copilot CLI build with `--kit-root`.

| Option             | Default                                      | Use                                                    |
| ------------------ | -------------------------------------------- | ------------------------------------------------------ |
| `--kit-root PATH`  | None (portable)                              | Bind the bundle to a Maker Kit folder on this machine. |
| `--python NAME`    | `python` on Windows, `python3` elsewhere     | The Python executable on `PATH` that starts the server. |
| `--out DIR`        | `dist`                                       | Output folder.                                         |

Rebuild after you pull changes to the Maker Kit, then install again.

## Install

```text
copilot plugin install ./dist/ess-starter-package-upgrades
```

Copilot CLI copies the plugin when it installs it, so install again after
each rebuild. To try a build without installing it:

```text
copilot --plugin-dir ./dist/ess-starter-package-upgrades
```

## Check it works

```text
copilot --plugin-dir ./dist/ess-starter-package-upgrades mcp get ess-starter-package-upgrades
```

In a Copilot session, `/mcp` shows whether `ess-starter-package-upgrades` is
running. If it failed to start, the server's error output names any missing
package and the Python that ran it. Install the requirements for that Python.

Then ask Copilot to "upgrade my agent to the latest starter package".

## Use it

1. Copilot opens a read-only review: the version change, how many changes
   merge automatically, and each conflict.
2. If the host shows MCP Apps, the review panel opens. Choose **Keep yours**,
   **Take template** (or **Remove it**), or **Merge manually** for each
   conflict, check the summary and apply. Otherwise Copilot walks you through
   each conflict in chat.
3. After the upgrade is applied, refresh the workspace with `/setup`
   (Checkpoint and refresh) in the Maker Kit, test the draft in Copilot Studio,
   and publish when ready.

If the result of an apply is uncertain, the upgrade is never retried. Copilot
reads the agent back to settle it, and new reviews for that agent stay locked
until it's settled or you dismiss it after checking the agent yourself.

Reviews, merge files and the attempt lock are kept in the Maker Kit's
`.local/starter-package-upgrades/` folder, so the plugin, the Maker Kit's own
server in VS Code and the command-line tool share them.

## Without the MCP server

The command-line tool runs the same workflow and prints JSON:

```text
python server/starter_package_upgrades/cli.py --kit-root <Maker Kit folder> open
```

Its `review`, `apply`, `reconcile` and `dismiss` commands follow. The skill's
**Command-line fallback** section has the steps.

## With the Maker Kit in VS Code

The Maker Kit already registers an `ess-starter-package-upgrades` server and a
`starter-package-upgrades` skill. If a host loads both the plugin and the
Maker Kit, they share the same names; keep one of them enabled.

## Not yet verified

These host behaviors aren't verified for this plugin yet. The plugin works
without them, but the experience depends on them:

- Whether Copilot CLI shows MCP Apps. Without them, the review runs in chat.
- The content security policy a host applies to the review app. The app loads
  nothing from the network.
- Whether Copilot CLI shares workspace folders (MCP roots) with plugin servers.
  Build with `--kit-root` so the server doesn't depend on them.

## Microsoft Copilot Cowork

This plugin runs locally and isn't a Cowork plugin. Cowork plugins use a
Microsoft 365 app manifest (`agentSkills` and `agentConnectors`) and reach MCP
servers remotely over Streamable HTTP, so a Cowork version would need:

| Area      | Local plugin (today)                                         | Cowork                                                                     |
| --------- | ------------------------------------------------------------ | -------------------------------------------------------------------------- |
| Packaging | `plugin.json` and `mcp.json`                                 | Microsoft 365 app manifest that declares the skill and the remote server. |
| Transport | stdio, started on the maker's machine                        | Streamable HTTP, hosted by a multi-tenant service.                         |
| Sign-in   | The Maker Kit's sign-in for the selected Dev agent           | Delegated sign-in as the maker, plus a way to choose the agent.           |
| State     | The Maker Kit's `.local` folder                              | Per-user server-side storage with the same single-use and lock rules.     |
| Workspace | Blocks upgrades over unpushed local edits                    | No local workspace to check.                                               |

The upgrade workflow, its contract handling and the review app stay the same:
the workflow takes its sign-in, storage and workspace checks as replaceable
parts. Whether Cowork renders MCP Apps, and with which content security
policy, isn't established yet; without them, the skill's chat review applies.
