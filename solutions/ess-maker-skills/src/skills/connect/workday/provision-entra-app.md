<!-- Copyright (c) Microsoft Corporation. Licensed under the MIT License. -->

# Phase 2 - Microsoft Entra

Before this phase's first question or handoff, apply the **Development progress
rule** in `SKILL.md`: show the current six-phase table for unfinished
Development, unless the orchestrator already showed it for this phase entry.
Do not repeat it for workbook corrections or insert a Development table into
a Test or Production plan.

This phase guides an administrator through the required Entra changes and
records the administrator's non-secret response.
It requires one Microsoft Entra app administrator with either the
**Application Administrator** or **Cloud Application Administrator** role.
These are alternative role options; the same person does not need both.
**Cloud Application Administrator** is the exact Microsoft Entra role name,
not a general "cloud administrator." If that administrator cannot grant admin
consent under the tenant's policy, involve a separate consent-capable
administrator only for the consent step; the maker does not need to arrange
one up front.

`workday_connect.py` does not create or modify the Entra application. It
validates the structured response and records evidence. The maker may not hold
an Entra app administrator role, so this release does not authenticate the maker
to Microsoft Graph or make maker-owned Entra API calls. Role-aware execution
will trigger those live API checks later. For now, use the guided handoff to
the Entra app administrator. Do not say that the skill will create, configure,
update, grant, enable, or independently verify an Entra setting.

## Prepare the guided handoff

1. Read the canonical Entra tenant ID and Workday tenant from controller state.
   If the Workday tenant is missing, ask for either the exact tenant name or a
   Workday OAuth token, SAML reply, or authentication-gateway URL that contains
   it. The controller safely extracts the tenant name from those recognized URL
   shapes. Use this exact `vscode_askQuestions` form:

   ```json
   [
     {
       "header": "Workday tenant",
       "question": "Enter the Workday tenant name, or paste a Workday signed-in, OAuth token, SAML reply, or authentication-gateway URL that contains it. For example, contoso_impl or https://wd5.myworkday.com/contoso_impl/d/home.htmld."
     }
   ]
   ```

   Leave the answer unset. Explain that this identifies the tenant's technical
   name, not its friendly company name or Workday environment label. Pass the
   answer directly to the controller, which validates a tenant name or safely
   extracts it from the recognized Workday URL shapes:

   ```powershell
   python scripts/workday_connect.py set-workday-tenant --tenant "{tenant}"
   ```

2. Do not align Azure CLI, query the maker's directory roles, discover
   applications, or reread configuration through Microsoft Graph. Those live
   checks require role-aware Entra app administrator execution.
3. Give the administrator the canonical tenant ID, Workday tenant, and the
   detailed administrator workbook. The administrator must identify the selected
   directory and exact enterprise-application/app-registration pairing, then
   record the configured Entra SAML Identifier matching Workday's actual SP ID.
   `http://www.workday.com/{workdayTenant}` is a new-setup example only, not a
   required value for existing SSO.

<!--
Role-aware execution will trigger these live Entra API checks later.
For now, Workday Connect uses a guided Entra app administrator handoff.

The deferred automated path writes entra-discovery.json and runs:
python scripts/workday_connect.py entra-handoff --discovery-file ".local\connect\workday-da\entra-discovery.json"
-->

Use this current phase guide and the controller contract only. Do not inspect
or reuse retired Dataverse-based installation procedures to fill gaps.

Do not render the handoff until the maker confirms that the administrator is
engaged. Do not add a separate apply approval: the controller does not perform
these portal changes.

## Reuse an existing tenant foundation

Do not silently reuse Entra configuration from tenant-scoped evidence while
live role-aware verification is deferred. Tell the maker that Application
Administrator and Cloud Application Administrator are alternative accepted
roles, not two required people. Do not ask the maker to arrange a separate
consent-capable administrator up front. That person is needed only if tenant
policy later prevents the engaged app administrator from granting consent at
step 7. Then use this exact `vscode_askQuestions` form:

