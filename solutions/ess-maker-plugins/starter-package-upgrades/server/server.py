# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "mcp==1.30.0",
#   "msal==1.39.0",
#   "msal-extensions==1.3.1",
#   "requests==2.34.2",
#   "cryptography>=46.0.0; sys_platform == 'win32' and platform_machine == 'ARM64'",
# ]
#
# # Some cryptography releases ship no wheel for every platform (none for
# # Windows ARM64 from 47 to 50); use the newest published wheel, never a Rust build.
# [tool.uv]
# no-build-package = ["cryptography"]
# ///

"""Standalone starter package upgrade MCP server and offline review app."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path
import sys
import threading
from typing import TYPE_CHECKING, Any, Callable, Literal

try:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import CallToolResult, TextContent, ToolAnnotations
    from pydantic import BaseModel, ConfigDict, Field, model_validator
except ModuleNotFoundError as missing:
    sys.exit(
        f"The upgrade server needs '{missing.name}'. Start it with uv run --python 3.12 "
        "--script <plugin-folder>/server/server.py to provision its own dependencies."
    )

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

from starter_package_upgrades.connection import ConnectionManager  # noqa: E402
from starter_package_upgrades.paths import data_root  # noqa: E402
from starter_package_upgrades.errors import UpgradeError  # noqa: E402
from starter_package_upgrades.contract import maker_resolution  # noqa: E402
from starter_package_upgrades.release import APPLY_AVAILABLE, APPLY_UNAVAILABLE_MESSAGE  # noqa: E402
from starter_package_upgrades.client import AgentBuilderError  # noqa: E402
from requests import RequestException  # noqa: E402

if TYPE_CHECKING:
    from starter_package_upgrades.service import UpgradeService

LOGGER = logging.getLogger("starter-package-upgrades")
APP_MIME_TYPE = "text/html;profile=mcp-app"
APP_RESOURCE_URI = "ui://starter-package-upgrades/merge-review.html"
APP_PATH = _HERE / "ui" / "merge-review.html"

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_STAGE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
_APPLY = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
_SETTLE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}

_SELECT_AND_DECIDE = (
    "Sign in with connect_upgrade_account, list environments, select one, list agents, and select one "
    "explicitly before opening a starter package upgrade. No repository or workspace is required. "
    "Open a review first. Every conflict needs the maker's own choice: KeepMaker, TakeTemplate, "
    "or UseCustom with their reviewed mergedContent when the document is mergeable. "
)
APPLY_INSTRUCTIONS = (
    "Clean changes merge as part of the confirmed apply. Stage the choices with review_starter_package_upgrade, "
    "show the summary, and call apply_starter_package_upgrade with confirmed=true only after the maker explicitly "
    "confirms. Never retry an apply. If a result is unconfirmed, use check_starter_package_upgrade instead."
)
REVIEW_ONLY_INSTRUCTIONS = (
    "Stage the choices with review_starter_package_upgrade and show the summary. Updating the agent from this "
    "plugin isn't available yet: never say the agent was updated, and tell the maker nothing in their agent "
    "changed. If an upgrade from an earlier version is unconfirmed, use check_starter_package_upgrade."
)


def instructions(apply_available: bool = APPLY_AVAILABLE) -> str:
    return _SELECT_AND_DECIDE + (APPLY_INSTRUCTIONS if apply_available else REVIEW_ONLY_INSTRUCTIONS)


_service_instance: UpgradeService | None = None
_operation_lock = threading.Lock()
# Serve mode only: a BudgetedRunner that keeps every call inside the host's time limit,
# and the registry that gives each MCP connection its own Microsoft sign-in.
_remote: Any = None
_connections: Any = None


class UpgradeDecision(BaseModel):
    """The maker's choice for one conflict."""

    model_config = ConfigDict(extra="forbid")

    selectionId: str = Field(min_length=1, description="The conflict's selectionId from the review.")
    resolution: Literal["KeepMaker", "TakeTemplate", "UseCustom"]
    mergedContent: dict[str, Any] | str | None = Field(
        default=None, description="UseCustom only: edited document content, never a component row or change set.",
    )

    @model_validator(mode="after")
    def validate_choice(self) -> "UpgradeDecision":
        maker_resolution(self.model_dump(exclude_unset=True))
        return self


