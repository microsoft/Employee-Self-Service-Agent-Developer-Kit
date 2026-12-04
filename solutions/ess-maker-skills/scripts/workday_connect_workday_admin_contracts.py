# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Workday administrator contracts for Workday Connect."""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlparse

from workday_connect_contract_common import (
    WorkdayConnectContractError,
    _absolute_https_url,
    _date_only,
    _https_url,
    _normalized_uri,
    _optional_domains,
    _parse_labeled_worksheet,
    _reject_secret_like_value,
    _require_endpoint_path,
    _safe_nonsecret_text,
    _safe_string_list,
    _validated_worksheet_values,
    required_text as _required_text,
)


WORKDAY_AUTHENTICATION_POLICY_OUTCOMES = {
    "existing-active-policy",
    "reviewed-policy-activated",
}
WORKDAY_NETWORK_READINESS_OUTCOMES = {
    "confirmed-hosts-allowed",
    "no-customer-firewall-change-required",
}
WORKDAY_ROLLOUT_TYPES = {
    "entire-workforce",
    "limited-or-test",
}
WORKDAY_DOMAIN_PERMISSION_OUTCOMES = {
    "get-permission-verified",
}
LEGACY_WORKDAY_AUTHORIZATION_OUTCOMES = {
    "verified",
    "task-not-authorized-remediated",
}
WORKDAY_API_CLIENT_OUTCOMES = {
    "existing-client-verified",
    "new-client-registered",
}
_AUTHENTICATION_POLICY_CHOICES = {
    (
        "An existing active policy scopes the ESS OAuth client "
        "and allows SAML for the intended employees"
    ): "existing-active-policy",
    (
        "A reviewed policy scoped to the ESS OAuth client was activated"
    ): "reviewed-policy-activated",
}
_ROLLOUT_CHOICES = {
    "Entire workforce - All Employees access is configured": "entire-workforce",
    (
        "Limited or test population - the intended Workday "
        "security group and test employee access are configured"
    ): "limited-or-test",
}
WORKDAY_REQUIRED_FUNCTIONAL_AREA_SCOPES = (
    "Core Payroll",
    "Organizations and Roles",
    "Staffing",
    "Time Off and Leave",
)
LEGACY_WORKDAY_AUTHORIZATION_RETEST_OUTCOMES = {
    "verified-after-remediation",
}
WORKDAY_ADMIN_WORKSHEET_LABELS = (
    "SAML row settings",
    "Certificate",
    "Certificate expiration",
    "OAuth client ID",
    "OAuth token URL",
    "REST base URL",
    "SOAP base URL",
    "Authentication policy",
    "Rollout",
    "API client access",
    "Required employee access",
    "Workday Service Provider ID",
    "Browser sign-on redirect URL",
)
_WORKDAY_ADMIN_LEGACY_OPTIONAL_WORKSHEET_LABELS = (
    "API client",
    "Network readiness",
    "Additional scenario domains",
)
WORKDAY_ADMIN_WORKSHEET_LABEL_ALIASES = {
    "SAML settings": "SAML row settings",
    "SAML configuration": "SAML row settings",
    "Certificate expiry": "Certificate expiration",
    "Certificate expiry date": "Certificate expiration",
    "Client ID": "OAuth client ID",
    "OAuth application client ID": "OAuth client ID",
    "API client status": "API client",
    "Token URL": "OAuth token URL",
    "REST URL": "REST base URL",
    "SOAP URL": "SOAP base URL",
    "Auth policy": "Authentication policy",
    "Network access": "Network readiness",
    "Employee rollout": "Rollout",
    "Employee population": "Rollout",
    "API access": "API client access",
    "Employee access": "Required employee access",
    "Additional domains": "Additional scenario domains",
    "Domain mappings": "Additional scenario domains",
}
WORKDAY_ADMIN_WORKSHEET_CHOICES = {
    "SAML row settings": {
        "Yes, issuer, SP ID, and SSO URL match exactly": "verified",
        "Yes, all four values match exactly": "verified",
    },
    "Certificate": {
        "The certificate transferred from the completed Entra handoff": "verified",
        "The new certificate created from the Entra Base64 file": "verified",
    },
    "Certificate expiration": {"Yes, the expiration date matches exactly": "verified"},
    "API client access": {
        (
            "Yes, SAML Bearer, Workday Owned Scope, and all four "
            "required functional areas are configured"
        ): "verified",
    },
    "Required employee access": {
        (
            "Yes, Get permission is verified for Public Worker Reports "
            "and Integration Permissions"
        ): "get-permission-verified",
    },
    "Authentication policy": {
        **_AUTHENTICATION_POLICY_CHOICES,
        "An existing active policy allows SAML": "existing-active-policy",
        "A reviewed policy was activated": "reviewed-policy-activated",
    },
    "Rollout": _ROLLOUT_CHOICES,
    "API client": {
        "An existing approved client was verified": "existing-client-verified",
        "A new client was registered": "new-client-registered",
    },
    "Network readiness": {
        "Both Workday hosts are allowed": "confirmed-hosts-allowed",
        "No customer-managed firewall change is required": (
            "no-customer-firewall-change-required"
        ),
    },
}


