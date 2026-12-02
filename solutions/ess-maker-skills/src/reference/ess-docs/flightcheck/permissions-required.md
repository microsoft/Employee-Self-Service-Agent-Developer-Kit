# ESS FlightCheck — Permissions Required

FlightCheck queries several API surfaces. The surfaces used depend on whether
the configured agent follows the legacy/hybrid Dataverse path or the native
AgentBuilder no-Dataverse path.

---

## 1. Microsoft Graph (read-only)

Used for: license checks, role assignments, Entra ID, Conditional Access, user sync.

| Scope | Used by | Type |
|-------|---------|------|
| `Organization.Read.All` | AUTH-001 (Entra org) | Delegated |
| `Directory.Read.All` | PRE-008/009 (role members) | Delegated |
| `User.Read.All` | AUTH-004 (user sync sample) | Delegated |
| `Policy.Read.All` | AUTH-002 (CA policies) | Delegated |

These scopes are requested during the interactive browser sign-in. No admin
consent is required for delegated access if the user has the appropriate
admin role (Global Admin or Global Reader).

**If the user lacks permissions**: Affected checks return Warning status with
"Unable to check" instead of blocking. Other categories proceed normally.

---

## 2. Power Platform APIs

### Power Platform Admin API (BAP)

Used for: environment details, flow inventory, connection status, DLP policies.

**Requires**: Power Platform Administrator or Dynamics 365 Admin role.

| API | Used by |
|-----|---------|
| `GET /environments/{id}` | ENV-001, ENV-002, ENV-003 |
| `GET /environments/{id}/v2/flows` | External systems discovery, flow status |
| `GET /environments/{id}/connections` | WD-CONN-xxx |
| `GET /apiPolicies` | ENV-008 (DLP) |

Authentication uses the same MSAL client as Dataverse (`auth.py`), with
the scope `https://service.powerapps.com//.default`.

**If the user lacks PP Admin role**: Environment and flow checks return
Warning status. The check doesn't block; it just can't validate those items.

### Power Platform Licensing API

Used for: billing policies, Pay-as-you-go environment linkage, and environment-scoped Copilot Studio message capacity.

**Requires**: Power Platform Administrator or Dynamics 365 Admin role.

FlightCheck requests the ring-specific Power Platform API `/.default` scope and reads `GET /licensing/environments/{environmentId}/entitlements`. Capacity checks use only the single `MCSMessages` entitlement's `entitlement.capacity.allocated.value`; missing, duplicate, denied, malformed, and unavailable entitlement observations remain unresolved rather than being treated as zero.

---

## 3. Dataverse REST API

Used for: environment variable values, template config inventory.

**Requires**: System Administrator or System Customizer role in the
environment (same as what `/setup` requires).

Uses the existing `auth.py` token — no additional sign-in needed.

---

## 4. Workday SOAP API (optional)

Used for: the 17 workflow tests (WD-WF-001 through WD-WF-017) and the
WD-SEC-003 Personal Data write-permission runtime probe.

**Requires**: Workday ISU credentials. FlightCheck resolves these automatically:

1. **Environment variables** — if already set (e.g., from a CI pipeline)
2. **`.vscode/mcp.json`** — base URL and tenant are read directly (they're
   not secrets). Username/password use `${input:...}` so they can't be read.
3. **`.local/config.json`** → `connections.Workday` — tenant and base URL from
   the `/connect workday` setup
4. **Interactive prompt** — if creds still missing, prompts for ISU username
   and password at runtime. **Never saved to disk.**
5. **`.local/config.json`** → `workdayTestEmployeeId` — cached after first prompt
   so you only enter it once

Environment variables needed (if not auto-resolved):
- `WORKDAY_BASE_URL` — SOAP base URL
- `WORKDAY_TENANT` — Workday tenant name
- `WORKDAY_USERNAME` — ISU account username
- `WORKDAY_PASSWORD` — ISU account password
- `WORKDAY_TEST_EMPLOYEE_ID` — Employee ID for test queries

**If not configured**: SOAP workflow checks are skipped with a clear
message. Other Workday checks (env vars, connections, flows) still run.

---

## 5. Native AgentBuilder and Connectivity APIs

Used for native no-Dataverse agents: exact Dev-agent access, authored component
footprint, logical connector references, and environment connection health.

| Scope | Used by | Type |
|-------|---------|------|
| `CopilotStudio.MakerOperations.Read` | Foundation setup agent inventory | Delegated |
| `CopilotStudio.MinimalBot.Read` | DA-AGENT-001, DA-CONTENT-001, DA-SETUP-CONN-001 | Delegated |
| `Connectivity.Connections.Read` | DA-SETUP-CONN-001 | Delegated |

The audience is ring-specific (`api.powerplatform.com`,
`api.preprod.powerplatform.com`, or `api.test.powerplatform.com`). These
checks do not require a Dataverse endpoint or Power Platform Administrator
enumeration. Capacity remains a separate read through the same ring's Power
Platform Licensing API and uses the persisted environment ID.

---

## Graceful Degradation

FlightCheck is designed to run with whatever permissions are available:

| Missing | Impact |
|---------|--------|
| No Graph permissions | Prerequisites + Auth checks show Warning |
| No PP Admin role | Environment + flow checks show Warning |
| No Workday creds | SOAP workflow tests skipped |
| No agent files | Local file checks skipped |
| No native AgentBuilder access | Native agent/content checks fail or error |
| No native connection-inventory access | Native connection readiness errors; it never reports a guessed binding as verified |

The CLI still exits with code 0 (success) unless automated checks
produce actual Failed results. Warnings and skipped checks don't
affect the exit code.
