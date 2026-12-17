# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Cross-process review/apply and consent safety with synthetic evidence only."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

import manage_topics as entry
from manage_topics_approval import TopicReviewError, TopicReviewStore
from manage_topics_execution import ManageTopicsSession
from tests.scripts.test_manage_topics_runtime import TARGET, SyntheticBackend, operation_evidence


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "solutions" / "ess-maker-skills" / "scripts"
REQUEST = {
    "contractVersion": 1,
    "target": {
        "tenantId": TARGET.tenant_id, "environmentId": TARGET.environment_id,
        "agentId": TARGET.agent_id,
    },
    "action": "disable", "setKeys": ["alpha"], "entry": "direct",
}

# Each invocation imports the actual entry/controller in a new interpreter.
HARNESS = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, {scripts!r})
sys.path.insert(0, {root!r})
import manage_topics as entry
import manage_topics_native
from agentbuilder import derive_environment_host
from tests.scripts.test_manage_topics_runtime import TARGET, dev_native_backend

scenario = {scenario!r}
root = Path({workspace!r})
entry._workspace_target = lambda *a, **k: {{
    "ring": "test",
    "host": derive_environment_host(TARGET.environment_id, "test", resolver=lambda *a: None),
    "api_version": "2022-03-01-preview",
}}
entry.authenticate_flightcheck = lambda *a, **k: ("private-token", TARGET.tenant_id, "synthetic-maker")
before = {{}} if scenario == "noop" else {{"a": "On", "shared": "On"}}
after = {{}}
if scenario == "enable":
    before = {{}}
    after = {{"a": "On", "shared": "On"}}
backend = dev_native_backend(before=before, after=after)
if scenario == "drift":
    packets = list(backend.components.read_components.side_effect)
    for packet in packets[:2]:
        packet["changeToken"] = "changed"
    backend.components.read_components.side_effect = packets
if scenario == "account":
    entry.authenticate_flightcheck = lambda *a, **k: ("private-token", TARGET.tenant_id, "other-account")
    backend.account_id = "other-account"
    backend.components.signed_in_username = "other-account"
def submitted(*args):
    with (root / "submissions.txt").open("a") as f:
        f.write("submitted\n")
    if scenario == "failure":
        raise TimeoutError("Synthetic uncertain submission")
