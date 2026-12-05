# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Local state for starter package upgrade reviews.

Three kinds of rows live in one SQLite file under the workspace's .local folder:

- sessions: the preview, live rows and editor documents for one upgrade review;
- reviews: a short-lived, single-use apply request the maker confirmed;
- attempts: a marker written before any apply submission, so an uncertain
  outcome blocks another submission until a readback settles it.

No access token, approval or credential is ever stored.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Callable, Iterator
import uuid


REVIEW_TTL_SECONDS = 300
SESSION_TTL_SECONDS = 24 * 60 * 60
_REVIEW_FIELDS = frozenset(
    {"version", "workspace", "sessionId", "target", "body", "expected", "summary", "binding", "createdAt", "createdMonotonic"}
)


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


class UpgradeStateError(ValueError):
    MESSAGES = {
        "storage_unavailable": "Local upgrade state couldn't be read or written.",
        "session_unavailable": "This upgrade review is no longer available. Start a new upgrade review.",
        "review_unavailable": "This confirmation is no longer available. Review the upgrade again.",
        "review_invalid": "This confirmation is invalid. Review the upgrade again.",
        "review_expired": "This confirmation expired. Review the upgrade again.",
        "attempt_pending": (
            "An earlier upgrade attempt for this agent hasn't been confirmed yet. "
            "Check the upgrade result before trying again."
        ),
    }

    def __init__(self, code: str) -> None:
        super().__init__(self.MESSAGES[code])
        self.code = code


def target_key(target: dict[str, Any]) -> str:
    return f"{target['environment']['id']}:{target['agent']['id']}".casefold()


class UpgradeStateStore:
    def __init__(
        self,
        root: Path,
        *,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.root = root.resolve()
        self.path = self.root / ".local" / "starter-package-upgrades" / "state.sqlite3"
        self.clock = clock
        self.monotonic = monotonic

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("BEGIN IMMEDIATE")
            for table in ("sessions", "reviews"):
                connection.execute(
                    f"CREATE TABLE IF NOT EXISTS {table} ("
                    "id TEXT PRIMARY KEY, payload TEXT NOT NULL, checksum TEXT NOT NULL, expires REAL NOT NULL)"
                )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS attempts (target TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            yield connection
            connection.commit()
        except (OSError, sqlite3.Error):
            raise UpgradeStateError("storage_unavailable") from None
        finally:
            if connection is not None:
                connection.close()

    def save_session(self, session: dict[str, Any]) -> str:
        session_id = uuid.uuid4().hex
        now = self.clock()
        payload = {**session, "sessionId": session_id, "workspace": str(self.root), "createdAt": now}
        text = json.dumps(payload, sort_keys=True, allow_nan=False)
        with self._connection() as connection:
            connection.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?)",
                (session_id, text, digest(payload), now + SESSION_TTL_SECONDS),
            )
        return session_id

    def load_session(self, session_id: str) -> dict[str, Any]:
        if not isinstance(session_id, str) or re.fullmatch(r"[0-9a-f]{32}", session_id) is None:
            raise UpgradeStateError("session_unavailable")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload, checksum, expires FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
        if row is None or row[2] <= self.clock():
            raise UpgradeStateError("session_unavailable")
        try:
            payload = json.loads(row[0])
        except ValueError:
            raise UpgradeStateError("session_unavailable") from None
        if not isinstance(payload, dict) or digest(payload) != row[1] or payload.get("workspace") != str(self.root):
            raise UpgradeStateError("session_unavailable")
        return payload

    def discard_session(self, session_id: str) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM sessions WHERE id=?", (session_id,))

    def create_review(
        self,
        *,
        session_id: str,
        target: dict[str, Any],
        body: dict[str, Any],
        expected: dict[str, Any],
        summary: dict[str, Any],
    ) -> dict[str, Any]:
        now = self.clock()
        payload = {
            "version": 1,
            "workspace": str(self.root),
            "sessionId": session_id,
            "target": target,
            "body": body,
            "expected": expected,
            "summary": summary,
            "binding": digest({"target": target, "body": body}),
            "createdAt": now,
            "createdMonotonic": self.monotonic(),
        }
        review_id = uuid.uuid4().hex
        with self._connection() as connection:
            connection.execute("DELETE FROM reviews WHERE expires <= ?", (now,))
            connection.execute("DELETE FROM reviews WHERE json_extract(payload, '$.sessionId') = ?", (session_id,))
            connection.execute(
                "INSERT INTO reviews VALUES (?, ?, ?, ?)",
                (review_id, json.dumps(payload, sort_keys=True, allow_nan=False), digest(payload), now + REVIEW_TTL_SECONDS),
            )
        return {"reviewId": review_id, "expiresInSeconds": REVIEW_TTL_SECONDS}

    def consume_review(self, review_id: str) -> dict[str, Any]:
        if not isinstance(review_id, str) or re.fullmatch(r"[0-9a-f]{32}", review_id) is None:
            raise UpgradeStateError("review_unavailable")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload, checksum FROM reviews WHERE id=?", (review_id,)
            ).fetchone()
            if row is None:
                raise UpgradeStateError("review_unavailable")
            connection.execute("DELETE FROM reviews WHERE id=?", (review_id,))
        # Consumption commits before validation or network work, so a review never replays.
        try:
            payload = json.loads(row[0])
            if (
                not isinstance(payload, dict)
                or digest(payload) != row[1]
                or set(payload) != _REVIEW_FIELDS
                or payload["version"] != 1
                or payload["workspace"] != str(self.root)
                or payload["binding"] != digest({"target": payload["target"], "body": payload["body"]})
                or any(
                    type(payload[key]) not in (int, float) or not math.isfinite(payload[key])
                    for key in ("createdAt", "createdMonotonic")
                )
            ):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            raise UpgradeStateError("review_invalid") from None
        elapsed = (self.clock() - payload["createdAt"], self.monotonic() - payload["createdMonotonic"])
        if any(not math.isfinite(value) or value < 0 or value >= REVIEW_TTL_SECONDS for value in elapsed):
            raise UpgradeStateError("review_expired")
        return payload

    def pending_attempt(self, target: dict[str, Any]) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload FROM attempts WHERE target=?", (target_key(target),)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def begin_attempt(self, target: dict[str, Any], attempt: dict[str, Any]) -> dict[str, Any]:
        """Durably record an attempt before submission; refuse if one is unsettled."""
        record = {**attempt, "attemptId": uuid.uuid4().hex, "startedAt": self.clock(), "outcome": None}
        with self._connection() as connection:
            existing = connection.execute(
                "SELECT 1 FROM attempts WHERE target=?", (target_key(target),)
            ).fetchone()
            if existing:
                raise UpgradeStateError("attempt_pending")
            connection.execute(
                "INSERT INTO attempts VALUES (?, ?)",
                (target_key(target), json.dumps(record, sort_keys=True, allow_nan=False)),
            )
        return record

    def record_outcome(self, target: dict[str, Any], attempt_id: str, outcome: dict[str, Any]) -> None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload FROM attempts WHERE target=?", (target_key(target),)
            ).fetchone()
            if row is None:
                return
            record = json.loads(row[0])
            if record.get("attemptId") != attempt_id:
                return
            record["outcome"] = outcome
            connection.execute(
                "UPDATE attempts SET payload=? WHERE target=?",
                (json.dumps(record, sort_keys=True, allow_nan=False), target_key(target)),
            )

    def clear_attempt(self, target: dict[str, Any], attempt_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM attempts WHERE target=? AND json_extract(payload, '$.attemptId') = ?",
                (target_key(target), attempt_id),
            )
