# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Open, review, apply and settle starter package upgrades against a fake service."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from starter_package_upgrades.api import ApplyOutcome
from starter_package_upgrades.errors import UpgradeError
from starter_package_upgrades.service import UpgradeService
from tests.scripts.starter_package_upgrade_samples import (
    CONNECTION_ID,
    CONNECTION_TEMPLATE,
    INSTRUCTIONS_ID,
    TOPIC_ID,
    VARIABLE_ID,
    VARIABLE_LIVE,
    fake_converters,
    live_components,
    preview_payload,
)

AGENT_ID = "8d2c7a41-3f0e-4b8a-9c55-0f6f3e2b9a10"
REFRESH_STEP = "Refresh the explicitly linked test workspace."
TARGET = {
    "environment": {"id": "env-1", "tenantId": "tenant-1", "ring": "prod", "powerPlatformApiEndpoint": "api.example"},
    "agent": {"id": AGENT_ID, "schemaName": "ess_agent", "realm": "dev"},
}
MERGED_URL = "https://hr.example.com/merged-help"
ACKNOWLEDGED = ApplyOutcome("acknowledged", 200, body={"sourcePackage": {"title": {"currentVersion": "rev-2"}}})


class FakeClient:
    def __init__(self, backend: "FakeBackend") -> None:
        self.backend = backend

    def fetch_components(self, agent_id: str) -> dict[str, Any]:
        assert agent_id == AGENT_ID
        if self.backend.readback_error is not None:
            raise self.backend.readback_error
        return copy.deepcopy(self.backend.components)


class FakeBackend:
    """A synthetic agent: connect, preview and apply_once with scripted results."""

    def __init__(self) -> None:
        self.target = copy.deepcopy(TARGET)
        self.components = live_components()
        self.preview_payload = preview_payload()
        self.outcome = ACKNOWLEDGED
        self.after_apply: Callable[[], None] | None = None
        self.connect_error: Exception | None = None
        self.preview_error: Exception | None = None
        self.readback_error: Exception | None = None
        self.applied: list[dict[str, Any]] = []

    def connect(self, _root: Path, _account: str | None) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        if self.connect_error is not None:
            raise self.connect_error
        return FakeClient(self), copy.deepcopy(self.target), copy.deepcopy(self.components)

    def preview(self, _client: Any, agent_id: str) -> dict[str, Any]:
        assert agent_id == AGENT_ID
        if self.preview_error is not None:
            raise self.preview_error
        return copy.deepcopy(self.preview_payload)

    def apply_once(self, _client: Any, agent_id: str, body: dict[str, Any]) -> ApplyOutcome:
        assert agent_id == AGENT_ID
        self.applied.append(copy.deepcopy(body))
        if self.after_apply is not None:
            self.after_apply()
        return self.outcome

    def upgrade(self, **rows: Any) -> None:
        """Make the agent look upgraded to rev-2 with the given rows."""
        self.preview_payload = preview_payload(update=False, current="rev-2", conflicts=[])
        self.components = live_components(**rows)


class Workspace:
    def __init__(self) -> None:
        self.pending: dict[str, list[str]] | Exception = {}
        self.folder_error: Exception | None = None

    def agent_folder(self, root: Path) -> Path:
        if self.folder_error is not None:
            raise self.folder_error
        folder = root / "workspace" / "agents" / "ess"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def pending_changes(self, _folder: Path) -> dict[str, list[str]]:
        if isinstance(self.pending, Exception):
            raise self.pending
        return self.pending


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


@pytest.fixture
def workspace() -> Workspace:
    return Workspace()


@pytest.fixture
def service(tmp_path: Path, backend: FakeBackend, workspace: Workspace) -> UpgradeService:
    return UpgradeService(
        tmp_path,
        connect=backend.connect,
        converters_factory=fake_converters,
        api=backend,
        agent_folder=workspace.agent_folder,
        pending_changes=workspace.pending_changes,
        refresh_step=REFRESH_STEP,
    )


