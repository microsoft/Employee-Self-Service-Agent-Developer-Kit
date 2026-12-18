# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Build the serve-mode ASGI app from the same tools the stdio server exposes.

The server needs no sign-in of its own; each MCP session signs in to Microsoft
separately (see ``connections.py``), so sessions must be kept between calls.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any, Callable

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from starter_package_upgrades.remote import landing
from starter_package_upgrades.remote.access_log import HttpGuard, SelfCheckProbe
from starter_package_upgrades.remote.connections import IDLE_SECONDS, MAX_CONNECTIONS
from starter_package_upgrades.remote.settings import MCP_PATH, RemoteSettings
from starter_package_upgrades.release import APPLY_AVAILABLE

SERVER_NAME = "ess-starter-package-upgrades"
SERVER_TITLE = "ESS starter package upgrades"
REMOTE_INSTRUCTIONS = (
    "\n\nThis server runs on the maker's own computer or codespace and is reached over the internet. It has no "
    "sign-in of its own: each connection signs in to Microsoft separately. If connect_upgrade_account returns "
    "sign_in_pending, show the maker its message, including the sign-in link exactly as returned, ask them to open "
    "the link in their own browser, and check get_upgrade_connection when they say they're done. "
    "If signIn.status is pending, show signIn.message and wait, even if an older account is shown. Never ask "
    "for passwords, codes or tokens, and never open the link yourself. If sign-in fails, show the error and stop. "
    "Don't fall back to an earlier account. A new link won't fix sign_in_unavailable. "
    "If a tool answers still_working, call the same tool again with the same arguments after a few seconds. "
    + (
        "If apply answers apply_pending, never call apply again; call check_starter_package_upgrade after a minute. "
        if APPLY_AVAILABLE else
        "For a preview, ask the maker to choose from list_upgrade_environments, then call list_upgrade_agents "
        "with their environmentId. Ask them to choose an eligible Dev agent. Pass both environmentId and agentId "
        "to open_starter_package_upgrade. Don't call select_upgrade_environment or select_upgrade_agent unless "
        "the maker wants to set the connection's target or settle a previous upgrade. Before checking or dismissing "
        "a pending upgrade, verify the saved target matches the intended account, environment and agent. "
    )
    + "If the review app doesn't appear, list each conflict in chat and ask the maker to choose KeepMaker or "
    "TakeTemplate."
)


def _json_error(status: int, error: str, description: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description}, status_code=status,
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


async def _not_found(_request: Request, _exc: Exception) -> JSONResponse:
    return _json_error(404, "not_found", "There's nothing at this address.")


async def _not_allowed(_request: Request, exc: Exception) -> JSONResponse:
    headers = getattr(exc, "headers", None) or {}
    return _json_error(405, "method_not_allowed", "That method isn't supported here.", dict(headers))


async def _health(_request: Request) -> JSONResponse:
    return JSONResponse({"server": SERVER_NAME, "ok": True}, headers={"Cache-Control": "no-store"})


def create_remote_server(server_module: ModuleType, settings: RemoteSettings) -> FastMCP:
    return server_module.create_server(
        remote=True,
        instructions_addendum=REMOTE_INSTRUCTIONS,
        host=settings.host,
        port=settings.port,
        streamable_http_path=MCP_PATH,
        # Sessions carry each connection's sign-in; replies stay plain JSON for forwarders and tunnels.
        stateless_http=False,
        json_response=True,
        session_idle_timeout=IDLE_SECONDS,
        max_sessions=MAX_CONNECTIONS,
        log_level="WARNING",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(settings.allowed_hosts),
            allowed_origins=list(settings.allowed_origins),
        ),
    )


def build_app(
    server_module: ModuleType,
    settings: RemoteSettings,
    *,
    log: Callable[[str], None],
    connections: Any = None,
    probe: SelfCheckProbe | None = None,
) -> tuple[Any, Starlette]:
    """Returns (the guarded ASGI app to serve, the inner Starlette app for lifespan in tests)."""
    server = create_remote_server(server_module, settings)

    async def landing_page(_request: Request) -> HTMLResponse:
        tools = await server.list_tools()
        page = landing.render([landing.listed(SERVER_TITLE, settings.resource_url, tools)])
        return HTMLResponse(page, headers=landing.HEADERS)

    server.custom_route("/healthz", methods=["GET"], include_in_schema=False)(_health)
    server.custom_route("/", methods=["GET"], include_in_schema=False)(landing_page)
    app = server.streamable_http_app()
    app.router.redirect_slashes = False
    app.add_exception_handler(404, _not_found)
    app.add_exception_handler(405, _not_allowed)
    guarded = HttpGuard(
        app, allowed_hosts=settings.allowed_hosts, log=log, sessions=connections, probe=probe, mcp_path=MCP_PATH,
    )
    return guarded, app