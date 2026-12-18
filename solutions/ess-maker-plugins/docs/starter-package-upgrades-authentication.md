# Starter package upgrades: how sign-in and API calls are authenticated

This describes what the plugin does today. It does not use on-behalf-of (OBO),
and it never calls Dataverse. File names such as `client.py` are in
`solutions/ess-maker-plugins/starter-package-upgrades/server/starter_package_upgrades/`;
other paths start at the repository root.

## Summary

- **Host to MCP server: no authentication.** The Copilot Cowork package sets the
  connector's `authorization` to `{"type": "None"}`
  (`solutions/ess-maker-plugins/scripts/build.py`, `cowork_manifest`), so Cowork sends the
  server no token.
- **MCP server to Microsoft: the server signs the maker in itself.** It runs an
  OAuth 2.0 authorization code flow with PKCE as an Entra **public client**, using
  the ADK AgentBuilder app ID `417219b4-3a7d-42a2-bdb1-972bd8281a02`
  (`client.py`, `CLIENT_ID`). There is no client secret and no on-behalf-of exchange.
- **The maker signs in in their own browser.** The server hands Cowork a sign-in
  link. Cowork shows it, and the maker opens it.
- **MCP server to Power Platform API: the maker's own delegated token**, sent as
  `Authorization: Bearer <token>`. The token carries the maker's identity, and the
  plugin adds no permissions of its own.
- **Dataverse: not called.** The plugin has no Dataverse code. The ADK scripts use
  a different public client for Dataverse (`solutions/ess-maker-skills/scripts/auth.py`).

## Who talks to whom

```mermaid
flowchart LR
    U([Maker]) --- C[Copilot Cowork<br/>skill and connector]
    C -- "MCP over HTTPS<br/>no Authorization header" --> S[MCP server<br/>maker's computer or codespace<br/>public client 417219b4]
    U -- "opens the sign-in link" --> B[Maker's browser]
    B <-- "sign in and consent" --> E[Microsoft Entra ID]
    B -- "form_post code and state<br/>to http://localhost:8766" --> S
    S -- "code plus PKCE verifier" --> E
    S -- "Bearer: maker's delegated token" --> P[Power Platform API<br/>api.powerplatform.com and<br/>environment host]
```

## Sequence: remote mode (Cowork)

```mermaid
sequenceDiagram
    autonumber
    participant U as Maker
    participant C as Cowork (skill)
    participant S as MCP server (maker's computer or codespace)
    participant B as Maker's browser
    participant E as Entra ID
    participant P as Power Platform API

    C->>S: connect_upgrade_account (no Authorization header)
    S->>S: new MSAL public client and empty in-memory cache
    S->>S: initiate_auth_code_flow, make verifier, challenge, state, nonce
    S->>S: keep the flow, keyed by state, for 10 minutes
    S-->>C: sign_in_pending with the sign-in link
    C-->>U: show the link, ask the maker to open it
    U->>B: open the link
    B->>E: authorize request with code_challenge (S256), redirect_uri localhost:8766
    E-->>B: sign-in and consent prompts
    B->>E: maker signs in
    E-->>B: page that POSTs code and state to http://localhost:8766
    B->>S: POST code and state to port 8766 (local, or forwarded to a codespace)
    S->>S: look up the flow by state, reject if unknown, used or expired
    S->>E: redeem code plus code_verifier (no client secret)
    E-->>S: access, refresh and ID tokens for the maker
    S->>S: store tokens in this sign-in's cache only
    S->>S: check tenant, account and allowlist (if set), then adopt the cache
    S-->>B: sign-in result
    U->>C: "done"
    C->>S: get_upgrade_connection
    S-->>C: signed in, with account and tenant
    C->>S: list environments, list agents, open the upgrade
    S->>S: acquire_token_silent (refreshes if needed)
    S->>P: HTTPS request with Authorization Bearer token
    P-->>S: response
    S-->>C: result
```

## Step by step

### 1. Start (`remote/connections.py`: `ConnectionRegistry._start`)

Cowork calls `connect_upgrade_account`. The server skips a new sign-in in two cases: this
connection already has a sign-in on the same ring that fits the tenant and account the
call names (if any), still works silently, and `switchAccount` isn't set, so it returns
the current status; or a sign-in for the same ring (and tenant, when one is named) is
already waiting, so the call waits on that one (step 5). Otherwise it starts a new sign-in:

1. Creates an empty in-memory `msal.SerializableTokenCache` for this sign-in.
2. Builds an MSAL `PublicClientApplication` for the app above. The authority is
   `https://login.microsoftonline.com/organizations`, or the tenant if the caller
   gave one (`authentication.py`, `Authenticator.public_app`).
3. Calls `initiate_auth_code_flow` with:
   - scopes `CopilotStudio.MinimalBot.Read`, `CopilotStudio.MinimalBot.ReadWrite` and
     `CopilotStudio.MakerOperations.Read` on the ring's audience (`https://api.powerplatform.com`
     for `prod`), plus `offline_access`, `openid` and `profile`
     (`authentication.py`, `scopes_for`);
   - `redirect_uri=http://localhost:8766` (the default sign-in port; `--sign-in-port` or
     `ESS_UPGRADE_SIGN_IN_PORT` changes it) and `response_mode=form_post`;
   - `prompt=select_account`, and `login_hint` when an account was named.

MSAL generates four values:

| Value | Where it goes | Purpose |
|---|---|---|
| Code verifier | Server memory only | Proves the redeemer started the flow |
| Code challenge (SHA-256 of the verifier) | In the link | Entra stores it with the code it issues |
| `state` | In the link and in the server's waiting-sign-in table | Ties the returned code to this connection |
| `nonce` | In the link | Ties the ID token to this request |

The server returns only the link (plus its expiry and the sign-in port) to Cowork.

Limits: a link works for 10 minutes. Server-wide, at most 10 sign-ins may start per
minute and at most 5 may wait at once. Each connection has one waiting sign-in.

### 2. The maker signs in

The maker opens the link in their own browser, picks the account (`prompt=select_account`)
and consents. The skill tells Cowork to show the link exactly as returned and never open
it itself (`solutions/ess-maker-plugins/starter-package-upgrades/skills/connect/SKILL.md`).

### 3. Return through the sign-in port (`remote/sign_in_port.py`)

Entra makes the browser POST `code` and `state` to `http://localhost:8766` on the
maker's computer. When the server runs on that computer (published through a dev tunnel),
the listener receives it directly; the tunnel never publishes the sign-in port. A server in a
codespace receives it only if the port is forwarded: VS Code desktop does it while connected,
or the maker runs `gh codespace ports forward 8766:8766 -c <codespace-name>`.

The listener binds to `127.0.0.1` and accepts a request only when:

- the `Host` header is `localhost:<port>` or `127.0.0.1:<port>` (anything else gets 421);
- it is a form POST of at most 16 KB and 32 fields;
- it has `state` plus either `code` or `error`.

It never logs codes, tokens or state.

### 4. Redeem the code (`ConnectionRegistry.complete`, `BrowserSignIn.redeem`)

The registry removes the waiting sign-in for that `state`, so a link works once. An
unknown or already-used `state` gets a 400, and an expired link is refused. Otherwise it calls
MSAL's `acquire_token_by_auth_code_flow(flow, response)`, which checks that the returned
`state` matches and sends the code and the **code verifier** to Entra's token endpoint.
Entra hashes the verifier and compares it with the stored challenge, so a stolen code is
useless without the verifier. Entra returns the access, refresh and ID tokens into this
sign-in's private cache.

### 5. Check who signed in (`ConnectionRegistry._finish`, `authentication.py`: `identity_from_result`)

Before showing a successful sign-in page, the browser callback verifies that the
connection is still open and the link hasn't expired or been replaced. It then checks:

- an access token came back (errors map to `sign_in_unavailable` when Microsoft refused
  the app, and to `sign_in_required` when the maker cancelled or the sign-in failed
  for another reason);
- the token's `tid` equals the requested tenant, when one was requested;
- the signed-in account is identified by MSAL's home account ID (`uid.utid` from the
  response's `client_info`), and exactly one cached account must match;
