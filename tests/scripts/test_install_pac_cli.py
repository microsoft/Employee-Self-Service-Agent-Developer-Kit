# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""PAC provisioning tests: no network, machine installs, or profile changes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

import install_pac_cli as installer


REPO_ROOT = Path(__file__).resolve().parents[2]
HELP = (
    "Version: 2.14.1\n"
    "--environment --application-name --cloud --deviceCode --index --json"
)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "existing-tools"))
    for name in ("DOTNET_ROOT", "DOTNET_ROOT_ARM64", "DOTNET_ROOT_X64", "DOTNET_CLI_HOME"):
        monkeypatch.delenv(name, raising=False)
    calls = []
    saved = []

    def run(command, **kwargs):
        calls.append((list(map(str, command)), kwargs))
        for argument in map(str, command):
            if argument.startswith("/out:"):
                Path(argument[5:]).touch()
        return subprocess.CompletedProcess(command, 0, stdout=HELP, stderr="")

    monkeypatch.setattr(installer.subprocess, "run", run)
    monkeypatch.setattr(
        installer, "_persist_environment",
        lambda paths, variables: saved.append((list(paths), dict(variables))),
    )
    return SimpleNamespace(home=tmp_path, calls=calls, saved=saved, run=run)


def _missing():
    raise installer.PacCliError("PAC CLI is not installed.")


def test_compatible_existing_pac_only_probes_help(machine, monkeypatch):
    pac = machine.home / "managed" / "pac"
    monkeypatch.setattr(installer, "resolve_pac_executable", lambda: pac)
    monkeypatch.setattr(installer, "_ensure_sdk", lambda *_: pytest.fail("Must reuse PAC"))

    result = installer.ensure_pac()

    assert result["pac"] == str(pac)
    assert result["version"] == "2.14.1"
    assert result["environment"] == {}
    assert machine.saved == []
    assert all(call[-1] == "help" for call, _ in machine.calls)
    assert any(call[1:3] == ["application", "install"] for call, _ in machine.calls)
    assert any(call[1:3] == ["connectivity", "list-connections"] for call, _ in machine.calls)


@pytest.mark.parametrize("failure", ["missing-option", "nonzero", "timeout", "runtime"])
def test_incompatible_existing_pac_is_preserved(machine, monkeypatch, failure):
    pac = machine.home / "managed" / "pac"
    monkeypatch.setattr(installer, "resolve_pac_executable", lambda: pac)
    monkeypatch.setattr(installer, "_ensure_sdk", lambda *_: pytest.fail("Must not replace PAC"))

    def run(command, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 60)
        if failure == "runtime":
            raise OSError("Execution runtime unavailable")
        return subprocess.CompletedProcess(
            command, 1 if failure == "nonzero" else 0,
            stdout="Version: 99.0\n--environment", stderr="",
        )

    monkeypatch.setattr(installer.subprocess, "run", run)
    with pytest.raises(installer.PacInstallError, match="This copy was not replaced") as exc:
        installer.ensure_pac()
    assert str(pac) in str(exc.value)
    assert machine.saved == []


def test_stale_managed_copy_is_checked_not_newer_path_copy(machine, monkeypatch):
    managed = machine.home / "InternalTools" / "pac" / "pac.exe"
    managed.parent.mkdir(parents=True)
    managed.touch()
    monkeypatch.setenv("LOCALAPPDATA", str(machine.home))
    monkeypatch.setattr(installer.shutil, "which", lambda _: "newer-pac-on-PATH")
    probed = []

    def incompatible(pac, _cwd):
        probed.append(pac)
        raise installer.PacInstallError(f"Repair {pac}")

    monkeypatch.setattr(installer, "_verify_pac", incompatible)
    with pytest.raises(installer.PacInstallError, match="InternalTools"):
        installer.ensure_pac()
    assert probed == [managed]
    assert not machine.calls
    assert not machine.saved


