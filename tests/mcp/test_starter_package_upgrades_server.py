# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Protocol tests for the Starter Package Upgrades MCP server.

The server is a thin adapter: these tests pin its tool surface, MCP App
resource, argument validation, error mapping and workspace binding. The
upgrade workflow itself is covered by tests/scripts.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from typing import Any

from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_modules import load_starter_package_upgrades_modules  # noqa: E402

server = load_starter_package_upgrades_modules()["server"]
from starter_package_upgrades import service as service_module  # noqa: E402
from starter_package_upgrades.errors import UpgradeError  # noqa: E402

TOOLS = {
    "get_upgrade_connection": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "connect_upgrade_account": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    "list_upgrade_environments": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "select_upgrade_environment": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    "list_upgrade_agents": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "select_upgrade_agent": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    "open_starter_package_upgrade": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "get_starter_package_upgrade": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "review_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    "check_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    "dismiss_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
}
APPLY_HINTS = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False}


class FakeService:
    def __init__(self, failure: Exception | None = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.failure = failure

    def _record(self, *call: Any) -> None:
        self.calls.append(call)
        if self.failure is not None:
            raise self.failure

    def open(self) -> dict[str, Any]:
        self._record("open")
        print("sign-in prompt")
        return {
            "sessionId": "session-1",
            "upgrade": {
                "updateAvailable": True,
                "currentVersion": "rev-1",
                "targetVersion": "rev-2",
                "cleanItems": [{}, {}],
                "conflicts": [{}],
            },
        }

    def get_session(self, session_id: str) -> dict[str, Any]:
        self._record("get", session_id)
        return {"sessionId": session_id}

    def review(self, session_id: str, decisions: list[dict[str, Any]]) -> dict[str, Any]:
        self._record("review", session_id, decisions)
        return {"summary": {"conflicts": []}, "applyAvailable": False, "confirmationRequired": False}

    def apply(self, review_id: str, *, confirmed: bool) -> dict[str, Any]:
        self._record("apply", review_id, confirmed)
        return {"status": "confirmation_required", "message": "Confirm first."}

    def reconcile(self) -> dict[str, Any]:
        self._record("reconcile")
        return {"status": "applied", "message": "Upgrade applied."}

    def dismiss_attempt(self, *, confirmed: bool) -> dict[str, Any]:
        self._record("dismiss", confirmed)
        return {"status": "dismissed", "message": "Dismissed."}


@pytest.fixture(autouse=True)
def unbound(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(server, "_service_instance", None)
    monkeypatch.setenv("ESS_UPGRADE_DATA_DIR", str(tmp_path / "state"))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    monkeypatch.setattr(server, "_service_instance", service)
    return service


def call(tool: str, arguments: dict[str, Any] | None = None, *, mcp: Any = None) -> CallToolResult:
    result = asyncio.run((mcp or server.mcp).call_tool(tool, arguments or {}))
    assert isinstance(result, CallToolResult)
    return result


def with_apply() -> Any:
    return server.create_server(apply_available=True)


# ----- tool and resource surface ---------------------------------------------


def test_tools_share_one_surface_with_the_review_app() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}

    assert set(tools) == set(TOOLS)
    for name, hints in TOOLS.items():
        assert tools[name].meta["ui"]["visibility"] == ["model", "app"]
        annotations = tools[name].annotations.model_dump()
        assert {key: annotations[key] for key in hints} == hints, name
        assert annotations["openWorldHint"] is False
    assert tools["open_starter_package_upgrade"].meta["ui"]["resourceUri"] == server.APP_RESOURCE_URI


def test_apply_is_offered_only_when_available_and_defaults_to_unconfirmed() -> None:
    tools = {tool.name: tool for tool in asyncio.run(with_apply().list_tools())}

    assert set(tools) == {*TOOLS, "apply_starter_package_upgrade"}
    annotations = tools["apply_starter_package_upgrade"].annotations.model_dump()
    assert {key: annotations[key] for key in APPLY_HINTS} == APPLY_HINTS
    for name in ("apply_starter_package_upgrade", "dismiss_starter_package_upgrade"):
        assert tools[name].inputSchema["properties"]["confirmed"]["default"] is False
    assert "apply_starter_package_upgrade" in with_apply().instructions
    assert "isn't available yet" in server.mcp.instructions
    assert "apply_starter_package_upgrade" not in server.mcp.instructions


def test_review_app_resource_is_an_offline_mcp_app() -> None:
    resources = [r for r in asyncio.run(server.mcp.list_resources()) if str(r.uri) == server.APP_RESOURCE_URI]

    assert len(resources) == 1
    assert resources[0].mimeType == "text/html;profile=mcp-app"
    assert resources[0].meta["ui"]["csp"] == {"resourceDomains": [], "connectDomains": []}

    contents = list(asyncio.run(server.mcp.read_resource(server.APP_RESOURCE_URI)))
    html = contents[0].content
    assert contents[0].mime_type == "text/html;profile=mcp-app"
    # Hosts such as Cowork build the iframe policy from the resources/read content.
    assert contents[0].meta["ui"]["csp"] == {"resourceDomains": [], "connectDomains": []}
    assert html.startswith("<!doctype html>")
    assert "<script src=" not in html
    assert '<link rel="stylesheet"' not in html
    # Agent API calls go through tools/call to the server, never from the iframe, so no CSP or CORS applies.
    for network_api in ("fetch(", "XMLHttpRequest", "new WebSocket", "EventSource", "sendBeacon", "window.open"):
        assert network_api not in html, network_api


def test_missing_app_falls_back_to_chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(server, "APP_PATH", tmp_path / "missing.html")

    assert "Continue the review in chat" in server.merge_review_app()


# ----- tool calls ----------------------------------------------------------------


def test_open_reports_counts_and_keeps_stray_output_off_stdout(
    fake: FakeService, capsys: pytest.CaptureFixture[str]
) -> None:
    result = call("open_starter_package_upgrade")

    assert not result.isError
    assert result.structuredContent["sessionId"] == "session-1"
    assert "2 automatic change(s) and 1 conflict(s)" in result.content[0].text
    assert "Nothing has been applied" in result.content[0].text
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "sign-in prompt" in captured.err


def test_review_passes_all_maker_choices_and_says_nothing_changed(fake: FakeService) -> None:
    decisions = [
        {"selectionId": "component:a", "resolution": "KeepMaker"},
        {"selectionId": "component:b", "resolution": "TakeTemplate"},
        {"selectionId": "component:c", "resolution": "UseCustom", "mergedContent": "Reviewed instructions"},
    ]

    result = call("review_starter_package_upgrade", {"sessionId": "session-1", "decisions": decisions})

    assert not result.isError
    assert fake.calls == [("review", "session-1", decisions)]
    assert "nothing in your agent has changed" in result.content[0].text


@pytest.mark.parametrize(
    "decision",
    [
        {"selectionId": "component:a", "resolution": "Merge"},
        {"selectionId": "", "resolution": "KeepMaker"},
        {"selectionId": "component:a", "resolution": "KeepMaker", "note": "extra"},
        {"selectionId": "component:a", "resolution": "UseCustom"},
        {"selectionId": "component:a", "resolution": "KeepMaker", "mergedContent": {"$kind": "AdaptiveDialog"}},
    ],
    ids=["unknown-resolution", "empty-selection", "extra-field", "custom-merge", "merged-content"],
)
def test_invalid_decisions_never_reach_the_service(fake: FakeService, decision: dict[str, Any]) -> None:
    with pytest.raises(ToolError):
        call("review_starter_package_upgrade", {"sessionId": "session-1", "decisions": [decision]})

    assert fake.calls == []


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("dismiss_starter_package_upgrade", {}, ("dismiss", False)),
        ("check_starter_package_upgrade", {}, ("reconcile",)),
        ("get_starter_package_upgrade", {"sessionId": "session-1"}, ("get", "session-1")),
    ],
)
def test_tools_map_to_one_service_call(
    fake: FakeService, tool: str, arguments: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    result = call(tool, arguments)

    assert not result.isError
    assert fake.calls == [expected]


@pytest.mark.parametrize("confirmed", [False, True])
def test_apply_maps_to_one_service_call_when_available(fake: FakeService, confirmed: bool) -> None:
    result = call("apply_starter_package_upgrade", {"reviewId": "review-1", "confirmed": confirmed}, mcp=with_apply())

    assert not result.isError
    assert fake.calls == [("apply", "review-1", confirmed)]


def test_apply_isnt_callable_while_unavailable(fake: FakeService) -> None:
    with pytest.raises(ToolError):
        call("apply_starter_package_upgrade", {"reviewId": "review-1", "confirmed": True})

    assert fake.calls == []


def test_upgrade_errors_become_structured_tool_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_service_instance", FakeService(UpgradeError("stale_preview", "Open it again.")))

    result = call("apply_starter_package_upgrade", {"reviewId": "review-1", "confirmed": True}, mcp=with_apply())

    assert result.isError
    assert result.structuredContent["error"]["code"] == "stale_preview"
    assert result.content[0].text.startswith("stale_preview: Open it again.")


def test_unexpected_failures_hide_details(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_service_instance", FakeService(RuntimeError("token=secret-value")))

    result = call("check_starter_package_upgrade")

    assert result.isError
    assert result.structuredContent["error"]["code"] == "internal_error"
    assert "secret-value" not in result.content[0].text


# ----- standalone binding ------------------------------------------------------


def test_private_data_directory_binds_once_without_workspace_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "state"
    bound: list[Path] = []

    class BoundService(FakeService):
        def __init__(self, kit_root: Path) -> None:
            super().__init__()
            bound.append(kit_root)

    monkeypatch.setattr(service_module, "UpgradeService", BoundService)

    call("get_starter_package_upgrade", {"sessionId": "session-1"})
    call("get_starter_package_upgrade", {"sessionId": "session-1"})

    assert bound == [root]


def test_unconnected_server_starts_outside_a_repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    connection = call("get_upgrade_connection")
    result = call("open_starter_package_upgrade")

    assert connection.structuredContent["status"] == "not_connected"
    assert result.isError
    assert result.structuredContent["error"]["code"] == "connection_required"


def test_connection_transport_errors_are_structured(monkeypatch: pytest.MonkeyPatch) -> None:
    from requests import ConnectionError

    def fail():
        raise ConnectionError("authorization=private")

    monkeypatch.setattr(server.ConnectionManager, "status", lambda self: fail())
    result = call("get_upgrade_connection")
    assert result.isError
    assert result.structuredContent["error"]["code"] == "connection_failed"
    assert "private" not in result.content[0].text
