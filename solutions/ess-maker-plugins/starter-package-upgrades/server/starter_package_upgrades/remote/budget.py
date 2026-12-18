# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Time-budgeted tool calls for hosts that stop waiting after about 30 seconds.

A call that outlasts the budget keeps running in its worker thread. A read
reports ``still_working`` and the same call later returns the result without
starting the work twice. An apply reports ``apply_pending`` and is never
started again; check and dismiss report ``apply_in_progress`` until it ends.

Every job belongs to one MCP connection (``owner``), so one connection never
receives another's pending result. Sign-in and suggestion jobs don't take the
shared lock: they wait for the maker's own browser sign-in or for GitHub
Copilot, and a suggestion takes the lock itself only while it reads its item.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import threading
import time
from typing import Any, Callable

from starter_package_upgrades.errors import UpgradeError

KEEP_RESULT_SECONDS = 120
BUSY = "Another upgrade step is still running. Nothing new was started; try again in a few seconds."
STILL_WORKING = {
    "status": "still_working",
    "pending": True,
    "retryAfterSeconds": 5,
    "message": (
        "Still working on it. Call the same tool again with the same arguments in a few seconds; "
        "the work won't start twice."
    ),
}
APPLY_PENDING = {
    "status": "apply_pending",
    "pending": True,
    "message": (
        "The upgrade apply is still running. Don't call apply again. "
        "Call check_starter_package_upgrade in a minute to read back the result."
    ),
}
APPLY_IN_PROGRESS = {
    "status": "apply_in_progress",
    "pending": True,
    "message": "The upgrade apply is still running. Don't apply or dismiss anything; check again in a minute.",
}


class _Run:
    def __init__(self, kind: str, owner: str) -> None:
        self.kind = kind
        self.owner = owner
        self.phase = "waiting"
        self.gate = threading.Lock()
        self.finished = threading.Event()
        self.finished_at: float | None = None
        self.task: asyncio.Future[Any] | None = None


def _observe(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        task.exception()


class BudgetedRunner:
    def __init__(
        self,
        lock: threading.Lock,
        *,
        budget: float,
        log: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = lock
        self.budget = budget
        self._log = log or (lambda _line: None)
        self._clock = clock
        self._runs: dict[str, _Run] = {}

    def apply_in_flight(self, owner: str | None = None) -> bool:
        """Any connection's apply when owner is None (shutdown), otherwise that connection's."""
        return any(
            run.kind == "apply" and run.phase != "abandoned" and not run.finished.is_set()
            and (owner is None or run.owner == owner)
            for run in list(self._runs.values())
        )

    def wait_for_applies(self, timeout: float | None = None) -> None:
        for run in list(self._runs.values()):
            if run.kind == "apply":
                run.finished.wait(timeout)

    def _prune(self) -> None:
        now = self._clock()
        for key, run in list(self._runs.items()):
            if run.finished.is_set() and run.finished_at is not None and now - run.finished_at > KEEP_RESULT_SECONDS:
                self._runs.pop(key, None)

    async def call(
        self, tool: str, arguments: dict[str, Any], operation: Callable[[], dict[str, Any]], *, kind: str = "read",
        owner: str = "",
    ) -> dict[str, Any]:
        """kind is read, signin, suggest, apply, or settle (check and dismiss, which wait for the connection's apply)."""
        started = self._clock()
        outcome = "error"
        try:
            self._prune()
            if kind in ("apply", "settle") and self.apply_in_flight(owner):
                outcome = "pending"
                return dict(APPLY_PENDING if kind == "apply" else APPLY_IN_PROGRESS)
            key = f"{owner}:{tool}:{json.dumps(arguments, sort_keys=True, default=str)}"
            run = self._runs.get(key) or self._start(key, kind, owner, operation)
            result = await self._await(key, run)
            outcome = "pending" if result.get("pending") else "ok"
            return result
        except UpgradeError as error:
            outcome = error.code
            raise
        finally:
            self._log(f"tool     {tool}  {outcome}  {int((self._clock() - started) * 1000)}ms")

    def _start(self, key: str, kind: str, owner: str, operation: Callable[[], dict[str, Any]]) -> _Run:
        run = _Run(kind, owner)
        shared = kind not in ("signin", "suggest")

        def work() -> dict[str, Any] | None:
            try:
                if shared and not self._lock.acquire(timeout=self.budget):
                    raise UpgradeError("operation_in_progress", BUSY, retryable=True)
                try:
                    with run.gate:
                        if run.phase == "abandoned":
                            return None
                        run.phase = "running"
                    # Keep stray prints out of any transport.
                    with contextlib.redirect_stdout(sys.stderr):
                        return operation()
                finally:
                    if shared:
                        self._lock.release()
            finally:
                run.finished_at = self._clock()
                run.finished.set()

        run.task = asyncio.ensure_future(asyncio.to_thread(work))
        run.task.add_done_callback(_observe)
        self._runs[key] = run
        return run

    async def _await(self, key: str, run: _Run) -> dict[str, Any]:
        assert run.task is not None
        done, _ = await asyncio.wait({run.task}, timeout=self.budget)
        if run.task in done:
            self._runs.pop(key, None)
            result = run.task.result()
            if result is None:
                raise UpgradeError("operation_in_progress", BUSY, retryable=True)
            return result
        with run.gate:
            if run.phase == "waiting":
                # It never started: make sure it never will, then say so.
                run.phase = "abandoned"
                self._runs.pop(key, None)
                raise UpgradeError("operation_in_progress", BUSY, retryable=True)
        return dict(APPLY_PENDING if run.kind == "apply" else STILL_WORKING)
