# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

from pathlib import Path
import os
import re
import shlex
import shutil
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
WINDOWS_INSTALLER = REPO_ROOT / "setup" / "Install-EssAdk.ps1"
MACOS_INSTALLER = REPO_ROOT / "setup" / "install-ess-adk.sh"


def test_windows_installer_supports_rerunning_a_pinned_tag() -> None:
    installer = WINDOWS_INSTALLER.read_text(encoding="utf-8")

    assert "git fetch --quiet --no-tags --no-recurse-submodules origin $refspec" in installer
    assert "if ($AllowCustomRef)" in installer
    assert 'git checkout --quiet --detach "refs/tags/$Branch"' in installer
    assert '"refs/remotes/origin/$Branch"' in installer
    assert '"refs/tags/$Branch"' in installer
    assert "Checked out pinned tag $Branch" in installer
    assert (
        "git branch --show-current } | Select-Object -First 1).Trim()"
        not in installer
    )


def test_windows_standalone_stops_when_requested_code_cannot_be_refreshed() -> None:
    installer = WINDOWS_INSTALLER.read_text(encoding="utf-8")
    clone = installer.split("# 5. Clone repo", 1)[1].split("# 5b.", 1)[0]
    for action in ("fetch", "check out", "update"):
        assert f"Could not {action}" in clone
    assert "stale code was not started" in clone
    assert "Continuing with local copy" not in clone


def test_macos_installer_supports_rerunning_a_pinned_tag() -> None:
    installer = MACOS_INSTALLER.read_text(encoding="utf-8")

    assert 'fetch --quiet --no-tags --no-recurse-submodules origin "$REFSPEC"' in installer
    assert '"refs/remotes/origin/$BRANCH"' in installer
    assert '"refs/tags/$BRANCH"' in installer
    assert 'ok "Checked out pinned tag $BRANCH"' in installer
    assert 'git -C "$REPO_PATH" pull --quiet origin "$BRANCH"' not in installer


def test_windows_installer_skips_existing_vscode_and_extensions() -> None:
    installer = WINDOWS_INSTALLER.read_text(encoding="utf-8")

    assert "function Resolve-CodeCommand" in installer
    assert "$env:LOCALAPPDATA\\Programs\\Microsoft VS Code\\bin\\code.cmd" in installer
    assert "$env:ProgramFiles\\Microsoft VS Code\\bin\\code.cmd" in installer
    assert "} elseif ($pkg.Cmd -eq 'code') {" in installer
    assert "$extensionListOutput = Invoke-Native { & $codeBin --list-extensions }" in installer
    assert "$installedExtensions -contains $ext.ToLowerInvariant()" in installer


def test_installers_skip_matching_maker_profile_version() -> None:
    windows = WINDOWS_INSTALLER.read_text(encoding="utf-8")
    macos = MACOS_INSTALLER.read_text(encoding="utf-8")

    assert "& $codeBin --list-extensions --show-versions" in windows
    assert (
        '$installedVersionedExtensions -contains '
        '"microsoft-ess.ess-maker-profile@$makerVersion"'
    ) in windows
    assert "if ($makerProfileCurrent)" in windows

    assert 'INSTALLED_EXTENSIONS_WITH_VERSIONS=$("$CODE_CMD" --list-extensions --show-versions' in macos
    assert (
        'grep -Fqix "microsoft-ess.ess-maker-profile@$MAKER_VERSION"'
        in macos
    )


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=check, capture_output=True, text=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "GIT_TERMINAL_PROMPT": "0",
        },
    )


def _shell(platform: str) -> str:
    if platform == "windows":
        binary = shutil.which("pwsh") or shutil.which("powershell")
    elif os.name == "nt":
        binary = str(Path(shutil.which("git")).resolve().parents[1] / "bin" / "bash.exe")
        if not Path(binary).exists():
            binary = None
    else:
        binary = shutil.which("bash")
    if not binary:
        pytest.skip(f"{platform} shell not installed")
    return binary


