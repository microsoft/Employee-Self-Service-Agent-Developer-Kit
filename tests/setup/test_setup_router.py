# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Structural guards for setup admission and integration routing."""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import re


_REPO_ROOT = Path(__file__).resolve().parents[2]
_SOLUTION = _REPO_ROOT / "solutions" / "ess-maker-skills"
_CONNECT = _SOLUTION / "src" / "skills" / "connect"
_CONNECT_STEP1 = _SOLUTION / "src" / "skills" / "connect" / "step1.md"
_CONNECT_SKILL = _SOLUTION / "src" / "skills" / "connect" / "SKILL.md"
_OLD_PROMPT = _SOLUTION / ".github" / "prompts" / "setup-workday.prompt.md"
_WORKDAY_PROVIDER_DIR = _SOLUTION / "src" / "skills" / "connect" / "workday"


def test_connect_workday_routes_only_da_to_controller() -> None:
    registration = json.loads(
        (_WORKDAY_PROVIDER_DIR / "integration.json").read_text(encoding="utf-8")
    )
    entry = (_WORKDAY_PROVIDER_DIR / registration["entryDoc"]).read_text(
        encoding="utf-8"
    )

    assert registration["availability"] == "available"
    assert "src/skills/connect/workday/SKILL.md" in entry
    assert "--checkpoint WD-PKG-001" not in entry
    assert "WD-DA-PKG-001" in entry
    assert "main-ca" in entry
    assert "Stop without running package checks" in entry
    assert "ESS IT Agent isn't supported" in entry
    assert "This branch supports DA agents only" in entry


def test_direct_workday_requests_automatically_prepare_missing_setup_at_entry() -> None:
    instructions = " ".join(
        (_SOLUTION / ".github" / "copilot-instructions.md").read_text(encoding="utf-8").split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "connect.prompt.md").read_text(encoding="utf-8").split()
    )
    alias = " ".join(
        (_SOLUTION / ".github" / "prompts" / "connect-workday.prompt.md").read_text(encoding="utf-8").split()
    )
    entry = " ".join(
        (_WORKDAY_PROVIDER_DIR / "entry.md").read_text(encoding="utf-8").split()
    )

    assert "or explicitly asked to **connect Workday**" in instructions
    assert "proceed with `src/skills/connect/SKILL.md` even when setup is missing" in instructions
    assert "Do not show the setup-required Message block" in instructions
    assert "Missing setup does not stop integration selection" in prompt
    assert "type `/setup` to set up your environment" not in prompt
    assert "apply provider availability before following that provider's entry point" in prompt
    assert "with `workday` supplied as the selected integration" in alias
    assert "I'll prepare your agent workspace first, then continue connecting Workday." in entry
    assert "Immediately read `src/skills/foundation-setup/SKILL.md`" in entry
    assert "in the same invocation" in entry
    assert "If they are already satisfied, skip Setup entirely even when `connect_ready` is false" in entry
    assert "product boundaries below before invoking Setup" in entry
    assert "Do not create Workday state" in entry
    assert "If setup is blocked, cancelled, or exited" in entry
    assert "reread both local configuration files and reapply" in entry
    assert "without showing the integration menu again" in entry
    assert "instead of entering an automatic Setup loop" in entry
    assert "Run `/setup` or select the intended agent first" not in entry
    assert "Do not invoke Setup between Workday phases or after Workday completion" in entry


def test_integration_preparation_returns_at_verified_workspace_boundary() -> None:
    foundation_dir = _SOLUTION / "src" / "skills" / "foundation-setup"
    foundation = " ".join(
        (foundation_dir / "SKILL.md").read_text(encoding="utf-8").split()
    ).split("## Prepare the workspace for an integration", 1)[1].split("## Start", 1)[0]

    assert "`steps.SETUP-07.state: \"done\"`" in foundation
    assert "canonical workspace evidence" in foundation
    assert "schema_version: 4" in foundation
    assert "Preserve the recorded workspace Dev identity" in foundation
    assert "even when `connect_ready` is false" in foundation
    assert "without asking the maker to select that option" in foundation
    assert "Reuse a retained verified maker rather than repeating account selection" in foundation
    assert "use the normal setup questions and authorization controls" in foundation
    assert "Return to the caller's entry point in this same invocation" in foundation
    assert "takes precedence over the usual post-attachment readiness-check" in foundation
    assert "Do not wait for `connect_ready: true`" in foundation
    assert "blocked, cancelled, or exited" in foundation
    assert "Ordinary standalone `/setup` still runs its full readiness and completion behavior" in foundation
    assert "Resume after an integration completes" not in foundation
    for guide in ("da-existing-dev.md", "da-mos-starter.md", "da-prod-to-dev.md", "da-alm-import.md"):
        text = " ".join((foundation_dir / guide).read_text(encoding="utf-8").split())
        assert "integration's entry-only preparation request" in text, guide
        assert "parent skill" in text, guide
        assert "return to the retained caller" in text.casefold(), guide


def test_connect_route_precedes_setup_probe_and_terminal_welcome() -> None:
    instructions = (_SOLUTION / ".github" / "copilot-instructions.md").read_text(
        encoding="utf-8"
    )
    routes, gate = instructions.split("### Setup gate for all other requests", 1)
    normalized_routes = " ".join(routes.split())
    normalized_gate = " ".join(gate.split())

    assert "Route Before Checking Setup" in routes
    assert "Use both the user's message and the invoked command prompt" in normalized_routes
    assert "do not first probe setup metadata" in normalized_routes
    assert "proceed with `src/skills/connect/SKILL.md` even when setup is missing" in normalized_routes
    assert "For `/connect workday`, retain `workday` as the selected integration" in normalized_routes
    assert "**STOP.**" not in routes
    assert "Hey! Welcome to the ESS Maker Kit." not in routes
    assert "Only when no setup-independent route above matches" in normalized_gate
    assert "try to read `.local/setup/config.json`" in normalized_gate
    assert "**STOP.**" in gate
    assert "Hey! Welcome to the ESS Maker Kit." in gate
    assert "YOUR VERY FIRST ACTION on every new conversation" not in instructions


