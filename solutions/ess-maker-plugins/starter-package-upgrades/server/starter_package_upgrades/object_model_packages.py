# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Plugin-owned, locked Microsoft Object Model runtime dependencies."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.paths import data_root


HERE = Path(__file__).resolve().parent
RUNTIME_CONFIG_PATH = HERE / "object_model.runtimeconfig.json"
PROJECT = HERE.parent / "object-model" / "ObjectModel.csproj"
PACKAGES = (
    ("microsoft.agents.objectmodel", "2026.8.27.235-prerelease", "Microsoft.Agents.ObjectModel.dll"),
    ("microsoft.agents.objectmodel.json", "2026.8.27.235-prerelease", "Microsoft.Agents.ObjectModel.Json.dll"),
    ("microsoft.bcl.hashcode", "6.0.0", "Microsoft.Bcl.HashCode.dll"),
)


def assembly_paths(root: Path | None = None) -> tuple[Path, ...]:
    root = (root or data_root()) / "object-model" / "packages"
    return tuple(root / name / version / "lib" / "netstandard2.0" / assembly for name, version, assembly in PACKAGES)


def dotnet_executable() -> str | None:
    """Find dotnet on PATH, or where dotnet-install.sh puts it without changing PATH."""
    found = shutil.which("dotnet")
    if found:
        return found
    name = "dotnet.exe" if os.name == "nt" else "dotnet"
    for root in (os.environ.get("DOTNET_ROOT"), str(Path.home() / ".dotnet")):
        if root and (Path(root) / name).is_file():
            return str(Path(root) / name)
    return None


def prepare_merge_tools() -> dict[str, str]:
    dotnet = dotnet_executable()
    if not dotnet:
        raise UpgradeError("merge_runtime_missing", "Install the .NET 10 SDK, then run prepare_upgrade_merge_tools again.")
    root = data_root() / "object-model"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    arguments = [
        dotnet, "restore", str(PROJECT), "--locked-mode", "--packages", str(root / "packages"),
        "--configfile", str(PROJECT.parent / "NuGet.config"),
        f"-p:BaseIntermediateOutputPath={root / 'obj'}{os.sep}",
        "--verbosity", "quiet",
    ]
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpgradeError("merge_runtime_missing", "Restoring the merge dependencies did not complete. Check the .NET SDK and network.") from exc
    if result.returncode or not all(path.is_file() for path in assembly_paths()):
        raise UpgradeError(
            "merge_runtime_missing",
            "The locked merge dependencies could not be restored. Check the .NET 10 SDK and access to api.nuget.org.",
            details={"diagnostic": (result.stderr or result.stdout)[-2000:]},
        )
    from starter_package_upgrades.object_model import ObjectModelConverterError, validate_object_model_runtime
    try:
        validate_object_model_runtime()
    except ObjectModelConverterError as exc:
        raise UpgradeError("merge_runtime_missing", str(exc)) from exc
    return {"status": "ready", "message": "The standalone YAML merge tools are ready."}
