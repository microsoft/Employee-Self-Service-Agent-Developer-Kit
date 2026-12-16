<#
.SYNOPSIS
    Lightweight smoke tests for Install-EssAdk.ps1 logic.
    Run with: pwsh -File Install-EssAdk.Tests.ps1
#>

$ErrorActionPreference = 'Stop'
$passed = 0
$failed = 0

function Test([string]$Name, [scriptblock]$Block) {
    try {
        & $Block
        $script:passed++
        Write-Host "  [PASS] $Name" -ForegroundColor Green
    } catch {
        $script:failed++
        Write-Host "  [FAIL] $Name" -ForegroundColor Red
        Write-Host "    $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# Load the installer source to validate syntax and extract logic
$installerPath = Join-Path $PSScriptRoot 'Install-EssAdk.ps1'
$src = Get-Content $installerPath -Raw

Write-Host "Install-EssAdk.ps1 validation:" -ForegroundColor Cyan

Test 'script parses without syntax errors' {
    $tokens = $null; $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($installerPath, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) {
        throw "Parse errors: $($errors[0].Message)"
    }
}

Test 'script declares InstallMode parameter' {
    if ($src -notmatch "\[string\]\s*\`$InstallMode\s*=\s*'prompt'") {
        throw 'InstallMode parameter with prompt default not found'
    }
    if ($src -notmatch "ValidateSet\('maker',\s*'developer',\s*'prompt'") {
        throw "InstallMode ValidateSet should start with the canonical 'maker','developer','prompt' triple"
    }
    # Legacy aliases 'lite'/'standard' remain in the ValidateSet so old
    # bootstrap-lite invocations and any pinned CI script don't blow up
    # under the rename.
    if ($src -notmatch "ValidateSet\('maker',\s*'developer',\s*'prompt',\s*'lite',\s*'standard'\)") {
        throw "InstallMode ValidateSet should also accept legacy 'lite','standard' values"
    }
}

Test 'script declares SkipMakerProfile parameter (back-compat)' {
    if ($src -notmatch '\[switch\]\s*\$SkipMakerProfile') {
        throw 'SkipMakerProfile switch parameter not found'
    }
}

Test 'SkipMakerProfile forces InstallMode developer for back-compat' {
    if ($src -notmatch 'if\s*\(\$SkipMakerProfile\)\s*\{\s*\$InstallMode\s*=\s*''developer''\s*\}') {
        throw 'SkipMakerProfile back-compat coercion to InstallMode=developer not found'
    }
}

Test 'legacy InstallMode values (lite/standard) are coerced to maker/developer' {
    if ($src -notmatch "if\s*\(\`$InstallMode\s+-eq\s+'lite'\)\s*\{\s*\`$InstallMode\s*=\s*'maker'\s*\}") {
        throw "legacy 'lite' -> 'maker' coercion missing"
    }
    if ($src -notmatch "if\s*\(\`$InstallMode\s+-eq\s+'standard'\)\s*\{\s*\`$InstallMode\s*=\s*'developer'\s*\}") {
        throw "legacy 'standard' -> 'developer' coercion missing"
    }
}

Test 'InstallMode=prompt fires a Maker/Developer prompt in the installer terminal' {
    # The installer resolves the mode in the terminal before handing off
    # to VS Code so essMaker.mode is written to settings.json before any
    # editor UI appears - the answer never races with the theme picker
    # or GitHub Copilot sign-in that VS Code renders on first launch.
    if ($src -notmatch "if\s*\(\`$InstallMode\s+-eq\s+'prompt'\)") {
        throw 'no prompt branch guarding InstallMode=prompt'
    }
    if ($src -notmatch 'Read-Host') { throw 'terminal prompt must use Read-Host' }
    if ($src -notmatch 'Maker \(recommended\)') { throw 'Maker option label missing from prompt copy' }
    if ($src -notmatch '\[2\] Developer') { throw 'Developer option label missing from prompt copy' }
}

Test 'InstallMode=prompt defaults to maker under non-interactive stdin / CI' {
    if ($src -notmatch 'IsInputRedirected') {
        throw 'non-interactive detection (Console::IsInputRedirected) missing'
    }
    if ($src -notmatch '\$env:CI') { throw 'CI env-var non-interactive guard missing' }
    if ($src -notmatch 'Defaulting to Maker mode') {
        throw 'non-interactive branch should default to Maker mode with a visible message'
    }
}

Test 'Install-EssAdk.ps1 parses under Windows PowerShell 5.1' {
    # F-1: the supported Windows path invokes Windows PowerShell 5.1 - if
    # anything in the script uses a PS7-only operator (``??``, ``?.``,
    # pipeline chain ``||`` / ``&&``, ternary) the 5.1 parser rejects the
    # whole file before running a line. Testing under $PSVersionTable
    # (which is PS7 in this suite) catches nothing; we have to invoke
    # ``powershell.exe`` (5.1) explicitly with -NoProfile -Command and let
    # its Language.Parser::ParseFile look at the file.
    if (-not $IsWindows) {
        # Non-Windows test host: skip (macOS / Linux CI). Windows CI hits
        # the parser probe below. Guarding on $IsWindows before touching
        # $env:SystemRoot avoids a Join-Path null-Path throw on Linux,
        # where SystemRoot does not exist.
        return
    }
    $pwsh5 = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path $pwsh5)) {
        # Windows host without inbox PowerShell 5.1 (unusual): skip.
        return
    }
    $scriptPath = $installerPath
    $probe = @'
$errors = $null
$tokens = $null
[System.Management.Automation.Language.Parser]::ParseFile($args[0], [ref]$tokens, [ref]$errors) | Out-Null
if ($errors.Count -gt 0) {
    $errors | ForEach-Object { Write-Output $_.Message }
    exit 1
}
exit 0
'@
    $probeFile = Join-Path $env:TEMP 'ess-adk-ps51-parse-probe.ps1'
    Set-Content -LiteralPath $probeFile -Value $probe -Encoding ASCII
    try {
        $result = & $pwsh5 -NoProfile -ExecutionPolicy Bypass -File $probeFile $scriptPath 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "PS 5.1 parser rejected Install-EssAdk.ps1: $($result -join '; ')"
        }
    } finally {
        Remove-Item -LiteralPath $probeFile -ErrorAction SilentlyContinue
    }
}

Test 'installer answer-normalization is PS 5.1 compatible (no ??)' {
    # Direct guard rail for F-1: fail loudly if a future edit reintroduces
    # ``??`` in executable code. Strip PowerShell single-line comments
    # first so the guard-rail commentary in the script itself does not
    # trip this check.
    $stripped = ($src -split "`n" | ForEach-Object { ($_ -replace '#.*$', '') }) -join "`n"
    if ($stripped -match '\?\?') {
        throw 'Install-EssAdk.ps1 must not use PS7-only ``??`` (breaks Windows PowerShell 5.1). Use ``if ($null -eq ...) { ... }`` instead.'
    }
}

Test 'script declares SkipLaunch parameter' {
    if ($src -notmatch '\[switch\]\s*\$SkipLaunch') {
        throw 'SkipLaunch switch parameter not found'
    }
}

Test 'known VS Code path fallback exists' {
    if ($src -notmatch 'Programs\\Microsoft VS Code\\bin\\code\.cmd') {
        throw 'Known VS Code path fallback not found'
    }
}

Test 'shared code CLI resolver is used in extension install section' {
    $extensionSection = ($src -split '# 4\. VS Code extensions')[1] -split '# 5\. Clone repo' | Select-Object -First 1
    if (-not $extensionSection) { throw 'Could not find section 4' }
    if ($extensionSection -notmatch '\$code\s*=\s*Resolve-CodeCommand') {
        throw 'Extension section does not use Resolve-CodeCommand'
    }
}

Test 'shared code CLI resolver is used in launch section' {
    $launchSection = ($src -split '# 7\. Launch')[1]
    if (-not $launchSection) { throw 'Could not find section 7' }
    if ($launchSection -notmatch '\$code\s*=\s*Resolve-CodeCommand') {
        throw 'Launch section does not use Resolve-CodeCommand'
    }
}

Test 'non-git directory detection exists' {
    if ($src -notmatch '\.git.*directory|Test-Path.*\.git') {
        throw 'Non-git directory detection not found'
    }
}