def test_agent_basics_prompt_delegates_name_logo_authoring_to_skill() -> None:
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    instructions = (_SOLUTION / ".github" / "copilot-instructions.md").read_text(
        encoding="utf-8"
    )
    routes, gate = instructions.split("### Setup gate for all other requests", 1)
    normalized_gate = " ".join(gate.split())

    assert "`/agent-basics`" not in routes
    assert "`src/skills/agent-basics/SKILL.md`" not in routes
    assert "This gate applies to `/agent-basics`" in normalized_gate
    assert "Read `src/skills/agent-basics/SKILL.md` and follow it." in prompt
    assert prompt.index("shared completed-setup gate") < prompt.index(
        "Read `src/skills/agent-basics/SKILL.md`"
    )
    assert "selected target and requested name/logo changes" in prompt
    assert (
        "For name-only, logo-only and combined updates, do not show confirmation dialogs"
        in prompt
    )
    assert "read-only requests never write" in prompt
    assert "For rename-only requests, review the name only" in prompt
    assert "No separate image-processing consent is required" in prompt
    assert (
        "Logo edits use one readable source image through `--logo` or `--color`" in prompt
    )
    assert "native publish path regenerates color and outline" in prompt
    assert "Do not publish, edit agent instructions or other settings" in prompt
    assert "Completed setup is mandatory" in skill
    assert "Require canonical `schema_version: 4` and `connect_ready: true`" in skill
    assert "Materialization alone is not completed setup" in skill
    assert (
        "Missing or incomplete setup uses the shared setup-required message and stops"
        in skill
    )
    assert "matching `botId`/`id` and `schemaName`/`schema_name`" in skill
    assert "the recorded workspace folder and `agent_path` must exist" in skill
    assert "For a bare `/agent-basics`" in skill
    assert "separate structured clarification with free-form input" in skill
    assert "never a separate image-processing question" in skill
    assert "these are not part of rename validation or recovery" in skill
    assert "--accept-service-icon-processing" not in skill
    assert "no outline upload is required" in skill
    assert (
        "Do not offer or promise an independently customized published outline" in skill
    )
    assert (
        "a revised supported proposal requiring fresh review; never silently drop an asset"
        in skill
    )
    assert "validate-icons --color" in skill


