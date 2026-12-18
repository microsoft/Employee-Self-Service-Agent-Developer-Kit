# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Archive the canonical plugin with the shared builder and exercise it outside the repository."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from tests.scripts.starter_package_upgrade_samples import live_components, preview_payload

ROOT = Path(__file__).resolve().parents[2]
PLUGINS = ROOT / "solutions" / "ess-maker-plugins"
PLUGIN = PLUGINS / "starter-package-upgrades"
spec = importlib.util.spec_from_file_location("ess_plugin_builder", PLUGINS / "scripts" / "build.py")
assert spec and spec.loader
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
COWORK_URL = "https://maker-codespace-8765.app.github.dev/mcp"


def this_plugin():
    return next(plugin for plugin in builder.discover() if plugin.root == PLUGIN)


def plugin_archive(out: Path) -> Path:
    plugin = this_plugin()
    return out / f"{plugin.name}-{plugin.version}.zip"


def extract(tmp_path):
    builder.build(tmp_path / "out")
    archive = plugin_archive(tmp_path / "out")
    installed = tmp_path / "unrelated folder" / "plugin"
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(installed)
    return archive, installed


def test_archive_matches_canonical_files_and_is_deterministic(tmp_path):
    archive, _ = extract(tmp_path)
    with zipfile.ZipFile(archive) as bundle:
        packed = {item.filename: bundle.read(item) for item in bundle.infolist()}
        assert {item.date_time for item in bundle.infolist()} == {builder.ZIP_TIME}
    assert packed == builder.plugin_files(this_plugin())
    builder.build(tmp_path / "second")
    assert archive.read_bytes() == plugin_archive(tmp_path / "second").read_bytes()
    assert "plugin.json" in packed
    assert "server/starter_package_upgrades/connection.py" in packed
    assert "server/starter_package_upgrades/remote/connections.py" in packed
    assert not any(name.startswith(("app/", "dist/")) or name == "package.py" for name in packed)
    assert not any("ess-maker-skills" in name or "node_modules" in name or ".local/" in name for name in packed)
    assert not any(b"ess-maker-skills" in content for content in packed.values())
    assert not any(name.endswith((".sqlite3", ".bin", ".pyc")) for name in packed)


def test_build_refuses_a_review_app_built_from_older_sources(tmp_path):
    copy = tmp_path / "plugin"
    shutil.copytree(PLUGIN / "app", copy / "app", ignore=shutil.ignore_patterns("node_modules"))
    (copy / "server" / "ui").mkdir(parents=True)
    shutil.copyfile(PLUGIN / "server" / "ui" / "merge-review.html", copy / "server" / "ui" / "merge-review.html")
    check = this_plugin().hook.check
    check(copy)

    source = copy / "app" / "src" / "model" / "constants.ts"
    source.write_text(source.read_text(encoding="utf-8") + "\n// Edited after the last build.\n", encoding="utf-8")

    with pytest.raises(ValueError, match="out of date"):
        check(copy)