def _optional_domain_mappings(value: str) -> list[dict[str, str]]:
    if (
        not value.strip()
        or value.strip().casefold() == "no additional scenario domains are required"
    ):
        return []
    result = []
    for line in value.splitlines():
        parts = [part.strip() for part in line.split("|", 1)]
        if len(parts) != 2 or not all(parts):
            raise WorkdayConnectContractError(
                "Additional domain mappings must use 'Domain | supported "
                "scenario', one mapping per line."
            )
        result.append({"domain": parts[0], "scenario": parts[1]})
    return result


def parse_workday_admin_return_worksheet(
    state: Mapping[str, Any],
    worksheet: str,
) -> dict[str, Any]:
    values = _parse_labeled_worksheet(
        worksheet,
        labels=(
            WORKDAY_ADMIN_WORKSHEET_LABELS
            + _WORKDAY_ADMIN_LEGACY_OPTIONAL_WORKSHEET_LABELS
        ),
        label="Workday administrator return worksheet",
        multiline_labels=frozenset({"Additional scenario domains"}),
        optional_labels=frozenset(
            (*_WORKDAY_ADMIN_LEGACY_OPTIONAL_WORKSHEET_LABELS, "Browser sign-on redirect URL")
        ),
        label_aliases=WORKDAY_ADMIN_WORKSHEET_LABEL_ALIASES,
    )
    tenant = _required_text(state.get("scope") or {}, "workdayTenant", "Workday tenant")
    validated = _validated_worksheet_values(
        values,
        choices=WORKDAY_ADMIN_WORKSHEET_CHOICES,
        validators={
            "Browser sign-on redirect URL": lambda value: _absolute_https_url(
                value, "Browser sign-on redirect URL"
            ),
            "OAuth token URL": lambda value: _validated_workday_endpoint(
                value, f"/ccx/oauth2/{tenant}/token", "Workday OAuth token URL"
            ),
            "REST base URL": lambda value: _validated_workday_endpoint(
                value, "/ccx/api", "Workday REST base URL"
            ),
            "SOAP base URL": lambda value: _validated_workday_endpoint(
                value, "/ccx/service", "Workday SOAP base URL"
            ),
            "Additional scenario domains": _optional_domain_mappings,
        },
        optional_labels=frozenset(
            (*_WORKDAY_ADMIN_LEGACY_OPTIONAL_WORKSHEET_LABELS, "Browser sign-on redirect URL")
        ),
    )
    identifiers = state.get("identifiers") or {}
    response: dict[str, Any] = {
        "identityProviderOutcome": "verified-entra-issuer",
        "enabledServiceProviderId": validated["Workday Service Provider ID"],
        "certificateSelectionOutcome": ("entra-signing-certificate-selected"),
        "certificateValidityOutcome": ("matches-verified-entra-certificate"),
        "oauthClientId": validated["OAuth client ID"],
        "clientGrantType": "saml-bearer",
        "includeWorkdayOwnedScope": "yes",
        "oauthTokenUrl": validated["OAuth token URL"],
        "restBaseUrl": validated["REST base URL"],
        "soapBaseUrl": validated["SOAP base URL"],
        "authenticationPolicyOutcome": validated["Authentication policy"],
        "identityProviderSsoServiceUrl": _required_text(
            identifiers,
            "entraLoginUrl",
            "Verified Microsoft Entra Login URL",
        ),
        "rolloutType": validated["Rollout"],
        "publicWorkerReportsOutcome": validated["Required employee access"],
        "integrationPermissionsGetOutcome": validated["Required employee access"],
        "functionalAreaScopes": list(WORKDAY_REQUIRED_FUNCTIONAL_AREA_SCOPES),
    }
    if validated.get("Browser sign-on redirect URL"):
        response["signOnRedirectUrl"] = validated["Browser sign-on redirect URL"]
    for label, key in (
        ("API client", "apiClientOutcome"),
        ("Network readiness", "networkReadinessOutcome"),
        ("Additional scenario domains", "optionalDomains"),
    ):
        if label in validated:
            response[key] = validated[label]
    return response