def merged_variable_text(default_value: str = MERGED_URL) -> str:
    value = {key: VARIABLE_LIVE[key] for key in ("displayName", "schemaName", "defaultValue", "type")}
    return yaml.safe_dump({**value, "defaultValue": default_value}, sort_keys=False)


def decisions(variable_text: str | None = None) -> list[dict[str, Any]]:
    return [
        {"selectionId": TOPIC_ID, "resolution": "TakeTemplate"},
        {"selectionId": INSTRUCTIONS_ID, "resolution": "KeepMaker"},
        {"selectionId": CONNECTION_ID, "resolution": "TakeTemplate"},
        {"selectionId": VARIABLE_ID, "resolution": "UseCustom", "mergedText": variable_text or merged_variable_text()},
    ]


def reviewed(service: UpgradeService) -> tuple[str, str]:
    session_id = service.open()["sessionId"]
    return session_id, service.review(session_id, decisions())["reviewId"]


def upgrade_error(call: Callable[..., Any], *args: Any, **kwargs: Any) -> UpgradeError:
    with pytest.raises(UpgradeError) as raised:
        call(*args, **kwargs)
    return raised.value


def test_open_shows_documents_without_host_only_fields(service: UpgradeService, backend: FakeBackend) -> None:
    view = service.open()

    assert view["target"] == {"environmentId": "env-1", "agentId": AGENT_ID, "agentSchemaName": "ess_agent",
                             "tenantId": "tenant-1", "environmentDisplayName": None, "account": None}
    assert view["resolutions"] == ["KeepMaker", "TakeTemplate", "UseCustom"]
    assert [document["selectionId"] for document in view["documents"]] == [
        TOPIC_ID, INSTRUCTIONS_ID, CONNECTION_ID, VARIABLE_ID
    ]
    assert all(not key.startswith("_") for document in view["documents"] for key in document)
    assert backend.applied == []


def test_open_without_an_update_says_so(service: UpgradeService, backend: FakeBackend) -> None:
    backend.preview_payload = preview_payload(update=False, conflicts=[])

    view = service.open()

    assert view["documents"] == []
    assert "latest starter package" in view["message"]


def test_plain_yaml_merges_do_not_need_the_converter(tmp_path: Path, backend: FakeBackend, workspace: Workspace) -> None:
    def unavailable() -> Any:
        raise ImportError("converter missing")

    service = UpgradeService(
        tmp_path, connect=backend.connect, converters_factory=unavailable, api=backend,
        agent_folder=workspace.agent_folder, pending_changes=workspace.pending_changes,
    )

    documents = {document["selectionId"]: document for document in service.open()["documents"]}

    assert documents[INSTRUCTIONS_ID]["reason"] == "converter_unavailable"
    assert documents[TOPIC_ID]["reason"] == "converter_unavailable"
    assert documents[CONNECTION_ID]["customAllowed"] is True
    assert documents[VARIABLE_ID]["customAllowed"] is True


@pytest.mark.parametrize(
    ("pending", "folder_error", "code"),
    [
        ({"modified": ["topics/a.yaml"], "added": ["topics/b.yaml", "topics/a.yaml"]}, None, "local_changes"),
        (FileNotFoundError("no baseline"), None, "workspace_baseline_missing"),
        ({}, ValueError("no active agent"), "workspace_unavailable"),
    ],
)
def test_open_refuses_an_unsafe_local_workspace(
    service: UpgradeService, workspace: Workspace, pending: Any, folder_error: Any, code: str
) -> None:
    workspace.pending = pending
    workspace.folder_error = folder_error

    error = upgrade_error(service.open)

    assert error.code == code
    if code == "local_changes":
        assert error.details == {"files": ["topics/a.yaml", "topics/b.yaml"], "fileCount": 2}


