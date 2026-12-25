# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Provision missing per-user PAC without replacing existing installations."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from install_workday_da_extension import PacCliError, adk_pac_directory, resolve_pac_executable
from pac_cli_compatibility import (
    PAC_DISCOVERY_COMMANDS,
    PAC_INSTALL_COMMANDS,
    PacCapabilityError,
    probe_pac_commands,
)


PAC_TOOL = "Microsoft.PowerApps.CLI.Tool"
INSTALL_GUIDE = (
    "https://learn.microsoft.com/power-platform/developer/howto/install-cli-net-tool"
)


class PacInstallError(RuntimeError):
    """PAC provisioning or persistent discovery could not be verified."""


def _run(command, *, cwd, timeout=60, env=None):
    try:
        completed = subprocess.run(
            [str(part) for part in command], cwd=cwd,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False,
            env=dict(os.environ, **(env or {}), DOTNET_GENERATE_ASPNET_CERTIFICATE="false"),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PacInstallError(
            f"{command[0]} could not run ({type(exc).__name__})."
        ) from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "No process output was returned.").strip()
        detail = re.sub(r"(?i)(https?://)[^/\s:@]+:[^@\s/]+@", r"\1[REDACTED]@", detail)
        detail = re.sub(r"(?i)(https?://[^\s?#]+)\?[^\s]+", r"\1?[REDACTED]", detail)
        raise PacInstallError(
            f"{command[0]} {' '.join(str(p) for p in command[1:3])} "
            f"failed (exit {completed.returncode}). "
            "Check network/proxy access, NuGet sources, enterprise policy, and available disk space. "
            f"{detail[-2000:]}"
        )
    return completed.stdout or ""


def _append_path(path: str, directory: Path) -> str:
    entries = path.split(os.pathsep) if path else []
    if os.path.normcase(str(directory)) not in {
        os.path.normcase(os.path.expandvars(entry).strip('"')) for entry in entries
    }:
        entries.append(str(directory))
    return os.pathsep.join(entries)


def _sdk_ready(dotnet: Path, cwd: Path, architecture: str) -> bool:
    try:
        info = _run([dotnet, "--info"], cwd=cwd)
        sdks = _run([dotnet, "--list-sdks"], cwd=cwd)
        runtimes = _run([dotnet, "--list-runtimes"], cwd=cwd)
    except PacInstallError:
        return False
    return bool(
        re.search(rf"^\s*Architecture:\s*{architecture}\s*$", info, re.MULTILINE)
        and any(
            int(match) >= 10
            for match in re.findall(r"^(\d+)\.\d+\.\d+\s+\[", sdks, re.MULTILINE)
        )
        and re.search(r"^Microsoft\.NETCore\.App 10\.", runtimes, re.MULTILINE)
    )


def _ensure_sdk(cwd: Path) -> tuple[Path, dict[str, str]]:
    architecture = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(
        platform.machine().lower()
    )
    if not architecture:
        raise PacInstallError("PAC automatic installation supports x64 and ARM64 hosts.")
    executable = "dotnet.exe" if sys.platform == "win32" else "dotnet"
    local_root = Path.home() / ".dotnet"
    candidates = []
    if found := shutil.which("dotnet"):
        candidates.append(Path(found).resolve())
    if root := os.environ.get("DOTNET_ROOT"):
        candidates.append(Path(root) / executable)
    candidates.append(local_root / executable)
    dotnet = next(
        (candidate for candidate in candidates if candidate.is_file()
         and _sdk_ready(candidate, cwd, architecture)),
        None,
    )
    if dotnet is None:
        windows = sys.platform == "win32"
        script = cwd / ("dotnet-install.ps1" if windows else "dotnet-install.sh")
        url = f"https://dot.net/v1/{script.name}"
        print(f"Installing the .NET 10 SDK and runtime for {architecture} under {local_root}.")
        try:
            with urllib.request.urlopen(url, timeout=30) as response, script.open("wb") as target:
                shutil.copyfileobj(response, target)
        except OSError as exc:
            raise PacInstallError(
                f"Could not download {url}. Offline or policy-controlled machines need an "
                "IT-provisioned .NET SDK, .NET 10 runtime, and PAC."
            ) from exc
        if windows:
            shell = shutil.which("powershell") or shutil.which("pwsh")
            if not shell:
                raise PacInstallError("PowerShell is required to install the .NET SDK on Windows.")
            command = [
                shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script,
                "-Channel", "10.0", "-InstallDir", local_root,
                "-Architecture", architecture, "-NoPath",
            ]
        else:
            command = [
                "bash", script, "--channel", "10.0", "--install-dir", local_root,
                "--architecture", architecture, "--no-path",
            ]
        _run(command, cwd=cwd, timeout=900)
        dotnet = local_root / executable
        if not _sdk_ready(dotnet, cwd, architecture):
            raise PacInstallError("The .NET SDK and .NET 10 execution runtime could not be verified.")
    root = str(dotnet.resolve().parent)
    return dotnet, {
        "DOTNET_ROOT": root,
        f"DOTNET_ROOT_{architecture.upper()}": root,
    }


