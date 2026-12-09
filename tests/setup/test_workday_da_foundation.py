# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Structural guards for the simplified Workday DA lifecycle."""

from pathlib import Path


_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKDAY_DA = (
    _REPO_ROOT
    / "solutions"
    / "ess-maker-skills"
    / "src"
    / "skills"
    / "connect"
    / "workday"
)


def test_lifecycle_has_one_json_state_authority() -> None:
    skill = (_WORKDAY_DA / "SKILL.md").read_text(encoding="utf-8")
    schema = (_WORKDAY_DA / "shared" / "config-schema.md").read_text(
        encoding="utf-8"
    )

    assert "scripts/workday_connect.py" in skill
    assert ".local/connect/workday-da/config.json" in skill
    assert "must not edit this file directly" in schema
    assert '"schemaVersion": 12' in schema
    assert '"substage": "not-started"' in schema
    assert "config.pre-v12.json" in schema
    assert '"tenantFoundation": null' in schema
    assert "Markdown state mirror" in schema
    assert not (_WORKDAY_DA / "tasks.md").exists()
    assert not (_WORKDAY_DA / "shared" / "checklist-updater.md").exists()
    assert not (_WORKDAY_DA / "shared" / "permission-gate.md").exists()


def test_orchestrator_exposes_exactly_six_customer_phases() -> None:
    skill = (_WORKDAY_DA / "SKILL.md").read_text(encoding="utf-8")

    for phase in (
        "Preflight",
        "Microsoft Entra",
        "Workday administrator",
        "Connections",
        "Runtime configuration",
        "Maker validation",
    ):
        assert phase in skill
    assert "21" not in skill
    assert "DA1.1" not in skill
    assert "setupStatus" not in skill


def test_entra_and_workday_identifiers_keep_roles_without_forced_formats() -> None:
    entra = (_WORKDAY_DA / "provision-entra-app.md").read_text(
        encoding="utf-8"
    )
    tenant = (_WORKDAY_DA / "configure-tenant.md").read_text(
        encoding="utf-8"
    )
    schema = (_WORKDAY_DA / "shared" / "config-schema.md").read_text(
        encoding="utf-8"
    )

    for text in (entra, tenant, schema):
        assert "administrator-confirmed" in text.casefold()
    assert "do not choose the first or default" in " ".join(entra.split())
    assert "Never require a tenant-derived value" in tenant
    assert "no tenant-derived requirement" in schema
    assert (
        "Never select an application by display name alone"
        in " ".join(entra.split())
    )
    assert "their strings may match" in schema
    assert "no forced prefix" in schema
    assert "never generate a URI or URI list" in schema
    assert "administrator-confirmed `entraAppIdUri`" in entra
    assert "entra-handoff" in entra
    assert "workday-admin-packet" in tenant
    assert "--discovery-file" in entra
    assert "--verification-worksheet-file" in entra
    assert "--discovery-json" not in entra
    assert "--verification-json" not in entra
    assert "does not authenticate the maker" in " ".join(entra.split())
    assert "guided handoff to the Entra app administrator" in " ".join(
        entra.split()
    )
    assert "Enter the Workday tenant name, or paste a Workday" in entra
    assert "controller safely extracts the tenant name" in entra
    assert "Do not ask the maker to paste the full signed-in URL" not in entra
    assert "retired Dataverse-based installation procedures" in entra
    assert 'broad "everything is done" confirmation' in entra
    assert (
        '"all good", "continue", or "proceed"' in " ".join(entra.split())
    )
    assert "captureInstructions" in entra
    assert "python scripts/workday_connect.py entra-handoff" in entra
    assert "Your tenant values" in entra
    normalized_entra = " ".join(entra.split())
    assert "](assets/entra-admin-workbook.xlsx)" in entra
    assert "workbook is the single capture worksheet" in normalized_entra
    assert "Save the completed Microsoft Entra administrator workbook" in entra
    assert "Do not ask the maker to paste the worksheet" in normalized_entra
    assert "Do not replay the full worksheet" in entra
    assert "Certificate valid from" not in entra
    assert "provide its full path again" in entra
    for removed_header in (
        "Directory tenant ID",
        "Enterprise app Object ID",
        "App registration Object ID",
        "Application ID URIs",
        "Reply URLs",
        "Microsoft Entra Identifier",
        "Login URL",
        "Scope ID",
    ):
        assert f'"header": "{removed_header}"' not in entra
    assert "do not edit the original" in entra


def test_preflight_explains_silent_auth_and_current_phase() -> None:
    skill = (_WORKDAY_DA / "SKILL.md").read_text(encoding="utf-8")
    preflight = (_WORKDAY_DA / "install-extension.md").read_text(
        encoding="utf-8"
    )

    assert "### Current phase: {title}" in skill
    assert "A browser opens only when there is no valid cached session" in preflight
    assert "silent reuse does not mean the checks were skipped" in preflight
    assert "Preflight checks completed" in preflight


