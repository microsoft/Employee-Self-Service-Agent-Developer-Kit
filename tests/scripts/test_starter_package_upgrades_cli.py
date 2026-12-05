# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Kit binding and the non-UI CLI for starter package upgrades."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import pytest

from starter_package_upgrades import cli, kit
from starter_package_upgrades.errors import UpgradeError


def make_kit(path: Path) -> Path:
    (path / "scripts").mkdir(parents=True)
    (path / "scripts" / "setup_existing_da.py").write_text("", encoding="utf-8")
    (path / "src" / "skills").mkdir(parents=True)
    return path.resolve()


def error_code(call: Any, *args: Any, **kwargs: Any) -> str:
    with pytest.raises(UpgradeError) as raised:
        call(*args, **kwargs)
    return raised.value.code


# ----- kit resolution -------------------------------------------------------


def test_configured_kit_wins_and_accepts_a_repository_checkout(tmp_path: Path) -> None:
    kit_root = make_kit(tmp_path / "repo" / "solutions" / "ess-maker-skills")
    other = make_kit(tmp_path / "other")

    assert kit.resolve_kit_root(str(tmp_path / "repo"), preferred=other, roots=[other], cwd=other) == kit_root


def test_configured_path_that_is_not_a_kit_never_falls_back(tmp_path: Path) -> None:
    fallback = make_kit(tmp_path / "kit")

    assert error_code(kit.resolve_kit_root, tmp_path / "empty", preferred=fallback, cwd=fallback) == "workspace_required"


def test_preferred_kit_then_a_single_client_root_then_cwd(tmp_path: Path) -> None:
    preferred = make_kit(tmp_path / "preferred")
    root = make_kit(tmp_path / "root")
    cwd = make_kit(tmp_path / "cwd")

    assert kit.resolve_kit_root("  ", preferred=preferred, roots=[root], cwd=cwd) == preferred
    assert kit.resolve_kit_root(None, preferred=tmp_path, roots=[tmp_path, root, root], cwd=cwd) == root
    assert kit.resolve_kit_root(None, roots=[tmp_path], cwd=cwd) == cwd


def test_several_open_kits_are_ambiguous(tmp_path: Path) -> None:
    first = make_kit(tmp_path / "a")
    second = make_kit(tmp_path / "b")

    assert error_code(kit.resolve_kit_root, None, roots=[first, second], cwd=first) == "workspace_required"


def test_no_kit_anywhere_is_reported(tmp_path: Path) -> None:
    assert error_code(kit.resolve_kit_root, None, roots=[tmp_path], cwd=tmp_path) == "workspace_required"


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("file:///C:/Users/maker/ESS%20Kit", Path("C:/Users/maker/ESS Kit")),
        ("file:///home/maker/kit", Path("/home/maker/kit")),
        ("file://localhost/home/maker/kit", Path("/home/maker/kit")),
        ("file://server/share/kit", Path("//server/share/kit")),
        ("https://example.com/kit", None),
        ("file://", None),
    ],
)
def test_client_root_uris_become_paths(uri: str, expected: Path | None) -> None:
    assert kit.path_from_file_uri(uri) == expected


def test_kit_helpers_in_this_repository_are_compatible() -> None:
    kit.check_kit_helpers()


def test_older_kit_without_required_helpers_is_incompatible(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "older_helpers.py").write_text("present = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(kit, "REQUIRED_HELPERS", {"older_helpers": ("present", "missing"), "absent_helpers": ()})

    try:
        with pytest.raises(UpgradeError) as raised:
            kit.check_kit_helpers()
    finally:
        sys.modules.pop("older_helpers", None)

    assert raised.value.code == "kit_incompatible"
    assert raised.value.details == {"missing": ["older_helpers.missing", "absent_helpers"]}


def test_missing_python_package_is_named(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "needs_package.py").write_text("import ess_not_installed_package\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(kit, "REQUIRED_HELPERS", {"needs_package": ()})

    with pytest.raises(UpgradeError) as raised:
        kit.check_kit_helpers()

    assert raised.value.code == "dependencies_missing"
    assert raised.value.details == {"package": "ess_not_installed_package"}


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
    return make_kit(tmp_path / "kit")


def run_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def use_service(monkeypatch: pytest.MonkeyPatch, service: FakeService) -> None:
    monkeypatch.setattr(cli, "open_service", lambda _root, _account: service)


def test_bad_kit_root_prints_an_error_and_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, output = run_cli(capsys, "--kit-root", str(tmp_path / "nowhere"), "open")

    assert code == 1
    assert output["error"]["code"] == "workspace_required"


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

    code, output = run_cli(capsys, "--kit-root", str(kit_root), "open")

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


def test_review_reads_merged_files_relative_to_the_kit(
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

    code, _output = run_cli(capsys, "--kit-root", str(kit_root), "review", "--session-id", "s", "--decisions",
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

    code, output = run_cli(capsys, "--kit-root", str(kit_root), "review", "--session-id", "s", "--decisions",
                           str(decisions))

    assert (code, output["error"]["code"]) == (1, "invalid_decision")
    assert service.calls == []


def test_apply_and_dismiss_pass_confirmation_only_with_yes(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = FakeService()
    use_service(monkeypatch, service)

    run_cli(capsys, "--kit-root", str(kit_root), "apply", "--review-id", "r")
    run_cli(capsys, "--kit-root", str(kit_root), "apply", "--review-id", "r", "--yes")
    run_cli(capsys, "--kit-root", str(kit_root), "dismiss")

    assert service.calls == [("apply", ("r", False)), ("apply", ("r", True)), ("dismiss", False)]


def test_service_errors_print_json_and_keep_prompts_off_stdout(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Noisy(FakeService):
        def open(self) -> dict[str, Any]:
            print("Sign in at https://login.example/device")
            return super().open()

    use_service(monkeypatch, FakeService(error=UpgradeError("attempt_pending", "Check the result first.")))
    code, output = run_cli(capsys, "--kit-root", str(kit_root), "open")
    assert (code, output["error"]["code"]) == (1, "attempt_pending")

    use_service(monkeypatch, Noisy())
    assert cli.main(["--kit-root", str(kit_root), "open"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["sessionId"] == "a" * 32
    assert "Sign in" in captured.err


def test_environment_variable_selects_the_kit(
    monkeypatch: pytest.MonkeyPatch, kit_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    roots: list[Path] = []
    monkeypatch.setenv(kit.KIT_ROOT_ENV, str(kit_root))
    monkeypatch.setattr(cli, "open_service", lambda root, _account: roots.append(root) or FakeService())

    assert cli.main(["open"]) == 0
    capsys.readouterr()
    assert roots == [kit_root]
