# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Build every ESS maker plugin into dist/.

    python scripts/build.py                          every plugin, the marketplace, and SHA256SUMS
    python scripts/build.py --cowork-mcp-url URL     also a Microsoft 365 Copilot Cowork package

A plugin is a direct subfolder of solutions/ess-maker-plugins with a plugin.json. Its
archive holds the host manifests, agents/, commands/, hooks/, server/, skills/ and
reverse-domain client-extension folders; development folders such as app/ never ship. An optional package.py in the
plugin declares REQUIRED files, a check(root) function, and COWORK package details.

The marketplace archive holds every plugin with this repository's own catalogs, so it
matches `marketplace add` of the repository. A Cowork package is a Microsoft 365 app
package (manifest.json, icons and skills) whose connector points at one maker's server,
so it's built only on request. Everything is checked before anything is written.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import ipaddress
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
from types import ModuleType
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import urlsplit, urlunsplit
import uuid
import zipfile
import zlib

HERE = Path(__file__).resolve().parents[1]
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
MARKETPLACE = "ess-maker-plugins"
MARKETPLACE_ARCHIVE = f"{MARKETPLACE}-marketplace.zip"
SUMS = "SHA256SUMS"
CATALOGS = (".github/plugin/marketplace.json", ".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json")
MANIFESTS = ("plugin.json", "mcp.json", ".mcp.json", ".claude-plugin/plugin.json", "agency.json", "README.md", "LICENSE")
OVERLAYS = (".claude-plugin/plugin.json", "agency.json")
CONTENT = ("agents", "commands", "hooks", "server", "skills")
SUFFIXES = frozenset({
    ".config", ".csproj", ".css", ".html", ".js", ".json", ".lock", ".md", ".mjs", ".png", ".ps1", ".py", ".sh",
    ".svg", ".toml", ".txt", ".yaml", ".yml",
})
SKIPPED = frozenset({"__pycache__", "bin", "node_modules", "obj"})
KEBAB = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
PLUGIN_NAME = re.compile(r"(?!.*(?:--|\.\.))[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?")
CLIENT_NAMESPACE = re.compile(r"[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)+")
SEMVER = re.compile(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?")

COWORK_MANIFEST_VERSION = "1.29"
COWORK_SCHEMA = f"https://developer.microsoft.com/json-schemas/teams/v{COWORK_MANIFEST_VERSION}/MicrosoftTeams.schema.json"
# Each maker's package gets its own stable app id: the same plugin and URL always give the same id.
COWORK_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://github.com/microsoft/Employee-Self-Service-Agent-Developer-Kit#cowork")
COWORK_FIELDS = {
    "shortName": 30, "fullName": 100, "shortDescription": 80, "fullDescription": 4000,
    "accentColor": 7, "privacyUrl": 2048, "termsOfUseUrl": 2048,
}
COWORK_CONNECTOR_FIELDS = {"id": 64, "displayName": 128, "description": 4000}
SKILL_LIMITS = {"skills": 20, "companions": 20, "file": 5 * 1024 * 1024, "total": 10 * 1024 * 1024}
SAFE_NAME = re.compile(r"[A-Za-z0-9 _.!-]+")
RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))})


class BuildError(Exception):
    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = list(problems)


class Plugin:
    def __init__(self, root: Path, name: str, version: str, manifest: dict[str, Any], hook: ModuleType | None) -> None:
        self.root = root
        self.name = name
        self.version = version
        self.manifest = manifest
        self.hook = hook

    @property
    def folder(self) -> str:
        return self.root.name

    @property
    def cowork(self) -> dict[str, Any] | None:
        return getattr(self.hook, "COWORK", None)


# ----- discovery and checks -------------------------------------------------


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _hook(root: Path) -> ModuleType | None:
    path = root / "package.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(f"_ess_plugin_{root.name.replace('-', '_')}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def discover(base: Path = HERE) -> list[Plugin]:
    plugins = []
    for root in sorted(path for path in base.iterdir() if path.is_dir() and not path.name.startswith(".")):
        if (root / "plugin.json").is_file():
            manifest = _json(root / "plugin.json")
            plugins.append(Plugin(root, str(manifest.get("name", "")), str(manifest.get("version", "")), manifest,
                                  _hook(root)))
    return plugins