def test_missing_pac_installs_private_tool_and_verifies_selected_copy(machine, monkeypatch):
    directory = installer.adk_pac_directory()
    pac = directory / ("pac.exe" if sys.platform == "win32" else "pac")
    resolutions = iter([None, None, pac])

    def resolve():
        return next(resolutions) or _missing()

    monkeypatch.setattr(installer, "resolve_pac_executable", resolve)
    dotnet = machine.home / ".dotnet" / "dotnet"
    monkeypatch.setattr(
        installer, "_ensure_sdk", lambda *_: (
            dotnet, {
                "DOTNET_ROOT": str(dotnet.parent), "DOTNET_ROOT_ARM64": str(dotnet.parent),
            },
        ),
    )

    result = installer.ensure_pac()

    assert machine.calls[0][0] == [
        str(dotnet), "tool", "install", "--tool-path", str(directory / "tool"),
        "Microsoft.PowerApps.CLI.Tool",
    ]
    assert machine.calls[0][1]["env"]["DOTNET_ROOT"] == str(dotnet.parent)
    probes = [call for call, _ in machine.calls[1:] if not any(
        argument.startswith("/out:") for argument in call
    )]
    assert probes and all(call[-1] == "help" for call in probes)
    assert str(pac.parent) in result["environment"]["PATH"].split(os.pathsep)
    assert str(dotnet.parent) not in result["environment"]["PATH"].split(os.pathsep)
    assert machine.saved == [([pac.parent], {})]
    assert set(result["environment"]) == {"PATH"}


def test_global_tool_outside_path_is_reused_and_made_persistent(machine, monkeypatch):
    pac = machine.home / ".dotnet" / "tools" / "pac"
    resolutions = iter([None, pac])
    monkeypatch.setattr(
        installer, "resolve_pac_executable", lambda: next(resolutions) or _missing(),
    )
    result = installer.ensure_pac()
    assert machine.saved == [([pac.parent], {})]
    assert str(pac.parent) in result["environment"]["PATH"].split(os.pathsep)
    assert all(call[-1] == "help" for call, _ in machine.calls)


def test_retry_creates_missing_launcher_without_reinstalling_private_tool(machine, monkeypatch):
    directory = installer.adk_pac_directory()
    name = "pac.exe" if sys.platform == "win32" else "pac"
    tool = directory / "tool" / name
    tool.parent.mkdir(parents=True)
    tool.touch()
    resolutions = iter([None, None, directory / name])
    monkeypatch.setattr(
        installer, "resolve_pac_executable", lambda: next(resolutions) or _missing(),
    )
    monkeypatch.setattr(installer, "_ensure_sdk", lambda *_: (
        machine.home / "dotnet",
        {"DOTNET_ROOT": str(machine.home), "DOTNET_ROOT_X64": str(machine.home)},
    ))
    installer.ensure_pac()
    assert not any(command[1:3] == ["tool", "install"] for command, _ in machine.calls)
    assert machine.saved == [([directory], {})]


@pytest.mark.skipif(sys.platform == "win32", reason="Native POSIX launcher execution")
@pytest.mark.parametrize("system", ["darwin", "linux"])
def test_posix_launcher_scopes_runtime_and_preserves_arguments(tmp_path, monkeypatch, system):
    directory = tmp_path / "PAC with spaces"
    tool = directory / "tool" / "pac"
    tool.parent.mkdir(parents=True)
    tool.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$DOTNET_ROOT" "$DOTNET_ROOT_X64" "$@"\nexit 23\n',
        encoding="utf-8",
    )
    tool.chmod(0o755)
    monkeypatch.setattr(installer.sys, "platform", system)
    monkeypatch.setenv("DOTNET_ROOT", "original-runtime")
    variables = {"DOTNET_ROOT": "/private runtime's root", "DOTNET_ROOT_X64": "/private runtime"}
    launcher = installer._create_pac_launcher(directory, variables, tmp_path)
    arguments = ["value with spaces", "literal&value", 'embedded"quote', ""]
    completed = subprocess.run(
        [str(launcher), *arguments], capture_output=True, text=True, timeout=30,
    )
    assert completed.returncode == 23
    assert completed.stdout.splitlines() == [*variables.values(), *arguments]
    assert os.environ["DOTNET_ROOT"] == "original-runtime"