Test 'extension installs in every mode (writes essMaker.mode setting from resolved $modeLabel)' {
    if ($src -notmatch "essMaker\.mode.*\`$settingsModeValue") {
        throw 'Mode setting write logic (uses $settingsModeValue) not found'
    }
    if ($src -notmatch '\$settingsModeValue\s*=\s*\$modeLabel') {
        throw '$settingsModeValue should be assigned directly from the CLI-resolved $modeLabel (never "prompt" by this point)'
    }
}

# Validate bootstrap scripts
Write-Host "`nbootstrap.ps1:" -ForegroundColor Cyan

$bootstrapPath = Join-Path $PSScriptRoot 'bootstrap.ps1'
$bootstrapSrc = Get-Content $bootstrapPath -Raw

Test 'bootstrap.ps1 parses without errors' {
    $tokens = $null; $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($bootstrapPath, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) { throw "Parse errors: $($errors[0].Message)" }
}

Test 'bootstrap.ps1 does not pin SkipMakerProfile (consolidated installer resolves mode in the CLI)' {
    if ($bootstrapSrc -match 'SkipMakerProfile\s*=\s*\$true') {
        throw 'bootstrap.ps1 should not set SkipMakerProfile = $true after installer consolidation (ADO #7895603)'
    }
    if ($bootstrapSrc -match "InstallMode\s*=\s*'(maker|developer|lite|standard)'") {
        throw "bootstrap.ps1 should not pin InstallMode; it should let the installer default to 'prompt' so VS Code asks the maker."
    }
}

Write-Host "`nbootstrap-lite.ps1:" -ForegroundColor Cyan

$litePath = Join-Path $PSScriptRoot 'bootstrap-lite.ps1'
$liteSrc = Get-Content $litePath -Raw

Test 'bootstrap-lite.ps1 parses without errors' {
    $tokens = $null; $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($litePath, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) { throw "Parse errors: $($errors[0].Message)" }
}

Test 'bootstrap-lite.ps1 passes -InstallMode maker (back-compat shim for legacy URL)' {
    if ($liteSrc -match 'SkipMakerProfile\s*=\s*\$true') {
        throw 'bootstrap-lite.ps1 should not set SkipMakerProfile = $true'
    }
    if ($liteSrc -notmatch "InstallMode\s*=\s*'maker'") {
        throw "bootstrap-lite.ps1 should pin InstallMode = 'maker' so old links keep landing in maker mode (was 'lite' before the rename)"
    }
}

Write-Host "`nbootstrap-dev.ps1:" -ForegroundColor Cyan

$devPath = Join-Path $PSScriptRoot 'bootstrap-dev.ps1'
$devSrc = if (Test-Path $devPath) { Get-Content $devPath -Raw } else { '' }

Test 'bootstrap-dev.ps1 exists' {
    if (-not (Test-Path $devPath)) {
        throw "bootstrap-dev.ps1 should exist as the shortcut for makers who want the Developer (default VS Code) experience"
    }
}

Test 'bootstrap-dev.ps1 parses without errors' {
    if (-not $devSrc) { return }
    $tokens = $null; $errors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile($devPath, [ref]$tokens, [ref]$errors)
    if ($errors.Count -gt 0) { throw "Parse errors: $($errors[0].Message)" }
}

Test 'bootstrap-dev.ps1 passes -InstallMode developer' {
    if (-not $devSrc) { throw 'bootstrap-dev.ps1 does not exist' }
    if ($devSrc -notmatch "InstallMode\s*=\s*'developer'") {
        throw "bootstrap-dev.ps1 should pin InstallMode = 'developer'"
    }
}

# ---------------------------------------------------------------------------
# Encoding safety - regression guard for the Windows PowerShell 5.1 crash.
#
# 5.1 decodes a no-BOM script as ANSI (CP1252), so any non-ASCII byte (e.g. an
# em-dash U+2014) is mangled and [ScriptBlock]::Create parsing fails with a
# cascade of "Unexpected token" errors. The 'parses without errors' tests above
# use the running PowerShell (7 in CI), which defaults to UTF-8 and therefore
# does NOT catch this - so we assert ASCII-only bytes directly (parser- and
# version-independent), and check the bootstraps decode as UTF-8 explicitly.
# See PR #185.
# ---------------------------------------------------------------------------
Write-Host "`nEncoding safety:" -ForegroundColor Cyan

Test 'all setup/*.ps1 are ASCII-only (Windows PowerShell 5.1 safe)' {
    $offenders = @()
    Get-ChildItem (Join-Path $PSScriptRoot '*.ps1') | ForEach-Object {
        $lines = [System.IO.File]::ReadAllLines($_.FullName, [System.Text.Encoding]::UTF8)
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '[^\x00-\x7F]') {
                $offenders += "$($_.Name):$($i + 1)"
            }
        }
    }
    if ($offenders.Count -gt 0) {
        throw "Non-ASCII characters found (replace with ASCII to keep the installer 5.1-safe): $($offenders -join ', ')"
    }
}

Test 'bootstraps read the fetched installer as UTF-8 explicitly' {
    foreach ($name in @('bootstrap.ps1', 'bootstrap-lite.ps1', 'bootstrap-flightcheck.ps1')) {
        $path = Join-Path $PSScriptRoot $name
        if (-not (Test-Path $path)) { continue }
        $text = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
        if ($text -notmatch 'ReadAllText\(\$installer,\s*\[System\.Text\.Encoding\]::UTF8\)') {
            throw "$name does not read the installer via [IO.File]::ReadAllText(`$installer, [System.Text.Encoding]::UTF8) - Get-Content -Raw can mis-decode under 5.1"
        }
    }
}

# ---------------------------------------------------------------------------
# Installer telemetry wiring (ADO 7557940)
# ---------------------------------------------------------------------------
Write-Host "`nInstaller telemetry wiring (Install-EssAdk.ps1):" -ForegroundColor Cyan

Test 'initializes installer telemetry after locating the emitter' {
    if ($src -notmatch 'Initialize-EssInstallTelemetry') { throw 'Initialize-EssInstallTelemetry call not found' }
    if ($src -notmatch 'ESS_INSTALL_TELEMETRY_LIB') { throw 'ESS_INSTALL_TELEMETRY_LIB lookup not found' }
}

Test 'defines no-op telemetry stubs when the emitter is absent (fail-open)' {
    if ($src -notmatch 'function Initialize-EssInstallTelemetry') { throw 'no-op stub fallback not found' }
}

Test 'derives installer mode (flightcheck | adk) - lite consolidated into adk' {
    if ($src -notmatch "FlightCheckOnly.*'flightcheck'") { throw 'flightcheck mode not derived' }
    if ($src -notmatch "\}\s*else\s*\{\s*'adk'\s*\}") { throw "post-consolidation installer identity should collapse to 'adk' for non-flightcheck installs" }
    if ($src -match "SkipMakerProfile.*'adk'.*else.*'lite'") { throw 'lite installer identity should no longer be derived here (installMode dim carries the distinction)' }
}

Test 'passes -InstallMode to Initialize-EssInstallTelemetry' {
    if ($src -notmatch 'Initialize-EssInstallTelemetry\s+-Installer\s+\$essInstaller\s+-InstallMode\s+\$modeLabel') {
        throw '-InstallMode $modeLabel must be threaded into telemetry init'
    }
}

Test 'Write-Step is hooked to emit a per-step telemetry event' {
    if ($src -notmatch 'Write-EssInstallStep\s+-Step\s+\(Get-EssStepKey') { throw 'Write-Step does not emit a telemetry step' }
}

Test 'main body is wrapped so a completion event is always emitted' {
    if ($src -notmatch "Complete-EssInstallTelemetry\s+-Outcome\s+'failure'") { throw 'failure completion not found' }
    if ($src -notmatch "Complete-EssInstallTelemetry\s+-Outcome\s+'success'") { throw 'success completion not found' }
    if ($src -notmatch '(?s)\btry\s*\{.*\}\s*catch\s*\{.*\}\s*finally\s*\{') { throw 'try/catch/finally wrapper not found' }
}

# --- Emitter files: existence, parse, and pure-function behaviour ----------
Write-Host "`nInstaller telemetry emitters:" -ForegroundColor Cyan