def check_plugin(plugin: Plugin) -> list[str]:
    problems = []
    label = plugin.folder
    if not PLUGIN_NAME.fullmatch(plugin.name):
        problems.append(f"{label}: plugin.json needs an Agent Plugins 1.0 name, not {plugin.name!r}.")
    if not SEMVER.fullmatch(plugin.version):
        problems.append(f"{label}: plugin.json needs a semantic version, not {plugin.version!r}.")
    for overlay in OVERLAYS:
        path = plugin.root / overlay
        if path.is_file():
            data = _json(path)
            if (data.get("name"), data.get("version")) != (plugin.name, plugin.version):
                problems.append(
                    f"{label}: {overlay} says {data.get('name')} {data.get('version')}, "
                    f"but plugin.json says {plugin.name} {plugin.version}."
                )
    missing = [name for name in getattr(plugin.hook, "REQUIRED", ()) if not (plugin.root / name).is_file()]
    problems.extend(f"{label}: missing {name}." for name in missing)
    check: Callable[[Path], None] | None = getattr(plugin.hook, "check", None)
    if check is not None and not missing:
        try:
            check(plugin.root)
        except (OSError, ValueError) as error:
            problems.append(f"{label}: {error}")
    return problems


def _source(entry: dict[str, Any]) -> str | None:
    source = entry.get("source")
    return source.get("path") if isinstance(source, dict) else source


def check_catalogs(plugins: Sequence[Plugin], repo: Path) -> list[str]:
    problems = []
    by_root = {plugin.root.resolve(): plugin for plugin in plugins}
    for catalog in CATALOGS:
        path = repo / catalog
        if not path.is_file():
            problems.append(f"{catalog} is missing.")
            continue
        listed = set()
        for entry in _json(path).get("plugins", []):
            source = _source(entry)
            plugin = by_root.get((repo / source).resolve()) if isinstance(source, str) else None
            if plugin is None:
                problems.append(f"{catalog} lists {entry.get('name')} at {source}, but there's no plugin there.")
                continue
            listed.add(plugin.name)
            if entry.get("name") != plugin.name:
                problems.append(f"{catalog} calls {plugin.folder} {entry.get('name')}, but it's {plugin.name}.")
            if "version" in entry and entry["version"] != plugin.version:
                problems.append(f"{catalog} lists {plugin.name} {entry['version']}, but plugin.json says {plugin.version}.")
        problems.extend(f"{catalog} doesn't list {plugin.name}." for plugin in plugins if plugin.name not in listed)
    return problems


# ----- archive contents -----------------------------------------------------


def _ships(relative: Path) -> bool:
    return (
        relative.suffix in SUFFIXES
        and not SKIPPED.intersection(relative.parts)
        and not any(part.startswith(".") for part in relative.parts)
    )


def plugin_files(plugin: Plugin) -> dict[str, bytes]:
    paths = [plugin.root / name for name in MANIFESTS if (plugin.root / name).is_file()]
    folders = [*CONTENT, *(path.name for path in plugin.root.iterdir()
                          if path.is_dir() and CLIENT_NAMESPACE.fullmatch(path.name))]
    for folder in folders:
        directory = plugin.root / folder
        if directory.is_dir():
            paths.extend(path for path in directory.rglob("*")
                         if path.is_file() and _ships(path.relative_to(plugin.root)))
    root = plugin.root.resolve()
    for path in paths:
        if not path.resolve().is_relative_to(root):
            raise BuildError([f"{plugin.folder}: {path.relative_to(plugin.root)} resolves outside the plugin."])
    return {path.relative_to(plugin.root).as_posix(): path.read_bytes() for path in sorted(set(paths))}


def _encode(value: Any) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def marketplace_files(plugins: Sequence[Plugin], repo: Path) -> dict[str, bytes]:
    by_root = {plugin.root.resolve(): plugin for plugin in plugins}
    files = {}
    for catalog in CATALOGS:
        data = copy.deepcopy(_json(repo / catalog))
        for entry in data.get("plugins", []):
            plugin = by_root[(repo / _source(entry)).resolve()]
            local = f"./plugins/{plugin.name}"
            if isinstance(entry["source"], dict):
                entry["source"]["path"] = local
            else:
                entry["source"] = local
        files[catalog] = _encode(data)
    for plugin in plugins:
        files.update({f"plugins/{plugin.name}/{name}": content for name, content in plugin_files(plugin).items()})
    return files


# ----- Cowork package ---------------------------------------------------------