```json
[
  {
    "header": "Microsoft Entra app administrator",
    "question": "Have you engaged a Microsoft Entra app administrator who holds either the Application Administrator or Cloud Application Administrator role?",
    "options": [
      { "label": "Yes, that administrator is engaged" },
      {
        "label": "No, I still need to engage that administrator"
      }
    ],
    "allowFreeformInput": false
  }
]
```

Leave the selection unset. If the administrator is not engaged, pause before
showing the portal instructions. Explain that no Entra portal change was made
and that the lifecycle will resume from the same phase. Do not request the
administrator's name, credentials, or other identifying information. This
engagement answer is not configuration evidence.

After **Yes**, record the engagement boundary:

```powershell
python scripts/workday_connect.py administrator-stage --phase entra --substage administrator-engaged
```

Then generate the guided handoff packet:

```powershell
python scripts/workday_connect.py entra-handoff
```

This command reads only the recorded lifecycle state. It does not authenticate
to Microsoft Graph, discover applications, or make an Entra change. Use the
returned `packet` for every packet-driven value below.

Render one standalone section titled **Microsoft Entra administrator
handoff**. It must contain the
administrator role, canonical tenant ID, previously confirmed Service Provider ID
(when available; otherwise request the actual matching Identifier),
Workday tenant, and downloadable workbook. Keep the handoff concise and
forwardable without copying values from earlier chat messages.
The detailed workbook is the administrator's task guide. Do not render the
numbered administrator guide below, `packet.actions`, or an **Administrator
tasks** section in chat. Keep the guide as internal reference for a specific
question or failed workbook cell; show only the relevant help when needed.

Include **Required role: {packet.administratorRole}** in the summary.

Share `workbookFile` from the command result as the downloadable administrator
workbook. It must resolve to the checked-in
`[Entra administrator workbook](assets/entra-admin-workbook.xlsx)`.
Do not render `packet.captureInstructions` as a chat table;
the workbook is the single capture worksheet.

Render the following five bullets once in the concise handoff, without
restating them in surrounding prose:

> - **Share:** Send a copy to the Entra administrator; do not edit the original
>   template itself.
> - **Complete:** Use **Worksheet - Detailed**, follow each row's instructions,
>   and fill every cell in the **Your tenant values** column.
> - **Confirm:** Use the exact successful answer in **Example value** or the
>   listed choices in **What to record**, only after verifying the setting.
>   Leave incomplete confirmations blank.
> - **Return:** Send the completed, organization-approved readable `.xlsx` to
>   the maker. If encryption or sensitivity protection prevents validation,
>   ask your information protection administrator for an approved handoff.
> - **Protect:** Never include credentials, tokens, private keys, or certificate
>   contents in chat or the workbook, and do not bypass required protections.

Include one essential certificate-handoff note: the Entra administrator must
transfer the active Base64 certificate through the approved customer channel
to the Workday administrator before signing off. Render this as an additional
bullet, not another safety warning.
Render `packet.consentNote` exactly here as a separate bullet so a separate
consent-capable administrator is involved only if tenant policy requires one.

After sharing the concise handoff and workbook, persist the presentation and
waiting boundaries:

```powershell
python scripts/workday_connect.py administrator-stage --phase entra --substage handoff-presented
python scripts/workday_connect.py administrator-stage --phase entra --substage awaiting-completion
```

## Administrator guide for missing or changed settings

Internal reference only: do not render this task list when sharing the detailed
workbook. Use only the affected step for an explicit help request or correction.

The Entra app administrator must identify the exact application by the expected
Service Provider ID and matching Application ID. Never select an application
by display name alone.