$psEmitter = Join-Path $PSScriptRoot 'telemetry/install-telemetry.ps1'
$shEmitter = Join-Path $PSScriptRoot 'telemetry/install-telemetry.sh'

Test 'PowerShell emitter exists and parses without errors' {
    if (-not (Test-Path $psEmitter)) { throw 'telemetry/install-telemetry.ps1 missing' }
    $errors = $null
    [System.Management.Automation.Language.Parser]::ParseFile($psEmitter, [ref]$null, [ref]$errors) | Out-Null
    if ($errors.Count -gt 0) { throw "Parse errors: $($errors[0].Message)" }
}

Test 'bash emitter exists with a shebang' {
    if (-not (Test-Path $shEmitter)) { throw 'telemetry/install-telemetry.sh missing' }
    $first = (Get-Content $shEmitter -TotalCount 1)
    if ($first -notmatch '^#!') { throw 'bash emitter missing shebang' }
}

# Dot-source the PS emitter and exercise its pure (no-network) functions.
. $psEmitter

Test 'installer telemetry emits no tenant dimension (unknowable pre-sign-in)' {
    # The installer runs before sign-in, so the tenant is never known; emitting
    # tenantId/tenantClass produced a meaningless 'unknown' on ~every event.
    $data = Get-EssTelCommonData
    if ($data.ContainsKey('tenantId'))    { throw 'tenantId should not be emitted by the installer' }
    if ($data.ContainsKey('tenantClass')) { throw 'tenantClass should not be emitted by the installer' }
    if (Get-Command -Name 'Get-EssTelTenantClass' -ErrorAction SilentlyContinue) { throw 'Get-EssTelTenantClass should be removed' }
}
Test 'scrub strips paths, urls, emails and guids' {
    $s = ConvertTo-EssTelScrubbed -Text 'boom C:\Users\x https://a.com/b user@contoso.com 72f988bf-86f1-41af-91ab-2d7cd011db47'
    if ($s -match 'C:\\Users' -or $s -match 'https://' -or $s -match '@contoso' -or $s -match '72f988bf') { throw "not scrubbed: $s" }
}
Test 'opt-out is honored via the ESS_ADK_TELEMETRY env var' {
    $old = $env:ESS_ADK_TELEMETRY
    try { $env:ESS_ADK_TELEMETRY = 'off'; if (Test-EssTelemetryEnabled) { throw 'should be disabled' } }
    finally { $env:ESS_ADK_TELEMETRY = $old }
}
Test 'envelope iKey uses the o: prefix of the token before the first dash' {
    if ((Get-EssTelEnvelopeIKey -FullIKey 'abc123-def-456') -ne 'o:abc123') { throw 'envelope ikey wrong' }
}
Test 'envelope time is culture-invariant ISO-8601 (non-colon-separator locales)' {
    # Regression: a custom DateTime format string renders ':' as the current
    # culture's TimeSeparator ('.' under fi-FI), which would corrupt the
    # Common Schema time field. It must stay ISO-8601 regardless of locale.
    $orig = [System.Threading.Thread]::CurrentThread.CurrentCulture
    try {
        [System.Threading.Thread]::CurrentThread.CurrentCulture = [System.Globalization.CultureInfo]::GetCultureInfo('fi-FI')
        $envelope = New-EssTelEnvelope -Name 'ESSMakerKit.Installer.Start' -EnvelopeIKey 'o:abc' -Data @{}
        if ($envelope.time -notmatch '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$') { throw "time not ISO-8601 under fi-FI: $($envelope.time)" }
    } finally {
        [System.Threading.Thread]::CurrentThread.CurrentCulture = $orig
    }
}
Test 'installer telemetry emits an installMode dimension' {
    Initialize-EssInstallTelemetry -Installer 'adk' -InstallMode 'maker'
    try {
        $data = Get-EssTelCommonData
        if (-not $data.ContainsKey('installMode')) { throw 'installMode dimension not emitted' }
        if ($data.installMode -ne 'maker') { throw "installMode wrong: $($data.installMode)" }
    } finally { $script:EssTel.Ready = $false; $script:EssTel.Completed = $false }
}

Test 'installer telemetry defaults installMode to prompt when unspecified' {
    Initialize-EssInstallTelemetry -Installer 'adk'
    try {
        $data = Get-EssTelCommonData
        if ($data.installMode -ne 'prompt') { throw "expected default prompt, got: $($data.installMode)" }
    } finally { $script:EssTel.Ready = $false; $script:EssTel.Completed = $false }
}

Test 'installer telemetry accepts legacy lite/standard values (back-compat)' {
    # Old bootstrap-lite invocations may still pass -InstallMode lite until
    # they resync. The emitter must accept those without validation errors.
    Initialize-EssInstallTelemetry -Installer 'adk' -InstallMode 'lite'
    try {
        if ($script:EssTel.InstallMode -ne 'lite') { throw "legacy 'lite' should be accepted verbatim" }
    } finally { $script:EssTel.Ready = $false; $script:EssTel.Completed = $false }
    Initialize-EssInstallTelemetry -Installer 'adk' -InstallMode 'standard'
    try {
        if ($script:EssTel.InstallMode -ne 'standard') { throw "legacy 'standard' should be accepted verbatim" }
    } finally { $script:EssTel.Ready = $false; $script:EssTel.Completed = $false }
}

Test 'maker installer identity is instrumented (post-consolidation)' {
    # Regression: pre-consolidation the emitter guarded out Installer='lite'
    # because the lite installer was slated for removal. With bootstrap-lite.ps1
    # now a compat shim into the unified installer that passes -InstallMode maker,
    # the guard would drop all shim events. It must be gone.
    $old = $env:ESS_ADK_TELEMETRY
    $oldSend = (Get-Command Send-EssTelEvent).ScriptBlock
    try {
        $env:ESS_ADK_TELEMETRY = 'on'
        Set-Item -Path Function:\Send-EssTelEvent -Value {
            param([hashtable]$Envelope)
            return 200
        }
        Initialize-EssInstallTelemetry -Installer 'lite' -InstallMode 'maker'
        if (-not $script:EssTel.Ready) { throw 'legacy lite installer identity should be telemetry-ready after consolidation' }
    } finally {
        Set-Item -Path Function:\Send-EssTelEvent -Value $oldSend
        $env:ESS_ADK_TELEMETRY = $old
        $script:EssTel.Ready = $false
        $script:EssTel.Completed = $false
    }
}
Test 'PowerShell emitter no longer guards out the legacy lite installer' {
    $emitterSrc = Get-Content $psEmitter -Raw
    if ($emitterSrc -match "if\s*\(\`$Installer\s+-eq\s+'lite'\)\s*\{\s*\`$script:EssTel\.Ready\s*=\s*\`$false") {
        throw 'PS emitter still guards out lite installer; guard should be removed after consolidation (ADO #7895603)'
    }
}
Test 'bash emitter still guards out the legacy lite installer (macOS scope unchanged in this iteration)' {
    # macOS consolidation is out of scope for the current PR. Until a follow-up
    # US addresses macOS, bootstrap-lite-mac.sh remains a separate installer
    # tagged as ess_tel_installer=lite and the bash emitter still gates it out.
    $shSrc = Get-Content $shEmitter -Raw
    if ($shSrc -notmatch 'ESS_TEL_INSTALLER.*==.*"lite"') { throw 'lite guard missing in bash emitter (macOS scope not yet migrated)' }
}

# --- macOS installer + all bootstraps wiring -------------------------------
Write-Host "`nmacOS installer + bootstrap telemetry wiring:" -ForegroundColor Cyan

$macInstaller = Get-Content (Join-Path $PSScriptRoot 'install-ess-adk.sh') -Raw

Test 'install-ess-adk.sh sources the emitter and initializes telemetry' {
    if ($macInstaller -notmatch 'ESS_INSTALL_TELEMETRY_LIB') { throw 'lib lookup missing' }
    if ($macInstaller -notmatch 'ess_tel_init') { throw 'ess_tel_init call missing' }
}
Test 'install-ess-adk.sh emits completion on exit via an EXIT trap' {
    if ($macInstaller -notmatch 'ess_tel_on_exit' -or $macInstaller -notmatch 'trap .* EXIT') { throw 'EXIT trap missing' }
}
Test 'install-ess-adk.sh step() emits a per-step telemetry event' {
    if ($macInstaller -notmatch 'ess_tel_step' -or $macInstaller -notmatch 'ess_step_key') { throw 'step hook missing' }
}

