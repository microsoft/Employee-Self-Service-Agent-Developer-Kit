# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Bundle an already-built standalone plugin; never run the plugin build."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile


EXTENSION = Path(__file__).resolve().parents[1]
PLUGINS = EXTENSION.parents[2] / "solutions" / "ess-maker-plugins"


def canonical_files(plugins: Path, manifest: dict) -> dict[str, bytes]:
    spec = importlib.util.spec_from_file_location("ess_plugin_contents", plugins / "scripts" / "build.py")
    if spec is None or spec.loader is None:
        raise ValueError("The standalone plugin's packaging definition could not be loaded.")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    plugin = builder.Plugin(plugins / "starter-package-upgrades", manifest["name"], manifest["version"], manifest, None)
    try:
        return builder.plugin_files(plugin)
    except builder.BuildError as error:
        raise ValueError(str(error)) from error


def prepare(extension: Path = EXTENSION, plugins: Path = PLUGINS) -> None:
    manifest = json.loads((plugins / "starter-package-upgrades" / "plugin.json").read_text(encoding="utf-8"))
    name = f"{manifest['name']}-{manifest['version']}.zip"
    archive = plugins / "dist" / name
    if not archive.is_file():
        raise ValueError("Build the standalone plugin first: python solutions/ess-maker-plugins/scripts/build.py")
    checksums = {
        filename: digest for digest, filename in (
            line.split(maxsplit=1) for line in (plugins / "dist" / "SHA256SUMS").read_text().splitlines()
        )
    }
    if hashlib.sha256(archive.read_bytes()).hexdigest() != checksums.get(name):
        raise ValueError(f"The plugin archive checksum does not match: {name}")
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        seen = set()
        for item in entries:
            if item.filename.casefold() in seen:
                raise ValueError(f"Duplicate plugin archive path: {item.filename}")
            seen.add(item.filename.casefold())
            path = PurePosixPath(item.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename
                    or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError(f"Unsafe plugin archive path: {item.filename}")
        expected = canonical_files(plugins, manifest)
        if {item.filename for item in entries if not item.is_dir()} != expected.keys():
            raise ValueError("Rebuild the standalone plugin: its archived file set differs from the source.")
        for item in entries:
            if not item.is_dir() and bundle.read(item) != expected[item.filename]:
                raise ValueError(f"Rebuild the standalone plugin: {item.filename} differs from its source.")
        target = extension / "plugins" / "starter-package-upgrades"
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
            bundle.extractall(temporary)
            if target.exists():
                shutil.rmtree(target)
            Path(temporary).rename(target)
    print(f"Bundled {name}; standalone build left unchanged.")


if __name__ == "__main__":
    try:
        prepare()
    except (OSError, ValueError, zipfile.BadZipFile, KeyError) as error:
        raise SystemExit(f"ERROR: {error}") from error
