# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Starter Package Upgrades MCP server.

A thin stdio adapter over the host-neutral UpgradeService in
scripts/starter_package_upgrades. It adds no business rules: every tool maps to
one service operation, and the review app calls the same tools as the model.

The server binds to one ESS Maker Kit workspace on its first tool call, chosen
in this order:
1. the ESS_MAKER_KIT_ROOT environment variable;
2. the kit that contains this file, when run from the repository;
3. the client's workspace roots (a plugin's server starts in the plugin folder);
4. the current working directory.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from pathlib import Path
import sys
import threading
from typing import TYPE_CHECKING, Any, Callable, Literal

try:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import CallToolResult, ClientCapabilities, RootsCapability, TextContent, ToolAnnotations
    from pydantic import BaseModel, ConfigDict, Field
except ModuleNotFoundError as missing:
    sys.exit(
        f"The starter package upgrade server needs the Python package '{missing.name}'. Install the ESS Maker Kit "
        f"requirements (scripts/requirements.txt) for this Python: {sys.executable}"
    )

_HERE = Path(__file__).resolve().parent
_SOURCE_KIT = _HERE.parent.parent.parent
# A plugin bundle ships the package next to this file; the repository keeps it in scripts/.
BUNDLED = (_HERE / "starter_package_upgrades").is_dir()
if not BUNDLED:
    sys.path.insert(0, str(_SOURCE_KIT / "scripts"))

from starter_package_upgrades import kit  # noqa: E402
from starter_package_upgrades.errors import UpgradeError  # noqa: E402

if TYPE_CHECKING:
    from starter_package_upgrades.service import UpgradeService

LOGGER = logging.getLogger("starter-package-upgrades")
APP_MIME_TYPE = "text/html;profile=mcp-app"
APP_RESOURCE_URI = "ui://starter-package-upgrades/merge-review.html"
APP_PATH = _HERE / "ui" / "merge-review.html"
MAX_MERGED_TEXT = 2_000_000
ROOTS_TIMEOUT_SECONDS = 10

_READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_STAGE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
_APPLY = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
_SETTLE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
_MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}

mcp = FastMCP(
    "starter-package-upgrades",
    instructions=(
        "Review and apply starter package upgrades for the ESS agent selected in this Maker Kit. "
        "Open a review first. Clean changes apply automatically; every conflict needs the maker's choice: "
        "KeepMaker, TakeTemplate, or UseCustom with merged text. Stage the choices with "
        "review_starter_package_upgrade, show the summary, and call apply_starter_package_upgrade with "
        "confirmed=true only after the maker explicitly confirms. Never retry an apply. If a result is "
        "unconfirmed, use check_starter_package_upgrade instead."
    ),
)

_service_instance: UpgradeService | None = None
_operation_lock = threading.Lock()


class UpgradeDecision(BaseModel):
    """The maker's choice for one conflict."""

    model_config = ConfigDict(extra="forbid")

    selectionId: str = Field(min_length=1, description="The conflict's selectionId from the review.")
    resolution: Literal["KeepMaker", "TakeTemplate", "UseCustom"]
    mergedText: str | None = Field(
        default=None,
        max_length=MAX_MERGED_TEXT,
        description="The merged component text. Required for UseCustom, and only allowed for it.",
    )


def _bind_service(roots: list[Path]) -> UpgradeService:
    global _service_instance
    with _operation_lock:
        if _service_instance is None:
            root = kit.resolve_kit_root(
                os.environ.get(kit.KIT_ROOT_ENV),
                preferred=None if BUNDLED else _SOURCE_KIT,
                roots=roots,
                cwd=Path.cwd(),
            )
            # Shared Maker Kit helpers (setup, sign-in, workspace state) come from the bound kit.
            kit.use_kit_helpers(root)
            kit.check_kit_helpers()
            from starter_package_upgrades.service import UpgradeService

            _service_instance = UpgradeService(root)
            LOGGER.info("Bound to the ESS Maker Kit at %s", root)
        return _service_instance


async def _client_roots() -> list[Path]:
    """The client's workspace folders, when it shares them."""
    try:
        session = mcp.get_context().session
    except ValueError:
        return []
    if not session.check_client_capability(ClientCapabilities(roots=RootsCapability())):
        return []
    try:
        result = await asyncio.wait_for(session.list_roots(), ROOTS_TIMEOUT_SECONDS)
    except Exception:
        LOGGER.warning("Couldn't list the client's workspace roots", exc_info=True)
        return []
    return [path for root in result.roots if (path := kit.path_from_file_uri(str(root.uri))) is not None]


