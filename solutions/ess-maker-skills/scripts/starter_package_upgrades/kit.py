# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Bind the upgrade adapters to one ESS Maker Kit workspace.

In the repository the package runs beside the kit's shared helpers. A plugin
bundle carries only this package, so it binds to the maker's kit and imports
the shared helpers (setup, sign-in, workspace state) from that kit.
"""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
from typing import Iterable
from urllib.parse import unquote, urlparse

from starter_package_upgrades.errors import UpgradeError

KIT_ROOT_ENV = "ESS_MAKER_KIT_ROOT"
KIT_SUBFOLDER = Path("solutions") / "ess-maker-skills"

# The shared kit helpers the upgrade workflow can't run without. The YAML
# converters are optional: without them only manual merges are unavailable.
REQUIRED_HELPERS = {
    "agentbuilder": ("DEFAULT_API_VERSION", "AgentBuilderError", "AgentBuilderHTTPError", "_response_error"),
    "setup_existing_da": ("connect_selected_dev_workspace",),
    "agent_instructions": ("_active_agent_folder",),
    "workspace_state": ("inspect_pending_changes",),
    "minimalbot_evaluation": ("_without_server_generated_fields",),
}

_OPEN_KIT = (
    "Open the ESS Maker Kit folder (solutions/ess-maker-skills) as your workspace, "
    f"or set {KIT_ROOT_ENV} to that folder."
)


def is_kit(path: Path) -> bool:
    return (path / "scripts" / "setup_existing_da.py").is_file() and (path / "src" / "skills").is_dir()


def kit_at(path: Path) -> Path | None:
    """Return the kit at path, or the kit inside a repository checkout at path."""
    for candidate in (path, path / KIT_SUBFOLDER):
        if is_kit(candidate):
            return candidate.resolve()
    return None


def path_from_file_uri(uri: str) -> Path | None:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    path = unquote(parsed.path)
    if len(path) > 2 and path[0] == "/" and path[2] == ":" and path[1].isalpha():
        path = path[1:]
    if parsed.netloc and parsed.netloc != "localhost":
        path = f"//{parsed.netloc}{path}"
    return Path(path) if path else None


def resolve_kit_root(
    configured: str | Path | None,
    *,
    preferred: Path | None = None,
    roots: Iterable[Path] = (),
    cwd: Path | None = None,
) -> Path:
    """Choose the kit: the configured path, then the preferred kit, the client's roots, and cwd.

    A configured path that isn't a kit is an error rather than a silent fallback,
    and more than one kit among the client's roots is ambiguous.
    """
    if configured is not None and str(configured).strip():
        root = kit_at(Path(str(configured).strip()).expanduser())
        if root is None:
            raise UpgradeError(
                "workspace_required",
                f"{configured} isn't an ESS Maker Kit folder (solutions/ess-maker-skills). {_OPEN_KIT}",
            )
        return root
    if preferred is not None and (root := kit_at(preferred)) is not None:
        return root
    found: list[Path] = []
    for candidate in roots:
        root = kit_at(candidate)
        if root is not None and root not in found:
            found.append(root)
    if len(found) > 1:
        raise UpgradeError(
            "workspace_required",
            f"More than one ESS Maker Kit is open. Set {KIT_ROOT_ENV} to the one to upgrade.",
        )
    if found:
        return found[0]
    if cwd is not None and (root := kit_at(cwd)) is not None:
        return root
    raise UpgradeError("workspace_required", f"No ESS Maker Kit workspace was found. {_OPEN_KIT}")


def use_kit_helpers(root: Path) -> None:
    """Make the kit's shared helpers importable without shadowing this package."""
    scripts = str(root / "scripts")
    if scripts not in sys.path:
        sys.path.append(scripts)


def check_kit_helpers() -> None:
    missing = []
    for module_name, names in REQUIRED_HELPERS.items():
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name and exc.name != module_name:
                raise UpgradeError(
                    "dependencies_missing",
                    f"The Python package '{exc.name}' isn't installed for this Python. Install the Maker Kit "
                    "requirements (scripts/requirements.txt) and the upgrade server's requirements.txt.",
                    details={"package": exc.name},
                ) from exc
            missing.append(module_name)
            continue
        missing.extend(f"{module_name}.{name}" for name in names if not hasattr(module, name))
    if missing:
        raise UpgradeError(
            "kit_incompatible",
            "This ESS Maker Kit version doesn't include what starter package upgrades need "
            f"({', '.join(missing)}). Update the Maker Kit to the latest version.",
            details={"missing": missing},
        )
