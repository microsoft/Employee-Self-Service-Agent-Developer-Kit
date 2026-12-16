# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The outer HTTP guard: Host checks for every route and a one-line request log.

The log never includes query strings, headers or bodies, so sign-in links,
tokens and session IDs can't reach the terminal. The guard also tells the
connection registry when an MCP session is used, closed or forgotten.
"""

from __future__ import annotations

import hmac
import json
import secrets
import sys
import threading
import time
from typing import Any, Callable, TextIO

from starlette.types import ASGIApp, Message, Receive, Scope, Send

SELF_CHECK_HEADER = "x-ess-selfcheck"
SESSION_HEADER = "mcp-session-id"


class LogSink:
    """Timestamped lines on stderr; the terminal is the server's only log."""

    def __init__(self, stream: TextIO | None = None, clock: Callable[[], float] = time.time) -> None:
        self._stream = stream
        self._clock = clock
        self._lock = threading.Lock()

    def __call__(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%SZ", time.gmtime(self._clock()))
        with self._lock:
            print(f"{stamp}  {line}", file=self._stream or sys.stderr, flush=True)


class SelfCheckProbe:
    """Proves that a request to the public URL reached this process."""

    def __init__(self) -> None:
        self.nonce = secrets.token_urlsafe(16)
        self.seen: list[str] = []

    def observe(self, value: str | None, path: str) -> bool:
        if value and hmac.compare_digest(value.encode("utf-8"), self.nonce.encode("utf-8")):
            self.seen.append(path)
            return True
        return False


def _printable(value: str, limit: int = 80) -> str:
    text = "".join(ch if ch.isprintable() and not ch.isspace() else "?" for ch in value)
    return text if len(text) <= limit else f"{text[:limit]}…"


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers") or ():
        if key == name:
            return value.decode("latin-1")
    return None


class HttpGuard:
    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_hosts: tuple[str, ...],
        log: Callable[[str], None],
        sessions: Any = None,
        probe: SelfCheckProbe | None = None,
        mcp_path: str = "/mcp",
    ) -> None:
        self.app = app
        self.allowed_hosts = {host.casefold() for host in allowed_hosts}
        self.log = log
        self.sessions = sessions
        self.probe = probe
        self.mcp_path = mcp_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        method = scope.get("method", "?")
        path = _printable(scope.get("path", ""))
        probe = self.probe is not None and self.probe.observe(_header(scope, SELF_CHECK_HEADER.encode()), path)
        host = (_header(scope, b"host") or "").casefold()
        status = {"code": 0}

        async def tracked(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers") or [])
                names = {key.lower() for key, _ in headers}
                if b"x-content-type-options" not in names:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"referrer-policy" not in names:
                    headers.append((b"referrer-policy", b"no-referrer"))
                message = {**message, "headers": headers}
            await send(message)

        try:
            if host not in self.allowed_hosts:
                body = json.dumps({"error": "misdirected_request",
                                   "error_description": "This server doesn't answer for that host name."}).encode()
                await tracked({"type": "http.response.start", "status": 421, "headers": [
                    (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                ]})
                await send({"type": "http.response.body", "body": body})
                return
            await self.app(scope, receive, tracked)
        finally:
            session_id = _header(scope, SESSION_HEADER.encode())
            who = ""
            if session_id and self.sessions is not None:
                who = f" {self.sessions.label_for(session_id)}"
                self._track(session_id, method, path, status["code"])
            if not probe:
                self.log(f"http     {method} {path} {status['code'] or '-'} "
                         f"{int((time.monotonic() - started) * 1000)}ms{who}")

    def _track(self, session_id: str, method: str, path: str, code: int) -> None:
        try:
            if path == self.mcp_path and method == "DELETE" and 200 <= code < 300:
                self.sessions.end(session_id, "closed by the app")
            elif path == self.mcp_path and code == 404:
                # The SDK no longer knows this session (it idled out or the server restarted).
                self.sessions.end(session_id, "expired")
            elif code:
                self.sessions.touch(session_id)
        except Exception as error:
            self.log(f"session  tracking failed ({type(error).__name__})")