def test_check_only_never_installs_or_persists(machine, monkeypatch):
    monkeypatch.setattr(installer, "resolve_pac_executable", _missing)
    monkeypatch.setattr(installer, "_ensure_sdk", lambda *_: pytest.fail("Read-only check"))
    with pytest.raises(installer.PacInstallError, match="not installed"):
        installer.ensure_pac(check_only=True)
    assert machine.calls == []
    assert machine.saved == []


@pytest.mark.parametrize("failure", ["install", "postcheck", "persist"])
def test_installation_failures_never_report_ready(machine, monkeypatch, capsys, failure):
    pac = machine.home / ".dotnet" / "tools" / "pac"
    resolutions = iter([None, None, pac])
    monkeypatch.setattr(
        installer, "resolve_pac_executable", lambda: next(resolutions) or _missing(),
    )
    monkeypatch.setattr(
        installer, "_ensure_sdk", lambda *_: (
            machine.home / "dotnet",
            {"DOTNET_ROOT": str(machine.home), "DOTNET_ROOT_X64": str(machine.home)},
        ),
    )
    if failure == "persist":
        def persist(*_):
            raise PermissionError("Enterprise policy denies environment writes")
        monkeypatch.setattr(installer, "_persist_environment", persist)
    else:
        def run(command, **kwargs):
            if any(str(argument).startswith("/out:") for argument in command):
                return machine.run(command, **kwargs)
            code = 1 if failure == "install" or command[-1] == "help" else 0
            return subprocess.CompletedProcess(command, code, stdout="", stderr="")
        monkeypatch.setattr(installer.subprocess, "run", run)
    output = machine.home / "launch.json"

    assert installer.main(["--environment-file", str(output)]) == 1
    captured = capsys.readouterr()
    assert "PAC ready." not in captured.out
    assert "Workday readiness has not been established" in captured.err
    assert "--check-only" in captured.err
    assert not output.exists()


@pytest.mark.parametrize("sdks,runtime,expected", [
    ("", "Microsoft.NETCore.App 10.0.1 [runtime]", False),
    ("10.0.100 [sdk]", "", False),
    ("9.0.100 [sdk]", "Microsoft.NETCore.App 10.0.1 [runtime]", False),
    ("11.0.100 [sdk]", "Microsoft.NETCore.App 10.0.1 [runtime]", True),
])
def test_global_tool_route_requires_sdk_and_execution_runtime(
    machine, monkeypatch, sdks, runtime, expected,
):
    output = {"--info": "Architecture: arm64", "--list-sdks": sdks, "--list-runtimes": runtime}
    monkeypatch.setattr(installer, "_run", lambda command, **_: output[command[-1]])
    assert installer._sdk_ready(Path("dotnet"), machine.home, "arm64") is expected
    assert installer._sdk_ready(Path("dotnet"), machine.home, "x64") is False


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_missing_sdk_uses_user_local_native_install(machine, monkeypatch, system):
    monkeypatch.setattr(installer.sys, "platform", system)
    monkeypatch.setattr(installer.platform, "machine", lambda: "ARM64")
    monkeypatch.setattr(installer.shutil, "which", lambda name: name if name == "powershell" else None)
    ready = iter([False, True])
    monkeypatch.setattr(installer, "_sdk_ready", lambda *_: next(ready))
    executable = "dotnet.exe" if system == "win32" else "dotnet"
    dotnet = machine.home / ".dotnet" / executable
    dotnet.parent.mkdir()
    dotnet.touch()
    downloads = []

    def download(url, **_):
        from io import BytesIO
        downloads.append(url)
        return BytesIO(b"# verified Microsoft install-script stand-in")

    monkeypatch.setattr(installer.urllib.request, "urlopen", download)
    selected, variables = installer._ensure_sdk(machine.home)
    assert selected == dotnet
    assert variables["DOTNET_ROOT_ARM64"] == str(dotnet.parent)
    assert downloads == [
        "https://dot.net/v1/dotnet-install." + ("ps1" if system == "win32" else "sh"),
    ]
    command = machine.calls[0][0]
    assert "arm64" in command
    assert str(dotnet.parent) in command
    assert ("-NoPath" if system == "win32" else "--no-path") in command