Test 'install-ess-adk.sh honors INSTALL_MODE (maker|developer|prompt) with legacy SKIP_MAKER_PROFILE alias' {
    if ($macInstaller -notmatch 'INSTALL_MODE=') { throw 'INSTALL_MODE env var not consumed' }
    if ($macInstaller -notmatch 'SKIP_MAKER_PROFILE.*==.*"true"[\s\S]{0,120}INSTALL_MODE="developer"') {
        throw 'legacy SKIP_MAKER_PROFILE=true should map to INSTALL_MODE=developer'
    }
    if ($macInstaller -notmatch 'INSTALL_MODE.*==.*"lite"[\s\S]{0,80}INSTALL_MODE="maker"') {
        throw "legacy 'lite' should be coerced to 'maker' on macOS"
    }
    if ($macInstaller -notmatch 'INSTALL_MODE.*==.*"standard"[\s\S]{0,80}INSTALL_MODE="developer"') {
        throw "legacy 'standard' should be coerced to 'developer' on macOS"
    }
    if ($macInstaller -notmatch 'INSTALL_MODE"?\s*==\s*"developer"') { throw 'developer launch branch missing' }
    # Maker is now the fall-through `else` branch of the launch block (prompt
    # is resolved to maker|developer before any launch code runs), so we
    # assert the maker log copy is present instead of the explicit == check.
    # In the guided-rail UX maker mode does not auto-run /setup; it opens the
    # guided view and the user clicks "Start set up", so we assert that copy.
    if ($macInstaller -notmatch 'guided Agent Developer Kit view') { throw 'maker launch branch (fall-through else) missing' }
}

Test 'Install-EssAdk.ps1 confirmation-gates closing running VS Code by PID' {
    if ($src -notmatch 'Get-Process\s+-Name\s+''Code'',\s*''Code-insiders''') {
        throw 'Windows installer must enumerate running VS Code processes'
    }
    if ($src -notmatch 'Read-Host\s+''(?:Close all running VS Code instances|VS Code needs to restart)') {
        throw 'Windows installer must ask before closing VS Code'
    }
    if ($src -notmatch 'Stop-Process\s+-Id\s+\$current\.Id') {
        throw 'Windows installer must stop specific VS Code PIDs, not use name-based termination'
    }
    if ($src -notmatch 'Confirm-StopRunningCode') {
        throw 'Windows installer must invoke the VS Code shutdown helper'
    }
    if ($src -notmatch 'Get-Process\s+-Id\s+\$process\.Id\s+-ErrorAction\s+SilentlyContinue') {
        throw 'Windows installer must re-query each VS Code PID before stopping it'
    }
    if ($src -notmatch 'Only report a failure if the PID is still alive') {
        throw 'Windows installer must suppress expected stale-PID shutdown races'
    }
}

Test 'bundled ESS Maker Profile is force-reinstalled even when its version is unchanged' {
    if ($src -notmatch '--install-extension\s+\$vsix\.FullName\s+--force') {
        throw 'Windows installer must force-reinstall the bundled VSIX so same-version branch payload changes are picked up'
    }
    if ($macInstaller -notmatch '--install-extension\s+"\$MAKER_VSIX"\s+--force') {
        throw 'macOS installer must force-reinstall the bundled VSIX so same-version branch payload changes are picked up'
    }
    if ($src -match 'makerProfileCurrent|already installed\) - \$modeLabel') {
        throw 'Windows installer must not skip the bundled VSIX solely because its version matches'
    }
    if ($macInstaller -match 'MAKER_VERSION.*already installed') {
        throw 'macOS installer must not skip the bundled VSIX solely because its version matches'
    }
}

Test 'install-ess-adk.sh confirmation-gates graceful VS Code quit before launch' {
    if ($macInstaller -notmatch 'pgrep\s+-f\s+''/Visual Studio Code\.app/''') {
        throw 'macOS installer must detect running VS Code'
    }
    if ($macInstaller -notmatch 'read\s+-r\s+-p\s+.*Close all running VS Code instances') {
        throw 'macOS installer must ask before closing VS Code'
    }
    if ($macInstaller -notmatch 'osascript\s+-e\s+''tell application "Visual Studio Code" to quit''') {
        throw 'macOS installer must request a graceful VS Code quit'
    }
    if ($macInstaller -notmatch 'close_running_vscode') {
        throw 'macOS installer must invoke the VS Code shutdown helper'
    }
}

Test 'install-ess-adk.sh INSTALL_MODE=prompt fires a terminal Maker/Developer prompt' {
    if ($macInstaller -notmatch 'INSTALL_MODE"?\s*==\s*"prompt"') { throw 'no prompt branch guarding INSTALL_MODE=prompt' }
    if ($macInstaller -notmatch 'read -r answer') { throw 'terminal read for maker/developer answer missing' }
    if ($macInstaller -notmatch '/dev/tty') {
        throw '/dev/tty read fallback required so the prompt works when the script is piped through bash from a curl one-liner'
    }
    if ($macInstaller -notmatch 'Maker \(recommended\)') { throw 'Maker option label missing from prompt copy' }
    if ($macInstaller -notmatch '\[2\] Developer') { throw 'Developer option label missing from prompt copy' }
}

Test 'install-ess-adk.sh INSTALL_MODE=prompt defaults to maker under non-interactive / CI' {
    if ($macInstaller -notmatch '\$\{CI:-\}') { throw 'CI env-var non-interactive guard missing' }
    if ($macInstaller -notmatch '! -t 0') { throw 'stdin-is-a-tty non-interactive guard missing' }
    if ($macInstaller -notmatch 'Defaulting to Maker mode') {
        throw 'non-interactive branch should default to Maker mode with a visible message'
    }
}

Test 'bootstrap-dev-mac.sh exists and pins INSTALL_MODE=developer' {
    $devMacPath = Join-Path $PSScriptRoot 'bootstrap-dev-mac.sh'
    if (-not (Test-Path $devMacPath)) { throw 'bootstrap-dev-mac.sh missing' }
    $devMacSrc = Get-Content $devMacPath -Raw
    if ($devMacSrc -notmatch 'INSTALL_MODE="developer"') { throw 'bootstrap-dev-mac.sh should pin INSTALL_MODE=developer' }
}

Test 'bootstrap-lite-mac.sh pins INSTALL_MODE=maker (back-compat shim)' {
    $liteMacSrc = Get-Content (Join-Path $PSScriptRoot 'bootstrap-lite-mac.sh') -Raw
    if ($liteMacSrc -notmatch 'INSTALL_MODE="maker"') { throw 'bootstrap-lite-mac.sh should pin INSTALL_MODE=maker so legacy URL still lands in the guided rail experience' }
}

foreach ($bs in @('bootstrap.ps1', 'bootstrap-flightcheck.ps1', 'bootstrap-lite.ps1', 'bootstrap-dev.ps1')) {
    $bsSrc = Get-Content (Join-Path $PSScriptRoot $bs) -Raw
    Test "$bs downloads the telemetry lib and sets ESS_INSTALL_TELEMETRY_LIB" {
        if ($bsSrc -notmatch 'install-telemetry\.ps1') { throw 'telemetry lib not downloaded' }
        if ($bsSrc -notmatch 'ESS_INSTALL_TELEMETRY_LIB') { throw 'env var not set' }
    }
}
foreach ($bs in @('bootstrap-mac.sh', 'bootstrap-flightcheck-mac.sh', 'bootstrap-lite-mac.sh', 'bootstrap-dev-mac.sh')) {
    $bsSrc = Get-Content (Join-Path $PSScriptRoot $bs) -Raw
    Test "$bs downloads the telemetry lib and sets ESS_INSTALL_TELEMETRY_LIB" {
        if ($bsSrc -notmatch 'install-telemetry\.sh') { throw 'telemetry lib not downloaded' }
        if ($bsSrc -notmatch 'ESS_INSTALL_TELEMETRY_LIB') { throw 'env var not set' }
    }
}

