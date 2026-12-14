# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Stable per-user storage, independent of host, checkout and plugin version.

In GitHub Codespaces the default lives under /workspaces, outside the checkout,
because a rebuild clears the home folder. The stdio server, CLI and serve mode
all resolve the same folder, so the terminal and every host share one state.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import shutil
import sys

from starter_package_upgrades.errors import UpgradeError

_context_root: ContextVar[Path | None] = ContextVar("upgrade_data_root", default=None)
FOLDER_NAME = "ess-starter-package-upgrades"
CODESPACES_WORKSPACES = Path("/workspaces")
_storage_notice: str | None = None


@contextmanager
def using_data_root(root: Path):
    token = _context_root.set(root)
    try:
        yield
    finally:
        _context_root.reset(token)


def _platform_default() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / FOLDER_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / FOLDER_NAME
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / FOLDER_NAME


def _codespaces_default() -> Path | None:
    """The persistent Codespaces folder, after a one-time move of the old home-folder state."""
    global _storage_notice
    if os.environ.get("CODESPACES", "").strip().casefold() != "true":
        return None
    workspaces = CODESPACES_WORKSPACES
    if not workspaces.is_dir() or not os.access(workspaces, os.W_OK):
        _storage_notice = "state_not_persistent"
        return None
    target = workspaces / f".{FOLDER_NAME}"
    legacy = _platform_default()
    if legacy.is_dir() and legacy.resolve() != target.resolve():
        if target.exists():
            # Never merge: two attempt markers for one agent would be ambiguous.
            raise UpgradeError(
                "storage_unavailable",
                "Upgrade state exists in both the home and persistent directories. "
                "Stop all upgrade servers, preserve both directories, and reconcile pending "
                "attempts before retiring either one. Do not retry an uncertain apply.",
            )
        else:
            staging = workspaces / f".{FOLDER_NAME}.migrating"
            try:
                shutil.rmtree(staging, ignore_errors=True)
                shutil.copytree(legacy, staging)
                staging.rename(target)
            except OSError:
                shutil.rmtree(staging, ignore_errors=True)
                _storage_notice = "state_not_persistent"
                return legacy
            shutil.rmtree(legacy, ignore_errors=True)
    return target


def storage_notice() -> str | None:
    """state_not_persistent after data_root() fell back to the Codespaces home folder."""
    return _storage_notice


def data_root(configured: Path | None = None) -> Path:
    override = configured or _context_root.get() or os.environ.get("ESS_UPGRADE_DATA_DIR")
    if override:
        root = Path(override).expanduser().resolve()
    else:
        root = _codespaces_default() or _platform_default()
    root = root.resolve()
    plugin = Path(__file__).resolve().parents[2]
    if root == plugin or plugin in root.parents:
        raise UpgradeError("storage_unavailable", "Choose a data directory outside the plugin installation.")
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            root.chmod(0o700)
    except OSError as exc:
        raise UpgradeError("storage_unavailable", "The private upgrade data directory isn't writable.") from exc
    return root