def _create_pac_launcher(directory: Path, variables: dict[str, str], cwd: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        runtime = directory / "pac.runtime"
        arch_variable = next(name for name in variables if name.startswith("DOTNET_ROOT_"))
        runtime.write_text(
            variables["DOTNET_ROOT"] + "\n" + arch_variable + "\n", encoding="utf-8",
        )
        windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
        compilers = [
            windows / "Microsoft.NET" / framework / "v4.0.30319" / "csc.exe"
            for framework in ("Framework64", "Framework")
        ]
        compiler = next((candidate for candidate in compilers if candidate.is_file()), None)
        if compiler is None:
            raise PacInstallError(
                "The Windows .NET Framework compiler is unavailable. "
                "Ask IT to provision compatible PAC or repair .NET Framework."
            )
        launcher = directory / "pac.exe"
        _run([
            compiler, "/nologo", "/target:exe", "/platform:anycpu", f"/out:{launcher}",
            Path(__file__).with_name("pac_launcher.cs"),
        ], cwd=cwd)
    else:
        launcher = directory / "pac"
        exports = "\n".join(
            f"export {name}={shlex.quote(value)}" for name, value in variables.items()
        )
        launcher.write_text(
            "#!/bin/sh\n" + exports + "\nexec "
            + shlex.quote(str(directory / "tool" / "pac")) + ' "$@"\n',
            encoding="utf-8",
        )
        launcher.chmod(0o755)
    if not launcher.is_file():
        raise PacInstallError("PAC was installed, but its runtime-isolated launcher was not created.")
    return launcher


def _persist_environment(directories: list[Path], variables: dict[str, str]) -> None:
    if variables:
        raise PacInstallError("Only PAC's PATH entry may be persisted; runtime overrides must stay local.")
    if sys.platform == "win32":
        import ctypes
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            try:
                path, _kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                path = ""
            for directory in directories:
                path = _append_path(path, directory)
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, path)
        result = ctypes.c_size_t()
        notify = ctypes.windll.user32.SendMessageTimeoutW
        notify.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p,
            ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_size_t),
        ]
        notify.restype = ctypes.c_void_p
        if not notify(0xFFFF, 0x001A, 0, "Environment", 2, 5000, ctypes.byref(result)):
            raise PacInstallError(
                "User environment was saved, but Windows could not notify existing applications. "
                "Sign out and back in, then rerun the installer."
            )
    else:
        profiles = (
            (".zprofile", ".bash_profile") if sys.platform == "darwin"
            else (".profile", ".bashrc")
        )
        lines = [
            f'export PATH="$PATH":{shlex.quote(str(directory))}' for directory in directories
        ]
        block = "\n# ESS ADK PAC environment\n" + "\n".join(lines) + "\n"
        for name in profiles:
            profile = Path.home() / name
            existing = profile.read_text(encoding="utf-8") if profile.exists() else ""
            if block not in existing:
                with profile.open("a", encoding="utf-8") as target:
                    target.write(block)