Test 'install-ess-adk.sh maps SIGINT/SIGTERM (130/143) to a cancelled outcome' {
    if ($macInstaller -notmatch 'ess_tel_complete cancelled') { throw 'cancelled outcome not emitted on interrupt' }
    if ($macInstaller -notmatch '130' -or $macInstaller -notmatch '143') { throw 'SIGINT/SIGTERM codes not handled' }
}
Test 'Install-EssAdk.ps1 records success on the normal path, not in finally' {
    # Regression: Ctrl+C bypasses catch, so success must be emitted at the end of
    # try. finally must fall back to cancelled, never force success.
    if ($src -notmatch "(?s)Done\. Workspace.*?Complete-EssInstallTelemetry -Outcome 'success'") {
        throw "success not recorded at the end of the try block"
    }
    if ($src -notmatch "(?s)finally\s*\{[^}]*Complete-EssInstallTelemetry -Outcome 'cancelled'") {
        throw "finally must record 'cancelled', not 'success'"
    }
    if ($src -match "(?s)finally\s*\{[^}]*Complete-EssInstallTelemetry -Outcome 'success'") {
        throw "finally must not force a 'success' outcome (mislabels Ctrl+C)"
    }
}
Test 'Install-EssAdk.ps1 records success for a FlightCheck-only install before its early return' {
    # Regression: the FlightCheck-only branch returns from inside the top-level
    # try before the normal-path success emit, so it must emit its own success
    # completion. Otherwise the finally net mislabels it 'cancelled' and the
    # Installer Outcomes / by-Platform tiles never receive a real completion.
    if ($src -notmatch "(?s)Python not found\..*?Complete-EssInstallTelemetry -Outcome 'success'\s*\r?\n[^}]*?return") {
        throw "FlightCheck-only branch must emit a 'success' completion before its early return"
    }
}
Test 'PS emitter uses a short send timeout and trips a circuit breaker on failure' {
    $emitterSrc = Get-Content $psEmitter -Raw
    if ($emitterSrc -notmatch 'TimeoutSec 3') { throw 'PS emitter should use a short (3s) send timeout' }
    # The catch of the transport must disable further sends so an unreachable
    # collector adds ~one timeout total, not one per step.
    if ($emitterSrc -notmatch '(?s)catch\s*\{[^}]*EssTel\.Ready\s*=\s*\$false') { throw 'PS emitter missing circuit breaker' }
}
Test 'bash emitter uses a short send timeout and trips a circuit breaker on failure' {
    $shSrc = Get-Content $shEmitter -Raw
    if ($shSrc -notmatch 'curl -fsS -m 3') { throw 'bash emitter should use a short (3s) send timeout' }
    if ($shSrc -notmatch 'ESS_TEL_READY=0') { throw 'bash emitter missing circuit breaker' }
}
Test 'Install-EssAdk.ps1 skips the Maker/Developer prompt in FlightCheck-only mode' {
    # Regression: the mode prompt only affects the VS Code launch, but VS Code
    # is skipped entirely in FlightCheckOnly. Prompting would be confusing UX
    # in the "just run FlightCheck" bootstrap flow.
    if ($src -notmatch "FlightCheckOnly\s+-and\s+\`$InstallMode\s+-eq\s+'prompt'\s*\)\s*\{\s*\`$InstallMode\s*=\s*'maker'\s*\}") {
        throw "FlightCheckOnly must coerce InstallMode from 'prompt' to 'maker' before the interactive prompt"
    }
}
Test 'install-ess-adk.sh skips the Maker/Developer prompt in FlightCheck-only mode' {
    if ($macInstaller -notmatch '(?s)"\$FLIGHTCHECK_ONLY"\s*==\s*"true"\s*&&\s*"\$INSTALL_MODE"\s*==\s*"prompt".*?INSTALL_MODE="maker"') {
        throw "FLIGHTCHECK_ONLY must coerce INSTALL_MODE from 'prompt' to 'maker' before the interactive prompt"
    }
}
Test 'bootstrap-flightcheck.ps1 derives SourceBaseUrl from -Branch (no hardcoded main)' {
    # Regression: bootstrap-flightcheck.ps1 defaulted SourceBaseUrl to a
    # main-pinned URL, so passing -Branch <feature> downloaded Install-EssAdk.ps1
    # from main and never exercised the branch under test. Match the other
    # bootstraps (bootstrap.ps1, bootstrap-lite.ps1, bootstrap-dev.ps1) which
    # derive SourceBaseUrl from $Branch by default.
    $bsPath = Join-Path $PSScriptRoot 'bootstrap-flightcheck.ps1'
    $bsSrc = Get-Content $bsPath -Raw
    if ($bsSrc -match "\[string\]\s*\`$SourceBaseUrl\s*=\s*'https://raw\.githubusercontent\.com/.+/main/setup'") {
        throw "bootstrap-flightcheck.ps1 must not hardcode SourceBaseUrl default to main/setup"
    }
    if ($bsSrc -notmatch 'if\s*\(\s*-not\s+\$SourceBaseUrl\s*\)') {
        throw "bootstrap-flightcheck.ps1 must fall back to a branch-derived SourceBaseUrl when the caller does not pass one"
    }
    if ($bsSrc -notmatch '/\$Branch/setup') {
        throw "bootstrap-flightcheck.ps1 branch-derived SourceBaseUrl fallback should interpolate `$Branch"
    }
}

# ---------------------------------------------------------------------------
# Windows delegates selection to the native DA selector. macOS retains its
# discover.py flow and must still filter machine-readable marker lines.
# ---------------------------------------------------------------------------
Write-Host "`nDA selection handoff (Windows) and JSON dump suppression (macOS):" -ForegroundColor Cyan

function Get-DaFlightCheckSection {
    $section = [regex]::Match($src, '(?s)# 6\. FlightCheck config generation.*?(?=\r?\n# VS Code can retain)')
    if (-not $section.Success) {
        throw 'Could not locate the standalone FlightCheck section'
    }
    $start = $section.Value.IndexOf('if ($FlightCheckOnly) {')
    if ($start -lt 0) { throw 'Standalone FlightCheck guard is missing' }
    return $section.Value.Substring($start)
}

Test 'Install-EssAdk.ps1 delegates native DA selection before reading the verified config' {
    $section = Get-DaFlightCheckSection
    if ($section -notmatch [regex]::Escape("'scripts\flightcheck_setup.py'")) {
        throw 'Standalone FlightCheck must use the native DA selector'
    }
    if ($section -notmatch '(?s)& \$pyCmd @pyBaseArgs \$setupPy --ring \$Ring.*?if \(\$setupExit -ne 0\).*?throw.*?Get-Content -LiteralPath \$configPath') {
        throw 'Selector failure must stop the handoff before reading configuration'
    }
}

Test 'Install-EssAdk.ps1 no longer uses legacy discovery or Dataverse export in standalone mode' {
    $section = Get-DaFlightCheckSection
    if ($section -match 'discover\.py|fetch_and_setup\.py|ENVIRONMENT_LIST_JSON|AGENT_DISCOVERY_JSON') {
        throw 'Standalone DA selection must not use the removed legacy discovery/export path'
    }
}

Test 'install-ess-adk.sh filters JSON marker lines from both env-list and agent-list echo' {
    if ($macInstaller -notmatch "ENV_OUTPUT`".*grep -Ev.*ENVIRONMENT_LIST_JSON\|AGENT_DISCOVERY_JSON\|SELECTED_ENV_JSON\|SELECTED_AGENT_JSON") {
        throw 'env-list echo in install-ess-adk.sh does not filter JSON marker lines'
    }
    if ($macInstaller -notmatch "AGENT_OUTPUT`".*grep -Ev.*ENVIRONMENT_LIST_JSON\|AGENT_DISCOVERY_JSON\|SELECTED_ENV_JSON\|SELECTED_AGENT_JSON") {
        throw 'agent-list echo in install-ess-adk.sh does not filter JSON marker lines'
    }
}

