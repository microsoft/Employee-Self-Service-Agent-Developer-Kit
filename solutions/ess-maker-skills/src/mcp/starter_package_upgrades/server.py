# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Optional ADK workspace adapter for the independently installable upgrade plugin."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

KIT_ROOT = Path(__file__).resolve().parents[3]
PLUGIN_SERVER = KIT_ROOT.parent / "ess-maker-plugins" / "starter-package-upgrades" / "server"
sys.path.insert(0, str(PLUGIN_SERVER))
sys.path.append(str(KIT_ROOT / "scripts"))

from starter_package_upgrades.errors import UpgradeError  # noqa: E402
from starter_package_upgrades.paths import data_root  # noqa: E402
from starter_package_upgrades.review_store import UpgradeStateError, UpgradeStateStore  # noqa: E402
from starter_package_upgrades.service import UpgradeService  # noqa: E402


def migrate_pending_attempts(kit_root: Path, store: UpgradeStateStore) -> None:
    """Move only unsettled writes; previews/confirmations must be created anew."""
    legacy = kit_root / ".local" / "starter-package-upgrades" / "state.sqlite3"
    if not legacy.is_file() or legacy.resolve() == store.path:
        return
    try:
        with store._connection() as db:
            db.execute("ATTACH DATABASE ? AS legacy", (str(legacy),))
            if not db.execute("SELECT 1 FROM legacy.sqlite_master WHERE name='attempts'").fetchone():
                return
            rows = db.execute("SELECT target, payload FROM legacy.attempts").fetchall()
            for target, payload in rows:
                record = json.loads(payload)
                if not isinstance(record, dict) or not record.get("attemptId"):
                    raise UpgradeError("attempt_migration_required", "A legacy pending attempt is invalid. Reconcile it before continuing.")
                existing = db.execute("SELECT payload FROM attempts WHERE target=?", (target,)).fetchone()
                if existing and json.loads(existing[0]) != record:
                    raise UpgradeError(
                        "attempt_migration_required",
                        "Both the ADK and plugin have pending attempts for this agent. Reconcile them before continuing.",
                    )
                db.execute("INSERT OR IGNORE INTO attempts VALUES (?, ?)", (target, payload))
            db.execute("DELETE FROM legacy.attempts")
    except (sqlite3.Error, UpgradeStateError, ValueError) as exc:
        raise UpgradeError("attempt_migration_required", "Legacy attempt state could not be transferred. Do not retry apply.") from exc


class WorkspaceUpgradeService(UpgradeService):
    def __init__(self, kit_root: Path, root: Path) -> None:
        super().__init__(root)
        self.kit_root = kit_root
        self.selected_target: dict = {}

    def _connect(self):
        migrate_pending_attempts(self.kit_root, self.store)
        result = super()._connect()
        self.selected_target = result[1]
        return result

    def _require_clean_workspace(self) -> None:
        config_file = self.kit_root / ".local" / "config.json"
        if not config_file.exists():
            self._refresh_step = None
            return
        try:
            config = json.loads(config_file.read_text(encoding="utf-8"))
            if not isinstance(config, dict) or not isinstance(config.get("agent"), dict):
                raise ValueError("The workspace configuration is invalid.")
            target = self.selected_target
            if (config.get("agent", {}).get("botId") != target["agent"]["id"]
                    or config.get("environmentId") != target["environment"]["id"]
                    or config["agent"].get("schemaName") != target["agent"]["schemaName"]):
                raise UpgradeError(
                    "workspace_target_mismatch",
                    "The plugin selection differs from the active ADK workspace. Select that target or use the standalone plugin.",
                )
            from agent_instructions import _active_agent_folder
            from workspace_state import inspect_pending_changes

            self._agent_folder = lambda _root: _active_agent_folder(self.kit_root)
            self._pending_changes = inspect_pending_changes
            self._refresh_step = "Refresh the ADK workspace with /setup (Checkpoint and refresh) before making local edits."
            super()._require_clean_workspace()
        except (OSError, ValueError, TypeError) as exc:
            raise UpgradeError("workspace_unavailable", "The local workspace could not be verified. Repair its setup first.") from exc


def main() -> None:
    spec = importlib.util.spec_from_file_location("ess_upgrade_plugin_server", PLUGIN_SERVER / "server.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("The starter package upgrade plugin is missing from this checkout.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    service = WorkspaceUpgradeService(KIT_ROOT, data_root())
    migrate_pending_attempts(KIT_ROOT, service.store)
    module._service_instance = service
    module.mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
