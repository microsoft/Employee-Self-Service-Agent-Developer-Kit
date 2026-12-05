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
from types import SimpleNamespace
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
    "open_starter_package_upgrade": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "get_starter_package_upgrade": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    "review_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    "apply_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False},
    "check_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    "dismiss_starter_package_upgrade": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
}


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
        return {"reviewId": "review-1", "expiresInSeconds": 600}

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
def unbound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_service_instance", None)
    monkeypatch.delenv(server.kit.KIT_ROOT_ENV, raising=False)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    monkeypatch.setattr(server, "_service_instance", service)
    return service


def call(tool: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
    result = asyncio.run(server.mcp.call_tool(tool, arguments or {}))
    assert isinstance(result, CallToolResult)
    return result


def make_kit(path: Path) -> Path:
    (path / "scripts").mkdir(parents=True)
    (path / "scripts" / "setup_existing_da.py").write_text("", encoding="utf-8")
    (path / "src" / "skills").mkdir(parents=True)
    return path.resolve()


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


def test_apply_and_dismiss_default_to_unconfirmed() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}

    for name in ("apply_starter_package_upgrade", "dismiss_starter_package_upgrade"):
        assert tools[name].inputSchema["properties"]["confirmed"]["default"] is False


def test_review_app_resource_is_an_offline_mcp_app() -> None:
    resources = [r for r in asyncio.run(server.mcp.list_resources()) if str(r.uri) == server.APP_RESOURCE_URI]

    assert len(resources) == 1
    assert resources[0].mimeType == "text/html;profile=mcp-app"
    assert resources[0].meta["ui"]["csp"] == {"resourceDomains": [], "connectDomains": []}

    contents = list(asyncio.run(server.mcp.read_resource(server.APP_RESOURCE_URI)))
    html = contents[0].content
    assert contents[0].mime_type == "text/html;profile=mcp-app"
    assert html.startswith("<!doctype html>")
    assert "<script src=" not in html
    assert '<link rel="stylesheet"' not in html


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


def test_review_passes_decisions_without_unset_fields(fake: FakeService) -> None:
    decisions = [
        {"selectionId": "component:a", "resolution": "KeepMaker"},
        {"selectionId": "component:b", "resolution": "TakeTemplate"},
        {"selectionId": "component:c", "resolution": "UseCustom", "mergedText": "kind: AdaptiveDialog\n"},
    ]

    result = call("review_starter_package_upgrade", {"sessionId": "session-1", "decisions": decisions})

    assert not result.isError
    assert fake.calls == [("review", "session-1", decisions)]
    assert "expires in 600 seconds" in result.content[0].text


@pytest.mark.parametrize(
    "decision",
    [
        {"selectionId": "component:a", "resolution": "Merge"},
        {"selectionId": "", "resolution": "KeepMaker"},
        {"selectionId": "component:a", "resolution": "KeepMaker", "note": "extra"},
        {"selectionId": "component:a", "resolution": "UseCustom", "mergedText": "x" * (server.MAX_MERGED_TEXT + 1)},
    ],
    ids=["unknown-resolution", "empty-selection", "extra-field", "oversized-merge"],
)
def test_invalid_decisions_never_reach_the_service(fake: FakeService, decision: dict[str, Any]) -> None:
    with pytest.raises(ToolError):
        call("review_starter_package_upgrade", {"sessionId": "session-1", "decisions": [decision]})

    assert fake.calls == []


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("apply_starter_package_upgrade", {"reviewId": "review-1"}, ("apply", "review-1", False)),
        ("apply_starter_package_upgrade", {"reviewId": "review-1", "confirmed": True}, ("apply", "review-1", True)),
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


def test_upgrade_errors_become_structured_tool_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_service_instance", FakeService(UpgradeError("stale_preview", "Open it again.")))

    result = call("apply_starter_package_upgrade", {"reviewId": "review-1", "confirmed": True})

    assert result.isError
    assert result.structuredContent["error"]["code"] == "stale_preview"
    assert result.content[0].text.startswith("stale_preview: Open it again.")


def test_unexpected_failures_hide_details(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_service_instance", FakeService(RuntimeError("token=secret-value")))

    result = call("check_starter_package_upgrade")

    assert result.isError
    assert result.structuredContent["error"]["code"] == "internal_error"
    assert "secret-value" not in result.content[0].text


# ----- workspace binding -------------------------------------------------------


def test_configured_kit_binds_once_without_asking_for_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = make_kit(tmp_path / "kit")
    monkeypatch.setenv(server.kit.KIT_ROOT_ENV, str(root))
    bound: list[Path] = []

    class BoundService(FakeService):
        def __init__(self, kit_root: Path) -> None:
            super().__init__()
            bound.append(kit_root)

    async def no_roots() -> list[Path]:
        pytest.fail("roots must not be requested when the kit is configured")

    monkeypatch.setattr(server, "_client_roots", no_roots)
    monkeypatch.setattr(server.kit, "use_kit_helpers", lambda kit_root: None)
    monkeypatch.setattr(server.kit, "check_kit_helpers", lambda: None)
    monkeypatch.setattr(service_module, "UpgradeService", BoundService)

    call("get_starter_package_upgrade", {"sessionId": "session-1"})
    call("get_starter_package_upgrade", {"sessionId": "session-1"})

    assert bound == [root]


@pytest.mark.parametrize("kit_roots", [0, 2], ids=["no-kit", "two-kits"])
def test_bundled_server_needs_exactly_one_kit_among_client_roots(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kit_roots: int
) -> None:
    roots = [make_kit(tmp_path / f"kit{index}") for index in range(kit_roots)] or [tmp_path]

    async def client_roots() -> list[Path]:
        return roots

    monkeypatch.setattr(server, "BUNDLED", True)
    monkeypatch.setattr(server, "_client_roots", client_roots)
    monkeypatch.chdir(tmp_path)

    result = call("open_starter_package_upgrade")

    assert result.isError
    assert result.structuredContent["error"]["code"] == "workspace_required"
    assert server._service_instance is None


def test_client_roots_are_read_only_when_the_client_supports_them(monkeypatch: pytest.MonkeyPatch) -> None:
    listed: list[bool] = []

    async def list_roots() -> Any:
        listed.append(True)
        return SimpleNamespace(
            roots=[SimpleNamespace(uri="file:///C:/kit"), SimpleNamespace(uri="https://example.com/kit")]
        )

    def context(supported: bool) -> Any:
        session = SimpleNamespace(check_client_capability=lambda capability: supported, list_roots=list_roots)
        return lambda: SimpleNamespace(session=session)

    monkeypatch.setattr(server.mcp, "get_context", context(False))
    assert asyncio.run(server._client_roots()) == []
    assert listed == []

    monkeypatch.setattr(server.mcp, "get_context", context(True))
    assert asyncio.run(server._client_roots()) == [server.kit.path_from_file_uri("file:///C:/kit")]


def test_client_roots_failures_fall_back_to_other_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    async def list_roots() -> Any:
        raise RuntimeError("client went away")

    session = SimpleNamespace(check_client_capability=lambda capability: True, list_roots=list_roots)
    monkeypatch.setattr(server.mcp, "get_context", lambda: SimpleNamespace(session=session))

    assert asyncio.run(server._client_roots()) == []
