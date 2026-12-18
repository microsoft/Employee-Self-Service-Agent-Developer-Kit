# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""AI-drafted merged versions: prompts, checks and the GitHub Copilot SDK provider."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from starter_package_upgrades import suggestions
from starter_package_upgrades.contract import parse_preview
from starter_package_upgrades.documents import build_documents, public_document
from starter_package_upgrades.errors import UpgradeError
from tests.scripts.starter_package_upgrade_samples import (
    CAPABILITIES_ID,
    INSTRUCTIONS_ID,
    USER_NAME,
    VARIABLE_ID,
    live_components,
    people_search_preview,
)

TEMPLATE_URL = "https://hr.contoso.example/employee-help"


def document(selection_id: str) -> dict[str, Any]:
    built = build_documents(parse_preview(people_search_preview()), live_components())
    return next(item for item in built if item["selectionId"] == selection_id)


class Provider:
    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    async def suggest(self, prompt: str) -> suggestions.Draft:
        self.prompts.append(prompt)
        return suggestions.Draft(self.reply, account="maker-login")


def suggest(selection_id: str, reply: dict[str, Any]) -> dict[str, Any]:
    return asyncio.run(suggestions.suggest_merge(document(selection_id), Provider(reply)))


def reply(merged: str, **fields: Any) -> dict[str, Any]:
    return {"merged": merged, "rationale": "Took the new URL.",
            "unresolved": [], **fields}


def test_a_checked_draft_is_returned_for_the_maker_to_review() -> None:
    variable = document(VARIABLE_ID)
    view = public_document(variable)
    provider = Provider(reply(view["template"], unresolved=["", "Check it"]))

    draft = asyncio.run(suggestions.suggest_merge(variable, provider))

    assert draft == {
        "selectionId": VARIABLE_ID, "mergedContent": {**variable["makerContent"], "defaultValue": TEMPLATE_URL},
        "mergedText": view["template"],
        "rationale": "Took the new URL.", "unresolved": ["Check it"], "account": "maker-login", "model": None,
    }
    prompt = provider.prompts[0]
    assert "<maker_version>\n" + view["maker"] in prompt
    assert "<template_version>\n" + view["template"] in prompt
    assert "kind: EnvironmentVariableDefinition" in prompt and "$kind" not in prompt
    assert "Only displayName and defaultValue may differ" in prompt


@pytest.mark.parametrize(
    ("selection_id", "answer"),
    [
        (VARIABLE_ID, reply("kind: EnvironmentVariableDefinition\n  invalid: bad indent")),
        (VARIABLE_ID, {"merged": "{}", "unresolved": []}),
        (VARIABLE_ID, reply("kind: EnvironmentVariableDefinition\ndisplayName: x\nschemaName: other\ndefaultValue: x\ntype: String")),
        (CAPABILITIES_ID, reply("kind: GptCapabilities\nwebBrowsing: true\ncodeInterpreter: true")),
    ],
    ids=["not-yaml", "incomplete", "retargets-variable", "invents-capability"],
)
def test_drafts_that_wouldnt_pass_as_an_edit_are_refused(selection_id: str, answer: dict[str, Any]) -> None:
    with pytest.raises(UpgradeError) as raised:
        suggest(selection_id, answer)

    assert raised.value.code == "suggestion_invalid"


def test_structured_suggestions_use_the_editors_expression_text() -> None:
    text = "Welcome {System.User.DisplayName}!"
    result = suggest(INSTRUCTIONS_ID, reply(text))
    assert result["mergedText"] == text
    assert result["mergedContent"]["segments"][1] == USER_NAME


def test_oversized_items_are_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(suggestions, "MAX_SOURCE_CHARACTERS", 10)
    provider = Provider(reply("{}"))

    with pytest.raises(UpgradeError) as raised:
        asyncio.run(suggestions.suggest_merge(document(VARIABLE_ID), provider))

    assert raised.value.code == "suggestion_unavailable"
    assert provider.prompts == []


class FakeCopilot:
    """A stand-in for the GitHub Copilot SDK that records how it's driven."""

    def __init__(self, *, signed_in: bool = True, failure: Exception | None = None, content: Any = None) -> None:
        self.signed_in, self.failure, self.content = signed_in, failure, content
        self.calls: list[tuple[Any, ...]] = []

    def module(self) -> ModuleType:
        fake = self

        class Session:
            session_id = "session-1"

            async def send_and_wait(self, prompt: str, *, response_schema: Any, timeout: float) -> Any:
                fake.calls.append(("send", response_schema is suggestions.SCHEMA, timeout))
                if fake.failure is not None:
                    raise fake.failure
                return SimpleNamespace(data=SimpleNamespace(content=fake.content))

            async def disconnect(self) -> None:
                fake.calls.append(("disconnect",))

        class CopilotClient:
            def __init__(self, *, mode: str, runtime: Any) -> None:
                fake.calls.append(("client", mode, runtime))

            async def __aenter__(self) -> "CopilotClient":
                return self

            async def __aexit__(self, *_exc: Any) -> None:
                fake.calls.append(("stop",))

            async def get_auth_status(self) -> Any:
                return SimpleNamespace(is_authenticated=fake.signed_in, login="maker-login")

            async def create_session(self, **options: Any) -> Session:
                fake.calls.append(("session", options))
                return Session()

            async def delete_session(self, session_id: str) -> None:
                fake.calls.append(("delete", session_id))

        class RuntimeConnection:
            @staticmethod
            def for_default(*, base_directory: str) -> tuple[str, str]:
                return ("runtime", base_directory)

        module = ModuleType("copilot")
        module.CopilotClient, module.RuntimeConnection = CopilotClient, RuntimeConnection
        return module


def run_provider(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake: FakeCopilot) -> suggestions.Draft:
    monkeypatch.setitem(sys.modules, "copilot", fake.module())
    return asyncio.run(suggestions.CopilotSuggestions(tmp_path / "copilot", model="auto", timeout=5).suggest("Merge."))


def test_copilot_drafts_without_tools_as_the_maker_and_deletes_its_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    fake = FakeCopilot(content=json.dumps(reply("merged")))

    draft = run_provider(monkeypatch, tmp_path, fake)

    assert (draft.reply, draft.account, draft.model) == (reply("merged"), "maker-login", "auto")
    session = next(call[1] for call in fake.calls if call[0] == "session")
    assert session["tools"] == {"available_tools": []}
    assert (session["model"], session["system_message"]["content"]) == ("auto", suggestions.SYSTEM_MESSAGE)
    assert fake.calls[0] == ("client", "empty", ("runtime", str(tmp_path / "copilot")))
    assert [call[0] for call in fake.calls[2:]] == ["send", "disconnect", "delete", "stop"]
    assert fake.calls[2] == ("send", True, 5)


@pytest.mark.parametrize(
    ("fake", "code"),
    [
        (FakeCopilot(signed_in=False), "suggestion_sign_in_required"),
        (FakeCopilot(failure=TimeoutError()), "suggestion_timeout"),
        (FakeCopilot(failure=RuntimeError("token=secret")), "suggestion_failed"),
        (FakeCopilot(content="not json"), "suggestion_invalid"),
    ],
    ids=["signed-out", "timeout", "failure", "unreadable"],
)
def test_copilot_problems_become_maker_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake: FakeCopilot, code: str,
) -> None:
    with pytest.raises(UpgradeError) as raised:
        run_provider(monkeypatch, tmp_path, fake)

    assert raised.value.code == code
    assert "secret" not in str(raised.value)
    if code != "suggestion_sign_in_required":
        assert ("delete", "session-1") in fake.calls