function Invoke-DaHandoffFixture(
    [int]$SelectionExit,
    [string]$SelectedRing,
    [string]$Checkpoint,
    [int]$DiagnosticExit = 7
) {
    $tempRoot = Join-Path ([IO.Path]::GetTempPath()) "ess-da-smoke-$([guid]::NewGuid().ToString('N'))"
    $scriptsDir = Join-Path $tempRoot 'scripts'
    $localDir = Join-Path $tempRoot '.local'
    $selectorPath = Join-Path $scriptsDir 'flightcheck_setup.py'
    $fixtureConfig = Join-Path $localDir 'config.json'
    $initialPath = (Get-Location).Path
    $initialExit = $global:LASTEXITCODE
    $fixture = @{
        calls = [System.Collections.Generic.List[object]]::new()
        outcome = ''
    }
    try {
        $null = New-Item -ItemType Directory -Path $scriptsDir, $localDir
        [IO.File]::WriteAllText($selectorPath, '')
        $agent = @{
            botId = '00000000-0000-0000-0000-000000002222'
            slug = 'selected-da'
            releaseLine = 'da'
        }
        $target = @{
            releaseLine = 'da'
            environmentId = '00000000-0000-0000-0000-000000001111'
            agent = $agent
            agents = @($agent)
            activeAgent = $agent.slug
            tenantId = '00000000-0000-0000-0000-000000004444'
            account = 'maker@example.test'
            ring = $SelectedRing
        }
        [IO.File]::WriteAllText($fixtureConfig, ($target | ConvertTo-Json -Depth 4))
        $before = [IO.File]::ReadAllText($fixtureConfig)
        $workspace = $tempRoot
        $FlightCheckOnly = $true
        # A distinct default catches forwarding the installer ring instead of
        # the selector's saved target in the preprod/test handoff cases.
        $Ring = 'prod'
        $ErrorActionPreference = 'Stop'
        function Write-Step { param($Message) }
        function Resolve-Python { return 'Invoke-SmokePython' }
        function Complete-EssInstallTelemetry { param($Outcome) $fixture.outcome = $Outcome }
        function Invoke-SmokePython {
            $fixture.calls.Add(@($args))
            if ($args[0] -eq $selectorPath) {
                $global:LASTEXITCODE = $SelectionExit
            } else {
                $global:LASTEXITCODE = $DiagnosticExit
            }
        }
        $failure = ''
        try {
            & ([scriptblock]::Create((Get-DaFlightCheckSection)))
        } catch {
            $failure = $_.Exception.Message
        }
        return @{
            calls = $fixture.calls
            outcome = $fixture.outcome
            failure = $failure
            exitCode = $global:LASTEXITCODE
            target = $target
            configUnchanged = ($before -ceq [IO.File]::ReadAllText($fixtureConfig))
            restoredPath = ((Get-Location).Path -eq $initialPath)
            restoredPreference = ($ErrorActionPreference -eq 'Stop')
        }
    } finally {
        Set-Location -LiteralPath $initialPath
        $global:LASTEXITCODE = $initialExit
        foreach ($path in @($fixtureConfig, $selectorPath, $localDir, $scriptsDir, $tempRoot)) {
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
        }
    }
}

foreach ($selectedRing in @('prod', 'preprod', 'test')) {
    Test "DA handoff preserves selected target, account, tenant and $selectedRing ring" {
        $actual = Invoke-DaHandoffFixture -SelectionExit 0 -SelectedRing $selectedRing
        if ($actual.failure) { throw $actual.failure }
        if ($actual.calls.Count -ne 2) { throw 'Expected one selector and one shared CLI invocation' }
        $selectorArgs = $actual.calls[0]
        if ($selectorArgs[-2] -ne '--ring' -or $selectorArgs[-1] -ne 'prod') {
            throw 'The selector must receive the requested ring'
        }
        $cliArgs = $actual.calls[1]
        if ($cliArgs -contains '--checkpoint') {
            throw 'Default standalone diagnostics must not select a checkpoint'
        }
        if ($cliArgs[0] -ne 'scripts\flightcheck\cli.py') {
            throw 'The verified target must reach the shared FlightCheck CLI'
        }
        $expected = @{
            '--scope' = 'full'
            '--invocation-source' = 'installer'
            '--select-targets' = 'never'
            '--agent-slug' = $actual.target.activeAgent
            '--preferred-username' = $actual.target.account
            '--tenant-id' = $actual.target.tenantId
            '--ring' = $selectedRing
        }
        foreach ($flag in $expected.Keys) {
            $index = [array]::IndexOf($cliArgs, $flag)
            if ($index -lt 0 -or $cliArgs[$index + 1] -cne $expected[$flag]) {
                throw "Shared CLI did not receive the verified $flag value"
            }
        }
        if (-not $actual.configUnchanged) { throw 'The handoff must not rewrite the verified target' }
        if (-not $actual.restoredPath -or -not $actual.restoredPreference) {
            throw 'DA handoff did not restore location/error handling'
        }
        if ($actual.outcome -ne 'success' -or $actual.exitCode -ne 7) {
            throw 'Installer completion must preserve the separate diagnostic exit code'
        }
    }
}

foreach ($checkpoint in @('WD-RUN-001', 'ENV-004', 'WD-FLOW-*', 'UNKNOWN-CHECKPOINT')) {
    Test "DA handoff forwards only the requested checkpoint $checkpoint" {
        $actual = Invoke-DaHandoffFixture -SelectionExit 0 -SelectedRing 'preprod' -Checkpoint $checkpoint -DiagnosticExit 2
        if ($actual.failure) { throw $actual.failure }
        if ($actual.calls.Count -ne 2) { throw 'Expected one selector and one shared CLI invocation' }
        $cliArgs = $actual.calls[1]
        $index = [array]::IndexOf($cliArgs, '--checkpoint')
        if ($index -lt 0 -or $cliArgs[$index + 1] -cne $checkpoint) {
            throw 'The requested checkpoint must reach the shared CLI unchanged'
        }
        if ($cliArgs -contains '--scope' -or $cliArgs -contains '--profile') {
            throw 'Checkpoint runs must not also request a scope or profile'
        }
        $expected = @{
            '--agent-slug' = $actual.target.activeAgent
            '--preferred-username' = $actual.target.account
            '--tenant-id' = $actual.target.tenantId
            '--ring' = 'preprod'
            '--invocation-source' = 'installer'
            '--select-targets' = 'never'
        }
        foreach ($flag in $expected.Keys) {
            $index = [array]::IndexOf($cliArgs, $flag)
            if ($index -lt 0 -or $cliArgs[$index + 1] -cne $expected[$flag]) {
                throw "Checkpoint handoff lost the verified $flag value"
            }
        }
        if (-not $actual.configUnchanged -or -not $actual.restoredPath -or -not $actual.restoredPreference) {
            throw 'Checkpoint handoff must preserve configuration and restore the caller'
        }
        if ($actual.outcome -ne 'success' -or $actual.exitCode -ne 2) {
            throw 'The shared CLI exit code must be preserved without a full-suite retry'
        }
    }
}

foreach ($selectionExit in @(1, 130)) {
    Test "DA handoff blocks diagnostics after failed/cancelled selection (exit $selectionExit)" {
        $actual = Invoke-DaHandoffFixture -SelectionExit $selectionExit -SelectedRing 'test' -Checkpoint 'WD-RUN-001'
        if ($actual.calls.Count -ne 1 -or $actual.failure -notmatch 'FlightCheck was not started') {
            throw 'Failed/cancelled selection must stop before invoking the shared CLI'
        }
        if ($actual.outcome -or -not $actual.configUnchanged) {
            throw 'Failed/cancelled selection must not report success or change the prior target'
        }
        if (-not $actual.restoredPath -or -not $actual.restoredPreference) {
            throw 'Failed/cancelled selection must restore location/error handling'
        }
    }
}

Test 'bash filter pattern behaviorally drops all four discover.py marker lines and keeps human rows' {
    # Same behavioral guard for install-ess-adk.sh: extract the exact grep -Ev
    # pattern from the source and exercise it against representative output.
    $bashPattern = '^(ENVIRONMENT_LIST_JSON|AGENT_DISCOVERY_JSON|SELECTED_ENV_JSON|SELECTED_AGENT_JSON):'
    if ($macInstaller -notmatch [regex]::Escape($bashPattern)) {
        throw "install-ess-adk.sh no longer contains the expected grep -Ev pattern; update this test if the marker list intentionally changed"
    }
    $sampleLines = @(
        'ENVIRONMENT_LIST_JSON:[{"id":"env1"}]',
        'AGENT_DISCOVERY_JSON:[{"botid":"9b28"}]',
        'SELECTED_ENV_JSON:{"id":"env1"}',
        'SELECTED_AGENT_JSON:{"botid":"9b28"}',
        'Found 4 agent(s):',
        'human row'
    )
    $kept = @($sampleLines | Where-Object { $_ -notmatch $bashPattern })
    if ($kept.Count -ne 2) {
        throw "bash-equivalent filter kept $($kept.Count) of 2 human lines: $($kept -join ' / ')"
    }
    foreach ($line in $sampleLines[0..3]) {
        if ($line -notmatch $bashPattern) {
            throw "bash-equivalent filter failed to match marker line: $line"
        }
    }
}

