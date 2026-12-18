# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

import json

import adk_telemetry
import pytest
from auth_telemetry import auth_context, observe_auth, record_auth_result
from fetch_and_setup import connect_auth_context


@pytest.mark.parametrize(
    "error,outcome,category",
    [
        ("invalid_client", "failure", "authentication"),
        ("consent_required", "failure", "consent"),
        ("access_denied", "failure", "permissions"),
        ("user_cancelled", "cancelled", "unknown"),
        ("timeout", "timeout", "unknown"),
        ("private customer error", "failure", "unknown"),
    ],
)
def test_failed_sign_in_is_one_bounded_terminal_event(
    monkeypatch, error, outcome, category
):
    events = []
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )

    @observe_auth("agentbuilder")
    def authenticate():
        record_auth_result(
            {"error": error, "error_description": "secret token and username"},
            "interactive",
        )
        raise SystemExit(1)

    with pytest.raises(SystemExit):
        authenticate()
    assert len(events) == 1
    assert events[0]["outcome"] == outcome
    assert events[0]["error_category"] == category
    assert events[0]["defer_delivery"] is True
    assert "secret" not in str(events)


def test_auth_delivery_is_durable_without_blocking_caller(monkeypatch):
    events = []
    flushes = []
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr(
        adk_telemetry,
        "flush_deferred",
        lambda **kw: flushes.append(kw),
    )

    @observe_auth("dataverse")
    def authenticate():
        return "token"

    assert authenticate() == "token"
    assert events[0]["defer_delivery"] is True
    assert events[0].get("block") is None
    assert flushes == [{"timeout": 0}]


def test_silent_miss_then_success_is_not_two_attempts(monkeypatch):
    events = []
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )

    @observe_auth("dataverse")
    def authenticate():
        record_auth_result(None, "silent")
        record_auth_result(
            {"access_token": "must not emit", "id_token_claims": {"tid": "tenant"}},
            "interactive",
        )
        return "must not emit"

    assert authenticate() == "must not emit"
    assert len(events) == 1
    assert events[0]["outcome"] == "success"
    assert events[0]["method"] == "interactive"
    assert events[0]["error_category"] == ""
    assert "must not emit" not in str(events)


@pytest.mark.parametrize(
    "argv,capability,connector",
    [
        (["scripts/setup_existing_da.py", "attach"], "setup", ""),
        (["scripts/flightcheck/cli.py", "run"], "flightcheck", ""),
        (["scripts/planner/cli.py", "status"], "planner", ""),
        (["scripts/evaluation_runs.py", "run-prepared"], "evaluation_validate", ""),
        (["scripts/flow_run_inspect.py"], "workflow_test", ""),
        (["scripts/workday_connect.py", "status"], "connect", "workday"),
        (
            ["scripts/connect_servicenow_da.py", "status"],
            "connect",
            "servicenow",
        ),
    ],
)
def test_auth_attempt_infers_skill_from_process(
    monkeypatch, argv, capability, connector
):
    events = []
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr("sys.argv", argv)

    @observe_auth("agentbuilder")
    def authenticate():
        return "token"

    assert authenticate() == "token"
    assert events[0]["adk_capability"] == capability
    assert events[0]["connector"] == connector


def test_explicit_connect_context_overrides_process_inference(monkeypatch):
    events = []
    correlation_id = "11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr(
        "sys.argv",
        ["scripts/setup_existing_da.py", "attach"],
    )

    @observe_auth("agentbuilder")
    def authenticate():
        return "token"

    with auth_context(
        adk_capability="connect",
        connector="workday",
        correlation_id=correlation_id,
        step_id="runtime",
        validation_realm="test",
        target_ring="prod",
    ):
        assert authenticate() == "token"

    assert events[0]["adk_capability"] == "connect"
    assert events[0]["connector"] == "workday"
    assert events[0]["correlation_id"] == correlation_id
    assert events[0]["step_id"] == "runtime"
    assert events[0]["validation_realm"] == "test"
    assert events[0]["target_ring"] == "prod"


