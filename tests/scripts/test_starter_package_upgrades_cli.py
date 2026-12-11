# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""The non-UI CLI for starter package upgrades."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from starter_package_upgrades import cli
from starter_package_upgrades.errors import UpgradeError


# ----- CLI -------------------------------------------------------------------


class FakeService:
    def __init__(self, view: dict[str, Any] | None = None, error: UpgradeError | None = None) -> None:
        self.view = view or {"sessionId": "a" * 32, "documents": []}
        self.error = error
        self.calls: list[tuple[str, Any]] = []

    def open(self) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        return dict(self.view)

    def review(self, session_id: str, decisions: Any) -> dict[str, Any]:
        self.calls.append(("review", (session_id, decisions)))
        return {"reviewId": "r" * 32}

    def apply(self, review_id: str, *, confirmed: bool) -> dict[str, Any]:
        self.calls.append(("apply", (review_id, confirmed)))
        return {"status": "applied"}

    def dismiss_attempt(self, *, confirmed: bool) -> dict[str, Any]:
        self.calls.append(("dismiss", confirmed))
        return {"status": "dismissed"}


@pytest.fixture
def kit_root(tmp_path: Path) -> Path:
    root = tmp_path / "state"
    root.mkdir()
    return root


def run_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def use_service(monkeypatch: pytest.MonkeyPatch, service: FakeService) -> None:
    monkeypatch.setattr(cli, "open_service", lambda _root, _account: service)


def test_open_without_connection_prints_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, output = run_cli(capsys, "--data-dir", str(tmp_path / "state"), "open")

    assert code == 1
    assert output["error"]["code"] == "connection_required"


def test_open_writes_editable_files_only_for_mergeable_conflicts(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    documents = [
        {"selectionId": "component:a", "kind": "topic", "schemaName": "ess.topic/A", "language": "yaml",
         "customAllowed": True, "maker": "maker: 1\r\n", "template": "template: 1\n"},
        {"selectionId": "component:b", "kind": "topic", "schemaName": "ess.topic:A", "language": "yaml",
         "customAllowed": True, "maker": "maker: 2\n", "template": None},
        {"selectionId": "component:c", "kind": "instructions", "schemaName": "ess.gpt", "language": "markdown",
         "customAllowed": False, "maker": "# Maker\n", "template": "# Template\n"},
    ]
    use_service(monkeypatch, FakeService({"sessionId": "a" * 32, "documents": documents}))

    code, output = run_cli(capsys, "--data-dir", str(kit_root), "open")

    assert code == 0
    prefix = Path(".local") / "starter-package-upgrades" / ("a" * 32)
    assert output["files"] == [
        {"selectionId": "component:a", "makerFile": str(prefix / "topic-ess.topic_A.maker.yaml"),
         "templateFile": str(prefix / "topic-ess.topic_A.template.yaml"),
         "mergedFile": str(prefix / "topic-ess.topic_A.merged.yaml")},
        {"selectionId": "component:b", "makerFile": str(prefix / "topic-ess.topic_A_.maker.yaml"),
         "mergedFile": str(prefix / "topic-ess.topic_A_.merged.yaml")},
    ]
    assert (kit_root / output["files"][0]["mergedFile"]).read_bytes() == b"maker: 1\r\n"


def test_review_reads_merged_files_relative_to_private_data(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = FakeService()
    use_service(monkeypatch, service)
    (kit_root / "merged.yaml").write_text("defaultValue: merged\n", encoding="utf-8")
    decisions = tmp_path / "decisions.json"
    decisions.write_text(json.dumps([
        {"selectionId": "a", "resolution": "KeepMaker"},
        {"selectionId": "b", "resolution": "UseCustom", "mergedFile": "merged.yaml"},
    ]), encoding="utf-8")

    code, _output = run_cli(capsys, "--data-dir", str(kit_root), "review", "--session-id", "s", "--decisions",
                            str(decisions))

    assert code == 0
    assert service.calls == [("review", ("s", [
        {"selectionId": "a", "resolution": "KeepMaker"},
        {"selectionId": "b", "resolution": "UseCustom", "mergedText": "defaultValue: merged\n"},
    ]))]


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"selectionId": "a"}),
        json.dumps(["a"]),
        json.dumps([{"selectionId": "a", "mergedFile": "m.yaml", "mergedText": "x"}]),
        json.dumps([{"selectionId": "a", "mergedFile": 3}]),
        json.dumps([{"selectionId": "a", "mergedFile": "missing.yaml"}]),
    ],
    ids=["not-json", "not-list", "not-object", "file-and-text", "file-not-string", "file-missing"],
)
def test_unreadable_decisions_are_reported_without_reviewing(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    service = FakeService()
    use_service(monkeypatch, service)
    decisions = tmp_path / "decisions.json"
    decisions.write_text(content, encoding="utf-8")

    code, output = run_cli(capsys, "--data-dir", str(kit_root), "review", "--session-id", "s", "--decisions",
                           str(decisions))

    assert (code, output["error"]["code"]) == (1, "invalid_decision")
    assert service.calls == []


def test_apply_and_dismiss_pass_confirmation_only_with_yes(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = FakeService()
    use_service(monkeypatch, service)

    run_cli(capsys, "--data-dir", str(kit_root), "apply", "--review-id", "r")
    run_cli(capsys, "--data-dir", str(kit_root), "apply", "--review-id", "r", "--yes")
    run_cli(capsys, "--data-dir", str(kit_root), "dismiss")

    assert service.calls == [("apply", ("r", False)), ("apply", ("r", True)), ("dismiss", False)]


def test_service_errors_print_json_and_keep_prompts_off_stdout(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Noisy(FakeService):
        def open(self) -> dict[str, Any]:
            print("Sign in at https://login.example/device")
            return super().open()

    use_service(monkeypatch, FakeService(error=UpgradeError("attempt_pending", "Check the result first.")))
    code, output = run_cli(capsys, "--data-dir", str(kit_root), "open")
    assert (code, output["error"]["code"]) == (1, "attempt_pending")

    use_service(monkeypatch, Noisy())
    assert cli.main(["--data-dir", str(kit_root), "open"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["sessionId"] == "a" * 32
    assert "Sign in" in captured.err


def test_environment_variable_selects_private_data(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    roots: list[Path] = []
    monkeypatch.setenv("ESS_UPGRADE_DATA_DIR", str(kit_root))
    monkeypatch.setattr(cli, "open_service", lambda root, _account: roots.append(root) or FakeService())

    assert cli.main(["open"]) == 0
    capsys.readouterr()
    assert roots == [kit_root]