def test_review_stages_a_confirmation_with_the_maker_merge(service: UpgradeService, backend: FakeBackend) -> None:
    session_id = service.open()["sessionId"]

    result = service.review(session_id, decisions())

    assert result["confirmationRequired"] is True
    assert [(item["selectionId"], item["resolution"]) for item in result["summary"]["conflicts"]] == [
        (TOPIC_ID, "TakeTemplate"), (INSTRUCTIONS_ID, "KeepMaker"), (CONNECTION_ID, "TakeTemplate"),
        (VARIABLE_ID, "UseCustom"),
    ]
    assert backend.applied == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda items: "not a list", "invalid_decision"),
        (lambda items: [*items[:3], {**items[3], "resolution": "Merge"}], "invalid_decision"),
        (lambda items: [*items[:3], {"resolution": "KeepMaker"}], "invalid_decision"),
        (lambda items: [{**items[0], "mergedText": "x"}, *items[1:]], "invalid_decision"),
        (lambda items: [*items, items[1]], "duplicate_selection"),
        (lambda items: items[1:], "decisions_incomplete"),
        (lambda items: [*items, {"selectionId": "component:x.y", "resolution": "UseCustom", "mergedText": "a"}],
         "unknown_selection"),
    ],
    ids=["not-list", "bad-resolution", "no-id", "text-without-custom", "repeated", "incomplete", "unknown-custom"],
)
def test_review_rejects_invalid_decisions(service: UpgradeService, change: Callable[..., Any], code: str) -> None:
    session_id = service.open()["sessionId"]

    assert upgrade_error(service.review, session_id, change(decisions())).code == code


def test_review_names_the_item_with_an_invalid_merge(service: UpgradeService) -> None:
    session_id = service.open()["sessionId"]
    text = merged_variable_text().replace("type: String", "type: Number")

    error = upgrade_error(service.review, session_id, decisions(text))

    assert error.code == "invalid_custom"
    assert error.message.startswith("ServiceNow HR help URL: type can't be changed")
    assert error.details == {"selectionId": VARIABLE_ID}


def test_apply_needs_explicit_confirmation_and_keeps_the_review(service: UpgradeService, backend: FakeBackend) -> None:
    _session_id, review_id = reviewed(service)

    assert upgrade_error(service.apply, review_id, confirmed=False).code == "confirmation_required"
    assert upgrade_error(service.apply, review_id, confirmed="yes").code == "confirmation_required"
    assert backend.applied == []
    backend.after_apply = lambda: backend.upgrade(topic=None, connection=CONNECTION_TEMPLATE,
                                                  variable={**VARIABLE_LIVE, "defaultValue": MERGED_URL})
    assert service.apply(review_id, confirmed=True)["status"] == "applied"


def test_applied_upgrade_sends_the_merge_once_and_checks_each_item(
    service: UpgradeService, backend: FakeBackend
) -> None:
    session_id, review_id = reviewed(service)
    backend.after_apply = lambda: backend.upgrade(
        topic=None, connection=CONNECTION_TEMPLATE, variable={**VARIABLE_LIVE, "defaultValue": MERGED_URL}
    )

    result = service.apply(review_id, confirmed=True)

    assert len(backend.applied) == 1
    custom = backend.applied[0]["selection"]["conflicts"]["items"][3]
    assert custom["resolution"] == "UseCustom"
    assert custom["customChangeSet"]["environmentVariableChanges"][0]["environmentVariable"]["defaultValue"] == MERGED_URL
    assert result["status"] == "applied"
    assert result["submission"] == {"status": "acknowledged", "httpStatus": 200}
    assert result["appliedVersions"] == {"title": {"currentVersion": "rev-2"}}
    assert {check["selectionId"]: check["check"] for check in result["itemChecks"]} == {
        TOPIC_ID: "matches", INSTRUCTIONS_ID: "matches", CONNECTION_ID: "matches", VARIABLE_ID: "matches"
    }
    assert result["nextSteps"][0] == REFRESH_STEP
    assert upgrade_error(service.get_session, session_id).code == "session_unavailable"
    assert upgrade_error(service.apply, review_id, confirmed=True).code == "review_unavailable"
    assert service.reconcile()["status"] == "nothing_pending"


