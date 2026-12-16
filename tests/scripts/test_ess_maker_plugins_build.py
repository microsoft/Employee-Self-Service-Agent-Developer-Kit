# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The shared ESS maker plugin builder, on a small repository built in a temporary folder."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import zipfile
import zlib

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ess_plugin_builder", ROOT / "solutions" / "ess-maker-plugins" / "scripts" / "build.py")
assert spec and spec.loader
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

URL = "https://maker-8765.app.github.dev/mcp"
COWORK = {
    "shortName": "Alpha", "fullName": "Alpha plugin", "shortDescription": "Does alpha things.",
    "fullDescription": "Does alpha things for makers.", "accentColor": "#0F6CBD",
    "privacyUrl": "https://example.test/privacy", "termsOfUseUrl": "https://example.test/terms",
    "connector": {"id": "ess-alpha", "displayName": "Alpha", "description": "Alpha tools."},
}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def skill(name: str, description: str = "Use when the maker asks for it.") -> str:
    return f"---\nname: {name}\ndescription: >-\n  {description}\n---\n\n# {name}\n"


def make_repo(tmp_path: Path, plugins: dict[str, bool] | None = None) -> tuple[Path, Path]:
    """plugins maps a folder name to whether it declares a Cowork package."""
    repo = tmp_path / "repo"
    base = repo / "solutions" / "ess-maker-plugins"
    entries = []
    for folder, cowork in (plugins or {"alpha": True}).items():
        root = base / folder
        manifest = {
            "name": f"ess-{folder}", "version": "1.2.0", "description": f"The {folder} plugin.",
            "author": {"name": "Microsoft", "url": "https://example.test"}, "homepage": f"https://example.test/{folder}",
        }
        write(root / "plugin.json", json.dumps(manifest))
        write(root / ".claude-plugin" / "plugin.json", json.dumps({"name": manifest["name"], "version": "1.2.0"}))
        write(root / "mcp.json", "{}")
        write(root / "server" / "server.py", "print('serve')\n")
        write(root / "skills" / f"{folder}-skill" / "SKILL.md", skill(f"{folder}-skill"))
        write(root / "skills" / f"{folder}-skill" / "references" / "notes.md", "notes\n")
        write(root / "app" / "src" / "main.ts", "dev only\n")
        write(root / "server" / ".secrets.json", '{"token": "never-ship"}\n')
        write(root / "server" / ".local" / "state.json", "{}\n")
        (root / "server" / "__pycache__").mkdir()
        (root / "server" / "__pycache__" / "server.cpython-312.pyc").write_bytes(b"\0")
        if cowork:
            write(root / "package.py", f"COWORK = {COWORK!r}\nCOWORK['connector'] = dict(COWORK['connector'], "
                                       f"id='ess-{folder}')\n")
        entries.append((manifest["name"], f"./solutions/ess-maker-plugins/{folder}"))
    listing = [{"name": name, "version": "1.2.0", "source": source} for name, source in entries]
    catalog = {"name": "ess-maker-plugins", "owner": {"name": "Microsoft"}, "plugins": listing}
    write(repo / ".github" / "plugin" / "marketplace.json", json.dumps(catalog))
    write(repo / ".claude-plugin" / "marketplace.json", json.dumps(catalog))
    codex = {"name": "ess-maker-plugins", "plugins": [
        {"name": name, "source": {"source": "local", "path": source}, "category": "Productivity"} for name, source in entries
    ]}
    write(repo / ".agents" / "plugins" / "marketplace.json", json.dumps(codex))
    return repo, base


