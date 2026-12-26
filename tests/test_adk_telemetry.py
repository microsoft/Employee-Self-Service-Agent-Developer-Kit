# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""
Unit tests for ``adk_telemetry`` — the spec ``adk.*`` event SDK (Feature
#7403772) that rides the same Aria / 1DS OneCollector transport as
``flightcheck.telemetry``.

These are pure-logic / mocked-POST tests (no real network): the single HTTP
POST (``flightcheck.telemetry._post``) is monkeypatched. Per tests/AGENTS.md
the cassette/tier rules apply to checks that call external data APIs;
telemetry emits fire-and-forget events and produces no CheckResult, so it is
exercised here with mocks only — mirroring ``test_telemetry.py``.

What we lock down:
  * identity: random ``instance_id`` dedup + raw ``tenant_id``, no developer id.
  * common-dimensions shape + Common Schema 4.0 envelope.
  * error-field scrubbing/attachment (no paths / URLs / newlines leak).
  * consent: env override + ``~/.adk/config`` opt-out (README/CONTRIBUTING
    carry the disclosure; no runtime banner is printed).
  * session: persists across calls, rolls after the 30-min window.
  * run-index counter: per-agent within a session.
  * ikey resolution (shared default env, env override, raw-key override).
  * fail-open: a raising POST never propagates; the event is buffered, then
    a later successful POST flushes the buffer.
"""

from __future__ import annotations

import json
import ast
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import adk_telemetry as adk
from flightcheck import telemetry as _fc


def test_topic_test_crash_telemetry_remains_registered():
    assert adk.SCRIPT_ERROR_ENTRY_POINTS["topic_test"] == "topic_test"


@pytest.mark.parametrize("script_id", adk.SCRIPT_ERROR_ENTRY_POINTS)
def test_script_entry_point_observes_crash_without_changing_exception(script_id, monkeypatch, captured_post):
    """Execute the actual CLI guard with a failing main, without tenant operations."""
    monkeypatch.setattr(adk, "_SYNC", False)
    path = Path(adk.__file__).parent.joinpath(*script_id.split(".")).with_suffix(".py")
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    guard = tree.body[-1]
    assert isinstance(guard, ast.If)
    error = RuntimeError("customer content and secret must stay local")
    namespace = {"__name__": "__main__", "sys": sys}
    if script_id == "push":
        import push

        namespace.update({
            "_ensure_utf8_stdout": lambda: None,
            "MinimalBotEvaluationError": push.MinimalBotEvaluationError,
            "_exception_chain": push._exception_chain,
            "json": json,
        })
    exec(compile("def main():\n    raise failure\n", str(path), "exec"),
         {"failure": error}, namespace)
    namespace["cli"] = namespace["main"]
    with pytest.raises(RuntimeError) as raised:
        exec(compile(ast.Module(body=[guard], type_ignores=[]), str(path), "exec"), namespace)
    assert raised.value is error
    events = [event for event in _captured_events(captured_post) if event["name"] == adk.EVENT_SCRIPT_ERROR]
    assert len(events) == 1
    data = events[0]["data"]
    assert data["script_id"] == script_id
    assert data["failure_module"] == script_id
    assert data["failure_line"] == 2
    assert data["agent_type"] == "declarative_agent"
    assert "customer content" not in json.dumps(events)
    assert not any(
        event["name"] == "adk.capability.use"
        for event in _captured_events(captured_post)
    )


@pytest.mark.parametrize("failure", [OSError, ValueError])
def test_push_boundary_preserves_handled_error_evidence(failure, capsys, captured_post):
    import push

    error = failure("local operation failed")
    error.evidence = {"remoteSaveConfirmed": True}
    error.__cause__ = RuntimeError("original cause")
    path = Path(push.__file__)
    guard = ast.parse(path.read_text(encoding="utf-8-sig")).body[-1]

    def failed_main():
        raise error

    namespace = {
        "__name__": "__main__", "sys": sys, "json": json,
        "main": failed_main, "_ensure_utf8_stdout": lambda: None,
        "MinimalBotEvaluationError": push.MinimalBotEvaluationError,
        "_exception_chain": push._exception_chain,
    }
    with pytest.raises(SystemExit) as raised:
        exec(compile(ast.Module(body=[guard], type_ignores=[]), str(path), "exec"), namespace)
    assert raised.value.code == 1
    assert raised.value.__cause__ is error
    result = json.loads(capsys.readouterr().err)
    assert result["evidence"] == error.evidence
    assert result["errors"] == push._exception_chain(error)
    assert not captured_post


def test_script_error_payload_is_closed_and_never_formats_exception(monkeypatch, captured_post):
    class SensitiveError(Exception):
        def __str__(self):
            raise AssertionError("Exception formatting must not run")

    error = SensitiveError("employee salary=123", {"authorization": "secret"})
    secret_path = str(Path(adk.__file__).parent / "customer-folder" / "setup_existing_da.py")
    try:
        exec(compile("raise failure", secret_path, "exec"), {"failure": error})
    except SensitiveError as caught:
        adk.emit_script_error("setup_existing_da", caught, block=True)
    data = _last_activity(captured_post)["data"]
    common = set(adk.common_dimensions("cli"))
    assert set(data) == common | {
        "script_error_schema_version", "event_id", "script_id", "adk_capability",
        "failure_module", "failure_line", "error_category", "error_code", "error_message", "env",
    }
    assert data["failure_module"] == "unknown"
    assert data["failure_line"] == 0
    assert data["error_code"] == "UNHANDLED_EXCEPTION"
    assert data["error_message"] == "An unexpected exception caused the script to fail."
    assert all(value not in json.dumps(data) for value in (
        "SensitiveError", "employee salary", "authorization", "secret", "customer-folder",
    ))


def test_script_error_uses_deepest_allowed_frame_not_customer_frame(captured_post):
    root = Path(adk.__file__).parent
    namespace = {}
    exec(compile("def crash():\n    raise TypeError('employee data')\n",
                 str(root / "agentbuilder.py"), "exec"), namespace)
    try:
        exec(compile("crash()", str(root / "setup_existing_da.py"), "exec"), namespace)
    except TypeError as error:
        adk.emit_script_error("setup_existing_da", error, block=True)
    data = _last_activity(captured_post)["data"]
    assert data["failure_module"] == "agentbuilder"
    assert data["failure_line"] == 2
    assert data["error_category"] == "type"
    assert data["error_code"] == "UNHANDLED_TYPE_ERROR"
    assert "employee data" not in json.dumps(data)


def test_flightcheck_crash_reports_allowed_nested_module(captured_post):
    root = Path(adk.__file__).parent
    namespace = {}
    exec(compile("def crash():\n    raise ValueError('private check output')\n",
                 str(root / "flightcheck" / "runner.py"), "exec"), namespace)
    with pytest.raises(ValueError):
        with adk.script_error_boundary("flightcheck.cli"):
            namespace["crash"]()
    data = _last_activity(captured_post)["data"]
    assert data["script_id"] == "flightcheck.cli"
    assert data["adk_capability"] == "flightcheck"
    assert data["failure_module"] == "flightcheck.runner"
    assert data["failure_line"] == 2
    assert "private check output" not in json.dumps(data)


def test_nested_script_boundaries_emit_once(captured_post):
    with pytest.raises(KeyError):
        with adk.script_error_boundary("setup_existing_da"):
            with adk.script_error_boundary("reconcile_setup_agent"):
                raise KeyError("private key")
    errors = [event for event in _captured_events(captured_post) if event["name"] == adk.EVENT_SCRIPT_ERROR]
    assert len(errors) == 1
    assert errors[0]["data"]["script_id"] == "setup_existing_da"
    # A subsequent invocation is independent, not suppressed by the prior crash.
    with pytest.raises(ValueError):
        with adk.script_error_boundary("setup_existing_da"):
            raise ValueError("private value")
    errors = [event for event in _captured_events(captured_post) if event["name"] == adk.EVENT_SCRIPT_ERROR]
    assert len(errors) == 2
    assert errors[0]["data"]["event_id"] != errors[1]["data"]["event_id"]


@pytest.mark.parametrize("exit_exception", [SystemExit(0), SystemExit(1), SystemExit(2), KeyboardInterrupt()])
def test_script_boundary_excludes_normal_exits_and_cancellation(exit_exception, captured_post):
    with pytest.raises(type(exit_exception)) as raised:
        with adk.script_error_boundary("setup_existing_da"):
            raise exit_exception
    assert raised.value is exit_exception
    assert not captured_post


def test_script_boundary_success_and_handled_errors_do_not_emit(captured_post):
    with adk.script_error_boundary("setup_existing_da"):
        try:
            raise ValueError("expected validation failure")
        except ValueError:
            pass
    assert not captured_post


@pytest.mark.parametrize("failure_point", ["emit_script_error", "flush"])
def test_script_boundary_preserves_original_failure_when_reporting_breaks(monkeypatch, failure_point):
    def broken(*args, **kwargs):
        raise OSError("telemetry failure")

    monkeypatch.setattr(adk, "emit_script_error", lambda *args: None)
    monkeypatch.setattr(adk, failure_point, broken)
    error = RuntimeError("original crash")
    with pytest.raises(RuntimeError) as raised:
        with adk.script_error_boundary("setup_existing_da"):
            raise error
    assert raised.value is error


def test_script_error_opt_out_prevents_state_and_transport(monkeypatch, tmp_path, captured_post):
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    assert adk.emit_script_error("setup_existing_da", RuntimeError())["reason"] == "disabled"
    assert not captured_post
    assert not Path(adk.SESSION_PATH).exists()
    assert not Path(adk.BUFFER_PATH).exists()


def test_script_error_respects_persisted_opt_out(captured_post):
    adk.set_telemetry(False)
    assert adk.emit_script_error("setup_existing_da", RuntimeError())["reason"] == "disabled"
    assert not captured_post


def test_deferred_connect_lifecycle_is_durable_before_network(captured_post):
    result = adk.emit_connect_lifecycle(
        "invoked",
        connector="servicenow",
        correlation_id="11111111-2222-4333-8444-555555555555",
        defer_delivery=True,
    )

    assert result["buffered"] is True
    assert captured_post == []
    buffered = [
        json.loads(line)
        for line in Path(adk.BUFFER_PATH).read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert [event["name"] for event in buffered] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CONNECT_LIFECYCLE,
    ]

    adk.flush_deferred()

    assert [event["name"] for event in _captured_events(captured_post)] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CONNECT_LIFECYCLE,
    ]
    assert not Path(adk.BUFFER_PATH).exists()


@pytest.mark.parametrize("opt_out", ("environment", "persisted"))
def test_deferred_flush_honors_opt_out_with_existing_queue(
    captured_post,
    monkeypatch,
    opt_out,
):
    Path(adk.BUFFER_PATH).parent.mkdir(parents=True, exist_ok=True)
    queued = adk.build_event("queued", {}, "o:test")
    Path(adk.BUFFER_PATH).write_text(
        json.dumps(queued) + "\n",
        encoding="utf-8",
    )
    if opt_out == "environment":
        monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    else:
        adk.set_telemetry(False)

    adk.flush_deferred()

    assert captured_post == []
    assert Path(adk.BUFFER_PATH).exists()


def test_script_error_rejects_ca_and_unregistered_scripts(monkeypatch, captured_post):
    assert adk.emit_script_error("customer-script-with-secret", RuntimeError())["reason"] == "unsupported-script"
    monkeypatch.setattr(_fc, "get_toolkit_git_branch", lambda: "main-ca")
    assert adk.emit_script_error("setup_existing_da", RuntimeError())["reason"] == "unsupported-agent-type"
    assert not captured_post


def test_script_error_delivery_retry_keeps_event_identity(monkeypatch):
    calls = []

    def failing_post(ikey, events):
        calls.extend(events)
        return 503

    monkeypatch.setattr(_fc, "_post", failing_post)
    adk.emit_script_error("setup_existing_da", RuntimeError(), block=True)
    original = next(event for event in calls if event["name"] == adk.EVENT_SCRIPT_ERROR)
    buffered = Path(adk.BUFFER_PATH).read_text(encoding="utf-8")
    assert original["data"]["event_id"] in buffered
    delivered = []
    monkeypatch.setattr(_fc, "_post", lambda ikey, events: delivered.extend(events) or 200)
    adk.emit_capability_use("setup", block=True)
    retried = [event for event in delivered if event["name"] == adk.EVENT_SCRIPT_ERROR]
    assert len(retried) == 1
    assert retried[0] == original


DEV_TOKEN = "08e397b2c6c243eeaeb341e111c36167"
PROD_TOKEN = "311254257bbc417e860c76781d4863c8"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """Redirect all ~/.adk state to tmp, force sync emit, reset identity.

    The module computes its CONFIG_DIR / *_PATH constants at import time from
    ``~``, so redirecting HOME after import is not enough — patch the module
    constants directly. Forcing ``_SYNC`` keeps emits on the calling thread so
    assertions are deterministic and no daemon threads escape the test.
    """
    cfg_dir = tmp_path / ".adk"
    monkeypatch.setattr(adk, "CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr(adk, "CONFIG_PATH", str(cfg_dir / "config"))
    monkeypatch.setattr(adk, "SESSION_PATH", str(cfg_dir / "session.json"))
    monkeypatch.setattr(adk, "BUFFER_PATH", str(cfg_dir / "telemetry-buffer.ndjson"))
    monkeypatch.setattr(adk, "RUNS_PATH", str(cfg_dir / "flightcheck-runs.json"))
    monkeypatch.setattr(adk, "_SYNC", True)
    monkeypatch.setattr(adk, "_IDENTITY", {"instance_id": "", "tenant_id": "", "tenant_name": ""})
    monkeypatch.setattr(_fc, "_TOOLKIT_RELEASE_LINE_PATH", str(tmp_path / "toolkit-release.json"))

    # Isolate the persisted tenant-name cache (.local/.tenant_name) to tmp so
    # tests never read/write the repo's real .local dir. adk_telemetry calls
    # these on _fc at runtime, so patching them here redirects the cache dir.
    _cache_dir = str(tmp_path / ".local")
    _real_cache, _real_get = _fc.cache_tenant_name, _fc.get_cached_tenant_name
    _real_cache_id, _real_get_id = _fc.cache_tenant_id, _fc.get_cached_tenant_id
    monkeypatch.setattr(
        _fc, "cache_tenant_name",
        lambda tid, name, local_dir=_cache_dir, source="organization": _real_cache(
            tid, name, local_dir=local_dir, source=source
        ),
    )
    monkeypatch.setattr(
        _fc, "get_cached_tenant_name",
        lambda tid, local_dir=_cache_dir: _real_get(tid, local_dir=local_dir),
    )
    monkeypatch.setattr(
        _fc, "cache_tenant_id",
        lambda tid, local_dir=_cache_dir: _real_cache_id(tid, local_dir=local_dir),
    )
    monkeypatch.setattr(
        _fc, "get_cached_tenant_id",
        lambda local_dir=_cache_dir: _real_get_id(local_dir=local_dir),
    )

    for var in (
        "ESS_ADK_TELEMETRY",
        "ESS_ADK_TELEMETRY_SYNC",
        "ESS_ADK_ARIA_ENV",
        "ESS_ADK_ARIA_IKEY",
        "ESS_ADK_VERSION",
    ):
        monkeypatch.delenv(var, raising=False)
    return cfg_dir


@pytest.mark.parametrize("release_line,expected", [("da", "declarative_agent"), ("ca", "custom_agent")])
def test_common_dimensions_use_distribution_family_without_relabeling_branch(tmp_path, monkeypatch, release_line, expected):
    (tmp_path / "toolkit-release.json").write_text(json.dumps({"releaseLine": release_line}), encoding="utf-8")
    monkeypatch.setattr(_fc, "get_toolkit_git_branch", lambda: "other")
    dims = adk.common_dimensions("cli")
    assert dims["agent_type"] == expected
    assert dims["toolkit_git_branch"] == "other"


@pytest.fixture
def captured_post(monkeypatch):
    """Patch the transport POST to record envelopes and return HTTP 200."""
    calls: list[tuple[str, list[dict]]] = []

    def _fake_post(ikey, envelopes):
        calls.append((ikey, envelopes))
        return 200

    monkeypatch.setattr(_fc, "_post", _fake_post)
    return calls


def _captured_events(calls):
    return [event for _, batch in calls for event in batch]


def _activity_events(calls):
    return [
        event
        for event in _captured_events(calls)
        if event["name"] != adk.EVENT_SESSION_START
    ]


def _last_activity(calls):
    return _activity_events(calls)[-1]


def _client_events_envelope(**overrides):
    envelope = {
        "schemaVersion": 2,
        "batchId": "batch-test",
        "mountId": "mount-test",
        "appName": "AgentIcon",
        "buildEnvironment": "dev",
        "buildNumber": "0",
        "toolCallId": "tool-test",
        "events": [
            {
                "eventName": "WidgetReady",
                "level": "info",
                "eventTimestamp": "2026-09-11T23:21:26.196Z",
                "timeSinceMount": 12,
                "sequenceNumber": 1,
                "locale": "en-US",
                "properties": {
                    "count": 1,
                    "flag": True,
                    "label": "loaded",
                    "tags": ["a", 2, False, None],
                },
            },
            {
                "eventName": "WidgetFunnelStage",
                "level": "info",
                "eventTimestamp": "2026-09-11T23:21:26.206Z",
                "timeSinceMount": 18.5,
                "sequenceNumber": 2,
                "properties": {"stage": "loaded"},
            },
        ],
    }
    envelope.update(overrides)
    events = envelope.get("events")
    if isinstance(events, list):
        normalized_events = []
        for index, event in enumerate(events):
            if not isinstance(event, dict):
                normalized_events.append(event)
                continue
            normalized = dict(event)
            normalized.setdefault("level", "info")
            normalized.setdefault("eventTimestamp", "2026-09-11T23:21:26.196Z")
            normalized.setdefault("timeSinceMount", index + 1)
            normalized.setdefault("sequenceNumber", index + 1)
            normalized_events.append(normalized)
        envelope["events"] = normalized_events
    return envelope


# --- identity (instance_id; no developer identity) ------------------------
def test_set_identity_stores_instance_and_raw_tenant(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    ident = adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab")
    # No developer/user identifier is ever collected.
    assert "developer_id" not in ident
    assert ident["instance_id"] == "install-guid-1"
    assert ident["tenant_id"] == "00000000-0000-0000-0000-0000000000ab"


def test_initialize_tenant_identity_uses_explicit_cache_root(tmp_path, monkeypatch):
    local_dir = str(tmp_path / "solution-local")
    tenant_id = "00000000-0000-0000-0000-0000000000ab"
    _fc.cache_tenant_name(tenant_id, "Contoso", local_dir=local_dir)
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")

    ident = adk.initialize_tenant_identity(tenant_id, local_dir=local_dir)

    assert ident["tenant_id"] == tenant_id
    assert ident["tenant_name"] == "Contoso"
    assert _fc.get_cached_tenant_id(local_dir=local_dir) == tenant_id


def test_set_identity_stores_tenant_name(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    ident = adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab", tenant_name="Contoso")
    assert ident["tenant_name"] == "Contoso"
    # Flows into every event's common dimensions (OII; privacy-approved).
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert dims["tenant_name"] == "Contoso"
    # Once resolved, the name is cached per-tenant and reused by later ADK
    # events that lack a Graph token to resolve it live (persist-and-reuse),
    # even when set_identity is later called for the same tenant without it.
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab")
    assert adk.common_dimensions(adk.SURFACE_CLI)["tenant_name"] == "Contoso"


def test_tenant_name_empty_when_never_resolved(monkeypatch):
    # No Graph-capable flow ever resolved a name for this tenant -> stays "".
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab")
    assert adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")["tenant_name"] == ""


def test_tenant_name_cache_not_reused_across_tenants(monkeypatch):
    # A name cached for 00000000-0000-0000-0000-0000000000ab must never be stamped on a different tenant's
    # events (the cache is keyed by tenant_id). Simulates a maker who resolved
    # 00000000-0000-0000-0000-0000000000ab via FlightCheck, then runs an ADK flow authenticated as 00000000-0000-0000-0000-0000000000cd.
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab", tenant_name="Contoso")  # seeds cache
    monkeypatch.setattr(
        adk, "_IDENTITY", {"instance_id": "", "tenant_id": "", "tenant_name": ""}
    )
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000cd")  # different tenant, no name available
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert dims["tenant_id"] == "00000000-0000-0000-0000-0000000000cd"
    assert dims["tenant_name"] == ""


def test_tenant_name_reused_by_later_process_without_identity(monkeypatch):
    # An ADK emit path (e.g. setup.py -> emit_agent_create) that never calls
    # set_identity should still pick up a name a prior FlightCheck run cached
    # for the same tenant, via the common_dimensions fallback.
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab", tenant_name="Contoso")  # FlightCheck run
    # Later process: fresh identity, no set_identity call, but tenant_id known.
    monkeypatch.setattr(
        adk, "_IDENTITY", {"instance_id": "", "tenant_id": "", "tenant_name": ""}
    )
    dims = adk.common_dimensions(adk.SURFACE_CLI, tenant_id="00000000-0000-0000-0000-0000000000ab")
    assert dims["tenant_name"] == "Contoso"


def test_tenant_id_reused_by_fresh_subprocess_without_identity(monkeypatch):
    # Reproduces the emit_capability.py shim scenario: SKILL.md steps launch
    # `python scripts/emit_capability.py <cap>` as a *fresh* Python subprocess,
    # which never calls set_identity. Without the on-disk tenant_id fallback,
    # such a subprocess emits with tenant_id="" -> classify_tenant("")=="unknown",
    # so the capability event never appears on the customer-filtered External
    # dashboard even though the maker's earlier auth flow knew the tenant.
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    # Auth flow (parent process) persists tenant_id.
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab")
    # Subprocess simulation: brand-new interpreter -> empty _IDENTITY, no
    # set_identity call.
    monkeypatch.setattr(
        adk, "_IDENTITY", {"instance_id": "", "tenant_id": "", "tenant_name": ""}
    )
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    # The persisted GUID is picked up and the event classifies as customer,
    # not unknown.
    assert dims["tenant_id"] == "00000000-0000-0000-0000-0000000000ab"
    assert dims["tenant_class"] == _fc.TENANT_CLASS_CUSTOMER


def test_tenant_id_explicit_kwarg_wins_over_cached(monkeypatch):
    # An explicit tenant_id passed by the caller must always win, even when a
    # different tenant_id sits in the on-disk cache (e.g. subprocess is
    # emitting on behalf of a specific tenant that isn't the last-cached one).
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab")  # writes 00000000-0000-0000-0000-0000000000ab to disk
    monkeypatch.setattr(
        adk, "_IDENTITY", {"instance_id": "", "tenant_id": "", "tenant_name": ""}
    )
    dims = adk.common_dimensions(adk.SURFACE_CLI, tenant_id="00000000-0000-0000-0000-0000000000cd")
    assert dims["tenant_id"] == "00000000-0000-0000-0000-0000000000cd"


def test_tenant_id_explicit_empty_kwarg_does_not_fall_back(monkeypatch):
    # An explicit empty tenant_id (caller genuinely knows there is none)
    # must NOT be overridden by the disk cache — that would leak a stale
    # tenant_id onto an event the caller deliberately marked anonymous.
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab")
    monkeypatch.setattr(
        adk, "_IDENTITY", {"instance_id": "", "tenant_id": "", "tenant_name": ""}
    )
    dims = adk.common_dimensions(adk.SURFACE_CLI, tenant_id="")
    assert dims["tenant_id"] == ""


def test_cache_tenant_id_round_trip_and_guards(tmp_path):
    d = str(tmp_path / "state")
    _fc.cache_tenant_id("00000000-0000-0000-0000-0000000000ab", local_dir=d)
    assert _fc.get_cached_tenant_id(local_dir=d) == "00000000-0000-0000-0000-0000000000ab"
    # Missing dir/file -> "".
    assert _fc.get_cached_tenant_id(local_dir=str(tmp_path / "nope")) == ""
    # Empty tenant_id is a no-op (never overwrite a valid cache with "").
    _fc.cache_tenant_id("", local_dir=d)
    assert _fc.get_cached_tenant_id(local_dir=d) == "00000000-0000-0000-0000-0000000000ab"
    # Whitespace is stripped on write.
    _fc.cache_tenant_id("  00000000-0000-0000-0000-0000000000cd  ", local_dir=d)
    assert _fc.get_cached_tenant_id(local_dir=d) == "00000000-0000-0000-0000-0000000000cd"


def test_cache_tenant_name_round_trip_and_guards(tmp_path):
    d = str(tmp_path / "state")
    # Round-trip for a matching tenant.
    _fc.cache_tenant_name("00000000-0000-0000-0000-0000000000ab", "Contoso", local_dir=d)
    assert _fc.get_cached_tenant_name("00000000-0000-0000-0000-0000000000ab", local_dir=d) == "Contoso"
    # Mismatched tenant never inherits the cached name.
    assert _fc.get_cached_tenant_name("00000000-0000-0000-0000-0000000000cd", local_dir=d) == ""
    # Missing dir/file -> "".
    assert _fc.get_cached_tenant_name("00000000-0000-0000-0000-0000000000ab", local_dir=str(tmp_path / "nope")) == ""
    # Malformed / non-dict cache content -> "" (defensive; never raises).
    import os as _os
    _os.makedirs(str(tmp_path / "bad"), exist_ok=True)
    with open(str(tmp_path / "bad" / _fc._TENANT_NAME_FILE), "w", encoding="utf-8") as _f:
        _f.write("not-json{{")
    assert _fc.get_cached_tenant_name("00000000-0000-0000-0000-0000000000ab", local_dir=str(tmp_path / "bad")) == ""
    with open(str(tmp_path / "bad" / _fc._TENANT_NAME_FILE), "w", encoding="utf-8") as _f:
        _f.write("[1, 2, 3]")
    assert _fc.get_cached_tenant_name("00000000-0000-0000-0000-0000000000ab", local_dir=str(tmp_path / "bad")) == ""
    # Empty inputs are no-ops (nothing cached, nothing returned).
    _fc.cache_tenant_name("", "Contoso", local_dir=d)
    _fc.cache_tenant_name("tenant-W", "", local_dir=d)
    assert _fc.get_cached_tenant_name("tenant-W", local_dir=d) == ""
    assert _fc.get_cached_tenant_name("", local_dir=d) == ""


def test_explicit_instance_id_overrides_persisted(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    ident = adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab", instance_id="explicit-2")
    assert ident["instance_id"] == "explicit-2"


def test_identity_flows_into_dimensions(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id="00000000-0000-0000-0000-0000000000ab", instance_id="inst-9")
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert "developer_id" not in dims
    assert dims["instance_id"] == "inst-9"
    # tenant_id is emitted RAW (approved Data Profile: OII, no transformation).
    assert dims["tenant_id"] == "00000000-0000-0000-0000-0000000000ab"


# --- tenant_class (internal vs customer; ADO 7558661) ---------------------
def test_classify_tenant_microsoft_corp_is_internal():
    assert _fc.classify_tenant(_fc.MICROSOFT_CORP_TENANT_ID) == "internal"
    # case / whitespace insensitive
    assert _fc.classify_tenant(f"  {_fc.MICROSOFT_CORP_TENANT_ID.upper()} ") == "internal"


def test_classify_tenant_other_tenant_is_customer():
    assert _fc.classify_tenant("11111111-1111-1111-1111-111111111111") == "customer"


def test_classify_tenant_empty_is_unknown():
    assert _fc.classify_tenant("") == "unknown"
    assert _fc.classify_tenant(None) == "unknown"


def test_classify_tenant_env_allowlist_extends(monkeypatch):
    extra = "abababab-abab-abab-abab-abababababab"
    monkeypatch.setenv("ESS_ADK_INTERNAL_TENANTS", f"{extra}, dead-beef")
    assert _fc.classify_tenant(extra) == "internal"
    assert _fc.classify_tenant("DEAD-BEEF") == "internal"
    # corp tenant is still internal alongside the env additions
    assert _fc.classify_tenant(_fc.MICROSOFT_CORP_TENANT_ID) == "internal"
    # an unrelated tenant is still customer
    assert _fc.classify_tenant("11111111-1111-1111-1111-111111111111") == "customer"


def test_classify_tenant_hardcoded_internal_dogfood_tenants(monkeypatch):
    # Well-known internal dogfood/demo tenants (EmployeeHub + the two Contoso
    # test tenancies surfaced by usage analysis) must classify as ``internal``
    # even when the env-var allow-list is empty. Without this, the External
    # dashboard silently attributes Microsoft-internal dogfooding to real
    # customers — the exact issue that motivated PR #242's customer-attribution
    # audit and this follow-up.
    monkeypatch.delenv("ESS_ADK_INTERNAL_TENANTS", raising=False)
    _fc._parse_internal_tenant_ids.cache_clear()
    assert _fc.classify_tenant(_fc.EMPLOYEEHUB_TENANT_ID) == "internal"
    assert _fc.classify_tenant(_fc.CONTOSO_INTERNAL_TENANT_ID) == "internal"
    assert _fc.classify_tenant(_fc.CRONTOSO_INTERNAL_TENANT_ID) == "internal"
    assert _fc.classify_tenant(_fc.COCREATE_TEST_TENANT_ID) == "internal"
    # Case / whitespace insensitive on the new hardcoded entries too.
    assert _fc.classify_tenant(f"  {_fc.CONTOSO_INTERNAL_TENANT_ID.upper()} ") == "internal"


@pytest.mark.parametrize(
    "tenant_id",
    _fc.KNOWN_NON_CUSTOMER_TEST_TENANT_IDS,
)
def test_known_non_customer_tenants_use_shared_classifier_and_adk_dimensions(
    monkeypatch, tenant_id,
):
    monkeypatch.delenv("ESS_ADK_INTERNAL_TENANTS", raising=False)
    assert _fc.classify_tenant(tenant_id) == _fc.TENANT_CLASS_INTERNAL
    assert _fc.classify_tenant(f" {tenant_id.upper()} ") == _fc.TENANT_CLASS_INTERNAL
    dimensions = adk.common_dimensions(adk.SURFACE_CLI, tenant_id=tenant_id)
    assert dimensions["tenant_class"] == _fc.TENANT_CLASS_INTERNAL
    assert dimensions["tenant_id"] == tenant_id


def test_customer_query_exclusions_match_known_non_customer_tenants():
    query_pack = (
        Path(__file__).parents[1]
        / "solutions"
        / "ess-maker-skills"
        / "scripts"
        / "telemetry_queries.kql"
    ).read_text(encoding="utf-8")

    for tenant_id in _fc.KNOWN_NON_CUSTOMER_TEST_TENANT_IDS:
        assert query_pack.count(tenant_id) == 1


def test_wsr_contoso_demo_tenant_is_internal(monkeypatch):
    monkeypatch.delenv("ESS_ADK_INTERNAL_TENANTS", raising=False)
    tenant_id = "811c4ca4-538a-4a66-8c4b-d29ab413b37f"
    assert _fc.classify_tenant(tenant_id) == _fc.TENANT_CLASS_INTERNAL
    assert adk.common_dimensions(adk.SURFACE_CLI, tenant_id=tenant_id)["tenant_class"] == "internal"


def test_classify_tenant_non_guid_maps_to_unknown():
    # Defense-in-depth: a non-empty tenant_id that isn't a canonical Entra
    # tenant GUID must NEVER classify as "customer" — otherwise the External
    # dashboard silently absorbs fixture / placeholder / garbage values into
    # the customer bucket (the exact regression that produced 391 fixture
    # leak events in prod before the autouse conftest guard landed). This is
    # a second safety net on top of _sanitize_tenant_id at set_identity
    # ingress: even if a bad value bypasses the sanitizer (test that
    # overrides ESS_ADK_TELEMETRY, hand-edited cache file, future caller
    # that skips set_identity entirely), classify_tenant still labels it
    # "unknown" so it's excluded from customer usage counts.
    assert _fc.classify_tenant("tenant-id") == "unknown"       # fixture leak
    assert _fc.classify_tenant("unknown") == "unknown"          # sentinel
    assert _fc.classify_tenant("Contoso") == "unknown"          # display name
    assert _fc.classify_tenant("11111111-1111-1111-1111-11111") == "unknown"  # short


def test_guid_re_matches_adk_telemetry():
    # adk_telemetry._GUID_RE and flightcheck.telemetry._GUID_RE must stay in
    # lock-step (this module cannot import from adk_telemetry, so the regex
    # is duplicated). A drift would let one entry point accept a value the
    # other rejects.
    assert adk._GUID_RE.pattern == _fc._GUID_RE.pattern


def test_get_cached_tenant_id_rejects_non_guid_legacy_string(tmp_path):
    # The legacy raw-string compatibility shim in get_cached_tenant_id must
    # validate against _GUID_RE before returning — otherwise a torn /
    # hand-edited / garbage .tenant_id file would ride onto real events.
    d = tmp_path / "state"
    d.mkdir()
    (d / _fc._TENANT_ID_FILE).write_text("tenant-id", encoding="utf-8")
    assert _fc.get_cached_tenant_id(local_dir=str(d)) == ""
    # A canonical raw-string GUID (older ADK builds) is still honored.
    (d / _fc._TENANT_ID_FILE).write_text(
        "ABCDEF01-2345-6789-abcd-ef0123456789", encoding="utf-8"
    )
    assert (
        _fc.get_cached_tenant_id(local_dir=str(d))
        == "abcdef01-2345-6789-abcd-ef0123456789"
    )


def test_common_dimensions_sanitizes_explicit_tenant_id_kwarg(monkeypatch):
    # Single choke point: EVERY tenant_id source (explicit kwarg included)
    # is sanitized in common_dimensions, so an emit_* helper that forwards
    # a caller-supplied non-GUID never lands in the customer bucket.
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    dims = adk.common_dimensions(adk.SURFACE_CLI, tenant_id="tenant-id")
    assert dims["tenant_id"] == ""
    assert dims["tenant_class"] == _fc.TENANT_CLASS_UNKNOWN
    # A well-formed GUID is preserved (and lowercased).
    dims = adk.common_dimensions(
        adk.SURFACE_CLI, tenant_id="ABCDEF01-2345-6789-abcd-ef0123456789"
    )
    assert dims["tenant_id"] == "abcdef01-2345-6789-abcd-ef0123456789"


def test_tenant_class_flows_into_dimensions(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    adk.set_identity(tenant_id=_fc.MICROSOFT_CORP_TENANT_ID, instance_id="inst-9")
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert dims["tenant_class"] == "internal"

    adk.set_identity(tenant_id="11111111-1111-1111-1111-111111111111", instance_id="inst-9")
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert dims["tenant_class"] == "customer"

    # explicit tenant override is classified too
    dims = adk.common_dimensions(
        adk.SURFACE_CLI, session_id="sid-1", tenant_id=_fc.MICROSOFT_CORP_TENANT_ID
    )
    assert dims["tenant_class"] == "internal"


# --- common dimensions + envelope ----------------------------------------
def test_common_dimensions_shape():
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    for key in (
        "schema_version", "instance_id", "tenant_id", "tenant_class",
        "tenant_name",
        "session_id", "surface", "adk_version",
        "toolkit_git_sha", "toolkit_git_branch", "agent_type",
        "timestamp",
    ):
        assert key in dims
    assert dims["schema_version"] == adk.SCHEMA_VERSION
    assert dims["surface"] == "cli"
    assert dims["session_id"] == "sid-1"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", dims["timestamp"])


def test_common_dimensions_carries_toolkit_git_sha_and_branch(monkeypatch):
    """toolkit_git_sha and toolkit_git_branch are precise upgrade-posture
    signals — ADO #7943642. They must be present on every ADK event so
    dashboards can distinguish "install is on latest bits" from "install
    is on an older tree at the same extension version".
    """
    # The env overrides are the deterministic entry point used by CI and
    # tests; the real git-walk code path is exercised in the FlightCheck
    # test module against a fabricated .git dir.
    monkeypatch.setenv("ESS_ADK_GIT_SHA", "abcdef0")
    # Branch overrides now go through the bounded classifier — a
    # personal-name override collapses to "other" so free-form values
    # never appear in the emitted dimension.
    monkeypatch.setenv("ESS_ADK_GIT_BRANCH", "amilandin/adk-telemetry-x")
    _fc = __import__("flightcheck.telemetry", fromlist=["telemetry"])
    _fc.get_toolkit_git_sha.cache_clear()
    _fc.get_toolkit_git_branch.cache_clear()

    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert dims["toolkit_git_sha"] == "abcdef0"
    assert dims["toolkit_git_branch"] == "other"
    assert dims["agent_type"] == adk.AGENT_TYPE_UNKNOWN


def test_common_dimensions_agent_type_maps_from_branch(monkeypatch):
    for branch, expected in (
        ("main-ca", adk.AGENT_TYPE_CUSTOM),
        ("main", adk.AGENT_TYPE_DECLARATIVE),
        ("other", adk.AGENT_TYPE_UNKNOWN),
    ):
        monkeypatch.setenv("ESS_ADK_GIT_BRANCH", branch)
        _fc.get_toolkit_git_branch.cache_clear()
        dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
        assert dims["agent_type"] == expected


def test_build_event_is_common_schema_4_0():
    env = adk.build_event("adk.api.call", {"env": "dev"}, f"o:{DEV_TOKEN}")
    assert env["ver"] == "4.0"
    assert env["name"] == "adk.api.call"
    assert env["iKey"] == f"o:{DEV_TOKEN}"
    assert env["data"] == {"env": "dev"}
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", env["time"])


# --- scrubbing / error capture -------------------------------------------
def test_scrub_strips_paths_urls_newlines_and_truncates():
    out = adk._scrub("oops C:\\Users\\me\\secret.txt see https://x.y/z\nline2")
    assert "C:\\Users" not in out
    assert "https://" not in out
    assert "\n" not in out
    assert "<path>" in out and "<url>" in out
    assert len(adk._scrub("x" * 500)) == 200


def test_scrub_redacts_emails_upns_and_guids():
    # Dataverse exceptions routinely echo a UPN or object id; neither may leak.
    out = adk._scrub(
        "User principal@contoso.onmicrosoft.com "
        "(6f7c8f9c-1234-4abc-9def-0123456789ab) lacks access"
    )
    assert "principal@contoso.onmicrosoft.com" not in out
    assert "6f7c8f9c-1234-4abc-9def-0123456789ab" not in out
    assert "<email>" in out and "<guid>" in out


def test_error_fields_attached_only_on_error_outcome():
    ok = {}
    adk._apply_error_fields(ok, "success", "", "", "")
    assert "error_code" not in ok

    bad = {}
    adk._apply_error_fields(bad, "server_error", "500", "boom at /tmp/x", "infra")
    assert bad["error_code"] == "500"
    assert bad["error_category"] == "infra"
    assert "<path>" in bad["error_message"]


# --- consent / opt-out ----------------------------------------------------
def test_enabled_by_default_then_env_overrides(monkeypatch):
    assert adk.telemetry_enabled() is True
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    assert adk.telemetry_enabled() is False
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "on")
    assert adk.telemetry_enabled() is True


def test_config_opt_out_persists():
    adk.set_telemetry(False)
    assert adk.telemetry_enabled() is False
    assert adk.telemetry_status() == "disabled"
    adk.set_telemetry(True)
    assert adk.telemetry_enabled() is True


def test_no_runtime_notice_symbol_exists():
    # Per Privacy-review decision, disclosure lives in README / CONTRIBUTING.md;
    # the SDK must never print a runtime banner. This test locks that in — if
    # someone reintroduces ``maybe_print_notice`` or a ``NOTICE_TEXT`` constant,
    # the test fails and the reviewer is forced to re-consult Privacy.
    assert not hasattr(adk, "maybe_print_notice"), (
        "maybe_print_notice was intentionally removed; re-check with Privacy "
        "before adding a runtime disclosure banner."
    )
    assert not hasattr(adk, "NOTICE_TEXT"), (
        "NOTICE_TEXT was intentionally removed; re-check with Privacy before "
        "adding a runtime disclosure banner."
    )


def test_disabled_emit_does_not_post(monkeypatch, captured_post):
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    res = adk.emit_capability_use("setup", block=True)
    assert res["sent"] is False
    assert res["reason"] == "disabled"
    assert captured_post == []


@pytest.mark.parametrize(("source", "expected"), [
    ("direct", "direct"),
    (" DELEGATED ", "delegated"),
    ("customer text must not be collected", "unknown"),
])
def test_planner_invocation_source_is_bounded_and_not_copied_to_session(captured_post, source, expected):
    adk.emit_capability_use("planner", invocation_source=source, block=True)
    events = _captured_events(captured_post)
    assert [event["name"] for event in events] == [adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE]
    assert "invocation_source" not in events[0]["data"]
    assert events[1]["data"]["invocation_source"] == expected
    assert "customer text must not be collected" not in json.dumps(events)


def test_unspecified_invocation_source_keeps_legacy_capability_shape(captured_post):
    adk.emit_capability_use("setup", block=True)
    assert "invocation_source" not in _last_activity(captured_post)["data"]


def test_independent_planning_operations_are_not_deduplicated_by_session(captured_post):
    adk.emit_capability_use("planner", invocation_source="direct", block=True)
    adk.emit_capability_use("planner", invocation_source="delegated", block=True)
    events = _activity_events(captured_post)
    assert [event["data"]["invocation_source"] for event in events] == ["direct", "delegated"]
    assert events[0]["data"]["session_id"] == events[1]["data"]["session_id"]


# --- session + run index --------------------------------------------------
def test_session_persists_then_rolls_after_window():
    sid1, new1 = adk.get_session()
    sid2, new2 = adk.get_session()
    assert new1 is True and new2 is False
    assert sid1 == sid2

    # Age the stored session past the 30-min window and confirm a fresh id.
    with open(adk.SESSION_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    data[adk.SURFACE_CLI]["last"] -= adk.SESSION_TIMEOUT_SECS + 60
    with open(adk.SESSION_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)

    sid3, new3 = adk.get_session()
    assert new3 is True
    assert sid3 != sid1


def test_run_index_increments_per_agent_within_session():
    assert adk.next_run_index("bot-A") == 1
    assert adk.next_run_index("bot-A") == 2
    assert adk.next_run_index("bot-B") == 1  # independent per agent


@pytest.mark.parametrize(
    "emitter,kwargs,event_name",
    [
        ("emit_capability_use", {"adk_capability": "setup"}, adk.EVENT_CAPABILITY_USE),
        ("emit_agent_create", {}, adk.EVENT_AGENT_CREATE),
        ("emit_build_start", {}, adk.EVENT_BUILD_START),
        ("emit_api_call", {}, adk.EVENT_API_CALL),
    ],
)
def test_first_activity_records_start_with_matching_attribution(
    captured_post, monkeypatch, emitter, kwargs, event_name,
):
    monkeypatch.setattr(_fc, "get_toolkit_git_branch", lambda: "main")
    adk.set_identity(
        tenant_id="00000000-0000-0000-0000-000000001111",
        instance_id="00000000-0000-0000-0000-000000002222",
        tenant_name="Synthetic Organization",
    )

    result = getattr(adk, emitter)(**kwargs, block=True)

    assert result["sent"] is True
    start, activity = [event for _, batch in captured_post for event in batch]
    assert [start["name"], activity["name"]] == [adk.EVENT_SESSION_START, event_name]
    for field in (
        "session_id", "instance_id", "tenant_id", "tenant_name",
        "tenant_class", "agent_type", "surface", "env",
    ):
        assert start["data"][field] == activity["data"][field]
    assert start["data"]["agent_type"] == _fc.AGENT_TYPE_DECLARATIVE
    assert start["data"]["tenant_class"] == _fc.TENANT_CLASS_CUSTOMER
    assert "adk_capability" not in start["data"]
    assert "connector" not in start["data"]


def test_allocated_session_and_run_index_do_not_suppress_start(captured_post):
    sid, _ = adk.get_session()
    adk.next_run_index("synthetic-agent")
    assert captured_post == []

    assert adk.emit_capability_use("setup", block=True)["sent"] is True
    assert adk.emit_capability_use("connect", block=True)["sent"] is True
    assert adk.start_session(block=True)["reason"] == "existing-session"

    events = [event for _, batch in captured_post for event in batch]
    assert [event["name"] for event in events] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE, adk.EVENT_CAPABILITY_USE,
    ]
    assert {event["data"]["session_id"] for event in events} == {sid}
    for event in events[1:]:
        for field in ("surface", "instance_id", "tenant_id", "agent_type", "tenant_class"):
            assert event["data"][field] == events[0]["data"][field]
        assert event["iKey"] == events[0]["iKey"]
    print(
        "PASS: allocated session + capability-first setup + connect produced "
        "1 matching session start and 2 activities; later start_session did not "
        "duplicate the start. Transport captured locally; no network or user state."
    )


def test_legacy_session_records_start_once_then_rolls(captured_post):
    sid, _ = adk.get_session()
    path = Path(adk.SESSION_PATH)
    sessions = json.loads(path.read_text(encoding="utf-8"))
    sessions[adk.SURFACE_CLI].pop("started_contexts")
    path.write_text(json.dumps(sessions), encoding="utf-8")

    adk.emit_capability_use("setup", block=True)
    adk.emit_capability_use("connect", block=True)
    assert adk.start_session(block=True)["reason"] == "existing-session"
    sessions = json.loads(path.read_text(encoding="utf-8"))
    assert len(sessions[adk.SURFACE_CLI]["started_contexts"]) == 1
    sessions[adk.SURFACE_CLI]["last"] -= adk.SESSION_TIMEOUT_SECS + 1
    path.write_text(json.dumps(sessions), encoding="utf-8")
    adk.emit_capability_use("setup", block=True)

    starts = [
        event for _, batch in captured_post for event in batch
        if event["name"] == adk.EVENT_SESSION_START
    ]
    assert len(starts) == 2
    assert starts[0]["data"]["session_id"] == sid
    assert starts[1]["data"]["session_id"] != sid


def test_opt_out_does_not_mark_start_recorded(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    adk.emit_capability_use("setup", block=True)
    assert captured_post == []
    sessions = json.loads(Path(adk.SESSION_PATH).read_text(encoding="utf-8"))
    assert sessions[adk.SURFACE_CLI]["started_contexts"] == []

    monkeypatch.setenv("ESS_ADK_TELEMETRY", "on")
    adk.emit_capability_use("connect", block=True)
    assert [event["name"] for event in _captured_events(captured_post)] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
    ]


def test_failed_unbuffered_start_is_retried(captured_post, monkeypatch):
    real_post = _fc._post
    monkeypatch.setattr(_fc, "_post", lambda *_args: 503)
    with monkeypatch.context() as patch:
        patch.setattr(adk, "_buffer_append", lambda _events: False)
        patch.setattr(adk, "_buffer_prepend", lambda _events: False)
        result = adk.emit_capability_use("setup", block=True)
    assert result["sent"] is False
    assert result["reason"] == "http 503"
    assert result["buffered"] is False
    sessions = json.loads(Path(adk.SESSION_PATH).read_text(encoding="utf-8"))
    assert sessions[adk.SURFACE_CLI]["started_contexts"] == []

    monkeypatch.setattr(_fc, "_post", real_post)
    assert adk.emit_capability_use("connect", block=True)["sent"] is True
    assert [event["name"] for event in _captured_events(captured_post)] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
    ]


def test_async_start_does_not_block_foreground_session_allocation(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    allocated = threading.Event()

    def post(_ikey, _envelopes):
        entered.set()
        assert release.wait(5)
        return 200

    monkeypatch.setattr(_fc, "_post", post)
    monkeypatch.setattr(adk, "_SYNC", False)
    result = adk.emit_capability_use("setup")
    assert result["async"] is True
    reader = threading.Thread(target=lambda: (adk.get_session(), allocated.set()))
    try:
        assert entered.wait(5)
        reader.start()
        assert allocated.wait(2)
    finally:
        release.set()
        adk.flush(timeout=5)
        if reader.ident is not None:
            reader.join(timeout=5)


@pytest.mark.parametrize("change", ["tenant", "install", "agent_type", "project"])
def test_session_start_is_recorded_for_each_attribution_context(
    captured_post, monkeypatch, change,
):
    monkeypatch.setattr(_fc, "get_toolkit_git_branch", lambda: "unknown")
    adk.set_identity(instance_id="synthetic-install-1", tenant_id="")
    adk.emit_capability_use("setup", block=True)
    if change == "tenant":
        adk.set_identity(tenant_id="00000000-0000-0000-0000-000000001111")
    elif change == "install":
        adk.set_identity(instance_id="synthetic-install-2")
    elif change == "agent_type":
        monkeypatch.setattr(_fc, "get_toolkit_git_branch", lambda: "main")
    else:
        monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_capability_use("connect", block=True)
    adk.emit_capability_use("setup", block=True)
    assert adk.start_session(block=True)["reason"] == "existing-session"

    events = [event for _, batch in captured_post for event in batch]
    assert [event["name"] for event in events] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE, adk.EVENT_CAPABILITY_USE,
    ]
    assert len({event["data"]["session_id"] for event in events}) == 1
    for field in ("instance_id", "tenant_id", "agent_type", "env"):
        assert events[2]["data"][field] == events[3]["data"][field]


def test_concurrent_shim_processes_share_one_recorded_start(tmp_path):
    # Every worker replaces the real transport before exercising the actual
    # shim worker entry point. No subprocess can send events to OneCollector.
    script = r"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import adk_telemetry as adk
import emit_capability
from flightcheck import telemetry as fc

root = Path(sys.argv[2])
adk.CONFIG_DIR = str(root / ".adk")
adk.CONFIG_PATH = str(root / ".adk" / "config")
adk.SESSION_PATH = str(root / ".adk" / "session.json")
adk.BUFFER_PATH = str(root / ".adk" / "telemetry-buffer.ndjson")
os.environ["ESS_ADK_TELEMETRY"] = "on"
fc.get_instance_id = lambda: "00000000-0000-0000-0000-000000002222"
fc.get_cached_tenant_id = lambda: "00000000-0000-0000-0000-000000001111"
fc.get_cached_tenant_name = lambda _tid: "Synthetic Organization"
events = []
def post(_ikey, envelopes):
    events.extend(envelopes)
    time.sleep(0.05)
    return 200
fc._post = post
deadline = time.monotonic() + 15
while not (root / "go").exists():
    if time.monotonic() > deadline:
        raise TimeoutError("worker barrier")
    time.sleep(0.01)
if sys.argv[3] == "drain":
    for _ in range(6):
        if adk._buffer_flush(adk.resolve_ikey()[0]):
            break
    else:
        raise AssertionError("Concurrent telemetry buffer did not drain.")
else:
    assert emit_capability.main(["emit_capability.py", "--worker", "setup"]) == 0
(root / (sys.argv[3] + ".json")).write_text(json.dumps(events), encoding="utf-8")
"""
    command = [
        sys.executable, "-c", script, str(Path(adk.__file__).parent), str(tmp_path),
    ]
    workers = [
        subprocess.Popen(command + [str(index)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for index in range(4)
    ]
    try:
        (tmp_path / "go").touch()
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=30)
            assert worker.returncode == 0, (stdout, stderr)
        # A later fresh interpreter must honor the persisted start marker too.
        subprocess.run(command + ["later"], check=True, capture_output=True, timeout=30)
        # A flush sends one snapshot; concurrent followers can remain durably
        # queued after it. Drain those snapshots before asserting delivery.
        subprocess.run(command + ["drain"], check=True, capture_output=True, timeout=30)
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()

    events = [
        event for path in tmp_path.glob("*.json")
        for event in json.loads(path.read_text(encoding="utf-8"))
    ]
    assert len([e for e in events if e["name"] == adk.EVENT_SESSION_START]) == 1
    assert len([e for e in events if e["name"] == adk.EVENT_CAPABILITY_USE]) == 5
    assert len({e["data"]["session_id"] for e in events}) == 1


def test_slow_session_start_buffers_waiter_without_reordering(tmp_path):
    script = r"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import adk_telemetry as adk
from flightcheck import telemetry as fc

root = Path(sys.argv[2])
adk.CONFIG_DIR = str(root / ".adk")
adk.CONFIG_PATH = str(root / ".adk" / "config")
adk.SESSION_PATH = str(root / ".adk" / "session.json")
adk.BUFFER_PATH = str(root / ".adk" / "telemetry-buffer.ndjson")
os.environ["ESS_ADK_TELEMETRY"] = "on"
fc.get_instance_id = lambda: "00000000-0000-0000-0000-000000002222"
fc.get_cached_tenant_id = lambda: "00000000-0000-0000-0000-000000001111"
fc.get_cached_tenant_name = lambda _tid: "Synthetic Organization"

def post(_ikey, envelopes):
    if any(event["name"] == adk.EVENT_SESSION_START for event in envelopes):
        (root / "start-posting").touch()
        time.sleep(6.2)
    with adk._file_lock(str(root / "posted.lock")):
        with open(root / "posted.ndjson", "a", encoding="utf-8") as stream:
            for event in envelopes:
                stream.write(json.dumps(event) + "\n")
    return 200

fc._post = post
deadline = time.monotonic() + 15
while not (root / "go").exists():
    if time.monotonic() > deadline:
        raise TimeoutError("worker barrier")
    time.sleep(0.01)
result = adk.emit_capability_use("setup", block=True)
(root / (sys.argv[3] + ".result.json")).write_text(
    json.dumps(result), encoding="utf-8"
)
"""
    command = [
        sys.executable,
        "-c",
        script,
        str(Path(adk.__file__).parent),
        str(tmp_path),
    ]
    workers = [
        subprocess.Popen(
            command + [str(index)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for index in range(2)
    ]
    try:
        (tmp_path / "go").touch()
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=30)
            assert worker.returncode == 0, (stdout, stderr)
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()

    events = [
        json.loads(line)
        for line in (tmp_path / "posted.ndjson").read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert [event["name"] for event in events] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CAPABILITY_USE,
        adk.EVENT_CAPABILITY_USE,
    ]
    results = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in tmp_path.glob("*.result.json")
    ]
    assert any(result.get("reason") == "pending-session-start" for result in results)


def test_fresh_session_start_and_activity_fit_bounded_shutdown(
    captured_post,
    monkeypatch,
):
    def delayed_post(ikey, envelopes):
        import time

        time.sleep(2)
        captured_post.append((ikey, envelopes))
        return 200

    monkeypatch.setattr(_fc, "_post", delayed_post)
    monkeypatch.setattr(adk, "_SYNC", False)

    assert adk.emit_capability_use("setup")["async"] is True
    adk.flush(timeout=3)

    assert [event["name"] for event in _captured_events(captured_post)] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CAPABILITY_USE,
    ]


def test_stale_claim_owner_cannot_delete_successor_retry(tmp_path, monkeypatch):
    import os
    import time

    start = adk.build_event(
        adk.EVENT_SESSION_START,
        {"session_id": "session-1"},
        "o:test",
    )
    assert adk._buffer_append([start]) is True
    old_mtime = time.time() - (adk.BUFFER_SENDING_STALE_SECS * 2)
    os.utime(adk.BUFFER_PATH, (old_mtime, old_mtime))

    owner_posting = threading.Event()
    release_owner = threading.Event()

    def post(_ikey, _envelopes):
        if threading.current_thread().name == "original-owner":
            owner_posting.set()
            assert release_owner.wait(5)
            return 200
        return 503

    monkeypatch.setattr(_fc, "_post", post)
    owner = threading.Thread(
        target=adk._buffer_flush,
        args=("test-key",),
        name="original-owner",
    )
    owner.start()
    assert owner_posting.wait(5)

    claim_path = Path(adk.BUFFER_PATH + ".sending.claim")
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    assert claim["claimed_at"] > old_mtime + adk.BUFFER_SENDING_STALE_SECS
    claim["claimed_at"] = 0
    claim_path.write_text(json.dumps(claim), encoding="utf-8")

    assert adk._buffer_flush("test-key") is False
    release_owner.set()
    owner.join(timeout=5)
    assert not owner.is_alive()

    buffered = [
        json.loads(line)
        for line in Path(adk.BUFFER_PATH).read_text(encoding="utf-8").splitlines()
    ]
    assert [event["name"] for event in buffered] == [adk.EVENT_SESSION_START]


def test_pending_context_is_not_replayed_by_other_context(
    captured_post,
):
    adk.set_identity(
        instance_id="00000000-0000-0000-0000-00000000000a",
        tenant_id="00000000-0000-0000-0000-00000000000b",
    )
    session_id, _ = adk.get_session()
    pending_data = adk.common_dimensions(
        adk.SURFACE_CLI,
        session_id=session_id,
    )
    pending_data["adk_capability"] = "setup"
    pending_data["connector"] = ""
    preparation = adk._prepare_session_start(pending_data)
    assert preparation["owner"] is True
    assert adk._buffer_event_sync(
        adk.EVENT_CAPABILITY_USE,
        pending_data,
        preparation["prerequisite"],
    )["buffered"] is True

    assert adk._buffer_flush(adk.resolve_ikey()[0]) is False
    assert captured_post == []

    adk.set_identity(
        instance_id="00000000-0000-0000-0000-00000000000c",
        tenant_id="00000000-0000-0000-0000-00000000000d",
    )
    result = adk.emit_capability_use("connect", block=True)
    assert result["reason"] == "buffer-pending"
    assert result["buffered"] is True
    assert adk._buffer_flush(adk.resolve_ikey()[0]) is False

    events = _captured_events(captured_post)
    assert [event["name"] for event in events] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CAPABILITY_USE,
    ]
    assert {event["data"]["instance_id"] for event in events} == {
        "00000000-0000-0000-0000-00000000000c"
    }

    waiting = [
        json.loads(line)
        for line in Path(adk._pending_buffer_path()).read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert len(waiting) == 1
    assert waiting[0]["envelope"]["data"]["instance_id"] == (
        "00000000-0000-0000-0000-00000000000a"
    )
    assert waiting[0]["requiresSessionStart"] == preparation["prerequisite"]


def test_pending_follower_recovers_after_session_rollover(monkeypatch):
    adk.set_identity(
        instance_id="00000000-0000-0000-0000-00000000000a",
        tenant_id="00000000-0000-0000-0000-00000000000b",
    )
    session_id, _ = adk.get_session()
    owner_data = adk.common_dimensions(
        adk.SURFACE_CLI,
        session_id=session_id,
    )
    owner_data["adk_capability"] = "setup"
    owner_data["connector"] = ""
    preparation = adk._prepare_session_start(owner_data)

    monkeypatch.setattr(_fc, "_post", lambda *_args: 503)
    result = adk._post_ordered_events_sync(
        [
            (adk.EVENT_SESSION_START, preparation["start_data"]),
            (adk.EVENT_CAPABILITY_USE, owner_data),
        ],
        result_event=adk.EVENT_CAPABILITY_USE,
        reported_events=1,
    )
    assert result["buffered"] is True
    adk._complete_session_start(preparation, result)

    sessions = json.loads(Path(adk.SESSION_PATH).read_text(encoding="utf-8"))
    sessions[adk.SURFACE_CLI]["last"] -= adk.SESSION_TIMEOUT_SECS + 1
    Path(adk.SESSION_PATH).write_text(json.dumps(sessions), encoding="utf-8")
    next_session_id, _ = adk.get_session()
    assert next_session_id != session_id

    follower_data = dict(owner_data)
    follower_data["adk_capability"] = "connect"
    assert adk._buffer_event_sync(
        adk.EVENT_CAPABILITY_USE,
        follower_data,
        preparation["prerequisite"],
    )["buffered"] is True

    posted = []

    def post(_ikey, envelopes):
        posted.extend(envelopes)
        return 200

    monkeypatch.setattr(_fc, "_post", post)
    assert adk._buffer_flush(adk.resolve_ikey()[0]) is False
    assert adk._buffer_flush(adk.resolve_ikey()[0]) is True
    assert [event["name"] for event in posted] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CAPABILITY_USE,
        adk.EVENT_CAPABILITY_USE,
    ]
    assert posted[-1]["data"]["adk_capability"] == "connect"


def test_buffered_follower_progresses_through_public_emissions(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    posted, owner_results = [], []
    attempts = 0

    def post(_ikey, envelopes):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            entered.set()
            assert release.wait(5)
            return 503
        posted.extend(envelopes)
        return 200

    monkeypatch.setattr(_fc, "_post", post)
    owner = threading.Thread(
        target=lambda: owner_results.append(adk.emit_capability_use("setup", block=True)),
    )
    try:
        owner.start()
        assert entered.wait(5)
        follower = adk.emit_capability_use("connect", block=True)
        assert follower["reason"] == "pending-session-start"
        assert follower["buffered"] is True
        release.set()
        owner.join(timeout=5)
        assert not owner.is_alive()
        assert owner_results[0]["status"] == 503
        assert owner_results[0]["buffered"] is True

        for _ in range(3):
            adk.emit_capability_use("topic_create", block=True)
    finally:
        release.set()
        owner.join(timeout=5)

    assert [event["data"].get("adk_capability") for event in posted] == [
        None, "setup", "connect", "topic_create", "topic_create", "topic_create",
    ]
    assert posted[0]["name"] == adk.EVENT_SESSION_START
    assert not Path(adk._pending_buffer_path()).exists()
    assert not Path(adk.BUFFER_PATH).exists()


def test_batch_reservation_failure_preserves_start_order(captured_post, monkeypatch):
    reserve = adk._reserve_session_start
    attempts = 0

    def fail_once(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError("transient reservation failure")
        return reserve(*args)

    monkeypatch.setattr(adk, "_reserve_session_start", fail_once)
    assert adk.report_client_events(_client_events_envelope(), block=True) == {
        "status": "accepted", "acceptedEventCount": 2,
    }
    assert captured_post == []
    assert not Path(adk.BUFFER_PATH).exists()
    assert Path(adk._pending_buffer_path()).exists()

    for _ in range(3):
        adk.emit_capability_use("topic_create", block=True)
    events = _captured_events(captured_post)
    clients = [event for event in events if event["name"] == adk.EVENT_CLIENT]
    assert len(clients) == 2
    assert events[0]["name"] == adk.EVENT_SESSION_START
    for client in clients:
        assert client["data"]["session_id"] == events[0]["data"]["session_id"]
    assert not Path(adk._pending_buffer_path()).exists()


@pytest.mark.parametrize("emitter", ["start_session", "emit_capability_use"])
def test_completion_write_failure_does_not_escape(captured_post, monkeypatch, emitter):
    write = adk._write_sessions
    writes = 0

    def fail_completion(sessions):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise PermissionError("completion write denied")
        return write(sessions)

    monkeypatch.setattr(adk, "_write_sessions", fail_completion)
    kwargs = {"adk_capability": "setup"} if emitter == "emit_capability_use" else {}
    result = getattr(adk, emitter)(**kwargs, block=True)

    assert writes == 2
    assert result["sent"] is True
    assert _captured_events(captured_post)[0]["name"] == adk.EVENT_SESSION_START


@pytest.mark.parametrize("malformed", ['{"interrupted":', "null", '{"name":"bad","data":[]}'])
def test_malformed_retry_does_not_block_public_emission(captured_post, malformed):
    Path(adk.BUFFER_PATH).parent.mkdir(parents=True)
    old = adk.build_event("old-event", {}, "o:test")
    Path(adk.BUFFER_PATH).write_text(
        json.dumps(old) + "\n" + malformed + "\n", encoding="utf-8",
    )
    Path(adk._pending_buffer_path()).write_text(malformed + "\n", encoding="utf-8")

    assert adk.emit_capability_use("setup", block=True)["sent"] is True

    assert [event["name"] for event in _captured_events(captured_post)] == [
        "old-event", adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
    ]
    assert not Path(adk.BUFFER_PATH).exists()
    assert not Path(adk._pending_buffer_path()).exists()
    quarantine = Path(adk.BUFFER_PATH + ".invalid")
    assert malformed in quarantine.read_text(encoding="utf-8")
    assert quarantine.stat().st_size <= adk.BUFFER_MAX_BYTES


@pytest.mark.parametrize("append_after_eviction", [False, True])
def test_bounded_completion_history_recovers_old_follower(
    captured_post, monkeypatch, append_after_eviction,
):
    monkeypatch.setattr(adk, "SESSION_START_EVIDENCE_MAX_RECORDS", 2)
    adk.emit_capability_use("setup", block=True)
    session_id, _ = adk.get_session()
    data = adk.common_dimensions(adk.SURFACE_CLI, session_id=session_id)
    data.update(adk_capability="connect", connector="workday")
    prerequisite = adk._session_start_prerequisite(data)
    if not append_after_eviction:
        assert adk._buffer_event_sync(
            adk.EVENT_CAPABILITY_USE, data, prerequisite,
        )["buffered"] is True

    sessions = json.loads(Path(adk.SESSION_PATH).read_text(encoding="utf-8"))
    sessions[adk.SURFACE_CLI]["last"] -= adk.SESSION_TIMEOUT_SECS + 1
    Path(adk.SESSION_PATH).write_text(json.dumps(sessions), encoding="utf-8")
    assert adk.get_session()[0] != session_id
    for index in range(3):
        adk._record_session_start_evidence(
            adk.SURFACE_CLI, f"other-session-{index}", prerequisite["context"],
        )
    assert len(json.loads(Path(adk._session_starts_path()).read_text())) == 2
    assert not adk._session_start_evidence_recorded(prerequisite)
    if append_after_eviction:
        assert adk._buffer_event_sync(
            adk.EVENT_CAPABILITY_USE, data, prerequisite,
        )["buffered"] is True

    captured_post.clear()
    adk.emit_capability_use("topic_create", block=True)
    events = _captured_events(captured_post)
    assert [event["name"] for event in events[:2]] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
    ]
    assert events[1]["data"]["adk_capability"] == "connect"
    for key in ("surface", "session_id", "instance_id", "tenant_id", "agent_type"):
        assert events[0]["data"][key] == events[1]["data"][key] == data[key]
    assert "adk_capability" not in events[0]["data"]
    assert "connector" not in events[0]["data"]
    assert not Path(adk._pending_buffer_path()).exists()


def test_current_session_does_not_scan_completion_history(captured_post, monkeypatch):
    adk.emit_capability_use("setup", block=True)

    def unexpected_scan():
        raise AssertionError("Current session should not scan historical completions")

    monkeypatch.setattr(adk, "_read_session_start_evidence", unexpected_scan)
    assert adk.emit_capability_use("connect", block=True)["sent"] is True
    assert len(_captured_events(captured_post)) == 3


@pytest.mark.parametrize("budget", ["events", "bytes"])
def test_pending_recovery_preserves_followers_that_do_not_fit(monkeypatch, budget):
    ikey, env = adk.resolve_ikey()
    data = adk.common_dimensions(adk.SURFACE_CLI, session_id=adk.get_session()[0])
    data.update(adk_capability="connect", connector="workday", env=env)
    prerequisite = adk._session_start_prerequisite(data)
    follower = adk.build_event(adk.EVENT_CAPABILITY_USE, data, _fc.envelope_ikey(ikey))
    assert adk._buffer_append_pending([follower, follower], prerequisite)
    old = json.dumps(adk.build_event("old-event", {}, _fc.envelope_ikey(ikey)))
    start = adk.build_event(
        adk.EVENT_SESSION_START, adk._session_start_data(data), prerequisite["context"][3],
    )
    expected = [
        old,
        json.dumps(start, separators=(",", ":")),
        json.dumps(follower, separators=(",", ":")),
    ]
    if budget == "events":
        monkeypatch.setattr(adk, "BUFFER_MAX_EVENTS", len(expected))
    else:
        monkeypatch.setattr(
            adk, "BUFFER_MAX_BYTES",
            sum(len(line.encode("utf-8")) + 1 for line in expected),
        )

    promoted = adk._promote_pending_locked([old])

    assert len(promoted) == 3
    assert promoted[0] == old
    assert [json.loads(line)["name"] for line in promoted[1:]] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
    ]
    assert len(promoted) <= adk.BUFFER_MAX_EVENTS
    assert Path(adk.BUFFER_PATH).stat().st_size <= adk.BUFFER_MAX_BYTES
    assert len(Path(adk._pending_buffer_path()).read_text().splitlines()) == 1
    assert len(adk._promote_pending_locked([])) == 2
    assert not Path(adk._pending_buffer_path()).exists()


def test_pending_sidecar_keeps_legacy_retry_file_raw():
    start = adk.build_event(adk.EVENT_SESSION_START, {"session_id": "s1"}, "o:test")
    owner = adk.build_event(adk.EVENT_CAPABILITY_USE, {"owner": True}, "o:test")
    follower = adk.build_event(
        adk.EVENT_CAPABILITY_USE,
        {"owner": False},
        "o:test",
    )
    prerequisite = {
        "surface": adk.SURFACE_CLI,
        "session_id": "s1",
        "context": ["install", "tenant", "unknown", "o:test"],
    }

    assert adk._buffer_prepend([start, owner]) is True
    assert adk._buffer_append_pending([follower], prerequisite) is True

    legacy_records = [
        json.loads(line)
        for line in Path(adk.BUFFER_PATH).read_text(encoding="utf-8").splitlines()
    ]
    assert [record["name"] for record in legacy_records] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CAPABILITY_USE,
    ]
    pending_records = [
        json.loads(line)
        for line in Path(adk._pending_buffer_path()).read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert pending_records == [
        {
            "envelope": follower,
            "requiresSessionStart": prerequisite,
        }
    ]


def test_prerelease_wrapper_in_legacy_buffer_is_migrated(captured_post):
    prerequisite = {
        "surface": adk.SURFACE_CLI,
        "session_id": "s1",
        "context": ["install", "tenant", "unknown", "o:test"],
    }
    follower = adk.build_event(
        adk.EVENT_CAPABILITY_USE,
        {"session_id": "s1"},
        "o:test",
    )
    Path(adk.BUFFER_PATH).parent.mkdir(parents=True)
    Path(adk.BUFFER_PATH).write_text(
        json.dumps(
            {
                "envelope": follower,
                "requiresSessionStart": prerequisite,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    adk._record_session_start_evidence(
        prerequisite["surface"],
        prerequisite["session_id"],
        prerequisite["context"],
    )

    assert adk._buffer_flush("test-key") is True
    assert _captured_events(captured_post) == [follower]
    assert not Path(adk._pending_buffer_path()).exists()


def test_slow_buffer_flush_preserves_concurrent_append(tmp_path):
    script = r"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import adk_telemetry as adk
from flightcheck import telemetry as fc

root = Path(sys.argv[2])
adk.CONFIG_DIR = str(root / ".adk")
adk.CONFIG_PATH = str(root / ".adk" / "config")
adk.SESSION_PATH = str(root / ".adk" / "session.json")
adk.BUFFER_PATH = str(root / ".adk" / "telemetry-buffer.ndjson")
mode = sys.argv[3]

if mode == "flush":
    def post(_ikey, _envelopes):
        (root / "flush-posting").touch()
        time.sleep(6.2)
        return 200
    fc._post = post
    adk._buffer_flush("test-key")
else:
    deadline = time.monotonic() + 15
    while not (root / "flush-posting").exists():
        if time.monotonic() > deadline:
            raise TimeoutError("flush barrier")
        time.sleep(0.01)
    fc._post = lambda *_args: (_ for _ in ()).throw(
        AssertionError("queued telemetry must not be overtaken by a live post")
    )
    result = adk._post_event_sync("new-event", {"sequence": 2})
    (root / "append-result.json").write_text(
        json.dumps(result), encoding="utf-8"
    )
"""
    buffer_dir = tmp_path / ".adk"
    buffer_dir.mkdir()
    buffer_path = buffer_dir / "telemetry-buffer.ndjson"
    buffer_path.write_text(
        json.dumps({"name": "old-event", "data": {"sequence": 1}}) + "\n",
        encoding="utf-8",
    )
    command = [
        sys.executable,
        "-c",
        script,
        str(Path(adk.__file__).parent),
        str(tmp_path),
    ]
    flusher = subprocess.Popen(
        command + ["flush"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    appender = subprocess.Popen(
        command + ["append"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for worker in (flusher, appender):
            stdout, stderr = worker.communicate(timeout=30)
            assert worker.returncode == 0, (stdout, stderr)
    finally:
        for worker in (flusher, appender):
            if worker.poll() is None:
                worker.kill()
                worker.communicate()

    result = json.loads(
        (tmp_path / "append-result.json").read_text(encoding="utf-8")
    )
    assert result["reason"] == "buffer-pending"
    assert result["buffered"] is True
    buffered = [
        json.loads(line)
        for line in buffer_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [event["name"] for event in buffered] == ["new-event"]
    assert buffered[0]["data"]["sequence"] == 2


# --- ikey resolution ------------------------------------------------------
def test_resolve_ikey_default_matches_shared_default():
    ikey, env = adk.resolve_ikey()
    assert env == _fc.DEFAULT_ENV
    assert ikey == _fc.ARIA_IKEYS[_fc.DEFAULT_ENV]


def test_resolve_ikey_env_and_raw_override(monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "prod")
    assert adk.resolve_ikey()[1] == "prod"
    monkeypatch.setenv("ESS_ADK_ARIA_IKEY", "raw-key-123")
    ikey, _ = adk.resolve_ikey()
    assert ikey == "raw-key-123"


# --- emit happy path + fail-open + buffering ------------------------------
def test_emit_happy_path_posts_envelope(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    res = adk.emit_capability_use("evaluation_validate", block=True)
    assert res["sent"] is True
    assert len(captured_post) == 1
    _ikey, envelopes = captured_post[0]
    assert [envelope["name"] for envelope in envelopes] == [
        adk.EVENT_SESSION_START,
        adk.EVENT_CAPABILITY_USE,
    ]
    assert envelopes[1]["data"]["adk_capability"] == "evaluation_validate"
    assert envelopes[1]["iKey"] == f"o:{DEV_TOKEN}"


def test_connect_lifecycle_event_uses_bounded_privacy_safe_dimensions(
    captured_post,
):
    correlation_id = "6f7c8f9c-1234-4abc-9def-0123456789ab"
    agent_id = "7f7c8f9c-1234-4abc-9def-0123456789ab"

    adk.emit_connect_lifecycle(
        "phase-completed",
        connector="workday",
        phase="maker-validation",
        outcome="success",
        duration_ms=1250,
        retry_count=2,
        resume_count=1,
        blocker_category="permissions",
        remediation_id="WD-E2E-006",
        correlation_id=correlation_id,
        agent_id=agent_id,
        block=True,
    )

    envelope = _last_activity(captured_post)
    assert envelope["name"] == "adk.connect.lifecycle"
    assert envelope["data"]["connector"] == "workday"
    assert envelope["data"]["lifecycle_event"] == "phase_completed"
    assert envelope["data"]["phase"] == "maker_validation"
    assert envelope["data"]["outcome"] == "success"
    assert envelope["data"]["duration_ms"] == 1250
    assert envelope["data"]["retry_count"] == 2
    assert envelope["data"]["resume_count"] == 1
    assert envelope["data"]["blocker_category"] == "permissions"
    assert envelope["data"]["remediation_id"] == "WD-E2E-006"
    assert envelope["data"]["correlation_id"] == correlation_id
    assert envelope["data"]["agent_id"] == agent_id


@pytest.mark.parametrize(
    "legacy_phase",
    ("employee-validation", "employee_validation"),
)
def test_connect_lifecycle_normalizes_legacy_validation_phase(
    captured_post,
    legacy_phase,
):
    adk.emit_connect_lifecycle(
        "phase-completed",
        connector="workday",
        phase=legacy_phase,
        outcome="success",
        block=True,
    )

    data = _last_activity(captured_post)["data"]
    assert data["phase"] == "maker_validation"


def test_connect_lifecycle_event_normalizes_unbounded_values(captured_post):
    adk.emit_connect_lifecycle(
        "future-event",
        phase="Runtime / https://example.test/path",
        outcome="future-outcome",
        blocker_category="C:\\customer\\secret.txt",
        remediation_id="customer-specific-value",
        correlation_id="not-a-guid",
        agent_id="owner@customer.example",
        block=True,
    )

    data = _last_activity(captured_post)["data"]
    assert data["lifecycle_event"] == "unknown"
    assert data["outcome"] == "unknown"
    assert data["phase"] == "unknown"
    assert data["blocker_category"] == "unknown"
    assert "example" not in data["phase"]
    assert "customer" not in data["blocker_category"]
    assert data["remediation_id"] == ""
    assert data["correlation_id"] == ""
    assert data["agent_id"] == ""


def test_journey_identity_chronology_and_unknown_dimensions(captured_post):
    kwargs = {
        "correlation_id": "6f7c8f9c-1234-4abc-9def-0123456789ab",
        "event_sequence": 9,
        "event_timestamp": "2026-11-24T08:00:00Z",
        "journey_started_at": "2026-11-23T08:00:00Z",
        "environment_id": "dce48699-0c84-e96f-9e4c-1f23bd11cd06",
        "validation_realm": "dev",
        "target_ring": "preprod",
        "step_id": "servicenow-oidc",
        "step_index": 4,
        "step_attempt": 2,
        "flow_version": 17,
        "block": True,
    }
    adk.emit_connect_lifecycle("phase-completed", **kwargs)
    first = _last_activity(captured_post)["data"]
    adk.emit_connect_lifecycle("phase-completed", **kwargs)
    second = _last_activity(captured_post)["data"]
    assert first["event_id"] == second["event_id"]
    assert first["event_timestamp"].startswith("2026-11-24T08:00:00")
    assert first["journey_started_at"].startswith("2026-11-23T08:00:00")
    assert first["environment_id"] == kwargs["environment_id"]
    assert first["step_id"] == "servicenow-oidc"
    assert first["step_attempt"] == 2
    assert first["validation_realm"] == "dev"
    assert first["target_ring"] == "preprod"
    assert "platform_realm" not in first
    adk.emit_connect_lifecycle(
        "blocked", environment_id="secret", step_id="customer input",
        event_timestamp="2026-11-24", validation_realm="preprod", target_ring="dev", block=True,
    )
    unknown = _last_activity(captured_post)["data"]
    for field in ("environment_id", "step_id", "event_timestamp", "validation_realm", "target_ring", "event_id"):
        assert unknown[field] == ""


def test_auth_emission_does_not_inherit_another_tenant(captured_post):
    adk.set_identity(tenant_id="7f7c8f9c-1234-4abc-9def-0123456789ab", tenant_name="Cached tenant")
    adk.emit_auth_attempt(
        service="agentbuilder", method="interactive", outcome="failure",
        tenant_id="organizations", error_category="secret text",
        adk_capability="connect", connector="workday",
        correlation_id="6f7c8f9c-1234-4abc-9def-0123456789ab",
        step_id="runtime", validation_realm="test", target_ring="prod",
        block=True,
    )
    data = _last_activity(captured_post)["data"]
    assert data["tenant_id"] == ""
    assert data["tenant_name"] == ""
    assert data["error_category"] == ""
    assert data["auth_service"] == "agentbuilder"
    assert data["outcome"] == "failure"
    assert data["auth_attempt_id"]
    assert data["adk_capability"] == "connect"
    assert data["connector"] == "workday"
    assert data["correlation_id"] == "6f7c8f9c-1234-4abc-9def-0123456789ab"
    assert data["step_id"] == "runtime"
    assert data["validation_realm"] == "test"
    assert data["target_ring"] == "prod"

    adk.emit_auth_attempt(
        service="agentbuilder", outcome="failure",
        adk_capability="customer value", connector="customer value",
        correlation_id="customer value", step_id="customer value",
        validation_realm="preprod", target_ring="dev", block=True,
    )
    invalid = _last_activity(captured_post)["data"]
    assert invalid["adk_capability"] == "unknown"
    assert invalid["connector"] == "unknown"
    assert invalid["correlation_id"] == ""
    assert invalid["step_id"] == ""
    assert invalid["validation_realm"] == ""
    assert invalid["target_ring"] == ""


def test_historical_connect_target_does_not_inherit_cached_tenant(captured_post):
    adk.set_identity(tenant_id="7f7c8f9c-1234-4abc-9def-0123456789ab", tenant_name="Current tenant")
    adk.emit_connect_lifecycle("abandoned", tenant_id="", block=True)
    data = _last_activity(captured_post)["data"]
    assert data["tenant_id"] == ""
    assert data["tenant_name"] == ""
    adk.emit_connect_lifecycle("invoked", block=True)
    assert _last_activity(captured_post)["data"]["tenant_id"] == "7f7c8f9c-1234-4abc-9def-0123456789ab"


def test_connect_lifecycle_accepts_bounded_servicenow_remediation(
    captured_post,
):
    adk.emit_connect_lifecycle(
        "blocked",
        connector="servicenow",
        phase="connections",
        outcome="blocked",
        blocker_category="connection",
        remediation_id="SN-DA-ITSM-CREDENTIAL-001",
        block=True,
    )

    data = _activity_events(captured_post)[0]["data"]
    assert data["connector"] == "servicenow"
    assert data["phase"] == "connections"
    assert data["remediation_id"] == "SN-DA-ITSM-CREDENTIAL-001"


@pytest.mark.parametrize(
    "remediation_id",
    [
        "SN-DA-HRSD-PLUGIN-001",
        *[
            f"SN-DA-{profile}-{suffix}-001"
            for profile in ("HRSD", "ITSM")
            for suffix in (
                "ADMIN-PREFLIGHT",
                "ENTRA-SETUP",
                "OIDC",
                "CREDENTIAL",
                "TOPICS",
                "PORTAL",
                "AGENT-CONNECTION",
                "TEST",
            )
        ],
    ],
)
def test_connect_lifecycle_preserves_registered_servicenow_remediation(
    captured_post,
    remediation_id,
):
    adk.emit_connect_lifecycle(
        "blocked",
        connector="servicenow",
        phase="runtime",
        outcome="blocked",
        remediation_id=remediation_id,
        block=True,
    )

    assert (
        _activity_events(captured_post)[0]["data"]["remediation_id"]
        == remediation_id
    )


@pytest.mark.parametrize(
    "remediation_id",
    (
        "SN-DA-HRSD-EMPLOYEE-ALICE-001",
        "SN-DA-HRSD-ENTRA-PERMISSIONS-001",
        "SN-DA-ITSM-ENTRA-CONSENT-001",
    ),
)
def test_connect_lifecycle_drops_unregistered_servicenow_remediation(
    captured_post,
    remediation_id,
):
    adk.emit_connect_lifecycle(
        "blocked",
        connector="servicenow",
        phase="runtime",
        outcome="blocked",
        remediation_id=remediation_id,
        block=True,
    )

    assert _activity_events(captured_post)[0]["data"]["remediation_id"] == ""


def test_connect_lifecycle_honors_opt_out(monkeypatch, captured_post):
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")

    result = adk.emit_connect_lifecycle(
        "phase-started",
        connector="servicenow",
        phase="connections",
        block=True,
    )

    assert result["sent"] is False
    assert result["reason"] == "disabled"
    assert captured_post == []


def test_api_call_error_outcome_carries_error_fields(captured_post):
    adk.emit_api_call(
        api_endpoint="dataverse/bots",
        outcome="server_error",
        error_code="503",
        error_category="infra",
        block=True,
    )
    data = _last_activity(captured_post)["data"]
    assert data["outcome"] == "server_error"
    assert data["error_code"] == "503"
    assert data["error_category"] == "infra"


def test_failing_post_is_swallowed_and_buffered(monkeypatch):
    def _boom(ikey, envelopes):
        raise RuntimeError("network down")

    monkeypatch.setattr(_fc, "_post", _boom)
    res = adk.emit_capability_use("setup", block=True)  # must not raise
    assert res["sent"] is False
    import os
    assert os.path.exists(adk.BUFFER_PATH)
    with open(adk.BUFFER_PATH, "r", encoding="utf-8") as f:
        lines = [ln for ln in f.read().splitlines() if ln.strip()]
    assert [json.loads(line)["name"] for line in lines] == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE,
    ]


def test_buffer_flushes_on_next_successful_emit(monkeypatch):
    # First emit fails -> buffered.
    monkeypatch.setattr(_fc, "_post", lambda ikey, envs: (_ for _ in ()).throw(OSError("x")))
    adk.emit_capability_use("setup", block=True)
    import os
    assert os.path.exists(adk.BUFFER_PATH)

    # Next emit succeeds -> buffer flushed and removed.
    posted: list[list[dict]] = []

    def _ok(ikey, envs):
        posted.append(envs)
        return 200

    monkeypatch.setattr(_fc, "_post", _ok)
    adk.emit_capability_use("topics", block=True)
    assert not os.path.exists(adk.BUFFER_PATH)
    # The buffered event was replayed (its own POST) plus the live event.
    flushed_names = [e["name"] for envs in posted for e in envs]
    assert flushed_names == [
        adk.EVENT_SESSION_START, adk.EVENT_CAPABILITY_USE, adk.EVENT_CAPABILITY_USE,
    ]


def test_buffer_oversize_drops_oldest_and_accepts_newest(monkeypatch):
    # Shrink the byte cap so a handful of events exceed it. The buffer must drop
    # the OLDEST events (never grow unbounded) while still accepting the newest.
    import os

    monkeypatch.setattr(adk, "BUFFER_MAX_BYTES", 200)
    for i in range(20):
        adk._buffer_append([adk.build_event(f"adk.evt.{i}", {"n": i}, "o:tok")])

    size = os.path.getsize(adk.BUFFER_PATH)
    assert size <= 300  # bounded near the cap, not accumulating all 20 events
    with open(adk.BUFFER_PATH, "r", encoding="utf-8") as f:
        names = [json.loads(ln)["name"] for ln in f.read().splitlines() if ln.strip()]
    assert "adk.evt.19" in names      # newest kept
    assert "adk.evt.0" not in names   # oldest dropped


def test_buffer_prepend_preserves_session_start_under_cap(monkeypatch):
    monkeypatch.setattr(adk, "BUFFER_MAX_EVENTS", 3)
    for i in range(3):
        adk._buffer_append(
            [adk.build_event(f"adk.activity.{i}", {"n": i}, "o:tok")]
        )

    start = adk.build_event(adk.EVENT_SESSION_START, {"session_id": "s1"}, "o:tok")
    assert adk._buffer_prepend([start]) is True

    with open(adk.BUFFER_PATH, "r", encoding="utf-8") as f:
        names = [
            json.loads(line)["name"]
            for line in f.read().splitlines()
            if line.strip()
        ]
    assert names == [
        adk.EVENT_SESSION_START,
        "adk.activity.1",
        "adk.activity.2",
    ]


# --- Vorpal client event bridge --------------------------------------------
def test_report_client_events_accepts_and_posts_valid_batch(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(_client_events_envelope(), block=True)

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    assert len(captured_post) == 1
    _ikey, batch = captured_post[0]
    assert batch[0]["name"] == adk.EVENT_SESSION_START
    envelopes = _activity_events(captured_post)
    assert [envelope["name"] for envelope in envelopes] == [
        "adk.client.event",
        "adk.client.event",
    ]
    first = envelopes[0]["data"]
    assert first["client_event_name"] == "WidgetReady"
    assert first["client_batch_id"] == "batch-test"
    assert first["client_mount_id"] == "mount-test"
    assert first["client_tool_call_id"] == "tool-test"
    assert first["client_app_name"] == "AgentIcon"
    assert first["client_build_environment"] == "dev"
    assert first["client_build_number"] == "0"
    assert first["client_level"] == "info"
    assert first["client_event_timestamp"] == "2026-09-11T23:21:26.196Z"
    assert first["client_time_since_mount_ms"] == 12
    assert first["client_sequence_number"] == 1
    assert first["client_locale"] == "en-US"
    assert json.loads(first["client_properties"]) == {
        "count": 1,
        "flag": True,
        "label": "loaded",
        "tags": ["a", 2, False, None],
    }
    assert first["client_prop_dropped_count"] == 0
    # Property keys stay inside the JSON blob to keep the Aria field set fixed.
    assert not any(key.startswith("client_prop_") and key != "client_prop_dropped_count" for key in first)
    assert "developer_id" not in first


def test_v2_optional_fields_are_projected_without_generic_scrubbing(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    operation_id = "6f7c8f9c-1234-4abc-9def-0123456789ab"
    user_agent = "Mozilla/5.0 synthetic@example.test"

    result = adk.report_client_events(
        _client_events_envelope(
            buildNumber="",
            platform="Win32",
            userAgent=user_agent,
            events=[
                {
                    "eventName": "Save.Started",
                    "level": "info",
                    "eventTimestamp": "2026-09-11T23:21:26.198Z",
                    "timeSinceMount": 12.25,
                    "sequenceNumber": 42,
                    "locale": "en-US",
                    "displayMode": "inline",
                    "themeName": "dark",
                    "operationId": operation_id,
                    "properties": {"operationId": operation_id},
                }
            ],
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    data = _last_activity(captured_post)["data"]
    assert data["client_build_number"] == ""
    assert data["client_platform"] == "Win32"
    assert data["client_user_agent"] == user_agent
    assert data["client_event_timestamp"] == "2026-09-11T23:21:26.198Z"
    assert data["client_time_since_mount_ms"] == 12.25
    assert data["client_sequence_number"] == 42
    assert data["client_display_mode"] == "inline"
    assert data["client_theme_name"] == "dark"
    assert data["client_operation_id"] == operation_id
    assert json.loads(data["client_properties"]) == {"operationId": "<guid>"}


def test_unavailable_v2_optional_fields_remain_absent(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            toolCallId=None,
            events=[
                {
                    "eventName": "WidgetReady",
                    "level": "info",
                    "eventTimestamp": "2026-09-11T23:21:26.196Z",
                    "timeSinceMount": 0,
                    "sequenceNumber": 1,
                }
            ],
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    data = _last_activity(captured_post)["data"]
    for field in (
        "client_tool_call_id",
        "client_platform",
        "client_user_agent",
        "client_locale",
        "client_display_mode",
        "client_theme_name",
        "client_operation_id",
    ):
        assert field not in data


def test_vorpal_owns_event_names_and_sequence_order(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": "WidgetReady",
                    "level": "info",
                    "eventTimestamp": "2026-09-11T23:21:26.216Z",
                    "timeSinceMount": 20,
                    "sequenceNumber": 100,
                },
                {
                    "eventName": "Widget.Ready",
                    "level": "info",
                    "eventTimestamp": "2026-09-11T23:21:26.206Z",
                    "timeSinceMount": 10,
                    "sequenceNumber": 100,
                },
                {
                    "eventName": "Future.Name.From.Vorpal",
                    "level": "error",
                    "eventTimestamp": "2026-09-11T23:21:26.201Z",
                    "timeSinceMount": 5,
                    "sequenceNumber": 4,
                },
            ],
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 3}
    rows = [envelope["data"] for envelope in _activity_events(captured_post)]
    assert [row["client_event_name"] for row in rows] == [
        "WidgetReady",
        "Widget.Ready",
        "Future.Name.From.Vorpal",
    ]
    assert [row["client_sequence_number"] for row in rows] == [100, 100, 4]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sequenceNumber", 0),
        ("sequenceNumber", -1),
        ("sequenceNumber", 1.5),
        ("sequenceNumber", True),
        ("sequenceNumber", None),
        ("themeName", "system"),
        ("themeName", {}),
        ("operationId", "6F7C8F9C-1234-4ABC-9DEF-0123456789AB"),
        ("operationId", "not-a-guid"),
    ],
)
def test_invalid_v2_occurrence_metadata_rejects_the_batch(field, value, captured_post):
    event = {
        "eventName": "InvalidMetadata",
        "level": "info",
        "eventTimestamp": "2026-09-11T23:21:26.196Z",
        "timeSinceMount": 1,
        "sequenceNumber": 1,
    }
    event[field] = value

    result = adk.report_client_events(
        _client_events_envelope(events=[event]),
        block=True,
    )

    assert result["rejectedReason"] == "invalid_event_shape"
    assert captured_post == []


@pytest.mark.parametrize("field", ["platform", "userAgent", "buildNumber"])
def test_raw_v2_strings_are_size_bounded_without_truncation(field, captured_post):
    result = adk.report_client_events(
        _client_events_envelope(
            **{field: "x" * (adk.CLIENT_EVENTS_MAX_STRING_LENGTH + 1)}
        ),
        block=True,
    )

    assert result["rejectedReason"] == "invalid_event_shape"
    assert captured_post == []


def test_report_client_events_honors_opt_out_without_retrying(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")

    result = adk.report_client_events(_client_events_envelope(), block=True)

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    assert captured_post == []


def test_client_source_chronology_survives_buffer_reemission(monkeypatch):
    operation_id = "6f7c8f9c-1234-4abc-9def-0123456789ab"
    calls = []

    def _failing_post(_ikey, _envelopes):
        raise OSError("offline")

    monkeypatch.setattr(_fc, "_post", _failing_post)
    first = adk.report_client_events(
        _client_events_envelope(
            batchId="batch-retry",
            events=[
                {
                    "eventName": "Save.Started",
                    "level": "info",
                    "eventTimestamp": "2026-09-11T23:21:26.198Z",
                    "timeSinceMount": 12.25,
                    "sequenceNumber": 42,
                    "operationId": operation_id,
                }
            ],
        ),
        block=True,
    )

    assert first == {"status": "accepted", "acceptedEventCount": 1}

    def _successful_post(_ikey, envelopes):
        calls.append(envelopes)
        return 200

    monkeypatch.setattr(_fc, "_post", _successful_post)
    second = adk.report_client_events(
        _client_events_envelope(
            batchId="batch-next",
            events=[
                {
                    "eventName": "Save.Completed",
                    "level": "info",
                    "eventTimestamp": "2026-09-11T23:21:26.200Z",
                    "timeSinceMount": 20,
                    "sequenceNumber": 43,
                    "operationId": operation_id,
                }
            ],
        ),
        block=True,
    )

    assert second == {"status": "accepted", "acceptedEventCount": 1}
    replayed = next(
        event["data"] for event in calls[0]
        if event["name"] == adk.EVENT_CLIENT
    )
    assert replayed["client_batch_id"] == "batch-retry"
    assert replayed["client_event_timestamp"] == "2026-09-11T23:21:26.198Z"
    assert replayed["client_time_since_mount_ms"] == 12.25
    assert replayed["client_sequence_number"] == 42
    assert replayed["client_operation_id"] == operation_id


@pytest.mark.parametrize("schema_version", [1, 2.0, True, "2", None])
def test_report_client_events_rejects_unsupported_schema(schema_version, captured_post):
    result = adk.report_client_events(
        _client_events_envelope(schemaVersion=schema_version),
        block=True,
    )

    assert result == {
        "status": "rejected",
        "acceptedEventCount": 0,
        "rejectedReason": "unsupported_schema_version",
    }
    assert captured_post == []


def test_report_client_events_rejects_empty_and_oversized_batches(captured_post):
    empty = adk.report_client_events(_client_events_envelope(events=[]), block=True)
    oversized = adk.report_client_events(
        _client_events_envelope(
            events=[
                {"eventName": f"Event{i}", "timeSinceMount": i}
                for i in range(adk.CLIENT_EVENTS_MAX_BATCH_EVENTS + 1)
            ]
        ),
        block=True,
    )

    assert empty["rejectedReason"] == "empty_batch"
    assert oversized["rejectedReason"] == "batch_too_large"
    assert captured_post == []


_IDENTIFIER_FIELDS = {
    "batchId": "invalid_correlation_id",
    "mountId": "invalid_mount_id",
}


@pytest.mark.parametrize("field", list(_IDENTIFIER_FIELDS))
def test_each_identifier_field_reports_its_own_rejection_reason(field, captured_post):
    """A rejection must name the field that actually failed.

    The existing reason vocabulary distinguishes the batch identifier from
    mount-id failures.
    """
    expected_reason = _IDENTIFIER_FIELDS[field]

    # Exercise characters outside the accepted identifier format.
    result = adk.report_client_events(
        _client_events_envelope(**{field: "has spaces and @"}),
        block=True,
    )

    assert result["rejectedReason"] == expected_reason
    assert captured_post == []


def test_identifier_rejection_reasons_are_distinct():
    # Required stitching ids have distinct reasons; invalid optional tool-call
    # ids are omitted without a rejection.
    reasons = set(_IDENTIFIER_FIELDS.values())
    assert len(reasons) == 2
    assert reasons <= adk._CLIENT_EVENTS_REJECTED_REASONS


def test_rejection_reasons_survive_the_bounded_value_list_guard():
    # _rejection() coerces anything outside _CLIENT_EVENTS_REJECTED_REASONS to
    # invalid_event_shape, so a new reason that was not registered there would
    # be silently swallowed rather than reported.
    assert (
        adk._rejection(adk.CLIENT_EVENTS_REJECTED_INVALID_MOUNT_ID)["rejectedReason"]
        == adk.CLIENT_EVENTS_REJECTED_INVALID_MOUNT_ID
    )


def test_retired_reasons_are_gone_from_the_value_list():
    """Optional-field degradation has no batch-rejection reason.

    Property faults drop properties and tool-call-id faults omit that field.
    The rejection contract contains only conditions that reject a batch.
    """
    assert "invalid_property_type" not in adk._CLIENT_EVENTS_REJECTED_REASONS
    assert "invalid_tool_call_id" not in adk._CLIENT_EVENTS_REJECTED_REASONS
    assert not hasattr(adk, "CLIENT_EVENTS_REJECTED_INVALID_PROPERTY_TYPE")
    assert not hasattr(adk, "CLIENT_EVENTS_REJECTED_INVALID_TOOL_CALL_ID")


@pytest.mark.parametrize("field", list(_IDENTIFIER_FIELDS))
@pytest.mark.parametrize(
    "payload",
    [
        "jdoe@contoso.com",
        "C:\\Users\\jdoe\\secret.docx",
        "https://contoso.sharepoint.com/x",
        "6f7c8f9c-1234-4abc-9def-0123456789ab is the object id",
        "a b c",  # a space is enough to turn the field into free text
        "x" * 65,  # one over the single length bound
    ],
)
def test_client_identifiers_are_not_a_free_text_tunnel(field, payload, captured_post):
    """The ephemeral ids are emitted verbatim, so they must be identifier-shaped.

    Validate the whole value against the bounded ASCII format. Required ids
    retain their exact values because redaction would collapse distinct
    mounts and break event stitching.
    """
    expected_reason = _IDENTIFIER_FIELDS[field]

    result = adk.report_client_events(
        _client_events_envelope(**{field: payload}),
        block=True,
    )

    assert result["rejectedReason"] == expected_reason
    assert captured_post == []


def test_well_formed_client_identifiers_are_accepted(captured_post, monkeypatch):
    # Accept generated UUID-style ids and permitted dot/underscore/dash characters.
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            batchId="batch-6f7c8f9c-1234-4abc-9def-0123456789ab",
            mountId="mount-1a2b_3c.4d",
            toolCallId="tool-Call.42",
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    data = _last_activity(captured_post)["data"]
    assert data["client_batch_id"] == "batch-6f7c8f9c-1234-4abc-9def-0123456789ab"
    assert data["client_mount_id"] == "mount-1a2b_3c.4d"
    assert data["client_tool_call_id"] == "tool-Call.42"


def test_identifiers_without_the_legacy_prefixes_are_accepted(captured_post, monkeypatch):
    """Field names identify each id's role independently of its prefix.

    Bare UUIDs and ULIDs satisfying the bounded format allow producers to
    select an id scheme independently of ADK releases.
    """
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            batchId="6f7c8f9c-1234-4abc-9def-0123456789ab",
            mountId="01JQZ8XKMNP7RSTVWXYZ",  # bare ULID-style, no prefix
            toolCallId="call_abc.42",
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    data = _last_activity(captured_post)["data"]
    assert data["client_batch_id"] == "6f7c8f9c-1234-4abc-9def-0123456789ab"
    assert data["client_tool_call_id"] == "call_abc.42"


def test_identifier_length_bound_is_single_and_applies_to_the_whole_value():
    # The identifier format bounds the entire value to 1-64 characters.
    assert adk._valid_client_identifier("a" * 64) is True
    assert adk._valid_client_identifier("a" * 65) is False
    assert adk._valid_client_identifier("") is False
    assert adk._valid_client_identifier(123) is False


def test_free_text_event_names_are_scrubbed_not_rejected(captured_post, monkeypatch):
    """Event names occupy a fixed column and are scrubbed as string values.

    Accept Unicode and descriptive names while redacting matched sensitive
    content through the shared scrubber.
    """
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {"eventName": "Widget\U0001f600Ready", "timeSinceMount": 1},
                {
                    "eventName": "opened C:\\Users\\jdoe\\secret.docx for jdoe@contoso.com",
                    "timeSinceMount": 2,
                },
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    names = [
        envelope["data"]["client_event_name"]
        for envelope in _activity_events(captured_post)
    ]
    assert names[0] == "Widget\U0001f600Ready"
    # Redact the path and email embedded in the event name.
    assert names[1] == "opened <path> for <email>"


def test_oversized_property_strings_are_truncated_not_rejected(captured_post, monkeypatch):
    # Bound the emitted string while retaining its event.
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": "BigProp",
                    "timeSinceMount": 1,
                    "properties": {"blob": "x" * (adk.CLIENT_EVENTS_MAX_STRING_LENGTH + 1)},
                }
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    props = json.loads(_last_activity(captured_post)["data"]["client_properties"])
    assert props["blob"] == "x" * adk.CLIENT_EVENTS_MAX_STRING_LENGTH


def test_long_appname_and_locale_are_truncated_not_rejected(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            appName="A" * 500,
            events=[
                {
                    "eventName": "E",
                    "timeSinceMount": 1,
                    "locale": "L" * 500,
                }
            ],
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    data = _last_activity(captured_post)["data"]
    assert data["client_app_name"] == "A" * adk.CLIENT_EVENTS_MAX_STRING_LENGTH
    assert data["client_locale"] == "L" * adk.CLIENT_EVENTS_MAX_STRING_LENGTH


def test_many_properties_and_long_arrays_are_accepted(captured_post, monkeypatch):
    # The serialized blob budget bounds property bags of varying cardinality.
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": "Wide",
                    "timeSinceMount": 1,
                    "properties": {
                        **{f"k{i}": i for i in range(40)},
                        "tags": list(range(50)),
                    },
                }
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    props = json.loads(_last_activity(captured_post)["data"]["client_properties"])
    assert len(props) == 41
    assert props["tags"] == list(range(50))


def test_non_identifier_property_keys_are_kept_but_length_bounded():
    # Keys live inside a JSON string, so charset carries no schema risk.
    # Only length is bounded, so one key cannot eat the blob budget.
    blob, dropped = adk._client_properties_blob(
        {
            "bad-key": True,
            "with space": 1,
            "durationMs": 2,
            "x" * (adk.CLIENT_EVENTS_MAX_PROPERTY_KEY_LENGTH + 1): "evicted",
        }
    )

    assert json.loads(blob) == {"bad-key": True, "with space": 1, "durationMs": 2}
    assert dropped == 1


@pytest.mark.parametrize(
    ("event", "reason"),
    [
        ({"eventName": "", "timeSinceMount": 1}, "invalid_event_shape"),
        ({"eventName": 123, "timeSinceMount": 1}, "invalid_event_shape"),
        ({"eventName": "BadLocale", "timeSinceMount": 1, "locale": 5}, "invalid_event_shape"),
    ],
)
def test_report_client_events_rejects_out_of_contract_events(event, reason, captured_post):
    result = adk.report_client_events(
        _client_events_envelope(events=[event]),
        block=True,
    )

    assert result["rejectedReason"] == reason
    assert captured_post == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("eventTimestamp", 1_700_000_000_000),
        ("eventTimestamp", ""),
        ("eventTimestamp", "1700000000000"),
        ("eventTimestamp", "2026-09-11T23:21:26.196"),
        ("eventTimestamp", "not-a-timestamp"),
        ("eventTimestamp", True),
        ("timeSinceMount", float("nan")),
        ("timeSinceMount", float("inf")),
        ("timeSinceMount", -1),
        ("timeSinceMount", "12"),
        ("timeSinceMount", False),
    ],
)
def test_invalid_source_timing_rejects_the_batch(field, value, captured_post):
    event = {
        "eventName": "InvalidTiming",
        "level": "info",
        "eventTimestamp": "2026-09-11T23:21:26.196Z",
        "timeSinceMount": 0,
        "sequenceNumber": 1,
    }
    event[field] = value

    result = adk.report_client_events(
        _client_events_envelope(events=[event]),
        block=True,
    )

    assert result["rejectedReason"] == "invalid_event_shape"
    assert captured_post == []


def test_legacy_timing_fields_are_not_v2_aliases(captured_post):
    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": "LegacyTiming",
                    "level": "info",
                    "eventTimestampMs": 1_700_000_000_000,
                    "sequenceNumber": 1,
                    "timeSinceAppStart": 12,
                    "timeSinceMount": None,
                }
            ]
        ),
        block=True,
    )

    assert result["rejectedReason"] == "invalid_event_shape"
    assert captured_post == []


def test_malformed_property_bag_costs_the_bag_not_the_event(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {"eventName": "ListBag", "timeSinceMount": 1, "properties": ["not", "a", "dict"]},
                {
                    "eventName": "MixedBag",
                    "timeSinceMount": 2,
                    "properties": {"keep": "yes", "nested": {"a": 1}, "nan": float("inf")},
                },
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    first, second = (e["data"] for e in _activity_events(captured_post))
    assert json.loads(first["client_properties"]) == {}
    # A dropped bag stays distinguishable from an event that had no properties.
    assert first["client_prop_dropped_count"] == 1
    assert json.loads(second["client_properties"]) == {"keep": "yes"}
    assert second["client_prop_dropped_count"] == 2


def test_bad_tool_call_id_omits_the_field_and_keeps_the_batch(captured_post, monkeypatch):
    """An incompatible host-generated tool-call id is omitted.

    Batch and mount ids provide required stitching metadata, so the
    batch remains useful without the optional tool-call id.
    """
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(toolCallId="tool/call:42"),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    data = _last_activity(captured_post)["data"]
    assert "client_tool_call_id" not in data
    # The fields that DO stitch a mount together are still rejected, not omitted.
    assert data["client_batch_id"] == "batch-test"


def test_client_level_is_required_and_emitted(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {"eventName": "E", "timeSinceMount": 1, "level": "error"},
                {"eventName": "F", "timeSinceMount": 2, "level": "info"},
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    first, second = (e["data"] for e in _activity_events(captured_post))
    assert first["client_level"] == "error"
    assert second["client_level"] == "info"


def test_unknown_envelope_fields_are_ignored_not_rejected(captured_post, monkeypatch):
    """Direct SDK calls tolerate unknown envelope keys.

    FastMCP's argument model drops extra top-level arguments on the tool path;
    the SDK also ignores unknown keys when called directly.
    """
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(rawPayload="ignored by the transport"),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    # The unknown key is not carried onto the emitted rows either.
    data = _last_activity(captured_post)["data"]
    assert not any("rawPayload" in key for key in data)


def test_unknown_event_fields_are_ignored_not_rejected(captured_post, monkeypatch):
    """Optional event fields can be added independently of ADK releases.

    Nested event keys reach the SDK unchanged. It reads known fields and
    ignores extra metadata while emitting the supported event content.
    """
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": "WidgetReady",
                    "timeSinceMount": 12,
                    "someFutureField": "not yet known to ADK",
                    "properties": {"stage": "loaded"},
                }
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    # Only recognized event fields contribute to the emitted Aria columns.
    data = _last_activity(captured_post)["data"]
    assert not any("someFutureField" in key for key in data)
    assert not any(value == "not yet known to ADK" for value in data.values())
    assert data["client_event_name"] == "WidgetReady"
    assert json.loads(data["client_properties"]) == {"stage": "loaded"}

def test_report_client_events_scrubs_paths_urls_emails_and_guids(captured_post, monkeypatch):
    # Bounded primitives still reach Aria verbatim unless they go through
    # _scrub, so a widget property carrying a UPN/local path/object id would
    # contradict the approved Data Profile ("no user-linkable IDs, no customer
    # content"). Every string the bridge emits must be redacted.
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": "WidgetReady",
                    "timeSinceMount": 1,
                    "properties": {
                        "note": "C:\\Users\\jdoe\\secret.docx see https://contoso.sharepoint.com/x",
                        "owner": "jdoe@contoso.com",
                        "objectId": "6f7c8f9c-1234-4abc-9def-0123456789ab",
                        "tags": ["a@b.com", "ok"],
                        "count": 3,
                    },
                }
            ]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    data = _last_activity(captured_post)["data"]
    props = json.loads(data["client_properties"])
    assert props["note"] == "<path> see <url>"
    assert props["owner"] == "<email>"
    assert props["objectId"] == "<guid>"
    # Array elements are redacted too; non-strings pass through untouched.
    assert props["tags"] == ["<email>", "ok"]
    assert props["count"] == 3
    # Keys are call-site literals and are never scrubbed — rewriting them would
    # corrupt the field names analysts query inside the blob.
    assert set(props) == {"note", "owner", "objectId", "tags", "count"}


def test_properties_are_scrubbed_per_value_never_over_the_blob():
    """Scrubbing the serialized blob would destroy it.

    ``_scrub``'s ``(?<!\\w)/[^\\s]+`` -> ``<path>`` rule runs to the next
    whitespace, and compact JSON has none. Applied to ``{"a":"/x","b":"y"}`` it
    eats through the closing brace and leaves an unparseable document, taking
    every property with it. Scrubbing each value first keeps the damage scoped
    to the one field that actually carried a path.
    """
    blob, dropped = adk._client_properties_blob({"a": "/etc/passwd", "b": "y"})

    assert json.loads(blob) == {"a": "<path>", "b": "y"}
    assert dropped == 0
    # The failure mode this guards against, made explicit.
    assert adk._scrub('{"a":"/x","b":"y"}') != '{"a":"<path>","b":"y"}'


def test_non_finite_numbers_are_filtered_before_serialization():
    """``json.dumps`` emits bare ``NaN``/``Infinity``, which is not valid JSON.

    Left in, they would make the entire blob unparseable by ``parse_json`` on
    the KQL side, so a single bad number would cost every property on the event
    rather than itself.
    """
    blob, dropped = adk._client_properties_blob(
        {"good": 1.5, "nan": float("nan"), "inf": float("inf")}
    )

    assert json.loads(blob) == {"good": 1.5}
    assert dropped == 2
    assert "NaN" not in blob and "Infinity" not in blob


def test_unserializable_property_values_are_dropped_individually():
    blob, dropped = adk._client_properties_blob(
        {"ok": "keep", "nested": {"a": 1}, "matrix": [[1, 2]], "obj": object()}
    )

    assert json.loads(blob) == {"ok": "keep"}
    assert dropped == 3


def test_oversized_properties_are_shed_until_the_blob_fits():
    """Shed whole properties until the serialized bag fits its byte budget.

    The largest properties are removed first, preserving a parseable JSON
    object and accounting for every dropped property.
    """
    properties = {f"k{i}": "x" * 200 for i in range(60)}

    blob, dropped = adk._client_properties_blob(properties)

    assert len(blob.encode("utf-8")) <= adk.CLIENT_EVENTS_MAX_PROPERTIES_BYTES
    survivors = json.loads(blob)  # still parseable, which truncation would not be
    assert dropped > 0
    assert len(survivors) == 60 - dropped
    assert all(value == "x" * 200 for value in survivors.values())


def test_missing_properties_still_emit_a_parseable_blob(captured_post, monkeypatch):
    """The emitted field set must be fixed, or ``SCHEMA_VERSION`` means nothing."""
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")

    result = adk.report_client_events(
        _client_events_envelope(
            events=[{"eventName": "NoProps", "timeSinceMount": 1}]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 1}
    data = _last_activity(captured_post)["data"]
    assert json.loads(data["client_properties"]) == {}
    assert data["client_prop_dropped_count"] == 0


def test_report_client_events_rejection_leaves_no_session_side_effect(captured_post):
    # get_session() WRITES ~/.adk/session.json: it mints a fresh id once the
    # inactivity window lapses and stamps `last` on every call. A batch that is
    # ultimately rejected must not mutate ADK session state.
    import os

    assert not os.path.exists(adk.SESSION_PATH)

    result = adk.report_client_events(
        _client_events_envelope(batchId="not a valid id"),
        block=True,
    )

    assert result["rejectedReason"] == "invalid_correlation_id"
    assert not os.path.exists(adk.SESSION_PATH)
    assert captured_post == []


def test_report_client_events_fails_open_on_internal_fault(monkeypatch, captured_post):
    # Vorpal reads a result without a `status` as a transient failure and
    # retries the batch, so an internal ADK fault must never escape as an
    # exception. It resolves to an acceptance for the WHOLE batch: Vorpal
    # rejects an acknowledgement that doesn't account for every sent event.
    def _boom(*args, **kwargs):
        raise OSError("state dir gone")

    monkeypatch.setattr(adk, "common_dimensions", _boom)

    result = adk.report_client_events(_client_events_envelope(), block=True)

    assert result == {"status": "accepted", "acceptedEventCount": 2}
    assert captured_post == []


def test_batch_cap_is_an_oom_guard_not_a_vorpal_contract():
    """The out-of-memory guard leaves room for independent client batch sizing."""
    assert adk.CLIENT_EVENTS_MAX_BATCH_EVENTS >= 1000


def test_failed_maximum_client_batch_preserves_start_within_event_cap(monkeypatch):
    monkeypatch.setattr(_fc, "_post", lambda *_args: 503)
    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {"eventName": f"E{index}", "timeSinceMount": index}
                for index in range(adk.CLIENT_EVENTS_MAX_BATCH_EVENTS)
            ]
        ),
        block=True,
    )

    assert result == {
        "status": "accepted",
        "acceptedEventCount": adk.CLIENT_EVENTS_MAX_BATCH_EVENTS,
    }
    buffered = Path(adk.BUFFER_PATH).read_text(encoding="utf-8").splitlines()
    assert len(buffered) == adk.BUFFER_MAX_EVENTS
    records = [json.loads(line) for line in buffered]
    assert records[0]["name"] == adk.EVENT_SESSION_START
    assert all("envelope" not in record for record in records)