def test_item_checks_are_advisory_when_saved_content_differs(service: UpgradeService, backend: FakeBackend) -> None:
    _session_id, review_id = reviewed(service)
    backend.after_apply = lambda: backend.upgrade(topic=None, connection=CONNECTION_TEMPLATE)

    result = service.apply(review_id, confirmed=True)

    assert result["status"] == "applied"
    assert {check["selectionId"]: check["check"] for check in result["itemChecks"]}[VARIABLE_ID] == "differs"


def test_setup_steps_belong_to_the_reviewed_update_not_the_next_one(service: UpgradeService, backend: FakeBackend) -> None:
    action = {"selectionId": CONNECTION_ID, "schemaName": "ess_connection", "message": "Connect the service."}
    backend.preview_payload["actionRequired"]["items"] = [action]
    _, review_id = reviewed(service)
    backend.preview_payload = preview_payload(current="rev-2", target="rev-3")
    backend.preview_payload["actionRequired"]["items"] = [{**action, "message": "Set up the next version."}]

    result = service.apply(review_id, confirmed=True)

    assert result["actionRequired"] == [action]
    assert result["nextSteps"][-1] == action["message"]


@pytest.mark.parametrize(
    ("http_status", "code"),
    [(409, "plan_conflict"), (412, "stale_preview"), (413, "package_limit_exceeded"),
     (405, "upgrade_unavailable"), (404, "agent_unavailable"), (403, "permission_denied"),
     (400, "apply_invalid")],
)
def test_definitive_rejections_report_nothing_applied_and_unlock(
    service: UpgradeService, backend: FakeBackend, http_status: int, code: str
) -> None:
    session_id, review_id = reviewed(service)
    backend.outcome = ApplyOutcome("rejected", http_status)

    error = upgrade_error(service.apply, review_id, confirmed=True)

    assert error.code == code
    assert error.http_status == http_status
    assert "nothing was applied" in error.message.casefold()
    if http_status == 403:
        assert "tenant administrator" in error.message and "maker" in error.message
    assert upgrade_error(service.apply, review_id, confirmed=True).code == "review_unavailable"
    assert len(backend.applied) == 1
    assert service.reconcile()["status"] == "nothing_pending"
    if http_status in (409, 412):
        assert upgrade_error(service.get_session, session_id).code == "session_unavailable"
    else:
        assert service.get_session(session_id)["sessionId"] == session_id


def test_unsent_request_unlocks_and_keeps_the_session(service: UpgradeService, backend: FakeBackend) -> None:
    session_id, review_id = reviewed(service)
    backend.outcome = ApplyOutcome("not_sent", detail="The connection timed out: ConnectTimeout.")

    assert upgrade_error(service.apply, review_id, confirmed=True).code == "not_sent"
    assert service.reconcile()["status"] == "nothing_pending"
    assert service.review(session_id, decisions())["reviewId"]


def test_failed_readback_reports_unconfirmed_and_locks_the_agent(service: UpgradeService, backend: FakeBackend) -> None:
    session_id, review_id = reviewed(service)
    backend.readback_error = RuntimeError("socket closed")

    result = service.apply(review_id, confirmed=True)

    assert result["status"] == "unconfirmed"
    assert result["readbackError"]["code"] == "readback_failed"
    error = upgrade_error(service.open)
    assert error.code == "attempt_pending"
    assert error.details["attempt"]["outcome"] == {"status": "acknowledged", "httpStatus": 200}
    retry = service.review(session_id, decisions())["reviewId"]
    assert upgrade_error(service.apply, retry, confirmed=True).code == "attempt_pending"
    assert len(backend.applied) == 1