- the username matches `login_hint`, when one was given;
- the server's allowlist, when it has one. Each list that is set must match, and a list
  that isn't set restricts nothing (`ConnectionRegistry._allowed`):
  - accounts (`--allow-account` and `ESS_UPGRADE_ALLOWED_ACCOUNTS`, combined into one
    list): the signed-in username must be on the list;
  - tenants (`--allow-tenant` and `ESS_UPGRADE_ALLOWED_TENANTS`, combined into one list):
    the token's tenant must be on the list;
  - both lists set: the account **and** the tenant must match;
  - neither list set: any Microsoft account can sign in.

If any check fails, the server discards the sign-in and returns an error:
`identity_mismatch` for the tenant, account and username checks, and `account_not_allowed`
for the allowlist. A failed switch leaves the previous account and target intact.
Otherwise the connection adopts the cache, records the account, tenant and home
account ID, and clears the previous target. Cowork calls `get_upgrade_connection`
to read the result. Older clients can still collect it by repeating
`connect_upgrade_account` with the same arguments.

### 6. Call the APIs (`connection.py`, `client.py`, `api.py`)

Each later Power Platform operation asks MSAL for a token with `acquire_token_silent` from the connection's
cache, which refreshes it with the refresh token when needed. In remote mode the server
never opens a prompt: if silent acquisition fails it returns `sign_in_required`, and the
maker needs a new link.

The token goes out as `Authorization: Bearer <token>` with `x-ms-client-name: CopilotStudio`.
Before sending it, the server checks that the environment host is
`https://*.environment.api.powerplatform.com` for the ring (`client.py`, `validate_environment_host`).
All three scopes are on one audience, so each call uses a single access token (refreshed as needed).

| Operation | Route |
|---|---|
| List environments | `GET {audience}/environmentmanagement/environments` |
| List agents | `GET {environment host}/copilotstudio/minimalBots/api` |
| Get agent | `GET .../minimalBots/api/{agentId}` |
| Components | `POST .../minimalBots/api/{agentId}/components` |
| Preview | `POST .../minimalBots/{agentId}/starterPackageUpgrade/preview` |
| Apply (off in this release) | `POST .../minimalBots/{agentId}/starterPackageUpgrade/apply` |

### 7. Lifetime

Tokens live in memory only. A connection ends after 30 minutes idle, 8 hours in total, or
when the server stops or the MCP session closes, and its cache is dropped. A server
allows at most 10 connections.

## Local mode (Copilot CLI and app, VS Code, Claude)

The same app ID, authority and scopes, but MSAL's `acquire_token_interactive` opens the
browser and listens on its own localhost port (`authentication.py`, `Authenticator.acquire`).
Tokens go to the OS credential store when one is available; otherwise to an owner-only
(`0600`) file in GitHub Codespaces, or to memory only elsewhere.

## What this is not

| | Today | OBO |
|---|---|---|
| What the host sends the server | Nothing (`None`) | The user's token for the server's own API |
| The server's Entra role | Public client; the user signs in to it directly | Confidential client that exchanges the incoming token |
| Who proves the user's identity | The maker's browser, through the local or forwarded sign-in port | The host, through the Microsoft Enterprise token store |
| Server credential | None | Certificate, secret or managed identity |

Getting there would need an Entra app that exposes a delegated scope, an SSO registration
with `OAuthPluginVault` in the Cowork manifest, token validation in the server (issuer, audience,
`azp`, `scp`), `acquire_token_on_behalf_of` for the Power Platform scope, consent in each customer
tenant, and a hosted server. See Microsoft's
[Cowork line-of-business API guide](https://learn.microsoft.com/copilot/cowork/cowork-connect-lob-api).

## Verified and not verified

Verified by running the real server locally with no `Authorization` header: the sign-in link
carries the client ID, `response_type=code`, `redirect_uri=http://localhost:<sign-in port>`,
`response_mode=form_post`, the three scopes, `code_challenge_method=S256`, `login_hint` and
`prompt=select_account`, and has no client secret. The sign-in port refused a foreign `Host`
header with 421 and an unknown `state` with 400. That check stopped at the link: no sign-in
was completed.

Not verified:

- which of the three scopes each route needs (the plugin requests all three);
- whether the Power Platform scopes can be granted to another app or used through OBO;
- whether Cowork's `OAuthPluginVault` works end to end for this case;
- whether this app ID can obtain a Dataverse token silently, if Dataverse is ever needed.