def test_stale_ca_connect_state_does_not_attribute_shared_auth(monkeypatch, tmp_path):
    events = []
    state_dir = tmp_path / ".local" / "connect" / "servicenow"
    state_dir.mkdir(parents=True)
    (state_dir / "telemetry.json").write_text(
        json.dumps(
            {
                "correlation_id": "11111111-2222-4333-8444-555555555555",
                "completed_steps": 3,
                "completed": False,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr("sys.argv", ["scripts/fetch_and_setup.py"])

    @observe_auth("dataverse")
    def authenticate():
        return "token"

    assert authenticate() == "token"
    assert events[0]["adk_capability"] == "setup"


def test_ca_connect_state_does_not_override_unrelated_auth(
    monkeypatch,
    tmp_path,
):
    events = []
    state_dir = tmp_path / ".local" / "connect" / "servicenow"
    state_dir.mkdir(parents=True)
    (state_dir / "telemetry.json").write_text(
        json.dumps(
            {
                "correlation_id": "11111111-2222-4333-8444-555555555555",
                "completed_steps": 1,
                "completed": False,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr("sys.argv", ["scripts/push.py"])

    @observe_auth("dataverse")
    def authenticate():
        return "token"

    assert authenticate() == "token"
    assert events[0]["adk_capability"] == "push"
    assert events[0]["connector"] == ""


def test_attribution_provider_failure_does_not_change_auth(monkeypatch):
    events = []
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr("sys.argv", ["scripts/discover_inventory.py"])

    @observe_auth("dataverse")
    def authenticate():
        return "token"

    with auth_context(
        provider=lambda: (_ for _ in ()).throw(RuntimeError("state unavailable"))
    ):
        assert authenticate() == "token"

    assert events[0]["adk_capability"] == "discover"
    assert events[0]["correlation_id"] == ""


def test_explicit_ca_connect_context_requires_matching_target(
    monkeypatch,
    tmp_path,
):
    events = []
    state_path = tmp_path / "telemetry.json"
    state_path.write_text(
        json.dumps(
            {
                "correlation_id": "11111111-2222-4333-8444-555555555555",
                "completed_steps": 3,
                "completed": False,
                "target_environment_url": "https://org.crm.dynamics.com",
                "target_agent_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    monkeypatch.setattr("sys.argv", ["scripts/fetch_and_setup.py"])

    @observe_auth("dataverse")
    def authenticate():
        return "token"

    with connect_auth_context(
        state_path,
        "https://other.crm.dynamics.com",
        "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
    ):
        authenticate()
    with connect_auth_context(
        state_path,
        "https://org.crm.dynamics.com",
        "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
    ):
        authenticate()

    assert events[0]["adk_capability"] == "setup"
    assert events[1]["adk_capability"] == "connect"
    assert events[1]["connector"] == "servicenow"
    assert events[1]["step_id"] == "test"


@pytest.mark.parametrize(
    "failure,outcome", [(KeyboardInterrupt, "cancelled"), (TimeoutError, "timeout")]
)
def test_interrupts_and_timeout_preserve_the_original_exception(
    monkeypatch, failure, outcome
):
    events = []
    monkeypatch.setattr(
        adk_telemetry, "emit_auth_attempt", lambda **kw: events.append(kw)
    )
    error = failure("private details")

    @observe_auth("flow")
    def authenticate():
        record_auth_result(None, "interactive")
        raise error

    with pytest.raises(failure) as raised:
        authenticate()
    assert raised.value is error
    assert events[0]["outcome"] == outcome


def test_telemetry_failure_does_not_change_success_or_failure(monkeypatch):
    def broken(**kwargs):
        raise RuntimeError("collector unavailable")

    monkeypatch.setattr(adk_telemetry, "emit_auth_attempt", broken)

    @observe_auth("agentbuilder")
    def successful():
        return ("token", "account")

    assert successful() == ("token", "account")