@pytest.mark.parametrize("system", ["darwin", "linux"])
def test_unix_environment_persistence_preserves_profiles_and_is_idempotent(
    tmp_path, monkeypatch, system,
):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(installer.sys, "platform", system)
    profile = tmp_path / (".zprofile" if system == "darwin" else ".profile")
    original = "# existing company settings\nexport DOTNET_ROOT='/existing runtime'\n"
    profile.write_text(original, encoding="utf-8")
    tools = tmp_path / "directory with spaces" / "tools"
    installer._persist_environment([tools], {})
    installer._persist_environment([tools], {})
    text = profile.read_text(encoding="utf-8")
    assert text.startswith(original)
    assert text.count("# ESS ADK PAC environment") == 1
    root_line = next(line for line in text.splitlines() if line.startswith("export DOTNET_ROOT="))
    assert shlex.split(root_line)[1] == "DOTNET_ROOT=/existing runtime"
    assert text.count("DOTNET_ROOT=") == 1
    assert f"export PATH=\"$PATH\":'{tools}'" in text


def test_launch_environment_file_contains_only_verified_environment(machine, monkeypatch):
    monkeypatch.setattr(
        installer, "ensure_pac",
        lambda **_: {"pac": "pac", "version": "verified", "environment": {"PATH": "tools"}},
    )
    output = machine.home / "launch.json"
    assert installer.main(["--environment-file", str(output)]) == 0
    assert json.loads(output.read_text())["environment"] == {"PATH": "tools"}


def test_offline_sdk_download_is_actionable_without_installing(machine, monkeypatch):
    monkeypatch.setattr(installer.shutil, "which", lambda _: None)
    monkeypatch.setattr(installer.platform, "machine", lambda: "arm64")

    def offline(*_, **__):
        raise OSError("Network unavailable")

    monkeypatch.setattr(installer.urllib.request, "urlopen", offline)
    with pytest.raises(installer.PacInstallError, match="IT-provisioned"):
        installer._ensure_sdk(machine.home)
    assert machine.calls == []