def test_failed_maximum_client_batch_stays_within_byte_cap(monkeypatch):
    monkeypatch.setattr(_fc, "_post", lambda *_args: 503)
    properties = {f"k{index}": "x" * 200 for index in range(35)}
    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {
                    "eventName": f"E{index}",
                    "timeSinceMount": index,
                    "properties": properties,
                }
                for index in range(adk.CLIENT_EVENTS_MAX_BATCH_EVENTS)
            ]
        ),
        block=True,
    )

    assert result == {
        "status": "accepted",
        "acceptedEventCount": adk.CLIENT_EVENTS_MAX_BATCH_EVENTS,
    }
    assert Path(adk.BUFFER_PATH).stat().st_size <= adk.BUFFER_MAX_BYTES
    first = json.loads(
        Path(adk.BUFFER_PATH).read_text(encoding="utf-8").splitlines()[0]
    )
    assert first["name"] == adk.EVENT_SESSION_START


def test_fail_open_echoes_the_full_sent_count(monkeypatch, captured_post):
    """A fail-open acknowledgement echoes every event the caller sent.

    Vorpal requires an acknowledgement to account for the whole batch so it
    can finish handling every event without retrying.
    """
    def _boom(*_args, **_kwargs):
        raise RecursionError("validator blew up")

    monkeypatch.setattr(adk, "common_dimensions", _boom)

    result = adk.report_client_events(
        _client_events_envelope(
            events=[{"eventName": "E", "timeSinceMount": 1} for _ in range(20)]
        ),
        block=True,
    )

    assert result == {"status": "accepted", "acceptedEventCount": 20}
    assert captured_post == []


