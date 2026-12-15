# WorkIQ Web Chat sample

A local, single-user React + TypeScript sample connecting **Microsoft Bot Framework Web Chat to WorkIQ REST** through a small Node backend. This is not a hosted service or an importable Copilot Studio topic.

## Run locally

Use **Node.js 24 LTS**, npm, and a current Edge or Chrome browser. Your Microsoft work account needs a tenant [enabled for WorkIQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/enable-work-iq), including applicable agent access and billing.

Follow Microsoft's [application registration guide](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/a2a/quickstart#register-the-application-in-microsoft-entra) with these settings:

- Your own single-tenant Microsoft Entra public-client registration; no client secret.
- **Mobile and desktop applications** redirect: **`http://localhost:12798/callback`**. Enable **Allow public client flows** and keep port 12798 available.
- Delegated **Work IQ / WorkIQAgent.Ask**, reviewed and consented to by an authorized administrator. The requested scope is `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask`, plus standard OIDC and `offline_access` scopes.

**WorkIQAgent.Ask permits agent-accessible reads and writes on your behalf; it is not read-only.** Review the [permission definition](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/permissions) and the agent you select. Disabling card submissions does not restrict an agent's actions.

From the sample directory, copy [`.env.example`](.env.example) without overwriting existing configuration (PowerShell):

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

In `.env`, replace `WORKIQ_CLIENT_ID` and `WORKIQ_TENANT_ID` with your registration's GUIDs. Do not add tokens or secrets. Then run:

```sh
npm ci
npm run build
npm start
```

Open **http://127.0.0.1:4317/** using that exact address. Click **Sign in to WorkIQ**, complete Microsoft's sign-in yourself, and choose an agent. If the popup is blocked, use **Continue to Microsoft sign-in**. No agent or question is selected automatically.

For development, use `npm run dev` instead of `npm start`. Stop with **Ctrl+C**; restart after changing `.env`. `PORT` changes only the app port, not the callback.

## WorkIQ calls

[`server/workiq.ts`](server/workiq.ts) makes exactly these three operations against **`https://workiq.svc.cloud.microsoft`**, with the Microsoft bearer token added only by the backend:

| Method | Path | When |
| --- | --- | --- |
| `GET` | `/a2a/.agents` | Sign-in completion or Refresh agents |
| `POST` | `/rest/conversations` | First message in a new local chat |
| `POST` | `/rest/conversations/{encoded-native-id}/chatOverStream` | Every message, including follow-ups |

Conversation creation sends the entire selected opaque catalog ID:

```json
{ "agentId": "<full selected agent ID>" }
```

Each streamed turn sends:

```json
{
  "message": { "text": "<user question>" },
  "locationHint": { "timeZone": "<browser IANA time zone>" },
  "responseOptions": {
    "isAdaptiveCardEnabled": true,
    "isAnnotationsEnabled": true,
    "isDeltaStreamingEnabled": false
  }
}
```

The agent ID is bound at creation, not repeated in the chat body. [`server/conversations.ts`](server/conversations.ts) maps the local Web Chat ID to the native WorkIQ ID and cancels replaced chats. Follow-ups keep the same native ID, visible under **Connection details**. SSE snapshots become validated local NDJSON events and Web Chat activities through [`src/workiq-chat-adapter.ts`](src/workiq-chat-adapter.ts) and [`src/Chat.tsx`](src/Chat.tsx).

**Targeting caveat:** the [generic creation example](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/rest/copilotroot-post-conversations) sends `{}`; this sample sends `agentId` and requires a matching creation echo. Catalog membership, matching echoes, and answer wording do not prove which agent executed or that every listed agent supports REST. Verify your intended agent in your environment.

## Lifecycle and safety

- **Sign in again after every page load or refresh.** Each page owns independent authentication, catalog and chat state. Microsoft tokens stay in backend memory; no credentials or transcripts are persisted locally. Page exit and sign-out release that session and cancel active work. Cleanup is best-effort, with four-hour idle expiration if the browser cannot reach the server.
- **Local only.** The server binds `127.0.0.1`, checks Host/Origin/Fetch Metadata, and requires a page capability for API access. Owned-app MSAL uses PKCE, state, nonce and tenant/account/scope checks. Do not tunnel or host this sample for others; other processes under the same OS account are outside its trust boundary.
- **No automatic questions or replays.** One turn runs at a time. New chat or agent switching clears the local transcript and rejects late replies; cancellation does not undo remote actions or delete WorkIQ history. Cumulative streaming is not guaranteed token-by-token. Failed or interrupted replies remain incomplete, including failures returned under HTTP 200.
- **Cards only when returned.** Supported cards and citations render after validation; cards appear only on successful completion. HTTPS links and local ShowCard/ToggleVisibility actions work. Inputs/submissions, remote images/media, uploads and speech are disabled or shown with a safe fallback.

For failures, expand **WorkIQ error details** for safe service codes, validation stages and request IDs. A generic HTTP 403 alone does not establish missing consent; check entitlement, billing, agent access and tenant policy. No other agent or transport is substituted.

## Validation

```sh
npm test
npm run test:browser
```

Tests exercise the sample's auth, local security, streaming, cancellation, cards and page lifecycle. Browser smoke tests require **Microsoft Edge** and unused port **4318**, with real Web Chat and offline MSAL/REST fixtures; they never invoke a live agent and cannot establish live WorkIQ access. Production has no fixture fallback.

The lockfile pins versions and integrity without registry-specific download URLs. `npm ci` uses your configured registry; preserve this format with `npm install --omit-lockfile-registry-resolved` when intentionally updating dependencies. Do not share `.env`, `.git` history, dependencies, generated output, logs or diagnostic captures.

References: [WorkIQ REST overview](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/api-overview), [streamed chat API](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/rest/copilotconversation-chatoverstream), [Web Chat React sample](https://github.com/microsoft/BotFramework-WebChat/tree/main/samples/01.getting-started/e.host-with-react).
