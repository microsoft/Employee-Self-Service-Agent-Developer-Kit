# ESS ADK — One-Shot Installer

A single command that installs everything needed for the ESS Maker Kit: VS Code, Python 3.12, Git, GitHub CLI, the .NET runtime, NuGet, Copilot extensions, pip dependencies, and clones the repo.

**Windows** (PowerShell):

```powershell
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap.ps1)
```

**macOS** (Terminal):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-mac.sh)"
```

Once complete, the installer asks in the terminal which experience you want — **Maker** (guided rail layout — recommended) or **Developer** (default VS Code view with the rendered README). Under a non-interactive shell (CI, piped input) the installer silently picks Maker. VS Code then opens at `solutions/ess-maker-skills/`. When you're ready, run `/setup` in Copilot Chat — in Maker mode, follow the **Getting started** walkthrough — to connect the workspace to an existing editable DA Dev agent. `/setup` is not run automatically in either mode. Review the workspace trust prompt before accepting it, then follow the purpose-specific sign-in guidance below.

> **GitHub Copilot subscription is required** for the in-editor maker experience. This script installs the toolchain and extension scaffolding; it does not grant the Copilot entitlement.

## Release-scoped installs and updates

Customer installs from this distribution stay on `main`. New clones fetch only
that branch and no tags. VS Code checks and updates fetch that exact release
branch, then fast-forward only; existing all-branch clones do not need their
Git configuration rewritten. Feature branches and detached checkouts are not
automatically switched. Local edits and diverged commits are never reset.

Maintainers testing a branch or tag must explicitly opt in with
`-AllowCustomRef -Branch <ref>` on Windows, or `--allow-custom-ref --branch <ref>`
on a macOS bootstrap. For the macOS installer directly, set
`ESS_ADK_ALLOW_CUSTOM_REF=true ESS_ADK_BRANCH=<ref>`. This is independent of
the Maker/Developer layout choice. Explicit refs are fetched individually,
including when rerunning an older single-branch clone.

Existing users must rerun this distribution's installer (or install its bundled
VSIX and reload VS Code) to replace an older updater. Pulling scripts alone
does not replace the running extension. Custom Agent users must use the
`main-ca` distribution's installer, not this one.

Branch-scoping does not repair missing Git objects. If Git reports invalid
objects or unresolved deltas, preserve the affected folder and command output
and ask your administrator to investigate repository integrity. Do not delete
`.git`, reset local work, or run cleanup as an automatic recovery step. If a
fresh installation is needed, use a separate install directory.

## Authentication prompts

The full Maker and Developer experiences use two independent authentication stages:

1. **GitHub Copilot sign-in** activates Copilot Chat, the interface where you run `/setup` and the other ESS maker commands. Sign in with a GitHub account that has an active GitHub Copilot entitlement. This sign-in does not grant access to Power Platform.
2. **Power Platform sign-in** authorizes the kit to discover environments and agents and to call the required Microsoft services. When `/setup` opens a browser, sign in with the Microsoft work account that can access the target Power Platform environment and agent.

You may see more than one Microsoft account-selection or consent window because setup and FlightCheck call multiple Microsoft services. These prompts are separate from GitHub Copilot authentication.

Cloning the public repository and installing VS Code do not normally require GitHub authentication. A private fork or branch may require GitHub or GitHub CLI authentication, and Codespaces requires a GitHub account because it is a GitHub-hosted service.

**FlightCheck-only mode does not require VS Code, GitHub, or GitHub Copilot.** It still opens the Microsoft sign-in required to inspect the selected Power Platform environment and its services.

## Maker Mode (Guided Rail Layout) and Developer Mode

The one-shot installer (`bootstrap.ps1` / `bootstrap-mac.sh`) asks you to choose between **Maker** and **Developer** in the terminal before VS Code launches, so mode selection is a one-line choice from the main installer — no separate command needed. Maker was previously called "Lite" and Developer was previously called "Standard"; the old names still work for pinned scripts and previously-installed users.

For scripts and docs that need to pin the choice up front (bypassing the terminal prompt), mode-specific shortcuts are available:

**Windows** (PowerShell):

```powershell
# Maker mode (guided rail)
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-lite.ps1)

# Developer mode (default VS Code layout)
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-dev.ps1)
```

**macOS** (Terminal):

```bash
# Maker mode (guided rail)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-lite-mac.sh)"