def cowork_url(value: str) -> str:
    parts = urlsplit(value.strip())
    host = parts.hostname or ""
    if (
        parts.scheme.casefold() != "https" or not host or parts.username or parts.password
        or parts.query or parts.fragment or parts.path in ("", "/") or len(value) > 2048
    ):
        raise ValueError(
            f"{value!r} isn't a connector URL. Use the https Connector URL the server prints, "
            "such as https://<tunnel>-8765.<region>.devtunnels.ms/starter-package-upgrades/mcp."
        )
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        local = host.casefold() == "localhost" or host.casefold().endswith(".localhost")
    else:
        local = address.is_loopback or address.is_private or address.is_link_local
    if local:
        raise ValueError(f"Cowork can't reach {host}. Use the server's public https URL.")
    return urlunsplit(("https", parts.netloc.casefold(), parts.path, "", ""))


def _frontmatter(text: str) -> dict[str, str] | None:
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    end = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if end is None:
        return None
    fields: dict[str, str] = {}
    key = None
    for line in lines[1:end]:
        match = re.match(r"([A-Za-z][\w-]*):\s*(.*)$", line)
        if match and not line[:1].isspace():
            key, value = match.group(1), match.group(2).strip()
            fields[key] = "" if value in (">", ">-", ">+", "|", "|-", "|+") else value.strip("'\"")
        elif key and line.strip():
            fields[key] = f"{fields[key]} {line.strip()}".strip()
    return fields


def _skill_problems(label: str, skill: str, files: dict[str, bytes]) -> list[str]:
    where = f"{label}: skills/{skill}"
    text = files.get(f"skills/{skill}/SKILL.md")
    if text is None:
        return [f"{where} has no SKILL.md."]
    fields = _frontmatter(text.decode("utf-8", "replace"))
    if fields is None:
        return [f"{where}/SKILL.md needs YAML frontmatter between --- lines."]
    problems = []
    name = fields.get("name", "")
    if name != skill or not KEBAB.fullmatch(name) or len(name) > 64:
        problems.append(f"{where}/SKILL.md name must be the folder name in kebab-case, not {name!r}.")
    if not 1 <= len(fields.get("description", "")) <= 1024:
        problems.append(f"{where}/SKILL.md needs a description of 1 to 1024 characters.")
    prefix = f"skills/{skill}/"
    companions = {name[len(prefix):]: content for name, content in files.items()
                  if name.startswith(prefix) and name != f"{prefix}SKILL.md"}
    if len(companions) > SKILL_LIMITS["companions"]:
        problems.append(f"{where} has {len(companions)} companion files; Cowork allows {SKILL_LIMITS['companions']}.")
    if sum(len(content) for content in companions.values()) > SKILL_LIMITS["total"]:
        problems.append(f"{where} companion files exceed 10 MB in total.")
    for name, content in companions.items():
        segments = name.split("/")
        if len(content) > SKILL_LIMITS["file"]:
            problems.append(f"{where}/{name} is larger than 5 MB.")
        if any(not SAFE_NAME.fullmatch(part) or part.startswith(".") or part.split(".")[0].upper() in RESERVED
               for part in segments):
            problems.append(f"{where}/{name} has a file name Cowork doesn't accept.")
    return problems


def _cowork_problems(plugin: Plugin) -> list[str]:
    meta = plugin.cowork or {}
    label = plugin.folder
    problems = []
    for key, limit in COWORK_FIELDS.items():
        value = meta.get(key)
        if not isinstance(value, str) or not 1 <= len(value) <= limit:
            problems.append(f"{label}: COWORK {key} needs 1 to {limit} characters.")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(meta.get("accentColor", ""))):
        problems.append(f"{label}: COWORK accentColor must look like #0F6CBD.")
    for key in ("privacyUrl", "termsOfUseUrl"):
        if not str(meta.get(key, "")).startswith("https://"):
            problems.append(f"{label}: COWORK {key} must be an https URL.")
    connector = meta.get("connector") if isinstance(meta.get("connector"), dict) else {}
    for key, limit in COWORK_CONNECTOR_FIELDS.items():
        value = connector.get(key)
        if not isinstance(value, str) or not 1 <= len(value) <= limit:
            problems.append(f"{label}: COWORK connector {key} needs 1 to {limit} characters.")
    author = plugin.manifest.get("author") or {}
    if not 1 <= len(str(author.get("name", ""))) <= 32:
        problems.append(f"{label}: plugin.json author.name needs 1 to 32 characters for Cowork.")
    if not str(plugin.manifest.get("homepage") or author.get("url") or "").startswith("https://"):
        problems.append(f"{label}: plugin.json needs an https homepage for Cowork.")
    return problems


def _skills(files: dict[str, bytes]) -> list[str]:
    return sorted({name.split("/")[1] for name in files if name.startswith("skills/") and name.count("/") >= 2})