async def _service() -> UpgradeService:
    if _service_instance is not None:
        return _service_instance
    roots = [] if os.environ.get(kit.KIT_ROOT_ENV, "").strip() else await _client_roots()
    return await asyncio.to_thread(_bind_service, roots)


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


async def _call(
    operation: Callable[[UpgradeService], dict[str, Any]],
    message: Callable[[dict[str, Any]], str],
) -> CallToolResult:
    try:
        service = await _service()
        payload = await asyncio.to_thread(_run, service, operation)
    except UpgradeError as error:
        return _error_result(error)
    except Exception:
        LOGGER.exception("Starter package upgrade operation failed")
        return _error_result(
            UpgradeError("internal_error", "Something went wrong in the upgrade tool. Check the server log.")
        )
    return CallToolResult(
        content=[TextContent(type="text", text=f"{message(payload)}\n\n{json.dumps(payload, indent=2)}")],
        structuredContent=payload,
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
    return (
        "The choices are valid and staged. Show the maker the summary and ask them to confirm before applying. "
        f"The confirmation expires in {review.get('expiresInSeconds')} seconds."
    )


@mcp.resource(
    APP_RESOURCE_URI,
    name="Starter package upgrade review",
    title="Starter package upgrade review",
    description="Side-by-side review of starter package upgrade conflicts.",
    mime_type=APP_MIME_TYPE,
    meta={"ui": {"csp": {"resourceDomains": [], "connectDomains": []}, "prefersBorder": True}},
)
def merge_review_app() -> str:
    try:
        return APP_PATH.read_text(encoding="utf-8")
    except OSError:
        return (
            "<!doctype html><html lang=\"en\"><body><p>The upgrade review app isn't available in this install. "
            "Continue the review in chat.</p></body></html>"
        )


@mcp.tool(
    meta={"ui": {"resourceUri": APP_RESOURCE_URI, "visibility": ["model", "app"]}},
    annotations=_READ_ONLY,
)
async def open_starter_package_upgrade() -> CallToolResult:
    """Preview the starter package upgrade for the selected agent and open the review.

    Reads only: nothing is applied. Returns automatic changes, conflicts with the
    maker and template text, and action-required items.
    """
    return await _call(lambda service: service.open(), _open_message)


@mcp.tool(meta=_MODEL_AND_APP, annotations=_READ_ONLY)
async def get_starter_package_upgrade(sessionId: str) -> CallToolResult:
    """Return an open upgrade review."""
    return await _call(lambda service: service.get_session(sessionId), lambda _view: "Loaded the upgrade review.")


@mcp.tool(meta=_MODEL_AND_APP, annotations=_STAGE)
async def review_starter_package_upgrade(sessionId: str, decisions: list[UpgradeDecision]) -> CallToolResult:
    """Validate one decision per conflict and stage a single-use apply confirmation.

    Doesn't change the agent. Returns a reviewId and a summary to show the maker.
    """
    entries = [decision.model_dump(exclude_none=True) for decision in decisions]
    return await _call(lambda service: service.review(sessionId, entries), _review_message)


@mcp.tool(meta=_MODEL_AND_APP, annotations=_APPLY)
async def apply_starter_package_upgrade(reviewId: str, confirmed: bool = False) -> CallToolResult:
    """Apply a staged upgrade once, then read back the result.

    Set confirmed=true only after the maker explicitly confirms the summary.
    Never call this again for the same upgrade if the result is unconfirmed or unknown.
    """
    return await _call(
        lambda service: service.apply(reviewId, confirmed=confirmed),
        lambda result: result.get("message") or f"Upgrade status: {result.get('status')}.",
    )


@mcp.tool(meta=_MODEL_AND_APP, annotations=_SETTLE)
async def check_starter_package_upgrade() -> CallToolResult:
    """Read back the agent after an unconfirmed upgrade and settle it when the result is clear."""
    return await _call(lambda service: service.reconcile(), lambda result: result.get("message", ""))


@mcp.tool(meta=_MODEL_AND_APP, annotations=_SETTLE)
async def dismiss_starter_package_upgrade(confirmed: bool = False) -> CallToolResult:
    """Dismiss an unconfirmed upgrade after the maker checked the agent in Copilot Studio.

    Set confirmed=true only after the maker explicitly asks to dismiss it.
    """
    return await _call(
        lambda service: service.dismiss_attempt(confirmed=confirmed), lambda result: result.get("message", "")
    )


if __name__ == "__main__":
    mcp.run()