# ---------------------------------------------------------------------------
# Windows uses the ring saved by the native DA selector. macOS retains its
# existing config writer. Both pass the selected ring to the shared CLI.
# ---------------------------------------------------------------------------

Test 'Install-EssAdk.ps1 accepts a -Ring parameter (prod|preprod|test) defaulting to prod' {
    if ($src -notmatch "ValidateSet\('prod',\s*'preprod',\s*'test'\)\]\s*\r?\n\s*\[string\]\s*\`$Ring\s*=\s*'prod'") {
        throw "Install-EssAdk.ps1 must declare -Ring with ValidateSet('prod','preprod','test') defaulting to 'prod'"
    }
}

Test 'Install-EssAdk.ps1 uses one shared CLI handoff guarded by DA selection' {
    $section = Get-DaFlightCheckSection
    if ([regex]::Matches($section, [regex]::Escape("'scripts\flightcheck\cli.py'")).Count -ne 1) {
        throw 'Expected one shared CLI argument list, independent of Python launcher selection'
    }
    if ($section -notmatch [regex]::Escape("& `$pyCmd @pyBaseArgs @cliArgs")) {
        throw 'The resolved Python launcher must invoke the shared CLI argument list'
    }
    if ($section -notmatch [regex]::Escape("`$configState.releaseLine -ne 'da' -or -not `$configState.agent.botId -or -not `$configState.activeAgent")) {
        throw 'A selected native DA must guard the shared CLI handoff'
    }
}

Test 'native DA selector persists ring and target identity for later FlightCheck runs' {
    $selectorPath = Join-Path $PSScriptRoot '..\solutions\ess-maker-skills\scripts\flightcheck_setup.py'
    $selector = Get-Content -LiteralPath $selectorPath -Raw
    foreach ($mapping in @(
        '"ring": ring',
        '"environmentId": environment_id',
        '"tenantId": tenant_id',
        '"account": account',
        '"botId": agent_id',
        '"activeAgent": slug'
    )) {
        if ($selector -notmatch [regex]::Escape($mapping)) {
            throw "The DA selector must persist the verified $mapping"
        }
    }
    if ($selector -notmatch [regex]::Escape('_write_json(config_path, config)')) {
        throw 'The DA selector must save the verified config atomically'
    }
}

Test 'Install-EssAdk.ps1 lowercases $Ring before forwarding (ValidateSet is case-insensitive; cli.py argparse choices are not)' {
    if ($src -notmatch '\$Ring\s*=\s*\$Ring\.ToLowerInvariant\(\)') {
        throw "Install-EssAdk.ps1 must normalize `$Ring to lowercase before forwarding, otherwise `-Ring Prod` binds to the PS ValidateSet but is rejected by cli.py's case-sensitive argparse choices"
    }
}

Test 'bootstrap-flightcheck-mac.sh validates --ring at bootstrap (fail fast, mirrors Windows ValidateSet behavior)' {
    $macBootstrap = Get-Content (Join-Path $PSScriptRoot 'bootstrap-flightcheck-mac.sh') -Raw
    if ($macBootstrap -notmatch '(?s)case\s+"\$RING_ARG"\s+in[^)]*prod\|preprod\|test[^\n]*\n\s*\*\)') {
        throw "bootstrap-flightcheck-mac.sh must validate --ring against prod|preprod|test at bootstrap time (matches Windows -Ring ValidateSet fail-fast behavior)"
    }
}


Test 'install-ess-adk.sh accepts a RING env var (prod|preprod|test) defaulting to prod' {
    if ($macInstaller -notmatch 'RING="\$\{RING:-prod\}"') {
        throw "install-ess-adk.sh must default RING to prod via `${RING:-prod}"
    }
    if ($macInstaller -notmatch '(?s)case\s+"\$RING"\s+in[^)]*prod\|preprod\|test') {
        throw "install-ess-adk.sh must validate RING against prod|preprod|test"
    }
}

Test 'install-ess-adk.sh only validates RING in FlightCheck-only mode (does not regress regular installs)' {
    if ($macInstaller -notmatch '(?s)if\s*\[\[\s*"\$FLIGHTCHECK_ONLY"\s*==\s*"true"\s*\]\]\s*;\s*then\s*case\s+"\$RING"\s+in.*?esac\s*\nfi') {
        throw "install-ess-adk.sh must gate the RING validation case on FLIGHTCHECK_ONLY == true so that stray RING env vars do not break regular installs"
    }
}

Test 'install-ess-adk.sh forwards $RING on the FC-only FlightCheck invocation' {
    if ($macInstaller -notmatch 'scripts/flightcheck/cli\.py[^\r\n]*--ring\s+"\$RING"') {
        throw '"scripts/flightcheck/cli.py" call in install-ess-adk.sh must forward $RING, not a hardcoded ring literal'
    }
}

Test 'install-ess-adk.sh persists $RING in the FC-only config' {
    if ($macInstaller -notmatch "'ring':\s*sys\.argv\[6\]") {
        throw "install-ess-adk.sh must persist the selected ring in .local/config.json for later FlightCheck runs"
    }
    if ($macInstaller -notmatch '"\$IS_MANAGED"\s+"\$RING"\s+"\$CONFIG_PATH"') {
        throw "install-ess-adk.sh must pass RING to the config writer"
    }
    if ($macInstaller -notmatch "config\['ring'\]\s*=\s*ring") {
        throw "install-ess-adk.sh must migrate retained FlightCheck-only configs with the effective ring"
    }
}

Test 'bootstrap-flightcheck.ps1 accepts -Ring and forwards it to Install-EssAdk.ps1' {
    $bsPath = Join-Path $PSScriptRoot 'bootstrap-flightcheck.ps1'
    $bsSrc = Get-Content $bsPath -Raw
    if ($bsSrc -notmatch "ValidateSet\('prod',\s*'preprod',\s*'test'\)\]\s*\r?\n\s*\[string\]\s*\`$Ring\s*=\s*'prod'") {
        throw "bootstrap-flightcheck.ps1 must declare -Ring with ValidateSet('prod','preprod','test') defaulting to 'prod'"
    }
    if ($bsSrc -notmatch 'Ring\s*=\s*\$Ring') {
        throw "bootstrap-flightcheck.ps1 must forward -Ring in the installer args hashtable"
    }
}

foreach ($checkpoint in @($null, 'WD-RUN-001')) {
    Test "bootstrap-flightcheck.ps1 binds and forwards optional checkpoint '$checkpoint'" {
        $path = Join-Path $PSScriptRoot 'bootstrap-flightcheck.ps1'
        $tokens = $null; $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
        if ($errors.Count -gt 0) { throw "Bootstrap parse error: $($errors[0].Message)" }
        $source = Get-Content -LiteralPath $path -Raw
        $start = $source.IndexOf('$installerArgs =')
        if ($start -lt 0) { throw 'Bootstrap installer handoff is missing' }
        $handoff = [scriptblock]::Create($ast.ParamBlock.Extent.Text + "`n" + $source.Substring($start))
        $fixture = @{ bound = $null }
        $scriptBlock = {
            param($Branch, [switch]$FlightCheckOnly, $Ring, $InstallRoot, $Checkpoint)
            $fixture.bound = $PSBoundParameters
        }
        $arguments = @{ Branch = 'test-branch'; Ring = 'preprod'; InstallRoot = 'C:\fixture with spaces' }
        if ($null -ne $checkpoint) { $arguments.Checkpoint = $checkpoint }
        & $handoff @arguments
        if ($fixture.bound.Branch -cne $arguments.Branch -or
            $fixture.bound.Ring -cne $arguments.Ring -or
            $fixture.bound.InstallRoot -cne $arguments.InstallRoot -or
            -not $fixture.bound.FlightCheckOnly) {
            throw 'Bootstrap lost its existing installer arguments'
        }
        if ($null -eq $checkpoint) {
            if ($fixture.bound.ContainsKey('Checkpoint')) {
                throw 'Default bootstrap must not bind an empty checkpoint'
            }
        } elseif ($fixture.bound.Checkpoint -cne $checkpoint) {
            throw 'Bootstrap did not forward the requested checkpoint'
        }
    }
}

