# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Serve-mode settings: ports, public URL, allowed hosts and who may sign in."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Iterable, Mapping
from urllib.parse import urlsplit
import uuid

from starter_package_upgrades.errors import UpgradeError

DEFAULT_PORT = 8765
DEFAULT_SIGN_IN_PORT = 8766
DEFAULT_TOOL_BUDGET = 25.0
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# Each MCP server on a host gets its own route, so one public address can serve several.
ROUTE = "starter-package-upgrades"
MCP_PATH = f"/{ROUTE}/mcp"


@dataclass(frozen=True)
class RemoteSettings:
    public_url: str
    port: int
    host: str
    allowed_hosts: tuple[str, ...]
    allowed_origins: tuple[str, ...]
    tool_budget: float
    allowed_accounts: tuple[str, ...] = ()
    allowed_tenants: tuple[str, ...] = ()
    sign_in_port: int = DEFAULT_SIGN_IN_PORT

    @property
    def resource_url(self) -> str:
        return f"{self.public_url}{MCP_PATH}"


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _is_loopback(hostname: str | None) -> bool:
    return (hostname or "").casefold() in LOOPBACK_HOSTS


def normalize_public_url(value: str) -> str:
    parts = urlsplit(value.strip())
    secure = parts.scheme == "https" or (parts.scheme == "http" and _is_loopback(parts.hostname))
    if (
        not secure or not parts.hostname or parts.username or parts.password
        or parts.path not in ("", "/") or parts.query or parts.fragment
    ):
        raise UpgradeError(
            "invalid_public_url",
            "The public URL must be an https:// origin with no path, such as https://name-8765.usw2.devtunnels.ms.",
        )
    return f"{parts.scheme}://{parts.netloc.casefold()}"


def _accounts(values: Iterable[str]) -> tuple[str, ...]:
    result = []
    for value in values:
        account = value.strip().casefold()
        name, _, domain = account.partition("@")
        if not name or "." not in domain or any(ch.isspace() for ch in account) or len(account) > 256:
            raise UpgradeError("invalid_setting", f"{value!r} isn't a Microsoft account such as you@contoso.com.")
        result.append(account)
    return tuple(dict.fromkeys(result))


def _tenants(values: Iterable[str]) -> tuple[str, ...]:
    result = []
    for value in values:
        try:
            result.append(str(uuid.UUID(value.strip())))
        except ValueError as exc:
            raise UpgradeError("invalid_setting", f"{value!r} isn't a tenant ID (a GUID).") from exc
    return tuple(dict.fromkeys(result))


def codespaces_public_url(env: Mapping[str, str], port: int) -> str | None:
    name = env.get("CODESPACE_NAME", "").strip()
    domain = env.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "").strip()
    if env.get("CODESPACES", "").strip().casefold() != "true" or not name or not domain:
        return None
    return f"https://{name}-{port}.{domain}"


def _port(value: int | str, name: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise UpgradeError("invalid_port", f"The {name} must be a number between 1024 and 65535.") from exc
    if not 1024 <= port <= 65535:
        raise UpgradeError("invalid_port", f"The {name} must be a number between 1024 and 65535.")
    return port


def listen(
    *,
    port: int | None = None,
    host: str | None = None,
    sign_in_port: int | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[int, str, int]:
    """The server port, bind address and sign-in port, before a public URL is known."""
    env = os.environ if env is None else env
    port = _port(port if port is not None else env.get("ESS_UPGRADE_PORT") or DEFAULT_PORT, "port")
    sign_in_port = _port(
        sign_in_port if sign_in_port is not None else env.get("ESS_UPGRADE_SIGN_IN_PORT") or DEFAULT_SIGN_IN_PORT,
        "sign-in port",
    )
    if sign_in_port == port:
        raise UpgradeError("invalid_port", "The sign-in port must differ from the server port.")
    host = host or "127.0.0.1"
    if host not in ("127.0.0.1", "localhost", "0.0.0.0", "::1", "::"):
        raise UpgradeError("invalid_setting", "Bind to 127.0.0.1 (default) or 0.0.0.0.")
    return port, host, sign_in_port


def resolve(
    *,
    port: int | None = None,
    host: str | None = None,
    public_url: str | None = None,
    accounts: Iterable[str] = (),
    tenants: Iterable[str] = (),
    sign_in_port: int | None = None,
    env: Mapping[str, str] | None = None,
) -> RemoteSettings:
    env = os.environ if env is None else env
    port, host, sign_in_port = listen(port=port, host=host, sign_in_port=sign_in_port, env=env)
    configured = public_url or env.get("ESS_UPGRADE_PUBLIC_URL") or codespaces_public_url(env, port)
    if not configured:
        raise UpgradeError(
            "public_url_required",
            "Outside GitHub Codespaces, pass --tunnel devtunnel to publish the server through Microsoft Dev "
            "Tunnels, or --public-url with the HTTPS address that forwards to this port.",
        )
    public = normalize_public_url(configured)
    try:
        budget = float(env.get("ESS_UPGRADE_TOOL_BUDGET") or DEFAULT_TOOL_BUDGET)
    except ValueError as exc:
        raise UpgradeError("invalid_setting", "ESS_UPGRADE_TOOL_BUDGET must be a number of seconds.") from exc
    if not 5 <= budget <= 120:
        raise UpgradeError("invalid_setting", "ESS_UPGRADE_TOOL_BUDGET must be between 5 and 120 seconds.")
    local = (f"127.0.0.1:{port}", f"localhost:{port}")
    public_netloc = urlsplit(public).netloc
    hosts = tuple(dict.fromkeys((public_netloc, *local, *_split(env.get("ESS_UPGRADE_ALLOWED_HOSTS")))))
    origins = tuple(dict.fromkeys((
        public, f"http://127.0.0.1:{port}", f"http://localhost:{port}",
        *(normalize_public_url(origin) for origin in _split(env.get("ESS_UPGRADE_ALLOWED_ORIGINS"))),
    )))
    return RemoteSettings(
        public_url=public, port=port, host=host, allowed_hosts=hosts, allowed_origins=origins, tool_budget=budget,
        allowed_accounts=_accounts([*accounts, *_split(env.get("ESS_UPGRADE_ALLOWED_ACCOUNTS"))]),
        allowed_tenants=_tenants([*tenants, *_split(env.get("ESS_UPGRADE_ALLOWED_TENANTS"))]),
        sign_in_port=sign_in_port,
    )