def cowork_manifest(plugin: Plugin, url: str, skills: Sequence[str]) -> dict[str, Any]:
    meta = plugin.cowork or {}
    author = plugin.manifest.get("author") or {}
    connector = meta["connector"]
    manifest: dict[str, Any] = {
        "$schema": COWORK_SCHEMA,
        "manifestVersion": COWORK_MANIFEST_VERSION,
        "version": plugin.version,
        "id": str(uuid.uuid5(COWORK_NAMESPACE, f"{plugin.name}\n{url}")),
        "developer": {
            "name": author["name"],
            "websiteUrl": plugin.manifest.get("homepage") or author["url"],
            "privacyUrl": meta["privacyUrl"],
            "termsOfUseUrl": meta["termsOfUseUrl"],
        },
        "name": {"short": meta["shortName"], "full": meta["fullName"]},
        "description": {"short": meta["shortDescription"], "full": meta["fullDescription"]},
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": meta["accentColor"],
    }
    if skills:
        manifest["agentSkills"] = [{"folder": f"./skills/{skill}"} for skill in skills]
    manifest["agentConnectors"] = [{
        "id": connector["id"],
        "displayName": connector["displayName"],
        "description": connector["description"],
        "toolSource": {"remoteMcpServer": {"mcpServerUrl": url, "authorization": {"type": "None"}}},
    }]
    return manifest


def _png(size: int, pixel: Callable[[float, float], tuple[int, int, int, int]]) -> bytes:
    rows = b"".join(
        b"\x00" + bytes(channel for x in range(size) for channel in pixel((x + 0.5) / size, (y + 0.5) / size))
        for y in range(size)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b"")


def _glyph(x: float, y: float) -> bool:
    """An upward arrow over a base line: the upgrade mark, in a unit square."""
    head = y >= 0.16 and y <= 0.5 and abs(x - 0.5) <= (y - 0.16) * (0.3 / 0.34)
    return head or (0.41 <= x <= 0.59 and 0.48 <= y <= 0.7) or (0.22 <= x <= 0.78 and 0.77 <= y <= 0.85)


def _coverage(x: float, y: float, size: int, scale: float) -> float:
    step = 1 / (size * 4)
    hits = sum(
        _glyph(0.5 + (x + (i - 1.5) * step - 0.5) / scale, 0.5 + (y + (j - 1.5) * step - 0.5) / scale)
        for i in range(4) for j in range(4)
    )
    return hits / 16


def cowork_icons(accent: str) -> dict[str, bytes]:
    red, green, blue = (int(accent[index:index + 2], 16) for index in (1, 3, 5))

    def color(x: float, y: float) -> tuple[int, int, int, int]:
        cover = _coverage(x, y, 192, 0.8)
        return (round(red + (255 - red) * cover), round(green + (255 - green) * cover),
                round(blue + (255 - blue) * cover), 255)

    def outline(x: float, y: float) -> tuple[int, int, int, int]:
        return 255, 255, 255, round(255 * _coverage(x, y, 32, 1.0))

    return {"color.png": _png(192, color), "outline.png": _png(32, outline)}


def cowork_files(plugin: Plugin, url: str) -> dict[str, bytes]:
    shipped = plugin_files(plugin)
    skills = _skills(shipped)
    manifest = cowork_manifest(plugin, url, skills)
    files = {"manifest.json": _encode(manifest), **cowork_icons(manifest["accentColor"])}
    files.update({name: content for name, content in shipped.items() if name.startswith("skills/")})
    return files


def _cowork_targets(plugins: Sequence[Plugin], values: Iterable[str], problems: list[str]) -> list[tuple[Plugin, str]]:
    ready = [plugin for plugin in plugins if plugin.cowork]
    targets: dict[str, tuple[Plugin, str]] = {}
    for value in values:
        name, separator, url = value.partition("=")
        plugin: Plugin | None
        if not separator or "://" in name:
            if len(ready) != 1:
                names = ", ".join(plugin.name for plugin in ready) or "none"
                problems.append(f"Name the plugin with --cowork-mcp-url PLUGIN=URL. Plugins with a Cowork package: {names}.")
                continue
            plugin, url = ready[0], value
        else:
            plugin = next((item for item in plugins if name in (item.name, item.folder)), None)
            if plugin is None or not plugin.cowork:
                problems.append(f"--cowork-mcp-url names {name!r}, which has no Cowork package (COWORK in its package.py).")
                continue
        try:
            url = cowork_url(url)
        except ValueError as error:
            problems.append(f"{plugin.name}: {error}")
            continue
        if plugin.name in targets:
            problems.append(f"{plugin.name} has more than one --cowork-mcp-url.")
            continue
        problems.extend(_cowork_problems(plugin))
        targets[plugin.name] = (plugin, url)
    return list(targets.values())