# Developer mode (default VS Code layout)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-dev-mac.sh)"
```

> `bootstrap-lite.ps1` / `bootstrap-lite-mac.sh` are kept at their original URLs for back-compat with existing docs and links, and now pin **Maker** mode (the renamed Lite mode).

Maker mode is the same install as Developer mode plus the **ESS Maker Profile** extension applying:
- A guided layout: a focused activity-bar rail with the walkthrough and chat, developer surfaces tucked away
- A **Customization** rail listing common tasks (Post an announcement, Create a topic, Update a topic, Scan for issues, Run a flightcheck, Generate tests, Push to Copilot Studio, Customize landing page)
- A built-in **Getting started** walkthrough explaining each step

Run `/setup` yourself in Copilot Chat when you're ready — it isn't triggered automatically. You can restore the default VS Code layout at any time with **ESS Maker: Restore Developer Layout** from the Command Palette.

## GitHub Codespaces (no local install)

> **Free tier available:** GitHub accounts include [120 core-hours/month of free Codespaces usage](https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-codespaces/about-billing-for-github-codespaces#monthly-included-storage-and-core-hours-for-personal-accounts) (60 hours on a 2-core machine). Compute is only billed while the Codespace is running — it stops automatically after 30 minutes of inactivity. For organizational accounts, your admin may need to enable Codespaces — see [managing Codespaces for your organization](https://docs.github.com/en/codespaces/managing-codespaces-for-your-organization).

For users who prefer a cloud-based development environment — no local toolchain or VS Code desktop install required. Just a browser and a GitHub account:

👉 [**Create Codespace**](https://github.com/codespaces/new?repo=microsoft/Employee-Self-Service-Agent-Developer-Kit&ref=main&devcontainer_path=.devcontainer%2Fdevcontainer.json)

The Codespace comes pre-configured with Python 3.12, pip dependencies, and GitHub Copilot. Select the **2-core** machine type (sufficient for the maker kit). Once it starts:

1. Open the `solutions/ess-maker-skills` folder (File → Open Folder → `/workspaces/Employee-Self-Service-Agent-Developer-Kit/solutions/ess-maker-skills`)
2. Run `/setup` in Copilot Chat to connect an existing editable DA Dev agent

### FlightCheck via Codespaces

The same Codespace environment can be used to run FlightCheck without the full maker kit setup. After creating the Codespace above:

1. Open the `solutions/ess-maker-skills` folder (File → Open Folder → `/workspaces/Employee-Self-Service-Agent-Developer-Kit/solutions/ess-maker-skills`)
2. Open a terminal and run:
   ```bash
   python scripts/flightcheck/cli.py --scope full --no-open
   ```
   `--no-open` skips the auto-launch of the HTML report (Codespaces can't open a local `file://` URL in your browser). Open the saved `workspace/flightcheck/report.html` manually from the file explorer instead.
3. Follow the prompts to sign in and select your environment

## FlightCheck-Only Mode

Run FlightCheck without coding tools or VS Code. The Windows standalone
installer checks a selected Declarative Agent (DA), using the same setup
diagnostics and report as `/flightcheck` in a configured DA workspace.
It does not run legacy/custom-engine or environment-only checks.

**Windows** (PowerShell):

```powershell
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1)
```

That's it. The script handles everything automatically:

1. Installs Python and Git (if not already present)
2. Accepts your DA's Copilot Studio URL, or offers environment and native-agent selection
3. Opens sign-in for the Microsoft work account that can access that agent
4. Verifies the exact selected agent and saves its standalone configuration
5. Runs the full DA setup diagnostics and opens the report

Dataverse and completed foundation setup are not required. Checks needing
unavailable evidence explain what remains unverified. Local-file checks need
an agent workspace; the installer does not export a Dataverse solution.

**macOS** retains its existing standalone discovery workflow:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck-mac.sh)"
```

For DA diagnostics on macOS, use the direct command below from an already
configured DA workspace.

### Running a specific check on Windows

Pass `-Checkpoint` to run a single check instead of the full suite. For the
Workday litmus test:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1))) -Checkpoint WD-RUN-001
```

The script still refreshes the code, installs missing dependencies, and verifies
your selected DA. It runs only the requested check and its supporting
prerequisites, not the full suite. Unknown or unsupported IDs fail explicitly;
they do not fall back to a full run. Omit `-Checkpoint` for the existing full
diagnostics.

The Workday litmus reads recent flow history; it does not execute employee
tasks. Its report is saved separately to
`solutions\ess-maker-skills\workspace\flightcheck\workday-litmus\report.html`,
preserving the full-suite report. The terminal prints the full artifact paths.
If there is no recent run to inspect, follow the report's Test-pane guidance
and rerun the same command.

For a local installer invocation, use
`.\setup\Install-EssAdk.ps1 -FlightCheckOnly -Checkpoint WD-RUN-001`
from the repository root.

