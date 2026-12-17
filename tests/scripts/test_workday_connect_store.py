# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Tests for Workday connect state, migration, and approval safety."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest


def _config_path(root: Path) -> Path:
    return root / ".local" / "connect" / "workday-da" / "config.json"


def test_step_attempts_survive_reload_and_do_not_use_global_retries(tmp_path: Path):
    import workday_connect_store as module

    store = module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.record_lifecycle_event("phase-started", phase="preflight")
    store.record_lifecycle_event("phase-resumed", phase="preflight")
    store = module.WorkdayConnectStore(tmp_path)
    state = store.record_lifecycle_event("phase-started", phase="entra")
    assert [event["stepAttempt"] for event in state["lifecycle"]["journal"]] == [1, 2, 1]
    assert state["lifecycle"]["stepAttempts"] == {"preflight": 2, "entra": 1}


def test_initialize_creates_only_json_state(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    state = store.initialize()

    assert state["schemaVersion"] == 12
    assert state["lifecycle"]["retryCount"] == 0
    assert state["lifecycle"]["resumeCount"] == 0
    assert state["lifecycle"]["journal"] == []
    assert _config_path(tmp_path).exists()
    assert not (tmp_path / ".local/connect/workday-da/tasks.md").exists()
    assert not (tmp_path / ".local/setup/workday-da/tasks.md").exists()


def test_new_journey_does_not_inherit_step_attempts(tmp_path: Path):
    import workday_connect_store as module

    store = module.WorkdayConnectStore(tmp_path)
    state = store.initialize()
    module._append_lifecycle_event(state, "phase-started", phase="preflight")
    module._append_lifecycle_event(state, "phase-resumed", phase="preflight")
    original = state["lifecycle"]["correlationId"]
    module._rotate_lifecycle(state)
    event = module._append_lifecycle_event(state, "phase-started", phase="preflight")
    assert event["correlationId"] != original
    assert event["stepAttempt"] == 1


def test_truncated_legacy_attempt_history_stays_unknown(tmp_path: Path):
    import workday_connect_store as module

    store = module.WorkdayConnectStore(tmp_path)
    state = store.initialize()
    module._append_lifecycle_event(state, "phase-started", phase="preflight")
    state["lifecycle"]["journal"][0]["sequence"] = 50
    state["lifecycle"].pop("stepAttempts")
    event = module._append_lifecycle_event(state, "phase-resumed", phase="preflight")
    assert event["stepAttempt"] == 0
    event = module._append_lifecycle_event(state, "phase-resumed", phase="preflight")
    assert event["stepAttempt"] == 0


def test_migrates_legacy_rows_without_using_app_uri_as_saml_id(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "tenant": "contoso_prod",
                "tenantId": "entra-tenant",
                "entraAdminAccount": "admin@example.com",
                "appIdUri": "api://application-id",
                "setupStatus": {
                    "DA1.1": {"state": "done", "verifiedBy": "programmatic"},
                    "DA2.1": {"state": "in-progress"},
                },
            }
        ),
        encoding="utf-8",
    )

    state = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert state["phases"]["preflight"]["status"] == "complete"
    assert state["phases"]["entra"]["status"] == "active"
    assert state["identifiers"]["entraAppIdUri"] == "api://application-id"
    assert "workdaySamlEntityId" not in state["identifiers"]
    assert state["migration"]["source"] == "legacy-workday-da-config"
    assert state["operators"]["entraAdmin"]["username"] == "admin@example.com"
    assert path.with_name("config.pre-v12.json").exists()


def test_migration_preserves_existing_tasks_as_snapshot(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")
    tasks = tmp_path / ".local/setup/workday-da/tasks.md"
    connect_tasks = tmp_path / ".local/connect/workday-da/tasks.md"
    tasks.parent.mkdir(parents=True)
    tasks.write_text("legacy setup checklist", encoding="utf-8")
    connect_tasks.write_text("legacy connect checklist", encoding="utf-8")

    store_module.WorkdayConnectStore(tmp_path).initialize()

    assert tasks.read_text(encoding="utf-8") == "legacy setup checklist"
    assert connect_tasks.read_text(encoding="utf-8") == ("legacy connect checklist")


def test_future_schema_is_rejected_without_rewriting_state(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    original = {
        "schemaVersion": 999,
        "futureField": {"mustRemain": True},
    }
    path.write_text(json.dumps(original), encoding="utf-8")

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="Unsupported Workday connect state schema version",
    ):
        store_module.WorkdayConnectStore(tmp_path).initialize()

    assert json.loads(path.read_text(encoding="utf-8")) == original


@pytest.mark.parametrize("schema_version", [[], {}])
def test_malformed_schema_is_rejected_without_rewriting_state(
    tmp_path: Path,
    schema_version: object,
) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    original = {
        "schemaVersion": schema_version,
        "existingField": {"mustRemain": True},
    }
    path.write_text(json.dumps(original), encoding="utf-8")

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="Unsupported Workday connect state schema version",
    ):
        store_module.WorkdayConnectStore(tmp_path).initialize()

    assert json.loads(path.read_text(encoding="utf-8")) == original