backend.components.submit_state_payload.side_effect = submitted
manage_topics_native.NativeActionBackend = lambda *a: backend
raise SystemExit(entry.main(sys.argv[1:]))
'''


def cli(workspace, args, *, request=None, scenario="normal"):
    harness = HARNESS.format(
        scripts=str(SCRIPTS), root=str(ROOT), workspace=str(workspace), scenario=scenario,
    )
    process = subprocess.run(
        [sys.executable, "-c", harness, "--workspace-root", str(workspace), *args],
        input=json.dumps(request) if request is not None else "",
        text=True, capture_output=True, timeout=30,
    )
    assert "private-token" not in process.stdout + process.stderr
    assert "unchanged-a" not in process.stdout + process.stderr
    lines = process.stdout.splitlines()
    assert lines and lines[-1].startswith(entry.RESULT_MARKER), process.stdout + process.stderr
    return process, json.loads(lines[-1].removeprefix(entry.RESULT_MARKER))


@pytest.mark.parametrize(("decision", "status", "writes"), [
    ("approve", "completed", 1), ("deny", "denied", 0), ("cancel", "cancelled", 0),
])
def test_fresh_process_applies_only_the_explicit_chat_decision(tmp_path, decision, status, writes):
    process, review = cli(tmp_path, ["--review"], request=REQUEST)
    assert process.returncode == 0
    assert review["status"] == "review_ready"
    assert review["writeStatus"] == "not_attempted"
    assert "## Review topic changes" in review["userMessage"]
    assert "baseline" not in review["review"]
    assert review["approvalQuestion"] == review["review"]["approvalQuestion"]
    assert not (tmp_path / "submissions.txt").exists()
    process, result = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", decision],
    )
    assert process.returncode == 0
    assert result["status"] == status
    submissions = tmp_path / "submissions.txt"
    assert (len(submissions.read_text().splitlines()) if submissions.exists() else 0) == writes
    if writes:
        assert result["writeStatus"] == "submitted"
        assert result["completed"] is True
        assert len(submissions.read_text().splitlines()) == 1
    process, replay = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve"],
    )
    assert process.returncode == 1
    assert replay["reason"] == "review_unavailable"
    assert replay["writeStatus"] == "not_attempted"
    assert (len(submissions.read_text().splitlines()) if submissions.exists() else 0) == writes


@pytest.mark.parametrize("scenario", ["drift", "account"])
def test_changed_evidence_or_account_invalidates_cross_process_approval(tmp_path, scenario):
    _, review = cli(tmp_path, ["--review"], request=REQUEST)
    _, result = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve"], scenario=scenario,
    )
    assert result["status"] == "review_required"
    assert result["blockers"] == ["evidence_changed"]
    assert not (tmp_path / "submissions.txt").exists()


@pytest.mark.parametrize("chat_output", [False, True])
def test_noop_finishes_without_pending_review_approval_or_baseline(tmp_path, chat_output):
    args = ["--review"] + (["--chat-output"] if chat_output else [])
    process, result = cli(tmp_path, args, request=REQUEST, scenario="noop")
    assert process.returncode == 0
    assert result["status"] == "already_correct"
    assert result["completed"]
    assert result["writeStatus"] == "not_attempted"
    assert "reviewId" not in result
    assert "approvalQuestion" not in result
    assert "No change needed." in result["userMessage"]
    assert "| **#** | **Integration** | **Topic** | **Result** |" in result["userMessage"]
    assert not (tmp_path / ".local" / "manage-topics").exists()
    assert not (tmp_path / "submissions.txt").exists()


@pytest.mark.parametrize("decision,status,writes", [
    ("approve", "completed", 1), ("deny", "denied", 0), ("cancel", "cancelled", 0),
])
def test_chat_output_omits_raw_diagnostics_but_preserves_cross_process_consent(
    tmp_path, decision, status, writes,
):
    process, review = cli(tmp_path, ["--review", "--chat-output"], request=REQUEST)
    assert process.returncode == 0
    assert len(process.stdout.splitlines()) == 1 and not process.stderr
    assert review["status"] == "review_ready" and review["expiresInSeconds"] == 300
    assert "## Review topic changes" in review["userMessage"]
    assert not {"review", "plan", "warnings", "topics", "callerContext"} & review.keys()
    assert review["approvalQuestion"] == {
        "header": "Disable the 2 topics shown above?",
        "question": "Disable the 2 topics shown above?",
        "multiSelect": False,
        "options": [
            {
                "label": "Disable 2 topics for Synthetic alpha.",
                "description": "Apply only the changes shown above.",
            },
            {"label": "Not now", "description": "Leave topics unchanged."},
        ],
        "allowFreeformInput": True,
    }
    process, result = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", decision, "--chat-output"],
    )
    assert process.returncode == 0 and result["status"] == status
    assert len(process.stdout.splitlines()) == 1 and not process.stderr
    assert "userMessage" in result and "topics" not in result
    submissions = tmp_path / "submissions.txt"
    assert (len(submissions.read_text().splitlines()) if submissions.exists() else 0) == writes
    _, replay = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve", "--chat-output"],
    )
    assert replay["status"] == "review_required" and replay["writeStatus"] == "not_attempted"
    assert "already been used" in replay["userMessage"]
    assert (len(submissions.read_text().splitlines()) if submissions.exists() else 0) == writes


def test_chat_output_keeps_uncertain_submission_truthful_without_replaying(tmp_path):
    _, review = cli(tmp_path, ["--review", "--chat-output"], request=REQUEST)
    process, result = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve", "--chat-output"],
        scenario="failure",
    )
    assert process.returncode == 1
    assert result["status"] == "unverified" and not result["completed"]
    assert result["writeStatus"] == "submitted"
    assert "Observed states do not confirm" in result["userMessage"]
    assert "No topics were changed." not in result["userMessage"]
    assert (tmp_path / "submissions.txt").read_text().splitlines() == ["submitted"]


@pytest.mark.parametrize(("action", "scenario", "state"), [
    ("disable", "normal", "On"), ("enable", "enable", "Off"),
])
def test_enable_disable_review_uses_live_states_without_baseline_or_history_question(
    tmp_path, action, scenario, state,
):
    request = {**REQUEST, "action": action}
    process, result = cli(tmp_path, ["--review"], request=request, scenario=scenario)

    assert process.returncode == 0
    assert result["status"] == "review_ready"
    assert result["writeStatus"] == "not_attempted"
    assert not result["completed"]
    assert result["reviewId"]
    assert {item["state"] for item in result["plan"]["currentStates"]} == {state}
    assert "baseline" not in result
    assert "baseline" not in result["review"]
    assert "original" not in result["userMessage"].lower()
    assert "history" not in result["userMessage"].lower()
    assert "Unknown" not in result["userMessage"]
    assert list((tmp_path / ".local" / "manage-topics").iterdir()) == [
        tmp_path / ".local" / "manage-topics" / "reviews.sqlite3",
    ]
    assert not (tmp_path / "submissions.txt").exists()


def test_repeated_changes_and_another_workspace_need_no_original_records(tmp_path):
    workspaces = [tmp_path / "first", tmp_path / "other"]
    for workspace in workspaces:
        workspace.mkdir()
    for workspace, action, scenario in (
        (workspaces[0], "disable", "normal"),
        (workspaces[0], "enable", "enable"),
        (workspaces[1], "disable", "normal"),
    ):
        _, review = cli(
            workspace, ["--review"], request={**REQUEST, "action": action}, scenario=scenario,
        )
        assert review["status"] == "review_ready"
        assert "baseline" not in review["review"]
        _, result = cli(
            workspace, ["--apply-review", review["reviewId"], "--decision", "approve"],
            scenario=scenario,
        )
        assert result["completed"]
    assert len((workspaces[0] / "submissions.txt").read_text().splitlines()) == 2
    assert len((workspaces[1] / "submissions.txt").read_text().splitlines()) == 1


def test_restore_is_rejected_without_review_or_write(tmp_path):
    request = {**REQUEST, "action": "restore", "setKeys": []}
    process, result = cli(tmp_path, ["--review"], request=request)
    assert process.returncode == 1
    assert result["reason"] == "invalid_request"
    assert result["status"] == "blocked"
    assert "reviewId" not in result
    assert "Restore is not supported." in result["userMessage"]
    assert not (tmp_path / ".local" / "manage-topics").exists()


@pytest.mark.parametrize("action,scenario", [("disable", "normal"), ("enable", "enable")])
@pytest.mark.parametrize("directory_name", ["topic-actions", "manage-topics"])
def test_legacy_baseline_files_do_not_block_or_change_during_operations(
    tmp_path, action, scenario, directory_name,
):
    directory = tmp_path / ".local" / directory_name
    directory.mkdir(parents=True)
    legacy = directory / f"{TARGET.tenant_id}_{TARGET.environment_id}_{TARGET.agent_id}.sqlite3"
    legacy.write_bytes(b"corrupt legacy original-state record")
    original = legacy.read_bytes()
    request = {**REQUEST, "action": action}
    _, review = cli(tmp_path, ["--review"], request=request, scenario=scenario)
    assert review["status"] == "review_ready"
    _, result = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve"], scenario=scenario,
    )
    assert result["completed"]
    assert legacy.read_bytes() == original
    assert (tmp_path / "submissions.txt").read_text().splitlines() == ["submitted"]


@pytest.mark.parametrize("new_store_exists", [False, True])
def test_pre_rename_reviews_require_fresh_consent_without_modifying_legacy_store(
    tmp_path, monkeypatch, new_store_exists,
):
    legacy = TopicReviewStore(tmp_path)
    legacy.path = tmp_path / ".local" / "topic-actions" / "reviews.sqlite3"
    review = legacy.create(REQUEST, "a" * 64)
    original = legacy.path.read_bytes()
    current = TopicReviewStore(tmp_path)
    if new_store_exists:
        current.create(REQUEST, "b" * 64)
    monkeypatch.setattr(
        entry, "run_manage_topics",
        lambda *a, **k: pytest.fail("A pre-rename review cannot authorize execution."),
    )

    result = entry.apply_topic_review(review["reviewId"], "approve", workspace_root=tmp_path)

    assert result["status"] == "review_required"
    assert result["reason"] == (
        "review_unavailable" if new_store_exists else "review_storage_unavailable"
    )
    assert result["writeStatus"] == "not_attempted"
    assert not result["completed"]
    assert legacy.path.read_bytes() == original
    assert current.path.exists() == new_store_exists


def test_uncertain_write_consumes_review_and_cannot_replay(tmp_path):
    _, review = cli(tmp_path, ["--review"], request=REQUEST)
    _, result = cli(
        tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve"], scenario="failure",
    )
    assert result["writeStatus"] == "submitted"
    assert not result["completed"]
    _, replay = cli(tmp_path, ["--apply-review", review["reviewId"], "--decision", "approve"])
    assert replay["reason"] == "review_unavailable"
    assert (tmp_path / "submissions.txt").read_text().splitlines() == ["submitted"]


def test_expired_review_cannot_authenticate_or_execute(tmp_path, monkeypatch):
    store = TopicReviewStore(tmp_path, clock=lambda: 0, monotonic=lambda: 0)
    review = store.create(REQUEST, "a" * 64)
    monkeypatch.setattr(entry, "run_manage_topics", lambda *a, **k: pytest.fail("No execution allowed"))
    result = entry.apply_topic_review(review["reviewId"], "approve", workspace_root=tmp_path)
    assert result["status"] == "review_required"
    assert result["reason"] == "approval_expired"
    assert result["writeStatus"] == "not_attempted"


def test_review_preparation_has_no_write_scope_and_no_baseline_mutation(tmp_path, monkeypatch):
    from agentbuilder import DEFAULT_API_VERSION, derive_environment_host

    calls = []
    backend = SyntheticBackend([operation_evidence({"a": "On", "shared": "On"})])
    monkeypatch.setattr(entry, "_workspace_target", lambda *a, **k: {
        "ring": "test", "api_version": DEFAULT_API_VERSION,
        "host": derive_environment_host(TARGET.environment_id, "test", resolver=lambda *a: None),
    })
    def authenticate(*args, **kwargs):
        calls.append(kwargs)
        return "private-token", TARGET.tenant_id, "synthetic-account"
    monkeypatch.setattr(entry, "authenticate_flightcheck", authenticate)
    def adapter(*args):
        assert args[-1].read_only
        return backend
    monkeypatch.setattr("manage_topics_native.NativeActionBackend", adapter)
    review = entry.review_manage_topics(REQUEST, workspace_root=tmp_path)
    assert review["status"] == "review_ready"
    assert calls[0]["allow_write"] is False
    assert not backend.submissions
    assert len(list((tmp_path / ".local" / "manage-topics").glob("*.sqlite3"))) == 1
    assert (tmp_path / ".local" / "manage-topics" / "reviews.sqlite3").exists()


@pytest.mark.parametrize("decision", [
    "yes", "", None, "Not now", "Disable 2 topics for Synthetic alpha.",
])
def test_ambiguous_decision_consumes_review_without_auth_or_write(tmp_path, decision, monkeypatch):
    store = TopicReviewStore(tmp_path)
    review = store.create(REQUEST, "a" * 64)
    monkeypatch.setattr(entry, "run_manage_topics", lambda *a, **k: pytest.fail("No execution allowed"))
    result = entry.apply_topic_review(review["reviewId"], decision, workspace_root=tmp_path)
    assert result["reason"] == "explicit_approval_required"
    assert result["writeStatus"] == "not_attempted"
    with pytest.raises(TopicReviewError, match="fresh"):
        store.consume(review["reviewId"])


@pytest.mark.parametrize(("wall", "mono"), [(1300, 40), (1000, 340), (999, 40), (1000, 39)])
def test_expiry_and_clock_rollback_fail_closed_and_consume_review(tmp_path, wall, mono):
    clocks = [1000, 40]
    store = TopicReviewStore(tmp_path, clock=lambda: clocks[0], monotonic=lambda: clocks[1])
    review = store.create(REQUEST, "a" * 64)
    clocks[:] = wall, mono
    with pytest.raises(TopicReviewError) as error:
        store.consume(review["reviewId"])
    assert error.value.reason == "approval_expired"
    with pytest.raises(TopicReviewError) as error:
        store.consume(review["reviewId"])
    assert error.value.reason == "review_unavailable"


def test_pending_store_never_persists_context_components_or_approval(tmp_path):
    store = TopicReviewStore(tmp_path)
    request = {**REQUEST, "entry": "caller", "callerContext": {"private": "do-not-persist"}}
    review = store.create(request, "a" * 64)
    with sqlite3.connect(store.path) as connection:
        payload = connection.execute("SELECT payload FROM pending_reviews").fetchone()[0]
    assert "callerContext" not in payload and "do-not-persist" not in payload
    assert "approve" not in payload and "dialog" not in payload and "token" not in payload
    assert store.consume(review["reviewId"])["request"]["entry"] == "direct"


@pytest.mark.parametrize("storage_locked", [False, True])
def test_only_one_concurrent_process_can_consume_a_review(tmp_path, storage_locked):
    store = TopicReviewStore(tmp_path)
    review = store.create(REQUEST, "a" * 64)
    command = f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(SCRIPTS)!r})
from manage_topics_approval import TopicReviewError, TopicReviewStore
try:
    TopicReviewStore(Path({str(tmp_path)!r})).consume({review['reviewId']!r})
except TopicReviewError as error:
    print(error.reason)
    raise SystemExit(1)
"""
    def consume(_):
        return subprocess.run(
            [sys.executable, "-c", command], capture_output=True, text=True, timeout=20,
        )
    lock = sqlite3.connect(store.path) if storage_locked else None
    try:
        if lock is not None:
            lock.execute("BEGIN IMMEDIATE")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(consume, range(2)))
    finally:
        if lock is not None:
            lock.close()

    successes = sum(result.returncode == 0 for result in results)
    assert successes <= 1, results
    for result in results:
        assert (result.returncode, result.stdout.strip()) in (
            (0, ""), (1, "review_unavailable"), (1, "review_storage_unavailable"),
        ), results
    if storage_locked or not successes:
        assert all(
            result.returncode == 1 and result.stdout.strip() == "review_storage_unavailable"
            for result in results
        ), results
        # Nonblocking storage can deny both contenders without consuming the review.
        assert store.consume(review["reviewId"])["request"]["action"] == REQUEST["action"]
    with pytest.raises(TopicReviewError) as error:
        store.consume(review["reviewId"])
    assert error.value.reason == "review_unavailable"


def test_corrupt_pending_review_is_consumed_without_execution(tmp_path):
    store = TopicReviewStore(tmp_path)
    review = store.create(REQUEST, "a" * 64)
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE pending_reviews SET payload='{}'")
    result = entry.apply_topic_review(review["reviewId"], "approve", workspace_root=tmp_path)
    assert result["reason"] == "review_invalid"
    assert result["writeStatus"] == "not_attempted"
    with pytest.raises(TopicReviewError):
        store.consume(review["reviewId"])


def test_review_created_before_restore_removal_requires_a_new_review(tmp_path, monkeypatch):
    from manage_topics_planning import _digest

    store = TopicReviewStore(tmp_path)
    review = store.create(REQUEST, "a" * 64)
    with sqlite3.connect(store.path) as connection:
        payload = json.loads(connection.execute("SELECT payload FROM pending_reviews").fetchone()[0])
        payload["version"] = 1
        payload["request"]["initializeBaseline"] = True
        connection.execute(
            "UPDATE pending_reviews SET payload=?, checksum=?",
            (json.dumps(payload), _digest(payload)),
        )
    monkeypatch.setattr(entry, "run_manage_topics", lambda *a, **k: pytest.fail("Old review cannot execute"))
    result = entry.apply_topic_review(review["reviewId"], "approve", workspace_root=tmp_path)
    assert result["status"] == "review_required"
    assert result["reason"] == "review_invalid"
    assert result["writeStatus"] == "not_attempted"
    with pytest.raises(TopicReviewError):
        store.consume(review["reviewId"])


def test_restore_is_rejected_by_controller_and_catalog_planner():
    from manage_topics_catalog import plan_catalog_actions
    from manage_topics_discovery import DiscoveryError

    backend = SyntheticBackend([operation_evidence()])
    with pytest.raises(ValueError, match="Unsupported action"):
        ManageTopicsSession(backend, "restore")
    assert backend.reads == 0
    assert not backend.submissions
    with pytest.raises(DiscoveryError) as error:
        plan_catalog_actions(operation_evidence().snapshot, "restore")
    assert error.value.reason == "invalid_plan"


@pytest.mark.parametrize("change", ["account", "body", "state", "membership"])
def test_pending_binding_covers_complete_evidence_not_only_visible_plan(change):
    before = operation_evidence({"a": "On", "shared": "On"})
    review = ManageTopicsSession(SyntheticBackend([before]), "disable").run(None, review_only=True)
    fresh = deepcopy(before)
    if change == "account":
        fresh = replace(fresh, account_id="another-account")
    elif change == "body":
        fresh.body["botComponentChanges"][-1]["component"]["dialog"]["private"] = "edit"
    elif change == "state":
        fresh = operation_evidence({"a": "Off", "shared": "On"})
    else:
        fresh = operation_evidence({"a": "On", "shared": "On"}, selected=("alpha", "beta"))
    backend = SyntheticBackend([fresh])
    result = ManageTopicsSession(backend, "disable").run(
        lambda _: pytest.fail("Changed review cannot approve"), approved_binding=review["_reviewBinding"],
    )
    assert result["status"] == "review_required"
    assert result["blockers"] == ["evidence_changed"]
    assert not backend.submissions


def test_original_deadline_is_not_reset_during_authentication_or_discovery():
    before = operation_evidence({"a": "On", "shared": "On"})
    review = ManageTopicsSession(SyntheticBackend([before]), "disable").run(None, review_only=True)
    backend = SyntheticBackend([before])
    result = ManageTopicsSession(backend, "disable", clock=lambda: 301).run(
        lambda _: "approve", approved_binding=review["_reviewBinding"], approval_deadline=300,
    )
    assert result["blockers"] == ["approval_expired"]
    assert not backend.submissions


def test_changed_rendered_review_invalidates_consent_without_weakening_binding(monkeypatch):
    import manage_topics_execution

    before = operation_evidence({"a": "On", "shared": "On"})
    review = ManageTopicsSession(SyntheticBackend([before]), "disable").run(None, review_only=True)
    original_renderer = manage_topics_execution.review_text
    monkeypatch.setattr(
        manage_topics_execution, "review_text",
        lambda value: original_renderer(value) + "\nChanged presentation",
    )
    backend = SyntheticBackend([before])
    result = ManageTopicsSession(backend, "disable").run(
        lambda _: pytest.fail("Consent to older presentation must not authorize this review."),
        approved_binding=review["_reviewBinding"],
    )
    assert result["status"] == "review_required"
    assert result["blockers"] == ["evidence_changed"]
    assert not backend.submissions


@pytest.mark.parametrize("field", ["header", "option"])
def test_changed_approval_card_invalidates_consent_without_weakening_binding(monkeypatch, field):
    import manage_topics_execution

    before = operation_evidence({"a": "On", "shared": "On"})
    review = ManageTopicsSession(SyntheticBackend([before]), "disable").run(None, review_only=True)
    original_question = manage_topics_execution.approval_question

    def changed_question(value):
        question = original_question(value)
        if field == "header":
            question["header"] += " Changed wording"
        else:
            question["options"][0]["label"] += " Changed wording"
        return question

    monkeypatch.setattr(manage_topics_execution, "approval_question", changed_question)
    backend = SyntheticBackend([before])
    result = ManageTopicsSession(backend, "disable").run(
        lambda _: pytest.fail("Consent to an older card must not authorize this review."),
        approved_binding=review["_reviewBinding"],
    )
    assert result["status"] == "review_required"
    assert result["blockers"] == ["evidence_changed"]
    assert not backend.submissions