def test_oversized_batch_is_rejected_on_the_normal_path(captured_post):
    # Accept a 100-event batch and reject a batch exceeding the safety cap.
    ok = adk.report_client_events(
        _client_events_envelope(
            events=[{"eventName": "E", "timeSinceMount": 1} for _ in range(100)]
        ),
        block=True,
    )
    assert ok == {"status": "accepted", "acceptedEventCount": 100}

    result = adk.report_client_events(
        _client_events_envelope(
            events=[
                {"eventName": "E", "timeSinceMount": 1}
                for _ in range(adk.CLIENT_EVENTS_MAX_BATCH_EVENTS + 1)
            ]
        ),
        block=True,
    )

    assert result["rejectedReason"] == "batch_too_large"


# --- capability taxonomy + normalization ----------------------------------
def test_normalize_capability_known_values_pass_through():
    for cap in adk.ADK_CAPABILITIES:
        assert adk.normalize_capability(cap) == cap


def test_normalize_capability_empty_stays_empty():
    # Some events legitimately carry no capability (e.g. an uncategorized
    # session) — those must NOT be coerced to "unknown".
    assert adk.normalize_capability("") == ""
    assert adk.normalize_capability(None) == ""


def test_normalize_capability_case_and_whitespace_insensitive():
    assert adk.normalize_capability("  Topic_Create ") == "topic_create"
    assert adk.normalize_capability("WORKFLOW_DELETE") == "workflow_delete"


