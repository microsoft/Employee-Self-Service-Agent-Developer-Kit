# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

from __future__ import annotations

import json

import connect_telemetry


def _write_workspace(tmp_path, checked: int) -> None:
    local = tmp_path / ".local"
    connect = local / "connect" / "servicenow"
    connect.mkdir(parents=True, exist_ok=True)
    rows = [
        f"- [{'x' if index < checked else ' '}] Step {index + 1}"
        for index in range(4)
    ]
    (connect / "steps.md").write_text("\n".join(rows), encoding="utf-8")
    (local / "config.json").write_text(
        json.dumps(
            {
                "tenantId": "935884d7-bdee-469b-a461-fcc530a3ac83",
                "environmentId": "dce48699-0c84-e96f-9e4c-1f23bd11cd06",
                "ring": "prod",
                "agent": {
                    "botId": "5ec9bd50-94e2-4f9e-a962-f74d83f656eb",
                    "realm": "dev",
                },
            }
        ),
        encoding="utf-8",
    )


def test_projects_service_now_checklist(monkeypatch, tmp_path):
    _write_workspace(tmp_path, checked=0)
    lifecycle = []
    capability = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_connect_lifecycle",
        lambda event, **kwargs: lifecycle.append((event, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: capability.append((args, kwargs)),
    )

    connect_telemetry.start(tmp_path)
    _write_workspace(tmp_path, checked=2)
    connect_telemetry.sync(tmp_path)
    _write_workspace(tmp_path, checked=4)
    state = connect_telemetry.sync(tmp_path)

    assert capability[0][0] == ("connect",)
    assert capability[0][1]["connector"] == "servicenow"
    assert [event for event, _ in lifecycle] == [
        "invoked",
        "phase_started",
        "phase_completed",
        "phase_started",
        "phase_completed",
        "phase_started",
        "phase_completed",
        "phase_started",
        "phase_completed",
        "completed",
    ]
    assert [item[1]["event_sequence"] for item in lifecycle] == list(
        range(1, 11)
    )
    assert lifecycle[-1][1]["environment_id"] == (
        "dce48699-0c84-e96f-9e4c-1f23bd11cd06"
    )
    assert "environment_url" not in lifecycle[-1][1]
    assert state["completed"] is True


def test_start_resumes_active_journey(monkeypatch, tmp_path):
    _write_workspace(tmp_path, checked=0)
    lifecycle = []
    capability = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_connect_lifecycle",
        lambda event, **kwargs: lifecycle.append((event, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: capability.append((args, kwargs)),
    )

    first = connect_telemetry.start(tmp_path)
    resumed = connect_telemetry.start(tmp_path, emit_capability=False)

    assert resumed["correlation_id"] == first["correlation_id"]
    assert lifecycle[-1][0] == "phase_resumed"
    assert lifecycle[-1][1]["resume_count"] == 1
    assert len(capability) == 1


def test_start_resets_journey_when_checklist_restarts(monkeypatch, tmp_path):
    _write_workspace(tmp_path, checked=0)
    lifecycle = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_connect_lifecycle",
        lambda event, **kwargs: lifecycle.append((event, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: None,
    )

    first = connect_telemetry.start(tmp_path)
    _write_workspace(tmp_path, checked=2)
    connect_telemetry.sync(tmp_path)
    _write_workspace(tmp_path, checked=0)

    restarted = connect_telemetry.start(tmp_path)
    assert restarted["correlation_id"] != first["correlation_id"]
    assert restarted["completed_steps"] == 0
    assert [event for event, _ in lifecycle[-2:]] == [
        "invoked",
        "phase_started",
    ]

    _write_workspace(tmp_path, checked=1)
    connect_telemetry.sync(tmp_path)
    assert lifecycle[-2][0] == "phase_completed"
    assert lifecycle[-2][1]["step_index"] == 1
    assert lifecycle[-1][0] == "phase_started"
    assert lifecycle[-1][1]["step_index"] == 2


def test_start_finishes_active_journey_when_checklist_is_complete(
    monkeypatch,
    tmp_path,
):
    _write_workspace(tmp_path, checked=0)
    lifecycle = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_connect_lifecycle",
        lambda event, **kwargs: lifecycle.append((event, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: None,
    )

    connect_telemetry.start(tmp_path)
    _write_workspace(tmp_path, checked=4)
    state = connect_telemetry.start(tmp_path)

    assert state["completed"] is True
    assert lifecycle[-1][0] == "completed"


def test_identity_falls_back_to_foundation_state(monkeypatch, tmp_path):
    _write_workspace(tmp_path, checked=0)
    config_path = tmp_path / ".local" / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config.pop("tenantId")
    config.pop("environmentId")
    config.pop("ring")
    config["agent"].pop("realm")
    config_path.write_text(json.dumps(config), encoding="utf-8")
    setup_dir = tmp_path / ".local" / "setup"
    setup_dir.mkdir()
    (setup_dir / "config.json").write_text(
        json.dumps(
            {
                "environment": {
                    "id": "dce48699-0c84-e96f-9e4c-1f23bd11cd06",
                    "type": "Developer",
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / ".local" / ".tenant_id").write_text(
        json.dumps(
            {"tenant_id": "935884d7-bdee-469b-a461-fcc530a3ac83"}
        ),
        encoding="utf-8",
    )
    lifecycle = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_connect_lifecycle",
        lambda event, **kwargs: lifecycle.append((event, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: None,
    )

    connect_telemetry.start(tmp_path)

    emitted = lifecycle[0][1]
    assert emitted["tenant_id"] == "935884d7-bdee-469b-a461-fcc530a3ac83"
    assert emitted["environment_id"] == (
        "dce48699-0c84-e96f-9e4c-1f23bd11cd06"
    )
    assert emitted["validation_realm"] == "dev"
    assert emitted["target_ring"] == "prod"


def test_default_prefixed_environment_id_is_normalized(monkeypatch, tmp_path):
    _write_workspace(tmp_path, checked=0)
    config_path = tmp_path / ".local" / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["environmentId"] = "Default-dce48699-0c84-e96f-9e4c-1f23bd11cd06"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    lifecycle = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_connect_lifecycle",
        lambda event, **kwargs: lifecycle.append((event, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: None,
    )

    connect_telemetry.start(tmp_path)

    assert lifecycle[0][1]["environment_id"] == (
        "dce48699-0c84-e96f-9e4c-1f23bd11cd06"
    )


def test_graph_capability_is_durable_and_flushed(monkeypatch):
    emitted = []
    flushed = []
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "emit_capability_use",
        lambda *args, **kwargs: emitted.append((args, kwargs)),
    )
    monkeypatch.setattr(
        connect_telemetry.adk_telemetry,
        "flush_deferred",
        lambda **kwargs: flushed.append(kwargs),
    )
    monkeypatch.setattr(
        "sys.argv",
        ["connect_telemetry.py", "capability", "--connector", "servicenow"],
    )

    assert connect_telemetry.main() == 0
    assert emitted == [
        (
            ("connect",),
            {"connector": "servicenow", "defer_delivery": True},
        )
    ]
    assert flushed == [{"timeout": 5.0}]