def test_v5_state_migrates_to_privacy_safe_lifecycle_journal(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["schemaVersion"] = 5
    state.pop("lifecycle")
    path.write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["lifecycle"]["correlationId"]
    assert upgraded["lifecycle"]["journal"] == []
    assert upgraded["migration"]["source"] == "workday-connect-state-v5"
    assert path.with_name("config.pre-v12.json").exists()


def test_v6_state_migrates_with_administrator_progress(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["schemaVersion"] = 6
    state["phases"]["entra"].pop("administrator")
    state["phases"]["workday-admin"].pop("administrator")
    state["tenantFoundation"] = {
        "legacySchemaV6Snapshot": True,
    }
    path.write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["phases"]["entra"]["administrator"]["substage"] == (
        "not-started"
    )
    assert upgraded["migration"]["source"] == "workday-connect-state-v6"
    assert path.with_name("config.pre-v12.json").exists()


@pytest.mark.parametrize("source_version", [2, 3, 4, 5, 6])
def test_completed_pre_v7_state_reopens_expanded_evidence_without_losing_safe_values(
    tmp_path: Path,
    source_version: int,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["schemaVersion"] = source_version
    state["phases"]["entra"].pop("administrator")
    state["phases"]["workday-admin"].pop("administrator")
    state["identifiers"].update(
        {
            "entraAppId": "app-id",
            "workdaySamlEntityId": "http://www.workday.com/contoso",
            "oauthClientId": "oauth-client-id",
            "signingCertificate": {
                "thumbprint": "AA11",
                "validFrom": "2026-01-01",
                "validTo": "2027-01-01",
            },
        }
    )
    state["endpoints"].update(
        {
            "oauthTokenUrl": (
                "https://example.workday.com/ccx/oauth2/contoso/token"
            ),
            "restBaseUrl": "https://example.workday.com/ccx/api",
            "soapBaseUrl": "https://example.workday.com/ccx/service",
        }
    )
    for phase_id in ("preflight", "entra", "workday-admin"):
        actions = sorted(model.PHASE_REQUIRED_ACTIONS[phase_id])
        phase = state["phases"][phase_id]
        phase["status"] = "complete"
        phase["completedActions"] = actions
        phase["evidence"] = [
            {"action": action, "outcome": "verified"}
            for action in actions
        ]
    path.write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["phases"]["entra"]["status"] == "active"
    assert upgraded["phases"]["workday-admin"]["status"] == "pending"
    assert upgraded["phases"]["entra"]["administrator"][
        "partialEvidence"
    ]["applicationId"] == "app-id"
    assert upgraded["phases"]["workday-admin"]["administrator"][
        "partialEvidence"
    ]["oauthClientId"] == "oauth-client-id"
    assert upgraded["migration"]["source"] == (
        f"workday-connect-state-v{source_version}"
    )


def test_legacy_migration_never_fabricates_new_runtime_proof(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    setup_status = {
        row: {"state": "done", "verifiedBy": "programmatic"}
        for rows in store_module.LEGACY_PHASE_ROWS.values()
        for row in rows
    }
    path.write_text(
        json.dumps(
            {
                "tenant": "contoso",
                "tenantId": "tenant-id",
                "setupStatus": setup_status,
            }
        ),
        encoding="utf-8",
    )

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    runtime = upgraded["phases"]["runtime"]
    assert runtime["status"] == "active"
    assert "runtime-template-configured" not in runtime["completedActions"]
    assert "workday-topics-activated" not in runtime["completedActions"]


def test_administrator_progress_preserves_valid_fields_and_reopens_invalid(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )
    store.complete_action(
        "preflight",
        "verify-package",
        evidence={"outcome": "verified"},
    )
    store.set_phase_status("preflight", "complete")
    for substage in (
        "administrator-engaged",
        "handoff-presented",
        "awaiting-completion",
        "completion-confirmed",
    ):
        store.record_administrator_progress("entra", substage)

    store.record_administrator_progress(
        "entra",
        "collecting-evidence",
        valid_fields={
            "selectedDirectoryId": "tenant-id",
            "replyUrl": "https://example.test/reply",
        },
        invalid_fields=["loginUrl"],
    )
    state = store.record_administrator_progress(
        "entra",
        "collecting-evidence",
        valid_fields={"loginUrl": "https://login.example.test/saml"},
    )

    administrator = state["phases"]["entra"]["administrator"]
    assert administrator["partialEvidence"] == {
        "selectedDirectoryId": "tenant-id",
        "replyUrl": "https://example.test/reply",
        "loginUrl": "https://login.example.test/saml",
    }
    assert administrator["invalidFields"] == []


def test_administrator_progress_rejects_backward_transition(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )
    store.complete_action(
        "preflight",
        "verify-package",
        evidence={"outcome": "verified"},
    )
    store.set_phase_status("preflight", "complete")
    store.record_administrator_progress(
        "entra",
        "administrator-engaged",
    )
    store.record_administrator_progress("entra", "handoff-presented")

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="cannot move backward",
    ):
        store.record_administrator_progress(
            "entra",
            "administrator-engaged",
        )


def test_administrator_progress_rejects_forward_jump(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for action in ("verify-target", "verify-package"):
        store.complete_action(
            "preflight",
            action,
            evidence={"outcome": "verified"},
        )
    store.set_phase_status("preflight", "complete")

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="skip the supported sequence",
    ):
        store.record_administrator_progress(
            "entra",
            "awaiting-completion",
        )


def test_early_v6_events_are_normalized_without_losing_history(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["lifecycle"].pop("phaseDurationsMs")
    state["lifecycle"].pop("activePhaseStartedAt")
    state["lifecycle"].pop("eventMarkers")
    state["lifecycle"]["journal"] = [
        {
            "sequence": 1,
            "event": "blocked",
            "phase": "preflight",
            "outcome": "blocked",
            "blockerCategory": "workdayconnectpreflighterror",
            "durationMs": 0,
            "retryCount": 0,
            "resumeCount": 0,
            "timestamp": "2026-09-28T00:00:00Z",
        }
    ]
    path.write_text(json.dumps(state), encoding="utf-8")

    normalized = store_module.WorkdayConnectStore(tmp_path).initialize()
    event = normalized["lifecycle"]["journal"][0]

    assert event["correlationId"] == normalized["lifecycle"]["correlationId"]
    assert event["blockerCategory"] == "platform"
    assert event["remediationId"] == ""
    assert event["timestamp"] == "2026-09-28T00:00:00Z"
    assert normalized["lifecycle"]["eventMarkers"] == [
        "blocked|preflight"
    ]


def test_invalid_early_v6_normalization_does_not_rewrite_state(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["lifecycle"]["journal"] = [
        {
            "sequence": 1,
            "event": "blocked",
            "phase": "preflight",
            "outcome": "blocked",
            "blockerCategory": "legacy-platform-error",
            "durationMs": -1,
            "retryCount": 0,
            "resumeCount": 0,
            "timestamp": "2026-09-28T00:00:00Z",
        }
    ]
    original = json.dumps(state)
    path.write_text(original, encoding="utf-8")

    with pytest.raises(
        model.WorkdayConnectModelError,
        match="durationMs must be non-negative",
    ):
        store_module.WorkdayConnectStore(tmp_path).initialize()

    assert path.read_text(encoding="utf-8") == original


def test_phase_transitions_append_events_and_publish_after_persistence(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    published = []

    def sink(state, event):
        persisted = json.loads(_config_path(tmp_path).read_text(encoding="utf-8"))
        persisted_event = next(
            record
            for record in persisted["lifecycle"]["journal"]
            if record["sequence"] == event["sequence"]
        )
        assert persisted_event == event
        published.append((state, event))

    store = store_module.WorkdayConnectStore(tmp_path, event_sink=sink)
    store.initialize()
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )
    store.set_phase_status(
        "preflight",
        "blocked",
        blocker={
            "operation": "preflight",
            "errorType": "WorkdayConnectPreflightError",
            "message": "Customer-specific URL must not enter the journal.",
        },
    )
    store.complete_action(
        "preflight",
        "verify-package",
        evidence={"outcome": "verified"},
    )
    state = store.set_phase_status("preflight", "complete")

    events = state["lifecycle"]["journal"]
    assert [event["event"] for event in events] == [
        "phase-started",
        "phase-paused",
        "blocked",
        "phase-resumed",
        "phase-completed",
    ]
    assert events[2]["blockerCategory"] == "platform"
    assert "message" not in events[2]
    assert events[-1]["durationMs"] >= events[1]["durationMs"]
    assert {
        event["correlationId"] for event in events
    } == {state["lifecycle"]["correlationId"]}
    assert state["lifecycle"]["retryCount"] == 1
    assert state["lifecycle"]["resumeCount"] == 1
    assert len(published) == 5


def test_target_change_rotates_correlation_and_abandons_old_run(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    original = store.initialize()["lifecycle"]["correlationId"]
    store.record_lifecycle_event("invoked")
    store.merge_section("scope", {"environmentId": "environment-one"})
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )

    state = store.merge_section(
        "scope",
        {"environmentId": "environment-two"},
    )

    assert state["lifecycle"]["correlationId"] != original
    assert state["lifecycle"]["retryCount"] == 0
    assert state["lifecycle"]["resumeCount"] == 0
    assert state["phases"]["preflight"]["status"] == "pending"
    abandoned = state["lifecycle"]["journal"][-2]
    assert abandoned["event"] == "abandoned"
    assert abandoned["outcome"] == "cancelled"
    assert abandoned["phase"] == "preflight"
    assert abandoned["correlationId"] == original
    invoked = state["lifecycle"]["journal"][-1]
    assert invoked["event"] == "invoked"
    assert invoked["correlationId"] == state["lifecycle"]["correlationId"]


def test_slug_only_target_change_rotates_lifecycle(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.record_lifecycle_event("invoked", once_per_lifecycle=True)
    store.merge_section(
        "scope",
        {
            "agent": {
                "slug": "agent-a",
                "botId": "7f7c8f9c-1234-4abc-9def-0123456789ab",
                "schemaName": "contoso.agent",
            }
        },
    )
    original = store.load()["lifecycle"]["correlationId"]

    state = store.merge_section(
        "scope",
        {
            "agent": {
                "slug": "agent-b",
                "botId": "7f7c8f9c-1234-4abc-9def-0123456789ab",
                "schemaName": "contoso.agent",
            }
        },
    )

    assert state["lifecycle"]["correlationId"] != original
    assert state["lifecycle"]["journal"][-2]["event"] == "abandoned"
    assert state["lifecycle"]["journal"][-1]["event"] == "invoked"


def test_operator_attestation_is_once_per_lifecycle(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    operator = {"username": "maker@example.test"}

    store.merge_section("operators", {"powerPlatformMaker": operator})
    state = store.merge_section(
        "operators",
        {"powerPlatformMaker": operator},
    )

    matching = [
        event
        for event in state["lifecycle"]["journal"]
        if event["event"] == "roles-attested"
    ]
    assert len(matching) == 1
    assert matching[0]["phase"] == "preflight"
    assert matching[0]["outcome"] == "success"


def test_lifecycle_journal_is_bounded(tmp_path: Path) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for _ in range(model.LIFECYCLE_JOURNAL_MAX_EVENTS + 5):
        store.record_lifecycle_event("invoked", phase="preflight")

    state = store.load()
    journal = state["lifecycle"]["journal"]
    assert len(journal) == model.LIFECYCLE_JOURNAL_MAX_EVENTS
    assert journal[0]["sequence"] == 6
    assert journal[-1]["sequence"] == model.LIFECYCLE_JOURNAL_MAX_EVENTS + 5


def test_lifecycle_aggregates_survive_journal_eviction(
    tmp_path: Path,
    monkeypatch,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    timestamps = iter(
        [
            "2026-09-29T00:00:00Z",
            "2026-09-29T00:00:01Z",
            *[
                f"2026-09-29T00:00:{second:02d}Z"
                for second in range(2, 60)
            ],
        ]
    )
    last = "2026-09-29T00:00:59Z"

    def fake_now():
        nonlocal last
        try:
            last = next(timestamps)
        except StopIteration:
            pass
        return last

    monkeypatch.setattr(store_module, "utc_now", fake_now)
    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.set_phase_status("preflight", "active")
    store.set_phase_status(
        "preflight",
        "blocked",
        blocker={
            "operation": "preflight",
            "errorType": "timeout",
            "message": "Timed out",
        },
    )
    for _ in range(model.LIFECYCLE_JOURNAL_MAX_EVENTS + 5):
        store.record_lifecycle_event("plan-generated")
    state = store.merge_section(
        "operators",
        {"powerPlatformMaker": {"username": "maker@example.test"}},
    )
    state = store.merge_section(
        "operators",
        {"powerPlatformMaker": {"username": "maker@example.test"}},
    )

    assert state["lifecycle"]["phaseDurationsMs"]["preflight"] >= 1000
    assert len(
        [
            event
            for event in state["lifecycle"]["journal"]
            if event["event"] == "roles-attested"
        ]
    ) == 1


def test_telemetry_sink_failure_never_breaks_state_transition(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    def failing_sink(_state, _event):
        raise RuntimeError("collector unavailable")

    store = store_module.WorkdayConnectStore(
        tmp_path,
        event_sink=failing_sink,
    )
    store.initialize()

    state = store.record_lifecycle_event("invoked", phase="preflight")

    assert state["lifecycle"]["journal"][-1]["event"] == "invoked"


def test_naive_lifecycle_timestamp_is_rejected_before_transition(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["lifecycle"]["activePhaseStartedAt"]["preflight"] = (
        "2026-09-29T12:00:00"
    )
    path.write_text(json.dumps(state), encoding="utf-8")

    with pytest.raises(
        model.WorkdayConnectModelError,
        match="must include a timezone",
    ):
        store_module.WorkdayConnectStore(tmp_path).initialize()


def test_first_attempt_failure_records_start_pause_and_block(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()

    state = store.set_phase_status(
        "preflight",
        "blocked",
        blocker={
            "operation": "preflight",
            "errorType": "WorkdayConnectPreflightError",
            "message": "Failed before evidence was recorded.",
        },
    )

    assert [
        event["event"] for event in state["lifecycle"]["journal"]
    ] == ["phase-started", "phase-paused", "blocked"]


def test_maker_validation_blocker_retains_bounded_remediation_id(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()

    state = store.set_phase_status(
        "maker-validation",
        "blocked",
        blocker={
            "operation": "record-validation-failure",
            "errorType": "employee-context",
            "message": "Canonical remediation",
            "remediationId": "WD-E2E-004",
        },
    )

    blocked = state["lifecycle"]["journal"][-1]
    assert blocked["blockerCategory"] == "validation"
    assert blocked["remediationId"] == "WD-E2E-004"


@pytest.mark.parametrize(
    ("error_type", "expected"),
    [
        ("TimeoutError", "timeout"),
        ("UnauthorizedOperation", "permissions"),
        ("SignInLoop", "auth"),
        ("NetworkEndpointError", "connection"),
        ("EmployeeContextValidation", "validation"),
        ("StateSchemaError", "state"),
        ("DataversePreflightError", "platform"),
        ("RuntimeFlowError", "runtime"),
        ("UnclassifiedFailure", "unknown"),
    ],
)
def test_blocker_category_uses_bounded_taxonomy(
    error_type: str,
    expected: str,
) -> None:
    import workday_connect_store as store_module

    assert (
        store_module._blocker_category({"errorType": error_type})
        == expected
    )


def test_legacy_ready_state_reopens_runtime_for_live_topic_proof(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    rows = {
        row: {"state": "done", "verifiedBy": "legacy"}
        for phase_rows in store_module.LEGACY_PHASE_ROWS.values()
        for row in phase_rows
    }
    path.write_text(
        json.dumps({"setupStatus": rows}),
        encoding="utf-8",
    )

    state = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert state["status"] == "in-progress"
    assert state["phases"]["runtime"]["status"] == "active"
    assert (
        "workday-topics-activated" not in state["phases"]["runtime"]["completedActions"]
    )
    assert state["phases"]["maker-validation"]["status"] == "pending"


def test_phase_completion_requires_prerequisite(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="Complete 'preflight'",
    ):
        store.set_phase_status("entra", "complete")


def test_complete_action_is_idempotent(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "passed"},
    )
    state = store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "passed"},
    )

    assert state["phases"]["preflight"]["completedActions"] == ["verify-target"]
    assert len(state["phases"]["preflight"]["evidence"]) == 1


def test_complete_action_does_not_regress_completed_phase(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    _complete_phase(
        store,
        "preflight",
        store_module.PHASE_REQUIRED_ACTIONS["preflight"],
    )

    state = store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )

    assert state["phases"]["preflight"]["status"] == "complete"


def test_complete_action_reactivates_a_blocked_phase(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.set_phase_status(
        "preflight",
        "blocked",
        blocker={
            "operation": "preflight",
            "errorType": "TestBlocker",
            "message": "Resolve the test blocker.",
        },
    )

    state = store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified"},
    )

    phase = state["phases"]["preflight"]
    assert phase["status"] == "active"
    assert phase["blocker"] is None


def test_complete_action_requires_completed_prerequisite(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="Complete 'preflight'",
    ):
        store.complete_action(
            "entra",
            "exact-application-discovered",
            evidence={"outcome": "verified"},
        )


def test_approved_plan_rejects_changed_target(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        _complete_phase(
            store,
            phase_id,
            store_module.PHASE_REQUIRED_ACTIONS[phase_id],
        )
    plan = {
        "phase": "runtime",
        "scope": {"tenantId": "tenant-a", "applicationId": "app-a"},
        "actions": ["configure-saml"],
    }
    _state, approved_hash = store.approve_plan("runtime", plan)

    assert store.verify_plan("runtime", plan, approved_hash) == approved_hash
    changed = {
        **plan,
        "scope": {"tenantId": "tenant-a", "applicationId": "app-b"},
    }
    with pytest.raises(store_module.WorkdayConnectPlanChangedError):
        store.verify_plan("runtime", changed, approved_hash)


@pytest.mark.parametrize("existing", ["absent", "authorization-only", "team-missing"])
def test_runtime_creation_progress_preserves_approval_and_verified_stages(
    tmp_path, existing,
):
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        _complete_phase(store, phase_id, set(model.PHASE_REQUIRED_ACTIONS[phase_id]))
    authorization_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    team_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    plan = {
        "phase": "runtime",
        "scope": {"botId": "agent-a"},
        "actions": ["Apply reviewed runtime bindings"],
        "delegatedAuthorization": {
            "authorizationId": None if existing != "team-missing" else authorization_id,
            "teamId": None,
            "teamName": "Reviewed access team",
            "businessUnitId": "reviewed-business-unit",
        },
    }
    _, approved_hash = store.approve_plan("runtime", plan)
    for action in ("connection-references-bound", "runtime-flows-active"):
        store.complete_action("runtime", action, evidence={"outcome": "verified"})
    store.set_phase_status("runtime", "blocked", blocker={
        "operation": "runtime-apply",
        "errorType": "WorkdayConnectRuntimeError",
        "message": "Authorization verification did not finish.",
    })
    before = store.load()
    current = copy.deepcopy(plan)
    current["delegatedAuthorization"]["authorizationId"] = authorization_id
    if existing != "authorization-only":
        current["delegatedAuthorization"]["teamId"] = team_id

    assert store.verify_plan("runtime", current, approved_hash) == approved_hash
    assert store.load() == before
    state, refreshed_hash = store.approve_plan("runtime", current)
    assert refreshed_hash == model.plan_hash(current)
    assert state["phases"]["runtime"]["status"] == "active"
    for key in ("completedActions", "evidence"):
        assert state["phases"]["runtime"][key] == before["phases"]["runtime"][key]
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        assert state["phases"][phase_id] == before["phases"][phase_id]


@pytest.mark.parametrize("drift", [
    "authorization-replaced", "team-replaced", "id-removed", "scope",
    "team-name", "business-unit", "flow", "invalid-id",
    "team-without-authorization", "stale-hash", "value-type",
])
def test_runtime_creation_progress_does_not_bypass_other_approval_guards(
    tmp_path, drift,
):
    import workday_connect_model as model
    from workday_connect_store import (
        WorkdayConnectPlanChangedError,
        WorkdayConnectStore,
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        _complete_phase(store, phase_id, set(model.PHASE_REQUIRED_ACTIONS[phase_id]))
    authorization_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    team_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    plan = {
        "phase": "runtime",
        "scope": {"botId": "agent-a", "approvalGeneration": 1},
        "actions": ["Apply reviewed runtime bindings"],
        "flows": [{"workflowId": "reviewed-flow"}],
        "delegatedAuthorization": {
            "authorizationId": authorization_id if drift in {
                "authorization-replaced", "team-replaced", "id-removed",
            } else None,
            "teamId": team_id if drift == "team-replaced" else None,
            "teamName": "Reviewed access team",
            "businessUnitId": "reviewed-business-unit",
        },
    }
    _, approved_hash = store.approve_plan("runtime", plan)
    before = store.load()
    current = copy.deepcopy(plan)
    authorization = current["delegatedAuthorization"]
    authorization.update(authorizationId=authorization_id, teamId=team_id)
    if drift == "authorization-replaced":
        authorization["authorizationId"] = team_id
    elif drift == "team-replaced":
        authorization["teamId"] = authorization_id
    elif drift == "id-removed":
        authorization["authorizationId"] = None
        authorization["teamId"] = None
    elif drift == "scope":
        current["scope"]["botId"] = "another-agent"
    elif drift == "team-name":
        authorization["teamName"] = "Another team"
    elif drift == "business-unit":
        authorization["businessUnitId"] = "another-business-unit"
    elif drift == "flow":
        current["flows"][0]["workflowId"] = "another-flow"
    elif drift == "invalid-id":
        authorization["teamId"] = "not-a-guid"
    elif drift == "team-without-authorization":
        authorization["authorizationId"] = None
    elif drift == "value-type":
        current["scope"]["approvalGeneration"] = True
    else:
        approved_hash = "0" * 64

    with pytest.raises(WorkdayConnectPlanChangedError):
        store.verify_plan("runtime", current, approved_hash)
    assert store.load() == before


def test_approving_completed_runtime_invalidates_maker_validation(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for definition in model.PHASE_DEFINITIONS:
        phase_id = definition.identifier.value
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )

    state, _hash = store.approve_plan(
        "runtime",
        {
            "phase": "runtime",
            "scope": {"botId": "bot-id"},
            "actions": ["Reapply reviewed runtime bindings"],
        },
    )

    assert state["phases"]["runtime"]["status"] == "active"
    assert state["phases"]["maker-validation"]["status"] == "pending"
    assert state["phases"]["maker-validation"]["completedActions"] == []


def test_approving_changed_plan_clears_current_phase_evidence(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    original = {
        "phase": "runtime",
        "scope": {"botId": "bot-a"},
        "actions": ["Apply runtime bindings"],
    }
    store.approve_plan("runtime", original)
    store.complete_action(
        "runtime",
        "runtime-template-configured",
        evidence={"outcome": "verified", "botId": "bot-a"},
    )

    changed = {
        **original,
        "scope": {"botId": "bot-b"},
    }
    state, approved_hash = store.approve_plan("runtime", changed)

    runtime = state["phases"]["runtime"]
    assert runtime["status"] == "active"
    assert runtime["approvedPlan"] == changed
    assert runtime["approvedPlanHash"] == approved_hash
    assert runtime["completedActions"] == []
    assert runtime["evidence"] == []
    assert runtime["validationProfiles"] == {}


def test_status_returns_progress_roadmap_and_next_phase_summary(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for action in ("verify-target", "verify-package"):
        store.complete_action(
            "preflight",
            action,
            evidence={"outcome": "verified"},
        )
    store.set_phase_status("preflight", "complete")

    status = store.status()

    assert status["nextPhaseId"] == "entra"
    assert "| 1 | Preflight | Complete |" in status["progressText"]
    assert "| 2 | Microsoft Entra | Current |" in status["progressText"]
    assert "| 3 | Workday administrator | Pending |" in status["progressText"]
    assert status["nextPhaseSummary"]["title"] == "Microsoft Entra"
    assert len(status["nextPhaseSummary"]["whatHappens"]) == 3
    assert len(status["phases"]) == 6


def test_phase_cannot_complete_without_required_evidence(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()

    with pytest.raises(
        store_module.WorkdayConnectStoreError,
        match="missing required verified actions",
    ):
        store.set_phase_status("preflight", "complete")


def test_scope_change_invalidates_affected_phases(tmp_path: Path) -> None:
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {"agent": {"slug": "agent-a"}})
    for action in ("verify-target", "verify-package"):
        store.complete_action(
            "preflight",
            action,
            evidence={"outcome": "verified"},
        )
    store.set_phase_status("preflight", "complete")

    state = store.merge_section("scope", {"agent": {"slug": "agent-b"}})

    assert state["phases"]["preflight"]["status"] == "pending"
    assert state["phases"]["preflight"]["completedActions"] == []
    assert state["phases"]["entra"]["status"] == "pending"


def test_regressing_completed_phase_invalidates_downstream(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for definition in model.PHASE_DEFINITIONS:
        phase_id = definition.identifier.value
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )

    state = store.set_phase_status(
        "runtime",
        "blocked",
        blocker={
            "operation": "record-topic-activation",
            "errorType": "RuntimeVerificationFailed",
            "message": "The live topic is not active.",
        },
    )

    assert state["phases"]["runtime"]["status"] == "blocked"
    assert state["phases"]["maker-validation"]["status"] == "pending"
    assert state["phases"]["maker-validation"]["completedActions"] == []


def _complete_phase(store, phase_id: str, actions: set[str]) -> None:
    evidence = {"outcome": "verified"}
    identifiers = store.load()["identifiers"]
    if phase_id == "entra" and identifiers.get("entraAppIdUri"):
        evidence["checks"] = {
            "samlIdentifier": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": identifiers["workdaySamlEntityId"],
            },
            "connectorResourceUri": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": identifiers["connectorResourceUri"],
            },
            "applicationIdUri": {
                "outcome": "confirmed",
                "provenance": "administrator-attestation",
                "observedValue": identifiers["entraAppIdUri"],
            },
        }
        import workday_connect_model as model

        current = store.load()["phases"]["entra"]["administrator"]["substage"]
        for substage in model.ADMINISTRATOR_SUBSTAGES[
            model.ADMINISTRATOR_SUBSTAGES.index(current):
            model.ADMINISTRATOR_SUBSTAGES.index("collecting-evidence") + 1
        ]:
            store.record_administrator_progress(
                "entra",
                substage,
                valid_fields={
                    "applicationId": identifiers["entraAppId"],
                    "applicationIdUri": identifiers["entraAppIdUri"],
                    "samlIdentifier": identifiers["workdaySamlEntityId"],
                    "connectorResourceUri": identifiers["connectorResourceUri"],
                    "entraChecks": evidence["checks"],
                },
            )
    for action in actions:
        store.complete_action(
            phase_id,
            action,
            evidence=evidence,
        )
    store.set_phase_status(phase_id, "complete")


def _address_recovery_target(tmp_path, *, fully_complete=False):
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "agent": {"botId": "agent-id"},
        "environmentId": "00000000-0000-4000-8000-000000000002",
        "entraTenantId": "tenant-id", "ring": "prod",
    })
    store.merge_section("operators", {
        "powerPlatformMaker": {"username": "maker@example.com", "tenantId": "tenant-id"},
    })
    phases = list(model.PHASE_REQUIRED_ACTIONS) if fully_complete else ["preflight", "entra", "workday-admin"]
    for phase in phases:
        _complete_phase(store, phase, set(model.PHASE_REQUIRED_ACTIONS[phase]))
    blocker = {
        "operation": "preflight", "errorType": "WorkdayConnectPreflightError",
        "message": "Saved Dataverse address differs from verified inventory.",
        "targetRecovery": {
            "kind": "dataverse-address-refresh", "agentId": "agent-id",
            "environmentId": "00000000-0000-4000-8000-000000000002",
            "tenantId": "tenant-id", "ring": "prod",
        },
    }
    return store, blocker


@pytest.mark.parametrize("change", [
    {"agentId": "other-agent"}, {"environmentId": "other-environment"},
    {"tenantId": "other-tenant"}, {"ring": "test"},
    {"makerUsername": "other@example.com"},
])
def test_address_recovery_never_preserves_evidence_for_a_different_identity(tmp_path, change):
    store, blocker = _address_recovery_target(tmp_path)
    before = store.load()
    blocker["targetRecovery"].update(change)
    assert store.record_address_recovery(blocker) is False
    after = store.load()
    assert after["phases"] == before["phases"]
    assert "addressRecovery" not in after["phases"]["preflight"]


def test_address_recovery_rejects_a_different_requested_maker(tmp_path):
    store, blocker = _address_recovery_target(tmp_path)
    assert store.record_address_recovery(blocker, maker_username="other@example.com") is False
    assert "addressRecovery" not in store.load()["phases"]["preflight"]


def test_address_recovery_blocks_otherwise_ready_connection_without_resetting_phases(tmp_path):
    import workday_connect_model as model

    store, blocker = _address_recovery_target(tmp_path, fully_complete=True)
    before = store.load()
    assert before["status"] == "ready"
    assert store.record_address_recovery(blocker) is True
    after = store.load()
    assert after["status"] == "in-progress"
    assert after["targets"]["dev"]["deploymentStatus"] == "blocked"
    assert model.next_phase_id(after) == "preflight"
    assert store.status()["nextPhaseId"] == "preflight"
    for phase in ("entra", "workday-admin", "connections", "runtime", "maker-validation"):
        assert after["phases"][phase] == before["phases"][phase]
    model.validate_state(after)
    store.set_phase_status("preflight", "complete")
    assert store.status()["status"] == "ready"
    assert "targetRecovery" not in store.status()


def test_environment_id_alias_preserves_evidence_but_actual_change_invalidates(tmp_path):
    store, blocker = _address_recovery_target(tmp_path)
    assert store.record_address_recovery(blocker)
    before = store.load()
    store.merge_section("scope", {"environmentId": "Default-" + before["scope"]["environmentId"]})
    aliased = store.load()
    assert aliased["phases"] == before["phases"]
    assert aliased["lifecycle"]["correlationId"] == before["lifecycle"]["correlationId"]
    store.merge_section("scope", {"environmentId": "00000000-0000-4000-8000-000000000003"})
    changed = store.load()
    assert "addressRecovery" not in changed["phases"]["preflight"]
    assert changed["phases"]["entra"]["status"] == "pending"
    assert changed["phases"]["entra"]["evidence"] == []


@pytest.mark.parametrize("invalid", [
    {"makerUsername": ""}, {"ring": "unsupported"},
])
def test_invalid_address_recovery_is_rejected_by_state_validation(tmp_path, invalid):
    import workday_connect_model as model

    store, blocker = _address_recovery_target(tmp_path)
    assert store.record_address_recovery(blocker)
    state = store.load()
    state["phases"]["preflight"]["addressRecovery"]["targetRecovery"].update(invalid)
    model.synchronize_active_target(state)
    with pytest.raises(model.WorkdayConnectModelError, match="address recovery"):
        model.validate_state(state)


def _set_foundation_data(store, *, workday_tenant: str = "contoso") -> None:
    store.merge_section(
        "identifiers",
        {
            "entraAppId": "app-id",
            "entraAppObjectId": "app-object-id",
            "entraServicePrincipalId": "service-principal-id",
            "entraAppIdUri": "api://app-id",
            "connectorResourceUri": f"http://www.workday.com/{workday_tenant}",
            "microsoftEntraIdentifier": (
                "https://sts.windows.net/tenant-id/"
            ),
            "entraLoginUrl": (
                "https://login.microsoftonline.com/tenant-id/saml2"
            ),
            "replyUrl": "https://www.workday.com/saml/acs",
            "workdaySamlEntityId": (f"http://www.workday.com/{workday_tenant}"),
            "scopeGuid": "scope-id",
            "signingCertificate": {
                "thumbprint": "thumbprint",
                "validFrom": "2026-01-01",
                "validTo": "2027-01-01",
            },
            "oauthClientId": "oauth-client-id",
        },
    )
    store.merge_section(
        "endpoints",
        {
            "oauthTokenUrl": "https://example.workday.com/oauth/token",
            "restBaseUrl": "https://example.workday.com/ccx/api",
            "soapBaseUrl": (
                f"https://example.workday.com/ccx/service/{workday_tenant}"
            ),
        },
    )


def test_promoted_target_reuses_complete_tenant_foundation(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.capture_tenant_foundation()
    dev_state = store.load()

    initialized, reused = store.record_and_initialize_promoted_target(
        "test",
        {
            "environmentId": "test-environment-id",
            "environmentUrl": "https://contoso-test.crm.dynamics.com",
            "tenantId": "tenant-id",
            "agentId": "test-agent-id",
            "agentSchemaName": "gptagent_copilotforemployeeselfservicehr",
            "agentSlug": "ess-hr",
            "almFamilyId": "family-id",
            "commitSha": "abc123",
            "sourceAgentId": "dev-agent-id",
        },
        ring="test",
    )

    assert reused is True
    assert initialized["activeTargetRealm"] == "test"
    assert initialized["phases"]["preflight"]["status"] == "complete"
    assert initialized["phases"]["entra"]["status"] == "complete"
    assert initialized["phases"]["workday-admin"]["status"] == "complete"
    assert initialized["phases"]["connections"]["status"] == "pending"
    assert initialized["targets"]["test"]["deploymentStatus"] == (
        "partially-configured"
    )
    assert initialized["targets"]["dev"]["phases"]["entra"] == (
        dev_state["phases"]["entra"]
    )
    assert any(
        evidence["action"] == "tenant-foundation-reused"
        for evidence in initialized["phases"]["entra"]["evidence"]
    )

    initialized["targets"]["dev"]["phases"]["workday-admin"]["evidence"].append(
        {
            "action": "tenant-foundation-reused",
            "outcome": "verified",
            "provenance": "stored-tenant-foundation",
        }
    )
    store.config_path.write_text(json.dumps(initialized), encoding="utf-8")
    resumed = store.load()

    assert resumed["activeTargetRealm"] == "test"
    assert resumed["phases"]["workday-admin"]["status"] == "complete"
    assert resumed["targets"]["test"]["phases"]["workday-admin"]["status"] == "complete"
    assert resumed["targets"]["dev"]["phases"]["entra"]["status"] == "complete"
    assert resumed["targets"]["dev"]["phases"]["workday-admin"]["status"] == "pending"
    assert resumed["targets"]["dev"]["deploymentStatus"] == "partially-configured"
    assert json.loads(store.config_path.read_text(encoding="utf-8")) == resumed


@pytest.mark.parametrize(
    "field", ["samlIdentifier", "connectorResourceUri", "applicationIdUri"]
)
def test_unconfirmed_legacy_uri_cannot_be_reused_from_foundation(tmp_path, field):
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore, WorkdayConnectStoreError

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section("scope", {
        "entraTenantId": "tenant-id",
        "workdayTenant": "contoso",
    })
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(store, phase_id, set(model.PHASE_REQUIRED_ACTIONS[phase_id]))
    store.capture_tenant_foundation()
    state = store.load()
    for record in state["tenantFoundation"]["phases"]["entra"]["evidence"]:
        (record.get("checks") or {}).pop(field, None)
    store.config_path.write_text(json.dumps(state), encoding="utf-8")
    saved = store.config_path.read_bytes()

    with pytest.raises(WorkdayConnectStoreError, match="legacy tenant foundation"):
        store.record_and_initialize_promoted_target("test", {
            "environmentId": "test-environment-id",
            "environmentUrl": "https://contoso-test.crm.dynamics.com",
            "tenantId": "tenant-id",
            "agentId": "test-agent-id",
            "agentSchemaName": "gptagent_copilotforemployeeselfservicehr",
            "agentSlug": "ess-hr",
            "almFamilyId": "family-id",
            "commitSha": "abc123",
            "sourceAgentId": "dev-agent-id",
        }, ring="test")
    assert store.config_path.read_bytes() == saved


def test_promoted_target_foundation_failure_is_atomic(
    tmp_path: Path,
) -> None:
    import pytest

    import workday_connect_model as model
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.capture_tenant_foundation()
    approved_state = store.load()

    with pytest.raises(
        WorkdayConnectStoreError,
        match="does not match the recorded Workday tenant foundation",
    ):
        store.record_and_initialize_promoted_target(
            "test",
            {
                "environmentId": "test-environment-id",
                "environmentUrl": "https://contoso-test.crm.dynamics.com",
                "tenantId": "different-tenant-id",
                "agentId": "test-agent-id",
                "agentSchemaName": (
                    "gptagent_copilotforemployeeselfservicehr"
                ),
                "agentSlug": "ess-hr",
                "almFamilyId": "family-id",
                "commitSha": "abc123",
                "sourceAgentId": "dev-agent-id",
            },
            ring="test",
        )

    assert store.load() == approved_state


def test_current_state_discards_legacy_workday_authorization_fields(
    tmp_path: Path,
) -> None:
    import json

    from workday_connect_model import default_state
    from workday_connect_store import WorkdayConnectStore

    state = default_state()
    workday = state["phases"]["workday-admin"]
    workday["administrator"]["partialEvidence"] = {
        "authorizationOutcome": "verified",
    }
    workday["administrator"]["invalidFields"] = [
        "authorizationRetestOutcome"
    ]
    workday["evidence"] = [
        {
            "action": "administrator-response-validated",
            "authorizationOutcome": "verified",
        }
    ]
    state["targets"]["dev"]["phases"] = state["phases"]
    path = (
        tmp_path
        / ".local"
        / "connect"
        / "workday-da"
        / "config.json"
    )
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(state), encoding="utf-8")

    normalized = WorkdayConnectStore(tmp_path).initialize()

    for phases in (
        normalized["phases"],
        normalized["targets"]["dev"]["phases"],
    ):
        phase = phases["workday-admin"]
        assert phase["administrator"]["partialEvidence"] == {}
        assert phase["administrator"]["invalidFields"] == []
        assert "authorizationOutcome" not in phase["evidence"][0]


def test_pre_v7_migration_preserves_existing_valid_tenant_foundation(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    captured = store.capture_tenant_foundation()["tenantFoundation"]
    state = store.load()
    state["schemaVersion"] = 5
    store_module._reset_phase(state["phases"]["preflight"])
    store_module._reset_phase(state["phases"]["entra"])
    _config_path(tmp_path).write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["tenantFoundation"] == captured
    assert upgraded["phases"]["preflight"]["status"] == "pending"


def test_endpoint_change_invalidates_workday_and_downstream_phases(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
        "maker-validation",
    ):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )

    state = store.merge_section(
        "endpoints",
        {"restBaseUrl": "https://example.workday.com/ccx/api"},
    )

    assert state["status"] == "in-progress"
    assert state["phases"]["preflight"]["status"] == "complete"
    assert state["phases"]["entra"]["status"] == "complete"
    assert state["phases"]["workday-admin"]["status"] == "pending"
    assert state["phases"]["connections"]["status"] == "pending"
    assert state["phases"]["runtime"]["status"] == "pending"
    assert state["phases"]["maker-validation"]["status"] == "pending"


def test_maker_change_preserves_reusable_tenant_foundation(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
        "maker-validation",
    ):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.capture_tenant_foundation()

    state = store.merge_section(
        "operators",
        {"powerPlatformMaker": {"username": "new@example.com"}},
    )

    assert state["status"] == "in-progress"
    assert all(phase["status"] == "pending" for phase in state["phases"].values())
    assert state["tenantFoundation"] is not None


def test_v2_state_is_downgraded_when_completion_has_no_evidence(
    tmp_path: Path,
) -> None:
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = store_module.default_state()
    state["schemaVersion"] = 2
    state["phases"]["preflight"]["status"] = "complete"
    state["status"] = "in-progress"
    path.write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["phases"]["preflight"]["status"] == "active"
    assert upgraded["migration"]["source"] == "workday-connect-state-v2"


def test_v3_runtime_completion_is_reopened_for_live_topic_proof(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["schemaVersion"] = 3
    for phase_id in (
        "preflight",
        "entra",
        "workday-admin",
        "connections",
        "runtime",
        "maker-validation",
    ):
        actions = set(model.PHASE_REQUIRED_ACTIONS[phase_id])
        actions.discard("workday-topics-activated")
        phase = state["phases"][phase_id]
        phase["status"] = "complete"
        phase["completedActions"] = sorted(actions)
        phase["evidence"] = [
            {"action": action, "outcome": "verified"} for action in sorted(actions)
        ]
    state["status"] = "ready"
    path.write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["status"] == "in-progress"
    assert upgraded["phases"]["entra"]["status"] == "pending"
    assert upgraded["phases"]["runtime"]["status"] == "pending"
    assert upgraded["phases"]["maker-validation"]["status"] == "pending"
    assert upgraded["migration"]["source"] == "workday-connect-state-v3"


def test_v4_migration_preserves_identifiers_without_inventing_resource_evidence(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    state = model.default_state()
    state["schemaVersion"] = 4
    state.pop("tenantFoundation")
    state["scope"].update(
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        }
    )
    state["identifiers"].update(
        {
            "entraAppId": "app-id",
            "entraAppObjectId": "app-object-id",
            "entraServicePrincipalId": "service-principal-id",
            "entraAppIdUri": "api://app-id",
            "microsoftEntraIdentifier": (
                "https://sts.windows.net/tenant-id/"
            ),
            "entraLoginUrl": (
                "https://login.microsoftonline.com/tenant-id/saml2"
            ),
            "replyUrl": "https://www.workday.com/saml/acs",
            "workdaySamlEntityId": "http://www.workday.com/contoso",
            "scopeGuid": "scope-id",
            "signingCertificate": {
                "thumbprint": "thumbprint",
                "validFrom": "2026-01-01",
                "validTo": "2027-01-01",
            },
            "oauthClientId": "oauth-client-id",
        }
    )
    state["endpoints"].update(
        {
            "oauthTokenUrl": "https://example.workday.com/oauth/token",
            "restBaseUrl": "https://example.workday.com/ccx/api",
            "soapBaseUrl": "https://example.workday.com/ccx/service/contoso",
        }
    )
    for phase_id in ("preflight", "entra", "workday-admin"):
        actions = sorted(model.PHASE_REQUIRED_ACTIONS[phase_id])
        phase = state["phases"][phase_id]
        phase["status"] = "complete"
        phase["completedActions"] = actions
        phase["evidence"] = [
            {"action": action, "outcome": "verified"} for action in actions
        ]
    path.write_text(json.dumps(state), encoding="utf-8")

    upgraded = store_module.WorkdayConnectStore(tmp_path).initialize()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["migration"]["source"] == "workday-connect-state-v4"
    assert upgraded["tenantFoundation"] is None
    assert upgraded["identifiers"]["workdaySamlEntityId"] == (
        "http://www.workday.com/contoso"
    )
    assert "connectorResourceUri" not in upgraded["identifiers"]
    assert path.with_name("config.pre-v12.json").exists()


def test_v7_ready_state_preserves_valid_employee_completion(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 7
    historical_v7_actions = {
        "preflight": ("verify-target", "verify-package"),
        "entra": (
            "exact-application-discovered",
            "administrator-configuration-verified",
        ),
        "workday-admin": ("administrator-response-validated",),
        "connections": ("physical-connections-verified",),
        "runtime": (
            "connection-references-bound",
            "runtime-flows-active",
            "delegated-authorization-configured",
            "runtime-template-configured",
            "user-context-v2-configured",
            "agent-parameter-sharing-verified",
            "flow-attachment-confirmed",
            "workday-topics-activated",
        ),
        "maker-validation": ("signed-in-scenario",),
    }
    for phase_id, phase in document["phases"].items():
        phase.pop("validationProfiles")
        phase.pop("employeeTestAttempt", None)
        for action in historical_v7_actions[phase_id]:
            phase["completedActions"].append(action)
            evidence = {"action": action, "outcome": "verified"}
            if (
                phase_id == "maker-validation"
                and action == "signed-in-scenario"
            ):
                evidence["timestamp"] = "2026-09-28T12:00:00Z"
            phase["evidence"].append(evidence)
        phase["status"] = "complete"
    document["status"] = "ready"
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    upgraded = WorkdayConnectStore(tmp_path).load()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["status"] == "ready"
    assert upgraded["phases"]["maker-validation"]["status"] == "complete"
    assert upgraded["migration"]["flightcheckBaselineRequired"] is False
    assert (
        upgraded["migration"]["flightcheckBaselineOutcome"]
        == "legacy-ready-preserved"
    )
    assert upgraded["migration"]["legacyReady"] is True
    assert upgraded["phases"]["runtime"]["status"] == "complete"
    assert upgraded["phases"]["connections"]["completedActions"] == [
        "physical-connections-verified",
        "verify-package",
    ]
    assert all(
        phase["validationProfiles"] == {}
        for phase in upgraded["phases"].values()
    )


def test_v7_ready_migration_cannot_accept_stale_maker_evidence(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    document = model.default_state()
    document["schemaVersion"] = 7
    for phase_id, phase in document["phases"].items():
        phase.pop("validationProfiles")
        phase.pop("employeeTestAttempt", None)
        actions = (
            ("signed-in-scenario",)
            if phase_id == "maker-validation"
            else model.PHASE_REQUIRED_ACTIONS[phase_id]
        )
        for action in actions:
            phase["completedActions"].append(action)
            phase["evidence"].append(
                {"action": action, "outcome": "verified"}
            )
        phase["status"] = "complete"
    document["status"] = "ready"
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    store = WorkdayConnectStore(tmp_path)
    store.load()

    state = store.load()
    maker_validation = state["phases"]["maker-validation"]
    assert maker_validation["status"] == "active"
    assert maker_validation["completedActions"] == []
    assert maker_validation["evidence"] == []
    assert "employeeTestAttempt" not in maker_validation
    assert (
        state["migration"]["flightcheckBaselineOutcome"]
        == "maker-validation-required"
    )

    with pytest.raises(
        WorkdayConnectStoreError,
        match="Complete maker validation",
    ):
        store.complete_flightcheck_migration()


def test_v9_incomplete_employee_attempt_is_discarded(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 9
    runtime_plan = {
        "phase": "runtime",
        "scope": {"environmentId": "environment-id"},
        "actions": ["Configure runtime"],
        "flows": [{"name": "REST", "workflowId": "flow-id"}],
    }
    runtime = document["phases"]["runtime"]
    runtime["approvedPlan"] = runtime_plan
    runtime["approvedPlanHash"] = model.plan_hash(runtime_plan)
    for phase_id, phase in document["phases"].items():
        phase.pop("validationProfiles")
        phase.pop("employeeTestAttempt", None)
        actions = (
            ("signed-in-scenario",)
            if phase_id == "maker-validation"
            else model.PHASE_REQUIRED_ACTIONS[phase_id]
        )
        for action in actions:
            evidence = {"action": action, "outcome": "verified"}
            if (
                phase_id == "runtime"
                and action == "flow-attachment-confirmed"
            ):
                evidence["flowNames"] = ["REST"]
            if (
                phase_id == "maker-validation"
                and action == "signed-in-scenario"
            ):
                evidence["timestamp"] = "2026-09-28T12:00:00Z"
            phase["completedActions"].append(action)
            phase["evidence"].append(evidence)
        phase["status"] = "complete"
    maker_validation = document["phases"]["maker-validation"]
    maker_validation["status"] = "active"
    maker_validation["completedActions"] = []
    maker_validation["evidence"] = []
    maker_validation["employeeTestAttempt"] = {
        "attemptId": "legacy-attempt",
        "scenarioId": "workday-signed-in-employee-read",
        "status": "validating",
        "startedAt": "2026-09-28T12:00:00Z",
        "completedAt": "2026-09-28T12:01:00Z",
        "expectedFlowIds": ["flow-id"],
        "clockSkewSeconds": 120,
        "targetFingerprint": "legacy-fingerprint",
        "correlationMode": "bounded-window-flow-set",
        "outcome": "",
    }
    document["status"] = "in-progress"
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    store = WorkdayConnectStore(tmp_path)
    state = store.load()
    maker_validation = state["phases"]["maker-validation"]

    assert state["schemaVersion"] == 12
    assert state["status"] == "in-progress"
    assert maker_validation["status"] == "active"
    assert maker_validation["completedActions"] == []
    assert maker_validation["evidence"] == []
    assert "employeeTestAttempt" not in maker_validation
    assert maker_validation["validationProfiles"] == {}
    assert state["migration"]["source"] == "workday-connect-state-v9"
    assert path.with_name("config.pre-v12.json").exists()


def test_v11_migration_renames_all_validation_state(
    tmp_path: Path,
) -> None:
    from copy import deepcopy

    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 11
    document["operators"]["snapshot"] = "active"
    document["migration"] = {
        "flightcheckBaselineOutcome": "employee-validation-required",
    }
    document["targets"]["dev"]["operators"]["snapshot"] = "dev-only"
    document["targets"]["test"] = deepcopy(document["targets"]["dev"])
    document["targets"]["test"]["realm"] = "test"
    document["targets"]["test"]["operators"]["snapshot"] = "stale-test"
    document["activeTargetRealm"] = "test"

    def use_legacy_contract(
        container: dict,
        attempt_id: str,
    ) -> None:
        phases = container["phases"]
        legacy = phases.pop("maker-validation")
        legacy["employeeTestAttempt"] = {
            "attemptId": attempt_id,
            "status": "validating",
        }
        phases["employee-validation"] = legacy
        lifecycle = container["lifecycle"]
        lifecycle["phaseDurationsMs"]["employee-validation"] = (
            lifecycle["phaseDurationsMs"].pop("maker-validation")
        )
        lifecycle["activePhaseStartedAt"]["employee-validation"] = (
            lifecycle["activePhaseStartedAt"].pop("maker-validation")
        )
        lifecycle["eventMarkers"] = ["blocked|employee-validation"]
        lifecycle["journal"] = [
            {
                "sequence": 1,
                "correlationId": lifecycle["correlationId"],
                "event": "blocked",
                "phase": "employee-validation",
                "outcome": "blocked",
                "blockerCategory": "platform",
                "remediationId": "",
                "durationMs": 0,
                "retryCount": 0,
                "resumeCount": 0,
                "timestamp": "2026-09-28T00:00:00Z",
            }
        ]

    use_legacy_contract(document, "active-attempt")
    use_legacy_contract(document["targets"]["dev"], "dev-attempt")
    use_legacy_contract(document["targets"]["test"], "test-attempt")

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    state = WorkdayConnectStore(tmp_path).load()

    assert state["schemaVersion"] == 12
    assert state["migration"]["flightcheckBaselineOutcome"] == (
        "maker-validation-required"
    )
    assert state["operators"]["snapshot"] == "active"
    assert state["targets"]["dev"]["operators"]["snapshot"] == "dev-only"
    assert state["targets"]["test"]["operators"]["snapshot"] == "active"
    for container in (
        state,
        state["targets"]["dev"],
        state["targets"]["test"],
    ):
        assert "employee-validation" not in container["phases"]
        maker_validation = container["phases"]["maker-validation"]
        assert "employeeTestAttempt" not in maker_validation
        lifecycle = container["lifecycle"]
        assert "employee-validation" not in lifecycle["phaseDurationsMs"]
        assert "employee-validation" not in lifecycle[
            "activePhaseStartedAt"
        ]
        assert lifecycle["eventMarkers"] == ["blocked|maker-validation"]
        assert lifecycle["journal"][0]["phase"] == "maker-validation"

    backup = path.with_name("config.pre-v12.json")
    assert backup.exists()
    assert "employee-validation" in backup.read_text(encoding="utf-8")


def test_v11_migration_preserves_maker_remediation_state(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 11
    maker_validation = document["phases"]["maker-validation"]
    maker_validation["status"] = "blocked"
    maker_validation["completedActions"] = ["maker-smoke-test"]
    maker_validation["evidence"] = [
        {
            "action": "maker-smoke-test",
            "outcome": "verified",
            "timestamp": "2026-09-28T12:00:00Z",
        }
    ]
    maker_validation["blocker"] = {
        "operation": "record-validation",
        "errorType": "WorkdayAuthorizationRemediationRequired",
        "message": "Retest the affected Workday domain.",
        "remediationId": "WD-E2E-006",
        "scenarioName": "View my time off balance",
        "affectedDomain": "Worker Data: Time Off",
    }
    maker_validation["employeeTestAttempt"] = {
        "attemptId": "retired-attempt",
        "status": "validating",
    }
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    document["targets"]["dev"] = model.target_state_from_active(
        document,
        "dev",
    )

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    state = WorkdayConnectStore(tmp_path).load()
    maker_validation = state["phases"]["maker-validation"]

    assert maker_validation["status"] == "blocked"
    assert maker_validation["completedActions"] == ["maker-smoke-test"]
    assert maker_validation["evidence"][0]["action"] == "maker-smoke-test"
    assert maker_validation["blocker"]["remediationId"] == "WD-E2E-006"
    assert "employeeTestAttempt" not in maker_validation


def test_v11_migration_preserves_readiness_blocker(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 11
    maker_validation = document["phases"]["maker-validation"]
    maker_validation["status"] = "blocked"
    maker_validation["blocker"] = {
        "operation": "readiness-validation",
        "errorType": "FlightCheckExecutionError",
        "message": "The readiness profile could not complete.",
        "remediation": "Retry readiness validation.",
    }
    maker_validation["employeeTestAttempt"] = {
        "attemptId": "retired-attempt",
        "status": "validating",
    }
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    document["targets"]["dev"] = model.target_state_from_active(
        document,
        "dev",
    )

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    state = WorkdayConnectStore(tmp_path).load()
    maker_validation = state["phases"]["maker-validation"]

    assert maker_validation["status"] == "blocked"
    assert maker_validation["blocker"]["operation"] == (
        "readiness-validation"
    )
    assert "employeeTestAttempt" not in maker_validation


def test_v11_migration_resets_profiles_with_retired_attempt(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 11
    maker_validation = document["phases"]["maker-validation"]
    maker_validation["status"] = "active"
    maker_validation["employeeTestAttempt"] = {
        "attemptId": "retired-attempt",
        "status": "validating",
    }
    maker_validation["status"] = "blocked"
    maker_validation["blocker"] = {
        "operation": "record-validation",
        "errorType": "WorkdayConnectContractError",
        "message": "Non-maker validation is a post-skill activity.",
    }
    maker_validation["validationProfiles"] = {
        "workday-da:post-runtime": {
            "profile": "workday-da:post-runtime",
            "sourceProfile": "workday-da:post-runtime",
            "schemaVersion": "flightcheck.result.v2",
            "overall": "READY",
            "target": {
                "realm": "dev",
                "environmentId": "",
                "environmentUrl": "",
                "tenantId": "",
                "agentSlug": "",
                "agentSchemaName": "",
                "agentId": "",
            },
            "checkpointStatuses": {"WD-DA-FLOW-001": "Passed"},
            "acceptedSuppressions": [],
            "remediationIds": [],
            "accepted": True,
            "migrationBaseline": False,
            "inputFingerprint": "0" * 64,
            "validatedAt": "2026-09-28T12:00:00Z",
        }
    }
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    document["targets"]["dev"] = model.target_state_from_active(
        document,
        "dev",
    )

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    state = WorkdayConnectStore(tmp_path).load()
    maker_validation = state["phases"]["maker-validation"]

    assert maker_validation["status"] == "pending"
    assert maker_validation["blocker"] is None
    assert maker_validation["validationProfiles"] == {}
    assert "employeeTestAttempt" not in maker_validation


def test_v11_migration_applies_current_state_repairs(
    tmp_path: Path,
) -> None:
    from copy import deepcopy

    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 11
    document["targets"]["test"] = deepcopy(document["targets"]["dev"])
    document["targets"]["test"]["realm"] = "test"

    def add_legacy_state(container: dict) -> None:
        workday_admin = container["phases"]["workday-admin"][
            "administrator"
        ]
        workday_admin["partialEvidence"] = {
            "authorizationOutcome": "passed",
        }
        workday_admin["invalidFields"] = [
            "authorizationRetestOutcome",
        ]
        container["phases"]["employee-validation"] = container[
            "phases"
        ].pop("maker-validation")
        lifecycle = container["lifecycle"]
        lifecycle.pop("phaseDurationsMs")
        lifecycle.pop("activePhaseStartedAt")
        lifecycle.pop("eventMarkers")
        lifecycle["journal"] = [
            {
                "sequence": 1,
                "event": "blocked",
                "phase": "employee-validation",
                "outcome": "blocked",
                "blockerCategory": "employee-authentication",
                "durationMs": 0,
                "retryCount": 0,
                "resumeCount": 0,
                "timestamp": "2026-09-28T00:00:00Z",
            }
        ]

    add_legacy_state(document)
    add_legacy_state(document["targets"]["dev"])
    add_legacy_state(document["targets"]["test"])

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    state = WorkdayConnectStore(tmp_path).load()

    for container in (state, state["targets"]["test"]):
        administrator = container["phases"]["workday-admin"][
            "administrator"
        ]
        assert administrator["partialEvidence"] == {}
        assert administrator["invalidFields"] == []
        lifecycle = container["lifecycle"]
        assert set(lifecycle["phaseDurationsMs"]) == set(
            model.PHASE_REQUIRED_ACTIONS
        )
        assert set(lifecycle["activePhaseStartedAt"]) == set(
            model.PHASE_REQUIRED_ACTIONS
        )
        assert lifecycle["eventMarkers"] == [
            "blocked|maker-validation"
        ]
        event = lifecycle["journal"][0]
        assert event["phase"] == "maker-validation"
        assert event["blockerCategory"] == "auth"
        assert event["remediationId"] == ""
        assert event["correlationId"] == lifecycle["correlationId"]


def test_v11_migration_refreshes_valid_profile_fingerprints(
    tmp_path: Path,
) -> None:
    import workday_connect_flightcheck as flightcheck
    import workday_connect_model as model
    import workday_connect_store as store_module

    document = model.default_state()
    document["schemaVersion"] = 11
    preflight = document["phases"]["preflight"]
    for action in model.PHASE_REQUIRED_ACTIONS["preflight"]:
        preflight["completedActions"].append(action)
        preflight["evidence"].append(
            {"action": action, "outcome": "verified"}
        )
    preflight["status"] = "complete"
    document["phases"]["employee-validation"] = document["phases"].pop(
        "maker-validation"
    )
    legacy_effective = flightcheck.effective_validation_state(
        tmp_path,
        document,
    )
    preflight["validationProfiles"]["workday-da:setup-readiness"] = {
        "profile": "workday-da:setup-readiness",
        "sourceProfile": "workday-da:setup-readiness",
        "schemaVersion": "flightcheck.result.v2",
        "overall": "READY",
        "target": {
            "realm": "dev",
            "environmentId": "",
            "environmentUrl": "",
            "tenantId": "",
            "agentSlug": "",
            "agentSchemaName": "",
            "agentId": "",
        },
        "checkpointStatuses": {"DA-AGENT-001": "Passed"},
        "acceptedSuppressions": [],
        "remediationIds": [],
        "accepted": True,
        "migrationBaseline": False,
        "inputFingerprint": (
            store_module._legacy_validation_input_fingerprint(
                legacy_effective,
                "workday-da:setup-readiness",
            )
        ),
        "validatedAt": "2026-09-28T12:00:00Z",
    }
    document["targets"]["dev"] = model.target_state_from_active(
        document,
        "dev",
    )

    path = _config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    store = store_module.WorkdayConnectStore(tmp_path)

    state = store.load()
    profile = state["phases"]["preflight"]["validationProfiles"][
        "workday-da:setup-readiness"
    ]
    expected = flightcheck.validation_input_fingerprint(
        flightcheck.effective_validation_state(tmp_path, state),
        "workday-da:setup-readiness",
    )

    assert profile["inputFingerprint"] == expected
    preflight_status = next(
        phase
        for phase in store.status()["phases"]
        if phase["id"] == "preflight"
    )
    assert preflight_status["readiness"]["accepted"] is True


def test_v9_completed_employee_evidence_migrates_to_v10_ready(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 9
    for phase_id, phase in document["phases"].items():
        actions = (
            ("signed-in-scenario",)
            if phase_id == "maker-validation"
            else model.PHASE_REQUIRED_ACTIONS[phase_id]
        )
        for action in actions:
            evidence = {"action": action, "outcome": "verified"}
            if action == "signed-in-scenario":
                evidence["timestamp"] = "2026-09-28T12:00:00Z"
            phase["completedActions"].append(action)
            phase["evidence"].append(evidence)
        phase["status"] = "complete"
    document["status"] = "ready"
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    state = WorkdayConnectStore(tmp_path).load()

    assert state["schemaVersion"] == 12
    assert state["status"] == "ready"
    employee = state["phases"]["maker-validation"]
    assert employee["status"] == "complete"
    assert employee["completedActions"] == ["maker-smoke-test"]
    assert employee["evidence"] == [
        {
            "action": "maker-smoke-test",
            "outcome": "verified",
            "timestamp": "2026-09-28T12:00:00Z",
            "legacyCompletionAction": "signed-in-scenario",
        }
    ]
    assert state["migration"]["source"] == "workday-connect-state-v9"
    assert path.with_name("config.pre-v12.json").exists()


def test_v7_migration_repairs_malformed_backup(tmp_path: Path) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 7
    for phase in document["phases"].values():
        phase.pop("validationProfiles")
        phase.pop("employeeTestAttempt", None)
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    backup = path.with_name("config.pre-v12.json")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    backup.write_text('{"schemaVersion": 7}', encoding="utf-8")

    WorkdayConnectStore(tmp_path).load()

    assert json.loads(backup.read_text(encoding="utf-8")) == document


def test_v8_package_evidence_moves_from_preflight_to_connections(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 8
    preflight = document["phases"]["preflight"]
    preflight["status"] = "complete"
    preflight["completedActions"] = ["verify-target", "verify-package"]
    package_evidence = {
        "action": "verify-package",
        "outcome": "passed",
        "packageSchema": "msdyn_EssWorkdayRuntime",
        "packageInstalled": True,
    }
    preflight["evidence"] = [
        {"action": "verify-target", "outcome": "passed"},
        package_evidence,
    ]
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    upgraded = WorkdayConnectStore(tmp_path).load()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["phases"]["preflight"]["completedActions"] == [
        "verify-target"
    ]
    assert upgraded["phases"]["preflight"]["evidence"] == [
        {"action": "verify-target", "outcome": "passed"}
    ]
    connections = upgraded["phases"]["connections"]
    assert connections["completedActions"] == ["verify-package"]
    assert connections["evidence"] == [package_evidence]
    assert path.with_name("config.pre-v12.json").exists()


def test_v8_package_action_without_evidence_is_safely_reopened(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 8
    preflight = document["phases"]["preflight"]
    preflight["status"] = "complete"
    preflight["completedActions"] = ["verify-target", "verify-package"]
    preflight["evidence"] = [{"action": "verify-target", "outcome": "passed"}]
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    upgraded = WorkdayConnectStore(tmp_path).load()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["phases"]["preflight"]["status"] == "complete"
    assert upgraded["phases"]["preflight"]["completedActions"] == [
        "verify-target"
    ]
    assert upgraded["phases"]["connections"]["completedActions"] == []


def test_v8_ready_state_preserves_valid_employee_completion(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    document = model.default_state()
    document["schemaVersion"] = 8
    historical_v8_actions = {
        "preflight": ("verify-target", "verify-package"),
        "entra": (
            "exact-application-discovered",
            "administrator-configuration-verified",
        ),
        "workday-admin": ("administrator-response-validated",),
        "connections": ("physical-connections-verified",),
        "runtime": (
            "connection-references-bound",
            "runtime-flows-active",
            "delegated-authorization-configured",
            "runtime-template-configured",
            "user-context-v2-configured",
            "agent-parameter-sharing-verified",
            "flow-attachment-confirmed",
            "workday-topics-activated",
        ),
        "maker-validation": ("signed-in-scenario",),
    }
    for phase_id, phase in document["phases"].items():
        phase.pop("validationProfiles")
        phase.pop("employeeTestAttempt", None)
        for action in historical_v8_actions[phase_id]:
            phase["completedActions"].append(action)
            evidence = {"action": action, "outcome": "verified"}
            if (
                phase_id == "maker-validation"
                and action == "signed-in-scenario"
            ):
                evidence["timestamp"] = "2026-09-28T12:00:00Z"
            phase["evidence"].append(evidence)
        phase["status"] = "complete"
    document["status"] = "ready"
    path = tmp_path / ".local" / "connect" / "workday-da" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")

    upgraded = WorkdayConnectStore(tmp_path).load()

    assert upgraded["schemaVersion"] == 12
    assert upgraded["status"] == "ready"
    assert upgraded["migration"]["source"] == "workday-connect-state-v8"
    assert upgraded["migration"]["legacyReady"] is True
    assert upgraded["migration"]["flightcheckBaselineRequired"] is False
    assert (
        upgraded["migration"]["flightcheckBaselineOutcome"]
        == "legacy-ready-preserved"
    )
    assert upgraded["phases"]["runtime"]["status"] == "complete"
    assert upgraded["phases"]["maker-validation"]["status"] == "complete"


def test_operation_guard_rejects_overlapping_mutating_session(
    tmp_path: Path,
) -> None:
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    first = WorkdayConnectStore(tmp_path, lock_timeout=0.05)
    second = WorkdayConnectStore(tmp_path, lock_timeout=0.05)

    with first.operation_guard():
        with pytest.raises(
            WorkdayConnectStoreError,
            match="Another /connect workday session",
        ):
            with second.operation_guard():
                pass


def test_profile_blocking_preserves_lifecycle_evidence_and_plans(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_flightcheck import (
        effective_validation_state,
        validation_input_fingerprint,
    )
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    for phase_id in ("preflight", "entra", "workday-admin", "connections"):
        for action in model.PHASE_REQUIRED_ACTIONS[phase_id]:
            store.complete_action(
                phase_id,
                action,
                evidence={"outcome": "verified"},
            )
        store.set_phase_status(phase_id, "complete")
    plan = {
        "phase": "runtime",
        "scope": {"environmentId": "environment-id"},
        "actions": ["Configure runtime"],
    }
    store.approve_plan("runtime", plan)
    store.complete_action(
        "runtime",
        "runtime-template-configured",
        evidence={"outcome": "verified"},
    )

    state = store.block_validation_profile(
        "runtime",
        "workday-da:dataverse-ready",
        error_type="flightcheck-profile-not-ready",
        message="Runtime readiness needs remediation.",
        customer_remediation="Review Runtime and retry.",
        input_fingerprint=validation_input_fingerprint(
            effective_validation_state(tmp_path, store.load()),
            "workday-da:dataverse-ready",
        ),
        source_profile="workday-da:dataverse-ready",
    )

    runtime = state["phases"]["runtime"]
    assert runtime["status"] == "blocked"
    assert runtime["completedActions"] == ["runtime-template-configured"]
    assert runtime["evidence"][0]["outcome"] == "verified"
    assert runtime["approvedPlan"] == plan


def test_completed_phase_evidence_refresh_clears_stale_profile(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_flightcheck import (
        effective_validation_state,
        validation_input_fingerprint,
    )
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "environmentId": "environment-id",
            "dataverseUrl": "https://example.crm.dynamics.com",
            "entraTenantId": "tenant-id",
            "agent": {
                "slug": "ess-hr",
                "schemaName": "contoso_agent",
                "botId": "bot-id",
            },
        },
    )
    store.merge_section(
        "operators",
        {"powerPlatformMaker": {"username": "maker@example.com"}},
    )
    _complete_phase(
        store,
        "preflight",
        set(model.PHASE_REQUIRED_ACTIONS["preflight"]),
    )
    current = store.load()
    store.record_validation_profile(
        "preflight",
        {
            "profile": "workday-da:setup-readiness",
            "sourceProfile": "workday-da:setup-readiness",
            "schemaVersion": "flightcheck.result.v2",
            "overall": "READY",
            "target": {
                "realm": "dev",
                "environmentId": "environment-id",
                "environmentUrl": "https://example.crm.dynamics.com",
                "tenantId": "tenant-id",
                "agentSlug": "ess-hr",
                "agentSchemaName": "contoso_agent",
                "agentId": "bot-id",
            },
            "checkpointStatuses": {"DA-AGENT-001": "Passed"},
            "acceptedSuppressions": [],
            "remediationIds": [],
            "accepted": True,
            "migrationBaseline": False,
            "inputFingerprint": validation_input_fingerprint(
                effective_validation_state(tmp_path, current),
                "workday-da:setup-readiness",
            ),
            "validatedAt": "2026-09-28T12:00:00Z",
        },
    )

    state = store.complete_action(
        "preflight",
        "verify-target",
        evidence={"outcome": "verified", "environmentId": "changed"},
    )

    assert state["phases"]["preflight"]["status"] == "active"
    assert state["phases"]["preflight"]["validationProfiles"] == {}
    assert state["phases"]["entra"]["status"] == "pending"


def test_successful_retry_persists_current_readiness_fingerprint(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_flightcheck import (
        effective_validation_state,
        validation_input_fingerprint,
    )
    from workday_connect_store import WorkdayConnectStore

    profile = "workday-da:setup-readiness"
    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    _complete_phase(
        store,
        "preflight",
        set(model.PHASE_REQUIRED_ACTIONS["preflight"]),
    )
    store.block_validation_profile(
        "preflight",
        profile,
        error_type="flightcheck-client-unavailable",
        message="Readiness client unavailable.",
        customer_remediation="Sign in and retry.",
        input_fingerprint=validation_input_fingerprint(
            effective_validation_state(tmp_path, store.load()),
            profile,
        ),
        source_profile=profile,
    )
    blocked = store.load()
    blocked_fingerprint = validation_input_fingerprint(
        effective_validation_state(tmp_path, blocked),
        profile,
    )
    updated = store.record_validation_profile(
        "preflight",
        {
            "profile": profile,
            "sourceProfile": profile,
            "schemaVersion": "flightcheck.result.v2",
            "overall": "READY",
            "target": {
                "realm": "dev",
                "environmentId": "",
                "environmentUrl": "",
                "tenantId": "",
                "agentSlug": "",
                "agentSchemaName": "",
                "agentId": "",
            },
            "checkpointStatuses": {
                "DA-AGENT-001": "Passed",
                "DA-CONTENT-001": "Passed",
            },
            "acceptedSuppressions": [],
            "remediationIds": [],
            "accepted": True,
            "migrationBaseline": False,
            "inputFingerprint": blocked_fingerprint,
        },
    )
    store.set_phase_status("preflight", "complete")

    persisted = updated["phases"]["preflight"]["validationProfiles"][profile]
    assert persisted["inputFingerprint"] != blocked_fingerprint
    assert store.status()["phases"][0]["readiness"]["accepted"] is True


def test_profile_result_is_rejected_after_target_changes(
    tmp_path: Path,
) -> None:
    from workday_connect_flightcheck import evaluate_contract
    from workday_connect_store import (
        WorkdayConnectStore,
        WorkdayConnectStoreError,
    )

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "environmentId": "environment-a",
            "dataverseUrl": "https://a.crm.dynamics.com",
            "entraTenantId": "tenant-id",
            "agent": {
                "slug": "ess-hr",
                "schemaName": "contoso_agent",
                "botId": "bot-id",
            },
        },
    )
    store.merge_section(
        "operators",
        {"powerPlatformMaker": {"username": "maker@example.com"}},
    )
    state = store.load()
    checkpoints = [
        "DA-AGENT-001",
        "DA-CONTENT-001",
    ]
    context = {
        "realm": "dev",
        "environmentId": "environment-a",
        "environmentUrl": "https://a.crm.dynamics.com",
        "tenantId": "tenant-id",
        "agentSlug": "ess-hr",
        "agentSchemaName": "contoso_agent",
        "agentId": "bot-id",
    }
    summary = evaluate_contract(
        {
            "schemaVersion": "flightcheck.result.v2",
            "profile": "workday-da:setup-readiness",
            "profileCheckpoints": checkpoints,
            "profileFamilies": {},
            "emittedCheckpoints": checkpoints,
            "requestedValidationContext": context,
            "validationContext": context,
            "clientAvailability": {
                client: {
                    "required": True,
                    "available": True,
                    "authenticatedAccountVerified": True,
                }
                for client in ("agentbuilder",)
            },
            "executionErrors": [],
            "overall": "READY",
            "counts": {},
            "results": [
                {
                    "checkpointId": checkpoint,
                    "status": "Passed",
                    "severity": "Info",
                    "automationType": "Automated",
                    "remediationId": "",
                    "evidence": {},
                }
                for checkpoint in checkpoints
            ],
        },
        state,
        "workday-da:setup-readiness",
    )
    store.merge_section("scope", {"environmentId": "environment-b"})

    with pytest.raises(
        WorkdayConnectStoreError,
        match="state changed",
    ):
        store.record_validation_profile("preflight", summary)


def test_matching_foundation_keeps_workday_pending_after_entra_reread(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "agent": {"slug": "agent-a"},
            "environmentId": "environment-a",
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.capture_tenant_foundation()

    changed = store.merge_section(
        "scope",
        {
            "agent": {"slug": "agent-b"},
            "environmentId": "environment-b",
        },
    )
    assert changed["phases"]["workday-admin"]["status"] == "pending"
    assert changed["tenantFoundation"] is not None

    store.merge_section(
        "identifiers",
        {
            "signingCertificate": {
                "thumbprint": "TH UM BP RI NT",
                "validTo": "2027-01-01T12:00:00+00:00",
            }
        },
    )
    _complete_phase(
        store,
        "preflight",
        set(model.PHASE_REQUIRED_ACTIONS["preflight"]),
    )
    _complete_phase(
        store,
        "entra",
        set(model.PHASE_REQUIRED_ACTIONS["entra"]),
    )
    restored = store.load()

    assert restored["tenantFoundation"] is not None
    assert restored["phases"]["workday-admin"]["status"] == "pending"
    assert (
        restored["phases"]["workday-admin"]["administrator"]["substage"]
        == "not-started"
    )
    assert restored["phases"]["connections"]["status"] == "pending"
    assert restored["phases"]["workday-admin"]["evidence"] == []


def test_foundation_is_not_reused_for_a_different_workday_tenant(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    import workday_connect_store as store_module

    store = store_module.WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.capture_tenant_foundation()

    store.merge_section("scope", {"workdayTenant": "fabrikam"})
    restored = store.load()

    assert restored["tenantFoundation"] is None
    assert restored["phases"]["workday-admin"]["status"] == "pending"


@pytest.mark.parametrize("schema_version", [11, 12])
@pytest.mark.parametrize("operation", ["load", "initialize"])
def test_old_automatic_workday_completion_reopens_on_resume(
    tmp_path: Path,
    schema_version: int,
    operation: str,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {"entraTenantId": "tenant-id", "workdayTenant": "contoso"},
    )
    _set_foundation_data(store)
    for definition in model.PHASE_DEFINITIONS:
        phase_id = definition.identifier.value
        _complete_phase(store, phase_id, set(model.PHASE_REQUIRED_ACTIONS[phase_id]))
    state = store.capture_tenant_foundation()
    entra = state["phases"]["entra"]
    foundation = state["tenantFoundation"]
    state["schemaVersion"] = schema_version
    state["phases"]["workday-admin"]["evidence"].append(
        {
            "action": "tenant-foundation-reused",
            "outcome": "verified",
            "provenance": "stored-tenant-foundation",
        }
    )
    store.config_path.write_text(json.dumps(state), encoding="utf-8")

    resumed = getattr(store, operation)()

    assert resumed["status"] == "in-progress"
    assert resumed["phases"]["preflight"]["status"] == "complete"
    assert resumed["phases"]["entra"] == entra
    assert resumed["tenantFoundation"] == foundation
    for phase_id in ("workday-admin", "connections", "runtime", "maker-validation"):
        assert resumed["phases"][phase_id]["status"] == "pending"
        assert resumed["phases"][phase_id]["completedActions"] == []
        assert resumed["phases"][phase_id]["evidence"] == []
        assert resumed["phases"][phase_id]["validationProfiles"] == {}
    assert resumed["phases"]["workday-admin"]["administrator"]["partialEvidence"] == {}
    assert store.status()["nextPhaseId"] == "workday-admin"
    assert store.load() == resumed
    assert json.loads(store.config_path.read_text(encoding="utf-8")) == resumed


def test_workday_endpoint_drift_clears_tenant_foundation(
    tmp_path: Path,
) -> None:
    import workday_connect_model as model
    from workday_connect_store import WorkdayConnectStore

    store = WorkdayConnectStore(tmp_path)
    store.initialize()
    store.merge_section(
        "scope",
        {
            "entraTenantId": "tenant-id",
            "workdayTenant": "contoso",
        },
    )
    _set_foundation_data(store)
    for phase_id in ("preflight", "entra", "workday-admin"):
        _complete_phase(
            store,
            phase_id,
            set(model.PHASE_REQUIRED_ACTIONS[phase_id]),
        )
    store.capture_tenant_foundation()

    state = store.merge_section(
        "endpoints",
        {
            "restBaseUrl": "https://new.example.workday.com/ccx/api",
        },
    )

    assert state["tenantFoundation"] is None
