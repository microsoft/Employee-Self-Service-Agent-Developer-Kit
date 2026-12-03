# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

import json
import re
from pathlib import Path

import pytest


_ROOT = Path(__file__).resolve().parents[2]
_SOLUTION = _ROOT / "solutions" / "ess-maker-skills"


def test_test_and_prod_realm_surface_is_not_advertised() -> None:
    chooser = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da"
        / "SKILL.md"
    ).read_text(encoding="utf-8")
    for parked_command in (
        "validation-realm-handoff",
        "validate-realm",
        "record-realm-deployment",
        "record-realm-runtime-plan",
        "record-realm-binding",
        "record-realm-test",
    ):
        assert parked_command not in chooser


def test_connect_reuses_setup_python_launcher_without_creating_environment() -> None:
    prompt = " ".join(
        (_SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md")
        .read_text(encoding="utf-8")
        .split()
    )
    runner = " ".join(
        (
            _SOLUTION
            / "src"
            / "skills"
            / "connect"
            / "shared"
            / "lifecycle-runner.md"
        )
        .read_text(encoding="utf-8")
        .split()
    )

    assert "**Python runtime.**" in prompt
    assert "`configurePythonEnvironment`" in prompt
    assert "reuse that exact launcher" in prompt
    assert prompt.index("**Python runtime.**") < prompt.index("python scripts/")
    assert "**Python runtime:**" in runner
    assert "never create an environment" in runner


def test_servicenow_connect_entry_files_gate_progress_rendering() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    gated_files = (
        skills / "servicenow" / "entry.md",
        skills / "servicenow-da-hrsd" / "SKILL.md",
        skills / "servicenow-da-itsm" / "SKILL.md",
        skills / "shared" / "lifecycle-runner.md",
    )
    for path in gated_files:
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "**STOP — render before acting.**" in text, path.name
        assert (
            "your very next assistant message — before any other tool call — "
            "must contain `renderBlock.text` verbatim"
        ) in text, path.name
        assert "`resume-handoff` or `record-checkpoint-results`" in text, (
            path.name
        )
        assert "the only renderable field" in text, path.name
        assert "never add a Check/Status table" in text, path.name
        assert "`progress.checklistText`" not in text, path.name
        assert "`progress.currentPhase.startText`" not in text, path.name
        assert 'write "render the plan" instead' in text, path.name


def test_servicenow_connect_docs_suppress_flightcheck_health_table() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    runner = " ".join(
        (skills / "shared" / "lifecycle-runner.md")
        .read_text(encoding="utf-8")
        .split()
    )
    updater = " ".join(
        (skills / "shared" / "checklist-updater.md")
        .read_text(encoding="utf-8")
        .replace("> ", "")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md")
        .read_text(encoding="utf-8")
        .split()
    )

    assert "**ServiceNow exception — no FlightCheck health display.**" in runner
    assert "never render a `| Check | Status |` table" in runner
    assert "Other providers keep U.0/U.0a unchanged." in runner
    assert "**ServiceNow exception.**" in updater
    assert "never render the U.0 table" in updater
    assert "never render a FlightCheck-style `| Check | Status |` table" in prompt

    skills = _SOLUTION / "src" / "skills" / "connect"
    entry_files = (
        skills / "servicenow" / "entry.md",
        skills / "servicenow-da-hrsd" / "SKILL.md",
        skills / "servicenow-da-itsm" / "SKILL.md",
    )
    for path in entry_files:
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "**Hard rules.** Read `src/skills/connect/shared/lifecycle-runner.md` before the first action." in text, path.name
        assert "emit `renderBlock.text` verbatim as an assistant message" in text, path.name
        assert "Never edit `lifecycle.json` by hand" in text, path.name
        assert "`record-checkpoint-results`" in text, path.name
        assert (
            "launcher resolved by `/setup` (`py -3`, `python3`, then `python`), "
            "never assuming bare `python`"
        ) in text, path.name

    runner = " ".join(
        (skills / "shared" / "lifecycle-runner.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "emit `renderBlock.text` verbatim" in runner
    assert "never assuming bare `python`" in runner
    assert "**Provider-recorded results.**" in runner
    assert "- `stop-tampered` —" in runner
    assert "`agentRules` array" in runner
    assert "record-checkpoint-results --phase {PHASE_ID}" in runner
    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        contract = json.loads(
            (skills / provider / "contract.json").read_text(encoding="utf-8")
        )
        assert contract["checkpointRecording"] == "provider-command-v1"


def test_connect_prompt_keeps_only_a_servicenow_routing_line() -> None:
    prompt_path = _SOLUTION / ".github" / "prompts" / "connect.prompt.md"
    lines = prompt_path.read_text(encoding="utf-8").splitlines()
    servicenow_lines = [line for line in lines if "servicenow" in line.casefold()]

    assert len(servicenow_lines) == 1
    routing = servicenow_lines[0]
    assert "src/skills/connect/servicenow/entry.md" in routing
    assert "read first" in routing.casefold()
    assert "before any action" in routing
    assert lines.index(routing) < next(
        index
        for index, line in enumerate(lines)
        if line.startswith("**Entry routing comes first.**")
    )
    text = "\n".join(lines)
    for moved in (
        "resume-handoff",
        "renderBlock",
        "record-checkpoint-results",
        "lifecycle.json",
        "adapt-question",
        "STOP",
        "Hard rules",
        "Python runtime",
    ):
        assert moved not in text, moved
    assert len(lines) <= 62


def test_servicenow_connect_hands_off_to_setup_automatically() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    entry = " ".join(
        (skills / "servicenow" / "entry.md").read_text(encoding="utf-8").split()
    )
    chooser = " ".join(
        (skills / "servicenow-da" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )

    assert (
        "Before we can connect ServiceNow, we need to finish basic ADK "
        "setup. We'll complete that first, then return to the ServiceNow "
        "connection."
    ) in entry
    assert "I'll prepare your agent workspace first" not in entry
    assert "workspaceEnvironmentDiffers: true" in entry
    assert "Shared workspace choices" in entry
    assert "completion summary and post-setup choices are not shown" in entry
    assert "`environment.display_name`" in entry
    assert "**Prepare the workspace for an integration**" in entry
    assert "Do not ask the maker to type `/setup`" in entry
    assert "We'll continue with **{AGENT_NAME}**" in entry
    assert "Offer only **Choose a different agent**" in entry
    assert (
        "Setup for **{AGENT_NAME}** didn't finish: {REASON}. ServiceNow "
        "wasn't connected, and nothing was changed. Please fix that first. "
        "When you're ready, just tell me to finish setup and connect "
        "ServiceNow, and I'll pick up from here."
    ) in entry
    assert (
        "Setup for **{AGENT_NAME}** didn't finish: setup was cancelled. "
        "ServiceNow wasn't connected, and nothing was changed. When you're "
        "ready, just tell me to finish setup and connect ServiceNow, and "
        "I'll pick up from here."
    ) in entry
    assert entry.count("Please fix that first.") == 1
    assert "without requiring `/setup`" in entry
    assert "do not tell the maker to type `/setup`" in entry
    assert "Run `/setup` when you are ready" not in entry
    assert "Run `/setup` when you are ready" not in chooser
    assert "does not authorize setup" not in entry
    assert "show the returned typed `/setup` handoff and stop" not in chooser
    assert "automatic Setup handoff" in chooser


def test_servicenow_connect_does_not_ask_the_maker_for_a_tenant_id() -> None:
    connect = _SOLUTION / "src" / "skills" / "connect"
    entry = (connect / "servicenow" / "entry.md").read_text(encoding="utf-8")
    messages = entry.split("## Clarification and recovery Messages", 1)[
        1
    ].split("## ServiceNow rules", 1)[0]
    assert "tenant ID" not in " ".join(messages.split())
    realms = (connect / "servicenow" / "realms.md").read_text(
        encoding="utf-8"
    )
    assert "changed Client ID or custom claim name that applies" in realms
    assert "Client ID, tenant ID" not in realms
    for profile in ("hrsd", "itsm"):
        guide = (
            connect
            / f"servicenow-da-{profile}"
            / "actions"
            / "guide-servicenow-oidc.md"
        ).read_text(encoding="utf-8")
        assert "confirmed Client ID and User Claim already locked" in guide
        assert "tenant ID, and User Claim" not in guide
    shared = connect / "shared" / "runtime-instructions"
    assert "tenant ID" not in (
        shared / "entra-administrator.md"
    ).read_text(encoding="utf-8")
    snow_admin = (shared / "servicenow-administrator.md").read_text(
        encoding="utf-8"
    )
    assert "tenant ID `<tenant ID>`" not in snow_admin
    assert "login.microsoftonline.com/<tenant ID>/.well-known" in snow_admin


def test_servicenow_connect_entry_has_custom_claim_and_knowledge_messages() -> None:
    raw = (
        _SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md"
    ).read_text(encoding="utf-8")
    section = raw.split("## Clarification and recovery Messages", 1)[1].split(
        "## ServiceNow rules", 1
    )[0]
    normalized = " ".join(section.split())

    for message in (
        # S4 E: claim name omitted, two names, name without completion.
        "Next, we need the **exact claim name** your Entra administrator "
        "configured for ServiceNow to use.",
        "Ask your Entra administrator for that name, or paste the rest of "
        "their non-sensitive reply. You don't need to resend the Client ID.",
        "The reply contains two claim names, and we can't tell which one the "
        "app emits for this setup.",
        "We have the claim name `{CLAIM_NAME}`. Ask your Entra administrator "
        "to confirm that its setup is complete, including the appropriate "
        "format and populated source attribute for every intended employee",
        # S4 G, H, I.
        "The custom-claim setup is paused until the identifiers are "
        "populated for the intended employees.",
        "You don't need to send an employee list or anyone's identifier here.",
        "The claim setup isn't ready yet.",
        "Ask your Entra administrator to review the format guidance in Part "
        "4 of their message and confirm the completed claim setup.",
        "Ask your Entra administrator to review the error using the "
        "claim-customization guidance in Part 4 of their message.",
        "Don't send tokens, signing keys, or certificate material here.",
        # S4 K, M, N.
        "The administrator replies name different claims: Entra confirmed "
        "`{ENTRA_CLAIM}`, while ServiceNow reported `{SERVICENOW_CLAIM}`.",
        "We're waiting for your Entra administrator's confirmation of the "
        "configured claim.",
        "Then, bring back your Entra administrator's confirmation that the "
        "custom-claim setup is complete and its exact configured name.",
        "The connection's **Resource URI** is set to `{CLAIM_NAME}`. That "
        "field needs the Entra app's **Client ID**, not the claim name.",
        "If it is shared, select or create a separate supported ESS "
        "connection for this agent rather than changing the shared "
        "connection.",
        # S3 Knowledge-only exit, E, I, K.
        "We can connect Employee Self-Service HR or IT to ServiceNow, but we "
        "can't configure the ServiceNow Knowledge connector.",
        "[ServiceNow Knowledge connector guidance]"
        "(https://learn.microsoft.com/en-us/microsoftsearch/"
        "servicenow-knowledge-connector)",
        "Ask your ServiceNow administrator to confirm that the configuration "
        "is saved and supports ESS, and name its **User Claim** and **User "
        "Field**.",
        "Ask your ServiceNow administrator which **User Claim** and **User "
        "Field** they confirmed for ESS. Send those values here.",
        "We won't carry forward confirmation tied to the earlier Client ID.",
        "That is the Knowledge connector, not the ServiceNow connection used "
        "by **{AGENT_NAME}**.",
        "Leave the Knowledge connector unchanged.",
        "You can select that existing ESS ServiceNow connection instead of "
        "creating a duplicate.",
        "ServiceNow Knowledge wasn't retested.",
    ):
        assert message in normalized, message

    for guardrail in (
        "never guess a name from the phrase",
        "Never infer `email` or **Email**",
        "never reuse the old metadata URL",
        "Never add it when Knowledge was not mentioned",
        "Never delete or silently replace a shared connection",
    ):
        assert guardrail in normalized, guardrail

    messages = [
        block.split("**End message.**", 1)[0]
        for block in section.split("**Message:**")[1:]
    ]
    assert len(messages) >= 25
    for message in messages:
        for technical in (
            "--",
            "scripts/",
            "python ",
            "connectionId",
            "Current task",
            "Where and how",
            "Expected nonsecret evidence",
            "Completion boundary",
        ):
            assert technical not in message, (technical, message)
    assert "\u2019" not in raw


@pytest.mark.parametrize("profile_key", ("hrsd", "itsm"))
def test_servicenow_entra_guide_reads_claim_from_reply_not_upfront(
    profile_key: str,
) -> None:
    guide = " ".join(
        (
            _SOLUTION
            / "src"
            / "skills"
            / "connect"
            / f"servicenow-da-{profile_key}"
            / "actions"
            / "guide-entra-registration.md"
        )
        .read_text(encoding="utf-8")
        .split()
    )

    assert "Do not ask the maker for the claim up front" in guide
    assert "Never guess a name from a phrase" in guide
    assert "never accept `aud`" in guide
    assert "Selected User Claim" not in guide
    assert "Clarification and recovery Messages" in guide


def test_servicenow_connect_guides_require_the_opening_verbatim() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    for path in (
        skills / "servicenow" / "entry.md",
        skills / "servicenow-da-hrsd" / "SKILL.md",
        skills / "servicenow-da-itsm" / "SKILL.md",
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert (
            "At the start of a fresh run `renderBlock.text` begins with the "
            "connection opening"
        ) in text, path.name
        assert (
            "emit it verbatim as part of the same message, and never write "
            "your own opening or repeat it later"
        ) in text, path.name


def test_servicenow_only_runner_rules_live_in_entry_not_shared_runner() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    entry = " ".join(
        (skills / "servicenow" / "entry.md").read_text(encoding="utf-8").split()
    )
    section = entry.split("## ServiceNow additions to the shared runner", 1)[
        1
    ].split("## Parse the handoff", 1)[0]
    for phrase in (
        "the **Yes** answer to the availability question asked at the start of "
        "that group is also the role attestation for every mutating phase in it",
        "`roleAttestations.{requiredRole}` in the same write as the group "
        "acknowledgement",
        "so those phases never show a role question",
        "rerun `resume-handoff` so the phase-start question is asked first",
        "A **No** answer records nothing and mutates nothing",
        "Render `ordinaryReply.text` verbatim",
        "maker-facing wording only",
        "never renders the target, responsible role, runbook path",
        "closing sentence states what the Maker-reported Test pane result "
        "does and does not cover",
    ):
        assert phrase in section, phrase

    for name in ("lifecycle-runner.md", "lifecycle-contract-schema.md"):
        shared = (skills / "shared" / name).read_text(encoding="utf-8")
        assert "Exception for DA ServiceNow" not in shared, name
        assert "item 7" not in shared, name
        assert "maker-facing wording only" not in shared, name
        assert "closing sentence states" not in shared, name


def test_servicenow_connect_guides_require_the_test_ready_message_verbatim() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    for path in (
        skills / "servicenow" / "entry.md",
        skills / "servicenow-da-hrsd" / "SKILL.md",
        skills / "servicenow-da-itsm" / "SKILL.md",
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert (
            "The Test-pane ready message in the current-task lead-in is "
            "controller-built: show it verbatim and never reword it"
        ) in text, path.name
        assert (
            "when `record-test --result untested` or `--result empty` "
            "returns `message`, show that `message` verbatim (for `empty`, "
            "nothing is recorded and the Test step stays open; ask the "
            "result question again) and never claim the integration works"
        ) in text, path.name


def test_servicenow_connect_entry_has_unclear_administrator_return_messages() -> None:
    raw = (
        _SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md"
    ).read_text(encoding="utf-8")
    section = raw.split("## Clarification and recovery Messages", 1)[1].split(
        "## ServiceNow rules", 1
    )[0]
    normalized = " ".join(section.split())

    for message in (
        "Thanks. Please ask your ServiceNow administrator to confirm that "
        "the configuration is saved and name both the **User Claim** and "
        "**User Field**.",
        "That will clarify which settings identify the signed-in employee.",
        "We have the saved-configuration confirmation and User Claim "
        "`{CLAIM_NAME}`. Ask your administrator which **User Field** they "
        "selected.",
        "Send that value on its own.",
    ):
        assert message in normalized
    assert normalized.index("Unclear ServiceNow administrator return") < (
        normalized.index('Administrator says only "already working"')
    )


def test_servicenow_connect_entry_has_flow_clarification_messages() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    raw = (skills / "servicenow" / "entry.md").read_text(encoding="utf-8")
    entry = " ".join(raw.split())
    chooser = " ".join(
        (skills / "servicenow-da" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )

    for message in (
        "The selected agent isn't supported.",
        "Select Employee Self-Service HR or IT to continue.",
        "Your account doesn't have the required access to configure "
        "**{AGENT_NAME} in {ENVIRONMENT_NAME}**.",
        "Ask a maker with the Environment Maker role and permission to edit "
        "this agent to run `/connect servicenow` using their own account.",
        "We couldn't verify whether your account can configure "
        "**{AGENT_NAME} in {ENVIRONMENT_NAME}**. Setup is paused; this "
        "doesn't mean your access was denied.",
        "Retry the permission check to continue.",
        "HR setup is waiting for your ServiceNow administrator to confirm "
        "that the HR Service Delivery Core plugin is installed and active.",
        "You won't need to restart.",
        "We're waiting for your ServiceNow administrator's "
        "saved-configuration confirmation, User Claim, and User Field.",
        "We're continuing the ServiceNow setup for **{AGENT_NAME} in "
        "{ENVIRONMENT_NAME}**.",
        "We're rechecking your permission to configure this agent before we "
        "continue. Next, we'll need your ServiceNow administrator's reply.",
        "Paste their non-sensitive saved-configuration confirmation, User "
        "Claim, and User Field—or send those items individually. Don't "
        "include employee identifiers or secrets.",
        "means they want to continue; never ask a Yes/No question to "
        "confirm it.",
        "The reply contains more than one Client ID. Ask your Entra "
        "administrator which **Client ID** ServiceNow should use.",
        "We need the Entra administrator to confirm the custom claim before "
        "ServiceNow can use it to identify employees.",
        "Ask them to complete the custom-claim work in Part 4 of their "
        "instructions.",
        "Then ask your ServiceNow administrator to confirm that the supported "
        "configuration is saved, with the matching User Claim and User Field. "
        "Don't send employee identifiers or secrets.",
        "We'll keep the Client ID already supplied.",
        "show the following Message verbatim as the whole reply",
        "ask only for the missing ones",
        "Send the reported conflict to your Entra and ServiceNow "
        "administrators.",
        "We won't change that configuration or troubleshoot the conflict.",
    ):
        assert message in entry, message
    assert "unsupported-agent" in entry
    assert "unsupported-agent" in chooser
    assert "\u2019" not in raw
    section = raw.split("## Clarification and recovery Messages", 1)[1].split(
        "## Fresh ServiceNow execution boundary", 1
    )[0]
    for heading in (
        "Current task",
        "Where and how",
        "Expected nonsecret evidence",
        "Completion boundary",
    ):
        assert heading not in section, heading


def test_servicenow_connect_confirms_agent_only_after_ready_and_resumes_once() -> None:
    skills = _SOLUTION / "src" / "skills" / "connect"
    entry = " ".join(
        (skills / "servicenow" / "entry.md").read_text(encoding="utf-8").split()
    )
    chooser = " ".join(
        (skills / "servicenow-da" / "SKILL.md").read_text(encoding="utf-8").split()
    )

    continue_message = entry.index("We'll continue with **{AGENT_NAME}**")
    ready_rule = entry.index("After the rerun returns `ready`, show:")
    assert ready_rule < continue_message
    assert entry.count("We'll continue with **{AGENT_NAME}**") == 1
    assert (
        "Do not say the agent is set up, show the \"We'll continue\" message, "
        "or start any Connect step before that result."
    ) in entry
    assert "If the rerun returns `setup-incomplete`" in entry
    assert "Resume Setup once in this invocation" in entry
    assert "`DA-AGENT-001` and `DA-CONTENT-001`" in entry
    assert "`setup_existing_da.py maintain-flightcheck`" in entry
    assert "foundation-setup/da-existing-dev.md" in entry
    assert "do not resume again" in entry
    assert "Please fix that first." in entry
    assert '--environment-display-name "{ENVIRONMENT_DISPLAY_NAME}"' in entry
    assert "`setup-incomplete`" in chooser
    assert "no longer available" in chooser
    assert "at most one resume per invocation" in chooser
    assert "Reuse an agent the maker already named in this conversation" in entry
    assert 'agent-chooser --selection-key "prepared:{AGENT_ID}"' in entry
    assert "does not count as a choice already made" in entry
    assert "Skip the chooser when the agent is already known" in chooser


def test_da_servicenow_connect_routes_to_agent_chooser() -> None:
    prompt_file = (
        _SOLUTION / ".github" / "prompts" / "connect.prompt.md"
    ).read_text(encoding="utf-8")
    prompt = (
        _SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md"
    ).read_text(encoding="utf-8")
    router = (
        _SOLUTION / "src" / "skills" / "connect" / "SKILL.md"
    ).read_text(encoding="utf-8")
    runner = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "shared"
        / "lifecycle-runner.md"
    ).read_text(encoding="utf-8")

    assert "src/skills/connect/SKILL.md" in prompt_file
    assert "Extension setup is not yet available" not in prompt_file
    assert "Extension setup is not yet available" not in prompt
    normalized_prompt = " ".join(prompt.split())
    assert "authoring-ready gate" in normalized_prompt
    assert "never a stored field" in normalized_prompt
    assert "ignores `connect_ready`" in normalized_prompt
    assert (
        "do not gate ServiceNow on `.local/config.json.activeAgent`"
        in normalized_prompt
    )
    assert "sync-authoring-readiness" not in prompt
    assert "agent-chooser" in prompt
    assert "Waiting for maker input" in prompt
    assert "never require the maker to invoke" in prompt
    assert "Fresh ServiceNow execution boundary" in prompt
    assert "resume-handoff" in prompt
    assert "mandatory on every `/connect servicenow` invocation" in prompt
    assert "before any FlightCheck/checkpoint command" in prompt
    assert "validate-realm" not in prompt
    assert '`planReason: "revision-reapproval"`' in prompt
    assert "stateInitializationRequired" in prompt
    assert "must never run\n    first-run initialization" in prompt
    assert '`status: "existing-compatible-state"`' in prompt
    assert "Do not\nreuse previously read lifecycle instructions" in prompt
    assert "question-required" in prompt
    assert "Never fall back to a validate-only sequence" in prompt
    assert "L.2 live re-verification" in prompt
    assert "L.4a role and\nrollback gates" in prompt
    assert "--verified-phase" in prompt
    assert "--executed-action" in prompt
    assert 'checkpoints.decision: "run-exact-commands"' in prompt
    assert "execute each returned\n  `argv` verbatim" in prompt
    assert "never reconstruct the command" in prompt
    assert "do not call the handoff again or ask twice" in prompt
    assert "verified no-op still requires the phase checkpoint" in prompt
    assert "Never report connected from cached state alone" in prompt
    assert "servicenow.phase-progress.v1" in prompt
    assert "renderBlock.text" in prompt
    for removed in (
        "progress.currentPhase.startText",
        "progress.currentPhase.waitingChecklistText",
        "progress.currentPhase.errorChecklistText",
        "transport.ordinaryReply.text",
        "progress.finalText",
    ):
        assert removed not in prompt
    assert "transport.businessGroupAvailability.question" in prompt
    assert "adapt-question" in prompt
    assert "servicenow.ask-user-arguments.v1" in prompt
    assert "askUserArguments" in prompt
    assert "{message, requestedSchema}" in prompt
    assert "`questions: [...]` is internal host output" in prompt
    assert "It renders the flat setup checklist" in " ".join(prompt.split())
    assert "Preflight and instance input never ask availability" in prompt
    assert "with `--roles-available yes`" in prompt
    assert "`--business-group-id`" in prompt
    assert "`--availability-context-sha256`" in prompt
    initial_boundary = prompt.split(
        "Parse the returned `servicenow.resume-handoff.v1` object:",
        1,
    )[0]
    assert "--roles-available" not in initial_boundary
    assert "the error `renderBlock.text`" in " ".join(prompt.split())
    assert "Always emit the freshly returned" in " ".join(prompt.split())
    assert "an action receipt" in prompt
    assert "Show a phase as complete only after" in prompt
    assert "ServiceNow phase-progress strings returned" in prompt
    assert "**ServiceNow phase-progress extension:**" in runner
    assert "adapt-question" in runner
    assert "servicenow.ask-user-arguments.v1" in runner
    assert "askUserArguments" in runner
    assert "response property `title`" in runner
    assert "never be a generic label" in runner
    assert "`questions: [...]` is internal Agent Host output" in runner
    assert "known defect that exposes" in runner
    assert "Other providers retain this runner's existing output" in runner
    assert "cached `done` phase\ndisplays **Rechecking**" in runner
    assert "Do not inspect `.local/connect/steps.md` before" in prompt
    assert "a DA ServiceNow route starts\nwith its provider lifecycle" in prompt
    chooser = (
        _SOLUTION / "src" / "skills" / "connect" / "servicenow-da" / "SKILL.md"
    ).read_text(encoding="utf-8")
    entry = (
        _SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md"
    ).read_text(encoding="utf-8")
    registration = json.loads(
        (
            _SOLUTION
            / "src"
            / "skills"
            / "connect"
            / "servicenow"
            / "integration.json"
        ).read_text(encoding="utf-8")
    )

    assert registration["availability"] == "available"
    assert registration["entryDoc"] == "entry.md"
    assert "unavailableMessage" not in registration
    assert "snow" in registration["aliases"]
    assert "src/skills/connect/servicenow-da/SKILL.md" in entry
    normalized_entry = " ".join(entry.split())
    assert "does not depend on `.local/config.json.activeAgent`" in (
        normalized_entry
    )
    assert "sync-authoring-readiness" not in entry
    assert "never a stored field" in normalized_entry
    assert "do not emit it again here" in normalized_entry
    assert "emit_capability.py" not in entry
    assert "src/skills/connect/servicenow-da-hrsd/SKILL.md" in chooser
    assert "src/skills/connect/servicenow-da-itsm/SKILL.md" in chooser
    assert "Never persist the choice to `.local/config.json`" in chooser

    router = (
        _SOLUTION / "src" / "skills" / "connect" / "SKILL.md"
    ).read_text(encoding="utf-8")
    interactive_router = (
        _SOLUTION / "src" / "skills" / "connect" / "step1.md"
    ).read_text(encoding="utf-8")
    for neutral in (router, interactive_router):
        assert "servicenow" not in neutral.casefold()
    assert "entryDoc" in interactive_router
    assert "{INTEGRATION_ID}" in interactive_router


def test_global_gate_allows_connection_blocked_foundation() -> None:
    instructions = (
        _SOLUTION / ".github" / "copilot-instructions.md"
    ).read_text(encoding="utf-8")

    normalized = " ".join(instructions.split())
    assert "`/connect servicenow` is available" in normalized
    assert "`connect_ready` equal to `true`" in normalized


def test_servicenow_dev_phase_order_and_binding_intros_are_explicit() -> None:
    expected_order_hr = [
        "preflight",
        "plugin-prerequisites",
        "entra-registration",
        "servicenow-oidc",
        "credential",
        "topics",
        "portal-url",
        "test",
    ]
    expected_order_it = [
        phase for phase in expected_order_hr if phase != "plugin-prerequisites"
    ]
    for provider, expected_order in (
        ("servicenow-da-hrsd", expected_order_hr),
        ("servicenow-da-itsm", expected_order_it),
    ):
        root = _SOLUTION / "src" / "skills" / "connect" / provider
        contract = json.loads(
            (root / "contract.json").read_text(encoding="utf-8")
        )
        skill = (root / "SKILL.md").read_text(encoding="utf-8")
        credential = (root / "actions" / "prepare-credential.md").read_text(
            encoding="utf-8"
        )
        assert [phase["id"] for phase in contract["phases"]] == expected_order
        assert "does not enable ServiceNow topics before this check passes" in skill
        assert "After the connection check passes, Connect reads the topic" in skill
        assert "After topic and portal configuration is complete" in skill
        visible_question = credential.split(
            "<!-- visible-handoff-question:v1 -->",
            1,
        )[1]
        assert visible_question.index("Did you create the connection") > 0
        assert "Required connection match" not in visible_question
        assert "is not a readiness gate" in visible_question
        assert "conditional\nremediation, not an observed current error" in (
            credential
        )
        assert "agent-connection" not in credential


def test_da_servicenow_skill_uses_shared_lifecycle_and_maker_actions() -> None:
    skill = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da-hrsd"
        / "SKILL.md"
    ).read_text(encoding="utf-8")

    assert "connect/shared/lifecycle-runner.md" in skill
    assert 'PROVIDER = "servicenow-da-hrsd"' in skill
    assert "topic mutation requires explicit confirmation" in skill
    assert "Publishing is outside ServiceNow Connect" in skill
    assert "source-of-truth for admin" in skill
    assert "Microsoft Learn is a\nsecondary reference" in skill
    assert "it never overrides PR #217 by itself" in skill
    assert "old PR behavior, current evidence, proposed deviation" in skill
    assert "do not assume UPN or email" in skill
    assert (
        "does not enable ServiceNow topics before this check passes."
    ) in skill
    assert (
        "After the connection check passes, Connect reads the topic\nstates for "
        "Maker review"
    ) in skill
    assert (
        "After topic and portal configuration is complete, the Maker runs"
        in skill
    )
    assert "matching `sys_user` field" in skill
    assert "`aud` may be\nconfigured for audience validation" in skill
    assert "Portal Base URI is now in scope" in skill
    assert "current active\nHR agent/profile only" in skill
    assert "ITSM remains a separate provider/PR layer" in skill

    actions = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da-hrsd"
        / "actions"
    )
    assert not (actions / "connect-agent.md").exists()
    test = (actions / "test-connection.md").read_text(encoding="utf-8")
    topics = (actions / "prepare-topics.md").read_text(encoding="utf-8")
    publish = (actions / "publish-agent.md").read_text(encoding="utf-8")
    preflight = (actions / "admin-preflight.md").read_text(encoding="utf-8")
    plugins = (actions / "verify-plugin-prerequisites.md").read_text(
        encoding="utf-8"
    )
    entra = (actions / "guide-entra-registration.md").read_text(
        encoding="utf-8"
    )
    entra_normalized = " ".join(entra.split())
    oidc = (actions / "guide-servicenow-oidc.md").read_text(
        encoding="utf-8"
    )
    oidc_normalized = " ".join(oidc.split())
    credential = (actions / "prepare-credential.md").read_text(
        encoding="utf-8"
    )
    portal = (actions / "configure-portal-url.md").read_text(
        encoding="utf-8"
    )
    portal_normalized = " ".join(portal.split())
    credential_normalized = " ".join(credential.split())
    topics_normalized = " ".join(topics.split())
    assert "record-agent-connection" not in credential
    assert not (actions / "configure-parameter-sharing.md").exists()
    assert 'ACTION_RESULT = "recorded"' in test
    assert "Show my open HR cases" in test
    assert "record `--result untested`" in test
    assert "--prompt-category list-my-open-hr-cases" in test
    assert "Maker shares a Test pane screenshot or text" in test
    assert "--failure-note" in test
    assert "decides pass, fail, or untested" in " ".join(test.split())
    assert "Do not require a non-empty" not in test
    assert "automatically treat" not in test
    assert "Never store response text, case/ticket data, URLs" in test
    assert "--prompt " not in test
    assert "--details" not in test
    assert "save the current authored draft" in test
    assert "selected ServiceNow connection" in test
    assert '"label": "Yes"' in test
    assert '"label": "No"' in test
    for removed in ("Expected results", "Empty result", "Finish without testing"):
        assert f'"label": "{removed}"' not in test
    assert "empty result or an error" not in test
    assert "`--result empty`" in test
    assert "`--result untested`" in test
    assert 'ACTION_RESULT = "waiting"' in test
    assert "Do not ask a second failure-classification question" in (
        " ".join(test.split())
    )
    assert (
        "safely rolled-back update is still a failed action"
        in topics_normalized
    )
    assert "committed" in topics
    assert "already-active" in topics
    assert "unattributedPostimageTopics" in topics
    assert "service normalization or a concurrent edit" in topics
    assert "do not attribute it to either source" in topics_normalized
    assert "claim full postimage ownership" in topics_normalized
    assert "an exception or unknown response" in topics
    assert "missing target topic" in topics
    assert "must not repeat the confirmed update" in topics
    assert "adapt-question" in topics
    assert "while pending, do not return an" in topics
    assert "Absence of an answer is not cancellation" in topics
    assert "Maker-selected public ServiceNow instance" in preflight
    assert "does not ask the Maker to classify setup\nprogress" in preflight
    assert "which situation matches" not in preflight
    assert "--scenario" not in preflight
    assert "instanceInputRequired" in preflight
    assert "[Open this ServiceNow instance]" not in preflight
    assert "A newly visible connection\nnever changes" in preflight
    assert "Connected physical connection does not prove" in preflight
    assert "top-level `pendingInput` is authoritative" in preflight
    assert "stop without running a checkpoint" in preflight
    assert 'ACTION_RESULT = "waiting"' in preflight
    assert "Local state absence is not evidence" in preflight
    preflight_normalized = " ".join(preflight.split())
    assert "two separate terminal invocations" in preflight_normalized
    assert "We're checking your ServiceNow connections, read-only." in (
        preflight_normalized
    )
    assert "please complete it, and we'll continue once you're signed in" in (
        preflight_normalized.replace("> ", "")
    )
    assert "60-second" not in preflight_normalized.split("Parse the first")[0]
    assert "Do not describe authorization waiting as API processing" in (
        preflight_normalized
    )
    assert "DA_ADMIN_PREFLIGHT_PROGRESS_JSON:" in preflight
    assert "stage: authentication" in preflight
    assert "stage: connection-inventory" in preflight
    assert "category: timeout" in preflight
    assert "category: throttled" in preflight
    assert "do not automatically retry" in preflight_normalized
    assert "does not authorize continuing with cached connection evidence" in (
        preflight_normalized
    )
    assert "com.sn_hr_core" in plugins
    assert (
        '"label": "Yes"'
        in plugins
    )
    assert (
        '"label": "No"' in plugins
    )
    assert '"label": "Not sure"' not in plugins
    assert "[Open HR Service Delivery Core]({HR_CORE_PLUGIN_URL})" in plugins
    assert "OIDC capability belongs to the later ServiceNow OIDC phase" in (
        plugins
    )
    assert "Multi-Provider SSO" not in plugins
    assert "ITSM must not inherit" in plugins
    assert "Never run `az ad app create`" in entra
    assert "c26b24aa-7874-4e06-ad55-7d06b1f79b63" not in entra
    assert "Application Administrator" in entra_normalized
    assert "Cloud Application Administrator" in entra_normalized
    assert "Privileged Role Administrator" not in entra
    assert "application owner may collaborate" in entra_normalized
    assert "`SN-DA-HRSD-ENTRA-SETUP-001`" in entra
    assert "historical\nstate/audit keys only" in entra
    assert "python scripts/flightcheck/cli.py" not in entra
    for suffix in ("APP", "CLAIMS", "SCOPE", "PREAUTH"):
        assert f"--checkpoint SN-DA-HRSD-ENTRA-{suffix}-001" not in entra
    assert "completes the Manual Entra identity phase" in entra
    assert "--stage entra" in entra
    assert "--yes" in entra
    assert "`Expected result`" not in entra
    assert "reconcile any older derived reused handoff" in entra
    assert "Require\n`decision: no-action`; do not ask again" in entra
    assert "<!-- visible-handoff-question:v1-confirm-setup -->" not in entra
    assert '"header": "Confirm Entra setup evidence"' not in entra
    assert "there is no separate Entra completion question" in " ".join(
        entra.split()
    )
    assert "--claim" not in oidc
    runtime_instructions = (
        _SOLUTION / "src" / "skills" / "connect" / "shared" / "runtime-instructions"
    )
    entra_admin = (runtime_instructions / "entra-administrator.md").read_text(
        encoding="utf-8"
    )
    snow_admin = (runtime_instructions / "servicenow-administrator.md").read_text(
        encoding="utf-8"
    )
    assert "runtime-instructions/entra-administrator.md" in entra
    assert "runtime-instructions/servicenow-administrator.md" in oidc
    assert "identity-direct-handoff --stage entra" in entra
    assert "identity-direct-handoff --stage servicenow" in oidc
    assert "record-identity-direct --stage entra" in entra
    assert "record-identity-direct --stage servicenow" in oidc
    assert "a blank or malformed claim, `aud`," in entra_normalized
    assert "Return `ACTION_RESULT = \"recorded\"` immediately" in oidc
    elevate = snow_admin.index("select **Elevate role**")
    application_registry = snow_admin.index("**System OAuth** > **Application Registry**")
    configure_oidc = snow_admin.index(
        "**Configure an OIDC provider to verify ID tokens**"
    )
    assert elevate < application_registry < configure_oidc
    assert "c26b24aa-7874-4e06-ad55-7d06b1f79b63" in entra_admin
    assert "`acceptMappedClaims`" in entra_admin
    assert "Don't send any secret" in entra_admin
    assert "Enable JTI claim verification:** off" in snow_admin
    assert "`/v2.0` URL" in snow_admin
    assert "Send back to the maker" in snow_admin
    assert "--stage servicenow" in oidc
    assert "`Expected result`" not in oidc
    assert "choose `Not yet`" not in oidc
    assert "Maker must say `Not yet`" not in oidc
    assert "reconcile any older derived reused handoff" in oidc
    assert "Require\n`decision: no-action`; do not ask again" in oidc
    assert "<!-- visible-handoff-question:v1-confirm-setup -->" not in oidc
    assert '"header": "Confirm ServiceNow OIDC evidence"' not in oidc
    assert "{TOKEN_CLAIM_NAME}" not in oidc
    assert '"label": "Completed"' not in oidc
    assert "enable the tenant-supported" not in oidc
    assert "plugin must be enabled" not in oidc.casefold()
    assert "client IDs, metadata" not in oidc
    assert "Resource URI" in credential
    assert "verified App A Application client ID" in credential
    assert "api://<client-id>" in credential
    assert "Settings >\nConnection Settings > ServiceNow > Connect > Create new connection" in (
        credential
    )
    assert "opens the exact returned `manualInstanceQuestion`" in (
        preflight_normalized
    )
    assert "shared-reuse-handoff" not in preflight
    assert "pass the returned `question` object unchanged" in entra_normalized
    assert "its options are only Yes/No" in entra_normalized
    assert "Translate the selected label through `reuseDecisionChoices`" in (
        entra_normalized
    )
    assert "physical connections" in entra_normalized
    assert "It makes no API call" in entra_normalized
    assert "**Yes** (reuse the shared identity)" in entra
    assert "Not now" not in entra
    assert "If it returns `decision: no-action`, immediately return" in entra
    assert "Do not render instructions, call the question tool" in (
        entra_normalized
    )
    assert "rerun `record-identity-direct`" in entra_normalized
    assert "replace the reused admin\nhandoff with `record-admin-phase`" in entra
    assert "runner-owned Entra checkpoints still\nrun next" in entra
    assert "Only `decision: question-required` enters" in entra
    assert "Reuse listed shared configuration" not in entra
    assert "record-reuse-decision" not in preflight
    assert "reuse-discovered" not in preflight
    assert "configure-missing" not in preflight
    assert "If exactly one candidate is healthy and exact" in (
        " ".join(credential.split())
    )
    assert "wrong auth mode, Resource URI, or Instance Name" in credential
    assert "use its `Repair`, `Fix connection`, or sign-in action" in (
        credential
    )
    assert "Only when no exact candidate exists" in credential
    assert (
        '"label": "Yes"'
        in credential
    )
    assert (
        '"label": "No"' in credential
    )
    assert "do not ask\nfor a connection ID or GUID" in credential
    assert "This is the only question for that path" in credential_normalized
    assert "must never run for the multiple-healthy-candidate path" in (
        credential_normalized
    )
    assert "resolve-credential" in credential
    assert "--selection-key" in credential
    assert "inspect-portal-url" in portal
    assert "portal-reuse-handoff" in portal
    assert "record-portal-reuse" in portal
    assert "`nextSourceKey`" in portal
    assert "`source-selection-required`" not in portal
    assert "`portalDecisionChoices`" in portal
    assert "Reuse the saved employee portal URL" in portal
    assert "Never ask the Maker to type it" in portal
    assert "make no update call" in portal
    assert "do not complete the phase or copy" in portal_normalized
    assert "--expected-portal-url <full-url>" in portal
    assert "Use the instance root only when the administrator explicitly" in (
        portal
    )
    assert "different same-instance HTTPS portal path is not sufficient" in (
        portal_normalized
    )
    assert "set-portal-url" in portal
    assert "Never infer `/sp`, `/esc`" in portal
    assert "Set ServiceNow Portal BaseURI" in portal
    assert "Do not publish the agent in this phase" in portal
    expected_index = credential.index("**Authentication type:**")
    resource_index = credential.index("**Resource URI:**")
    instance_index = credential.index("**Instance name:**")
    assert expected_index < resource_index < instance_index
    assert "This action is retired" in publish
    assert "Do not invoke `publish`" in publish
    assert "historical evidence" in publish
    assert 'ACTION_RESULT = "recorded"' in publish
    agent_link = (
        "[Open Employee Self-Service (HR) in Copilot Studio]"
        "({COPILOT_STUDIO_AGENT_URL})"
    )
    for action in (topics, test):
        assert action.count(agent_link) == 1
        assert "tab-specific URL" in action
    assert "ask exactly one question" in plugins
    assert "Do not add a separate\nEmail/UPN/Pay ID routing question" in entra
    assert "or pauses between Create App" in entra_normalized
    assert "or pause between role elevation" in oidc_normalized
    assert "record-admin-phase --phase plugin-prerequisites" in plugins
    assert "record-identity-direct --stage servicenow" in oidc
    assert "--confirm-saved-mapping" not in oidc
    assert "--reject-saved-mapping" not in oidc
    assert "record-admin-phase --phase servicenow-oidc" not in oidc
    assert "record-admin-operation" not in plugins + entra + oidc
    assert "one maker-visible step" in credential_normalized
    assert "one completion question" in credential
    assert "Invalid_redirect_uri" in credential
    for action in (preflight, plugins, entra, oidc, credential):
        assert "do not ask again" in action
        assert "completionStatuses" in action

    combined = (
        skill
        + preflight
        + plugins
        + entra
        + oidc
        + credential
        + topics
        + publish
        + test
    )
    assert "portal /sp" not in combined
    assert "/api/now/table/" not in combined
    assert "app registrations/" not in combined.casefold()
    assert "/connections/" not in credential.replace(
        "{POWER_AUTOMATE_CONNECTIONS_URL}",
        "",
    )

    assert (
        "Microsoft Learn: ServiceNow for Employee Self-Service" in skill
    )
    assert "ServiceNow connector actions" in skill
    assert "ServiceNow connector known issues" in skill


def test_da_servicenow_itsm_skill_uses_isolated_shared_lifecycle() -> None:
    chooser = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da"
        / "SKILL.md"
    ).read_text(encoding="utf-8")
    skill = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da-itsm"
        / "SKILL.md"
    ).read_text(encoding="utf-8")
    actions = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "servicenow-da-itsm"
        / "actions"
    )

    assert "agent-chooser" in chooser
    assert "must not run a remote collection listing" in chooser
    assert "status: agent-link-required" in chooser
    assert "focused freeform question" in chooser
    assert "pastes the full\nCopilot Studio link" in chooser
    assert "Never persist the choice to `.local/config.json`" in chooser
    assert "servicenow-da-hrsd" in chooser
    assert "servicenow-da-itsm" in chooser
    assert 'PROVIDER = "servicenow-da-itsm"' in skill
    assert "AGENT_SLUG = SELECTED_AGENT_SLUG" in skill
    assert "maker-confirmed compatible shared-configuration discovery" in skill
    assert "never migrates,\nmerges, or copies the HRSD lifecycle" in skill
    assert "all eight\nITSM phases" in skill
    assert (
        "does not enable ServiceNow topics before this check passes."
    ) in skill
    assert (
        "After the connection check passes, Connect reads the topic\nstates for "
        "Maker review"
    ) in skill
    assert (
        "After topic and portal configuration is complete, the Maker runs"
        in skill
    )
    assert not (actions / "verify-plugin-prerequisites.md").exists()

    topics = (actions / "prepare-topics.md").read_text(encoding="utf-8")
    preflight = (actions / "admin-preflight.md").read_text(encoding="utf-8")
    portal = (actions / "configure-portal-url.md").read_text(encoding="utf-8")
    test = (actions / "test-connection.md").read_text(encoding="utf-8")
    for text in (topics, portal, test):
        assert "--provider servicenow-da-itsm" in text
        assert "--agent-slug {SELECTED_AGENT_SLUG}" in text
    assert "Only ServiceNow ITSM topics in this inventory" in topics
    assert "Set ServiceNow Portal Base URI" in portal
    assert "Global.ServiceNowITSMPortalBaseURI" in portal
    assert "Show my open IT tickets" in test
    assert "record `--result untested`" in test
    assert '"label": "Yes"' in test
    assert '"label": "No"' in test
    for removed in ("Expected results", "Empty result", "Finish without testing"):
        assert f'"label": "{removed}"' not in test
    assert "empty result or an error" not in test
    assert "`--result empty`" in test
    assert "`--result untested`" in test
    assert "Maker shares a Test pane screenshot or text" in test
    assert "--failure-note" in test
    assert "decides pass, fail, or untested" in " ".join(test.split())
    assert "Do not require a non-empty" not in test
    assert "automatically treat" not in test
    assert "Do not ask a second failure-classification question" in (
        " ".join(test.split())
    )
    normalized_preflight = " ".join(preflight.split())
    assert "We're checking your ServiceNow connections, read-only." in (
        normalized_preflight
    )
    assert "60-second" not in normalized_preflight.split("Parse the first")[0]
    assert "stage: authentication" in preflight
    assert "stage: connection-inventory" in preflight
    assert "category: throttled" in preflight
    assert "does not authorize continuing with cached connection evidence" in (
        normalized_preflight
    )
    assert "migrate-state" not in preflight


def test_entra_guides_use_direct_two_field_handoff() -> None:
    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        guide = (
            _SOLUTION
            / "src"
            / "skills"
            / "connect"
            / provider
            / "actions"
            / "guide-entra-registration.md"
        ).read_text(encoding="utf-8")

        assert "--agent-slug {SELECTED_AGENT_SLUG}" in guide
        assert "Do not add a separate\nEmail/UPN/Pay ID routing question" in guide
        assert "identity-direct-handoff --stage entra" in guide
        assert "record-identity-direct --stage entra" in guide
        assert (
            "Do not ask the maker for the claim up front"
            in " ".join(guide.split())
        )
        assert "--directory-tenant-id" not in guide
        assert "record-identity-requirement --choice" not in guide
        assert "`identityRequirementChoices`" not in guide
        assert "there is no separate Entra completion question" in " ".join(
            guide.split()
        )
        assert "record-admin-phase --phase entra-registration" not in guide


def test_entra_guides_use_one_current_setup_checkpoint() -> None:
    for profile in ("HRSD", "ITSM"):
        provider = f"servicenow-da-{profile.lower()}"
        guide = (
            _SOLUTION
            / "src"
            / "skills"
            / "connect"
            / provider
            / "actions"
            / "guide-entra-registration.md"
        ).read_text(encoding="utf-8")

        assert f"`SN-DA-{profile}-ENTRA-SETUP-001`" in guide
        assert "historical\nstate/audit keys only" in guide
        assert "all four requirements" not in guide
        assert "Application client ID" in guide
        assert "one safe User Claim name" in " ".join(guide.split())
        assert "does not prove app configuration" in guide


def test_hr_it_admin_guides_complete_from_mapping_receipt() -> None:
    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        actions = _SOLUTION / "src" / "skills" / "connect" / provider / "actions"
        entra = (actions / "guide-entra-registration.md").read_text(
            encoding="utf-8"
        )
        oidc = (actions / "guide-servicenow-oidc.md").read_text(
            encoding="utf-8"
        )

        assert "<!-- visible-handoff-question:v1-confirm-setup -->" not in entra
        assert '"header": "Confirm Entra setup evidence"' not in entra
        assert "there is no separate Entra completion question" in " ".join(
            entra.split()
        )

        assert "<!-- visible-handoff-question:v1-confirm-setup -->" not in oidc
        assert '"header": "Confirm ServiceNow OIDC evidence"' not in oidc
        assert "record-identity-direct --stage servicenow" in oidc
        assert "atomically persists the mapping receipt" in oidc
        assert "--confirm-saved-mapping" not in oidc
        assert "--reject-saved-mapping" not in oidc
        assert "record-admin-phase --phase servicenow-oidc" not in oidc


def test_servicenow_oidc_guides_match_canonical_admin_instructions() -> None:
    canonical = (
        _SOLUTION
        / "src"
        / "skills"
        / "connect"
        / "shared"
        / "runtime-instructions"
        / "servicenow-administrator.md"
    ).read_text(encoding="utf-8")
    canonical_normalized = " ".join(canonical.split())
    assert "select **Elevate role**" in canonical
    assert "select `security_admin`, and select **Update**" in canonical
    assert "Configure an OIDC provider to verify ID tokens" in canonical
    assert "Client ID `<client ID>`" in canonical
    assert "User Claim" in canonical
    assert "User Field" in canonical
    assert "configuration is saved" in canonical_normalized

    for provider in ("servicenow-da-hrsd", "servicenow-da-itsm"):
        guide = (
            _SOLUTION
            / "src"
            / "skills"
            / "connect"
            / provider
            / "actions"
            / "guide-servicenow-oidc.md"
        ).read_text(encoding="utf-8")
        normalized = " ".join(guide.split())

        assert "../../shared/runtime-instructions/servicenow-administrator.md" in (
            guide
        )
        assert "record-identity-direct --stage servicenow" in guide
        assert "--confirm-saved-mapping" not in guide
        assert "--reject-saved-mapping" not in guide
        assert "record-admin-phase --phase servicenow-oidc" not in guide
        assert "atomically persists the mapping receipt and owning Manual" in (
            normalized
        )


def test_connect_completion_uses_human_verified_wording_without_realm_text() -> None:
    import re

    skills = _SOLUTION / "src" / "skills" / "connect"
    docs = {
        "router": skills / "SKILL.md",
        "runner": skills / "shared" / "lifecycle-runner.md",
        "chooser": skills / "servicenow-da" / "SKILL.md",
        "hrsd": skills / "servicenow-da-hrsd" / "SKILL.md",
        "itsm": skills / "servicenow-da-itsm" / "SKILL.md",
        "controller": _SOLUTION / "scripts" / "connect_servicenow_da.py",
    }
    forbidden = re.compile(
        r"automatically verified|already promoted|promoted (?:to|content)|"
        r"Test (?:or|and|/) ?Prod|realm-validation|realm path|"
        r"Production (?:validation|verification)",
        re.IGNORECASE,
    )
    text = {name: path.read_text(encoding="utf-8") for name, path in docs.items()}
    for name, content in text.items():
        assert forbidden.search(content) is None, name

    readme = (_SOLUTION / "README.md").read_text(encoding="utf-8")
    assert "automatically verified" not in readme.lower()

    completion = " ".join(text["runner"].split("## L.5 — Completion", 1)[1].split())
    for phrase in (
        "Verified by Connect checks",
        "Confirmed by the administrator",
        "Confirmed by the Maker",
        "Maker-reported Test pane result",
    ):
        assert phrase in completion
    for name in ("hrsd", "itsm"):
        flat = " ".join(text[name].split())
        assert "Maker-reported Test pane result" in flat
        assert "human-verified" in flat


_SERVICENOW_DA_DOCS = (
    "src/skills/connect/servicenow-da-hrsd",
    "src/skills/connect/servicenow-da-itsm",
)


def test_servicenow_da_cards_offer_only_yes_no_choices() -> None:
    root = _ROOT / "solutions" / "ess-maker-skills"
    texts = []
    for folder in _SERVICENOW_DA_DOCS:
        texts.extend(
            path.read_text(encoding="utf-8")
            for path in (root / folder).rglob("*.md")
        )
    texts.append(
        (root / "src/skills/connect/servicenow/entry.md").read_text(
            encoding="utf-8"
        )
    )
    for text in texts:
        for banned in ('"label": "Not sure"', '"label": "Not now"'):
            assert banned not in text
        for banned in ("**Not now**", "**Not sure**"):
            assert banned not in text
        for banned in (
            "**Another instance**",
            "Another agent",
            "Use another agent (paste link)",
            "No / not sure",
            "Yes, I have this role",
            "`portalSourceChoices`",
            "`source-selection-required`",
            "Which ServiceNow connection should this agent use?",
            "Which destination should we check, Test or Prod?",
        ):
            assert banned not in text, banned
        labels = re.findall(r'"label":\s*"([^"]*)"', text)
        assert set(labels) <= {"Yes", "No"}, labels
        titles = re.findall(r'"title":\s*"([^"]*)"', text)
        assert {t for t in titles if t in {"Test", "Prod"}} == set()
    realms = (
        root / "src/skills/connect/servicenow/realms.md"
    ).read_text(encoding="utf-8")
    assert {"Test", "Prod"}.isdisjoint(
        re.findall(r'"title":\s*"([^"]*)"', realms)
    )
    entry = (root / "src/skills/connect/servicenow/entry.md").read_text(
        encoding="utf-8"
    )
    assert "role question is only a Yes/No card" in " ".join(entry.split())


def test_plugin_not_active_reply_is_only_the_two_waiting_sentences() -> None:
    root = _ROOT / "solutions" / "ess-maker-skills" / "src" / "skills" / "connect"
    doc = (
        root / "servicenow-da-hrsd" / "actions" / "verify-plugin-prerequisites.md"
    ).read_text(encoding="utf-8")
    no_branch = doc.split("- **No:**", 1)[1].split("After **Yes**", 1)[0]
    assert "show only this fixed waiting text" in no_branch
    assert "direct link and identifiers" not in no_branch
    assert "HR setup is waiting for your ServiceNow administrator" in no_branch
    assert "Bring back that confirmation when it's ready" in no_branch


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_custom_claim_not_confirmed_is_routed_to_the_spec_message(profile: str) -> None:
    actions = _SOLUTION / "src" / "skills" / "connect" / f"servicenow-da-{profile}" / "actions"
    for name in ("guide-entra-registration.md", "guide-servicenow-oidc.md"):
        text = " ".join((actions / name).read_text(encoding="utf-8").split())
        assert '"Custom claim not confirmed" Message' in text, name
        assert "verbatim" in text, name
        assert "email" in text, name


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_custom_claim_name_alone_is_gated_in_docs(profile: str) -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    actions = root / f"servicenow-da-{profile}" / "actions"
    for path in (
        actions / "guide-entra-registration.md",
        actions / "guide-servicenow-oidc.md",
        root / "servicenow" / "entry.md",
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        if path.name != "guide-servicenow-oidc.md":
            assert "--claim-setup-confirmed" in text, path.name
        assert "clarifying card" in text, path.name


@pytest.mark.parametrize("profile", ["hrsd", "itsm"])
def test_v2_metadata_url_diagnosis_is_routed_in_docs(profile: str) -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    actions = root / f"servicenow-da-{profile}" / "actions"
    for path in (
        actions / "guide-servicenow-oidc.md",
        actions / "test-connection.md",
        root / "servicenow" / "entry.md",
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "metadata-url-handoff" in text, path.name
        assert "generic failure" in text, path.name


def test_empty_service_areas_diagnosis_is_routed_in_hr_docs() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    for path in (
        root / "servicenow" / "entry.md",
        root / "servicenow" / "realms.md",
        root / "servicenow-da-hrsd" / "actions" / "test-connection.md",
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "empty-service-areas-handoff" in text, path.name


def test_target_change_notice_is_routed_in_shared_docs() -> None:
    root = _SOLUTION / "src" / "skills" / "connect" / "servicenow"
    for name in ("entry.md", "realms.md"):
        text = " ".join((root / name).read_text(encoding="utf-8").split())
        assert "target-change-handoff" in text, name


def test_validation_notice_is_routed_in_entry_docs() -> None:
    entry = " ".join(
        (_SOLUTION / "src" / "skills" / "connect" / "servicenow" / "entry.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "validation-notice --situation" in entry
    for situation in (
        "agent-chooser",
        "multi-agent",
        "knowledge-only-exit",
        "sso-conflict",
        "claim-contradiction",
        "blocked-finish",
        "connection-disconnected",
        "missing-consent",
    ):
        assert f"`{situation}`" in entry or f"`{situation} " in entry, situation
    assert "Never infer it from a generic failure" in entry


def test_agent_names_differing_across_environments_is_routed_in_docs() -> None:
    root = _SOLUTION / "src" / "skills" / "connect" / "servicenow"
    for name in ("entry.md", "realms.md"):
        text = " ".join((root / name).read_text(encoding="utf-8").split())
        assert "realmHint" in text, name
    realms_doc = " ".join((root / "realms.md").read_text(encoding="utf-8").split())
    assert "Agent names differ across environments" in realms_doc


def test_existing_identity_handoff_is_routed_in_shared_docs() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    entry = " ".join((root / "servicenow" / "entry.md").read_text(encoding="utf-8").split())
    assert "existing-identity-handoff" in entry
    assert "never detect, ask about, or inspect existing Entra or OIDC configuration" in entry
    for profile in ("hrsd", "itsm"):
        for name in ("guide-entra-registration.md", "guide-servicenow-oidc.md"):
            text = " ".join(
                (root / f"servicenow-da-{profile}" / "actions" / name)
                .read_text(encoding="utf-8")
                .split()
            )
            assert "existingIdentity" in text, (profile, name)
            assert "existing-identity-handoff" in text, (profile, name)


def test_multi_agent_request_is_routed_before_any_command() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    docs = {
        "entry": root / "servicenow" / "entry.md",
        "realms": root / "servicenow" / "realms.md",
        "router": root / "servicenow-da" / "SKILL.md",
        "hrsd": root / "servicenow-da-hrsd" / "SKILL.md",
        "itsm": root / "servicenow-da-itsm" / "SKILL.md",
    }
    for name, path in docs.items():
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "validation-notice --situation multi-agent" in text, name
        assert "Check HR and IT in Prod" in text, name


def test_named_destination_runs_discovery_first_and_never_asks_for_a_link() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    for name, path in {
        "entry": root / "servicenow" / "entry.md",
        "realms": root / "servicenow" / "realms.md",
        "router": root / "servicenow-da" / "SKILL.md",
    }.items():
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "discover-realm-target --realm {realmHint}" in text, name
        assert "test the IT agent in Prod" in text, name
    realms = " ".join(
        (root / "servicenow" / "realms.md").read_text(encoding="utf-8").split()
    )
    assert "realm-target-not-found" in realms
    assert 'Never write your own "please paste the URL"' in realms


def test_plain_servicenow_destination_requests_route_before_the_setup_gate() -> None:
    instructions = (_SOLUTION / ".github" / "copilot-instructions.md").read_text(
        encoding="utf-8"
    )
    routes = instructions.split("### Setup-independent routes", 1)[1].split(
        "### Setup gate for all other requests", 1
    )[0]
    text = " ".join(routes.split())
    assert "We've now promoted ESS IT to Prod. Check ServiceNow there too." in text
    assert "src/skills/connect/servicenow/entry.md" in text
    assert "`agent-chooser`, then `discover-realm-target --realm <test|prod>`" in text
    assert "Never ask the maker for an agent link, a URL" in text


def test_natural_language_servicenow_route_hands_off_to_setup_like_the_slash_path() -> None:
    instructions = (_SOLUTION / ".github" / "copilot-instructions.md").read_text(
        encoding="utf-8"
    )
    routes = instructions.split("### Setup-independent routes", 1)[1].split(
        "### Setup gate for all other requests", 1
    )[0]
    bullet = " ".join(
        routes.split("- If the user typed `/connect servicenow`", 1)[1]
        .split("- If the user typed `/setup`", 1)[0]
        .split()
    )
    assert 'spelled "service now"' in bullet
    assert "behaves exactly like `/connect servicenow`, even when setup is missing" in bullet
    assert "automatic Setup handoff" in bullet
    assert "ask the maker to type `/setup`" in bullet


def test_no_doc_tells_the_model_to_ask_for_a_promoted_url_or_link() -> None:
    allowed = ("never", "do not", "don't", "not ", "without", "only the controller")
    pattern = re.compile(
        r"(ask|request|prompt)[^.\n]{0,40}(promoted|prod|test)[^.\n]{0,20}"
        r"(url|link)|(paste|provide)[^.\n]{0,30}promoted[^.\n]{0,20}(url|link)",
        re.IGNORECASE,
    )
    roots = [
        _SOLUTION / "src" / "skills" / "connect" / "servicenow",
        _SOLUTION / "src" / "skills" / "connect" / "servicenow-da",
        _SOLUTION / "src" / "skills" / "connect" / "servicenow-da-hrsd",
        _SOLUTION / "src" / "skills" / "connect" / "servicenow-da-itsm",
    ]
    files = [_SOLUTION / ".github" / "copilot-instructions.md"]
    for root in roots:
        files.extend(root.rglob("*.md"))
    for path in files:
        text = " ".join(path.read_text(encoding="utf-8").split())
        for match in pattern.finditer(text):
            start = max(0, match.start() - 160)
            context = text[start : match.end() + 40].casefold()
            assert any(word in context for word in allowed), (
                path.name,
                match.group(0),
            )


def test_redo_step_fallback_is_routed_and_never_replaces_spec_text() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    for name, path in {
        "entry": root / "servicenow" / "entry.md",
        "router": root / "servicenow-da" / "SKILL.md",
    }.items():
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "redo-step-notice --step" in text, name
        assert "Controller messages always win" in text, name
        assert "explicit failure" in text, name
        assert "never after" in text.casefold(), name
        assert "never shorten it" in text or "Never cut the steps" in text, name
    realms = " ".join(
        (root / "servicenow" / "realms.md").read_text(encoding="utf-8").split()
    )
    assert "How to fix the {HR|IT} connection in {Environment}" in realms
    assert "How to fix the {HR|IT} topics in {Environment}" in realms


def test_missing_dependencies_hand_off_to_setup_instead_of_asking_for_setup() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    entry = " ".join(
        (root / "servicenow" / "entry.md").read_text(encoding="utf-8").split()
    )
    assert "stop and tell the maker to rerun" not in entry
    assert "ModuleNotFoundError" in entry
    assert "Never use the VS Code Python extension tools" in entry
    assert "Never tell the maker to type `/setup`" in entry
    assert "automatic Setup handoff" in entry


def test_existing_identity_flag_is_routed_to_the_first_resume() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    docs = {
        "entry": root / "servicenow" / "entry.md",
        "router": root / "servicenow-da" / "SKILL.md",
        "hrsd": root / "servicenow-da-hrsd" / "SKILL.md",
        "itsm": root / "servicenow-da-itsm" / "SKILL.md",
    }
    for name, path in docs.items():
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "resume-handoff --existing" in text or "`--existing knowledge`" in text, name
        assert "never write" in text.lower() or "never skip" in text.lower(), name
    entry = " ".join(docs["entry"].read_text(encoding="utf-8").split())
    assert "Existing sign-in setup disclosed in the request" in entry
    assert "not skipped because Knowledge already works" in entry


def test_test_failure_handoff_is_routed_in_docs() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    for path in (
        root / "servicenow" / "entry.md",
        root / "servicenow-da-hrsd" / "actions" / "test-connection.md",
        root / "servicenow-da-itsm" / "actions" / "test-connection.md",
    ):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "test-failure-handoff" in text, path.name
        assert "shared identity failure" in text, path.name
        assert "after a recorded" in text, path.name
        assert "Request did not return the expected results" not in text


def test_test_no_branch_skips_the_card_when_evidence_shows_the_failure() -> None:
    root = _SOLUTION / "src" / "skills" / "connect"
    texts = {
        profile: " ".join(
            (root / profile / "actions" / "test-connection.md")
            .read_text(encoding="utf-8")
            .split()
        )
        for profile in ("servicenow-da-hrsd", "servicenow-da-itsm")
    }
    for profile, text in texts.items():
        assert "skip the typed card and record `--result fail` directly" in text, (
            profile
        )
        assert "Ask this card at most once per failure" in text, profile
        assert "do not ask a second question about the failure" not in text
