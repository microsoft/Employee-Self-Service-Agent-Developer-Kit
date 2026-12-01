# Copyright (c) Microsoft Corporation.
# Licensed under the MIT License.

"""Microsoft Entra app administrator contracts for Workday Connect."""

from __future__ import annotations

from typing import Any, Mapping

from workday_connect_contract_common import (
    WorkdayConnectContractError,
    _absolute_https_url,
    _administrator_attestation,
    _application_id_uri,
    _certificate_thumbprint,
    _connector_resource_uri,
    _date_only,
    _normalized_uri,
    _parse_labeled_worksheet,
    _reject_secret_like_value,
    _safe_nonsecret_text,
    _safe_string_list,
    _validated_worksheet_values,
    required_text as _required_text,
)
from workday_connect_model import (
    ADMINISTRATOR_REQUIRED_FIELDS,
    PhaseStatus,
    workday_saml_entity_id,
)


WORKDAY_CONNECTOR_APP_ID = "4e4707ca-5f53-46a6-a819-f7765446e6ff"
GRAPH_DELEGATED_PERMISSIONS = ("openid", "profile", "User.Read")
ENTRA_APP_ADMIN_ROLE = (
    "Application Administrator or Cloud Application Administrator (either "
    "role by itself is sufficient; these are exact Microsoft Entra role "
    "names)"
)
ENTRA_ADMIN_CONSENT_NOTE = (
    "If tenant policy prevents the engaged app administrator from granting "
    "admin consent, involve a separate consent-capable administrator for the "
    "consent step only; you do not need to arrange one up front."
)
ENTRA_ADMIN_ENGAGEMENT_QUESTION = (
    "Have you engaged a Microsoft Entra app administrator who holds either "
    "the Application Administrator or Cloud Application Administrator role?"
)
ENTRA_ADMIN_COMPLETION_QUESTION = (
    "Has the Microsoft Entra administrator completed their task?"
)
ENTRA_PRESERVATION_OUTCOMES = {
    "preserved",
    "remediated",
}
ENTRA_WORKSHEET_LABELS = (
    "Application ID",
    "Reply URLs",
    "NameID source",
    "SAML signing",
    "Certificate thumbprint (active certificate row)",
    "Certificate expiration date (active certificate row)",
    "SAML configuration",
    "Signing certificate",
    "Authorized connector",
    "Permissions and consent",
    "Employee assignment",
    "SAML Identifier (Entity ID)",
    "Connector resource URI",
    "Application ID URI",
)
_ENTRA_LEGACY_OPTIONAL_WORKSHEET_LABELS = (
    "Selected Reply URL",
    "Directory name",
    "Enterprise application",
    "Existing configuration",
)
ENTRA_WORKSHEET_LABEL_ALIASES = {
    "Directory": "Directory name",
    "Entra directory": "Directory name",
    "Enterprise app": "Enterprise application",
    "Application name": "Enterprise application",
    "App ID": "Application ID",
    "Reply URL": "Selected Reply URL",
    "Name ID source": "NameID source",
    "Certificate thumbprint": (
        "Certificate thumbprint (active certificate row)"
    ),
    "Certificate expiration": (
        "Certificate expiration date (active certificate row)"
    ),
    "Certificate expiration date": (
        "Certificate expiration date (active certificate row)"
    ),
    "Certificate expiry": (
        "Certificate expiration date (active certificate row)"
    ),
    "Certificate expiry date": (
        "Certificate expiration date (active certificate row)"
    ),
}
ENTRA_WORKSHEET_CHOICES = {
    "SAML signing": {
        "Sign SAML response and assertion": "Sign SAML response and assertion",
    },
    "SAML configuration": {"Yes, confirmed": "confirmed"},
    "Signing certificate": {"Yes, confirmed": "confirmed"},
    "Authorized connector": {"Yes, confirmed": "confirmed"},
    "Permissions and consent": {
        "Yes, permissions and consent are confirmed": "confirmed",
    },
    "Employee assignment": {
        "Yes, access is confirmed or assignment is not required": "confirmed",
    },
    "Existing configuration": {
        "Preserved without changes": "preserved",
        "Remediated without replacing unrelated configuration": "remediated",
    },
}