def test_acknowledged_but_unchanged_agent_stays_unknown_until_dismissed(
    service: UpgradeService, backend: FakeBackend
) -> None:
    _session_id, review_id = reviewed(service)

    assert service.apply(review_id, confirmed=True)["status"] == "unknown"
    later = service.reconcile()
    assert (later["status"], later["attemptSettled"]) == ("unknown", False)
    assert upgrade_error(service.dismiss_attempt, confirmed=False).code == "confirmation_required"
    assert service.dismiss_attempt(confirmed=True)["status"] == "dismissed"
    assert service.dismiss_attempt(confirmed=True)["status"] == "nothing_pending"
    assert service.open()["sessionId"]


def test_uncertain_submission_is_not_settled_by_the_immediate_readback(
    service: UpgradeService, backend: FakeBackend
) -> None:
    _session_id, review_id = reviewed(service)
    backend.outcome = ApplyOutcome("uncertain", detail="The request didn't complete: ReadTimeout.")

    assert service.apply(review_id, confirmed=True)["status"] == "unknown"
    assert upgrade_error(service.open).code == "attempt_pending"
    later = service.reconcile()
    assert (later["status"], later["attemptSettled"]) == ("not_applied", True)
    assert service.open()["sessionId"]


@pytest.mark.parametrize(("elapsed", "expected"), [(0, ("in_progress", False)), (241, ("not_applied", True))])
def test_a_check_from_another_process_doesnt_settle_an_apply_still_in_flight(
    tmp_path: Path, service: UpgradeService, backend: FakeBackend, workspace: Workspace,
    elapsed: int, expected: tuple[str, bool],
) -> None:
    _session_id, review_id = reviewed(service)
    other = UpgradeService(
        tmp_path, connect=backend.connect, converters_factory=fake_converters, api=backend,
        agent_folder=workspace.agent_folder, pending_changes=workspace.pending_changes, refresh_step=REFRESH_STEP,
    )
    started = other.store.clock()
    other.store.clock = lambda: started + elapsed
    checks: list[dict[str, Any]] = []
    backend.after_apply = lambda: checks.append(other.reconcile())

    service.apply(review_id, confirmed=True)

    assert (checks[0]["status"], checks[0]["attemptSettled"]) == expected
    assert len(backend.applied) == 1


def test_uncertain_submission_that_landed_later_reconciles_as_applied(
    service: UpgradeService, backend: FakeBackend
) -> None:
    _session_id, review_id = reviewed(service)
    backend.outcome = ApplyOutcome("uncertain", http_status=502)

    assert service.apply(review_id, confirmed=True)["status"] == "unknown"
    backend.upgrade(topic=None, connection=CONNECTION_TEMPLATE, variable={**VARIABLE_LIVE, "defaultValue": MERGED_URL})
    assert service.reconcile()["status"] == "applied"
    assert len(backend.applied) == 1


@pytest.mark.parametrize("readback_failed", [False, True])
def test_server_error_requires_readback_not_another_apply(
    service: UpgradeService, backend: FakeBackend, readback_failed: bool
) -> None:
    _session_id, review_id = reviewed(service)
    backend.outcome = ApplyOutcome("uncertain", http_status=500)
    if readback_failed:
        backend.readback_error = HttpFailure(403)

    result = service.apply(review_id, confirmed=True)

    assert result["status"] == ("unconfirmed" if readback_failed else "unknown")
    assert "malformed package" in result["message"] and "Don't apply it again" in result["message"]
    assert upgrade_error(service.open).code == "attempt_pending"
    assert len(backend.applied) == 1


@pytest.mark.parametrize("change", ["schema", "account", "selection_nonce"])
def test_apply_refuses_when_the_selection_changed(service: UpgradeService, backend: FakeBackend, change: str) -> None:
    backend.target.update(account="maker@example.test", connectionId="first")
    _session_id, review_id = reviewed(service)
    if change == "schema":
        backend.target["agent"]["schemaName"] = "ess_other"
    elif change == "account":
        backend.target["account"] = "other@example.test"
    else:
        backend.target["connectionId"] = "switched-away-and-back"

    assert upgrade_error(service.apply, review_id, confirmed=True).code == "target_changed"
    assert backend.applied == []