def _bind_service() -> UpgradeService:
    global _service_instance
    with _operation_lock:
        if _service_instance is None:
            from starter_package_upgrades.service import UpgradeService

            _service_instance = UpgradeService(data_root())
        return _service_instance


async def _service() -> UpgradeService:
    if _service_instance is not None:
        return _service_instance
    return await asyncio.to_thread(_bind_service)


def _run(service: UpgradeService, operation: Callable[[UpgradeService], dict[str, Any]]) -> dict[str, Any]:
    # One operation at a time, even if a cancelled call's thread is still running.
    # The stdio transport keeps its own handle, so stray prints can't corrupt it.
    with _operation_lock, contextlib.redirect_stdout(sys.stderr):
        return operation(service)


def _error_result(error: UpgradeError) -> CallToolResult:
    payload = error.as_dict()
    return CallToolResult(
        content=[TextContent(type="text", text=f"{error.code}: {error.message}\n\n{json.dumps(payload, indent=2)}")],
        structuredContent={"error": payload},
        isError=True,
    )


def _session_id() -> str:
    """Serve mode: the caller's MCP session, which owns its sign-in and reviews."""
    from mcp.server.lowlevel.server import request_ctx

    try:
        request = request_ctx.get().request
    except LookupError:
        request = None
    headers = getattr(request, "headers", None)
    value = headers.get("mcp-session-id") if headers is not None else None
    if not value:
        raise UpgradeError(
            "session_required",
            "This app didn't keep an MCP session, so a sign-in can't carry over between calls. "
            "Use an app that supports MCP sessions. Nothing was applied.",
        )
    return value


async def _call(
    operation: Callable[[UpgradeService], dict[str, Any]],
    message: Callable[[dict[str, Any]], str],
    *,
    tool: str,
    arguments: dict[str, Any] | None = None,
    kind: str = "read",
) -> CallToolResult:
    try:
        service = await _service()
        if _remote is None:
            payload = await asyncio.to_thread(_run, service, operation)
        else:
            connection = _connections.get(_session_id())
            view = service.for_connection(connection)
            payload = await _remote.call(
                tool, arguments or {}, lambda: operation(view), kind=kind, owner=connection.key,
            )
    except UpgradeError as error:
        return _error_result(error)
    except (AgentBuilderError, RequestException) as error:
        from starter_package_upgrades.service import _http_error
        return _error_result(_http_error(error, "connection"))
    except Exception as error:
        LOGGER.error("Starter package upgrade operation failed (%s)", type(error).__name__)
        return _error_result(
            UpgradeError("internal_error", "Something went wrong in the upgrade tool. Check the server log.")
        )
    text = payload["message"] if payload.get("pending") else message(payload)
    return CallToolResult(
        content=[TextContent(type="text", text=f"{text}\n\n{json.dumps(payload, indent=2)}")],
        structuredContent=payload,
    )


def _manager(service: Any) -> ConnectionManager:
    connection = getattr(service, "connection", None)
    return connection.manager() if connection is not None else ConnectionManager(data_root())


async def _connection_call(
    operation: Callable[[ConnectionManager], dict[str, Any]], *, tool: str, arguments: dict[str, Any] | None = None,
    kind: str = "read",
) -> CallToolResult:
    return await _call(
        lambda service: operation(_manager(service)),
        lambda _result: "Connection details loaded. Choose the account, environment and agent explicitly; nothing was upgraded.",
        tool=tool,
        arguments=arguments,
        kind=kind,
    )


async def get_upgrade_connection() -> CallToolResult:
    """Show the selected account, environment and agent. No sign-in or remote requests."""
    if _remote is not None:
        return await _call(
            lambda service: _connections.status(service.connection),
            lambda _result: "Connection details loaded. Choose the account, environment and agent explicitly; nothing was upgraded.",
            tool="get_upgrade_connection",
        )
    return await _connection_call(lambda connection: connection.status(), tool="get_upgrade_connection")