def cowork_hint(base: Path = HERE) -> str | None:
    """Explain how to build the Cowork packages that a build without --cowork-mcp-url leaves out."""
    ready = [plugin.name for plugin in discover(base) if plugin.cowork]
    if not ready:
        return None
    url = "https://<tunnel>-8765.<region>.devtunnels.ms/<server>/mcp"
    flag = f"--cowork-mcp-url {url}" if len(ready) == 1 else f"--cowork-mcp-url PLUGIN={url}"
    return (
        f"No Cowork package was built for {', '.join(ready)}. Its connector points at your own server, "
        f"so build it with that server's Connector URL: {flag}"
    )


# ----- build ------------------------------------------------------------------


def _write(archive: Path, files: dict[str, bytes]) -> Path:
    partial = archive.with_name(archive.name + ".partial")
    with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name, content in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content)
    partial.replace(archive)
    return archive


def _clean(out: Path, plugins: Sequence[Plugin], keep: set[str]) -> None:
    patterns = [f"{MARKETPLACE}-marketplace*.zip", SUMS]
    for plugin in plugins:
        patterns += [f"{plugin.name}-[0-9]*.zip", f"{plugin.name}-cowork-*.zip"]
    for pattern in patterns:
        for path in [*out.glob(pattern), *out.glob(pattern + ".partial")]:
            if path.name not in keep:
                path.unlink()


def build(
    out: Path = HERE / "dist", *, base: Path = HERE, repo: Path | None = None, cowork_urls: Sequence[str] = (),
) -> list[Path]:
    """Check every plugin, then write its archive, the marketplace, any Cowork packages, and SHA256SUMS."""
    repo = base.parents[1] if repo is None else repo
    plugins = discover(base)
    problems = [] if plugins else [f"No plugins found in {base}."]
    names = [plugin.name for plugin in plugins]
    problems.extend(f"More than one plugin is named {name}." for name in sorted({n for n in names if names.count(n) > 1}))
    for plugin in plugins:
        problems.extend(check_plugin(plugin))
    problems.extend(check_catalogs(plugins, repo))
    targets = _cowork_targets(plugins, cowork_urls, problems)
    archives: dict[str, dict[str, bytes]] = {}
    if not problems:
        for plugin in plugins:
            archives[f"{plugin.name}-{plugin.version}.zip"] = plugin_files(plugin)
        archives[MARKETPLACE_ARCHIVE] = marketplace_files(plugins, repo)
        for plugin, url in targets:
            files = cowork_files(plugin, url)
            for skill in _skills(files):
                problems.extend(_skill_problems(plugin.folder, skill, files))
            if len(_skills(files)) > SKILL_LIMITS["skills"]:
                problems.append(f"{plugin.folder}: Cowork allows {SKILL_LIMITS['skills']} skills per package.")
            archives[f"{plugin.name}-cowork-{plugin.version}.zip"] = files
    if problems:
        raise BuildError(problems)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as temporary:
        stage = Path(temporary)
        written = [_write(stage / name, files) for name, files in archives.items()]
        sums = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(written))
        (stage / SUMS).write_bytes(sums.encode("ascii"))
        # Publish checksums last; consumers reject a partially promoted distribution.
        published = [path.replace(out / path.name) for path in [*written, stage / SUMS]]
    _clean(out, plugins, {path.name for path in published})
    return published


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build.py", description="Build every ESS maker plugin into dist/.")
    parser.add_argument("--out", type=Path, default=HERE / "dist", help="Output folder (default: solutions/ess-maker-plugins/dist/).")
    parser.add_argument(
        "--cowork-mcp-url", action="append", default=[], metavar="[PLUGIN=]URL",
        help="Also build a Cowork package whose connector points at this MCP server URL. Repeat for more plugins.",
    )
    args = parser.parse_args(argv)
    try:
        written = build(args.out.resolve(), cowork_urls=args.cowork_mcp_url)
    except BuildError as error:
        print("Build failed:", file=sys.stderr)
        for problem in error.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    for path in written:
        print(path)
    if any("-cowork-" in path.name for path in written):
        print(
            "\nUpload the -cowork- package in Copilot Cowork (Plugins > Add > Upload) and share it with Only you. "
            "It points at your own server, so don't share it with others.",
            file=sys.stderr,
        )
    elif not args.cowork_mcp_url and (hint := cowork_hint()):
        print(f"\n{hint}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