def test_sdk_install_success_is_not_trusted_without_runtime_verification(machine, monkeypatch):
    monkeypatch.setattr(installer.sys, "platform", "linux")
    monkeypatch.setattr(installer.shutil, "which", lambda _: None)
    monkeypatch.setattr(installer.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(installer, "_sdk_ready", lambda *_: False)
    from io import BytesIO
    monkeypatch.setattr(installer.urllib.request, "urlopen", lambda *_, **__: BytesIO(b"script"))
    with pytest.raises(installer.PacInstallError, match="execution runtime could not be verified"):
        installer._ensure_sdk(machine.home)


def test_process_errors_redact_feed_credentials(machine, monkeypatch):
    def run(command, **_):
        return subprocess.CompletedProcess(
            command, 1, stdout="",
            stderr="Download failed https://user:secret@feed.example/index?token=private",
        )
    monkeypatch.setattr(installer.subprocess, "run", run)
    with pytest.raises(installer.PacInstallError) as exc:
        installer._run(["dotnet", "tool", "install"], cwd=machine.home)
    assert "secret" not in str(exc.value)
    assert "private" not in str(exc.value)
    assert "[REDACTED]" in str(exc.value)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows user environment API")
@pytest.mark.parametrize("notify", [True, False])
def test_windows_persistence_preserves_user_path_and_reports_refresh_failure(
    tmp_path, monkeypatch, notify,
):
    import ctypes
    import winreg
    from contextlib import nullcontext

    values = {"Path": r"%USERPROFILE%\company-tools", "DOTNET_ROOT": "existing-runtime"}
    monkeypatch.setattr(winreg, "CreateKey", lambda *_: nullcontext("key"))
    monkeypatch.setattr(winreg, "QueryValueEx", lambda _, name: (values[name], winreg.REG_EXPAND_SZ))
    monkeypatch.setattr(winreg, "SetValueEx", lambda _, name, _r, _t, value: values.update({name: value}))

    def notification(*_):
        return notify

    monkeypatch.setattr(ctypes.windll.user32, "SendMessageTimeoutW", notification)
    tools = tmp_path / ".dotnet" / "tools"
    if notify:
        installer._persist_environment([tools], {})
        installer._persist_environment([tools], {})
        assert values["Path"].startswith(r"%USERPROFILE%\company-tools;")
        assert values["Path"].split(";").count(str(tools)) == 1
        assert values["DOTNET_ROOT"] == "existing-runtime"
    else:
        with pytest.raises(installer.PacInstallError, match="Sign out and back in"):
            installer._persist_environment([tools], {})


@pytest.mark.parametrize("flightcheck,exit_code,unexpected_override", [
    (False, 0, False), (False, 1, False), (True, 0, False), (False, 0, True),
])
def test_windows_installer_applies_verified_environment_only_after_success(
    tmp_path, flightcheck, exit_code, unexpected_override,
):
    shell = shutil.which("pwsh")
    if not shell:
        pytest.skip("PowerShell is not installed")
    helper = tmp_path / "solutions" / "ess-maker-skills" / "scripts" / "install_pac_cli.py"
    helper.parent.mkdir(parents=True)
    environment = {"PATH": "verified-tools"}
    if unexpected_override:
        environment["DOTNET_ROOT"] = "must-not-be-exported"
    helper.write_text(
        "import json,sys\n"
        "from pathlib import Path\n"
        "Path(sys.argv[2]).write_text(json.dumps({"
        f"'pac':'verified-pac','environment':{environment!r}" + "}))\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    source = (REPO_ROOT / "setup" / "Install-EssAdk.ps1").read_text(encoding="utf-8")
    block = source.split("$pacReady = $false", 1)[1].split("# 5c.", 1)[0]
    script = tmp_path / "pac-launch.ps1"
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"

    script.write_text(
        "$ErrorActionPreference='Stop'\n"
        f"$repoPath={quote(tmp_path)}\n"
        f"$FlightCheckOnly=${str(flightcheck).lower()}\n"
        "$pacReady=$false\n"
        f"function Resolve-Python {{ return {quote(sys.executable)} }}\n"
        "function Write-Step { param($text) }\n"
        "function Write-Ok { param($text) }\n"
        "function Write-Warn2 { param($text) }\n"
        "function Invoke-Native { param([scriptblock]$Command); & $Command }\n"
        + block
        + "\n@{ready=$pacReady; environment=$env:PATH; root=$env:DOTNET_ROOT} "
        "| ConvertTo-Json -Compress\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [shell, "-NoProfile", "-File", str(script)],
        capture_output=True, text=True, timeout=60, check=True,
        env=dict(os.environ, DOTNET_ROOT="existing-runtime"),
    )
    result = json.loads(completed.stdout)
    expected_ready = not flightcheck and exit_code == 0 and not unexpected_override
    assert result["ready"] is expected_ready
    assert (result["environment"] == "verified-tools") is expected_ready
    assert result["root"] == "existing-runtime"


@pytest.mark.parametrize("target,flightcheck,exit_code", [
    ("macos", False, 0), ("macos", False, 1), ("macos", True, 0),
    ("codespace", False, 0), ("codespace", False, 1),
])
def test_bash_installers_apply_environment_only_after_verified_install(
    tmp_path, target, flightcheck, exit_code,
):
    if sys.platform == "win32":
        bash = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        shell = str(bash) if bash.is_file() else None
    else:
        shell = shutil.which("bash")
    if not shell:
        pytest.skip("Bash is not installed")
    scripts = tmp_path / "solutions" / "ess-maker-skills" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "install_pac_cli.py").write_text(
        "import json,os,sys\n"
        "from pathlib import Path\n"
        "Path(sys.argv[2]).write_text(json.dumps({"
        "'environment':{'PATH':(Path(os.environ['ESS_TEST_ROOT']) / 'discovery-path').read_text(),"
        "'DOTNET_ROOT':'must-not-be-exported'}}))\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/usr/bin/env bash\nexec "$ESS_TEST_PYTHON" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    if target == "macos":
        source = (REPO_ROOT / "setup" / "install-ess-adk.sh").read_text(encoding="utf-8")
        block = "PAC_READY=false" + source.split("PAC_READY=false", 1)[1].split(
            "# 6. VS Code extensions", 1,
        )[0]
    else:
        source = (REPO_ROOT / ".devcontainer" / "post-create.sh").read_text(encoding="utf-8")
        block = "PAC_ENVIRONMENT_FILE=" + source.split("PAC_ENVIRONMENT_FILE=", 1)[1]
    script = tmp_path / "pac-launch.sh"
    script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'if command -v cygpath >/dev/null 2>&1; then\n'
        '  REPO_PATH="$(cygpath -u "$ESS_TEST_ROOT")"\n'
        'else REPO_PATH="$ESS_TEST_ROOT"; fi\n'
        'VENV_PATH="$REPO_PATH/.venv"\n'
        'SCRIPTS_DIR="$REPO_PATH/solutions/ess-maker-skills/scripts"\n'
        'export PATH="$VENV_PATH/bin:$PATH"\n'
        'printf "%s" "$PATH:/verified-pac-tools" > "$REPO_PATH/discovery-path"\n'
        f"FLIGHTCHECK_ONLY={str(flightcheck).lower()}\n"
        "step() { :; }\nwarn() { :; }\n"
        + block
        + '\nprintf "\\nREADY=%s ROOT=%s PATH=%s\\n" "$PAC_READY" "${DOTNET_ROOT-}" "$PATH"\n',
        encoding="utf-8",
    )
    env = dict(os.environ, ESS_TEST_ROOT=str(tmp_path), ESS_TEST_PYTHON=sys.executable)
    env["DOTNET_ROOT"] = "existing-runtime"
    completed = subprocess.run(
        [shell, str(script)], env=env, capture_output=True, text=True, timeout=60, check=True,
    )
    expected_ready = not flightcheck and exit_code == 0
    assert f"READY={str(expected_ready).lower()} ROOT=" in completed.stdout
    assert "ROOT=existing-runtime" in completed.stdout
    assert ("/verified-pac-tools" in completed.stdout) is expected_ready


def test_persistence_rejects_runtime_overrides_without_writing(tmp_path):
    profile = tmp_path / "profile"
    with pytest.raises(installer.PacInstallError, match="runtime overrides must stay local"):
        installer._persist_environment([profile], {"DOTNET_ROOT": "private-runtime"})
    assert not profile.exists()


def test_full_installers_provision_pac_but_flightcheck_does_not():
    windows = (REPO_ROOT / "setup" / "Install-EssAdk.ps1").read_text(encoding="utf-8")
    macos = (REPO_ROOT / "setup" / "install-ess-adk.sh").read_text(encoding="utf-8")
    codespace = (REPO_ROOT / ".devcontainer" / "post-create.sh").read_text(encoding="utf-8")
    assert windows.index("# 5. Clone repo") < windows.index("$pacInstaller =")
    pac_section = windows.split("$pacInstaller =", 1)[1].split("# 5c.", 1)[0]
    assert "--environment-file $pacEnvironmentFile" in pac_section
    assert "[Environment]::SetEnvironmentVariable" in pac_section
    assert "if (-not $FlightCheckOnly)" in windows[:windows.index("$pacInstaller =")][-100:]
    assert 'if [[ "$FLIGHTCHECK_ONLY" != "true" ]]; then\n    step "Preparing Power Platform CLI"' in macos
    for script in (windows, macos, codespace):
        assert "install_pac_cli.py" in script
        assert "PAC setup is incomplete" in script
    assert "--environment-file" in codespace