Test 'Install-EssAdk.ps1 rejects Checkpoint without FlightCheckOnly before installing tools' {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($installerPath, [ref]$tokens, [ref]$errors)
    $end = $src.IndexOf('# Back-compat: -SkipMakerProfile')
    if ($end -lt 0) { throw 'Installer initialization boundary is missing' }
    $guard = $src.Substring($ast.ParamBlock.Extent.EndOffset, $end - $ast.ParamBlock.Extent.EndOffset)
    $entry = [scriptblock]::Create($ast.ParamBlock.Extent.Text + $guard)
    $failure = ''
    try { & $entry -InstallRoot ([IO.Path]::GetTempPath()) -Checkpoint 'WD-RUN-001' } catch { $failure = $_.Exception.Message }
    if ($failure -notmatch '\-Checkpoint requires \-FlightCheckOnly') {
        throw 'A checkpoint outside standalone mode must fail before installation'
    }
    & $entry -InstallRoot ([IO.Path]::GetTempPath()) -FlightCheckOnly -Checkpoint 'WD-RUN-001'
}

Test 'bootstrap-flightcheck-mac.sh accepts --ring and exports RING for install-ess-adk.sh' {
    $bsMacPath = Join-Path $PSScriptRoot 'bootstrap-flightcheck-mac.sh'
    $bsMacSrc = Get-Content $bsMacPath -Raw
    if ($bsMacSrc -notmatch '--ring\)\s+RING_ARG="\$2"') {
        throw "bootstrap-flightcheck-mac.sh must accept --ring <value>"
    }
    if ($bsMacSrc -notmatch 'export\s+RING="\$RING_ARG"') {
        throw "bootstrap-flightcheck-mac.sh must export RING so install-ess-adk.sh sees it"
    }
}

Test 'optional plugin tools install with winget and never stop setup' {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($installerPath, [ref]$tokens, [ref]$errors)
    $defs = @($ast.FindAll({ param($node)
        $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -in @('Install-OptionalWingetTool', 'Invoke-Native')
    }, $true))
    if ($defs.Count -ne 2) { throw 'Install-OptionalWingetTool or Invoke-Native is missing' }
    foreach ($def in $defs) { . ([scriptblock]::Create($def.Extent.Text)) }
    function Write-Ok { param($m) $state.log += "ok $m" }
    function Write-Warn2 { param($m) $state.log += "warn $m" }
    function Start-Spinner { param($m) }
    function Stop-Spinner { }
    function Get-Command {
        [CmdletBinding()] param([string]$Name)
        if ($state.installed -contains $Name) { [pscustomobject]@{ Source = "/fake/$Name" } }
    }
    function winget {
        $state.calls += ,($args -join ' ')
        if ($state.exitCode -eq 0) { $state.installed += 'devtunnel' }
        $global:LASTEXITCODE = $state.exitCode
    }
    $tool = @{ Id = 'Microsoft.devtunnel'; Name = 'Dev Tunnels CLI'; Command = 'devtunnel'; NeededBy = 'Remote mode needs it.' }
    $manual = 'warn Remote mode needs it. Install it later with: winget install --id Microsoft.devtunnel --exact'
    $savedPath = $env:Path
    try {
        $state = @{ installed = @('devtunnel'); exitCode = 0; calls = @(); log = @() }
        $present = Install-OptionalWingetTool @tool -WingetAvailable $true
        if (-not $present -or $state.calls.Count -ne 0 -or $state.log -notcontains 'ok Dev Tunnels CLI (already installed)') {
            throw 'An installed tool must be reported without calling winget'
        }

        $state = @{ installed = @(); exitCode = 0; calls = @(); log = @() }
        $installed = Install-OptionalWingetTool @tool -WingetAvailable $true
        if (-not $installed -or $state.log -notcontains 'ok Dev Tunnels CLI') { throw 'A successful install must be reported' }
        foreach ($flag in @('install --id Microsoft.devtunnel', '--exact', '--silent', '--accept-package-agreements', '--disable-interactivity')) {
            if ($state.calls[0] -notlike "*$flag*") { throw "winget must be called with $flag (got: $($state.calls[0]))" }
        }

        $state = @{ installed = @(); exitCode = 1; calls = @(); log = @() }
        $failed = Install-OptionalWingetTool @tool -WingetAvailable $true
        if ($failed -or $state.log -notcontains 'warn Dev Tunnels CLI was not installed. ESS ADK setup will continue.' -or
            $state.log -notcontains $manual) {
            throw "A failed install must warn with the manual command and continue (got: $($state.log -join ' | '))"
        }

        $state = @{ installed = @(); exitCode = 0; calls = @(); log = @() }
        $noWinget = Install-OptionalWingetTool @tool -WingetAvailable $false
        if ($noWinget -or $state.calls.Count -ne 0 -or $state.log -notcontains $manual) {
            throw 'Without winget, setup must warn with the manual command and continue'
        }
    } finally {
        $env:Path = $savedPath
    }
}

Test 'full installs provision uv and the Dev Tunnels CLI optionally; FlightCheck-only and DSC do not' {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($installerPath, [ref]$tokens, [ref]$errors)
    foreach ($id in @('astral-sh.uv', 'Microsoft.devtunnel')) {
        $calls = @($ast.FindAll({ param($node)
            $node -is [System.Management.Automation.Language.CommandAst] -and
            $node.GetCommandName() -eq 'Install-OptionalWingetTool' -and
            $node.Extent.Text -match "-Id '$([regex]::Escape($id))'"
        }, $true))
        if ($calls.Count -ne 1) { throw "Setup must provision $id through Install-OptionalWingetTool exactly once" }
        $guarded = $false
        for ($node = $calls[0].Parent; $node; $node = $node.Parent) {
            if ($node -is [System.Management.Automation.Language.IfStatementAst] -and
                $node.Clauses[0].Item1.Extent.Text -eq '-not $FlightCheckOnly' -and
                $node.Clauses[0].Item2.Extent.StartOffset -le $calls[0].Extent.StartOffset -and
                $calls[0].Extent.EndOffset -le $node.Clauses[0].Item2.Extent.EndOffset) {
                $guarded = $true; break
            }
        }
        if (-not $guarded) { throw "$id must be provisioned only in full installs (inside if (-not `$FlightCheckOnly))" }
    }
    $dsc = Get-Content (Join-Path $PSScriptRoot 'ess-adk-setup.winget.yaml') -Raw
    if ($dsc -match 'Microsoft\.devtunnel') { throw 'The Dev Tunnels CLI must stay out of the fatal DSC manifest' }

    $macSrc = Get-Content (Join-Path $PSScriptRoot 'install-ess-adk.sh') -Raw
    $macEnd = $macSrc.IndexOf('ok "Toolchain installed / verified"')
    $macFullOnly = $macSrc.LastIndexOf('if [[ "$FLIGHTCHECK_ONLY" != "true" ]]; then', $macEnd)
    $macFi = $macSrc.LastIndexOf("`nfi", $macEnd)
    if ($macFullOnly -lt 0 -or $macFi -lt $macFullOnly) { throw 'install-ess-adk.sh full-install toolchain block is missing' }
    $macBlock = $macSrc.Substring($macFullOnly, $macFi - $macFullOnly)
    if ($macBlock -notmatch 'elif brew install --cask devtunnel && command -v devtunnel') {
        throw 'install-ess-adk.sh must install the Dev Tunnels cask in the full install'
    }
    if ($macBlock -notmatch 'warn "Install it later with: brew install --cask devtunnel"') {
        throw 'install-ess-adk.sh must warn and continue when the Dev Tunnels cask is not installed'
    }
}

# Summary
Write-Host "`n$($passed + $failed) tests, $passed passed, $failed failed" -ForegroundColor $(if ($failed -gt 0) { 'Red' } else { 'Green' })
exit $(if ($failed -gt 0) { 1 } else { 0 })