def build_workday_admin_packet(
    state: Mapping[str, Any],
) -> dict[str, Any]:
    """Build one shareable handoff packet for the Workday administrator."""
    scope = state.get("scope") or {}
    identifiers = state.get("identifiers") or {}
    tenant = _required_text(scope, "workdayTenant", "Workday tenant")
    entity_id = _required_text(
        identifiers,
        "workdaySamlEntityId",
        "Workday SAML Service Provider ID",
    )
    entra_app_id_uri = _required_text(
        identifiers,
        "entraAppIdUri",
        "Entra application ID URI",
    )
    expected_issuer = _required_text(
        identifiers,
        "microsoftEntraIdentifier",
        "Microsoft Entra Identifier",
    )
    login_url = _required_text(
        identifiers,
        "entraLoginUrl",
        "Microsoft Entra Login URL",
    )
    signing_certificate = identifiers.get("signingCertificate")
    if not isinstance(signing_certificate, Mapping):
        raise WorkdayConnectContractError(
            "Verified Entra signing certificate metadata is required before "
            "building the Workday administrator packet."
        )
    certificate_valid_from_value = str(
        signing_certificate.get("validFrom") or ""
    ).strip()
    certificate_valid_from = (
        _date_only(
            certificate_valid_from_value,
            "Entra signing certificate Valid From",
        )
        if certificate_valid_from_value
        else None
    )
    certificate_valid_to = _date_only(
        _required_text(
            signing_certificate,
            "validTo",
            "Entra signing certificate Valid To",
        ),
        "Entra signing certificate Valid To",
    )
    if _normalized_uri(entity_id) == _normalized_uri(entra_app_id_uri):
        raise WorkdayConnectContractError(
            "The Workday SAML Service Provider ID and Entra application ID URI "
            "must remain distinct."
        )

    packet = {
        "phase": "workday-admin",
        "administratorRole": "Workday Administrator",
        "engagementQuestion": (
            "Have you looped in the Workday administrator to complete these tasks?"
        ),
        "completionQuestion": (
            "Has the Workday administrator completed every applicable task "
            "in this handoff?"
        ),
        "scope": {
            "workdayTenant": tenant,
            "workdaySamlEntityId": entity_id,
        },
        "referenceValues": {
            "serviceProviderId": entity_id,
            "entraApplicationIdUri": entra_app_id_uri,
            "expectedIdentityProviderIssuer": expected_issuer,
            "loginUrl": login_url,
            "replyUrls": list(identifiers.get("replyUrls") or []),
            "certificateValidTo": certificate_valid_to,
        },
        "identityProviderQuestion": {
            "question": (
                "Which sign-in provider does the enabled Workday SAML row "
                "appear to use?"
            ),
            "options": [
                (
                    "Microsoft Entra ID - the Issuer often contains "
                    "login.microsoftonline.com or sts.windows.net"
                ),
                "Okta - the Issuer often contains okta.com",
                (
                    "Ping Identity - the Issuer often contains pingone.com, "
                    "pingidentity.com, or an organization-specific Ping host"
                ),
                "Another sign-in provider",
                "No enabled SAML row",
                "I'm not sure",
            ],
        },
        "certificateSelectionQuestion": {
            "question": (
                "Which certificate is selected on the enabled Microsoft "
                "Entra SAML row in Workday?"
            ),
            "options": [
                "The certificate transferred from the completed Entra handoff",
                "A different existing Workday certificate",
                "No certificate is selected",
                "I'm not sure",
            ],
        },
        "issuerConfirmationQuestion": {
            "question": (
                "In the enabled Microsoft Entra SAML row, do the Issuer, "
                "Service Provider ID, and identity-provider SSO service URL "
                f"exactly match {expected_issuer}, {entity_id}, and {login_url}? "
                "Preserve the browser sign-on redirect; it need not equal an "
                "Entra Reply URL."
            ),
            "options": [
                "Yes, issuer, SP ID, and SSO URL match exactly",
                "No, one or more values are different",
                "I'm not sure",
            ],
        },
        "certificateValidityQuestion": {
            "question": (
                "Does the selected Workday certificate expiration date "
                f"exactly match {certificate_valid_to}?"
            ),
            "options": [
                "Yes, the expiration date matches exactly",
                "No, the expiration date is different",
                "I'm not sure",
            ],
        },
        "actions": [
            "Identify which sign-in provider the enabled Workday SAML row "
            "uses before changing it",
            "Create a Workday X.509 Public Key from the certificate file "
            "already transferred during the completed Entra handoff, select "
            "it on the Microsoft Entra SAML row, and compare its expiration "
            "date",
            f"Confirm the actual Workday Service Provider ID matches the "
            f"administrator-confirmed Entra Identifier {entity_id}; preserve working SSO",
            "Enable OAuth 2.0 Clients and SAML in Tenant Setup - Security",
            "Reuse an approved signed-in employee API client when it already "
            "matches the required contract; otherwise register one with "
            "Client Grant Type SAML Bearer, the required functional areas, "
            "and Include Workday Owned Scope set to Yes",
            f"Set the Workday identity-provider SSO service URL to {login_url}",
            "Preserve Workday's browser sign-on redirect and Entra's Reply URLs; "
            "do not require equality for the SAML-bearer connector path",
            "Choose whether the rollout covers the entire workforce or a "
            "limited/test employee security group",
            "Grant Get on Worker Data: Public Worker Reports and "
            "Integration Permissions, keeping domain permissions separate "
            "from OAuth functional-area scopes",
            "Verify an active authentication policy scopes the ESS OAuth "
            "client identity and allows SAML for the intended employee "
            "population",
        ],
        "captureInstructions": [
            {
                "information": "SAML row settings",
                "fields": [
                    "identityProviderOutcome",
                    "enabledServiceProviderId",
                    "identityProviderSsoServiceUrl",
                ],
                "portalLocation": "Edit Tenant Setup - Security -> SAML Setup",
                "instruction": (
                    "Compare the enabled Microsoft Entra row with the Issuer, "
                    "Service Provider ID, and SSO URL in this handoff. Do not "
                    "compare the browser redirect to Entra's Reply URLs."
                ),
                "exampleValue": "Yes, issuer, SP ID, and SSO URL match exactly",
                "successfulAnswers": ["Yes, issuer, SP ID, and SSO URL match exactly"],
            },
            {
                "information": "Workday Service Provider ID",
                "fields": ["enabledServiceProviderId"],
                "portalLocation": "Edit Tenant Setup - Security -> SAML Setup",
                "instruction": (
                    "Copy the actual SP ID from the enabled Microsoft Entra row. "
                    "It must match the administrator-confirmed Entra Identifier, "
                    "not a value derived from the tenant name."
                ),
                "exampleValue": entity_id,
            },
            {
                "information": "Browser sign-on redirect URL",
                "fields": ["signOnRedirectUrl"],
                "portalLocation": "Edit Tenant Setup - Security -> SAML Setup",
                "instruction": (
                    "Record the existing browser sign-on redirect if configured; "
                    "otherwise leave blank. Preserve it, including a working "
                    "My Apps launcher. It need not equal an Entra Reply URL."
                ),
                "exampleValue": "https://myapps.microsoft.com/signin/workday",
            },
            {
                "information": "Certificate",
                "fields": ["certificateSelectionOutcome"],
                "portalLocation": (
                    "Edit Tenant Setup - Security -> SAML Setup -> enabled "
                    "Microsoft Entra row -> X509 Certificate"
                ),
                "instruction": (
                    "Select the Workday public key created from the certificate "
                    "file transferred during the completed Entra handoff."
                ),
                "exampleValue": (
                    "The certificate transferred from the completed Entra "
                    "handoff"
                ),
            },
            {
                "information": "Certificate expiration",
                "fields": ["certificateValidityOutcome"],
                "portalLocation": (
                    "View the selected Workday X.509 public key details"
                ),
                "instruction": (
                    "Compare its expiration date with the verified Entra date "
                    f"{certificate_valid_to}."
                ),
                "exampleValue": "Yes, the expiration date matches exactly",
            },
            {
                "information": "OAuth client ID",
                "fields": ["oauthClientId"],
                "portalLocation": "View API Client -> Client ID",
                "instruction": (
                    "Complete API client access first: reuse an approved "
                    "client or register one if needed. Then record the "
                    "non-secret OAuth client ID and capture its endpoints."
                ),
                "exampleValue": "safe-client-id",
            },
            {
                "information": "OAuth token URL",
                "fields": ["oauthTokenUrl"],
                "portalLocation": "View API Client -> Token Endpoint",
                "instruction": "Record the complete HTTPS token endpoint.",
                "exampleValue": (
                    "https://wd5.myworkday.com/ccx/oauth2/contoso/token"
                ),
            },
            {
                "information": "REST base URL",
                "fields": ["restBaseUrl"],
                "portalLocation": "Workday REST service endpoint",
                "instruction": "Record the base URL ending at /ccx/api.",
                "exampleValue": "https://wd5.myworkday.com/ccx/api",
            },
            {
                "information": "SOAP base URL",
                "fields": ["soapBaseUrl"],
                "portalLocation": "Workday SOAP service endpoint",
                "instruction": (
                    "Record the base URL ending at /ccx/service without the "
                    "tenant name."
                ),
                "exampleValue": "https://wd5.myworkday.com/ccx/service",
            },
            {
                "information": "Authentication policy",
                "fields": ["authenticationPolicyOutcome"],
                "portalLocation": (
                    "Manage Authentication Policies -> employee environment "
                    "-> ESS OAuth client identity"
                ),
                "instruction": (
                    "Confirm the policy applies to the ESS OAuth client "
                    "identity and allows SAML for the intended employees. "
                    "Enter exactly one of: "
                    + "; ".join(_AUTHENTICATION_POLICY_CHOICES)
                ),
                "exampleValue": (
                    "An existing active policy scopes the ESS OAuth client "
                    "and allows SAML for the intended employees"
                ),
            },
            {
                "information": "Rollout",
                "fields": ["rolloutType"],
                "portalLocation": "Workday employee security group assignment",
                "instruction": (
                    "Record the configured employee population. "
                    "Enter exactly one of: " + "; ".join(_ROLLOUT_CHOICES)
                ),
                "exampleValue": (
                    "Limited or test population - the intended Workday "
                    "security group and test employee access are configured"
                ),
            },
            {
                "information": "API client access",
                "fields": [
                    "clientGrantType",
                    "includeWorkdayOwnedScope",
                    "functionalAreaScopes",
                ],
                "portalLocation": "View API Client -> Functional Areas",
                "instruction": (
                    "Confirm SAML Bearer, Include Workday Owned Scope, and "
                    "Core Payroll, Organizations and Roles, Staffing, and "
                    "Time Off and Leave."
                ),
                "exampleValue": (
                    "Yes, SAML Bearer, Workday Owned Scope, and all four "
                    "required functional areas are configured"
                ),
            },
            {
                "information": "Required employee access",
                "fields": [
                    "publicWorkerReportsOutcome",
                    "integrationPermissionsGetOutcome",
                ],
                "portalLocation": "Domain Security Policies for Functional Area",
                "instruction": (
                    "Confirm Get permission on Worker Data: Public Worker "
                    "Reports and Integration Permissions."
                ),
                "exampleValue": (
                    "Yes, Get permission is verified for Public Worker "
                    "Reports and Integration Permissions"
                ),
            },
        ],
        "informationToReturn": [
            "Enabled identity provider, exact Issuer, Service Provider ID, "
            "IdP SSO service URL, and sign-on redirect URL",
            "Confirmation that the Entra-derived certificate is selected and "
            "its displayed expiration date matches the completed Entra "
            "handoff",
            "Workday OAuth client ID, token URL, REST base URL, and SOAP base "
            "URL",
            "API-client grant type, required functional areas, and Include "
            "Workday Owned Scope outcome",
            "Configured employee rollout population and Integration "
            "Permissions > Get outcome for Worker Data: Public Worker Reports",
            "Authentication-policy outcome",
        ],
        "responseForm": {
            "required": [
                "identityProviderOutcome",
                "enabledServiceProviderId",
                "certificateSelectionOutcome",
                "certificateValidityOutcome",
                "oauthClientId",
                "oauthTokenUrl",
                "restBaseUrl",
                "soapBaseUrl",
                "authenticationPolicyOutcome",
                "clientGrantType",
                "includeWorkdayOwnedScope",
                "identityProviderSsoServiceUrl",
                "rolloutType",
                "publicWorkerReportsOutcome",
                "integrationPermissionsGetOutcome",
                "functionalAreaScopes",
            ],
            "collection": {
                "mode": "xlsx-workbook",
                "acceptedFormats": [
                    "xlsx-workbook",
                    "five-column-markdown-table",
                    "labeled-worksheet",
                ],
                "labels": list(WORKDAY_ADMIN_WORKSHEET_LABELS),
                "duplicateLabels": "reject",
                "unknownLabels": "reject",
                "validator": "parse_workday_admin_return_worksheet",
            },
            "note": (
                "Ask for the full local path to the completed administrator "
                "workbook, including its .xlsx filename. Do not require an "
                "upload or file picker. Do not include "
                "passwords, client secrets, tokens, cookies, certificate "
                "contents, or private keys. For missing or invalid values, "
                "identify only those cells and ask the administrator to "
                "correct the same workbook."
            ),
        },
    }
    if certificate_valid_from:
        packet["referenceValues"]["certificateValidFrom"] = certificate_valid_from
    packet["captureInstructions"].sort(
        key=lambda instruction: WORKDAY_ADMIN_WORKSHEET_LABELS.index(instruction["information"])
    )
    for instruction in packet["captureInstructions"]:
        label = instruction["information"]
        if label in WORKDAY_ADMIN_WORKSHEET_CHOICES:
            choices = WORKDAY_ADMIN_WORKSHEET_CHOICES[label]
            if label == "Authentication policy":
                choices = _AUTHENTICATION_POLICY_CHOICES
            instruction.setdefault("successfulAnswers", list(choices))
    return packet


