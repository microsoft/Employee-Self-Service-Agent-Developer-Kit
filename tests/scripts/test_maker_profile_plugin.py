# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The VSIX consumes the complete, separately built canonical plugin."""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import shutil
import zipfile

import pytest

from tests.scripts.test_ess_maker_plugins_build import builder, make_repo, write

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "prepare_maker_profile_plugin", ROOT / "tools" / "ess-maker-profile" / "extension" / "scripts" / "prepare_plugin.py",
)
assert spec and spec.loader
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


def fixture(tmp_path):
    _, plugins = make_repo(tmp_path, {"starter-package-upgrades": False})
    script = plugins / "scripts" / "build.py"
    script.parent.mkdir()
    shutil.copyfile(ROOT / "solutions" / "ess-maker-plugins" / "scripts" / "build.py", script)
    builder.build(plugins / "dist", base=plugins)
    extension = tmp_path / "extension"
    target = extension / "plugins" / "starter-package-upgrades"
    write(target / "old.txt", "previous working bundle")
    archive = plugins / "dist" / "ess-starter-package-upgrades-1.2.0.zip"
    return plugins, extension, target, archive


def test_preparation_copies_the_complete_archive_without_rebuilding(tmp_path):
    plugins, extension, target, archive = fixture(tmp_path)
    before = {path.name: path.read_bytes() for path in archive.parent.iterdir()}

    prepare.prepare(extension, plugins)

    with zipfile.ZipFile(archive) as bundle:
        assert {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob("*") if path.is_file()} == {
            entry.filename: bundle.read(entry) for entry in bundle.infolist()
        }
    assert {path.name: path.read_bytes() for path in archive.parent.iterdir()} == before


@pytest.mark.parametrize("change", ["added", "changed", "removed"])
def test_source_drift_keeps_the_previous_bundle(tmp_path, change):
    plugins, extension, target, _ = fixture(tmp_path)
    source = plugins / "starter-package-upgrades" / "server" / "server.py"
    if change == "added":
        write(source.with_name("new.py"), "new module\n")
    elif change == "changed":
        write(source, "changed module\n")
    else:
        source.unlink()

    with pytest.raises(ValueError, match="Rebuild the standalone plugin"):
        prepare.prepare(extension, plugins)

    assert (target / "old.txt").read_text() == "previous working bundle"


def test_duplicate_archive_entries_are_rejected_even_with_matching_checksum(tmp_path):
    plugins, extension, target, archive = fixture(tmp_path)
    with zipfile.ZipFile(archive, "a") as bundle:
        with pytest.warns(UserWarning, match="Duplicate name"):
            bundle.writestr("plugin.json", bundle.read("plugin.json"))
    write(archive.parent / "SHA256SUMS", f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")

    with pytest.raises(ValueError, match="Duplicate plugin archive path"):
        prepare.prepare(extension, plugins)

    assert (target / "old.txt").read_text() == "previous working bundle"
