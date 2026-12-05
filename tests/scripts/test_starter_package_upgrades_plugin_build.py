# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tests for the Starter Package Upgrades plugin builder."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any
import zipfile

import pytest

BUILD_SCRIPT = (
    Path(__file__).resolve().parents[2] / "solutions" / "ess-maker-plugins" / "starter-package-upgrades" / "build.py"
)


def _load_builder() -> ModuleType:
    name = "ess_starter_package_upgrades_plugin_build"
    spec = importlib.util.spec_from_file_location(name, BUILD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


builder = _load_builder()


@pytest.fixture(autouse=True)
def _restore_bytecode_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    # resolve_kit() turns off bytecode writing so a bound build leaves no __pycache__ behind.
    monkeypatch.setattr(sys, "dont_write_bytecode", sys.dont_write_bytecode)


def make_kit(path: Path) -> Path:
    (path / "scripts").mkdir(parents=True)
    (path / "scripts" / "setup_existing_da.py").write_text("", encoding="utf-8")
    (path / "src" / "skills").mkdir(parents=True)
    return path.resolve()


def bundle_tree(bundle: Path) -> dict[str, bytes]:
    return {path.relative_to(bundle).as_posix(): path.read_bytes() for path in bundle.rglob("*") if path.is_file()}


def server_config(bundle: Path) -> dict[str, Any]:
    return json.loads((bundle / "mcp.json").read_text(encoding="utf-8"))["mcpServers"][builder.SERVER_NAME]


def test_portable_build_writes_a_complete_bundle_and_matching_archive(tmp_path: Path) -> None:
    result = builder.build(tmp_path, "python3")

    files = bundle_tree(result.bundle)
    assert result.bundle == tmp_path / builder.PLUGIN_NAME
    assert set(files) == {
        "plugin.json",
        "mcp.json",
        f"skills/{builder.SKILL_NAME}/SKILL.md",
        *builder.STATIC_FILES,
        *(f"server/starter_package_upgrades/{name}" for name in builder.PACKAGE_MODULES),
    }
    assert all(b"\r\n" not in content for content in files.values())
    assert server_config(result.bundle) == {
        "type": "stdio",
        "command": "python3",
        "args": ["${PLUGIN_ROOT}/server/server.py"],
    }
    assert json.loads(files["plugin.json"])["version"] == result.version

    assert result.archive == tmp_path / f"{builder.PLUGIN_NAME}-{result.version}.zip"
    with zipfile.ZipFile(result.archive) as archive:
        packed = {info.filename: archive.read(info) for info in archive.infolist()}
        assert {info.date_time for info in archive.infolist()} == {builder.ZIP_TIME}
    assert packed == {f"{builder.PLUGIN_NAME}/{rel}": content for rel, content in files.items()}
    assert not list(tmp_path.glob("*.partial"))


def test_archive_is_byte_identical_across_builds(tmp_path: Path) -> None:
    first = builder.build(tmp_path / "one", "python")
    second = builder.build(tmp_path / "two", "python")

    assert first.archive is not None and second.archive is not None
    assert first.archive.read_bytes() == second.archive.read_bytes()


def test_plugin_skill_replaces_the_kit_sections_and_keeps_the_rest(tmp_path: Path) -> None:
    canonical = builder.SKILL.read_text(encoding="utf-8").replace("\r\n", "\n")

    skill = (builder.build(tmp_path, "python").bundle / "skills" / builder.SKILL_NAME / "SKILL.md").read_text(
        encoding="utf-8"
    )

    frontmatter_end = canonical.index("\n---\n", 4) + len("\n---\n")
    assert skill.startswith(canonical[:frontmatter_end] + "\n" + builder.GENERATED_NOTE + "\n\n")
    for heading, template in builder.SKILL_SECTIONS.items():
        replacement = (builder.TEMPLATES / "skill" / template).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert skill.count(f"\n## {heading}\n") == 1
        assert replacement.strip("\n") + "\n\n## " in skill
    assert "## Choices for each conflict" in skill
    assert skill.rstrip("\n").endswith(canonical.rstrip("\n").split("\n## Rules\n", 1)[1].rstrip("\n"))


def test_kit_root_binds_the_bundle_without_an_archive(tmp_path: Path) -> None:
    kit = make_kit(tmp_path / "repo" / "solutions" / "ess-maker-skills")

    result = builder.build(tmp_path / "out", "python", kit_root=tmp_path / "repo")

    assert result.archive is None
    assert not list((tmp_path / "out").glob("*.zip"))
    assert server_config(result.bundle)["env"] == {builder.KIT_ROOT_ENV: str(kit)}


def test_kit_root_must_be_a_maker_kit(tmp_path: Path) -> None:
    with pytest.raises(builder.BuildError, match="isn't an ESS Maker Kit folder"):
        builder.build(tmp_path / "out", "python", kit_root=tmp_path)

    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("python", ["/usr/bin/python3", r"C:\Python312\python.exe", "py -3", "./python", ""])
def test_python_must_be_a_bare_executable_name(tmp_path: Path, python: str) -> None:
    with pytest.raises(builder.BuildError, match="--python must be a bare executable name"):
        builder.build(tmp_path, python)


def test_rebuild_replaces_its_own_bundle_but_not_a_foreign_folder(tmp_path: Path) -> None:
    stale = builder.build(tmp_path, "python").bundle / "stale.txt"
    stale.write_text("old", encoding="utf-8")

    builder.build(tmp_path, "python")
    assert not stale.exists()

    foreign = tmp_path / "foreign"
    keep = foreign / builder.PLUGIN_NAME / "notes.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("keep", encoding="utf-8")
    with pytest.raises(builder.BuildError, match="isn't a ess-starter-package-upgrades bundle"):
        builder.build(foreign, "python")
    assert keep.read_text(encoding="utf-8") == "keep"


def test_main_reports_errors_without_a_traceback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert builder.main(["--out", str(tmp_path), "--python", "/bin/python"]) == 1
    assert capsys.readouterr().err.startswith("error: --python must be a bare executable name")

    assert builder.main(["--out", str(tmp_path)]) == 0
    assert "copilot plugin install" in capsys.readouterr().out


def _mcp(**changes: Any) -> dict[str, Any]:
    server = {"type": "stdio", "command": "python", "args": ["${PLUGIN_ROOT}/server/server.py"], **changes}
    return {"$schema": builder.MCP_SCHEMA, "mcpServers": {builder.SERVER_NAME: server}}


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        (_mcp(cwd="."), "must not set cwd"),
        (_mcp(env={"PLUGIN_ROOT": "x"}), "can't set PLUGIN_ROOT"),
        (_mcp(command="/usr/bin/python"), "bare executable name or a ./ path"),
        (_mcp(type="http"), "type must be stdio"),
        (_mcp(url="https://example.test/mcp"), "unsupported keys: url"),
        (_mcp(args="server.py"), "args must be a list of strings"),
        ({"$schema": builder.MCP_SCHEMA, "mcpServers": {}}, "exactly the ess-starter-package-upgrades server"),
    ],
)
def test_mcp_template_validation(manifest: dict[str, Any], message: str) -> None:
    with pytest.raises(builder.BuildError, match=message):
        builder.validate_mcp(manifest)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "other-plugin"}, "name must be"),
        ({"version": "1.0"}, "semantic version"),
        ({"mcpServers": {}}, "unsupported keys: mcpServers"),
    ],
)
def test_plugin_template_validation(changes: dict[str, Any], message: str) -> None:
    manifest = json.loads((builder.TEMPLATES / "plugin.json").read_text(encoding="utf-8"))
    builder.validate_plugin(manifest)

    with pytest.raises(builder.BuildError, match=message):
        builder.validate_plugin({**manifest, **changes})


