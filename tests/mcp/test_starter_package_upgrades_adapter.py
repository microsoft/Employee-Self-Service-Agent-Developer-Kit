# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The optional ADK adapter preserves local work and unsettled legacy writes."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _mcp_modules import load_starter_package_upgrades_adapter_modules  # noqa: E402
from starter_package_upgrades.errors import UpgradeError  # noqa: E402
from starter_package_upgrades.review_store import UpgradeStateStore  # noqa: E402

adapter = load_starter_package_upgrades_adapter_modules()["server"]
TARGET = {"environment": {"id": "env"}, "agent": {"id": "agent", "schemaName": "ess"}}


def test_pending_attempt_moves_without_losing_its_outcome_or_id(tmp_path):
    legacy, shared = UpgradeStateStore(tmp_path / "kit"), UpgradeStateStore(tmp_path / "user")
    attempt = legacy.begin_attempt(TARGET, {"target": TARGET, "targetVersion": "revision"})
    legacy.record_outcome(TARGET, attempt["attemptId"], {"status": "uncertain"})
    pending = legacy.pending_attempt(TARGET)
    adapter.migrate_pending_attempts(legacy.root, shared)
    assert shared.pending_attempt(TARGET) == pending
    assert legacy.pending_attempt(TARGET) is None
    adapter.migrate_pending_attempts(legacy.root, shared)
    assert shared.pending_attempt(TARGET) == pending


def test_conflicting_pending_attempts_roll_back_the_entire_migration(tmp_path):
    legacy, shared = UpgradeStateStore(tmp_path / "kit"), UpgradeStateStore(tmp_path / "user")
    original = legacy.begin_attempt(TARGET, {"targetVersion": "one"})
    newer = shared.begin_attempt(TARGET, {"targetVersion": "two"})
    with pytest.raises(UpgradeError) as raised:
        adapter.migrate_pending_attempts(legacy.root, shared)
    assert raised.value.code == "attempt_migration_required"
    assert shared.pending_attempt(TARGET) == newer
    assert legacy.pending_attempt(TARGET) == original


def test_workspace_adapter_is_optional_but_never_ignores_unpushed_edits(tmp_path):
    kit = tmp_path / "kit"
    service = adapter.WorkspaceUpgradeService(kit, tmp_path / "private")
    service.selected_target = TARGET
    service._require_clean_workspace()
    (kit / ".local").mkdir(parents=True)
    (kit / ".local" / "config.json").write_text(json.dumps({
        "environmentId": "env", "agent": {"botId": "agent", "schemaName": "ess", "folder": "workspace/ess"},
    }))
    folder = kit / "workspace" / "ess"
    (folder / ".baseline").mkdir(parents=True)
    (folder / ".baseline" / "topic.yaml").write_text("old")
    (folder / "topic.yaml").write_text("local edit")
    with pytest.raises(UpgradeError) as raised:
        service._require_clean_workspace()
    assert raised.value.code == "local_changes"
    assert raised.value.details["files"] == ["topic.yaml"]
    (folder / "topic.yaml").write_text("old")
    service._require_clean_workspace()
    assert "/setup" in service._refresh_step
    service.selected_target = {**TARGET, "agent": {"id": "other", "schemaName": "ess"}}
    with pytest.raises(UpgradeError) as raised:
        service._require_clean_workspace()
    assert raised.value.code == "workspace_target_mismatch"