def _verify_pac(pac: Path, cwd: Path) -> str:
    print(f"ADK selected PAC: {pac}")
    try:
        help_text = _run([pac, "help"], cwd=cwd)
        match = re.search(r"Version:\s*([\w.+-]+)", help_text, re.IGNORECASE)
        version = match.group(1) if match else "not reported"
        print(f"PAC version: {version}")
        commands = tuple(dict.fromkeys((*PAC_INSTALL_COMMANDS, *PAC_DISCOVERY_COMMANDS)))
        probe_pac_commands(pac, commands, cwd=cwd)
    except (PacInstallError, PacCapabilityError) as exc:
        raise PacInstallError(
            f"PAC at {pac} is unavailable or incompatible. This copy was not replaced. "
            "Repair its runtime or update this exact installation using its original "
            "installer/provisioning tool. A managed InternalTools PAC takes precedence "
            f"over PAC on PATH. Details: {exc}"
        ) from exc
    print("Required Workday command capabilities verified.")
    return version


def ensure_pac(*, check_only: bool = False) -> dict:
    """Reuse the selected PAC or provision a missing per-user tool; never sign in."""
    with tempfile.TemporaryDirectory(prefix="ess-pac-") as directory:
        cwd = Path(directory)
        variables = {}
        directories = []
        try:
            pac = resolve_pac_executable()
        except PacCliError:
            tools = Path(os.environ.get("DOTNET_CLI_HOME", Path.home())) / ".dotnet" / "tools"
            os.environ["PATH"] = _append_path(os.environ.get("PATH", ""), tools)
            directories.append(tools)
            try:
                pac = resolve_pac_executable()
            except PacCliError:
                if check_only:
                    raise PacInstallError("PAC CLI is not installed.")
                dotnet, runtime_environment = _ensure_sdk(cwd)
                directory = adk_pac_directory()
                tool = directory / "tool" / ("pac.exe" if sys.platform == "win32" else "pac")
                if not tool.is_file():
                    print("Installing PAC for the current user; no authentication profiles will be changed.")
                    _run(
                        [dotnet, "tool", "install", "--tool-path", directory / "tool", PAC_TOOL],
                        cwd=cwd, timeout=600, env=runtime_environment,
                    )
                _create_pac_launcher(directory, runtime_environment, cwd)
                try:
                    pac = resolve_pac_executable()
                except PacCliError as exc:
                    raise PacInstallError(
                        f"Tool installation finished, but ADK cannot resolve PAC under {directory}."
                    ) from exc
        if pac.parent == adk_pac_directory():
            directories = [pac.parent]
        version = _verify_pac(pac, cwd)
        if directories and not check_only:
            for entry in directories:
                os.environ["PATH"] = _append_path(os.environ.get("PATH", ""), entry)
            try:
                _persist_environment(directories, variables)
            except OSError as exc:
                raise PacInstallError(
                    "PAC runs in this process, but its persistent PATH environment "
                    "could not be saved. Ask IT to configure it, restart VS Code, and rerun."
                ) from exc
            variables = dict(variables, PATH=os.environ["PATH"])
        return {"pac": str(pac), "version": version, "environment": variables}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Read-only compatibility check.")
    parser.add_argument("--environment-file", type=Path, help="Write verified launch environment as JSON.")
    args = parser.parse_args(argv)
    try:
        result = ensure_pac(check_only=args.check_only)
        if args.environment_file:
            args.environment_file.write_text(json.dumps(result), encoding="utf-8")
    except (PacInstallError, OSError) as exc:
        check_parts = [sys.executable, str(Path(__file__).resolve()), "--check-only"]
        check_command = (
            "& " + " ".join("'" + part.replace("'", "''") + "'" for part in check_parts)
            if sys.platform == "win32" else shlex.join(check_parts)
        )
        print(f"PAC setup incomplete: {exc}", file=sys.stderr)
        print(
            f"Installation guidance: {INSTALL_GUIDE}\n"
            f"For a missing global tool: dotnet tool install --global {PAC_TOOL}\n"
            f"For an existing global tool only: dotnet tool update --global {PAC_TOOL}\n"
            "For an ADK-private tool, update with --tool-path pointing to the launcher's "
            "'tool' directory instead of --global. "
            "The .NET SDK and matching execution runtime are required. Do not update a "
            "different PATH copy to repair a preferred managed copy. "
            "Restart all VS Code windows and recheck the selected executable with:\n"
            f"  {check_command}\n"
            "Workday readiness has not been established; other kit operations may remain available. "
            "Workday Preflight will determine which missing capabilities block the requested operation.",
            file=sys.stderr,
        )
        return 1
    print("PAC ready. Sign-in is deferred until the requested Workday operation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