def test_new_package_modules_must_be_listed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    package = tmp_path / "starter_package_upgrades"
    package.mkdir()
    for name in (*builder.PACKAGE_MODULES, "extra.py"):
        (package / name).write_text("", encoding="utf-8")
    monkeypatch.setattr(builder, "PACKAGE", package)

    with pytest.raises(builder.BuildError, match="New modules: extra.py. Missing modules: none."):
        builder.package_files()

    (package / "extra.py").unlink()
    (package / "nested").mkdir()
    with pytest.raises(builder.BuildError, match="subfolders the bundle doesn't include: nested"):
        builder.package_files()


def test_skill_sections_must_exist_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    skill = tmp_path / "SKILL.md"
    canonical = builder.SKILL.read_text(encoding="utf-8").replace("\r\n", "\n")
    skill.write_text(canonical.replace("## Tool availability\n", "## Tools\n"), encoding="utf-8")
    monkeypatch.setattr(builder, "SKILL", skill)

    with pytest.raises(builder.BuildError, match="exactly one '## Tool availability' section; found 0"):
        builder.build_skill()


def test_unbuilt_review_app_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    page = tmp_path / "merge-review.html"
    page.write_text("<!doctype html>\n<p>placeholder</p>\n", encoding="utf-8")
    monkeypatch.setitem(builder.STATIC_FILES, "server/ui/merge-review.html", page)

    with pytest.raises(builder.BuildError, match="review app isn't built"):
        builder.build(tmp_path / "out", "python")
