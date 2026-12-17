# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Real apphost regression for PAC's private runtime, without network or user writes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

import pytest

import install_pac_cli as installer


@pytest.fixture
def native_dotnet_apps(tmp_path):
    if sys.platform != "win32":
        pytest.skip("Windows apphost runtime-discovery regression")
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip(".NET SDK is not installed")
    dotnet = Path(dotnet).resolve()
    root = dotnet.parent
    runtimes = root / "shared" / "Microsoft.NETCore.App"
    versions = {
        major: sorted(runtimes.glob(f"{major}.*")) if runtimes.is_dir() else []
        for major in (8, 10)
    }
    compilers = sorted((root / "sdk").glob("*/Roslyn/bincore/csc.dll"))
    architecture = {"amd64": "x64", "arm64": "arm64"}.get(platform.machine().lower())
    hosts = sorted((root / "packs").glob(
        f"Microsoft.NETCore.App.Host.win-{architecture}/*/runtimes/win-{architecture}/native/apphost.exe"
    ))
    if not all(versions.values()) or not compilers or not hosts:
        pytest.skip("Matching .NET 8/10 runtimes, SDK compiler, and apphost pack are required")

    def build(destination, major):
        destination.mkdir(parents=True)
        source = destination / "App.cs"
        source.write_text(
            "using System;\n"
            "class App { static int Main(string[] args) {\n"
            'Console.WriteLine("Runtime=" + Environment.Version.Major);\n'
            'Console.WriteLine("Version: 2.16.1");\n'
            'Console.WriteLine("--environment --application-name --cloud --deviceCode --index --json");\n'
            'Console.WriteLine("Root=" + Environment.GetEnvironmentVariable("DOTNET_ROOT"));\n'
            'foreach (string arg in args) Console.WriteLine("Arg=" + arg);\n'
            'return args.Length > 0 && args[0] == "fail" ? 23 : 0;\n'
            "} }\n",
            encoding="utf-8",
        )
        dll = destination / "pac.dll"
        runtime = versions[major][-1]
        command = [
            str(dotnet), str(compilers[-1]), "-nologo", "-noconfig", "-nostdlib+",
            "-target:exe", f"-out:{dll}",
            *(f"-reference:{runtime / name}" for name in (
                "System.Private.CoreLib.dll", "System.Runtime.dll", "System.Console.dll",
            )),
            str(source),
        ]
        subprocess.run(command, capture_output=True, text=True, check=True, timeout=60)
        (destination / "pac.runtimeconfig.json").write_text(json.dumps({
            "runtimeOptions": {
                "tfm": f"net{major}.0",
                "framework": {"name": "Microsoft.NETCore.App", "version": f"{major}.0.0"},
            },
        }), encoding="utf-8")
        # SDK apphost templates reserve this marker for the managed entry point.
        marker = b"c3ab8ff13720e8ad9047dd39466b3c8974e592c2fa383d4a3960714caef0c4f2"
        apphost = bytearray(hosts[-1].read_bytes())
        offset = apphost.index(marker)
        entry = b"pac.dll\0"
        apphost[offset:offset + len(entry)] = entry
        executable = destination / "pac.exe"
        executable.write_bytes(apphost)
        return executable

    private = tmp_path / "private dotnet 10"
    private.mkdir()
    shutil.copy2(dotnet, private / dotnet.name)
    fxr = root / "host" / "fxr"
    runtime_version = versions[10][-1].name
    fxr_version = sorted(fxr.glob("10.*"))[-1].name
    shutil.copytree(fxr / fxr_version, private / "host" / "fxr" / fxr_version)
    shutil.copytree(versions[10][-1], private / "shared" / "Microsoft.NETCore.App" / runtime_version)
    return dotnet, private, build(tmp_path / "existing net8 app", 8), build(tmp_path / "net10 tool", 10)


def test_existing_net8_app_survives_pac_provisioning(
    tmp_path, monkeypatch, native_dotnet_apps,
):
    dotnet, private, existing_app, pac_source = native_dotnet_apps
    home = tmp_path / "user home with spaces"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("DOTNET_CLI_HOME", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setenv("PATH", str(tmp_path / "empty tools"))
    monkeypatch.setenv("DOTNET_ROOT", str(dotnet.parent))
    arch_variable = f"DOTNET_ROOT_{platform.machine().upper().replace('AMD64', 'X64')}"
    monkeypatch.setenv(arch_variable, str(dotnet.parent))
    before = dict(os.environ)
    subprocess.run([str(existing_app)], env=before, capture_output=True, check=True, timeout=30)
    broken = dict(before, DOTNET_ROOT=str(private), **{arch_variable: str(private)})
    failed = subprocess.run(
        [str(existing_app)], env=broken, capture_output=True, text=True, timeout=30,
    )
    assert failed.returncode != 0
    assert "8.0.0" in failed.stderr
    saved = []
    monkeypatch.setattr(
        installer, "_persist_environment",
        lambda directories, variables: saved.append((list(directories), dict(variables))),
    )
    monkeypatch.setattr(
        installer, "_ensure_sdk",
        lambda *_: (private / dotnet.name, {
            "DOTNET_ROOT": str(private), arch_variable: str(private),
        }),
    )
    run = installer._run

    def install(command, **kwargs):
        if list(command)[1:3] == ["tool", "install"]:
            tool_directory = (
                Path(command[command.index("--tool-path") + 1])
                if "--tool-path" in command else home / ".dotnet" / "tools"
            )
            shutil.copytree(pac_source.parent, tool_directory, dirs_exist_ok=True)
            return ""
        return run(command, **kwargs)

    monkeypatch.setattr(installer, "_run", install)
    result = installer.ensure_pac()
    fresh = dict(before, **result["environment"])
    after = subprocess.run(
        [str(existing_app)], env=fresh, capture_output=True, text=True, timeout=30,
    )
    assert after.returncode == 0, after.stderr
    assert "Runtime=8" in after.stdout
    assert os.environ["DOTNET_ROOT"] == before["DOTNET_ROOT"]
    assert os.environ[arch_variable] == before[arch_variable]
    assert set(result["environment"]) <= {"PATH"}
    assert all(not variables for _, variables in saved)
    pac = shutil.which("pac", path=fresh["PATH"])
    assert pac
    arguments = ["value with spaces", "literal&value", 'embedded"quote', "trailing slash \\", ""]
    completed = subprocess.run(
        [pac, *arguments], env=fresh,
        capture_output=True, text=True, timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert "Runtime=10" in completed.stdout
    assert f"Root={private}" in completed.stdout
    assert [
        line.removeprefix("Arg=") for line in completed.stdout.splitlines()
        if line.startswith("Arg=")
    ] == arguments
    assert subprocess.run([pac, "fail"], env=fresh, capture_output=True, timeout=30).returncode == 23
    assert Path(installer.ensure_pac(check_only=True)["pac"]) == Path(result["pac"])