def read(archive: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(archive) as bundle:
        return {item.filename: bundle.read(item) for item in bundle.infolist()}


def problems(base: Path, out: Path, **kwargs) -> list[str]:
    with pytest.raises(builder.BuildError) as raised:
        builder.build(out, base=base, **kwargs)
    return raised.value.problems


def test_each_plugin_ships_only_its_plugin_files_with_the_marketplace_and_checksums(tmp_path):
    _, base = make_repo(tmp_path, {"alpha": False, "beta": False})
    written = builder.build(tmp_path / "out", base=base)

    assert [path.name for path in written] == [
        "ess-alpha-1.2.0.zip", "ess-beta-1.2.0.zip", "ess-maker-plugins-marketplace.zip", "SHA256SUMS",
    ]
    assert sorted(read(written[0])) == [
        ".claude-plugin/plugin.json", "mcp.json", "plugin.json", "server/server.py",
        "skills/alpha-skill/SKILL.md", "skills/alpha-skill/references/notes.md",
    ]
    marketplace = read(written[2])
    assert {name for name in marketplace if name.startswith("plugins/")} == {
        f"plugins/ess-{folder}/{name}" for folder, archive in (("alpha", written[0]), ("beta", written[1]))
        for name in read(archive)
    }
    codex = json.loads(marketplace[".agents/plugins/marketplace.json"])
    assert [entry["source"] for entry in codex["plugins"]] == [
        {"source": "local", "path": "./plugins/ess-alpha"}, {"source": "local", "path": "./plugins/ess-beta"},
    ]
    sums = (tmp_path / "out" / "SHA256SUMS").read_text().splitlines()
    assert sums == [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}" for path in sorted(written[:-1])]
    builder.build(tmp_path / "again", base=base)
    assert (tmp_path / "again" / "SHA256SUMS").read_text() == (tmp_path / "out" / "SHA256SUMS").read_text()


def test_a_rebuild_replaces_earlier_outputs_and_leaves_other_files(tmp_path):
    _, base = make_repo(tmp_path)
    out = tmp_path / "out"
    stale = ["ess-alpha-0.9.0.zip", "ess-alpha-cowork-0.9.0.zip", "ess-maker-plugins-marketplace-0.3.0.zip",
             "ess-alpha-1.2.0.zip.partial"]
    kept = ["notes.zip", "ess-alphabet-1.0.0.zip", "readme.txt"]
    for name in stale + kept:
        write(out / name, "old")

    builder.build(out, base=base)

    remaining = {path.name for path in out.iterdir()}
    assert not remaining.intersection(stale)
    assert set(kept) <= remaining


def test_an_archive_write_failure_preserves_the_previous_distribution(tmp_path, monkeypatch):
    _, base = make_repo(tmp_path)
    out = tmp_path / "out"
    builder.build(out, base=base)
    before = {path.name: path.read_bytes() for path in out.iterdir()}
    write(base / "alpha" / "server" / "server.py", "new content\n")
    original = builder._write

    def fail_marketplace(archive, files):
        if archive.name == builder.MARKETPLACE_ARCHIVE:
            raise OSError("simulated disk failure")
        return original(archive, files)

    monkeypatch.setattr(builder, "_write", fail_marketplace)
    with pytest.raises(OSError, match="simulated disk failure"):
        builder.build(out, base=base)

    assert {path.name: path.read_bytes() for path in out.iterdir()} == before


def test_drift_is_reported_together_and_nothing_is_written(tmp_path):
    repo, base = make_repo(tmp_path, {"alpha": False, "beta": False})
    write(base / "alpha" / ".claude-plugin" / "plugin.json", json.dumps({"name": "ess-alpha", "version": "1.1.0"}))
    write(base / "beta" / "package.py", "REQUIRED = ('server/ui/app.html',)\n")
    claude = json.loads((repo / ".claude-plugin" / "marketplace.json").read_text())
    claude["plugins"][1]["version"] = "1.0.0"
    claude["plugins"].append({"name": "ess-gone", "version": "1.0.0", "source": "./solutions/ess-maker-plugins/gone"})
    write(repo / ".claude-plugin" / "marketplace.json", json.dumps(claude))
    codex = json.loads((repo / ".agents" / "plugins" / "marketplace.json").read_text())
    codex["plugins"] = codex["plugins"][:1]
    write(repo / ".agents" / "plugins" / "marketplace.json", json.dumps(codex))

    found = problems(base, tmp_path / "out")

    assert found == [
        "alpha: .claude-plugin/plugin.json says ess-alpha 1.1.0, but plugin.json says ess-alpha 1.2.0.",
        "beta: missing server/ui/app.html.",
        ".claude-plugin/marketplace.json lists ess-beta 1.0.0, but plugin.json says 1.2.0.",
        ".claude-plugin/marketplace.json lists ess-gone at ./solutions/ess-maker-plugins/gone, but there's no plugin there.",
        ".agents/plugins/marketplace.json doesn't list ess-beta.",
    ]
    assert not (tmp_path / "out").exists()


def test_a_plugin_check_can_stop_the_build(tmp_path):
    _, base = make_repo(tmp_path)
    write(base / "alpha" / "package.py", "def check(root):\n    raise ValueError('Build the review app first.')\n")

    assert problems(base, tmp_path / "out") == ["alpha: Build the review app first."]


def test_standard_client_extension_folders_ship_without_development_files(tmp_path):
    _, base = make_repo(tmp_path)
    write(base / "alpha" / "com.github.copilot" / "agents" / "review.agent.md", "# Review\n")
    write(base / "alpha" / "com.github.copilot" / ".local" / "settings.json", "{}")

    [archive, *_] = builder.build(tmp_path / "out", base=base)

    files = read(archive)
    assert files["com.github.copilot/agents/review.agent.md"] == (
        base / "alpha" / "com.github.copilot" / "agents" / "review.agent.md"
    ).read_bytes()
    assert "com.github.copilot/.local/settings.json" not in files


def test_standard_plugin_names_allow_periods(tmp_path):
    _, base = make_repo(tmp_path)
    plugin = builder.discover(base)[0]
    plugin.name = "ess.alpha"
    write(plugin.root / ".claude-plugin" / "plugin.json", json.dumps({"name": plugin.name, "version": plugin.version}))

    assert builder.check_plugin(plugin) == []


def test_files_resolving_outside_the_plugin_are_rejected_before_reading(tmp_path, monkeypatch):
    _, base = make_repo(tmp_path)
    plugin = builder.discover(base)[0]
    source = plugin.root / "server" / "server.py"
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda path, *a, **kw: (
        tmp_path / "outside.py" if path == source else resolve(path, *a, **kw)
    ))

    with pytest.raises(builder.BuildError, match="outside the plugin"):
        builder.plugin_files(plugin)