### Changing your environment or agent

Re-run the same Windows command and select the intended DA. Older
environment-only/legacy standalone configurations are replaced only after
the new target is verified. Existing maker-workspace configurations are not
overwritten; use `/flightcheck` there or choose a separate `-InstallRoot`.

```powershell
iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1)
```

### Targeting a non-prod ring

The FlightCheck-only installer targets the Power Platform **prod** service ring by default (where customer environments live). To validate a **preprod** or **test** environment, pass `-Ring` / `--ring`. A supplied Copilot Studio URL must match that ring:

**Windows** (PowerShell):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1))) -Ring preprod
```

**macOS** (Terminal):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck-mac.sh)" _ --ring preprod
```

Accepted values: `prod`, `preprod`, `test`.

### Running FlightCheck again (after initial setup)

Once you've run the installer once, you can re-run FlightCheck directly without going through setup again. The HTML report opens in your default browser when the run finishes — pass `--no-open` to skip (useful for CI / headless / SSH sessions).

**Windows:**
```powershell
cd $env:USERPROFILE\source\Employee-Self-Service-Agent-Developer-Kit\solutions\ess-maker-skills
python scripts/flightcheck/cli.py --scope full
```

**macOS:**
```bash
cd ~/source/Employee-Self-Service-Agent-Developer-Kit/solutions/ess-maker-skills
../../.venv/bin/python scripts/flightcheck/cli.py --scope full
```

## Files

| File | Purpose |
|---|---|
| `Install-EssAdk.ps1` | Windows orchestrator. Installs toolchain via winget, pip dependencies, clones repo, installs extensions, launches VS Code. With `-FlightCheckOnly`, installs minimal toolchain and runs FlightCheck. |
| `install-ess-adk.sh` | macOS orchestrator. Same as above but uses Homebrew. Set `FLIGHTCHECK_ONLY=true` for FlightCheck-only mode. |
| `bootstrap.ps1` | Windows one-liner entry point (asks Maker vs Developer in the terminal before VS Code launches). |
| `bootstrap-lite.ps1` | Windows one-liner entry point (Maker mode - guided rail layout; previously named "Lite"). |
| `bootstrap-dev.ps1` | Windows one-liner entry point (Developer mode - default VS Code layout; previously named "Standard"). |
| `bootstrap-flightcheck.ps1` | Windows one-liner entry point (FlightCheck only). |
| `bootstrap-mac.sh` | macOS one-liner entry point (asks Maker vs Developer in the terminal before VS Code launches). |
| `bootstrap-lite-mac.sh` | macOS one-liner entry point (Maker mode - guided rail layout; previously named "Lite"). |
| `bootstrap-dev-mac.sh` | macOS one-liner entry point (Developer mode - default VS Code layout; previously named "Standard"). |
| `bootstrap-flightcheck-mac.sh` | macOS one-liner entry point (FlightCheck only). |
| `ess-adk-setup.winget.yaml` | Declarative DSC config consumed by `winget configure` (optional Windows path). |
| `telemetry/install-telemetry.ps1` | Installer telemetry emitter (PowerShell). Fail-open; emits install start/step/completion to Aria/1DS. |
| `telemetry/install-telemetry.sh` | Installer telemetry emitter (bash) — macOS/Linux mirror of the PowerShell emitter. |
| `.devcontainer/devcontainer.json` | Codespace configuration. Pre-installs Python 3.12, pip dependencies, and Copilot extensions. |

**Installer telemetry.** The installers emit pseudonymous setup-reliability
telemetry (install start / per-step / success-failure-cancelled completion, with
the installer variant, platform, failing step and a scrubbed error category)
natively from PowerShell/bash, because they run before Python exists. It is
fail-open — a telemetry issue never affects the install — and honors the unified
opt-out (`ESS_ADK_TELEMETRY=off`, or `python scripts/adk_telemetry.py off`). The
bootstraps download the emitter into their temp dir and pass its path via
`ESS_INSTALL_TELEMETRY_LIB`; if it can't be fetched, the install proceeds with
no-op stubs. See the ADK "Telemetry & Privacy" section for the full data model.

## Dependencies

The full one-shot installer and Codespace provision the dependencies below.
Offline, enterprise-policy, or installation failures produce explicit warnings
and repair instructions; they do not establish Workday readiness. IT-managed
machines can use pre-provisioned compatible tools.

### Local tools (platform installers and per-user .NET tooling)

