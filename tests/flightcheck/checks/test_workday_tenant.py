# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Unit tests for checks/workday_tenant.py (skill-4 configure-workday-tenant).

Pure-logic tests (no network, no clients). The two skill-4 checkpoints are
always-MANUAL attestations that read only ``runner.config`` — Workday exposes
no queryable admin API the kit can reach, so there is nothing to mock. Per the
cardinal cassette rule in ``tests/AGENTS.md`` (which excludes tests of the
kit's pure-logic helpers), no cassette/mock tier is required.

Each assertion pins something an operator or a downstream skill relies on: the
MANUAL contract (never PASSED, never fails readiness), the echoed connection
values, the remediation naming the exact Workday admin screens, and the
never-raise WARNING guard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from flightcheck.checks.workday_tenant import (
    _NOT_CAPTURED,
    run_workday_tenant_checks,
)
from flightcheck.runner import Priority, Role, Status


@dataclass
class _MinimalRunner:
    """Stand-in for FlightCheckRunner. ``run_workday_tenant_checks`` reads
    only ``runner.config``."""

    config: Any = field(default_factory=dict)


class _BoomConfig:
    """A config object whose ``.get`` raises — exercises the per-emitter
    WARNING guard without any network. Truthy so ``config or {}`` keeps it."""

    def __bool__(self) -> bool:
        return True

    def get(self, *_a: Any, **_k: Any):
        raise RuntimeError("boom")


_FULL_CONFIG = {
    "oauthClientId": "WD_CLIENT_XYZ",
    "tokenEndpoint": "https://wd2-impl-services1.workday.com/ccx/oauth2/acme/token",
    "tenant": "acme_dpt1",
    "restBaseUrl": "https://wd2-impl-services1.workday.com/ccx/api",
    "soapBaseUrl": "https://wd2-impl-services1.workday.com/ccx/service",
    "workdaySamlEntityId": "http://www.workday.com/acme_dpt1",
}


def _by_id(results):
    return {r.checkpoint_id: r for r in results}


class TestEmitsBothCheckpoints:
    def test_emits_exactly_two_manual_checkpoints(self):
        results = run_workday_tenant_checks(_MinimalRunner(config=_FULL_CONFIG))
        assert [r.checkpoint_id for r in results] == [
            "WD-API-CLIENT-001",
            "WD-TENANT-001",
        ]
        assert all(r.status == Status.MANUAL.value for r in results)

    def test_category_priority_and_roles(self):
        by_id = _by_id(
            run_workday_tenant_checks(_MinimalRunner(config=_FULL_CONFIG))
        )
        api = by_id["WD-API-CLIENT-001"]
        tenant = by_id["WD-TENANT-001"]
        assert api.category == "Workday Tenant"
        assert tenant.category == "Workday Tenant"
        # WD-API-CLIENT-001 is CRITICAL (S4.1), WD-TENANT-001 is HIGH (S4.2/3).
        assert api.priority == Priority.CRITICAL.value
        assert tenant.priority == Priority.HIGH.value
        assert api.roles == [Role.WORKDAY_ADMIN.value]
        assert tenant.roles == [Role.WORKDAY_ADMIN.value]


class TestConfigPresentEchoesValues:
    def test_api_client_echoes_client_id_and_token_endpoint(self):
        by_id = _by_id(
            run_workday_tenant_checks(_MinimalRunner(config=_FULL_CONFIG))
        )
        api = by_id["WD-API-CLIENT-001"]
        assert "WD_CLIENT_XYZ" in api.result
        assert _FULL_CONFIG["tokenEndpoint"] in api.result
        # Attests the required registration facts a Workday admin must confirm.
        assert "SAML ******" in api.result
        assert "Include Workday Owned Scope = Yes" in api.result
        # Remediation names the Workday screens and the ordering rule.
        assert "Register API Client" in api.remediation
        assert "View API Client" in api.remediation
        assert "signed-in employee setup" in api.remediation

    def test_tenant_echoes_connection_fields(self):
        by_id = _by_id(
            run_workday_tenant_checks(_MinimalRunner(config=_FULL_CONFIG))
        )
        tenant = by_id["WD-TENANT-001"]
        for value in (
            "acme_dpt1",
            _FULL_CONFIG["restBaseUrl"],
            _FULL_CONFIG["soapBaseUrl"],
            _FULL_CONFIG["workdaySamlEntityId"],
        ):
            assert value in tenant.result
        assert "Service Provider ID" in tenant.result
        assert "api://" not in tenant.result
        assert "Tenant Setup - Security" in tenant.remediation
        assert "intended employees" in tenant.remediation
        assert "Do not invent an OAuth-client condition" in tenant.remediation
        assert "no policy change or activation is required" in tenant.result

    @pytest.mark.parametrize(
        "saml_entity_id",
        ["http://www.workday.com/EXISTING", "api://app-guid"],
    )
    @pytest.mark.parametrize(
        "browser_redirect",
        [None, "https://myapps.microsoft.com/signin/workday"],
    )
    def test_tenant_guidance_preserves_confirmed_saml_and_optional_browser_settings(
        self, saml_entity_id, browser_redirect,
    ):
        config = {**_FULL_CONFIG, "workdaySamlEntityId": saml_entity_id}
        if browser_redirect is not None:
            config["signOnRedirectUrl"] = browser_redirect
        tenant = _by_id(run_workday_tenant_checks(_MinimalRunner(config=config)))[
            "WD-TENANT-001"
        ]

        assert tenant.status == Status.MANUAL.value
        for guidance in (tenant.result, tenant.remediation):
            assert saml_entity_id in guidance
            assert "administrator-confirmed Entra SAML Identifier" in guidance
            assert "Preserve any existing browser sign-on redirect and Entra Reply URLs" in guidance
            assert "optional for this ESS SAML-bearer setup" in guidance
            assert "need not equal an Entra Reply URL" in guidance
            assert "http://www.workday.com/{tenant}" not in guidance
            assert "not the api://" not in guidance
            assert "redirection URL set" not in guidance
            assert "set the redirection URL" not in guidance

    def test_api_client_rejects_legacy_isu_guidance_for_signed_in_setup(self):
        by_id = _by_id(
            run_workday_tenant_checks(_MinimalRunner(config=_FULL_CONFIG))
        )
        api = by_id["WD-API-CLIENT-001"]

        assert "does not use an ISU" in api.result
        assert "RaaS" in api.result
        assert "integration-system security-group domain mapping" in api.result


class TestConfigAbsentStaysManual:
    def test_absent_config_still_two_manual_rows(self):
        results = run_workday_tenant_checks(_MinimalRunner(config={}))
        assert [r.checkpoint_id for r in results] == [
            "WD-API-CLIENT-001",
            "WD-TENANT-001",
        ]
        for r in results:
            assert r.status == Status.MANUAL.value
            assert r.remediation  # still tells the operator what to do

    def test_absent_api_client_notes_not_captured(self):
        by_id = _by_id(run_workday_tenant_checks(_MinimalRunner(config={})))
        assert "captured yet" in by_id["WD-API-CLIENT-001"].result

    def test_absent_tenant_fields_show_marker(self):
        by_id = _by_id(run_workday_tenant_checks(_MinimalRunner(config={})))
        assert _NOT_CAPTURED in by_id["WD-TENANT-001"].result

    def test_missing_saml_identifier_requires_confirmation_without_a_derived_value(self):
        config = {key: value for key, value in _FULL_CONFIG.items() if key != "workdaySamlEntityId"}
        tenant = _by_id(run_workday_tenant_checks(_MinimalRunner(config=config)))[
            "WD-TENANT-001"
        ]

        assert tenant.status == Status.MANUAL.value
        assert _NOT_CAPTURED in tenant.result
        for guidance in (tenant.result, tenant.remediation):
            assert "administrator-confirmed SAML Identifier has not been captured" in guidance
            assert "Entra and Workday administrators" in guidance
            assert "do not derive a replacement from the tenant name" in guidance
            assert "http://www.workday.com/{tenant}" not in guidance
            assert _FULL_CONFIG["workdaySamlEntityId"] not in guidance

    def test_none_config_does_not_crash(self):
        results = run_workday_tenant_checks(_MinimalRunner(config=None))
        assert len(results) == 2
        assert all(r.status == Status.MANUAL.value for r in results)


class TestNeverRaises:
    def test_emitter_failure_degrades_to_warning(self):
        # Both emitters hit the raising ``.get`` and must degrade to WARNING;
        # the run still returns (the guard never lets an emitter abort it).
        results = run_workday_tenant_checks(_MinimalRunner(config=_BoomConfig()))
        assert [r.checkpoint_id for r in results] == [
            "WD-API-CLIENT-001",
            "WD-TENANT-001",
        ]
        assert all(r.status == Status.WARNING.value for r in results)
        assert all("Unable to attest" in r.result for r in results)