def test_maker_kit_workspace_gates_the_bundled_plugin_without_a_second_provider():
    kit = ROOT / "solutions" / "ess-maker-skills"
    settings = json.loads((kit / ".github" / "copilot" / "settings.json").read_text())
    catalog = json.loads((ROOT / ".github" / "plugin" / "marketplace.json").read_text())
    name = json.loads((PLUGIN / "plugin.json").read_text())["name"]
    assert settings["enabledPlugins"] == {f"{name}@{catalog['name']}": False}
    profile = json.loads((ROOT / "tools" / "ess-maker-profile" / "extension" / "package.json").read_text())
    assert profile["contributes"]["chatPlugins"] == [{
        "path": "./plugins/starter-package-upgrades",
        "when": "isWorkspaceTrusted && essMaker.starterPackagePluginReady",
    }]
    # Copilot loads a declared marketplace from GitHub, which can't browse a catalog
    # the branch hasn't published; the opt-out alone keeps a marketplace copy off.
    assert "extraKnownMarketplaces" not in settings
    defaults = json.loads((kit / ".vscode" / "mcp.defaults.json").read_text())
    assert not set(defaults["servers"]) & set(json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"])


def test_host_manifests_and_catalogs_reference_the_same_actual_plugin():
    manifest = json.loads((PLUGIN / "plugin.json").read_text())
    for overlay in (PLUGIN / ".claude-plugin" / "plugin.json", PLUGIN / "agency.json"):
        data = json.loads(overlay.read_text())
        assert (data["name"], data["version"]) == (manifest["name"], manifest["version"])
    assert (PLUGIN / manifest["extensions"]["com.openai"]["onboardingSkill"]).is_file()
    for catalog in (ROOT / ".github" / "plugin" / "marketplace.json", ROOT / ".claude-plugin" / "marketplace.json"):
        entry = next(item for item in json.loads(catalog.read_text())["plugins"] if item["name"] == manifest["name"])
        assert (ROOT / entry["source"]).resolve() == PLUGIN
        assert entry["version"] == manifest["version"]
    codex = json.loads((ROOT / ".agents" / "plugins" / "marketplace.json").read_text())
    entry = next(item for item in codex["plugins"] if item["name"] == manifest["name"])
    assert (ROOT / entry["source"]["path"]).resolve() == PLUGIN
    assert {entry["policy"]["installation"], entry["policy"]["authentication"]} == {"AVAILABLE", "ON_INSTALL"}
    for name, variable in (("mcp.json", "${PLUGIN_ROOT}"), (".mcp.json", "${CLAUDE_PLUGIN_ROOT}")):
        server = json.loads((PLUGIN / name).read_text())["mcpServers"]["ess-starter-package-upgrades"]
        assert server["command"] == "uv"
        assert server["args"][-1] == f"{variable}/server/server.py"
        assert "env" not in server and "cwd" not in server


def test_uv_and_pip_install_the_same_dependencies_without_compiling_cryptography():
    import re
    import tomllib

    from packaging.requirements import Requirement

    source = (PLUGIN / "server" / "server.py").read_text(encoding="utf-8")
    block = re.search(r"^# /// script$\s(?P<content>(^#(| .*)$\s)+)^# ///$", source, re.MULTILINE)
    assert block, "server.py has no PEP 723 script metadata"
    script = tomllib.loads("".join(line[2:] if line.startswith("# ") else line[1:]
                                   for line in block["content"].splitlines(keepends=True)))
    lines = [line.strip() for line in (PLUGIN / "server" / "requirements.txt").read_text().splitlines()]
    pinned = [line for line in lines if line and not line.startswith(("#", "-"))]

    assert {str(Requirement(item)) for item in script["dependencies"]} == {str(Requirement(item)) for item in pinned}
    # cryptography ships no Windows ARM64 wheel for 47 to 50; a source build needs Rust and fails.
    assert "cryptography" in script["tool"]["uv"]["no-build-package"]
    assert "--only-binary=cryptography" in lines


def test_marketplace_zip_carries_every_plugin_with_the_repository_catalogs(tmp_path):
    builder.build(tmp_path / "out")
    archive = tmp_path / "out" / builder.MARKETPLACE_ARCHIVE
    root = tmp_path / "marketplace"
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(root)
    plugin = this_plugin()
    installed = root / "plugins" / plugin.name
    assert {path.relative_to(installed).as_posix(): path.read_bytes() for path in installed.rglob("*") if path.is_file()} \
        == builder.plugin_files(plugin)
    for catalog in builder.CATALOGS:
        expected = json.loads((ROOT / catalog).read_text())
        packed = json.loads((root / catalog).read_text())
        assert packed["name"] == builder.MARKETPLACE
        for listed, original in zip(packed["plugins"], expected["plugins"]):
            source = listed["source"]["path"] if isinstance(listed["source"], dict) else listed["source"]
            assert source == f"./plugins/{original['name']}"
            assert (root / source / "plugin.json").is_file()
            listed["source"] = original["source"]
        assert packed == expected


def test_cowork_package_serves_this_plugin_from_the_makers_server(tmp_path):
    builder.build(tmp_path / "out", cowork_urls=[COWORK_URL])
    plugin = this_plugin()
    with zipfile.ZipFile(tmp_path / "out" / f"{plugin.name}-cowork-{plugin.version}.zip") as bundle:
        files = {item.filename: bundle.read(item) for item in bundle.infolist()}
    manifest = json.loads(files["manifest.json"])
    [connector] = manifest["agentConnectors"]
    assert connector["id"] == next(iter(json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"]))
    assert connector["toolSource"] == {
        "remoteMcpServer": {"mcpServerUrl": COWORK_URL, "authorization": {"type": "None"}},
    }
    skills = sorted(path.parent.name for path in (PLUGIN / "skills").glob("*/SKILL.md"))
    assert manifest["agentSkills"] == [{"folder": f"./skills/{name}"} for name in skills]
    assert {name: content for name, content in files.items() if name.startswith("skills/")} == {
        name: content for name, content in builder.plugin_files(plugin).items() if name.startswith("skills/")
    }
    assert set(files) - {name for name in files if name.startswith("skills/")} == {
        "manifest.json", "color.png", "outline.png",
    }
    assert (manifest["manifestVersion"], manifest["version"]) == ("1.29", plugin.version)
    assert len(manifest["name"]["short"]) <= 30 and len(manifest["description"]["short"]) <= 80

def test_extracted_zip_cli_runs_without_pythonpath_or_a_repository(tmp_path):
    _, installed = extract(tmp_path)
    env = {**os.environ, "ESS_UPGRADE_DATA_DIR": str(tmp_path / "private"), "PYTHONPATH": "nonexistent"}
    completed = subprocess.run(
        [sys.executable, "-E", "-P", str(installed / "server" / "server.py"), "--cli", "connection"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30, check=True,
    )
    assert json.loads(completed.stdout)["status"] == "not_connected"
    assert not (installed / ".local").exists()


def test_extracted_zip_can_edit_structured_instructions_without_an_adk_checkout(tmp_path):
    _, installed = extract(tmp_path)
    script = """
import json, sys
sys.path.insert(0, sys.argv[1])
from starter_package_upgrades.contract import parse_preview
from starter_package_upgrades.documents import build_documents, parse_merge, public_document
preview, live = json.load(sys.stdin)
documents = build_documents(parse_preview(preview), live)
doc = next(d for d in documents if d["kind"] == "instructions")
text = public_document(doc)["template"]
assert "{System.User.DisplayName}" in text
assert parse_merge(doc, text) == doc["templateContent"]
"""
    result = subprocess.run(
        [sys.executable, "-E", "-P", "-c", script, str(installed / "server")],
        input=json.dumps([preview_payload(), live_components()]), cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_extracted_zip_real_stdio_protocol_without_sign_in(tmp_path):
    _, installed = extract(tmp_path)

    async def probe():
        params = StdioServerParameters(
            command=sys.executable, args=["-E", "-P", str(installed / "server" / "server.py")],
            cwd=str(tmp_path), env={"ESS_UPGRADE_DATA_DIR": str(tmp_path / "state")},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            assert len(names) == 13 and "apply_starter_package_upgrade" not in names
            assert "parse_starter_package_merge" in names
            assert "suggest_starter_package_merge" in names
            resource = (await client.list_resources()).resources[0]
            assert resource.mimeType == "text/html;profile=mcp-app"
            assert "<!doctype html>" in (await client.read_resource(resource.uri)).contents[0].text
            status = await client.call_tool("get_upgrade_connection")
            assert status.structuredContent["status"] == "not_connected"
            opened = await client.call_tool("open_starter_package_upgrade")
            assert opened.isError
            assert opened.structuredContent["error"]["code"] == "connection_required"

    asyncio.run(asyncio.wait_for(probe(), timeout=30))


def test_extracted_zip_clean_review_apply_reconcile_with_fake_transport(tmp_path):
    _, installed = extract(tmp_path)
    inputs = {
        "components": live_components(), "before": preview_payload(conflicts=[], clean=[]),
        "after": preview_payload(conflicts=[], clean=[], update=False, current="rev-2"),
    }
    input_file = tmp_path / "synthetic.json"
    input_file.write_text(json.dumps(inputs))
    script = """
import importlib.abc, json, pathlib, sys
class NoADK(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *args):
        if fullname in {"agentbuilder", "setup_existing_da", "workspace_state", "agent_instructions",
                        "topic_authoring", "minimalbot_evaluation", "object_model_converter"}:
            raise AssertionError("ADK import: " + fullname)
sys.meta_path.insert(0, NoADK())
sys.path.insert(0, sys.argv[1])
from starter_package_upgrades.api import ApplyOutcome
from starter_package_upgrades.service import UpgradeService
from starter_package_upgrades.errors import UpgradeError
data = json.loads(pathlib.Path(sys.argv[2]).read_text())
target = {"environment": {"id": "env", "tenantId": "tenant", "ring": "prod"},
          "agent": {"id": "33333333-3333-4333-8333-333333333333", "schemaName": "ess", "realm": "dev"}}
class Backend:
    calls = 0
    def fetch_components(self, agent_id): return data["components"]
    def connect(self, *args): return self, target, data["components"]
    def preview(self, *args): return data["after"] if self.calls else data["before"]
    def apply_once(self, *args):
        self.calls += 1
        return ApplyOutcome("acknowledged", 200, body={})
b = Backend()
s = UpgradeService(pathlib.Path(sys.argv[3]), connect=b.connect, api=b, apply_available=True)
v = s.open()
r = s.review(v["sessionId"], [])
try: s.apply(r["reviewId"], confirmed=False)
except UpgradeError as e: assert e.code == "confirmation_required"
assert b.calls == 0
assert s.apply(r["reviewId"], confirmed=True)["status"] == "applied"
assert b.calls == 1
try: s.apply(r["reviewId"], confirmed=True)
except UpgradeError: pass
else: raise AssertionError("review was reusable")
assert b.calls == 1
assert all("/setup" not in step for step in s.reconcile().get("nextSteps", []))
print("standalone flow passed")
"""
    result = subprocess.run(
        [sys.executable, "-E", "-P", "-c", script, str(installed / "server"), str(input_file), str(tmp_path / "data")],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "standalone flow passed"