def _validated_workday_endpoint(value: Any, path: str, label: str) -> str:
    endpoint = _https_url(value, label)
    _require_endpoint_path(endpoint, path, label)
    return endpoint


def _validated_workday_endpoints(
    response: Mapping[str, Any],
    tenant: str,
) -> dict[str, str]:
    endpoints = {}
    for key, path_prefix, label in (
        (
            "oauthTokenUrl",
            f"/ccx/oauth2/{tenant}/token",
            "Workday OAuth token URL",
        ),
        ("restBaseUrl", "/ccx/api", "Workday REST base URL"),
        ("soapBaseUrl", "/ccx/service", "Workday SOAP base URL"),
    ):
        endpoints[key] = _validated_workday_endpoint(
            response.get(key), path_prefix, label
        )
    endpoint_hosts = {
        str(urlparse(value).hostname or "").casefold() for value in endpoints.values()
    }
    if len(endpoint_hosts) != 1:
        raise WorkdayConnectContractError(
            "Workday OAuth, REST, and SOAP endpoints must use the same "
            "verified Workday service hostname."
        )
    return endpoints


def _validated_workday_certificate_evidence(
    state: Mapping[str, Any],
    response: Mapping[str, Any],
) -> tuple[str, str, dict[str, str]]:
    signing_certificate = (state.get("identifiers") or {}).get("signingCertificate")
    if not isinstance(signing_certificate, Mapping):
        raise WorkdayConnectContractError(
            "Verified Entra signing certificate metadata is required before "
            "recording Workday administrator evidence."
        )
    entra_valid_from_value = str(signing_certificate.get("validFrom") or "").strip()
    entra_valid_from = (
        _date_only(
            entra_valid_from_value,
            "Entra signing certificate Valid From",
        )
        if entra_valid_from_value
        else None
    )
    entra_valid_to = _date_only(
        _required_text(
            signing_certificate,
            "validTo",
            "Entra signing certificate Valid To",
        ),
        "Entra signing certificate Valid To",
    )
    selection_outcome = str(response.get("certificateSelectionOutcome") or "").strip()
    if selection_outcome != "entra-signing-certificate-selected":
        raise WorkdayConnectContractError(
            "certificateSelectionOutcome must confirm that the Workday row "
            "uses the certificate created from the verified Entra signing "
            "certificate."
        )
    validity_outcome = str(response.get("certificateValidityOutcome") or "").strip()
    if validity_outcome != "matches-verified-entra-certificate":
        raise WorkdayConnectContractError(
            "certificateValidityOutcome must confirm that the Workday "
            "certificate expiration matches the verified Entra certificate."
        )
    supplied_valid_from = str(response.get("certificateValidFrom") or "").strip()
    supplied_valid_to = str(response.get("certificateValidTo") or "").strip()
    if (
        entra_valid_from
        and supplied_valid_from
        and (
            _date_only(
                supplied_valid_from,
                "Workday certificate Valid From",
            )
            != entra_valid_from
        )
    ):
        raise WorkdayConnectContractError(
            "The supplied Workday certificate Valid From date conflicts "
            "with the verified certificate-date confirmation."
        )
    workday_valid_from = entra_valid_from or (
        _date_only(
            supplied_valid_from,
            "Workday certificate Valid From",
        )
        if supplied_valid_from
        else None
    )
    if supplied_valid_to and (
        _date_only(
            supplied_valid_to,
            "Workday certificate Valid To",
        )
        != entra_valid_to
    ):
        raise WorkdayConnectContractError(
            "The supplied Workday certificate Valid To date conflicts "
            "with the verified certificate-date confirmation."
        )
    evidence = {
        "certificateSelectionOutcome": selection_outcome,
        "certificateValidityOutcome": validity_outcome,
        "certificateValidTo": entra_valid_to,
    }
    if workday_valid_from:
        evidence["certificateValidFrom"] = workday_valid_from
    certificate_name = str(response.get("certificateName") or "").strip()
    if certificate_name:
        evidence["certificateName"] = certificate_name
    return selection_outcome, validity_outcome, evidence