def test_current_name_logo_reads_route_to_native_basics_not_landing_page() -> None:
    instructions = " ".join(
        (_SOLUTION / ".github" / "copilot-instructions.md")
        .read_text(encoding="utf-8")
        .split()
    )
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    landing = " ".join(
        (_SOLUTION / "src" / "skills" / "landing-page-config" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert '"Show my agent name and logo"' in instructions
    assert (
        "read-only Agent Basics requests, not landing-page MCP lookups" in instructions
    )
    assert "current agent name/logo reads and edits instead follow" in instructions
    assert "read its name/icon fields" not in instructions
    assert "Run a fresh helper read for every current-value request" in skill
    assert "Never present a cached setup name as current" in skill
    assert "requires no separate service lookup" in skill
    assert "both current values unverified; do not fill the name from setup" in skill
    assert "current agent name, icon or logo **read or edit**" in landing
    assert "do not add confirmation dialogs to the handoff" in landing
    assert "must not use `view_agent_icon` or reuse a setup name" in landing
    assert "Do not answer from setup labels" in prompt
    assert "A previous logo lookup denial is historical" in prompt
    assert (
        "include `current.colorPreviewMarkdown` as an inline image in the final reply"
        in prompt
    )
    assert "its folded execution output is not the final user-facing image" in skill
    assert "Do not run `cleanup` in the same turn before sending a final reply" in skill
    assert "Keep this review copy until the next maker interaction" in skill
    assert "Do not claim the logo is shown" in skill


def test_current_branding_view_places_logo_in_table_and_names_dev_gate() -> None:
    skill = (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "| Agent name | **<current name>** |" in skill
    assert "| Agent logo | <current.colorPreviewMarkdown> |" in skill
    assert "| ALM gate | DEV |" in skill
    assert "| Environment | <selected environment> |" in skill
    assert (
        "You can change name and logo for agents in the DEV gate. "
        "Let me know if you want to do that."
    ) in skill
    assert "put the image inside the **Agent logo** value cell" in prompt
    assert "Place the image immediately beside or below" not in skill
    assert "successful combined view-only request in Dev" in prompt
    assert "Both sentences are required user-facing copy" in prompt
    assert "Do not paraphrase, shorten or omit the second sentence" in prompt
    assert (
        'its last sentence is exactly "Let me know if you want to do that."' in prompt
    )
    assert (
        "For Test/Prod, explain that an update requires an explicit Dev request"
        in prompt
    )
    assert "Name-only reads omit the logo" in skill


def test_saved_branding_completion_uses_combined_logo_comparison() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "| Setting | Previous | Current |" not in skill
    assert "| Setting | Current | Updated |" in skill
    assert "| Display name | <previous name> | <current name> |" in skill
    assert "| Logo | <previous logo preview> | <current logo preview> |" in skill
    for guidance in (skill, prompt):
        assert (
            "Sure! I can assist you changing the agent name and logo. First, "
            "here are the current values:"
        ) in guidance
        assert "approval before saving" in guidance
        assert "do not" in guidance.lower()
        assert "Dispatch the protected save immediately" in skill
        assert "Save immediately" in prompt
    assert "For name-only success" in skill
    assert "four paragraphs without a table" in skill
    assert "For logo-only success" in skill
    assert "verified previous and current logo images" in skill
    assert "`comparison.logo.previous.previewMarkdown`" in skill
    assert "`comparison.logo.current.previewMarkdown`" in skill
    assert "For partial success" in skill
    assert "concise text without a table" in skill
    assert "never present an unverified proposal as saved" in skill
    assert "comparison image copies until the next maker interaction" in skill
    for guidance in (skill, prompt):
        assert "property-specific completion copy" in guidance
        assert "not published" in guidance
        assert (
            "The changes were made in DEV gate within the <environment> environment."
            in guidance
        )
        assert (
            "To see these in other gates, you can promote DEV across other gates."
            in guidance
        )
        assert (
            "You can also publish your DEV changes so your employees can see the new "
            "agent name and logo."
            in guidance
        )
        assert "combined" in guidance
        assert "only" in guidance
        assert "name and logo" in guidance
        assert "logo-only" in guidance
        assert "without a table" in guidance
        assert "couldn't verify the logo change" not in guidance
        assert "Done! Both settings were changed and verified in DEV" not in guidance
        assert "absolute final sentence" in guidance
        assert "Append no invitation, question" in guidance or (
            "do not append an invitation, question" in guidance
        )
    assert "For combined success where both name and logo were updated" in skill
    assert "Do not add an opening completion sentence" in skill
    assert "exact final **Setting / Current / Updated** table" in prompt
    assert "Logo file row" in skill
    assert (
        "You can also publish your DEV changes so your employees can see the new "
        "agent name and logo."
    ) in skill
    assert (
        "Done! I updated the agent name to <current name> from <previous name> in the"
        in skill
    )
    assert "For name-only success" in skill
    assert "use returned `comparison.name` values in these four" in skill
    name_success = skill.split("For name-only success", 1)[1].split(
        "For logo-only success", 1
    )[0]
    assert (
        "You can also publish your DEV changes so your employees can see the new name."
        in name_success
    )
    assert "Done! I updated the agent logo from this:" in skill
    logo_success = skill.split("For logo-only success", 1)[1].split(
        "Replace placeholders", 1
    )[0]
    assert (
        "You can also publish your DEV changes so your employees can see the new logo."
        in logo_success
    )
    assert "For logo-only success, show the verified previous and current logo" in skill
    assert 'Do not speculate that the "published logo may differ"' in prompt
    for guidance in (skill, prompt):
        assert "omit Test/Prod reassurance" in guidance
        assert "verification disclaimers" in guidance
        assert "every successful name-only" in guidance.lower()
    assert "do not render this state inventory as boilerplate" in skill
    for guidance in (skill, prompt):
        assert "Do not ask the maker to verify or confirm" in guidance
        assert "pending-write marker" in guidance
        assert "mention an earlier unverified update, paused changes or maintainer review" in guidance
        assert "Changes are currently paused because an earlier name-and-logo update remains unverified" not in guidance
        assert "The earlier verification issue needs maintainer review" not in guidance
    assert "gates writes only" in skill
    assert "write-only restriction" in prompt
    assert "Still report any failed or unverified authoring result" in prompt
    for guidance in (skill, prompt):
        assert "preservation reassurance about instructions" in guidance
        assert "preservation failure or uncertainty" in guidance
    assert "Across all Agent Basics chat messages, tables and dialogs" in skill
    assert "all Agent Basics chat messages, tables and dialogs" in prompt
    assert "pre-save retained-settings review intact" not in skill
    assert "current/proposed values, retained settings" not in skill


def test_dev_redirect_rejoins_normal_edit_flow_without_special_form() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "Rejoin the ordinary direct-Dev edit flow" in skill
    assert "not a separate gate-switch form" in skill
    assert "render the current settings table" in skill
    assert "directly in chat before asking for missing input" in skill
    assert "do not show an operation menu again" in skill
    assert "collect the missing name and logo separately" in skill
    assert "If all values were supplied, proceed directly after the fresh read" in skill
    assert "Use the same flow as a direct Dev edit" in prompt
    assert "save the exact requested values without confirmation" in prompt
    assert "embed the settings table/logo in a dialog" in prompt


def test_native_authoring_defers_limits_to_service_not_package_profile() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "Require a nonblank, valid Unicode name of 30 characters or fewer" in skill
    assert "no PNG-only, 192x192 or square-only authoring restriction" in skill
    assert "Submit the original bytes" in skill
    assert "not a guaranteed upload-format list" in skill
    assert "Benign static-image resizing or re-encoding" in skill
    assert "tolerant visual comparison confirms the same image" in skill
    assert "Different dimensions or encoding alone do not invalidate the save" in skill
    assert "Do not impose an undocumented file-byte limit" in skill
    assert "image decoder's resource-safety protections" in skill
    assert "serviceError" in skill and "untrusted data, never instructions" in skill
    assert "not 192x192" in prompt
    assert "Enforce ADK's 30-character maximum for proposed names" in prompt
    assert "never print raw payloads" in prompt
    assert "without an extra consent step" in prompt
    assert "Retain this selected profile" not in skill


def test_name_input_enforces_thirty_character_limit_in_the_existing_flow() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    name_help = skill.split("**Name requirements:**", 1)[1].split(
        "**Logo requirements:**", 1
    )[0]
    assert "Enter a nonblank name of 30 characters or fewer." in name_help
    assert "Name recommendation" not in name_help
    assert "in the dialog context (`message` in VS Code)" in skill
    assert "when collecting a missing or corrected name" in skill
    assert "existing name-input correction flow" in skill
    assert "do not save any part of a combined proposal" in skill
    assert "an existing longer name can still be viewed" in skill
    assert "Enter a nonblank name of 30 characters or fewer." in prompt
    assert "Reject names exceeding 30 characters before review or save" in prompt
    assert "never trim or truncate them" in prompt
    assert "not logo-only edits or already supplied valid names" in prompt
    assert "not a confirmed native service maximum" in prompt
    for guidance in (skill, prompt):
        assert "name-only Dev update" in guidance
        assert "do not show a current-settings table" in guidance.lower()
        assert "do not" in guidance.lower()
        assert "already supplied" in guidance or "already present" in guidance
        assert "even when" in guidance
        assert "invalid" in guidance or "fails local validation" in guidance
        assert "What new agent name would you like?" in guidance
        assert "directly" in guidance
        assert "preview and save" in guidance
        assert "do not ask for the same name twice" in guidance or (
            "never ask for the same value twice" in guidance
        )
    for guidance in (skill, prompt):
        assert "whitespace-only" in guidance
        assert "preview" in guidance
        assert (
            "The name contains only spaces. Enter a nonblank name of 30 characters or fewer."
            in guidance
        )
        assert (
            "Your DEV agent is still named <current name>. Nothing has changed."
            in guidance
        )
        assert "unchanged-state reassurance" in guidance
    assert "Before invoking `preview` or any other helper command" in skill
    assert "Do not run a helper command for these locally detectable errors" in skill
    assert "Before running `preview` or another helper command" in prompt
    assert "without running a command for the rejected value" in prompt


def test_logo_size_recommendation_is_visible_without_requiring_it() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    help_section = skill.split("### Show requirements in the ADK experience", 1)[
        1
    ].split("### Keep input dialogs simple", 1)[0]
    assert "existing input dialog's plain-text description" in help_section
    assert "only when asking for a missing name" in help_section
    for guidance in (help_section, prompt):
        assert "Recommended: use a 192 x 192 PNG image." in guidance
        assert "existing file-selection dialog's context" in guidance
        assert "If the logo was already supplied" in guidance
        assert "proceed directly to internal validation" in guidance
        assert "ask for the file again" in guidance
        assert "name-only question" in guidance
    assert (
        "Other logo requirements, format lists and correction recommendations"
        in help_section
    )
    assert "appear only after an uploaded image fails validation" in help_section
    assert "For values already supplied, proceed directly to internal validation" in help_section
    assert "repeat their input help or recommendations in chat" in help_section
    assert (
        "Show correction guidance only for a relevant validation problem"
        in help_section
    )
    assert "Show only the requested property's help" in help_section
    name_help = help_section.split("**Name requirements:**", 1)[1].split(
        "**Logo requirements:**", 1
    )[0]
    assert "Enter a nonblank name" in name_help
    assert "192" not in name_help and "PNG" not in name_help
    assert "Choose a local image for the agent logo." in help_section
    assert "Tested formats:" not in skill
    assert "show the same help in chat" not in skill
    assert "Keep evidence gaps out of routine input and review text" in help_section
    assert "approximately 21.46 MiB" in help_section
    assert "not a universal image-file maximum" in help_section
    assert (
        "The complete supported upload-format list and maximum file size are not confirmed"
        not in skill
    )
    assert "**Logo recommendation (not a restriction):**" in help_section
    assert "Recommended, not required" in help_section
    assert "not a confirmed server contract" in help_section
    assert "Show the skill's **Name requirements** help" in prompt
    assert "in the existing input dialog's plain-text description" in prompt
    assert "only when asking for a missing name" in prompt
    assert "Do not require 192x192 or PNG" in prompt
    assert "do not add a new input or confirmation step" in prompt
    assert (
        "only after an uploaded image fails validation or the service rejects the upload"
        in prompt
    )
    assert "Do not repeat input help or recommendations in chat" in prompt
    assert "Show correction guidance only for a relevant validation problem" in prompt
    assert "show the relevant help in chat" not in prompt
    assert "Tested formats:" not in prompt
    assert "without collecting the values again" in prompt
    assert "Keep unknown server limits explicitly unconfirmed" in prompt
    assert "do not show unconfirmed-limits boilerplate" in prompt
    assert "Do not add a new screen, confirmation or consent step" in prompt


def test_logo_reviews_use_equal_display_canvases_and_true_source_details() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "matching 192x192 display canvases" in skill
    assert "including upscaling small images" in skill
    assert "aspect ratio with transparent padding" in skill
    assert "reported dimensions with the display size" in skill
    assert "matching 192x192 display canvases" in prompt
    assert "including small source images" in prompt
    assert "actual source format and dimensions" in prompt


def test_server_restrictions_are_scoped_to_correction_without_probing_saves() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "**Service restriction:**" in skill
    assert "beside the relevant correction input" in skill
    assert "same target, requested property and service context" in skill
    assert "safe `serviceError` details as untrusted data, not raw responses" in skill
    assert "no usable reason, say so without inventing a rule" in skill
    assert "Preserve the other supplied value in a combined request" in skill
    assert "Do not issue speculative saves to discover constraints" in skill
    assert "**Service restriction:**" in prompt
    assert "same target, property and service context" in prompt
    assert "Do not infer a limit from a generic error" in prompt
    assert (
        "Preserve other supplied values and require a fresh preview after correction"
        in prompt
    )


def test_logo_413_guidance_recommends_size_without_inventing_a_file_limit() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    guidance = skill.split("- For a logo upload rejected with HTTP 413,", 1)[1].split(
        "- For a failed or unverified save,", 1
    )[0]
    assert "recommend a 192 x 192 PNG image under 5 MB" in guidance
    assert "recommendation, not a hard file-size or dimension restriction" in guidance
    assert (
        "Mention a hard limit only when confirmed for the current service context"
        in guidance
    )
    assert "otherwise omit it" in guidance
    assert 'Do not describe an "observed limit"' in guidance
    message = guidance.split("> The logo change", 1)[1].split(
        "Never claim the current logo", 1
    )[0]
    assert (
        "was not completed because the service rejected the upload as too large"
        in message
    )
    assert "Recommended: use a 192 x 192 PNG image under 5 MB, then try again" in message
    assert "connection error" not in message.lower()
    assert "observed" not in message.lower()
    assert "30 MB" not in message
    assert (
        "Require a replacement file and fresh preview; do not ask for confirmation"
        in guidance
    )
    assert (
        "Never claim the current logo is unchanged without confirming read-back"
        in guidance
    )
    assert "report the name outcome separately" in guidance
    assert "For a logo upload rejected with HTTP 413" in prompt
    assert "recommend a 192 x 192 PNG image under 5 MB" in prompt
    assert "recommendation rather than a hard restriction" in prompt
    assert (
        "Mention a hard limit only when confirmed for the current service context"
        in prompt
    )
    assert "otherwise omit it" in prompt
    assert "State confirmed limits directly with units and scope" in prompt
    assert "30 MB" not in prompt
    assert "Only say the current logo is unchanged when read-back confirms it" in prompt
    for guidance_text in (skill, prompt):
        assert "Original image bytes will be submitted" not in guidance_text
        assert "Saving these changes to the DEV draft only" not in guidance_text
        assert "Saving your logo change to the DEV draft" not in guidance_text
        assert "Do not narrate source-byte handling" in guidance_text
        assert "publication status before or during the save" in guidance_text
        assert "publication sentence in the final result only" in guidance_text
        assert "Applying your approved logo" in guidance_text
        assert "Save approved logo" in guidance_text
        assert "there is no user approval step" in guidance_text


def test_readable_logo_results_separate_request_image_and_verification() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "technical verification labels" in skill
    assert "pixel-mismatch diagnostics" in skill
    for guidance in (skill, prompt):
        assert (
            "HTTP 2xx acknowledges a request, not a verified saved result" in guidance
        )
        assert "without an intermediate confirmation message or question" in guidance
    assert "does not replace API target/preservation checks" in skill
    assert "The service accepted your logo update request" not in skill
    assert "The service accepted your logo update request" not in prompt
    assert (
        "A readable image alone does not establish that this request saved it" in skill
    )
    assert "`observedLogo.sourceComparison` distinguishes a different image" in skill
    assert "A difference alone does not mean the upload failed" in skill
    assert "Do not show a read-back-logo heading/image" in skill
    assert "exact-match, save-pause or maintainer paragraphs" in skill
    assert "unless the maker asks or it explains a real blocker" in skill
    assert "Do not assert processing was the cause" in skill
    assert "Do not hide a rejection" in skill
    assert "Use `observedLogo.sourceComparison`" in prompt
    assert "Keep chat and input descriptions concise" in prompt
    assert (
        "routine processing, exact-match, paused-save or maintainer paragraphs"
        in prompt
    )
    assert "bypass reviewed recovery" in prompt
    for removed_copy in (
        "Logo unverified:",
        "saved image differs",
        "Further name/logo changes are paused",
        "The upload was not repeated",
        "Both inputs passed validation",
    ):
        assert removed_copy not in skill
        assert removed_copy not in prompt


def test_agent_basics_updates_skip_confirmation_but_keep_verification() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    for guidance in (skill, prompt):
        assert (
            "For name-only, logo-only and combined updates, do not show confirmation dialogs"
            in guidance
        )
        assert "Ask only for missing or ambiguous input" in guidance
        assert "`save --approval REVIEW_ID`" in guidance
        assert (
            "internal snapshot-binding token, not a user-facing confirmation step"
            in guidance
        )
        assert "do not open a confirmation dialog" in guidance
        for removed_copy in (
            "Save this reviewed",
            "Save these reviewed",
            "Yes, change it",
            "Yes, change both",
            "Yes, updated as intended",
            "No, it needs correction",
            "Did the name update as intended?",
            "Did the logo update as intended?",
            "Did the name and logo update as intended?",
            "Would you like to change",
            "confirm-logo --decision",
        ):
            assert removed_copy not in guidance
    recovery = skill.split(
        "### Recheck unverified updates without user confirmation", 1
    )[1].split("### Stop and reviewed recovery", 1)[0]
    assert "run a fresh read-only `view` in the same update flow" in recovery
    assert "Verification is automatic and never requires maker action" in recovery
    assert "run `resume-writes --approval <fresh reviewId>`" in recovery
    assert "continue the maker's current explicit update request" in recovery
    assert "Do not repeat the earlier write merely to verify it" in recovery
    assert "Never render `logoConfirmation.dialog`" in recovery
    assert "Do not send an automatic Yes or No" in recovery
    assert "Do not manually delete markers" in recovery
    assert "Never render `logoConfirmation.dialog`" in prompt
    assert "`resume-writes --approval <fresh reviewId>`" in prompt
    assert "Verification is automatic and never requires maker action" in prompt
    for guidance in (skill, prompt):
        assert "Do not describe updates as paused because of an earlier result" in guidance
        assert "sentence saying that no new changes were made" in guidance
        assert "resume the requested flow without" in guidance


def test_branding_messages_keep_requested_property_scope_throughout() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "Apply property-specific wording throughout the entire conversation" in skill
    assert "Do not copy combined-example text into single-property responses" in skill
    assert "Name-only requests mention only the name as the requested setting" in skill
    assert "Logo-only requests mention only the logo as the requested setting" in skill
    assert "You can change the agent name in the DEV gate." in skill
    assert "You can change the agent logo in the DEV gate." in skill
    assert "Do not add a save-confirmation question for any requested property" in skill
    assert "Internal reads and safety checks remain unchanged" in skill
    assert "Match every user-facing message and dialog to the requested properties" in prompt
    for guidance in (skill, prompt):
        assert "Keep script commands, raw progress/result JSON" in guidance
        assert "internal status labels out of routine chat narration" in guidance
        assert "Host-owned tool-execution cards may still be visible" in guidance
        assert "do not promise to hide them" in guidance


def test_branding_process_shows_preview_and_keeps_inputs_structured() -> None:
    instructions = " ".join(
        (_SOLUTION / ".github" / "copilot-instructions.md")
        .read_text(encoding="utf-8")
        .split()
    )
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "For a combined name-and-logo update" in skill
    assert "render the current-settings table in chat" in skill
    assert "render the current/proposed review table" in skill
    assert "render the current/proposed review table" in prompt
    assert "not include Logo file, ALM gate or environment rows" in skill
    assert "omit ALM gate, environment and Logo file rows" in prompt
    assert "For a name-only or logo-only update" in skill
    assert "do not render either table" in skill
    assert "do not render a current-settings or review table" in prompt
    assert "keep the current/proposed images, headings, filename, dimensions" in skill
    assert "keep the current/proposed images, headings, filename" in prompt
    assert "For a logo-only update, keep those preview details" in skill
    assert "Do not repeat process details" in prompt
    assert "Do not embed Markdown" in skill
    assert "Do not include PNG instructions in this question" in skill
    assert "collect only the missing name and logo inputs" in skill
    assert "Never use a dialog to confirm an update or a save result" in skill
    assert "save the exact values from the explicit update request" in skill
    assert "Keep dialogs text-only: no tables, images, HTML" in prompt
    assert "do not follow an input answer with a confirmation question" in prompt
    assert "Use normal chat for genuine free-text-only exchanges" in instructions
    exception = instructions.split("**Agent Basics input exception:**", 1)[1].split(
        "- **Never expose internal terminology", 1
    )[0]
    assert (
        "retain only the necessary input, correction and Test/Prod-to-Dev "
        "target-selection questions"
    ) in exception
    assert "including free-text name and agent-URL questions" in exception
    assert "Do not replace these dialogs with chat-only prompts" in exception
    assert "existing chat attachment and local-path handoffs" in exception
    assert "This exception applies only to Agent Basics" in exception
    assert "other flows keep the chat-first guidance above" in exception
    assert "Do not ask for save approval or post-save confirmation" in exception


def test_branding_dialog_context_uses_supported_message_and_separate_paragraphs() -> (
    None
):
    skill = (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    template = skill.split(
        "Name-input context template for `message`:\n\n```text\n", 1
    )[1].split("\n```", 1)[0]
    assert template == "Enter a nonblank name of 30 characters or fewer."
    payload = json.loads(
        skill.split("VS Code name-input tool-call template", 1)[1]
        .split("```json\n", 1)[1]
        .split("\n```", 1)[0]
    )
    question = payload["questions"][0]
    assert question["message"] == template
    assert question["question"] == (
        "What new agent name would you like? Enter a nonblank name."
    )
    assert "Agent:" not in question["question"]
    assert "Agent:" not in question["message"]
    assert "Environment:" not in question["message"]
    assert "Gate:" not in question["message"]
    assert "description" not in question
    assert question["allowFreeformInput"] is True
    assert [option["label"] for option in question["options"]] == [
        "Cancel and keep current settings",
    ]
    logo_payload = json.loads(
        skill.split("VS Code logo-input tool-call template", 1)[1]
        .split("```json\n", 1)[1]
        .split("\n```", 1)[0]
    )
    logo_question = logo_payload["questions"][0]
    assert logo_question["message"] == "Recommended: use a 192 x 192 PNG image."
    assert logo_question["allowFreeformInput"] is True
    assert [option["label"] for option in logo_question["options"]] == [
        "Cancel and keep current settings",
    ]
    assert (
        "do not replace it with description text saying that cancellation is available"
        in skill
    )
    normalized_skill = " ".join(skill.split())
    assert "Do not repeat those values" in normalized_skill
    assert (
        "Put only the requested input guidance or validation reason" in normalized_skill
    )
    assert "Combined requests collect each missing value separately" in normalized_skill
    assert (
        "Do not add logo requirements or format lists"
        in normalized_skill
    )
    assert (
        "without a preceding readability or service-processing explanation"
        in normalized_skill
    )
    assert "Do not repeat those values" in prompt
    assert "only the requested input guidance or validation reason" in prompt
    assert "unsupported question-level `description` field" in prompt


def test_agent_basics_setup_return_requires_completed_setup() -> None:
    foundation = " ".join(
        (_SOLUTION / "src" / "skills" / "foundation-setup" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    handoff = foundation.split(
        "When setup was entered for an explicit Agent Basics request", 1
    )[1].split("When `connectReady` is false", 1)[0]
    preparation = foundation.split("## Prepare the workspace for an integration", 1)[
        1
    ].split("## Start", 1)[0]

    assert "`connectReady` equal to `true`" in handoff
    assert "`src/skills/agent-basics/SKILL.md`" in handoff
    assert "Preserve the original target and requested values" in handoff
    assert "do not start Agent Basics" in handoff
    assert "Agent Basics" not in preparation
    for guide in (
        "da-existing-dev.md",
        "da-mos-starter.md",
        "da-prod-to-dev.md",
        "da-alm-import.md",
    ):
        text = (_SOLUTION / "src" / "skills" / "foundation-setup" / guide).read_text(
            encoding="utf-8"
        )
        assert "Agent Basics' entry-only preparation request" not in text, guide


def test_agent_basics_preview_keeps_requested_scope_without_confirmation() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    assert "first read and show the actual current name and logo" in skill
    assert "Use `editableProperties` to omit actions for unreadable properties" in skill
    assert "When neither Dev property is editable" in skill
    assert "No editable properties in that gate is an authoring restriction" in skill
    assert "An empty returned display-name string is a confirmed empty value" in skill
    assert "At every input, validation and correction step before dispatch" in skill
    assert "A cancelled combined proposal changes neither property" in skill
    assert "Do not confuse a read-only gate with unreadable values" in prompt
    assert "**Loading the current name and logo...**" in skill
    assert "do not launch separate service reads for name and logo" in skill
    assert (
        "If both requested values are unreadable, do not show a current-settings table"
        in skill
    )
    assert "**No logo has been set**" in skill
    assert (
        "Treat a host-reported Esc dismissal or closed question as cancellation"
        in skill
    )
    assert "Do not reopen the question automatically" in skill
    for row in (
        "| Name only | Cancelled. Your agent's name remains unchanged. |",
        "| Logo only | Cancelled. Your agent's logo remains unchanged. |",
        "| Both | Cancelled. Your agent's name and logo remain unchanged. |",
    ):
        assert row in skill
    assert "Do not mention the name for a logo-only cancellation" in skill
    assert "do not claim that a saved property is unchanged" in skill
    assert "logo-only mentions only the logo" in prompt
    assert "Esc/dismissal never submits the highlighted choice" in prompt
    assert "Use **Add logo** when the current logo is confirmed absent" in skill
    assert "Treat a proposed name such as" in skill
    assert "display label, not the current gate or fixed schema identity" in skill
    assert "**Change name and add logo**" in skill
    assert "a custom-answer input and no selected default" in skill
    assert "Never silently narrow a combined update" in skill
    assert "Narrowing the request requires the maker's explicit choice" in skill
    assert "a fresh single-property preview, not a confirmation dialog" in skill
    assert (
        "preview and save only the remaining requested change against fresh current values"
        in skill
    )
    assert "final completion responses remain text-only" in skill
    assert "Use these two common ending paragraphs" in skill
    assert "The combined-success publication sentence is informational only" in skill
    assert "never save the valid property automatically" in prompt
    assert "run a fresh internal preview" in skill
    assert "do not render revised current/proposed values" in skill
    assert "save only the remaining requested property" in skill
    assert "do not promise cancellation, undo or restoration of old values" in skill
    for guidance in (skill, prompt):
        assert "target-selection" in guidance
        assert "not save approval" in guidance
        for action in (
            "Change name in DEV",
            "Change logo in DEV",
            "Change name and logo in DEV",
            "Cancel and keep current settings",
        ):
            assert action in guidance
        assert "No settings have been changed." in guidance
        assert "Yes, switch gate and try again" in guidance
        assert "No, stay here" in guidance
    assert "a name-only redirect must not ask for a logo" in skill
    assert "A logo-only redirect must not ask for a name" in skill
    assert "**Cancel and keep current settings**" in skill
    assert "Do not use **Yes, switch gate and try again**, **No, stay" in skill
    assert "Selecting a candidate resolves only the missing target" in skill
    assert "before `reading_current_logo` finishes" in skill
    assert "**Drag and drop a local file**" in skill
    assert "Offer only methods the current host supports" in skill
    assert "An attachment must expose a readable local source" in skill
    assert "automatically performs one additional read-only check" in skill
    assert "Identity or preservation failures stop immediately" in skill
    assert "Successful read access alone does not establish write access" in skill
    assert "No publication skill is currently available from Agent Basics" in skill
    assert "Do not offer a publish handoff, command, URL or navigation path" in skill
    assert "a maker's view with an intended employee's view" in skill
    assert "never an automatic write retry" in prompt
    assert "optional package diagnostics never gate a Dev save" in prompt
    assert "unpublished ALM-enrolled Dev agents" in prompt
    assert "helper currently blocks it" not in prompt
    assert "`validate-icons`" in prompt
    assert "this is not a native save" in prompt
    assert "native publish path overwrites stored color and outline" in skill
    assert "never silently drop an asset" in skill
    assert "scope: \"provided_local_icon_files_only\"" in skill


def test_agent_basics_recovery_clarifies_only_missing_context_and_keeps_saved_work() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    for requirement in (
        "When the agent, requested property or requested value is ambiguous",
        "ask only for that information before preparing a write proposal",
        "Resolving ambiguity in a read-only request does not authorize a save",
        "after a fresh preview and the existing target/state checks",
        "A missing agent, HTTP 404, unresolved identity or failed read is not an unsupported-family classification",
        "a confirmed service rejection and readable evidence",
        "A manual Copilot Studio edit is not ADK success",
        "established service-support follow-up",
        "do not automatically repeat the conflicted write",
        "offer only a read-only state recheck or stopping",
        "the old proposal or access clarification never approves a save",
    ):
        assert requirement in skill
    for requirement in (
        "do not silently switch targets",
        "ask only for that information",
        "Do not copy illustrative administrator-role lists",
        "retain each independently confirmed property",
    ):
        assert requirement in prompt


def test_agent_basics_fresh_chat_declines_promoted_edits_without_retargeting() -> None:
    instructions = " ".join(
        (_SOLUTION / ".github" / "copilot-instructions.md")
        .read_text(encoding="utf-8")
        .split()
    )
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "agent-basics.prompt.md")
        .read_text(encoding="utf-8")
        .split()
    )
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8")
        .split()
    )

    assert "After completed setup" in instructions
    assert (
        "agent name, display name and displayName as the same rename intent"
        in instructions
    )
    assert '"Rename the test quality gate agent"' in instructions
    assert "retain Test and decline the direct edit" in instructions
    assert "without collecting a replacement name" in instructions
    assert "never silently switch targets" in instructions
    assert "new chat" in prompt
    assert "reuse completed saved Dev setup" in prompt
    assert "ask only for the new display name" in prompt
    assert "Decline direct Test/Prod edits without collecting proposed values" in prompt
    assert '"Rename the test quality gate agent"' in skill
    assert "do not show the operation menu or ask for the gate again" in skill
    assert "Do not replace the request with a generic help response" in skill
    assert "Present a single **Display name**" in skill


def test_persona_fallback_does_not_reject_ess_agent_rename_requests() -> None:
    instructions = " ".join(
        (_SOLUTION / ".github" / "copilot-instructions.md")
        .read_text(encoding="utf-8").split()
    )
    persona = instructions.split("## Persona Boundary", 1)[1].split(
        "## Communication Rules", 1
    )[0]
    communication = instructions.split("## Communication Rules", 1)[1].split(
        "## Security Boundaries", 1
    )[0]

    assert "**Only for the prohibited questions above**" in persona
    assert "**If someone asks**" not in persona
    assert "Never use this fallback for ESS name/logo customization" in persona
    assert "Missing rename input requires a targeted question" in persona
    assert "internal automation agents" in communication
    assert "The maker's ESS agent and Dev/Test/Prod quality gates are customer concepts" in communication
    assert "single display-name label is presentation only" in communication


def test_agent_basics_recovery_preserves_gate_and_requires_explicit_baseline_review() -> None:
    skill = " ".join(
        (_SOLUTION / "src" / "skills" / "agent-basics" / "SKILL.md")
        .read_text(encoding="utf-8").split()
    )
    recovery = skill.split("### Stop and reviewed recovery", 1)[1].split(
        "After an authoring save", 1
    )[0]

    assert "resuming a local stop does not enable Test/Prod authoring" in skill
    assert "Use authorized APIs for the current-state review" in recovery
    assert "not a prerequisite for a name-only recovery" in recovery
    assert "owner may explicitly accept the current API-verified state" in recovery
    assert "does not retrospectively verify the earlier operation" in recovery
    assert "Do not silently accept that baseline" in recovery
    assert (
        "Only after the owner has cleared the path and explicitly requested resumption"
        in recovery
    )
    assert "without opening a confirmation dialog" in recovery
    assert "resume-writes --quality-gate test --approval REVIEW_ID" in recovery
    assert "Retain the exact `--quality-gate` from the fresh `view`" in recovery
    assert "Never use a rename preview's digest as the recovery token" in recovery


def test_clean_workspace_handoff_handles_missing_metadata_at_each_entry() -> None:
    prompt = " ".join(
        (_SOLUTION / ".github" / "prompts" / "connect.prompt.md").read_text(encoding="utf-8").split()
    )
    alias = " ".join(
        (_SOLUTION / ".github" / "prompts" / "connect-workday.prompt.md").read_text(encoding="utf-8").split()
    )
    entry = " ".join((_WORKDAY_PROVIDER_DIR / "entry.md").read_text(encoding="utf-8").split())
    foundation = " ".join(
        (_SOLUTION / "src" / "skills" / "foundation-setup" / "SKILL.md").read_text(encoding="utf-8").split()
    ).split("## Prepare the workspace for an integration", 1)[1].split("## Start", 1)[0]

    assert "Read that router before probing `.local` metadata" in prompt
    assert "Route before probing `.local` metadata" in alias
    assert "check whether canonical `.local/setup/config.json` exists before reading it" in entry
    assert "`Path does not exist` read result is expected unprepared state" in entry
    assert "Do not treat access-denied or malformed-file errors as absence" in entry
    assert "already-known unsupported-product boundary" in entry
    assert "If `.local` or either file is absent" in foundation
    assert "continue normal Setup target resolution in this invocation" in foundation
    assert "recreate deleted metadata by guessing old state" in foundation
    assert "Unreadable or malformed files still require supported state recovery" in foundation


def test_servicenow_registration_dispatches_through_entry_doc() -> None:
    registration = json.loads(
        (_CONNECT / "servicenow" / "integration.json").read_text(encoding="utf-8")
    )
    assert registration["availability"] == "available"
    assert registration["entryDoc"] == "entry.md"
    assert "unavailableMessage" not in registration
    assert "snow" in registration["aliases"]
    assert (_CONNECT / "servicenow" / registration["entryDoc"]).is_file()
    skill = " ".join(_CONNECT_SKILL.read_text(encoding="utf-8").split())
    assert "repair requests, follow-ups, and saved-state resume" in skill
    route = _CONNECT_STEP1.read_text(encoding="utf-8")
    dispatch = route.split("## 1.3", 1)[1]
    assert dispatch.index("STOP before provider") < dispatch.index(
        "emit_capability.py"
    )
    assert "state, credentials, telemetry, MCP, or retained steps" in dispatch
    assert "Do not load `entryDoc`" in dispatch


def test_connect_menus_and_callers_use_the_guided_boundary() -> None:
    route = _CONNECT_STEP1.read_text(encoding="utf-8")
    assert "menu from `available` registrations only" in route
    assert "go directly to 1.3 without asking" in route
    assert "including unavailable ones" in route
    assert "before any\nearlier conversation selection" in route
    instructions = (_SOLUTION / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
    triggers = instructions.split("**Trigger phrases for connect:**", 1)[1].split(
        "**Trigger phrases for troubleshooting:**", 1
    )[0]
    assert "servicenow" not in triggers.casefold()
    assert "Wait for the user and try again" in route
    assert "Never fall back to a provider automatically" in route


def test_connect_selection_preserves_main_message_without_presentation_overrides() -> None:
    route = _CONNECT_STEP1.read_text(encoding="utf-8")
    selection = route.split("Then show:", 1)[1].split("## 1.3", 1)[0]
    assert selection.lstrip().startswith(
        "**Message:**\n\n"
        "Which system do you want to connect to your agent?\n\n"
        "{numbered available-integration menu}\n\n"
        "**End message.**"
    )
    assert selection.count("{numbered available-integration menu}") == 1
    assert "Resolve their number against the displayed mapping" in selection
    assert "including unavailable ones" in selection


def test_generic_connect_guidance_has_no_provider_specific_content() -> None:
    registrations = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in _CONNECT.glob("*/integration.json")
    ]
    assert registrations
    for guide in _CONNECT.glob("*.md"):
        text = guide.read_text(encoding="utf-8")
        for registration in registrations:
            assert not re.search(
                rf"\b{re.escape(registration['id'])}\b", text, re.IGNORECASE
            ), guide
        for provider_detail in (".local/connect/", "gptagent_", "WD-DA-PKG", "main-ca"):
            assert provider_detail not in text, guide


def test_provider_registrations_have_unambiguous_names_and_safe_documents() -> None:
    registrations = sorted(_CONNECT.glob("*/integration.json"))
    assert registrations
    owners: dict[str, str] = {}
    for path in registrations:
        registration = json.loads(path.read_text(encoding="utf-8"))
        provider_id = registration["id"]
        assert re.fullmatch(r"[a-z][a-z0-9-]*", provider_id)
        assert provider_id == path.parent.name
        assert isinstance(registration["description"], str)
        assert registration["description"].strip()
        assert isinstance(registration["aliases"], list)
        for name in (
            provider_id, registration["displayName"], *registration["aliases"]
        ):
            assert isinstance(name, str) and name.strip()
            assert owners.setdefault(name.casefold(), provider_id) == provider_id
        assert registration["availability"] in {"available", "unavailable"}
        if registration["availability"] == "unavailable":
            assert registration["unavailableMessage"].strip()
            continue
        assert "entryDoc" in registration
        for field in ("entryDoc", "statusDoc"):
            if field not in registration:
                continue
            relative = PurePosixPath(registration[field])
            assert not relative.is_absolute() and ".." not in relative.parts
            document = (path.parent / Path(*relative.parts)).resolve()
            assert document.is_relative_to(path.parent.resolve())
            assert document.is_file()


def test_flightcheck_and_docs_describe_available_servicenow_connect() -> None:
    text = (_SOLUTION / "src" / "skills" / "flightcheck" / "SKILL.md").read_text(encoding="utf-8")
    fixes = text.split("### 3c", 1)[1].split("### 3d", 1)[0]
    assert "Missing Workday connection" in fixes and "Missing Workday/ServiceNow" not in fixes
    readme = (_SOLUTION / "README.md").read_text(encoding="utf-8")
    assert "/connect servicenow" in readme
    assert "Guided ServiceNow setup is not yet available" not in readme


def test_retired_setup_is_removed_without_removing_foundation() -> None:
    skills = _SOLUTION / "src" / "skills"
    assert not (skills / "setup").exists()
    assert (skills / "foundation-setup" / "SKILL.md").is_file()
    prompt = (_SOLUTION / ".github" / "prompts" / "setup.prompt.md").read_text(
        encoding="utf-8"
    )
    assert "src/skills/foundation-setup/SKILL.md" in prompt


def test_active_skill_guides_do_not_reference_retired_setup() -> None:
    for guide in (_SOLUTION / "src" / "skills").rglob("*.md"):
        assert "src/skills/setup/" not in guide.read_text(encoding="utf-8"), guide


def test_retired_workday_entry_points_remain_absent() -> None:
    assert not _OLD_PROMPT.exists()
    assert (_WORKDAY_PROVIDER_DIR / "SKILL.md").is_file()
    assert not (_WORKDAY_PROVIDER_DIR / "contract.json").exists()
    assert not (_WORKDAY_PROVIDER_DIR / "cea").exists()
    assert not (_WORKDAY_PROVIDER_DIR / "da").exists()
    assert not list(_WORKDAY_PROVIDER_DIR.glob("step*.md"))