def test_apply_refuses_local_changes_made_after_review(
    service: UpgradeService, backend: FakeBackend, workspace: Workspace
) -> None:
    _session_id, review_id = reviewed(service)
    workspace.pending = {"modified": ["agent.mcs.yml"]}

    assert upgrade_error(service.apply, review_id, confirmed=True).code == "local_changes"
    assert backend.applied == []


class HttpFailure(Exception):
    def __init__(self, status_code: int | None) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code
        self.request_id = "req-1"


@pytest.mark.parametrize(
    ("error", "code", "retryable"),
    [
        (UpgradeError("setup_required", "Prepare the linked workspace first."), "setup_required", False),
        (HttpFailure(403), "permission_denied", False),
        (HttpFailure(503), "connection_failed", True),
        (HttpFailure(405), "connection_failed", False),
        (HttpFailure(400), "connection_failed", False),
        (OSError("offline"), "connection_failed", True),
    ],
)
def test_connection_failures_map_to_maker_errors(
    service: UpgradeService, backend: FakeBackend, error: Exception, code: str, retryable: bool
) -> None:
    backend.connect_error = error

    raised = upgrade_error(service.open)

    assert (raised.code, raised.retryable) == (code, retryable)
    assert "Nothing was applied" not in raised.message
    if isinstance(error, HttpFailure):
        assert raised.details == {"requestId": "req-1"}


@pytest.mark.parametrize(
    ("status", "code", "retryable", "guidance"),
    [(429, "preview_failed", True, "Try again"), (500, "preview_failed", True, "malformed package"),
     (403, "permission_denied", False, "tenant administrator"), (405, "upgrade_unavailable", False, "disabled")],
)
def test_preview_failures_map_to_maker_errors(
    service: UpgradeService, backend: FakeBackend, status: int, code: str, retryable: bool, guidance: str
) -> None:
    backend.preview_error = HttpFailure(status)

    raised = upgrade_error(service.open)

    assert (raised.code, raised.retryable, raised.http_status) == (code, retryable, status)
    assert guidance in raised.message
    assert backend.applied == []


def test_unreadable_local_state_is_a_maker_error(tmp_path: Path, backend: FakeBackend, workspace: Workspace) -> None:
    (tmp_path / ".local").write_text("not a folder", encoding="utf-8")
    service = UpgradeService(
        tmp_path, connect=backend.connect, converters_factory=fake_converters, api=backend,
        agent_folder=lambda root: root / "missing", pending_changes=workspace.pending_changes,
    )

    assert upgrade_error(service.open).code == "storage_unavailable"

class RemoteConnection:
    """A remote MCP connection as the service sees it: its own key and connection manager."""

    def __init__(self, key: str, backend: FakeBackend) -> None:
        self.key = key
        self._backend = backend

    def manager(self) -> "RemoteConnection":
        return self

    def connect(self, *, account: str | None = None) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        return self._backend.connect(Path("."), account)


def test_remote_connections_keep_their_reviews_but_share_the_apply_lock(
    service: UpgradeService, backend: FakeBackend,
) -> None:
    first = service.for_connection(RemoteConnection("conn-a", backend))
    second = service.for_connection(RemoteConnection("conn-b", backend))
    session_id, review_id = reviewed(first)

    assert upgrade_error(second.get_session, session_id).code == "session_unavailable"
    assert upgrade_error(service.get_session, session_id).code == "session_unavailable"
    assert upgrade_error(second.apply, review_id, confirmed=True).code == "review_unavailable"

    backend.outcome = ApplyOutcome("uncertain", detail="The request didn't complete: ReadTimeout.")
    assert first.apply(review_id, confirmed=True)["status"] == "unknown"
    assert upgrade_error(second.open).code == "attempt_pending"
    assert len(backend.applied) == 1
    assert first._converters_or_unavailable() is second._converters_or_unavailable()
    assert service._converters is first._converters_or_unavailable()