def parse_entra_return_worksheet(
    _state: Mapping[str, Any],
    worksheet: str,
) -> dict[str, Any]:
    values = _parse_labeled_worksheet(
        worksheet,
        labels=(
            ENTRA_WORKSHEET_LABELS
            + _ENTRA_LEGACY_OPTIONAL_WORKSHEET_LABELS
        ),
        label="Microsoft Entra app administrator return worksheet",
        optional_labels=frozenset((*_ENTRA_LEGACY_OPTIONAL_WORKSHEET_LABELS, "Reply URLs")),
        multiline_labels=frozenset({"Reply URLs"}),
        label_aliases=ENTRA_WORKSHEET_LABEL_ALIASES,
    )
    validated = _validated_worksheet_values(
        values,
        choices=ENTRA_WORKSHEET_CHOICES,
        validators={
            "Connector resource URI": _connector_resource_uri,
            "SAML Identifier (Entity ID)": lambda value: _safe_nonsecret_text(
                value, "SAML Identifier (Entity ID)"
            ),
            "Reply URLs": lambda value: [
                _absolute_https_url(item.strip(), "Reply URL")
                for item in value.splitlines() if item.strip()
            ],
            "Application ID URI": _application_id_uri,
            "Selected Reply URL": lambda value: _absolute_https_url(
                value, "Selected Reply URL"
            ),
            "Certificate thumbprint (active certificate row)": (
                lambda value: _certificate_thumbprint(value, "Certificate thumbprint")
            ),
            "Certificate expiration date (active certificate row)": (
                lambda value: _date_only(value, "Certificate expiration date")
            ),
        },
        optional_labels=frozenset((*_ENTRA_LEGACY_OPTIONAL_WORKSHEET_LABELS, "Reply URLs")),
    )
    if validated.get("Selected Reply URL") and "Reply URLs" not in values:
        raise WorkdayConnectContractError(
            "The worksheet contains a Selected Reply URL but no registered Reply URLs "
            "list. Complete the Reply URLs field in the updated workbook with all "
            "registered URLs."
        )
    checks = {
        "connectorResourceUri": _administrator_attestation(
            observed_value=validated["Connector resource URI"],
        ),
        "samlIdentifier": _administrator_attestation(
            observed_value=validated["SAML Identifier (Entity ID)"],
        ),
        "applicationIdUri": _administrator_attestation(
            observed_value=validated["Application ID URI"],
        ),
        "samlMode": _administrator_attestation(),
        "signingCertificate": _administrator_attestation(),
        "connectorPreauthorized": _administrator_attestation(),
        "graphDelegatedPermissions": _administrator_attestation(),
        "adminConsent": _administrator_attestation(),
        "userAssignment": _administrator_attestation(),
        "nameId": _administrator_attestation(
            observed_value=validated["NameID source"],
        ),
        "samlSigningOption": _administrator_attestation(
            observed_value=validated["SAML signing"],
        ),
    }
    preservation = validated.get("Existing configuration")
    if preservation:
        checks.update(
            {
                "existingScopesPreserved": _administrator_attestation(
                    observed_value=preservation,
                ),
                "authorizedClientsPreserved": _administrator_attestation(
                    observed_value=preservation,
                ),
                "permissionsPreserved": _administrator_attestation(
                    observed_value=preservation,
                ),
            }
        )
    result = {
        "application": {
            "appId": validated["Application ID"],
        },
        "certificate": {
            "thumbprint": validated["Certificate thumbprint (active certificate row)"],
            "validTo": validated["Certificate expiration date (active certificate row)"],
        },
        "checks": checks,
    }
    if "Reply URLs" in values:
        result["application"]["replyUrls"] = validated.get("Reply URLs", [])
    if validated.get("Selected Reply URL"):
        result["replyUrl"] = validated["Selected Reply URL"]
    directory_name = values.get("Directory name", "").strip()
    if directory_name:
        result["selectedDirectory"] = {
            "displayName": _safe_nonsecret_text(
                directory_name,
                "Directory name",
            ),
        }
    application_name = values.get("Enterprise application", "").strip()
    if application_name:
        result["application"]["displayName"] = _safe_nonsecret_text(
            application_name,
            "Enterprise application",
        )
    return result


def _candidate(candidate: Any) -> dict[str, Any]:
    if not isinstance(candidate, Mapping):
        raise WorkdayConnectContractError(
            "Every discovered Entra application must be an object."
        )
    identifier_uris = candidate.get("identifierUris") or []
    if not isinstance(identifier_uris, list):
        raise WorkdayConnectContractError(
            "Discovered Entra identifierUris must be an array."
        )
    reply_urls = candidate.get("replyUrls") or []
    if not isinstance(reply_urls, list):
        raise WorkdayConnectContractError(
            "Discovered Entra replyUrls must be an array."
        )
    return {
        "displayName": _required_text(
            candidate, "displayName", "Entra app display name"
        ),
        "appId": _required_text(candidate, "appId", "Entra app ID"),
        "objectId": _required_text(candidate, "objectId", "Entra app object ID"),
        "servicePrincipalId": _required_text(
            candidate,
            "servicePrincipalId",
            "Entra service principal ID",
        ),
        "identifierUris": [
            str(value).strip() for value in identifier_uris if str(value).strip()
        ],
        "samlIdentifiers": _safe_string_list(
            candidate.get("samlIdentifiers") or [],
            "Discovered Entra SAML Identifiers",
            allow_empty=True,
        ),
        "replyUrls": [
            _absolute_https_url(value, "Discovered Entra Reply URL")
            for value in reply_urls
            if str(value or "").strip()
        ],
    }


def _require_preflight(state: Mapping[str, Any]) -> None:
    phases = state.get("phases")
    if not isinstance(phases, Mapping):
        raise WorkdayConnectContractError(
            "Initialize Workday connect before building an Entra plan."
        )
    preflight = phases.get("preflight")
    if (
        not isinstance(preflight, Mapping)
        or preflight.get("status") != PhaseStatus.COMPLETE.value
    ):
        raise WorkdayConnectContractError(
            "Complete Workday preflight before planning Entra changes."
        )