def _pixels(png: bytes) -> tuple[int, int, list[bytes]]:
    width, height = struct.unpack(">II", png[16:24])
    raw = zlib.decompress(png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8])
    stride = 1 + width * 4
    return width, height, [raw[row * stride + 1:(row + 1) * stride] for row in range(height)]


def test_cowork_package_is_a_microsoft_365_app_with_one_unauthenticated_connector(tmp_path):
    _, base = make_repo(tmp_path)
    written = builder.build(tmp_path / "out", base=base, cowork_urls=[URL])

    files = read(tmp_path / "out" / "ess-alpha-cowork-1.2.0.zip")
    assert tmp_path / "out" / "ess-alpha-cowork-1.2.0.zip" in written
    assert sorted(files) == [
        "color.png", "manifest.json", "outline.png",
        "skills/alpha-skill/SKILL.md", "skills/alpha-skill/references/notes.md",
    ]
    manifest = json.loads(files["manifest.json"])
    assert manifest["manifestVersion"] == "1.29" and manifest["version"] == "1.2.0"
    assert manifest["$schema"].endswith("/v1.29/MicrosoftTeams.schema.json")
    assert manifest["developer"] == {
        "name": "Microsoft", "websiteUrl": "https://example.test/alpha",
        "privacyUrl": "https://example.test/privacy", "termsOfUseUrl": "https://example.test/terms",
    }
    assert manifest["agentSkills"] == [{"folder": "./skills/alpha-skill"}]
    assert manifest["agentConnectors"] == [{
        "id": "ess-alpha", "displayName": "Alpha", "description": "Alpha tools.",
        "toolSource": {"remoteMcpServer": {"mcpServerUrl": URL, "authorization": {"type": "None"}}},
    }]
    width, height, _ = _pixels(files["color.png"])
    assert (width, height) == (192, 192)
    width, height, rows = _pixels(files["outline.png"])
    assert (width, height) == (32, 32)
    pixels = [row[index:index + 4] for row in rows for index in range(0, len(row), 4)]
    assert all(pixel[:3] == b"\xff\xff\xff" for pixel in pixels)
    assert {pixel[3] for pixel in pixels} >= {0, 255}