async def connect_upgrade_account(
    ring: Literal["prod", "preprod", "test"] = "prod", tenantId: str | None = None,
    account: str | None = None, switchAccount: bool = False,
) -> CallToolResult:
    """Sign in to Microsoft. Never ask for passwords or tokens.

    Locally this opens Microsoft's browser sign-in. On a remote server it returns a
    sign-in link: show it to the maker, then call this again with the same
    arguments after they sign in. Defaults to the public production service.
    A successful connection clears the selected target; list and explicitly select
    the environment and agent next.
    """
    arguments = {"ring": ring, "tenantId": tenantId, "account": account, "switchAccount": switchAccount}
    if _remote is not None:
        # Each remote connection signs in in the maker's browser; the sign-in port receives the result.
        return await _call(
            lambda service: _connections.connect(
                service.connection, ring=ring, tenant_id=tenantId, account=account, switch_account=switchAccount,
            ),
            lambda _result: "Signed in. List the environments and select one explicitly; nothing was upgraded.",
            tool="connect_upgrade_account", arguments=arguments, kind="signin",
        )
    return await _connection_call(lambda connection: connection.sign_in(
        ring=ring, tenant_id=tenantId, account=account, switch_account=switchAccount,
    ), tool="connect_upgrade_account", arguments=arguments)


async def list_upgrade_environments() -> CallToolResult:
    """List environments accessible to the connected identity. Do not select one automatically."""
    return await _connection_call(lambda connection: connection.list_environments(), tool="list_upgrade_environments")


async def select_upgrade_environment(environmentId: str) -> CallToolResult:
    """Select the environment the user chose from discovery. Clears the selected agent and old confirmation binding."""
    return await _connection_call(
        lambda connection: connection.select_environment(environmentId),
        tool="select_upgrade_environment", arguments={"environmentId": environmentId},
    )


async def list_upgrade_agents() -> CallToolResult:
    """List agents in the selected environment, including eligibility. Ask the user which eligible agent to use."""
    return await _connection_call(lambda connection: connection.list_agents(), tool="list_upgrade_agents")


async def select_upgrade_agent(agentId: str) -> CallToolResult:
    """Select and verify the user's chosen Dev agent. Does not preview or apply an upgrade."""
    return await _connection_call(
        lambda connection: connection.select_agent(agentId),
        tool="select_upgrade_agent", arguments={"agentId": agentId},
    )


def _open_message(view: dict[str, Any]) -> str:
    upgrade = view.get("upgrade", {})
    if not upgrade.get("updateAvailable"):
        return view.get("message") or "No starter package upgrade is available."
    clean = len(upgrade.get("cleanItems", []))
    conflicts = len(upgrade.get("conflicts", []))
    return (
        f"Opened the upgrade review from {upgrade.get('currentVersion')} to {upgrade.get('targetVersion')}: "
        f"{clean} automatic change(s) and {conflicts} conflict(s) to review. Nothing has been applied."
    )


def _review_message(review: dict[str, Any]) -> str:
    if not review.get("applyAvailable"):
        return f"The choices are valid. Show the maker the summary. {APPLY_UNAVAILABLE_MESSAGE}"
    return (
        "The choices are valid and staged. Show the maker the summary and ask them to confirm before applying. "
        f"The confirmation expires in {review.get('expiresInSeconds')} seconds."
    )


def merge_review_app() -> str:
    try:
        return APP_PATH.read_text(encoding="utf-8")
    except OSError as error:
        LOGGER.warning("The upgrade review app could not be loaded (%s).", type(error).__name__)
        return (
            "<!doctype html><html lang=\"en\"><body><p>The upgrade review app isn't available in this install. "
            "Continue the review in chat.</p></body></html>"
        )


async def open_starter_package_upgrade() -> CallToolResult:
    """Preview the starter package upgrade for the selected agent and open the review.

    Reads only: nothing is applied. Returns automatic changes, conflicts with the
    maker and template content, and action-required items.
    """
    return await _call(lambda service: service.open(), _open_message, tool="open_starter_package_upgrade")


async def get_starter_package_upgrade(sessionId: str) -> CallToolResult:
    """Return an open upgrade review."""
    return await _call(
        lambda service: service.get_session(sessionId), lambda _view: "Loaded the upgrade review.",
        tool="get_starter_package_upgrade", arguments={"sessionId": sessionId},
    )


async def review_starter_package_upgrade(sessionId: str, decisions: list[UpgradeDecision]) -> CallToolResult:
    """Validate one decision per conflict and return the summary to show the maker.

    Doesn't change the agent. When applying is available, also stages a single-use confirmation (reviewId).
    """
    entries = [decision.model_dump(exclude_none=True) for decision in decisions]
    return await _call(
        lambda service: service.review(sessionId, entries), _review_message,
        tool="review_starter_package_upgrade", arguments={"sessionId": sessionId, "decisions": entries},
    )


