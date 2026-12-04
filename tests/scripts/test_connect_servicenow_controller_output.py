"""Guard tests for the ServiceNow Connect controller output contract."""

from __future__ import annotations

from typing import Any

import pytest

import connect_servicenow_da as snow

PROFILES = ("hrsd", "itsm")


@pytest.fixture(autouse=True)
def _reset_profile(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(snow, "ACTIVE_AGENT_NAME", None)
    yield
    snow.configure_product_profile("hrsd")


def _output(result: dict[str, Any], command: str | None = None) -> dict[str, Any]:
    return snow._with_agent_rules(result, command, None)


def _card(header: str, options: list[str] | None = None, body: str = "") -> dict:
    card: dict[str, Any] = {
        "topic": "Agent choice",
        "header": header,
        "question": body or header,
        "allowFreeformInput": options is None,
    }
    if options is not None:
        card["options"] = [{"label": label} for label in options]
    return card


@pytest.mark.parametrize("profile", PROFILES)
def test_lead_in_without_wait_cue_auto_continues(profile: str) -> None:
    snow.configure_product_profile(profile)
    out = _output(
        {
            "status": "ready",
            "renderBlock": {
                "kind": "progress",
                "text": "We're checking whether your account can configure "
                "this agent before setup begins.",
            },
            "checkpoints": {"commands": [{"command": "python scripts/x.py check"}]},
        },
        "resume-handoff",
    )
    assert list(out)[:3] == ["chatMessage", "endTurn", "nextCommand"]
    assert out["endTurn"] is False
    assert "python scripts/x.py check" in out["nextCommand"]
    assert not snow.has_wait_cue(out["chatMessage"])


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize(
    "text",
    [
        "Return here and tell us you connected your ESS IT to the ServiceNow connection.",
        "Paste their reply here when you have it.",
        "Let us know what happened.",
        "Reply here once you are ready.",
        "Is the portal correct?",
    ],
)
def test_wait_cue_message_ends_turn_without_next_command(
    profile: str, text: str
) -> None:
    snow.configure_product_profile(profile)
    out = _output(
        {
            "status": "ready",
            "renderBlock": {"kind": "progress", "text": text},
            "action": {"actionDoc": "src/skills/connect/x/actions/next.md"},
        },
        "resume-handoff",
    )
    assert out["endTurn"] is True
    assert "nextCommand" not in out
    assert "afterReply" in out


def test_pending_card_title_is_the_question_sentence() -> None:
    out = _output(
        {
            "status": "input-required",
            "question": _card(
                "Should we continue with ESS IT?",
                options=["Yes", "No"],
                body="We'll use the saved setup for this agent.",
            ),
        },
        "resume-handoff",
    )
    card = out["pendingCard"]["askUserArguments"]
    assert "We'll use the saved setup" in out["chatMessage"]
    assert card["message"] == "Should we continue with ESS IT?"
    field = next(iter(card["requestedSchema"]["properties"].values()))
    assert "description" not in field
    assert field["title"] == "Should we continue with ESS IT?"
    assert out["endTurn"] is False
    assert "pendingCard" in out["nextCommand"]


@pytest.mark.parametrize(
    "labels",
    [["Yes", "No"]],
)
def test_option_labels_stay_short(labels: list[str]) -> None:
    arguments = snow.adapt_question_to_ask_user(
        _card("Should we continue?", options=labels)
    )["askUserArguments"]
    field = next(iter(arguments["requestedSchema"]["properties"].values()))
    shown = [item["title"] for item in field["oneOf"]]
    assert shown == labels
    assert all(len(label) <= 25 for label in shown)


@pytest.mark.parametrize("profile", PROFILES)
def test_agent_name_is_single_resolver(profile: str) -> None:
    snow.configure_product_profile(profile)
    snow._remember_agent_name({"agent": {"display_name": "ESS IT"}})
    assert snow._spec_agent_name() == "ESS IT"


def _assert_yes_no_or_freeform(card: dict[str, Any]) -> None:
    arguments = snow.adapt_question_to_ask_user(card)["askUserArguments"]
    for field in arguments["requestedSchema"]["properties"].values():
        assert "description" not in field
        assert [item["title"] for item in field["oneOf"]] == ["Yes", "No"]


def test_candidate_cards_are_yes_no_only() -> None:
    instance_card, choices = snow._instance_candidate_card(
        agent_label="ESS IT",
        candidate="example-dev",
        error_text="",
        is_last=False,
    )
    assert list(choices) == ["Yes", "No"]
    _assert_yes_no_or_freeform(instance_card)
    for entry in snow._credential_candidate_questions(
        [
            {"selectionKey": "k1", "label": "Connection A"},
            {"selectionKey": "k2", "label": "Connection B"},
        ]
    ):
        _assert_yes_no_or_freeform(entry["question"])
        assert entry["question"]["header"].endswith("?")


def test_agent_rules_pin_wait_and_card_behaviour() -> None:
    rules = " ".join(snow.AGENT_RULES)
    assert "endTurn is true" in rules
    assert "nextCommand" in rules
    assert "card title is the question itself" in rules
    assert "typed input card has no options" in rules


def test_typed_input_card_has_no_options_and_does_not_end_the_turn() -> None:
    question = snow._native_question(
        topic="Claim name",
        header="What claim name did your Entra administrator provide?",
        question="What claim name did your Entra administrator provide?",
        allow_freeform_input=True,
        as_card=True,
    )
    out = _output({"status": "input-required", "question": question})
    card = out["pendingCard"]["askUserArguments"]
    field = next(iter(card["requestedSchema"]["properties"].values()))
    assert out["endTurn"] is False
    assert field["type"] == "string"
    assert "oneOf" not in field
    assert field["title"] == question["header"]
    assert card["message"] == question["header"]


def test_free_text_question_without_card_flag_stays_plain_chat() -> None:
    question = snow._native_question(
        topic="Agent link",
        header="Paste the link to the agent.",
        question="Paste the link to the agent.",
        allow_freeform_input=True,
    )
    out = _output({"status": "input-required", "question": question})
    assert out["endTurn"] is True
    assert "pendingCard" not in out


def test_card_flag_requires_free_text() -> None:
    with pytest.raises(snow.ServiceNowConnectError):
        snow._native_question(
            topic="Choice",
            header="Pick one?",
            question="Pick one?",
            option_labels=["Yes", "No"],
            as_card=True,
        )


@pytest.mark.parametrize(
    ("label", "status", "moved_on", "expected"),
    [
        (None, None, True, "All milestones completed!"),
        ("Set the employee portal URL", "in-progress", True, "Moving on to Set the employee portal URL"),
        ("Set the employee portal URL", "needs-attention", True, "Set the employee portal URL needs attention"),
        ("Set the employee portal URL", "rechecking", True, "Checking Set the employee portal URL again"),
        ("Set the employee portal URL", "in-progress", False, snow._SETUP_LEAD),
    ],
)
def test_setup_lead_variants(
    label: str | None, status: str, moved_on: bool, expected: str
) -> None:
    assert snow._setup_lead(label, status, moved_on=moved_on) == expected