| Tool | Version | Purpose | FlightCheck only? |
|------|---------|---------|:-----------------:|
| Python | 3.12 | Runtime for FlightCheck and maker scripts | ✅ |
| Git | Latest | Clone the repo, version control | ✅ |
| GitHub CLI (`gh`) | Latest | Device-code auth flow for private repo clone | ❌ |
| VS Code | Latest | Editor and Copilot host | ❌ |
| PowerShell 7 | Latest | Script execution (Windows only) | ❌ |
| .NET runtime / SDK | 10 runtime; SDK 10 or later for PAC acquisition | Object Model serialization and PAC installation; missing SDK/runtime is provisioned per user | ❌ |
| NuGet | Latest available | Retrieves Microsoft Object Model packages using configured package sources | ❌ |
| Power Platform CLI (`pac`) | Capability-checked, not a numeric minimum | Workday package installation and optional connection-discovery fallback | ❌ |

### Power Platform CLI (PAC)

The full Windows, macOS, and Codespaces paths run
`solutions/ess-maker-skills/scripts/install_pac_cli.py` after cloning.
FlightCheck-only installs do not provision PAC.

The installer reports the **exact executable and version** selected by ADK,
then reuses Workday Connect's read-only command/option probes: package
installation, authentication-profile commands, and
`connectivity list-connections --environment --json`. A version string alone
is not proof of compatibility; no numeric minimum is established.

A compatible existing copy is reused without installing an SDK or updating PAC.
An incompatible or unlaunchable existing copy is preserved, with exact-path
repair guidance. In particular,
`%LOCALAPPDATA%\InternalTools\pac\pac.exe` takes precedence over PAC on PATH:
installing or updating another copy does not fix that managed installation.
Use its original provisioning mechanism or ask IT to repair it.