async def apply_starter_package_upgrade(reviewId: str, confirmed: bool = False) -> CallToolResult:
    """Apply a staged upgrade once, then read back the result.

    Set confirmed=true only after the maker explicitly confirms the summary.
    Never call this again for the same upgrade if the result is unconfirmed or unknown.
    """
    return await _call(
        lambda service: service.apply(reviewId, confirmed=confirmed),
        lambda result: result.get("message") or f"Upgrade status: {result.get('status')}.",
        tool="apply_starter_package_upgrade", arguments={"reviewId": reviewId, "confirmed": confirmed}, kind="apply",
    )


async def check_starter_package_upgrade() -> CallToolResult:
    """Read back the agent after an unconfirmed upgrade and settle it when the result is clear."""
    return await _call(
        lambda service: service.reconcile(), lambda result: result.get("message", ""),
        tool="check_starter_package_upgrade", kind="settle",
    )


async def dismiss_starter_package_upgrade(confirmed: bool = False) -> CallToolResult:
    """Dismiss an unconfirmed upgrade after the maker checked the agent in Copilot Studio.

    Set confirmed=true only after the maker explicitly asks to dismiss it.
    """
    return await _call(
        lambda service: service.dismiss_attempt(confirmed=confirmed), lambda result: result.get("message", ""),
        tool="dismiss_starter_package_upgrade", arguments={"confirmed": confirmed}, kind="settle",
    )


_TOOLS: tuple[tuple[Callable[..., Any], ToolAnnotations, dict[str, Any]], ...] = (
    (get_upgrade_connection, _READ_ONLY, _MODEL_AND_APP),
    (connect_upgrade_account, _STAGE, _MODEL_AND_APP),
    (list_upgrade_environments, _READ_ONLY, _MODEL_AND_APP),
    (select_upgrade_environment, _STAGE, _MODEL_AND_APP),
    (list_upgrade_agents, _READ_ONLY, _MODEL_AND_APP),
    (select_upgrade_agent, _STAGE, _MODEL_AND_APP),
    (open_starter_package_upgrade, _READ_ONLY, {"ui": {"resourceUri": APP_RESOURCE_URI, "visibility": ["model", "app"]}}),
    (get_starter_package_upgrade, _READ_ONLY, _MODEL_AND_APP),
    (review_starter_package_upgrade, _STAGE, _MODEL_AND_APP),
    (apply_starter_package_upgrade, _APPLY, _MODEL_AND_APP),
    # Kept while applying is off, to settle an upgrade an earlier version left unconfirmed.
    (check_starter_package_upgrade, _SETTLE, _MODEL_AND_APP),
    (dismiss_starter_package_upgrade, _SETTLE, _MODEL_AND_APP),
)


def create_server(
    *, instructions_addendum: str = "", apply_available: bool = APPLY_AVAILABLE, **settings: Any
) -> FastMCP:
    """One tool surface for every transport; serve mode adds HTTP and session settings."""
    server = FastMCP(
        "starter-package-upgrades", instructions=instructions(apply_available) + instructions_addendum, **settings
    )
    for function, hints, meta in _TOOLS:
        if function is apply_starter_package_upgrade and not apply_available:
            continue
        server.tool(meta=meta, annotations=hints)(function)
    server.resource(
        APP_RESOURCE_URI,
        name="Starter package upgrade review",
        title="Starter package upgrade review",
        description="Side-by-side review of starter package upgrade conflicts.",
        mime_type=APP_MIME_TYPE,
        meta={"ui": {"csp": {"resourceDomains": [], "connectDomains": []}, "prefersBorder": True}},
    )(merge_review_app)
    return server


def enable_remote(runner: Any, connections: Any) -> None:
    """Serve mode: route every tool call through the time-budgeted runner and the caller's own connection."""
    global _remote, _connections
    _remote = runner
    _connections = connections


mcp = create_server()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--cli"]:
        from starter_package_upgrades.cli import main
        raise SystemExit(main(sys.argv[2:]))
    if sys.argv[1:2] == ["--serve"]:
        from starter_package_upgrades.remote.serve import main as serve
        raise SystemExit(serve(sys.argv[2:], sys.modules[__name__]))
    mcp.run()
