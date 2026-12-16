# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Startup self-check: is the public URL reaching this server?

A private port or tunnel answers with a sign-in redirect before the request
reaches the server, so the check sends a one-time header and looks for it on
the way in. What to do about each failure depends on what publishes the port
(a codespace or a tunnel), so the caller passes those hints.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

import httpx

from starter_package_upgrades.remote.access_log import SELF_CHECK_HEADER, SelfCheckProbe
from starter_package_upgrades.remote.settings import LOOPBACK_HOSTS, RemoteSettings

# Keys of the hints a caller may pass, one sentence each saying what to do.
HINT_KEYS = ("unreachable", "private", "blocked")


@dataclass(frozen=True)
class CheckResult:
    status: str  # ok, private, blocked, unreachable, unexpected or skipped
    message: str


async def self_check(
    settings: RemoteSettings,
    probe: SelfCheckProbe,
    *,
    hints: Mapping[str, str] | None = None,
    attempts: int = 3,
    delay: float = 2.0,
    client_factory: Callable[..., Any] = httpx.AsyncClient,
) -> CheckResult:
    hints = hints or {}

    def explain(status: str, finding: str) -> CheckResult:
        hint = hints.get(status)
        return CheckResult(status, f"{finding} {hint}" if hint else finding)

    if (urlsplit(settings.public_url).hostname or "") in LOOPBACK_HOSTS:
        return CheckResult("skipped", "The public URL is local, so there's nothing to check.")
    health = f"{settings.public_url}/healthz"
    headers = {SELF_CHECK_HEADER: probe.nonce}
    response = None
    reached = False
    async with client_factory(timeout=10.0, follow_redirects=False) as client:
        for attempt in range(attempts):
            before = len(probe.seen)
            try:
                response = await client.get(health, headers=headers)
            except httpx.HTTPError:
                response = None
            reached = len(probe.seen) > before
            if response is not None and (reached or response.status_code not in (502, 503, 504)):
                break
            if attempt + 1 < attempts:
                await asyncio.sleep(delay * (attempt + 1))
    if response is None:
        return explain("unreachable", f"Couldn't reach {settings.public_url}.")
    if not reached:
        code = response.status_code
        if 300 <= code < 400 or code == 401:
            return explain("private", f"{settings.public_url} asks for a sign-in, so apps can't reach the server.")
        if code == 403:
            return explain("blocked", "The public URL answered 403 before reaching the server.")
        return CheckResult("unexpected", f"The public URL answered {code} without reaching this server.")
    if response.status_code != 200:
        return CheckResult("unexpected", f"The server's health check answered {response.status_code}.")
    return CheckResult("ok", "The public URL reaches this server. Apps can connect.")