1. **Identify the existing Workday SSO application.** First confirm whether
   Microsoft Entra SSO for Workday is already established:
   - If it is already established, use the existing Workday enterprise
     application. Do not create another application.
   - If it is not established, follow the Microsoft Learn
     [Workday SSO tutorial](https://learn.microsoft.com/entra/identity/saas-apps/workday-tutorial).
     That tutorial directs the Entra app administrator to select
     **Enterprise applications -> New application**, search for **Workday**,
     and add it from the Microsoft Entra application gallery.

   Capture the selected application's configured SAML **Identifier (Entity ID)**
   matching Workday's actual **Service Provider ID**. With multiple identifiers,
   record the administrator-confirmed matching value; do not choose the first
   or default, derive it from the tenant, normalize it, or rewrite working SSO.
   If more than one application uses that Identifier, the administrator must
   identify the authoritative application and resolve the duplicate.

2. **Configure SAML.** Open **Enterprise applications -> the exact Workday
   application -> Single sign-on -> SAML**. Preserve existing Identifiers and
   Reply URLs. For a new setup, an administrator may use
   `http://www.workday.com/{workdayTenant}` as an example and must configure
   the same actual SP ID in Workday. Create or activate the signing
   certificate required by the tenant. On the **SAML Signing Certificate**
   card, select the **Edit** pencil. In the panel that opens, set the
   **Signing Option** field to **Sign SAML response and assertion**.
   Record all configured **Reply URLs**, one per line; do not select one for
   bearer-path validation. Workday's browser sign-on redirect is a different
   field and need not equal a Reply URL. If browser SSO is validated separately,
   its explicitly supplied ACS must match a registered Reply URL.
   Record the connector resource URI separately from both the SAML Identifier
   and exposed Application ID URI; preserve a working value and obtain
   connector-owner confirmation for an unclear resource/alias mapping.
   Confirm the displayed **Microsoft Entra
   Identifier** and **Login URL** match the expected values shown in this
   handoff; the maker does not need to transcribe those derived values.
3. **Complete the certificate handoff before signing off.** From the active
   **SAML Signing Certificate** row, download **Certificate (Base64)** and
   transfer that public certificate through the customer's approved
   collaboration channel to the person who will complete the Workday
   administrator handoff. Confirm that person has the file plus the displayed
   thumbprint and expiration date. Do not paste the certificate into agent
   chat. The Entra phase is not complete until this transfer is confirmed.
4. **Record the configured Application ID URI.** The Workday SAML Service
   Provider ID and Entra Application ID URI have different roles; their
   strings do not have to differ. Copy the exact existing URI from the paired
   app registration. Do not generate `api://{entraAppId}`, infer an alias,
   or change working SSO merely to match an example. If the URI is absent or
   its intended use is unclear, request administrator and connector-owner
   confirmation; missing evidence is not successful verification.
5. **Confirm the application pairing.** Match the enterprise application to
   its app registration by the same Application ID. Do not pair by display
   name. Stop on no match or more than one matching app registration.
6. **Expose the connector scope without replacing existing configuration.**
   Open **App registrations -> the exact Workday application -> Expose an API**.
   Preserve every unrelated existing scope and authorized client. Preserve
   the configured Application ID URI, add or repair only the
   `user_impersonation` scope, then add authorized client application
   `4e4707ca-5f53-46a6-a819-f7765446e6ff` for that scope.
7. **Add delegated permissions.** Open **App registrations -> the exact
   Workday application -> API permissions -> Add a permission -> Microsoft
   Graph -> Delegated permissions**. Add `openid`, `profile`, and `User.Read`,
   preserving unrelated existing permissions. Then select **Grant admin
   consent**. The engaged app administrator may complete this when allowed by
   tenant policy; otherwise use the separately arranged consent-capable
   administrator for this step only.

   Do not ask the maker to arrange a
   separate consent-capable administrator unless this tenant-policy condition
   occurs.
8. **Configure assignment.** Open **Enterprise applications -> the exact
   Workday application -> Users and groups**. If assignment is required,
   assign the intended ESS employee security group; prefer a maintained group
   over individual users.
9. **Configure NameID.** Open **Enterprise applications -> the exact Workday
   application -> Single sign-on -> Attributes & Claims**. Edit **Unique User
   Identifier (Name ID)** so the source attribute equals the Workday User Name
   used by the tenant, commonly `user.mail` or `user.userPrincipalName`.

Do not append these tasks to the shareable workbook handoff. Do not repeat an
**Information to return to the maker** checklist: the workbook already
contains every required value, location, instruction, and allowed example.

After `record-entra` succeeds, the Entra app administrator sign-off is complete.
The next phase must consume the recorded identifiers and transferred
certificate without asking the maker to re-engage the Entra app administrator.
An explicit controller-detected target change or missing URI provenance in
older saved state may reopen confirmation. Preserve the saved identifiers and
valid administrator answers; request only missing confirmation. Downstream
evidence is retained, but its completion must be revalidated.

The API Hub owner must confirm how `token:ResourceUri` resolves the resource
and SAML audience for `aad3rdPartySamlWithGenericSecondLegCertificate`,
including supported HTTP and `api://` alias arrangements. URI syntax and an
administrator attestation alone do not prove connector compatibility. Do not
prescribe a new URI arrangement until that contract is confirmed.

After the concise handoff and workbook are shared, ask exactly:

**Has the Microsoft Entra administrator completed their task?**

Do not treat the answer as a broad "everything is done" confirmation or as
configuration evidence. It is only the coordination boundary before answer
collection and verification.

Present **Yes, the tasks are complete** and **Not yet** as the standard
choices, initially unset and with custom entry disabled. **Not yet** keeps the
phase waiting and does not show the response form. Only after **Yes** may the
skill record the completion boundary and collect evidence.

After **Yes**, run:

```powershell
python scripts/workday_connect.py administrator-stage --phase entra --substage completion-confirmed
```

Then tell the maker:

> - Save the completed Microsoft Entra administrator workbook on this computer.
> - In File Explorer, right-click the file and select **Copy as path**.
> - Paste the full path here, including the filename and `.xlsx` extension,
>   for example: `"C:\Users\YourName\Downloads\entra-admin-workbook.xlsx"`.

Do not require an upload or a file picker. Accept the surrounding quotes from
**Copy as path** and remove that outer pair before passing the path as a
single literal argument to the controller. Use the supplied local `.xlsx`
file directly. If it cannot be read, show the actual controller error and ask
for an accessible local path; do not guess another file or bypass permissions.
Do not ask the maker to paste the worksheet, retype the values, or hand-author
JSON. Object IDs, the scope GUID, derived tenant URLs, and complete exposed-API
identifier lists are not required. Preserve all configured Reply URLs in the
workbook rather than selecting one for bearer setup. A reply such as
"done", "all good", "continue", or "proceed" is not evidence and must not be
converted into administrator attestation.

For the certificate expiration, accept the date exactly as the administrator
copies it from the portal. Do not ask for an ISO timestamp or require a time or
timezone. The controller accepts common date-only, timestamp, numeric, and
month-name formats and ignores any time component. If an all-numeric date is
inherently ambiguous, preserve the displayed date rather than guessing a
different locale.

After submission, validate the complete workbook once. If fields are missing,
invalid, or internally inconsistent, retain every safe valid answer, name the
returned `invalidFields` and `outstandingFields`, repeat their applicable
`captureInstructions` portal locations, and ask the administrator to correct
those cells in the same workbook. Ask the maker to save the corrected
`.xlsx` file and provide its full path again. Do not replay the full worksheet
or revert to one-by-one chat questions.

When the controller returns `details.fieldErrors`, show every returned label
and its correction in one response, including the accepted answers for a
choice cell. Do not stop after the first invalid field. If the workbook is
encrypted or protected, explain that specific limitation and show the
approved-readable-copy guidance above; do not call it a corrupt workbook,
request a password, or retry parsing it with ad hoc tools. Preserve completed
phases and resume the same file-path collection boundary. A chat reply such as
**Yes** does not correct a rejected workbook cell or establish its attestation.

Do not perform a maker-authenticated Graph reread after the maker provides the
completed workbook path. Role-aware execution will perform those real API
checks later.

Persist the Application ID, administrator-confirmed `entraAppIdUri` with its
observed value and evidence provenance,
the observed `workdaySamlEntityId`, separately confirmed `connectorResourceUri`,
the complete `replyUrls` list, derived `microsoftEntraIdentifier`, derived
`entraLoginUrl`, an explicitly supplied browser ACS `replyUrl` (if any), and safe certificate metadata. Object
IDs and the scope GUID are optional future role-aware verification evidence;
do not ask the maker to transcribe them. Never persist certificate contents.

For a portal-only setting that Graph cannot prove, include its non-secret
administrator confirmation in the `checks` object rather than claiming the
skill changed it.

When a structured response contains both valid and invalid fields, write the
safe validated values and the names to reopen to
`.local/connect/workday-da/entra-partial-evidence.json`, then run:

```powershell
python scripts/workday_connect.py record-administrator-evidence --phase entra --evidence-file ".local\connect\workday-da\entra-partial-evidence.json"
```

On resume, use the Entra app administrator entry returned by `status`. Do not
redisplay a completed handoff; collect only its `invalidFields` and
`outstandingFields`.

Pass the supplied workbook path as a single literal argument; never execute
path text as shell code:

```powershell
python scripts/workday_connect.py record-entra --verification-worksheet-file "<completed-entra-workbook-full-path>"
```

Successful Entra validation completes only the Entra administrator phase.
Continue with fresh Workday administrator engagement, completion confirmation,
and the completed Workday administrator workbook. Matching saved tenant
settings do not waive that handoff or establish Workday-side completion.

If an exact replay matches the persisted evidence, the controller returns
`replayed: true`. If a completed phase now returns `driftDetected: true`, the
controller has reopened Entra and invalidated downstream deployment state.
Repeat the guided administrator handoff for the changed target; do not
continue from the stale tenant foundation.

The JSON must contain the Workday application ID, administrator-confirmed
`samlIdentifier` and `connectorResourceUri` checks with observed values and
provenance, all captured Reply URLs, safe
certificate metadata, and one evidence object for each required check. The
controller adds the already verified tenant ID and derives only the Microsoft
Entra Identifier and Login URL. The SAML Identifier, Application ID URI and
connector resource URI must come from administrator-confirmed evidence. Directory and
application display names, object IDs, and the scope GUID are not required and
must not be requested:

```json
{
  "application": {
    "appId": "XXXX",
    "replyUrls": [
      "https://{configured-workday-acs}"
    ]
  },
  "certificate": {
    "thumbprint": "{thumbprint}",
    "validTo": "2027-01-01T00:00:00Z"
  },
  "checks": {
    "applicationIdUri": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation",
      "observedValue": "{configured-application-id-uri}"
    },
    "samlIdentifier": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation",
      "observedValue": "{configured-identifier-matching-actual-workday-sp-id}"
    },
    "connectorResourceUri": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation",
      "observedValue": "{independently-confirmed-connector-resource-uri}"
    },
    "samlMode": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation"
    },
    "signingCertificate": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation"
    },
    "connectorPreauthorized": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation"
    },
    "graphDelegatedPermissions": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation"
    },
    "adminConsent": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation"
    },
    "userAssignment": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation"
    },
    "nameId": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation",
      "observedValue": "user.userPrincipalName"
    },
    "samlSigningOption": {
      "outcome": "confirmed",
      "provenance": "administrator-attestation",
      "observedValue": "Sign SAML response and assertion"
    }
  }
}
```

For this guided release, use `administrator-attestation` with outcome
`confirmed`. Role-aware execution may later supply `microsoft-graph` with
outcome `verified`. Include every configured Reply URL in `replyUrls`, or
an empty array if none are configured; do not choose a first/default ACS for
bearer setup. For the three preservation checks, use `preserved` when
the required setting already coexists with unrelated configuration and
`remediated` when a targeted repair was required without replacing unrelated
values. The command rejects a different tenant and incomplete,
provenance-free, or internally inconsistent evidence. Resume by showing only
failed remediation, not by repeating the full guide.