def test_normalize_capability_unknown_bucketed():
    assert adk.normalize_capability("bogus") == adk.CAPABILITY_UNKNOWN
    assert adk.normalize_capability("topics") == adk.CAPABILITY_UNKNOWN


def test_emit_capability_use_coerces_unknown(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_capability_use("not-a-real-cap", block=True)
    data = _last_activity(captured_post)["data"]
    # Out-of-taxonomy values still emit, but land in the controlled bucket so
    # the "Capability Usage by Type" dimension never mints stray slices.
    assert data["adk_capability"] == adk.CAPABILITY_UNKNOWN


def test_emit_capability_use_known_value_preserved(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_capability_use("Topic_Create", block=True)
    assert _last_activity(captured_post)["data"]["adk_capability"] == "topic_create"


# --- session start no longer carries a capability dimension ---------------
def test_start_session_omits_capability_dimension(captured_post):
    # "Sessions by Capability" was removed; adk.session.start is now a plain
    # engagement signal (feeds session total/trend only) and must NOT carry an
    # adk_capability. The old code hardcoded "connect" here, which is exactly
    # the mislabeling bug that motivated dropping the chart.
    res = adk.start_session(block=True)
    assert res["sent"] is True
    data = captured_post[0][1][0]["data"]
    assert "adk_capability" not in data


# --- the capabilities wired across the kit stay in the canonical list ------
def test_wired_capabilities_are_in_canonical_list():
    """Every capability string the entry points / SKILL.md skills emit must be
    a member of ADK_CAPABILITIES, or it would silently normalize to
    "unknown" on the dashboards. This is the "keep in sync" contract."""
    wired = {
        # emit_capability_use(...) from the Python entry points
        "setup", "evaluation_validate",
        "backup_template_configs", "restore_template_configs",
        "analytics",
        "push",
        # discover_inventory.py and planner/cli.py emit directly (script-backed
        # skills, no shim -- emit_capability_use does not dedupe, so wiring
        # both would double-count)
        "discover", "planner",
        # emit_flightcheck_*() event family
        "flightcheck",
        # emit_capability.py shim invocations across the SKILL.md skills
        # (publish.py also invokes the shim with "publishing")
        "connect",
        "topic_create", "topic_update", "topic_delete",
        "topic_review", "topic_test",
        "workflow_test",
        "evaluation_create", "evaluation_update", "evaluation_delete",
        "cleanup", "troubleshoot",
        "publishing",
    }
    missing = wired - set(adk.ADK_CAPABILITIES)
    assert not missing, f"wired capabilities not in ADK_CAPABILITIES: {missing}"


# --- reverse direction: every canonical capability must actually be emitted -
def test_every_active_canonical_capability_is_actually_emitted():
    """Reverse of ``test_wired_capabilities_are_in_canonical_list``: every
    active value declared in ``ADK_CAPABILITIES`` must be emitted somewhere in the
    kit, so a dead value (added to the tuple but never wired to a real
    skill or entry point) fails CI.

    Scans ``solutions/ess-maker-skills/scripts`` and
    ``solutions/ess-maker-skills/src/skills`` for these emit sites:

      * shim usage in SKILL.md: ``python scripts/emit_capability.py <cap>``
      * shim usage from Python subprocess: ``"emit_capability.py"), "<cap>"``
      * direct Python call: ``emit_capability_use("<cap>"...``
      * event-family kwarg: ``adk_capability="<cap>"`` (also matches the
        default value on ``emit_flightcheck_*`` signatures)
    """
    import re as _re
    from pathlib import Path as _Path

    repo_root = _Path(__file__).resolve().parent.parent
    scripts_dir = repo_root / "solutions" / "ess-maker-skills" / "scripts"
    skills_dir = repo_root / "solutions" / "ess-maker-skills" / "src" / "skills"

    md_pat = _re.compile(r'emit_capability\.py\s+([A-Za-z_][A-Za-z0-9_\-]*)')
    py_shim_pat = _re.compile(
        r'"emit_capability\.py"\)?\s*,\s*\n?\s*["\']([A-Za-z_][A-Za-z0-9_\-]*)["\']'
    )
    use_pat = _re.compile(
        r'emit_capability_use\(\s*["\']([A-Za-z_][A-Za-z0-9_\-]*)["\']'
    )
    kw_pat = _re.compile(
        r'adk_capability\s*[:=]\s*(?:str\s*=\s*)?["\']([A-Za-z_][A-Za-z0-9_\-]*)["\']'
    )

    emitted: set[str] = set()
    for path in scripts_dir.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pat in (py_shim_pat, use_pat, kw_pat):
            for m in pat.finditer(text):
                emitted.add(m.group(1))
    # Scan every prompt-file the skills dispatch chain reads, not just
    # SKILL.md. Some SKILLs (connect, in particular) defer their emit into a
    # step*.md file so the ``--connector`` value can be attached AFTER the
    # user picks Workday vs ServiceNow. Restricting the scan to SKILL.md
    # would misclassify those deferred capabilities as dead.
    for path in skills_dir.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for m in md_pat.finditer(text):
            emitted.add(m.group(1))

    canonical = set(adk.ADK_CAPABILITIES)
    inactive = {
        # Maker-facing workflow authoring and deletion are outside ADK.
        "workflow_create", "workflow_update", "workflow_delete",
    }
    assert inactive.isdisjoint(emitted)
    dead = canonical - emitted - inactive
    assert not dead, (
        "Capabilities declared in ADK_CAPABILITIES but never emitted anywhere "
        f"in the kit: {sorted(dead)}. Either wire them to a real skill / "
        "entry point, or remove them from the canonical tuple."
    )


# --- guard: any string a caller passes to the shim must be canonical --------
def test_no_caller_passes_a_noncanonical_capability_to_the_shim():
    """Scan the repo for ``emit_capability.py <cap>`` invocations — both
    Python subprocess calls (from ``scripts/*.py``) and SKILL.md steps — and
    assert every capability argument is a member of ``ADK_CAPABILITIES``.

    This is the guardrail the hardcoded ``wired`` set in the test above
    doesn't provide: a fresh caller that hardcodes a typo (as ``publish.py``
    did with ``"publish"`` vs the canonical ``"publishing"``) silently maps
    to ``CAPABILITY_UNKNOWN`` on the dashboards. Scanning source directly
    catches the typo the first time it lands, no manual list update needed.
    """
    import re as _re
    from pathlib import Path as _Path

    repo_root = _Path(__file__).resolve().parent.parent
    scripts_dir = repo_root / "solutions" / "ess-maker-skills" / "scripts"
    skills_dir = repo_root / "solutions" / "ess-maker-skills" / "src" / "skills"

    # Python subprocess form:
    #   subprocess.run([..., "emit_capability.py"), "<cap>"], ...)
    # SKILL.md form:
    #   python scripts/emit_capability.py <cap>
    py_pat = _re.compile(r'"emit_capability\.py"\)\s*,\s*\n?\s*"([^"]+)"')
    md_pat = _re.compile(r'emit_capability\.py\s+([A-Za-z_][A-Za-z0-9_\-]*)')

    offenders: list[tuple[str, str]] = []
    for path in scripts_dir.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for m in py_pat.finditer(text):
            cap = m.group(1)
            if cap not in adk.ADK_CAPABILITIES:
                offenders.append((str(path.relative_to(repo_root)), cap))
    # Scan every prompt file, not just SKILL.md — deferred emits live in
    # step*.md (see the reverse scanner above for the same rationale).
    for path in skills_dir.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        for m in md_pat.finditer(text):
            cap = m.group(1)
            if cap not in adk.ADK_CAPABILITIES:
                offenders.append((str(path.relative_to(repo_root)), cap))

    assert not offenders, (
        "Non-canonical capability strings passed to emit_capability.py — these "
        "would silently normalize to CAPABILITY_UNKNOWN on the dashboards. "
        f"Offenders (file, capability): {offenders}"
    )



# --- emit_capability.py shim (the SKILL.md-driven hook) -------------------
def test_shim_emits_capability_and_exits_zero(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main(["emit_capability.py", "topic_create"])
    assert rc == 0
    assert len(captured_post) == 1
    envelope = _last_activity(captured_post)
    assert envelope["name"] == "adk.capability.use"
    assert envelope["data"]["adk_capability"] == "topic_create"


def test_shim_unknown_capability_still_exits_zero(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main(["emit_capability.py", "not-real"])
    assert rc == 0
    # Emitted, but bucketed — a bad SKILL.md argument can't fail the step and
    # can't pollute the dashboard dimension.
    assert (
        _last_activity(captured_post)["data"]["adk_capability"]
        == adk.CAPABILITY_UNKNOWN
    )


def test_shim_list_and_help_do_not_emit(captured_post):
    import emit_capability
    assert emit_capability.main(["emit_capability.py", "--list"]) == 0
    assert emit_capability.main(["emit_capability.py", "--help"]) == 0
    assert emit_capability.main(["emit_capability.py"]) == 0  # no args -> help
    assert captured_post == []


def test_shim_no_op_when_telemetry_disabled(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")
    rc = emit_capability.main(["emit_capability.py", "cleanup"])
    assert rc == 0
    assert captured_post == []


def test_shim_never_raises_even_if_post_fails(monkeypatch):
    import emit_capability

    def _boom(ikey, envelopes):
        raise RuntimeError("network down")

    monkeypatch.setattr(_fc, "_post", _boom)
    # Fail-open contract: a telemetry failure must never fail the skill step.
    assert emit_capability.main(["emit_capability.py", "troubleshoot"]) == 0


# --- deploy-target classification (sandbox vs production) ------------------
def test_classify_deploy_target_non_prod_skus_map_to_sandbox():
    for sku in ("Sandbox", "Trial", "Developer", "Teams",
                "SubscriptionBasedTrial", "Support", "Playground"):
        assert adk.classify_deploy_target(sku) == "sandbox"


def test_classify_deploy_target_prod_skus_map_to_production():
    for sku in ("Production", "Default"):
        assert adk.classify_deploy_target(sku) == "production"


def test_classify_deploy_target_unknown_or_empty_defaults_to_production():
    for sku in ("", None, "SomethingNew", "   "):
        assert adk.classify_deploy_target(sku) == "production"


def test_classify_deploy_target_is_case_and_whitespace_insensitive():
    assert adk.classify_deploy_target("  sAnDbOx  ") == "sandbox"
    assert adk.classify_deploy_target(" PRODUCTION ") == "production"


# --- subprocess-spawn regression (SKILL.md shim path) ---------------------
def test_emit_capability_shim_subprocess_stamps_cached_tenant_id(tmp_path):
    """A *fresh* subprocess launched by SKILL.md must stamp tenant_id.

    Reproduces the regression that motivated PR #237: SKILL.md invokes
    ``python scripts/emit_capability.py <cap>`` from the maker's shell — a
    brand-new interpreter that never calls ``set_identity`` yet must still
    emit ``adk.capability.use`` events carrying the maker's tenant_id so
    they land on the customer-filtered dashboard. The on-disk
    ``.local/.tenant_id`` cache written by an earlier ``set_identity`` call
    (in the parent auth flow) is the only bridge across the process
    boundary. If we ever regress the ``common_dimensions`` fallback (e.g.
    someone re-adds a "tenant_id is None -> return ''" short-circuit),
    this test catches it end-to-end without any monkeypatching of the
    telemetry module.

    Transport is intentionally broken by pointing ``HTTPS_PROXY`` at a dead
    localhost port so the POST fails and the event lands in the on-disk
    ``telemetry-buffer.ndjson`` where we can inspect ``.data.tenant_id``.
    Sync mode keeps the emit on the calling thread — no daemon-thread race.
    """
    import os as _os
    import subprocess as _sp

    scripts_dir = _os.path.abspath(
        _os.path.join(
            _os.path.dirname(__file__),
            "..",
            "solutions",
            "ess-maker-skills",
            "scripts",
        )
    )
    shim = _os.path.join(scripts_dir, "emit_capability.py")
    assert _os.path.exists(shim), shim

    # Parent flow: seed the on-disk tenant_id cache with a canonical GUID.
    local_dir = tmp_path / ".local"
    local_dir.mkdir()
    (local_dir / _fc._TENANT_ID_FILE).write_text(
        json.dumps(
            {
                "version": 1,
                "tenant_id": "00000000-0000-0000-0000-0000000000ab",
            }
        ),
        encoding="utf-8",
    )

    home = tmp_path / "home"
    home.mkdir()
    env = {
        **_os.environ,
        "USERPROFILE": str(home),
        "HOME": str(home),
        # Force POST to fail so the event is buffered to disk (where we
        # can read it back).
        "HTTPS_PROXY": "http://127.0.0.1:1",
        "HTTP_PROXY": "http://127.0.0.1:1",
        "ESS_ADK_TELEMETRY": "on",
        "ESS_ADK_TELEMETRY_SYNC": "1",
        "ESS_ADK_ARIA_ENV": "dev",
    }
    # Some CI hosts inject a NO_PROXY that would exempt the OneCollector
    # endpoint from the fake proxy — drop it so HTTPS_PROXY actually applies.
    env.pop("NO_PROXY", None)
    env.pop("no_proxy", None)

    result = _sp.run(
        [__import__("sys").executable, shim, "setup"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)

    buf_path = home / ".adk" / "telemetry-buffer.ndjson"
    assert buf_path.exists(), (
        f"expected {buf_path} to be created by the shim; stdout={result.stdout!r}"
        f" stderr={result.stderr!r}"
    )
    lines = [
        line for line in buf_path.read_text(encoding="utf-8").splitlines() if line
    ]
    assert lines, "buffer file is empty"
    ev = json.loads(lines[-1])
    data = ev.get("data", {})
    assert data.get("tenant_id") == "00000000-0000-0000-0000-0000000000ab", data
    assert data.get("adk_capability") == "setup", data


# --- tenant-id sanitization (test-fixture leak defense) --------------------
# Historical bug: tests that monkey-patched ``auth.discover_tenant`` to return
# the literal string ``"tenant-id"`` (or that let it fall through the auth
# path with a similarly non-GUID value) shipped real ``adk.*`` events to the
# prod Aria cube during CI/local runs. Those events classified as ``customer``
# (since ``"tenant-id"`` is neither the Microsoft nor EmployeeHub GUID) and
# polluted the ``backup_template_configs`` / ``restore_template_configs``
# customer usage counts. The autouse ``_disable_adk_telemetry`` fixture in
# ``tests/conftest.py`` is the primary defense (short-circuits at
# ``telemetry_enabled()``); this sanitizer in ``set_identity`` is the second
# layer so that even if a future test overrides that env var, a bad
# ``tenant_id`` still can't reach the wire.
def test_set_identity_normalizes_non_guid_tenant_id_to_empty(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    ident = adk.set_identity(tenant_id="tenant-id")  # the historical leak value
    assert ident["tenant_id"] == ""
    # common_dimensions must NOT stamp a bad tenant on the event either.
    dims = adk.common_dimensions(adk.SURFACE_CLI, session_id="sid-1")
    assert dims["tenant_id"] == ""
    # classify_tenant then labels the event as "unknown" (excluded from the
    # customer bucket on the External dashboard).
    assert _fc.classify_tenant(dims["tenant_id"]) == "unknown"


def test_set_identity_accepts_canonical_guid_and_normalizes_case(monkeypatch):
    monkeypatch.setattr(_fc, "get_instance_id", lambda: "install-guid-1")
    # Mixed-case + surrounding whitespace round-trip to lowercase, dashes preserved.
    ident = adk.set_identity(tenant_id="  ABCDEF01-2345-6789-ABCD-EF0123456789  ")
    assert ident["tenant_id"] == "abcdef01-2345-6789-abcd-ef0123456789"


@pytest.mark.parametrize(
    "bad",
    [
        "tenant-id",                              # historical fixture leak
        "unknown",                                # sentinel string
        "abcdef01-2345-6789-abcd-ef012345678",    # 11-char trailing group (short)
        "abcdef012345-6789-abcd-ef0123456789",    # dash in wrong offset
        "gggggggg-gggg-gggg-gggg-gggggggggggg",   # non-hex
        "Contoso",                                # display name accidentally routed here
    ],
)
def test_sanitize_tenant_id_rejects_non_guid(bad):
    assert adk._sanitize_tenant_id(bad) == ""


def test_sanitize_tenant_id_preserves_empty():
    assert adk._sanitize_tenant_id("") == ""
    assert adk._sanitize_tenant_id("   ") == ""


# --- connector attribution (ADO 7943641) ----------------------------------
def test_normalize_connector_known_values_pass_through():
    for c in adk.CONNECTORS:
        assert adk.normalize_connector(c) == c


def test_normalize_connector_empty_stays_empty():
    # Most events legitimately have no connector context (topic authoring,
    # workflow deletion, etc.). Empty must NOT coerce to "unknown".
    assert adk.normalize_connector("") == ""
    assert adk.normalize_connector(None) == ""


def test_normalize_connector_case_and_whitespace_insensitive():
    assert adk.normalize_connector("  Workday  ") == "workday"
    assert adk.normalize_connector("SERVICENOW") == "servicenow"


def test_normalize_connector_legacy_sentinel_preserved():
    # The "legacy" sentinel labels events that predate connector attribution
    # (generic "connect" capability without a --connector arg). It must
    # round-trip verbatim so the pre-attribution corpus stays queryable as
    # its own bucket instead of collapsing into "unknown".
    assert adk.normalize_connector("legacy") == adk.CONNECTOR_LEGACY
    assert adk.normalize_connector(" Legacy ") == adk.CONNECTOR_LEGACY


def test_normalize_connector_unknown_bucketed():
    # Out-of-taxonomy values still emit but land in the controlled bucket so
    # the "connector" dimension never mints stray slices.
    assert adk.normalize_connector("adp") == adk.CONNECTOR_UNKNOWN
    assert adk.normalize_connector("workday-soap") == adk.CONNECTOR_UNKNOWN
    assert adk.normalize_connector("wd") == adk.CONNECTOR_UNKNOWN


def test_emit_capability_use_stamps_connector(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_capability_use("connect", connector="workday", block=True)
    data = _last_activity(captured_post)["data"]
    assert data["adk_capability"] == "connect"
    assert data["connector"] == "workday"


def test_emit_capability_use_omitted_connector_is_empty(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_capability_use("topic_create", block=True)
    data = _last_activity(captured_post)["data"]
    # Topic authoring is not connector-scoped; the field is always present
    # (Kusto column shape stays stable) but empty.
    assert data["connector"] == ""


def test_emit_capability_use_unknown_connector_bucketed(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_capability_use("connect", connector="Sap", block=True)
    assert _last_activity(captured_post)["data"]["connector"] == adk.CONNECTOR_UNKNOWN


def test_emit_flightcheck_run_carries_connector(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_flightcheck_run(agent_id="a1", connector="servicenow", block=True)
    data = _last_activity(captured_post)["data"]
    assert data["connector"] == "servicenow"


def test_emit_flightcheck_result_carries_connector(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_flightcheck_result(agent_id="a1", connector="workday", result="pass", block=True)
    assert _last_activity(captured_post)["data"]["connector"] == "workday"


@pytest.mark.parametrize("emit", [adk.emit_flightcheck_run, adk.emit_flightcheck_result])
@pytest.mark.parametrize(
    ("branch", "invocation_source", "expected"),
    [
        ("other", "adk", "declarative_agent"),
        ("main-ca", "adk", "custom_agent"),
        ("other", "cli", "unknown"),
        ("main", "installer", "declarative_agent"),
        ("main-ca", "connect", "custom_agent"),
    ],
)
def test_flightcheck_agent_type_uses_invocation_source(
    captured_post, monkeypatch, emit, branch, invocation_source, expected,
):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    monkeypatch.setattr(_fc, "get_toolkit_git_branch", lambda: branch)

    emit(invocation_source=invocation_source, block=True)

    assert captured_post[0][1][0]["data"]["agent_type"] == expected


def test_emit_flightcheck_error_carries_connector(captured_post, monkeypatch):
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    adk.emit_flightcheck_error(agent_id="a1", connector="workday", error_code="X", block=True)
    assert _last_activity(captured_post)["data"]["connector"] == "workday"


def test_schema_version_bump_records_agent_type_dim():
    # Retain earlier dimensions alongside optional Planner invocation attribution.
    assert adk.SCHEMA_VERSION == "1.10.0"


@pytest.mark.parametrize("outcome", ["success", "failure"])
def test_legacy_api_call_shape_is_exactly_compatible(monkeypatch, outcome):
    captured = []
    common = {"schema_version": adk.SCHEMA_VERSION, "agent_type": "declarative_agent"}
    monkeypatch.setattr(adk, "get_session", lambda surface: ("session", False))
    monkeypatch.setattr(adk, "common_dimensions", lambda *args, **kwargs: dict(common))
    monkeypatch.setattr(
        adk, "_emit", lambda name, data, **kwargs: captured.append((name, data)),
    )
    # Existing integrations supply no MCP metadata and retain their error fields.
    adk.emit_api_call(
        api_endpoint="create_announcement", outcome=outcome, latency_ms=12,
        error_code="api_error" if outcome == "failure" else "",
        error_category="api" if outcome == "failure" else "",
        error_message="safe message" if outcome == "failure" else "",
    )
    expected = {
        **common, "api_endpoint": "create_announcement",
        "outcome": outcome, "latency_ms": 12,
    }
    if outcome == "failure":
        expected.update(
            error_code="api_error", error_category="api", error_message="safe message",
        )
    assert captured == [(adk.EVENT_API_CALL, expected)]


def test_mcp_optional_projection_preserves_safe_values_and_identity(captured_post):
    adk._IDENTITY.update(
        tenant_id="00000000-0000-0000-0000-000000001111",
        tenant_name="Stale organization",
    )
    adk.emit_api_call(
        api_endpoint="registered_business_tool", mcp_server="code-owned-server",
        server_operation_id="7d556dce-36c8-45db-a6cd-b23d3c091898",
        correlation_id="6f7c8f9c-1234-4abc-9def-0123456789ab",
        client_request_id="7d556dce-36c8-45db-a6cd-b23d3c091899",
        result_kind="success", tenant_id="", tenant_name="",
        http_attempt_count=0, retry_count=0, auth_refresh_count=0,
        retry_exhausted=False,
        usage={
            "quick_link_count": 3, "prompt_count": 5, "category_count": 2,
            "config_branding_present": False, "draft_present": True,
            "widget": "quick-links",
        },
        block=True,
    )
    row = _last_activity(captured_post)["data"]
    assert row["tenant_id"] == row["tenant_name"] == ""
    assert row["tenant_class"] == "unknown"
    assert row["mcp_server"] == "code-owned-server"
    assert row["correlation_id"] == "6f7c8f9c-1234-4abc-9def-0123456789ab"
    assert row["client_request_id"] == "7d556dce-36c8-45db-a6cd-b23d3c091899"
    assert row["quick_link_count"] == 3
    assert row["prompt_count"] == 5
    assert row["category_count"] == 2
    assert row["config_branding_present"] is False
    assert row["widget"] == "quick-links"
    assert row["http_attempt_count"] == 0
    assert row["retry_exhausted"] is False
    assert "http_status" not in row
    assert "failure_http_status" not in row
    assert "write_state" not in row
    assert "agent_type" in row
    assert "toolkit_git_sha" in row


def _http_attempt_fields():
    return {
        "mcp_server": "test-server",
        "api_endpoint": "registered_tool",
        "correlation_id": "6f7c8f9c-1234-4abc-9def-0123456789ab",
        "client_request_id": "7d556dce-36c8-45db-a6cd-b23d3c091897",
        "server_operation_id": "7d556dce-36c8-45db-a6cd-b23d3c091898",
        "http_request_id": "7d556dce-36c8-45db-a6cd-b23d3c091899",
        "http_attempt_number": 2,
        "http_method": "POST",
        "outcome": "http_error",
        "latency_ms": 12,
        "http_status": 429,
    }


@pytest.mark.parametrize("optional", [False, True])
def test_http_attempt_event_exact_projection(monkeypatch, optional):
    captured = []
    fields = _http_attempt_fields()
    if not optional:
        fields.pop("client_request_id")
        fields.pop("http_status")
    monkeypatch.setattr(adk, "get_session", lambda surface: ("session", False))
    monkeypatch.setattr(adk, "common_dimensions", lambda *args, **kwargs: {})
    monkeypatch.setattr(adk, "_emit", lambda name, data, **kwargs: captured.append((name, data)))
    adk.emit_http_request(**fields)
    assert captured == [(adk.EVENT_HTTP_REQUEST, fields)]


def test_http_attempt_opt_out_skips_session_and_event_construction(monkeypatch, captured_post):
    monkeypatch.setenv("ESS_ADK_TELEMETRY", "off")

    def unexpected(*args, **kwargs):
        pytest.fail("Opt-out must not construct an HTTP event")

    monkeypatch.setattr(adk, "get_session", unexpected)
    monkeypatch.setattr(adk, "common_dimensions", unexpected)
    adk.emit_http_request(**_http_attempt_fields(), block=True)
    assert captured_post == []


def test_http_attempt_identity_survives_buffer_redelivery(monkeypatch):
    fields = _http_attempt_fields()
    monkeypatch.setattr(_fc, "_post", lambda *args: 503)
    adk.emit_http_request(**fields, block=True)
    with open(adk.BUFFER_PATH, encoding="utf-8") as handle:
        buffered = [json.loads(line) for line in handle]
    attempt, = [event for event in buffered if event["name"] == adk.EVENT_HTTP_REQUEST]
    assert {key: attempt["data"][key] for key in fields} == fields
    redelivered = []
    monkeypatch.setattr(_fc, "_post", lambda ikey, events: redelivered.extend(events) or 200)
    adk._buffer_flush(adk.resolve_ikey()[0])
    assert redelivered == buffered
    assert [event for event in redelivered if event["name"] == adk.EVENT_HTTP_REQUEST] == [attempt]


@pytest.mark.parametrize(
    "value",
    [None, "", 42, [], {}, "customer text", "6f7c8f9c12344abc9def0123456789ab",
     "{6f7c8f9c-1234-4abc-9def-0123456789ab}", "6f7c8f9c-1234-4abc-9def-0123456789ab\n"],
)
def test_optional_bridge_correlation_omits_malformed_ids(value, captured_post):
    envelope = _client_events_envelope()
    envelope["events"][0].update(correlationId=value, requestId=value, serverOperationId=value)
    result = adk.report_client_events(envelope, block=True)
    assert result == {"status": "accepted", "acceptedEventCount": 2}
    rows = [
        event["data"] for _, batch in captured_post for event in batch
        if event["name"] == adk.EVENT_CLIENT
    ]
    assert len(rows) == 2
    for row in rows:
        assert not {"client_root_correlation_id", "client_request_id", "client_server_operation_id"} & row.keys()


@pytest.mark.parametrize("uppercase", [False, True])
def test_bridge_correlation_normalizes_ids_and_scrubs_properties(captured_post, uppercase):
    fields = _http_attempt_fields()
    supplied = {key: value.upper() if uppercase and isinstance(value, str) else value for key, value in fields.items()}
    envelope = _client_events_envelope()
    envelope["events"][0].update(
        operationId=fields["correlation_id"],
        correlationId=supplied["correlation_id"],
        requestId=supplied["client_request_id"],
        serverOperationId=supplied["server_operation_id"],
        properties={"id": fields["client_request_id"]},
    )
    assert adk.CLIENT_EVENTS_SCHEMA_VERSION == 2
    assert adk.report_client_events(envelope, block=True)["status"] == "accepted"
    row = next(
        event["data"] for _, batch in captured_post for event in batch
        if event["name"] == adk.EVENT_CLIENT
    )
    assert row["client_operation_id"] == row["client_root_correlation_id"] == fields["correlation_id"]
    assert row["client_request_id"] == fields["client_request_id"]
    assert row["client_server_operation_id"] == fields["server_operation_id"]
    assert json.loads(row["client_properties"]) == {"id": "<guid>"}


def test_mcp_operation_id_survives_buffer_redelivery(monkeypatch, captured_post):
    operation_id = "7d556dce-36c8-45db-a6cd-b23d3c091898"
    monkeypatch.setattr(_fc, "_post", lambda *args: 503)
    adk.emit_api_call(
        mcp_server="test-server", server_operation_id=operation_id,
        result_kind="exception", outcome="failure", block=True,
    )
    with open(adk.BUFFER_PATH, encoding="utf-8") as handle:
        buffered = [json.loads(line) for line in handle]
    assert [event["name"] for event in buffered] == [
        adk.EVENT_SESSION_START, adk.EVENT_API_CALL,
    ]
    redelivered = []
    monkeypatch.setattr(
        _fc, "_post", lambda ikey, events: redelivered.extend(events) or 200,
    )
    adk._buffer_flush(adk.resolve_ikey()[0])
    assert redelivered == buffered
    assert redelivered[-1]["data"]["server_operation_id"] == operation_id


def test_mcp_async_collector_failure_does_not_block_caller(monkeypatch):
    import threading

    entered, release = threading.Event(), threading.Event()

    def unavailable(*args):
        entered.set()
        assert release.wait(timeout=5)
        raise OSError("collector unavailable")

    monkeypatch.setattr(_fc, "_post", unavailable)
    monkeypatch.setattr(adk, "_SYNC", False)
    monkeypatch.setattr(adk, "_THREADS", [])
    try:
        verdict = adk.emit_api_call(
            mcp_server="test-server", server_operation_id="stable-operation",
            result_kind="success",
        )
        assert verdict["async"] is True
        assert entered.wait(timeout=5)
        assert not release.is_set()
    finally:
        release.set()
        adk.flush(timeout=5)
    with open(adk.BUFFER_PATH, encoding="utf-8") as handle:
        buffered = [json.loads(line) for line in handle]
    assert [event["name"] for event in buffered] == [
        adk.EVENT_SESSION_START, adk.EVENT_API_CALL,
    ]
    assert buffered[-1]["data"]["server_operation_id"] == "stable-operation"


def test_tenant_snapshot_normalizes_without_mutating_global_identity(monkeypatch, tmp_path):
    tenant = "00000000-0000-0000-0000-0000000000ab"
    _fc.cache_tenant_name(tenant, "Contoso", local_dir=str(tmp_path))
    initial = dict(adk._IDENTITY)
    assert adk.get_tenant_identity(
        f"  {tenant.upper()}  ", local_dir=str(tmp_path),
    ) == {"tenant_id": tenant, "tenant_name": "Contoso"}
    assert adk.get_tenant_identity(
        "QuarterlyPayrollReview", local_dir=str(tmp_path),
    ) == {"tenant_id": "", "tenant_name": ""}
    assert adk._IDENTITY == initial


# --- emit_capability.py shim --connector plumbing -------------------------
def test_shim_parses_connector_flag_before_capability(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main([
        "emit_capability.py", "--connector", "servicenow", "connect",
    ])
    assert rc == 0
    data = _last_activity(captured_post)["data"]
    assert data["adk_capability"] == "connect"
    assert data["connector"] == "servicenow"


def test_shim_parses_connector_flag_after_capability(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main([
        "emit_capability.py", "connect", "--connector", "workday",
    ])
    assert rc == 0
    assert _last_activity(captured_post)["data"]["connector"] == "workday"


def test_shim_parses_connector_equals_form(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main([
        "emit_capability.py", "connect", "--connector=workday",
    ])
    assert rc == 0
    assert _last_activity(captured_post)["data"]["connector"] == "workday"


def test_shim_omitted_connector_yields_empty(captured_post, monkeypatch):
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main(["emit_capability.py", "topic_create"])
    assert rc == 0
    assert _last_activity(captured_post)["data"]["connector"] == ""


def test_shim_dangling_connector_flag_still_emits(captured_post, monkeypatch):
    # Malformed CLI (`--connector` with no value at the end) must not fail
    # the skill step; the emit still fires with an empty connector so the
    # capability signal is not lost.
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main(["emit_capability.py", "connect", "--connector"])
    assert rc == 0
    data = _last_activity(captured_post)["data"]
    assert data["adk_capability"] == "connect"
    assert data["connector"] == ""


def test_shim_worker_mode_preserves_connector(captured_post, monkeypatch):
    # Async mode re-execs the shim with `--worker <cap>` (+ optional
    # `--connector <value>`). Exercise the worker branch directly to
    # prove the connector survives the subprocess round-trip.
    import emit_capability
    monkeypatch.setenv("ESS_ADK_ARIA_ENV", "dev")
    rc = emit_capability.main([
        "emit_capability.py", "--worker", "connect", "--connector", "workday",
    ])
    assert rc == 0
    assert _last_activity(captured_post)["data"]["connector"] == "workday"