def test_each_server_url_gets_its_own_stable_app_id(tmp_path):
    _, base = make_repo(tmp_path)

    def app_id(url: str, out: str) -> str:
        builder.build(tmp_path / out, base=base, cowork_urls=[url])
        return json.loads(read(tmp_path / out / "ess-alpha-cowork-1.2.0.zip")["manifest.json"])["id"]

    first = app_id(URL, "one")
    assert app_id(URL.replace("maker-8765", "MAKER-8765"), "two") == first
    assert app_id("https://other-8765.app.github.dev/mcp", "three") != first


@pytest.mark.parametrize("url", [
    "http://maker-8765.app.github.dev/mcp",
    "https://localhost:8765/mcp",
    "https://127.0.0.1:8765/mcp",
    "https://10.1.2.3/mcp",
    "https://maker-8765.app.github.dev",
    "https://maker-8765.app.github.dev/mcp?debug=1",
    "https://user:pass@maker-8765.app.github.dev/mcp",
])
def test_a_cowork_url_must_be_a_public_https_connector_url(tmp_path, url):
    _, base = make_repo(tmp_path)

    [problem] = problems(base, tmp_path / "out", cowork_urls=[url])

    assert problem.startswith("ess-alpha: ") and ("connector URL" in problem or "can't reach" in problem)


def test_a_cowork_url_names_its_plugin_when_more_than_one_can_have_a_package(tmp_path):
    _, base = make_repo(tmp_path, {"alpha": True, "beta": True, "gamma": False})

    assert problems(base, tmp_path / "out", cowork_urls=[URL]) == [
        "Name the plugin with --cowork-mcp-url PLUGIN=URL. Plugins with a Cowork package: ess-alpha, ess-beta.",
    ]
    assert problems(base, tmp_path / "out", cowork_urls=[f"gamma={URL}"]) == [
        "--cowork-mcp-url names 'gamma', which has no Cowork package (COWORK in its package.py).",
    ]
    written = builder.build(tmp_path / "out", base=base, cowork_urls=[f"beta={URL}"])
    assert [path.name for path in written if "-cowork-" in path.name] == ["ess-beta-cowork-1.2.0.zip"]


def test_cowork_rejects_skills_it_cannot_load(tmp_path):
    _, base = make_repo(tmp_path)
    write(base / "alpha" / "skills" / "Bad_Skill" / "SKILL.md", skill("bad-skill"))
    write(base / "alpha" / "skills" / "long-skill" / "SKILL.md", skill("long-skill", "x" * 1025))
    write(base / "alpha" / "skills" / "alpha-skill" / "references" / "notes#1.md", "notes\n")

    assert problems(base, tmp_path / "out", cowork_urls=[URL]) == [
        "alpha: skills/Bad_Skill/SKILL.md name must be the folder name in kebab-case, not 'bad-skill'.",
        "alpha: skills/alpha-skill/references/notes#1.md has a file name Cowork doesn't accept.",
        "alpha: skills/long-skill/SKILL.md needs a description of 1 to 1024 characters.",
    ]
    builder.build(tmp_path / "plain", base=base)


def test_the_command_line_reports_problems_without_writing(tmp_path, capsys):
    assert builder.main(["--out", str(tmp_path / "out"), "--cowork-mcp-url", "http://example.test/mcp"]) == 1

    assert "Build failed:" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_build_without_a_server_url_says_how_to_add_the_cowork_package(tmp_path, capsys):
    _, several = make_repo(tmp_path / "several", {"alpha": True, "beta": True, "gamma": False})
    _, none = make_repo(tmp_path / "none", {"gamma": False})

    assert builder.cowork_hint(several) == (
        "No Cowork package was built for ess-alpha, ess-beta. Its connector points at your own server, so build it "
        "with that server's Connector URL: --cowork-mcp-url PLUGIN=https://<tunnel>-8765.<region>.devtunnels.ms/<server>/mcp"
    )
    assert builder.cowork_hint(none) is None

    assert builder.main(["--out", str(tmp_path / "plain")]) == 0
    assert "No Cowork package was built for ess-starter-package-upgrades." in capsys.readouterr().err
    assert not list((tmp_path / "plain").glob("*-cowork-*.zip"))

    assert builder.main(["--out", str(tmp_path / "cowork"), "--cowork-mcp-url", URL]) == 0
    assert "No Cowork package" not in capsys.readouterr().err
    assert len(list((tmp_path / "cowork").glob("*-cowork-*.zip"))) == 1
