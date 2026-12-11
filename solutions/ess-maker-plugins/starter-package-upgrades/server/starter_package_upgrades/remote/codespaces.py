# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Startup self-check: is the public URL reaching this server?

A private Codespaces port answers with a sign-in redirect before the request
reaches the server, so the check sends a one-time header and looks for it on
the way in.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from starter_package_upgrades.remote.access_log import SELF_CHECK_HEADER, SelfCheckProbe
from starter_package_upgrades.remote.settings import LOOPBACK_HOSTS, RemoteSettings


@dataclass(frozen=True)
class CheckResult:
    status: str  # ok, private, blocked, unreachable, unexpected or skipped
    message: str


def visibility_command(port: int) -> str:
    return f"gh codespace ports visibility {port}:public -c $CODESPACE_NAME"


def forward_command(port: int, codespace_name: str | None) -> str:
    """Run on the maker's own computer, where $CODESPACE_NAME isn't set, so the name is spelled out."""
    return f"gh codespace ports forward {port}:{port} -c {codespace_name or '<codespace-name>'}"


async def self_check(
    settings: RemoteSettings,
    probe: SelfCheckProbe,
    *,
    attempts: int = 3,
    delay: float = 2.0,
    client_factory: Callable[..., Any] = httpx.AsyncClient,
) -> CheckResult:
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
        return CheckResult("unreachable", (
            f"Couldn't reach {settings.public_url}. Check that port {settings.port} is listed in the "
            "Codespaces Ports panel."
        ))
    if not reached:
        code = response.status_code
        if 300 <= code < 400 or code == 401:
            return CheckResult("private", (
                f"Port {settings.port} is private, so apps can't reach it. Make it public: "
                f"{visibility_command(settings.port)} (or Ports panel > Port Visibility > Public)."
            ))
        if code == 403:
            return CheckResult("blocked", (
                "The public URL answered 403 before reaching the server. Your organization may not allow "
                "public Codespaces ports; ask your GitHub administrator."
            ))
        return CheckResult("unexpected", f"The public URL answered {code} without reaching this server.")
    if response.status_code != 200:
        return CheckResult("unexpected", f"The server's health check answered {response.status_code}.")
    return CheckResult("ok", "The public URL reaches this server. Apps can connect.")