If PAC is absent, the helper installs the latest stable
`Microsoft.PowerApps.CLI.Tool` distribution as a
[per-user .NET tool](https://learn.microsoft.com/power-platform/developer/howto/install-cli-net-tool)
in an ADK-private tool directory, then verifies it through a PAC-specific
launcher. This route needs an SDK, not
just a runtime. The helper verifies an architecture-matched SDK (10 or later)
and .NET 10 execution runtime; if missing, it uses Microsoft's
[`dotnet-install` script](https://learn.microsoft.com/dotnet/core/tools/dotnet-install-script)
to provision the .NET 10 SDK/runtime under the current user's `.dotnet` folder
without elevation. Existing NuGet/proxy policy remains in effect.

The launcher is under `%USERPROFILE%\.dotnet\tools\ess-adk-pac` on Windows or
`$HOME/.dotnet/tools/ess-adk-pac` on macOS/Linux (`DOTNET_CLI_HOME` overrides the
CLI home). Its `tool` subdirectory holds the actual PAC installation.
Only the launcher's PATH entry is persisted and passed to installer-launched
VS Code. `DOTNET_ROOT` and architecture-specific runtime settings apply only
to the PAC child process; existing .NET applications keep their runtime
discovery settings. The Windows launcher uses .NET Framework and is compiled
with its built-in compiler, so it does not itself need the private .NET runtime.
Close **all** existing VS Code windows and restart;
on Codespaces, reconnect so the login-shell environment is refreshed.
If environment persistence or refresh fails, PAC is not reported ready.

To inspect compatibility without installing or updating anything, run from
the repository root.

Windows:

```powershell
python solutions\ess-maker-skills\scripts\install_pac_cli.py --check-only
```

macOS:

```bash
.venv/bin/python solutions/ess-maker-skills/scripts/install_pac_cli.py --check-only
```

Codespaces:

```bash
python solutions/ess-maker-skills/scripts/install_pac_cli.py --check-only
```

For a missing installation, rerun the same helper without `--check-only`.
For an existing **.NET global-tool** copy, the supported manual update is:

```text
dotnet tool update --global Microsoft.PowerApps.CLI.Tool
```

For the ADK-private copy, use an SDK that supports PAC and target its `tool`
directory instead:

```text
dotnet tool update --tool-path "<launcher-directory>/tool" Microsoft.PowerApps.CLI.Tool
```

Do not update an unrelated global copy to repair the ADK launcher.

Verify the SDK/runtime first and recheck the selected executable afterward.
For offline/policy-controlled machines, ask IT to provide compatible PAC and
its architecture-matched runtime or approve access to the Microsoft SDK
download and configured NuGet feeds; then rerun the check. No installer step
signs in, creates/selects PAC authentication profiles, or installs the Workday
package. Authentication remains an explained operation-time action for the
intended maker, cloud, and environment.

Workday Preflight remains conditional: missing package-install capability
blocks only when the package is absent. If the package exists and API-based
connection discovery works, unavailable PAC fallback remains a warning.

### Python packages (installed via pip from `scripts/requirements.txt`)

| Package | Purpose |
|---------|---------|
| `msal` | Microsoft Authentication Library — Entra ID auth for FlightCheck |
| `requests` | HTTP client for Dataverse / Graph API calls |
| `urllib3` | HTTP transport layer (requests dependency, pinned) |
| `httpx` | Async HTTP client for the AgentConfiguration API |
| `mcp` | MCP server runtime for landing-page configuration tools and widgets |
| `PyYAML` | YAML parsing for topic schema validation |
| `defusedxml` | Safe XML parsing for Workday SOAP responses (XXE-hardened) |
| `pythonnet` | Loads the Microsoft Object Model serializer in Python (full install only) |

### VS Code extensions

| Extension | Purpose |
|-----------|---------|
| `GitHub.copilot` | GitHub Copilot AI completions |
| `GitHub.copilot-chat` | Copilot Chat — the primary maker interface |
| `ms-python.python` | Python language support, linting, debugging |

### Codespaces environment

The devcontainer provides an equivalent pre-built environment:
- **Base image:** `mcr.microsoft.com/devcontainers/python:3.12` (includes Python, git, common dev tools)
- **Python packages:** Installed from `scripts/requirements.txt` via `postCreateCommand`
- **VS Code extensions:** Copilot, Copilot Chat, Python (specified in `customizations.vscode.extensions`)
- **Additional features:** GitHub CLI (via devcontainer features)
- **Additional runtime:** .NET 10, Mono, and NuGet for Microsoft Object Model serialization
- **Workday tooling:** capability-checked PAC, with a per-user .NET SDK/runtime when needed

### Microsoft Object Model packages

The full installer retrieves the exact Microsoft Object Model package versions required by the kit. NuGet uses the standard machine, user, and repository configuration hierarchy, including enterprise feeds, credentials, proxies, and package-source mappings. On macOS, package signatures are checked by the .NET SDK with `dotnet nuget verify --all`; Mono NuGet remains responsible only for package acquisition. When an existing .NET 10 SDK is unavailable, the installer uses Microsoft's `dotnet-install.sh` to install it under `~/.dotnet` without administrator privileges or a system package. If signature verification cannot run or reports a failure, setup prints a warning and continues with the downloaded package.

If the runtime, NuGet, or Object Model packages cannot be installed, setup warns and continues. Object Model serialization remains unavailable until the reported dependency is installed and the package installer below is rerun.

To use a specific NuGet configuration, set `ESS_ADK_NUGET_CONFIG` before running the installer. To use one package source or an offline package directory, set `ESS_ADK_NUGET_SOURCE` instead.

For an existing clone, install the packages directly:

```powershell
python solutions\ess-maker-skills\scripts\install_agentbuilder_object_model.py
```

## How to test it locally

### Windows

From this folder:

```powershell
# Run the full installer end-to-end:
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -InstallRoot $env:USERPROFILE\source-test
```

Useful flags during testing:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -SkipExtensions      # skip code --install-extension calls
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -SkipClone           # skip git clone (toolchain only)
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -SkipLaunch          # don't open VS Code at the end
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -FlightCheckOnly     # minimal install for FlightCheck only
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -InstallMode maker     # pin Maker mode (guided rail)
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -InstallMode developer # pin Developer mode (default VS Code layout)
powershell -NoProfile -ExecutionPolicy Bypass -File .\Install-EssAdk.ps1 -SkipMakerProfile      # legacy alias: coerced to Developer mode
```

For air-gapped / locked-down environments, IT can mirror the files internally and serve them from an intranet URL by passing `-SourceBaseUrl`.

### macOS

From this folder:

```bash
# Full installer (asks Maker or Developer in the terminal before VS Code launches):
bash install-ess-adk.sh

# Pin Maker mode (guided rail layout):
INSTALL_MODE=maker bash install-ess-adk.sh

# Pin Developer mode (default VS Code layout):
INSTALL_MODE=developer bash install-ess-adk.sh

# Legacy alias (still accepted; coerced to INSTALL_MODE=developer):
SKIP_MAKER_PROFILE=true bash install-ess-adk.sh

# FlightCheck only:
FLIGHTCHECK_ONLY=true bash install-ess-adk.sh

# Custom install location:
ESS_ADK_INSTALL_ROOT=~/projects bash install-ess-adk.sh

# Test against a branch:
ESS_ADK_ALLOW_CUSTOM_REF=true ESS_ADK_BRANCH=my-feature bash install-ess-adk.sh
```

For air-gapped environments, set `ESS_ADK_SOURCE_URL` in the bootstrap scripts to point at your internal mirror.
