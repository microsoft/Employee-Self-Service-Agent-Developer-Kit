# ESS starter package upgrades

A directly installable, standalone agent plugin. **No ESS ADK checkout, setup,
workspace, shared scripts, or other skills are required.** This directory is the
actual plugin, not a template. Its Python runtime, connection skill, upgrade
skill, and offline MCP App travel together.

**This release previews and reviews upgrades; it doesn't apply them.** You can
see the update, compare each conflict side by side and choose a version, and
see the summary of what the update would do. **Update agent** stays off, and
nothing changes your agent. Applying is a one-line switch
(`server/starter_package_upgrades/release.py`) that turns on once the apply
request is verified end to end.

## Install

Prerequisites: [uv](https://docs.astral.sh/uv/getting-started/installation/) on the
host's PATH, a browser for Microsoft sign-in, and access to Python's public package
registries. The manifest provisions Python 3.12 and the plugin's own dependencies
from `server/server.py` script metadata. Direct dependencies are version-pinned;
transitive Python dependencies are resolved by uv on the installing machine.
No global Python environment or ADK virtual environment is used. If your network
requires a package mirror, set uv's `UV_DEFAULT_INDEX` (and `UV_NATIVE_TLS=1` for
an organization certificate) before starting the host, or add the mirror as the
default `[[index]]` in uv's user `uv.toml`. uv doesn't read pip's `pip.ini` or
`pip.conf`, so a mirror configured only for pip still leaves uv on PyPI.

**For structured comparisons and merges**, install the [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0)
matching the server's Python architecture. From this plugin folder on the
server computer or Codespace, restore the pinned Microsoft Object Model once:

```sh
dotnet restore server/object-model/ObjectModel.csproj --locked-mode
```

This uses NuGet.org and the user's NuGet package cache (`NUGET_PACKAGES` if
set). Alternatively, set `ESS_ADK_OBJECT_MODEL_PACKAGES` to the existing ADK
Object Model `packages` directory with the same versions. Restart the server
after setup. Cowork uses the server's installation, not the browser's.
Preview never downloads assemblies. If the runtime or packages are missing,
affected items explain how to restore them and still offer both original
versions; plain-text instructions don't need .NET.

One plugin serves every supported host. Each host reads its own manifest
(`plugin.json` + `mcp.json`, `.claude-plugin/plugin.json` + `.mcp.json`, or
`agency.json`) from the same files. `python scripts/build.py` in `solutions/ess-maker-plugins`
writes these archives to its `dist/` folder, with a `SHA256SUMS` file:

| Archive | Contents | Use it for |
|---|---|---|
| `ess-starter-package-upgrades-<version>.zip` | The plugin | Claude **Upload plugin**, or any host's local plugin folder |
| `ess-maker-plugins-marketplace.zip` | Every ESS maker plugin under `plugins/` plus the Copilot, Claude, and Codex catalogs | A self-contained local marketplace for any CLI below |
| `ess-starter-package-upgrades-cowork-<version>.zip` | A Microsoft 365 app package that connects to your own server; built only with `--cowork-mcp-url` | Copilot Cowork; see [Microsoft Copilot Cowork](#microsoft-copilot-cowork) |

CI builds the first two on every run and uploads them as the `ess-maker-plugins` artifact.

Hosts install from a **folder**, not a ZIP. Extract the archive first. A
local-folder marketplace is read from that folder, so keep it in place.

The repository commands below work after this plugin is merged to the default
branch. To use an archive instead, replace the repository with the extracted
marketplace folder.

**GitHub Copilot (CLI, Copilot app, and VS Code)**

```text
copilot plugin marketplace add microsoft/Employee-Self-Service-Agent-Developer-Kit
copilot plugin install ess-starter-package-upgrades@ess-maker-plugins
```

In the Copilot app, add the same repository as a marketplace under **Customize**.
VS Code's Copilot agent uses plugins installed by the Copilot CLI. If an older
direct install exists, run `copilot plugin uninstall ess-starter-package-upgrades`
first; an installed plugin with the same name takes precedence over a newer copy.

**Claude Code and claude.ai**

```text
claude plugin marketplace add microsoft/Employee-Self-Service-Agent-Developer-Kit
claude plugin install ess-starter-package-upgrades@ess-maker-plugins
```

Inside a Claude Code session, use
`/plugin install ess-starter-package-upgrades --marketplace microsoft/Employee-Self-Service-Agent-Developer-Kit`.
For a single session, run `claude --plugin-dir <extracted-plugin-folder>`.
In claude.ai, **Upload plugin** accepts the plugin archive. Uploaded plugins
sync to Claude Code, which runs the local server. claude.ai chat does not.

**OpenAI Codex and the ChatGPT desktop app**

```text
codex plugin marketplace add microsoft/Employee-Self-Service-Agent-Developer-Kit --sparse .agents/plugins --sparse solutions/ess-maker-plugins
codex plugin add ess-starter-package-upgrades@ess-maker-plugins
```

Restart the ChatGPT desktop app after installing. Local MCP plugins are
desktop-only. Workspace administrators can also import the repository as a
GitHub marketplace in ChatGPT's admin plugin settings.

**Agency**

```text
agency plugin install github:microsoft/Employee-Self-Service-Agent-Developer-Kit:solutions/ess-maker-plugins/starter-package-upgrades
```

Add `--engine copilot` or `--engine claude` to limit the plugin to one engine.

**GitHub Codespaces**

The ESS ADK dev container installs uv. In the codespace terminal, run the GitHub Copilot or Claude Code commands above. Sign-in opens
a browser through VS Code's forwarded localhost port. Codespaces has no OS
credential store, so tokens use the owner-only file described below.

**Not supported yet:** claude.ai chat, ChatGPT on the web, Microsoft 365 Copilot
Cowork, and Microsoft 365 Copilot Chat. They need a remote MCP server. The
[remote mode preview](#remote-mode-preview) serves this plugin from your own
computer or codespace for them, but it hasn't been validated with those apps yet.

Inline display of the review panel depends on the host's MCP Apps support.
Every host can use the chat and CLI fallback described below.

Install only one registration of the `ess-starter-package-upgrades` server.
There is no second root-level MCP registration.

## Connect and upgrade

Ask the assistant to connect for a starter package upgrade. The plugin:

1. Signs in through Microsoft's browser/consent flow.
2. Lists accessible environments and asks you to choose one.
3. Lists agents, shows eligibility, and asks you to choose an ALM-enrolled Dev agent.
4. Loads Preview and shows the package revision, automatic changes, conflicts,
   removals, and action-required items returned by the service.
5. Requires a choice for every conflict: **KeepMaker**, **TakeTemplate**, or
   **UseCustom** for supported editable items.
6. Shows the summary of what the update would do. Applying isn't available yet.

An explicitly empty Preview conflicts array is the only clean-upgrade path. The
comparison shows both versions read only: Copilot Studio YAML for topics,
capabilities, connection references and environment variables, and text for
instructions. The server uses the Microsoft Object Model for the comparison,
the merge editor and AI drafts. **Open merge editor** shows both read-only sources above an editable
result, with per-conflict keep/use/both controls and **Use merged version**.
Each pane scrolls on its own. Moving to a conflict, or clicking it in either
source or in the result, outlines it in both sources and the result without
moving the rest of the review. The result labels each conflict with the choice
made so far and counts how many have been reviewed.
Structured instructions show expressions such as `{System.User.DisplayName}`.
Use double braces for literal braces. The server parses the text back into a
structured `TemplateLine` and checks each edit against its original component.
If only one side is structured, the editor shows literal braces on the plain
side doubled so merging won't turn them into expressions.
When the agent's capabilities, such as people search (`searchPeople`), differ
from the template's, they're a separate **Agent capabilities** item next to
**Instructions**. The two choices are applied together as the agent
configuration's one decision. Because the agent has one of each, selecting
**Instructions** or **Agent capabilities** shows its comparison and version
choices right away, in place of a list; topics and other items open from a list.
Template deletions, unsupported kinds and unavailable content do not offer custom
merging. For a capability with a null value, choose either original version;
the editor can't distinguish that value from `false` in YAML.
The server preserves the previewed row's identity and validates the
edited content; live custom-apply compatibility remains a release gate.
The panel follows the host's light or dark theme, keeps inline views within the
host's height limit, and opens the review full screen where the host offers it.

The tenant must allow the delegated public-client sign-in/scopes, and the maker
needs environment access and agent editor rights.
The starter-package capability and API contract must be deployed for that target.
An install does not enable a feature flag, grant consent, or establish customer
rollout. The default service ring is `prod`, distinct from the agent's Dev realm.

### AI merge suggestions

In the merge editor, **Suggest with GitHub Copilot** drafts a merged version of
the item you're merging. It fills only the conflicts you haven't reviewed, marks
them **Suggested**, and lists anything that needs your judgment. Changes outside
the highlighted conflicts are dropped, and one undo removes the whole
suggestion. A suggestion is never saved or applied: you review it, use the
merged version, and confirm the review as for any other edit.

- **Account and usage.** The server uses the GitHub Copilot SDK with the GitHub
  account you're signed in to GitHub Copilot with, so each suggestion counts
  toward your Copilot usage. Your organization must allow the Copilot CLI. If
  you aren't signed in, the app says so; sign in to the Copilot CLI and try again.
- **Data.** Only that item's two versions go to GitHub Copilot. The session has
  no tools and is deleted afterward. The draft is validated like an edited
  version before the editor shows it.
- **Remote mode is personal.** Even when you open the editor in Cowork, the
  SDK uses the Copilot CLI sign-in on your server computer or codespace.
  Neither your Microsoft connection nor your Dev Tunnels login selects that
  GitHub account. Keep the plugin private, restrict `--allow-account` to your
  Microsoft account, and don't share a server with suggestions enabled.
  Restart the server after updating it and open a new review. The startup
  banner shows whether suggestions are on.
- **Slow suggestions.** The editor polls for the same draft for about 3 minutes.
  If it's still drafting, select **Suggest with GitHub Copilot** again in a
  minute. Closing the editor stops polling, not work already running on the
  server. A late reply won't edit a reopened conflict.
- **First use.** The SDK downloads its pinned, checksum-verified runtime (about
  150 MB) into its per-user cache, so the first suggestion can take a few
  minutes. If that first attempt fails, try again.
- **Settings.** `ESS_UPGRADE_AI_SUGGESTIONS=0` turns suggestions off.
  `ESS_UPGRADE_AI_MODEL` picks a model; by default GitHub Copilot chooses.

## State, retries, and credentials

All hosts and the CLI share a stable per-user directory:

| OS | Default |
|---|---|
| Windows | `%LOCALAPPDATA%\ess-starter-package-upgrades` |
| macOS | `~/Library/Application Support/ess-starter-package-upgrades` |
| Linux | `$XDG_DATA_HOME/ess-starter-package-upgrades`, or `~/.local/share/ess-starter-package-upgrades` |
| GitHub Codespaces | `/workspaces/.ess-starter-package-upgrades`, which survives stopping and rebuilding the codespace. Older state in the Linux default moves there once and is never merged with existing state. If both directories already exist, startup stops: preserve both and reconcile pending attempts before retiring either one. |

`ESS_UPGRADE_DATA_DIR` overrides it; CLI `--data-dir` does the same. Use the same
directory across hosts. Do not switch directories to work around an unsettled
apply. State is never stored in the plugin installation or included in its ZIP.
Tokens are cached in the first available store:

| Store | When |
|---|---|
| OS encryption (DPAPI, Keychain, or Secret Service) | Whenever available |
| `tokens.codespaces.json`, owner-only (`0600`) in the data directory | GitHub Codespaces without Secret Service; removed with the codespace |
| Process memory | Any other host without an OS credential store; connect again after the plugin restarts |

Tokens are never written to a plaintext file outside Codespaces. Remote mode keeps
each connection's tokens in memory only; see [Remote mode](#remote-mode-preview).
Reviews are private local files and may contain agent content.
Protect the entire data directory.

Account/target changes invalidate earlier reviews, including switching away and
back. An uncertain apply from an earlier version is recorded and blocks new
reviews until `check` (CLI `reconcile`) or `dismiss` settles it; **never retry
an apply blindly**. Upgrades change the draft, not the published agent.

## Non-UI fallback

MCP tools work in chat even if the host does not render the App. The same workflow
is also available as JSON-producing CLI commands from any directory:

```text
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli connection
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli connect
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli environments
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli select-environment --environment-id ID
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli agents
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli select-agent --agent-id ID
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli open
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli review --session-id ID --decisions decisions.json
uv run --python 3.12 --script <plugin-folder>/server/server.py --cli reconcile
```

`open` returns each conflict's two versions as JSON. The decisions JSON is a
list of `{"selectionId": "...", "resolution": "KeepMaker"}` or `"TakeTemplate"`
entries, one per conflict. For a `mergeable` document, use
`{"selectionId": "...", "resolution": "UseCustom", "mergedContent": ...}` with the
maker-reviewed document content (text or a JSON object), not an API change set.
`review` returns the summary without changing the agent.

## Remote mode (preview)

Remote mode serves the same tools to apps that need a remote MCP server, such
as claude.ai, Claude desktop, ChatGPT and Microsoft 365 Copilot Cowork. It's a
preview: it hasn't been validated with those apps yet. The server runs on your
own computer, from your clone of this repository, or in your own GitHub
Codespace, and stops when you stop it. It has no sign-in of its own: each app
connection signs in to Microsoft separately, in your browser.

The connector URL is the server's public address followed by
`/starter-package-upgrades/mcp`; each MCP server has its own path under the
address. Open the public address itself in a browser to see the server's tools
and connector URL. Servers started before this path existed used `/mcp`:
update connectors and rebuild Cowork packages that use the old URL.

### On your computer, with Microsoft Dev Tunnels

[Microsoft Dev Tunnels](https://learn.microsoft.com/azure/developer/dev-tunnels/overview)
publishes the server from your computer at an address that stays the same
every time you start it.

The ESS ADK installer (`setup/` in this repository) installs the Dev Tunnels CLI
on Windows and macOS. Without it, install the CLI yourself and open a new
terminal: `winget install Microsoft.devtunnel` on Windows,
`brew install --cask devtunnel` on macOS, or
`curl -sL https://aka.ms/DevTunnelCliInstall | bash` on Linux. The server
itself never installs it, and says how to when it's missing.

Each time you want to work:

1. In your clone of this repository, run:

   ```text
   uv run --python 3.12 --script solutions/ess-maker-plugins/starter-package-upgrades/server/server.py --serve --tunnel devtunnel --allow-account you@contoso.com
   ```

   Dev Tunnels signs in with your GitHub account. The first time, it opens
   your browser to sign in to GitHub: use the GitHub account you work with,
   such as the one you use for GitHub Copilot, which needn't be the account
   GitHub CLI (`gh`) uses. Dev Tunnels keeps that sign-in for several days, so
   later starts don't ask, and the terminal shows which account it uses. To
   require one account, add `--tunnel-account <GitHub username>`: the server
   then asks before replacing another Dev Tunnels sign-in, and if the browser
   signs in with a different GitHub account, it signs Dev Tunnels out again and
   publishes nothing. Without it, the server asks only before replacing a
   sign-in that isn't a GitHub account.
2. The terminal shows the connector URL,
   `https://<tunnel>-8765.<region>.devtunnels.ms/starter-package-upgrades/mcp`.
   It stays the same from one start to the next, unless you change `--port` or
   don't start the server for 30 days.
3. In your app, add a custom connector with the connector URL and no
   authentication. For Copilot Cowork, build and upload a Cowork package
   instead; see [Microsoft Copilot Cowork](#microsoft-copilot-cowork).
4. Ask the app to connect your account. It shows a sign-in link. Open it in a
   browser on the computer that runs the server, sign in with your work
   account, and tell the app you're done. Only open a sign-in link you asked
   for yourself.
5. Keep the terminal open while you work. Ctrl+C stops the server; a running
   apply finishes first.

The server keeps one tunnel, labelled `ess-adk-mcp`, in your Dev Tunnels
account, and publishes only its own port there. It turns on anonymous access to
that port when it starts, and off when it stops. While the server is stopped,
the address answers with a Dev Tunnels sign-in page. The sign-in port, 8766, is
never published. HTTPS ends at the Dev Tunnels relay, which passes each request
on to your computer.

Dev Tunnels is a preview service for development and testing, without a
service-level agreement. Its [license terms](https://aka.ms/devtunnels/tos)
allow it for developing and testing your own applications, not for offering it
for others to use; check them before you share your server. Your organization
can turn off Dev Tunnels or anonymous tunnels with policy; then the server
stops with `tunnel_access_refused`, or its startup check says the address asks
for a sign-in. Dev Tunnels also has [usage limits](https://aka.ms/devtunnels/limits)
per account.

### In GitHub Codespaces

Each time you want to work:

1. Open the codespace in VS Code desktop (**Open in VS Code Desktop**) and run
   this in its terminal:

   ```text
   uv run --python 3.12 --script <plugin-folder>/server/server.py --serve --allow-account you@contoso.com
   ```

   The terminal shows the connector URL,
   `https://<codespace-name>-8765.app.github.dev/starter-package-upgrades/mcp`.
2. Make the port public so the app can reach it:
   `gh codespace ports visibility 8765:public -c $CODESPACE_NAME`. The server
   checks the URL after it starts and tells you if the port is still private.
3. Check that the sign-in port, 8766, reaches your computer: the **Ports**
   panel lists it with the local address `localhost:8766`. VS Code desktop
   forwards it while it's connected. Without VS Code desktop, run
   `gh codespace ports forward 8766:8766 -c <codespace-name>` on your computer
   and keep it running. Keep port 8766 private.
4. In your app, add a custom connector with the connector URL and no
   authentication. For Copilot Cowork, build and upload a Cowork package
   instead; see [Microsoft Copilot Cowork](#microsoft-copilot-cowork).
5. Ask the app to connect your account. It shows a sign-in link. Open it in a
   browser on the same computer, sign in with your work account, and tell the
   app you're done. Only open a sign-in link you asked for yourself.
6. Keep the terminal open while you work. Ctrl+C stops the server; a running
   apply finishes first.

### Signing in

After you sign in, Microsoft sends your browser to `http://localhost:8766`,
the ADK sign-in app's registered address. On the computer that runs the
server, that's the server itself. From a codespace, your computer forwards that
request to the server. If the browser says it can't reach localhost, it isn't
on the computer that runs the server, or the port isn't forwarded: fix that,
then open the same link again within 10 minutes. VS Code for the Web can't
forward it to `localhost`.

A sign-in lasts for that app connection only. It ends when the app closes the
connection, after 30 minutes without a call, after 8 hours, or when the server
stops; the app then asks you to sign in again. An app that doesn't keep MCP
sessions gets `session_required` and can't use remote mode. If Microsoft
accepts your sign-in but won't issue the app a token, connecting reports
`sign_in_unavailable` with the AADSTS number; a new link fails the same way.

What protects you:

- Anyone with the URL can reach the server. Copilot Studio requests use the
  Microsoft account signed in on that connection. A connection never sees
  another connection's sign-in, reviews or merge text. [AI merge suggestions](#ai-merge-suggestions)
  use the server's GitHub Copilot account across all connections.
- A sign-in finishes only in a browser whose `localhost:8766` reaches the
  server: on the computer that runs it, or one that forwards the port to your
  codespace. So other people can't sign in on your server even if they have its
  URL. The sign-in port accepts only `localhost` requests; the tunnel never
  publishes it, and it refuses its Codespaces URL even if that port is made
  public. Someone with your server's URL could still send you a sign-in link of
  their own, so open only links your own chat just showed you.
- `--allow-account` and `--allow-tenant` (each repeatable) refuse every other
  account with `account_not_allowed`. Without them, any Microsoft account that
  signs in through your browser is accepted, and the server says so when it
  starts.
- Microsoft tokens stay in the server's memory for their connection. They're
  never written to disk, shown to the app, or logged. Each sign-in link carries
  a one-time check that ties it to its connection, and the secret that redeems
  the code never leaves the server. Restarting the server signs every
  connection out.
- The terminal lists each connection, sign-in (by account) and tool call. It
  never shows sign-in links, tokens or connection IDs.
- Applying isn't available in this release. Reviews are deleted when their
  connection ends. An uncertain apply from an earlier version blocks every
  connection's reviews for that agent until it's reconciled.
- Limits: 10 connections at a time; 5 sign-ins waiting at once and 10 started per
  minute. A sign-in link works once, for 10 minutes.

Some apps stop waiting for a tool after about 30 seconds. A slower step answers
"still working", and calling it again returns the result without starting the
work twice. An apply is never started twice: when it's still running, check the
result instead.

Options: `--tunnel devtunnel` to publish the server from your computer, with
`--tunnel-account <GitHub username>` to require that GitHub account for the
Dev Tunnels sign-in (default: any GitHub account you sign in with); `--port` or
`ESS_UPGRADE_PORT` (default 8765); `--sign-in-port` or
`ESS_UPGRADE_SIGN_IN_PORT` (default 8766; forward the same port number);
`--public-url` or `ESS_UPGRADE_PUBLIC_URL` for an address you publish another
way, outside Codespaces and without `--tunnel`;
`--allow-account` or `ESS_UPGRADE_ALLOWED_ACCOUNTS` and `--allow-tenant` or
`ESS_UPGRADE_ALLOWED_TENANTS` (comma separated); `--data-dir` or
`ESS_UPGRADE_DATA_DIR`; `ESS_UPGRADE_TOOL_BUDGET`, the seconds a tool call waits
before answering "still working" (default 25, between 5 and 120);
`ESS_UPGRADE_ALLOWED_HOSTS` and `ESS_UPGRADE_ALLOWED_ORIGINS` for a different
proxy.

Tunnels are interchangeable: each one is a module under
`server/starter_package_upgrades/remote/tunnels/` that signs in, keeps a
persistent address, publishes the port and withdraws it again. Another tunnel
or reverse proxy can replace Dev Tunnels there without changing the server.

Not verified yet: the browser sign-in end to end with the ADK sign-in app,
whether every app keeps one MCP session for a whole chat (if not, it asks you
to sign in more often), whether your organization allows public codespace ports
or anonymous dev tunnels, and Dev Tunnels' GitHub sign-in (tested so far with a
Microsoft account), including enterprise managed GitHub accounts. Serving
through a dev tunnel was tested with a plain MCP client, not yet with Cowork. In
a first Copilot Cowork test against a codespace, Cowork kept one MCP session
for the chat. Cowork, claude.ai and ChatGPT document support for the same MCP
Apps standard the review app uses, with no app-specific settings. None has been
tested with this app yet; where the review app doesn't show, the review
continues in chat.

## Enable it for a repository folder

A repository can declare a plugin default for compatible Copilot hosts.
This is not a universal automatic-install mechanism. Copilot reads the declared
marketplace from the repository's default branch on GitHub, so browsing it fails
until the catalog is merged there. For a repository without
another bundled provider, add `.github/copilot/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "ess-maker-plugins": {
      "source": {
        "source": "github",
        "repo": "microsoft/Employee-Self-Service-Agent-Developer-Kit"
      }
    }
  },
  "enabledPlugins": {
    "ess-starter-package-upgrades@ess-maker-plugins": true
  }
}
```

Copilot CLI and the Copilot harness interpret this repository-scoped default
subject to host policy and user overrides; it does not constrain other explicit
installations of the same plugin. VS Code's Local harness shows an installation
recommendation instead. The ADK's Maker Profile uses a separate, gated native
extension contribution: do not enable a marketplace copy alongside it or a
legacy MCP registration. Preserve and migrate pending attempts before retiring
an old provider. To turn off this repository default for yourself, set the same
`enabledPlugins` key to `false` in `.github/copilot/settings.local.json`. The
plugin reads nothing from the repository that enables it: its sign-in,
environment and agent selection, and state stay its own.

## Develop and distribute

Edit `server/`, `skills/`, or `app/src/` directly. Rebuild the committed offline
UI, then build every ESS maker plugin:

```text
cd app
npm ci --no-audit --no-fund
npm run build
cd ../..
python scripts/build.py
```

Node is a development-only dependency. Packaging archives the canonical files
without rewriting them or collecting sources from the ADK. The archive excludes
`app/`, workspace state, tokens, hidden files, Node dependencies, and build
caches. `package.py` holds this plugin's packaging rules: the files that must
exist, the review-app check, and the Cowork package details. The build checks
every manifest and repository catalog first and writes nothing if anything
disagrees.

## Microsoft Copilot Cowork

Cowork plugins are Microsoft 365 app packages: a `manifest.json` that declares
skills (`agentSkills`) and MCP connectors (`agentConnectors`), plus two icons.
A connector's URL is fixed in the package, so each maker builds a package that
points to the [remote mode](#remote-mode-preview) server on their own computer
or in their own codespace.

1. Start remote mode as described above. With Dev Tunnels, the URL stays the
   same, so you build the package once.
2. In your clone of this repository (or the codespace), build your package
   with the connector URL the server printed:

   ```text
   python solutions/ess-maker-plugins/scripts/build.py --cowork-mcp-url https://<tunnel>-8765.<region>.devtunnels.ms/starter-package-upgrades/mcp
   ```

3. In Cowork, select **Plugins** > **Add** > **Upload**, choose
   `solutions/ess-maker-plugins/dist/ess-starter-package-upgrades-cowork-<version>.zip`,
   then share it with **Only you**.
4. Ask Cowork to connect your account, open the sign-in link it shows, and
   sign in.

The package holds manifest version 1.29, this plugin's skills, and one connector
with `authorization` type `None`. Its app ID comes from the URL, so rebuilding
for the same server address updates the same plugin, and every maker gets a
different one. It's personal: anyone you share it with reaches your server, but
can't finish a sign-in there, because sign-ins come back only to `localhost` on
the computer that runs it (or one that forwards the port to your codespace).
`dist/` is ignored by git; don't commit or publish a Cowork
package. The URL must be your server's public HTTPS address; Cowork can't reach
a local one.

How the review app works in Cowork, which shows it inline on the web but not
on mobile:

- **No CSP or CORS settings.** The review app reaches this server only through
  Cowork, as tool calls in your MCP session. Every Copilot Studio and Power
  Platform request runs in the server with your connection's token. That covers
  the preview, component reads, apply and read-back. The app never calls those
  APIs itself, never holds a token, and loads nothing from the network. Its
  content security policy is therefore empty, and the package needs no
  `validDomains`. Cowork calls your server from Microsoft's cloud, so CORS
  doesn't apply. Don't add Power Platform domains to the app's policy. Cowork
  strips domains a package doesn't list, and those APIs don't allow
  cross-origin calls from the app's sandbox.
- **Sign-in.** The connector has no authorization, so Cowork shows no sign-in
  window. Cowork shows a sign-in link in chat; it opens Microsoft's sign-in
  page in your browser, which hands the sign-in back to the server through
  local or forwarded port 8766. The server verifies the account there.
  Cowork checks the result without asking you to connect again.
- **Tool approvals.** For a preview, Cowork can pass your chosen environment
  and agent IDs directly to the read-only tools. This doesn't change the
  connection's saved target. The review summary doesn't stage an update.
  [Cowork controls approval prompts](https://learn.microsoft.com/copilot/cowork/cowork-plugin-development#mcp-annotation-and-confirmation-management)
  and may still ask, depending on policy. Setting a saved target, settling
  or dismissing an earlier upgrade, and staging or applying an update when
  available are writes. Where offered, **Approve** > **Approve & don't ask again**
  covers [similar actions in this conversation](https://learn.microsoft.com/copilot/cowork/use-cowork#approve-actions).
  It doesn't replace Microsoft sign-in or your explicit confirmation to
  apply an upgrade or dismiss an unresolved result.
- **Large previews and slow steps.** Cowork passes at most 64 KiB of a tool
  result to the app. A preview with conflicts is usually larger, so the app
  loads the review itself. A step that outlasts the server's tool budget
  (25 seconds by default) shows as still running. An apply that's still running
  offers only **Check result**. If **Suggest with GitHub Copilot** exceeds the
  budget, the editor polls for the draft in the same MCP session.

The browser tests simulate Cowork's widget bridge against the remote server.
Uploading and running the package in Cowork end to end hasn't been verified.
Don't distribute it as a supported Cowork plugin until that's verified.

References: [GitHub plugin reference](https://docs.github.com/en/copilot/reference/plugin-and-marketplace-reference),
[Copilot app customization](https://docs.github.com/en/copilot/how-tos/github-copilot-app/customize-github-copilot-app),
[Claude plugin manifest](https://code.claude.com/docs/en/plugins/manifest-reference),
[Cowork MCP support](https://learn.microsoft.com/copilot/cowork/cowork-manage-plugins#plugin-support-for-mcp-servers),
[Cowork MCP apps](https://learn.microsoft.com/copilot/cowork/mcp-apps-support).