def _install(platform: str, root: Path, remote: Path, branch: str, custom: bool = False):
    source = (WINDOWS_INSTALLER if platform == "windows" else MACOS_INSTALLER).read_text(encoding="utf-8")
    release = re.search(r"""(?:\$ReleaseBranch = '|RELEASE_BRANCH=")([^'"]+)""", source)[1]
    if platform == "windows":
        block = source.split("# 5. Clone repo", 1)[1].split("# 5b.", 1)[0]
        native = re.search(r"function Invoke-Native \{[\s\S]*?\n\}", source)[0]
        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"
        script = (
            "$ErrorActionPreference = 'Stop'\n"
            "function Write-Step {} ; function Write-Ok {} ; function Write-Warn2 {} ; "
            "function Write-Err2 {} ; function Start-Spinner {} ; function Stop-Spinner {}\n"
            f"{native}\n$InstallRoot = {quote(root)}\n$RepoUrl = {quote(remote)}\n"
            f"$Branch = {quote(branch)}\n$ReleaseBranch = {quote(release)}\n"
            f"$AllowCustomRef = ${str(custom).lower()}\n$SkipClone = $false\n{block}"
        )
        command = [_shell(platform), "-NoProfile", "-NonInteractive", "-Command", script]
    else:
        block = source.split('# 4. Clone repository', 1)[1].split("# 5. Pip dependencies", 1)[0]
        script = (
            "set -euo pipefail\nstep() { :; }; ok() { :; }; warn() { :; }; err() { echo \"$*\" >&2; }\n"
            f"INSTALL_ROOT={shlex.quote(root.as_posix())}\nREPO_URL={shlex.quote(remote.as_posix())}\n"
            f"REPO_NAME={shlex.quote(remote.name)}\nBRANCH={shlex.quote(branch)}\n"
            f"RELEASE_BRANCH={shlex.quote(release)}\nALLOW_CUSTOM_REF={str(custom).lower()}\n{block}"
        )
        command = [_shell(platform), "-c", script]
    return subprocess.run(command, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("platform", ["windows", "macos"])
def test_install_and_refresh_only_release_refs(tmp_path, platform):
    release = re.search(r"\$ReleaseBranch = '([^']+)'", WINDOWS_INSTALLER.read_text(encoding="utf-8"))[1]
    remote = tmp_path / "remote"
    remote.mkdir()
    _git(remote, "init", "-b", release)
    (remote / "tracked.txt").write_text("initial\n")
    _git(remote, "add", ".")
    _git(remote, "commit", "-m", "initial")
    _git(remote, "branch", "unrelated/feature")
    _git(remote, "tag", "test-tag")
    root = tmp_path / "install"
    result = _install(platform, root, remote, release)
    assert result.returncode == 0, result.stdout + result.stderr
    clone = root / remote.name
    assert _git(clone, "config", "--get", "remote.origin.fetch").stdout.strip() == f"+refs/heads/{release}:refs/remotes/origin/{release}"
    assert not _git(clone, "tag", "--list").stdout.strip()
    # Existing broad-fetch configurations must not be rewritten or exercised.
    _git(clone, "remote", "set-branches", "origin", "*")
    (remote / "tracked.txt").write_text("release update\n")
    _git(remote, "commit", "-am", "release update")
    result = _install(platform, root, remote, release)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(clone, "rev-parse", "HEAD").stdout == _git(remote, "rev-parse", "HEAD").stdout
    assert _git(clone, "show-ref", "--verify", "refs/remotes/origin/unrelated/feature", check=False).returncode != 0
    assert not _git(clone, "tag", "--list").stdout.strip()
    _git(clone, "checkout", "-b", "local-feature")
    before = _git(clone, "rev-parse", "HEAD").stdout
    result = _install(platform, root, remote, release)
    assert result.returncode != 0
    assert _git(clone, "branch", "--show-current").stdout.strip() == "local-feature"
    assert _git(clone, "rev-parse", "HEAD").stdout == before
    # Explicit maintainer opt-in still fetches a tag or another branch from a single-branch clone.
    for ref in ("test-tag", "unrelated/feature", release):
        result = _install(platform, root, remote, ref, custom=True)
        assert result.returncode == 0, result.stdout + result.stderr
    (clone / "tracked.txt").write_text("local work\n")
    (remote / "tracked.txt").write_text("another update\n")
    _git(remote, "commit", "-am", "another update")
    result = _install(platform, root, remote, release)
    assert result.returncode != 0
    assert (clone / "tracked.txt").read_text() == "local work\n"
    _git(clone, "commit", "-am", "local work")
    local_commit = _git(clone, "rev-parse", "HEAD").stdout
    result = _install(platform, root, remote, release)
    assert result.returncode != 0
    assert _git(clone, "rev-parse", "HEAD").stdout == local_commit
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "missing-remote"))
    result = _install(platform, root, remote, release)
    assert result.returncode != 0
    assert _git(clone, "rev-parse", "HEAD").stdout == local_commit


