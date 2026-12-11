<#
.SYNOPSIS
    One-liner bootstrap for Declarative Agent FlightCheck installation.

.DESCRIPTION
    Downloads the installer script into a temp folder and runs it with
    -FlightCheckOnly. Installs only Python + Git, pip dependencies, and
    selects a native Declarative Agent and runs shared maker setup diagnostics.
    Legacy/custom-engine agents and environment-only runs are not supported
    by this standalone entry point.

    Designed to be invoked from a single command:

        iex (irm https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/main/setup/bootstrap-flightcheck.ps1)

    All real work happens in Install-EssAdk.ps1; this file just gets the bits
    onto the customer's machine and passes the -FlightCheckOnly flag.

.PARAMETER InstallRoot
    Forwarded to Install-EssAdk.ps1. See that script for details.

.PARAMETER Branch
    Defaults to "main". Other branches or tags require -AllowCustomRef.

.PARAMETER AllowCustomRef
    Maintainer/testing opt-in to download and install a custom branch or tag.

.PARAMETER Checkpoint
    Run only this checkpoint ID or family (for example WD-RUN-001).
    When omitted, runs the full DA setup diagnostics.

.PARAMETER SourceBaseUrl
    Where to fetch the installer files from. Defaults to the raw GitHub URL of
    the setup folder. Override for testing.
#>

[CmdletBinding()]
param(
    [string] $InstallRoot,
    [string] $Branch = 'main',
    [switch] $AllowCustomRef,
    [ValidateSet('prod', 'preprod', 'test')]
    [string] $Ring = 'prod',
    [string] $SourceBaseUrl,
    [ValidateNotNullOrEmpty()]
    [string] $Checkpoint
)

if ($Branch -cne 'main' -and -not $AllowCustomRef) {
    throw "Customer installs use 'main'. Testing another branch or tag requires -AllowCustomRef."
}

# Derive SourceBaseUrl from $Branch so that passing -Branch also fetches the
# installer files from that branch. If we hardcoded the default to `main` the
# `-Branch <fix>` path would download Install-EssAdk.ps1 from main and never
# exercise the fix - a footgun for anyone testing a branch end-to-end via the
# customer-facing one-liner. Explicit -SourceBaseUrl still wins.
if (-not $SourceBaseUrl) {
    $SourceBaseUrl = "https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/$Branch/setup"
}

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$tempDir = Join-Path $env:TEMP "ess-adk-bootstrap-$([Guid]::NewGuid().ToString('N').Substring(0,8))"
New-Item -ItemType Directory -Path $tempDir -Force | Out-Null

$files = @(
    'Install-EssAdk.ps1'
)

Write-Host "Fetching ESS ADK bootstrap files to $tempDir" -ForegroundColor Cyan
foreach ($f in $files) {
    $url = "$SourceBaseUrl/$f"
    $dst = Join-Path $tempDir $f
    Write-Host "  $url"
    try {
        Invoke-WebRequest -Uri $url -OutFile $dst -UseBasicParsing -TimeoutSec 60
    } catch {
        Write-Host "  [ERR] Failed to download: $url" -ForegroundColor Red
        Write-Host "  If raw.githubusercontent.com is blocked by your firewall/proxy," -ForegroundColor Yellow
        Write-Host "  download the repo manually and run:" -ForegroundColor Yellow
        Write-Host "    .\setup\Install-EssAdk.ps1 -FlightCheckOnly" -ForegroundColor Yellow
        throw $_
    }
}

# Best-effort: fetch the installer telemetry emitter (fail-open - a telemetry
# download failure must never block the install).
$telLib = Join-Path $tempDir 'install-telemetry.ps1'
try {
    Invoke-WebRequest -Uri "$SourceBaseUrl/telemetry/install-telemetry.ps1" -OutFile $telLib -UseBasicParsing -TimeoutSec 30
    $env:ESS_INSTALL_TELEMETRY_LIB = $telLib
} catch {
    Write-Host "  [warn] Installer telemetry unavailable (continuing)" -ForegroundColor DarkYellow
}

$installer = Join-Path $tempDir 'Install-EssAdk.ps1'

# Run the installer in-memory (as a script block) so execution policy never
# applies - the script content is never "executed from disk". Read as UTF-8
# explicitly: Windows PowerShell 5.1 otherwise decodes a no-BOM file as ANSI
# (CP1252), which mangles any non-ASCII byte and breaks ScriptBlock parsing.
$scriptContent = [System.IO.File]::ReadAllText($installer, [System.Text.Encoding]::UTF8)
$scriptBlock = [ScriptBlock]::Create($scriptContent)

$installerArgs = @{ Branch = $Branch; FlightCheckOnly = $true; Ring = $Ring }
if ($AllowCustomRef) { $installerArgs.AllowCustomRef = $true }
if ($InstallRoot) { $installerArgs.InstallRoot = $InstallRoot }
if ($Checkpoint) { $installerArgs.Checkpoint = $Checkpoint }

& $scriptBlock @installerArgs
