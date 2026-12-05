# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Local session, single-use confirmation and attempt state for starter package upgrades."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from starter_package_upgrades.review_store import REVIEW_TTL_SECONDS, UpgradeStateError, UpgradeStateStore

TARGET = {"environment": {"id": "Env-1"}, "agent": {"id": "Agent-1"}}
BODY = {"targetTitleVersion": "rev-2", "changeToken": "token", "selection": {"cleanMerge": {"mode": "All"}}}


class Clock:
    def __init__(self) -> None:
        self.wall = 1_000_000.0
        self.mono = 50.0

    def advance(self, seconds: float, *, monotonic: float | None = None) -> None:
        self.wall += seconds
        self.mono += seconds if monotonic is None else monotonic


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store(tmp_path: Path, clock: Clock) -> UpgradeStateStore:
    return UpgradeStateStore(tmp_path, clock=lambda: clock.wall, monotonic=lambda: clock.mono)


def review(store: UpgradeStateStore, session_id: str = "s" * 32) -> str:
    return store.create_review(
        session_id=session_id, target=TARGET, body=BODY, expected={"items": {}}, summary={"conflicts": 0}
    )["reviewId"]


def error_code(call: Any, *args: Any) -> str:
    with pytest.raises(UpgradeStateError) as raised:
        call(*args)
    return raised.value.code


def edit_review_row(store: UpgradeStateStore, change: Any) -> None:
    with sqlite3.connect(store.path) as connection:
        (payload,) = connection.execute("SELECT payload FROM reviews").fetchone()
        connection.execute("UPDATE reviews SET payload=?", (json.dumps(change(json.loads(payload))),))
    connection.close()


def test_confirmation_is_single_use(store: UpgradeStateStore) -> None:
    review_id = review(store)

    assert store.consume_review(review_id)["body"] == BODY
    assert error_code(store.consume_review, review_id) == "review_unavailable"


def test_a_new_review_replaces_the_previous_confirmation_for_the_session(store: UpgradeStateStore) -> None:
    first = review(store)
    second = review(store)

    assert error_code(store.consume_review, first) == "review_unavailable"
    assert store.consume_review(second)["sessionId"] == "s" * 32


@pytest.mark.parametrize("review_id", ["", "not-a-review", "A" * 32, None])
def test_malformed_confirmation_ids_are_unavailable(store: UpgradeStateStore, review_id: Any) -> None:
    assert error_code(store.consume_review, review_id) == "review_unavailable"


@pytest.mark.parametrize(
    ("wall", "monotonic"),
    [(REVIEW_TTL_SECONDS, 0), (0, REVIEW_TTL_SECONDS), (-1, 0), (0, -1)],
    ids=["wall-clock-elapsed", "monotonic-elapsed", "wall-clock-rewound", "monotonic-rewound"],
)
def test_confirmation_expires_on_either_clock(
    store: UpgradeStateStore, clock: Clock, wall: float, monotonic: float
) -> None:
    review_id = review(store)
    clock.advance(wall, monotonic=monotonic)

    assert error_code(store.consume_review, review_id) == "review_expired"


def test_edited_confirmation_is_invalid_and_still_consumed(store: UpgradeStateStore) -> None:
    review_id = review(store)
    edit_review_row(store, lambda payload: {**payload, "body": {**BODY, "changeToken": "other"}})

    assert error_code(store.consume_review, review_id) == "review_invalid"
    assert error_code(store.consume_review, review_id) == "review_unavailable"


def test_confirmation_copied_from_another_workspace_is_invalid(tmp_path: Path, clock: Clock) -> None:
    source = UpgradeStateStore(tmp_path / "a", clock=lambda: clock.wall, monotonic=lambda: clock.mono)
    review_id = review(source)
    copy = UpgradeStateStore(tmp_path / "b", clock=lambda: clock.wall, monotonic=lambda: clock.mono)
    copy.path.parent.mkdir(parents=True)
    shutil.copyfile(source.path, copy.path)

    assert error_code(copy.consume_review, review_id) == "review_invalid"


def test_sessions_round_trip_and_expire(store: UpgradeStateStore, clock: Clock) -> None:
    session_id = store.save_session({"preview": {"updateAvailable": True}})

    assert store.load_session(session_id)["preview"] == {"updateAvailable": True}
    clock.advance(24 * 60 * 60)
    assert error_code(store.load_session, session_id) == "session_unavailable"


def test_edited_or_discarded_sessions_are_unavailable(store: UpgradeStateStore) -> None:
    edited = store.save_session({"preview": {}})
    with sqlite3.connect(store.path) as connection:
        connection.execute("UPDATE sessions SET payload=replace(payload, 'preview', 'preview2')")
    connection.close()
    discarded = store.save_session({"preview": {}})
    store.discard_session(discarded)

    assert error_code(store.load_session, edited) == "session_unavailable"
    assert error_code(store.load_session, discarded) == "session_unavailable"
    assert error_code(store.load_session, "../state") == "session_unavailable"


def test_only_one_unsettled_attempt_per_agent(store: UpgradeStateStore) -> None:
    attempt = store.begin_attempt(TARGET, {"reviewId": "r"})
    same_agent = {"environment": {"id": "env-1"}, "agent": {"id": "AGENT-1"}}

    assert error_code(store.begin_attempt, same_agent, {"reviewId": "r2"}) == "attempt_pending"
    assert store.begin_attempt({"environment": {"id": "env-1"}, "agent": {"id": "agent-2"}}, {})
    assert store.pending_attempt(same_agent)["attemptId"] == attempt["attemptId"]


def test_outcome_and_clearing_apply_only_to_the_matching_attempt(store: UpgradeStateStore) -> None:
    attempt = store.begin_attempt(TARGET, {"reviewId": "r"})

    store.record_outcome(TARGET, "other", {"status": "acknowledged"})
    store.clear_attempt(TARGET, "other")
    assert store.pending_attempt(TARGET)["outcome"] is None

    store.record_outcome(TARGET, attempt["attemptId"], {"status": "uncertain"})
    assert store.pending_attempt(TARGET)["outcome"] == {"status": "uncertain"}
    store.clear_attempt(TARGET, attempt["attemptId"])
    assert store.pending_attempt(TARGET) is None


def test_unwritable_state_folder_is_reported(tmp_path: Path) -> None:
    (tmp_path / ".local").write_text("not a folder", encoding="utf-8")

    assert error_code(UpgradeStateStore(tmp_path).save_session, {}) == "storage_unavailable"