def test_manual_handoff_is_one_packet_not_row_attestations() -> None:
    tenant = (_WORKDAY_DA / "configure-tenant.md").read_text(
        encoding="utf-8"
    )
    normalized = " ".join(tenant.split())

    assert "one administrator handoff" in tenant
    assert "Workday administrator details" not in tenant
    assert "](assets/workday-admin-workbook.xlsx)" in tenant
    assert "workbook is the single capture worksheet" in normalized
    assert "**Workday administrator handoff**" in normalized
    assert "Your tenant values" in normalized
    assert (
        "do not repeat an **Information to return to the maker**"
        in normalized
    )
    assert "identityProviderQuestion" in tenant
    assert "Microsoft Entra ID" in tenant
    assert "Okta" in tenant
    assert "Ping Identity" in tenant
    assert "Another sign-in provider" in tenant
    assert "No enabled SAML row" in tenant
    assert "I'm not sure" in tenant
    assert "Existing non-Entra federation coexistence or transition" in tenant
    assert "add a separate Microsoft Entra SAML row" in normalized
    assert (
        "controlled transition of only the target employee environment"
        in tenant
    )
    assert "Do not restart the Entra handoff" in tenant
    assert "resume here after approval" in tenant
    assert "stop before\n  showing certificate" not in tenant
    assert "Do not infer a match from the provider choice alone" in normalized
    assert "certificateSelectionQuestion" in tenant
    assert (
        "The certificate transferred from the completed Entra handoff"
        in tenant
    )
    assert "A different existing Workday certificate" in tenant
    assert "No certificate is selected" in tenant
    assert "Never suggest, prefill, or ask the administrator to confirm" in tenant
    assert '"header": "Certificate name"' not in tenant
    assert "Save the completed Workday administrator workbook" in tenant
    assert '"header": "Identity provider"' not in tenant
    assert '"header": "Authentication policy"' in tenant
    assert '"header": "Network readiness"' not in tenant
    assert "scoped to the ESS OAuth client identity" in normalized
    assert "not a required worksheet attestation" in normalized
    assert "Power Platform managed-connector outbound IP ranges" in normalized
    assert "connection and runtime tests as the reachability evidence" in normalized
    assert "Do not add `recommended`" in tenant
    assert "correct those cells in the same workbook" in tenant
    assert "Do not reopen a sequence of individual questions" in normalized
    assert (
        "rejects missing mandatory labels, duplicate labels, unknown labels, "
        "formulas, and unsafe workbook content"
        in normalized
    )
    assert "--response-worksheet-file" in tenant
    assert "Enter a JSON string array" not in tenant
    assert 'Enter a JSON array of {' not in tenant
    assert "API client access" in tenant
    assert "Required employee access" in tenant
    assert "Additional scenario domains" not in tenant
    assert "Domain | supported scenario" not in tenant
    assert '"header": "Authorization"' not in tenant
    assert '"header": "Authorization retest"' not in tenant
    assert '"all good", "continue", or "proceed"' in tenant


def test_administrator_worksheets_use_controller_parsing_contract() -> None:
    skill = (_WORKDAY_DA / "SKILL.md").read_text(encoding="utf-8")
    entra = (_WORKDAY_DA / "provision-entra-app.md").read_text(
        encoding="utf-8"
    )
    tenant = (_WORKDAY_DA / "configure-tenant.md").read_text(
        encoding="utf-8"
    )
    install = (_WORKDAY_DA / "install-extension.md").read_text(
        encoding="utf-8"
    )
    matrix = (
        _REPO_ROOT
        / "solutions"
        / "ess-maker-skills"
        / "src"
        / "reference"
        / "ess-docs"
        / "flightcheck"
        / "validation-matrix.md"
    ).read_text(encoding="utf-8")
    normalized_skill = " ".join(skill.split())

    assert "only exception" in normalized_skill
    assert "controller's worksheet parser" in normalized_skill
    assert "full local path to the completed `.xlsx` file" in normalized_skill
    assert "Save the completed Microsoft Entra administrator workbook" in entra
    assert "including the header and every row" not in entra
    assert "--verification-worksheet-file" in entra
    assert "entra-verification.json" not in entra
    assert "--response-worksheet-file" in tenant
    assert "workday-admin-response.json" not in tenant
    assert "environment and capacity evidence is inherited" not in matrix
    assert "environment and capacity evidence" not in install
    assert "do not move to another field" in " ".join(tenant.split())
    assert "search workspace files" in tenant
    assert "CHECKPOINT_RESULT" not in tenant
    assert "ACK=true" not in tenant