def build_entra_handoff(
    state: Mapping[str, Any],
    discovery: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an Entra app administrator handoff with optional discovery."""
    _require_preflight(state)
    if discovery is not None and not isinstance(discovery, Mapping):
        raise WorkdayConnectContractError("Entra discovery must contain a JSON object.")
    scope = state.get("scope") or {}
    tenant = _required_text(scope, "workdayTenant", "Workday tenant")
    entity_id = str(
        (discovery or {}).get("workdayServiceProviderId")
        or (state.get("identifiers") or {}).get("workdaySamlEntityId")
        or ""
    ).strip()
    entra_tenant_id = _required_text(
        scope, "entraTenantId", "Microsoft Entra tenant ID"
    )
    guided = discovery is None
    discovery_document = discovery or {}
    directory_display_name = (
        None
        if guided
        else _required_text(
            discovery_document,
            "directoryDisplayName",
            "selected Microsoft Entra directory display name",
        )
    )
    candidates = [
        _candidate(value) for value in (discovery_document.get("applications") or [])
    ]
    matches = [
        value
        for value in candidates
        if (
            entity_id and entity_id in value["samlIdentifiers"]
        ) or (
            discovery_document.get("selectedApplicationId") == value["appId"]
        )
    ]
    if len(matches) > 1:
        raise WorkdayConnectContractError(
            "More than one Entra application has the exact Workday SAML "
            "Service Provider ID. Resolve the duplicate before continuing."
        )
    allow_create = discovery_document.get("allowCreate") is True
    if not guided and not matches and not allow_create:
        raise WorkdayConnectContractError(
            "No exact Entra application was found and application creation "
            "was not authorized for planning."
        )

    app = matches[0] if matches else None
    if guided:
        target = {
            "mode": "administrator-selection",
            "selectionRule": (
                "Capture the actual Workday Service Provider ID and its matching "
                "configured Entra Identifier (Entity ID), and the same "
                "Application ID across the enterprise application and app "
                "registration; never select by display name alone."
            ),
        }
    elif app:
        target = {
            "mode": "reuse",
            **app,
        }
    else:
        target = {
            "mode": "create",
            "displayName": str(
                discovery_document.get("newDisplayName") or "Workday (ESS Copilot)"
            ).strip(),
            "galleryTemplate": "Workday",
        }
    foundation = state.get("tenantFoundation")
    foundation_scope = (
        foundation.get("scope") if isinstance(foundation, Mapping) else {}
    )
    foundation_identifiers = (
        foundation.get("identifiers") if isinstance(foundation, Mapping) else {}
    )
    reusable = bool(
        app
        and isinstance(foundation_scope, Mapping)
        and isinstance(foundation_identifiers, Mapping)
        and str(foundation_scope.get("entraTenantId") or "").casefold()
        == entra_tenant_id.casefold()
        and str(foundation_scope.get("workdayTenant") or "").casefold()
        == tenant.casefold()
        and str(foundation_identifiers.get("entraAppId") or "").casefold()
        == app["appId"].casefold()
    )
    if guided:
        actions = [
            "Identify and reuse the existing Workday SSO enterprise "
            "application by the actual configured Service Provider ID and matching "
            "Application ID; create the gallery application only when no "
            "authoritative application exists",
            "Preserve existing SAML Identifiers and all Reply URLs; record the "
            "administrator-confirmed Identifier matching Workday's SP ID, "
            "the Microsoft Entra Login URL, the Workday-compatible "
            "NameID source, and Sign SAML response and assertion",
            "Download the active Base64 signing certificate and transfer it "
            "through the approved customer channel for the Workday handoff",
            "Record the configured Application ID URI without changing "
            "working SSO to satisfy an assumed URI format",
            "Match the enterprise application to its app registration by "
            "Application ID rather than display name",
            "Expose the user_impersonation scope and authorize the Workday "
            f"connector application {WORKDAY_CONNECTOR_APP_ID}",
            "Add openid, profile, and User.Read delegated permissions and "
            "grant administrator consent",
            "Assign the intended ESS employee group when user assignment is "
            "required",
            "Reuse the existing Workday enterprise application when SSO is "
            "already established and preserve unrelated scopes, authorized "
            "clients, permissions, and assignments",
        ]
    elif app is None:
        actions = [
            "Confirm whether Microsoft Entra SSO for Workday already exists",
            "Reuse the existing Workday enterprise application when SSO is "
            "already established; otherwise follow the Microsoft Learn "
            "Workday SSO tutorial to add Workday from the application gallery",
            "Rerun exact application discovery after Entra assigns the "
            "application and service-principal identifiers",
        ]
    elif reusable:
        actions = [
            "Ask the Microsoft Entra app administrator to review the exact "
            "Workday application and service principal",
            "Reuse the stored tenant configuration only after the "
            "administrator confirms every required setting",
        ]
    else:
        actions = [
            "Reuse the exact Workday SAML application",
            "Verify SAML mode, the signing certificate, and the actual "
            "Entra Identifier matching the configured Workday Service Provider ID",
            "Expose the user_impersonation scope at the Entra application ID "
            "URI and pre-authorize the Workday connector",
            "Add openid, profile, and User.Read delegated permissions",
            "Grant administrator consent",
            "Configure enterprise-application user assignment",
            "Map NameID to the attribute that equals the Workday User Name",
            "Set the SAML signing option to Sign SAML response and assertion",
        ]
    packet = {
        "phase": "entra",
        "scope": {
            "entraTenantId": entra_tenant_id,
            "workdayTenant": tenant,
            "workdaySamlEntityId": entity_id,
            **(
                {"directoryDisplayName": directory_display_name}
                if directory_display_name
                else {}
            ),
        },
        "administratorRole": ENTRA_APP_ADMIN_ROLE,
        "consentNote": ENTRA_ADMIN_CONSENT_NOTE,
        "engagementQuestion": ENTRA_ADMIN_ENGAGEMENT_QUESTION,
        "completionQuestion": ENTRA_ADMIN_COMPLETION_QUESTION,
        "target": target,
        "identifiers": {
            "workdaySamlEntityId": entity_id or None,
            "entraAppIdUri": None,
        },
        "newSetupExampleServiceProviderId": workday_saml_entity_id(tenant),
        "permissions": {
            "connectorAppId": WORKDAY_CONNECTOR_APP_ID,
            "graphDelegated": list(GRAPH_DELEGATED_PERMISSIONS),
            "scope": "user_impersonation",
        },
        "foundationReuse": {
            "eligible": reusable,
        },
        "requiresRediscovery": not guided and app is None,
        "actions": actions,
        "captureInstructions": [
            {
                "information": "Application ID",
                "fields": ["applicationId"],
                "portalLocation": (
                    "Microsoft Entra ID -> Enterprise applications -> the "
                    "exact Workday application -> Overview"
                ),
                "instruction": (
                    "Record the Application ID. Do not record either Object ID."
                ),
                "exampleValue": "XXXX",
            },
            {
                "information": "SAML Identifier (Entity ID)",
                "fields": ["samlIdentifier", "entraChecks.samlIdentifier"],
                "portalLocation": (
                    "Enterprise applications -> selected Workday application -> "
                    "Single sign-on -> SAML -> Basic SAML Configuration"
                ),
                "instruction": (
                    "Record the configured Identifier matching Workday's actual "
                    "Service Provider ID. With multiple identifiers, obtain the "
                    "administrator-confirmed matching value; do not choose the "
                    "first/default, derive it from the tenant, or rewrite working SSO."
                ),
                "exampleValue": "Copy the administrator-confirmed matching Identifier",
            },
            {
                "information": "Reply URLs",
                "fields": ["applicationReplyUrls"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML -> Basic SAML "
                    "Configuration"
                ),
                "instruction": (
                    "Record all configured Reply URLs, one per line. Preserve "
                    "the list; do not select one or change Workday's browser "
                    "sign-on redirect to satisfy SAML-bearer setup. Leave blank "
                    "if none are configured."
                ),
                "exampleValue": "https://wd5.myworkday.com/contoso/login-saml2.htmld",
            },
            {
                "information": "NameID source",
                "fields": ["nameIdSource", "entraChecks.nameId"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML -> Attributes & "
                    "Claims -> Unique User Identifier (Name ID)"
                ),
                "instruction": "Record the exact source attribute.",
                "exampleValue": "user.userPrincipalName",
            },
            {
                "information": "SAML signing",
                "fields": [
                    "samlSigningOption",
                    "entraChecks.samlSigningOption",
                ],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML -> SAML Signing "
                    "Certificate card -> Edit pencil -> Signing Option"
                ),
                "instruction": (
                    "Record the exact value shown in the Signing Option field."
                ),
                "exampleValue": "Sign SAML response and assertion",
            },
            {
                "information": "Certificate thumbprint (active certificate row)",
                "fields": ["certificateThumbprint"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML -> SAML Signing "
                    "Certificate -> active certificate row"
                ),
                "instruction": "Record the active certificate thumbprint.",
                "exampleValue": "A1B2C3D4E5F6",
            },
            {
                "information": "Certificate expiration date (active certificate row)",
                "fields": ["certificateValidTo"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML -> SAML Signing "
                    "Certificate -> active certificate row"
                ),
                "instruction": "Record the Expiration date exactly as displayed.",
                "exampleValue": "2027-01-01",
            },
            {
                "information": "SAML configuration",
                "fields": ["entraChecks.samlMode"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML"
                ),
                "instruction": (
                    "Confirm the selected app's actual Identifier, configured "
                    "Reply URLs, Login URL, NameID, and signing option. Preserve "
                    "working SSO; the browser redirect need not equal a Reply URL."
                ),
                "exampleValue": "Yes, confirmed",
            },
            {
                "information": "Signing certificate",
                "fields": ["entraChecks.signingCertificate"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Single sign-on -> SAML -> SAML Signing "
                    "Certificate"
                ),
                "instruction": (
                    "Confirm the active Base64 certificate was downloaded and "
                    "transferred through the approved customer channel to the "
                    "person completing the Workday handoff. Do not return the "
                    "certificate in chat."
                ),
                "exampleValue": "Yes, confirmed",
            },
            {
                "information": "Authorized connector",
                "fields": ["entraChecks.connectorPreauthorized"],
                "portalLocation": (
                    "App registrations -> the exact Workday registration -> "
                    "Expose an API"
                ),
                "instruction": (
                    "Preserve the configured Application ID URI. Confirm the "
                    "user_impersonation scope and that connector "
                    f"{WORKDAY_CONNECTOR_APP_ID} is authorized for that scope, "
                    "without copying the scope GUID."
                ),
                "exampleValue": "Yes, confirmed",
            },
            {
                "information": "Permissions and consent",
                "fields": [
                    "entraChecks.graphDelegatedPermissions",
                    "entraChecks.adminConsent",
                ],
                "portalLocation": (
                    "App registrations -> the exact Workday registration -> "
                    "API permissions"
                ),
                "instruction": (
                    "Confirm openid, profile, and User.Read are present and "
                    "administrator consent is granted."
                ),
                "exampleValue": "Yes, permissions and consent are confirmed",
            },
            {
                "information": "Employee assignment",
                "fields": ["entraChecks.userAssignment"],
                "portalLocation": (
                    "Enterprise applications -> the exact Workday "
                    "application -> Properties and Users and groups"
                ),
                "instruction": (
                    "Confirm the intended ESS employee group has access, or "
                    "that assignment is not required."
                ),
                "exampleValue": (
                    "Yes, access is confirmed or assignment is not required"
                ),
            },
            {
                "information": "Connector resource URI",
                "fields": ["connectorResourceUri", "entraChecks.connectorResourceUri"],
                "portalLocation": "ESS Workday connection -> Resource URI",
                "instruction": (
                    "Record the administrator/connector-owner-confirmed resource "
                    "URI for this integration separately from the SAML Identifier "
                    "and Application ID URI. Preserve a working value; do not "
                    "assume arbitrary aliases are interchangeable. If unclear, "
                    "obtain confirmation rather than guessing."
                ),
                "exampleValue": "Copy the confirmed connector resource URI",
            },
            {
                "information": "Application ID URI",
                "fields": ["applicationIdUri", "entraChecks.applicationIdUri"],
                "portalLocation": (
                    "App registrations -> the Workday registration with the "
                    "same Application ID -> Expose an API"
                ),
                "instruction": (
                    "Record the exact existing Application ID URI for this "
                    "Workday integration. Do not derive it from the Application "
                    "ID or select an alias by its format. If the value is "
                    "missing or the intended resource is unclear, obtain "
                    "administrator and connector-owner confirmation before "
                    "changing working SSO. Supported HTTP/api alias arrangements "
                    "require connector-owner confirmation."
                ),
                "exampleValue": "Copy the configured URI; do not use this text",
            },
        ],
        "informationToReturn": [
            "Exact Workday application ID",
            "Administrator-confirmed SAML Identifier matching Workday's actual "
            "Service Provider ID, and all configured Reply URLs",
            "Administrator-confirmed Application ID URI from that app registration",
            "Exact NameID source attribute and SAML signing option",
            "Active certificate thumbprint and expiration date, plus "
            "confirmation that its Base64 certificate was transferred through "
            "an approved customer channel",
            "Connector scope, delegated permissions and consent, and employee "
            "assignment",
        ],
        "responseForm": {
            "required": sorted(ADMINISTRATOR_REQUIRED_FIELDS["entra"]),
            "collection": {
                "mode": "xlsx-workbook",
                "acceptedFormats": [
                    "xlsx-workbook",
                    "five-column-markdown-table",
                    "labeled-worksheet",
                ],
                "labels": list(ENTRA_WORKSHEET_LABELS),
                "duplicateLabels": "reject",
                "unknownLabels": "reject",
                "validator": "parse_entra_return_worksheet",
            },
            "note": (
                "Ask for the full local path to the completed administrator "
                "workbook, including its .xlsx filename. Do not require an "
                "upload or file picker. Do not accept "
                "blank required values or ask for passwords, client secrets, "
                "tokens, cookies, certificate contents, or private keys. "
                "After validation, identify only cells that are missing, "
                "invalid, or inconsistent and ask the administrator to "
                "correct the same workbook."
            ),
        },
    }
    packet["captureInstructions"].sort(
        key=lambda instruction: ENTRA_WORKSHEET_LABELS.index(instruction["information"])
    )
    for instruction in packet["captureInstructions"]:
        choices = ENTRA_WORKSHEET_CHOICES.get(instruction["information"])
        if choices:
            instruction["successfulAnswers"] = list(choices)
    return packet


_ENTRA_CHECKS = {
    "samlIdentifier",
    "connectorResourceUri",
    "applicationIdUri",
    "samlMode",
    "signingCertificate",
    "connectorPreauthorized",
    "graphDelegatedPermissions",
    "adminConsent",
    "userAssignment",
    "nameId",
    "samlSigningOption",
}
_ENTRA_OPTIONAL_CHECKS = {
    "existingScopesPreserved",
    "authorizedClientsPreserved",
    "permissionsPreserved",
}
_ENTRA_ACCEPTED_CHECKS = _ENTRA_CHECKS | _ENTRA_OPTIONAL_CHECKS
_ROLE_AWARE_GRAPH_ENTRA_CHECKS = _ENTRA_CHECKS - {
    "nameId",
    "samlSigningOption",
}
# Role-aware execution will require these live Entra API checks later.
# For now, Workday Connect accepts a guided app administrator attestation.
# _GRAPH_ONLY_ENTRA_CHECKS = _ROLE_AWARE_GRAPH_ENTRA_CHECKS


def _normalize_entra_check(name: str, value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise WorkdayConnectContractError(
            f"Entra verification check '{name}' must contain evidence."
        )
    allowed = {"outcome", "provenance"}
    if name in {
        "samlIdentifier",
        "connectorResourceUri",
        "applicationIdUri",
        "nameId",
        "samlSigningOption",
        "existingScopesPreserved",
        "authorizedClientsPreserved",
        "permissionsPreserved",
    }:
        allowed.add("observedValue")
    unexpected = sorted(set(value) - allowed)
    if unexpected:
        raise WorkdayConnectContractError(
            f"Entra verification check '{name}' contains unsupported fields: "
            + ", ".join(unexpected)
        )
    outcome = str(value.get("outcome") or "").strip().casefold()
    if outcome not in {"verified", "confirmed"}:
        raise WorkdayConnectContractError(
            f"Entra verification check '{name}' is incomplete."
        )
    provenance = str(value.get("provenance") or "").strip()
    if not provenance:
        raise WorkdayConnectContractError(
            f"Entra verification check '{name}' lacks provenance."
        )
    normalized_provenance = provenance.casefold()
    if name in _ROLE_AWARE_GRAPH_ENTRA_CHECKS:
        if normalized_provenance not in {
            "microsoft-graph",
            "administrator-attestation",
        }:
            raise WorkdayConnectContractError(
                f"Entra verification check '{name}' must be proven by Microsoft "
                "Graph or administrator attestation."
            )
        expected_outcome = (
            "verified" if normalized_provenance == "microsoft-graph" else "confirmed"
        )
        if outcome != expected_outcome:
            raise WorkdayConnectContractError(
                f"Entra verification check '{name}' has an outcome that does "
                "not match its provenance."
            )
    if (
        name == "samlSigningOption"
        and normalized_provenance != "administrator-attestation"
    ):
        raise WorkdayConnectContractError(
            "Entra verification check 'samlSigningOption' must be confirmed "
            "by administrator attestation."
        )
    if name == "samlSigningOption" and outcome != "confirmed":
        raise WorkdayConnectContractError(
            "Entra verification check 'samlSigningOption' must have outcome "
            "'confirmed'."
        )
    if name == "nameId" and normalized_provenance not in {
        "microsoft-graph",
        "administrator-attestation",
    }:
        raise WorkdayConnectContractError(
            "Entra verification check 'nameId' must be proven by Microsoft "
            "Graph or administrator attestation."
        )
    if name == "nameId":
        expected_outcome = (
            "verified" if normalized_provenance == "microsoft-graph" else "confirmed"
        )
        if outcome != expected_outcome:
            raise WorkdayConnectContractError(
                "Entra verification check 'nameId' has an outcome that does "
                "not match its provenance."
            )
    result = {
        "outcome": outcome,
        "provenance": provenance,
    }
    if name in {
        "samlIdentifier",
        "connectorResourceUri",
        "applicationIdUri",
        "nameId",
        "samlSigningOption",
        "existingScopesPreserved",
        "authorizedClientsPreserved",
        "permissionsPreserved",
    }:
        observed_value = _required_text(
            value,
            "observedValue",
            f"Entra verification check '{name}' observed value",
        )
        if name == "connectorResourceUri":
            observed_value = _connector_resource_uri(observed_value)
        if name == "samlIdentifier":
            observed_value = _safe_nonsecret_text(observed_value, "SAML Identifier")
        if name == "applicationIdUri":
            observed_value = _application_id_uri(observed_value)
        if (
            name == "samlSigningOption"
            and observed_value.casefold()
            != "sign saml response and assertion".casefold()
        ):
            raise WorkdayConnectContractError(
                "Entra verification check 'samlSigningOption' must record "
                "'Sign SAML response and assertion'."
            )
        if (
            name
            in {
                "existingScopesPreserved",
                "authorizedClientsPreserved",
                "permissionsPreserved",
            }
            and observed_value not in ENTRA_PRESERVATION_OUTCOMES
        ):
            raise WorkdayConnectContractError(
                f"Entra verification check '{name}' must record preserved "
                "or remediated."
            )
        result["observedValue"] = observed_value
    return result


def validate_entra_verification(
    state: Mapping[str, Any],
    verification: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate safe structured evidence after the administrator handoff."""
    if not isinstance(verification, Mapping):
        raise WorkdayConnectContractError(
            "Entra verification must contain a JSON object."
        )
    _reject_secret_like_value(verification, "Entra verification")
    allowed = {
        "tenantId",
        "selectedDirectory",
        "application",
        "scopeGuid",
        "replyUrl",
        "microsoftEntraIdentifier",
        "loginUrl",
        "certificate",
        "checks",
    }
    unexpected = sorted(set(verification) - allowed)
    if unexpected:
        raise WorkdayConnectContractError(
            "Entra verification contains unsupported fields: " + ", ".join(unexpected)
        )
    application_value = verification.get("application")
    if not isinstance(application_value, Mapping):
        raise WorkdayConnectContractError(
            "Entra verification application must contain an object."
        )
    application = {
        "displayName": str(
            application_value.get("displayName") or ""
        ).strip(),
        "appId": _required_text(
            application_value,
            "appId",
            "Entra app ID",
        ),
        "objectId": str(application_value.get("objectId") or "").strip(),
        "servicePrincipalId": str(
            application_value.get("servicePrincipalId") or ""
        ).strip(),
    }
    identifier_uris = application_value.get("identifierUris")
    if identifier_uris is None:
        application["identifierUris"] = []
    elif isinstance(identifier_uris, list):
        application["identifierUris"] = [
            str(value).strip() for value in identifier_uris if str(value).strip()
        ]
    else:
        raise WorkdayConnectContractError(
            "Entra application identifierUris must be an array."
        )
    reply_urls = application_value.get("replyUrls")
    if reply_urls is None:
        application["replyUrls"] = []
    elif isinstance(reply_urls, list):
        application["replyUrls"] = [
            _absolute_https_url(value, "Entra application Reply URL")
            for value in reply_urls
            if str(value or "").strip()
        ]
    else:
        raise WorkdayConnectContractError(
            "Entra application replyUrls must be an array."
        )
    scope = state.get("scope") or {}
    expected_tenant_id = _required_text(
        scope,
        "entraTenantId",
        "Microsoft Entra tenant ID",
    )
    observed_tenant_id = str(verification.get("tenantId") or expected_tenant_id).strip()
    if observed_tenant_id.casefold() != expected_tenant_id.casefold():
        raise WorkdayConnectContractError(
            "The reported Microsoft Entra tenant does not match the tenant "
            "recorded during Workday preflight."
        )
    expected_entra_identifier = f"https://sts.windows.net/{expected_tenant_id}/"
    expected_login_url = f"https://login.microsoftonline.com/{expected_tenant_id}/saml2"
    checks = verification.get("checks")
    if not isinstance(checks, Mapping):
        raise WorkdayConnectContractError(
            "Entra verification checks must contain an object."
        )
    supplied_checks = dict(checks)
    unexpected_checks = sorted(
        supplied_checks.keys() - _ENTRA_ACCEPTED_CHECKS
    )
    if unexpected_checks:
        raise WorkdayConnectContractError(
            "Entra verification contains unsupported checks: "
            + ", ".join(unexpected_checks)
        )
    missing_checks = sorted(_ENTRA_CHECKS - supplied_checks.keys())
    if missing_checks:
        raise WorkdayConnectContractError(
            "Entra verification is incomplete: " + ", ".join(missing_checks)
        )
    normalized_checks = {
        name: _normalize_entra_check(name, supplied_checks[name])
        for name in sorted(supplied_checks)
    }
    entity_id = normalized_checks["samlIdentifier"]["observedValue"]
    saml_identifiers = application_value.get("samlIdentifiers")
    if saml_identifiers is not None:
        saml_identifiers = _safe_string_list(
            saml_identifiers, "Entra SAML Identifiers", allow_empty=False
        )
        if entity_id not in saml_identifiers:
            raise WorkdayConnectContractError(
                "The confirmed SAML Identifier is not configured on the selected "
                "Workday enterprise application."
            )
    app_id_uri = normalized_checks["applicationIdUri"]["observedValue"]
    if identifier_uris is not None and app_id_uri not in application["identifierUris"]:
        raise WorkdayConnectContractError(
            "The confirmed Application ID URI is not present in the selected "
            "Workday application's identifier URI evidence."
        )
    selected_directory_value = verification.get("selectedDirectory")
    if selected_directory_value is None:
        selected_directory: Mapping[str, Any] = {}
    elif isinstance(selected_directory_value, Mapping):
        selected_directory = selected_directory_value
    else:
        raise WorkdayConnectContractError(
            "The selected Microsoft Entra directory must contain an object."
        )
    selected_directory_id = str(
        selected_directory.get("tenantId") or expected_tenant_id
    ).strip()
    selected_directory_name = str(
        selected_directory.get("displayName") or ""
    ).strip()
    if selected_directory_id.casefold() != expected_tenant_id.casefold():
        raise WorkdayConnectContractError(
            "The selected Microsoft Entra directory does not match the "
            "preflight tenant."
        )
    observed_entra_identifier = str(
        verification.get("microsoftEntraIdentifier") or expected_entra_identifier
    ).strip()
    if _normalized_uri(observed_entra_identifier) != _normalized_uri(
        expected_entra_identifier
    ):
        raise WorkdayConnectContractError(
            "The Microsoft Entra Identifier does not match the selected directory."
        )
    observed_login_url = str(verification.get("loginUrl") or expected_login_url).strip()
    if _normalized_uri(observed_login_url) != _normalized_uri(expected_login_url):
        raise WorkdayConnectContractError(
            "The Microsoft Entra Login URL does not match the selected directory."
        )
    reply_url = (
        _absolute_https_url(verification["replyUrl"], "Microsoft Entra Reply URL")
        if verification.get("replyUrl") else None
    )
    if reply_url and reply_url not in application["replyUrls"]:
        raise WorkdayConnectContractError(
            "The Microsoft Entra Reply URL is not present in the "
            "administrator-provided application/service-principal evidence."
        )
    scope_guid = str(verification.get("scopeGuid") or "").strip()
    certificate = verification.get("certificate")
    if not isinstance(certificate, Mapping):
        raise WorkdayConnectContractError(
            "Entra certificate metadata must contain an object."
        )
    certificate_valid_from = str(certificate.get("validFrom") or "").strip()
    safe_certificate = {
        "thumbprint": _certificate_thumbprint(
            certificate.get("thumbprint"),
            "Entra signing certificate thumbprint",
        ),
        "validTo": _date_only(
            _required_text(
                certificate,
                "validTo",
                "Entra signing certificate validTo",
            ),
            "Entra signing certificate expiration date",
        ),
    }
    if certificate_valid_from:
        safe_certificate["validFrom"] = _date_only(
            certificate_valid_from,
            "Entra signing certificate start date",
        )
    identifiers = {
        "entraAppId": application["appId"],
        "connectorResourceUri": normalized_checks["connectorResourceUri"]["observedValue"],
        "entraAppIdUri": app_id_uri,
        "microsoftEntraIdentifier": expected_entra_identifier,
        "entraLoginUrl": expected_login_url,
        "replyUrls": application["replyUrls"],
        "workdaySamlEntityId": entity_id,
        "signingCertificate": safe_certificate,
    }
    if application["objectId"]:
        identifiers["entraAppObjectId"] = application["objectId"]
    if application["servicePrincipalId"]:
        identifiers["entraServicePrincipalId"] = application["servicePrincipalId"]
    if scope_guid:
        identifiers["scopeGuid"] = scope_guid
    partial_evidence = {
        "selectedDirectoryId": selected_directory_id,
        "applicationId": application["appId"],
        "connectorResourceUri": identifiers["connectorResourceUri"],
        "applicationReplyUrls": identifiers["replyUrls"],
        "samlIdentifier": entity_id,
        "applicationIdUri": app_id_uri,
        "microsoftEntraIdentifier": expected_entra_identifier,
        "loginUrl": expected_login_url,
        "entraChecks": normalized_checks,
        "nameIdSource": normalized_checks["nameId"]["observedValue"],
        "samlSigningOption": normalized_checks["samlSigningOption"]["observedValue"],
        "certificateThumbprint": safe_certificate["thumbprint"],
        "certificateValidTo": safe_certificate["validTo"],
    }
    if reply_url:
        identifiers["replyUrl"] = reply_url
        partial_evidence["replyUrl"] = reply_url
    if saml_identifiers is not None:
        partial_evidence["applicationSamlIdentifiers"] = saml_identifiers
    if identifier_uris is not None:
        partial_evidence["applicationIdentifierUris"] = application["identifierUris"]
    if selected_directory_name:
        partial_evidence["selectedDirectoryDisplayName"] = (
            selected_directory_name
        )
    if application["displayName"]:
        partial_evidence["applicationDisplayName"] = application[
            "displayName"
        ]
    for check_name, field_name in (
        ("existingScopesPreserved", "scopePreservationOutcome"),
        (
            "authorizedClientsPreserved",
            "authorizedClientPreservationOutcome",
        ),
        ("permissionsPreserved", "permissionPreservationOutcome"),
    ):
        if check_name in normalized_checks:
            partial_evidence[field_name] = normalized_checks[check_name][
                "observedValue"
            ]
    if certificate_valid_from:
        partial_evidence["certificateValidFrom"] = certificate_valid_from
    if application["objectId"]:
        partial_evidence["applicationObjectId"] = application["objectId"]
    if application["servicePrincipalId"]:
        partial_evidence["servicePrincipalId"] = application["servicePrincipalId"]
    if scope_guid:
        partial_evidence["scopeGuid"] = scope_guid
    selected_directory_evidence = {
        "tenantId": selected_directory_id,
    }
    if selected_directory_name:
        selected_directory_evidence["displayName"] = (
            selected_directory_name
        )
    return {
        "identifiers": identifiers,
        "evidence": {
            "tenantId": observed_tenant_id,
            "selectedDirectory": selected_directory_evidence,
            "applicationDisplayName": (
                application["displayName"] or application["appId"]
            ),
            "checks": normalized_checks,
        },
        "partialEvidence": partial_evidence,
    }