@pytest.mark.parametrize("bootstrap", sorted((REPO_ROOT / "setup").glob("bootstrap*.ps1")))
def test_bootstraps_reject_custom_refs_before_downloading(bootstrap):
    quoted_bootstrap = str(bootstrap).replace("'", "''")
    # Bypass PowerShell's terminal-width-dependent error rendering.
    script = (
        f"try {{ & '{quoted_bootstrap}' -Branch test-feature }} "
        "catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
    )
    result = subprocess.run(
        [_shell("windows"), "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "requires -AllowCustomRef" in result.stderr


@pytest.mark.parametrize("bootstrap", sorted((REPO_ROOT / "setup").glob("bootstrap*.sh")))
def test_macos_bootstraps_reject_custom_refs_before_downloading(bootstrap):
    source = bootstrap.read_text(encoding="utf-8").split('TEMP_DIR="', 1)[0]
    env = {**os.environ, "ESS_ADK_ALLOW_CUSTOM_REF": "false"}
    result = subprocess.run(
        [_shell("macos"), "-c", source, "--", "--branch", "test-feature"],
        capture_output=True, text=True, timeout=30, env=env,
    )
    assert result.returncode != 0
    assert "requires --allow-custom-ref" in result.stderr


@pytest.mark.parametrize("bootstrap", sorted((REPO_ROOT / "setup").glob("bootstrap*")))
def test_bootstrap_release_routing_and_explicit_testing_override(bootstrap):
    source = bootstrap.read_text(encoding="utf-8")
    release = re.search(r"\$ReleaseBranch = '([^']+)'", WINDOWS_INSTALLER.read_text(encoding="utf-8"))[1]
    for custom in (False, True):
        expected = "test-feature" if custom else release
        if bootstrap.suffix == ".ps1":
            prefix = source.split("$tempDir =", 1)[0]
            args = "-AllowCustomRef -Branch test-feature" if custom else ""
            script = f'& {{ {prefix}\nWrite-Output "$Branch|$SourceBaseUrl" }} {args}'
            command = [_shell("windows"), "-NoProfile", "-NonInteractive", "-Command", script]
            assert "if ($AllowCustomRef) { $installerArgs.AllowCustomRef = $true }" in source
        else:
            prefix = source.split('TEMP_DIR="', 1)[0]
            script = prefix + '\nprintf "%s|%s" "$BRANCH" "$SOURCE_BASE_URL"'
            command = [_shell("macos"), "-c", script, "--"]
            if custom:
                command.extend(["--allow-custom-ref", "--branch", "test-feature"])
            assert 'export ESS_ADK_ALLOW_CUSTOM_REF="$ALLOW_CUSTOM_REF"' in source
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=30,
            env={**os.environ, "ESS_ADK_ALLOW_CUSTOM_REF": "false", "ESS_ADK_SOURCE_URL": ""},
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.strip() == f"{expected}|https://raw.githubusercontent.com/microsoft/Employee-Self-Service-Agent-Developer-Kit/{expected}/setup"
    extension = REPO_ROOT / "tools" / "ess-maker-profile" / "extension" / "extension.js"
    assert f"const UPDATE_BRANCH = '{release}';" in extension.read_text(encoding="utf-8")