def validate_workday_admin_response(
    state: Mapping[str, Any],
    response: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(response, Mapping):
        raise WorkdayConnectContractError(
            "Workday administrator response must contain a JSON object."
        )
    _reject_secret_like_value(
        response,
        "Workday administrator response",
    )
    allowed = {
        "activeIdentityProviderIssuer",
        "identityProviderOutcome",
        "enabledServiceProviderId",
        "certificateName",
        "certificateSelectionOutcome",
        "certificateValidityOutcome",
        "certificateValidFrom",
        "certificateValidTo",
        "oauthClientId",
        "oauthTokenUrl",
        "restBaseUrl",
        "soapBaseUrl",
        "authenticationPolicyOutcome",
        "networkReadinessOutcome",
        "apiClientOutcome",
        "clientGrantType",
        "includeWorkdayOwnedScope",
        "identityProviderSsoServiceUrl",
        "signOnRedirectUrl",
        "rolloutType",
        "employeeSecurityGroup",
        "publicWorkerReportsOutcome",
        "integrationPermissionsGetOutcome",
        "functionalAreaScopes",
        "optionalDomains",
        "authorizationOutcome",
        "authorizationRemediationDomain",
        "authorizationRemediationScenario",
        "authorizationRetestOutcome",
    }
    unexpected = sorted(set(response) - allowed)
    if unexpected:
        raise WorkdayConnectContractError(
            "Workday administrator response contains unsupported fields: "
            + ", ".join(unexpected)
        )
    scope = state.get("scope") or {}
    tenant = _required_text(scope, "workdayTenant", "Workday tenant")
    entra_tenant_id = _required_text(
        scope,
        "entraTenantId",
        "Microsoft Entra tenant ID",
    )
    expected_issuer = f"https://sts.windows.net/{entra_tenant_id}/"
    identity_provider_outcome = str(
        response.get("identityProviderOutcome") or ""
    ).strip()
    supplied_identity_provider_issuer = str(
        response.get("activeIdentityProviderIssuer") or ""
    ).strip()
    if identity_provider_outcome != "verified-entra-issuer":
        raise WorkdayConnectContractError(
            "identityProviderOutcome must confirm that the enabled Workday "
            "Issuer exactly matches the verified Microsoft Entra tenant."
        )
    if supplied_identity_provider_issuer and (
        _normalized_uri(supplied_identity_provider_issuer)
        != _normalized_uri(expected_issuer)
    ):
        raise WorkdayConnectContractError(
            "The supplied Workday Issuer conflicts with the verified "
            "Microsoft Entra issuer confirmation."
        )
    active_identity_provider_issuer = expected_issuer
    expected_entity_id = _required_text(
        state.get("identifiers") or {}, "workdaySamlEntityId",
        "Administrator-confirmed Entra SAML Identifier",
    )
    observed_entity_id = _required_text(
        response,
        "enabledServiceProviderId",
        "Enabled Workday Service Provider ID",
    )
    if observed_entity_id != expected_entity_id:
        raise WorkdayConnectContractError(
            "The enabled Workday Service Provider ID does not match the "
            "administrator-confirmed Entra SAML Identifier."
        )
    endpoints = _validated_workday_endpoints(response, tenant)
    required = {
        "oauthClientId",
        "authenticationPolicyOutcome",
        "clientGrantType",
        "includeWorkdayOwnedScope",
        "identityProviderSsoServiceUrl",
    }
    values = {key: _required_text(response, key, key) for key in required}
    if (
        values["authenticationPolicyOutcome"]
        not in WORKDAY_AUTHENTICATION_POLICY_OUTCOMES
    ):
        raise WorkdayConnectContractError(
            "authenticationPolicyOutcome must confirm either an existing "
            "active employee SAML policy or an activated reviewed change."
        )
    network_readiness_outcome = str(
        response.get("networkReadinessOutcome") or ""
    ).strip()
    if (
        network_readiness_outcome
        and network_readiness_outcome not in WORKDAY_NETWORK_READINESS_OUTCOMES
    ):
        raise WorkdayConnectContractError(
            "networkReadinessOutcome must confirm the Workday hosts are "
            "allowed or that no customer firewall change is required."
        )
    api_client_outcome = str(
        response.get("apiClientOutcome") or ""
    ).strip()
    if api_client_outcome and api_client_outcome not in WORKDAY_API_CLIENT_OUTCOMES:
        raise WorkdayConnectContractError(
            "apiClientOutcome must confirm an approved existing API client "
            "or a newly registered API client."
        )
    if values["clientGrantType"].casefold() != "saml-bearer":
        raise WorkdayConnectContractError("clientGrantType must be saml-bearer.")
    values["clientGrantType"] = "saml-bearer"
    if values["includeWorkdayOwnedScope"].casefold() != "yes":
        raise WorkdayConnectContractError("includeWorkdayOwnedScope must be yes.")
    values["includeWorkdayOwnedScope"] = "yes"
    expected_login_url = _required_text(
        state.get("identifiers") or {},
        "entraLoginUrl",
        "Verified Microsoft Entra Login URL",
    )
    for field, expected in (
        ("identityProviderSsoServiceUrl", expected_login_url),
    ):
        observed = _absolute_https_url(response.get(field), field)
        if _normalized_uri(observed) != _normalized_uri(expected):
            raise WorkdayConnectContractError(
                f"{field} does not match the verified Entra value."
            )
        values[field] = observed
    (
        certificate_selection_outcome,
        certificate_validity_outcome,
        certificate_evidence,
    ) = _validated_workday_certificate_evidence(state, response)
    least_privilege_required = {
        "rolloutType",
        "publicWorkerReportsOutcome",
        "integrationPermissionsGetOutcome",
    }
    values.update(
        {key: _required_text(response, key, key) for key in least_privilege_required}
    )
    if values["rolloutType"] not in WORKDAY_ROLLOUT_TYPES:
        raise WorkdayConnectContractError(
            "rolloutType must be entire-workforce or limited-or-test."
        )
    employee_security_group = str(response.get("employeeSecurityGroup") or "").strip()
    if values[
        "rolloutType"
    ] == "limited-or-test" and employee_security_group.casefold() in {
        "all employees",
        "all workers",
    }:
        raise WorkdayConnectContractError(
            "A limited or test rollout cannot use All Employees."
        )
    if values["publicWorkerReportsOutcome"] not in WORKDAY_DOMAIN_PERMISSION_OUTCOMES:
        raise WorkdayConnectContractError(
            "publicWorkerReportsOutcome must confirm Get permission on "
            "Worker Data: Public Worker Reports."
        )
    if (
        values["integrationPermissionsGetOutcome"]
        not in WORKDAY_DOMAIN_PERMISSION_OUTCOMES
    ):
        raise WorkdayConnectContractError(
            "integrationPermissionsGetOutcome must confirm Get permission "
            "under Integration Permissions."
        )
    supplied_functional_area_scopes = _safe_string_list(
        response.get("functionalAreaScopes"),
        "Workday functionalAreaScopes",
        allow_empty=False,
    )
    expected_functional_area_scopes = {
        value.casefold() for value in WORKDAY_REQUIRED_FUNCTIONAL_AREA_SCOPES
    }
    if {
        value.casefold() for value in supplied_functional_area_scopes
    } != expected_functional_area_scopes:
        raise WorkdayConnectContractError(
            "functionalAreaScopes must contain exactly Core Payroll, "
            "Organizations and Roles, Staffing, and Time Off and Leave."
        )
    functional_area_scopes = list(WORKDAY_REQUIRED_FUNCTIONAL_AREA_SCOPES)
    optional_domains = (
        _optional_domains(response.get("optionalDomains"))
        if response.get("optionalDomains") is not None
        else None
    )
    legacy_authorization = str(response.get("authorizationOutcome") or "").strip()
    legacy_remediation_fields = {
        "authorizationRemediationDomain": str(
            response.get("authorizationRemediationDomain") or ""
        ).strip(),
        "authorizationRemediationScenario": str(
            response.get("authorizationRemediationScenario") or ""
        ).strip(),
        "authorizationRetestOutcome": str(
            response.get("authorizationRetestOutcome") or ""
        ).strip(),
    }
    if legacy_authorization:
        if legacy_authorization not in LEGACY_WORKDAY_AUTHORIZATION_OUTCOMES:
            raise WorkdayConnectContractError(
                "Legacy authorizationOutcome is unsupported."
            )
    elif any(legacy_remediation_fields.values()):
        raise WorkdayConnectContractError(
            "Legacy authorization remediation fields require "
            "authorizationOutcome."
        )
    if legacy_authorization == "task-not-authorized-remediated":
        _safe_nonsecret_text(
            legacy_remediation_fields["authorizationRemediationDomain"],
            "authorizationRemediationDomain",
        )
        _safe_nonsecret_text(
            legacy_remediation_fields["authorizationRemediationScenario"],
            "authorizationRemediationScenario",
        )
        if (
            legacy_remediation_fields["authorizationRetestOutcome"]
            not in LEGACY_WORKDAY_AUTHORIZATION_RETEST_OUTCOMES
        ):
            raise WorkdayConnectContractError(
                "Legacy authorizationRetestOutcome must confirm verification "
                "after remediation."
            )
    elif any(legacy_remediation_fields.values()):
        raise WorkdayConnectContractError(
            "Legacy authorization remediation fields must be omitted when "
            "authorizationOutcome is verified."
        )
    result = {
        "identifiers": {
            "workdaySamlEntityId": expected_entity_id,
            "oauthClientId": values["oauthClientId"],
        },
        "endpoints": endpoints,
        "evidence": {
            "activeIdentityProviderIssuer": active_identity_provider_issuer,
            "identityProviderOutcome": identity_provider_outcome,
            "serviceProviderId": expected_entity_id,
            **certificate_evidence,
            "authenticationPolicyOutcome": values["authenticationPolicyOutcome"],
            "clientGrantType": values["clientGrantType"],
            "includeWorkdayOwnedScope": values["includeWorkdayOwnedScope"],
            "identityProviderSsoServiceUrl": values["identityProviderSsoServiceUrl"],
            "rolloutType": values["rolloutType"],
            "publicWorkerReportsOutcome": values["publicWorkerReportsOutcome"],
            "integrationPermissionsGetOutcome": values[
                "integrationPermissionsGetOutcome"
            ],
            "functionalAreaScopes": functional_area_scopes,
        },
        "partialEvidence": {
            "identityProviderOutcome": identity_provider_outcome,
            "enabledServiceProviderId": expected_entity_id,
            "certificateSelectionOutcome": certificate_selection_outcome,
            "certificateValidityOutcome": certificate_validity_outcome,
            "oauthClientId": values["oauthClientId"],
            **endpoints,
            "authenticationPolicyOutcome": values["authenticationPolicyOutcome"],
            "clientGrantType": values["clientGrantType"],
            "includeWorkdayOwnedScope": values["includeWorkdayOwnedScope"],
            "identityProviderSsoServiceUrl": values["identityProviderSsoServiceUrl"],
            "rolloutType": values["rolloutType"],
            "publicWorkerReportsOutcome": values["publicWorkerReportsOutcome"],
            "integrationPermissionsGetOutcome": values[
                "integrationPermissionsGetOutcome"
            ],
            "functionalAreaScopes": functional_area_scopes,
        },
    }
    if response.get("signOnRedirectUrl"):
        redirect_url = _absolute_https_url(
            response["signOnRedirectUrl"], "Workday browser sign-on redirect URL"
        )
        result["evidence"]["signOnRedirectUrl"] = redirect_url
        result["partialEvidence"]["signOnRedirectUrl"] = redirect_url
    for field, value in (
        ("networkReadinessOutcome", network_readiness_outcome),
        ("apiClientOutcome", api_client_outcome),
        ("optionalDomains", optional_domains),
    ):
        if value not in (None, ""):
            result["evidence"][field] = value
            result["partialEvidence"][field] = value
    if employee_security_group:
        result["evidence"]["employeeSecurityGroup"] = employee_security_group
        result["partialEvidence"]["employeeSecurityGroup"] = employee_security_group
    return result
