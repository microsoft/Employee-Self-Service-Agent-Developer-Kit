import type { Failure, FailureCode, WorkiqDiagnostic } from './contracts';

const errors: Record<FailureCode, { status: number; message: string }> = {
  auth_scope_missing: { status: 403, message: 'The returned authorization lacks WorkIQAgent.Ask. Review the configured delegated permission and administrator consent.' },
  invalid_request: { status: 400, message: 'The request is invalid. Send a text message of 1 to 16,000 characters.' },
  agent_not_allowed: { status: 400, message: 'This agent is not in this tab\'s current WorkIQ catalog. Refresh agents and choose an available agent.' },
  auth_configuration: { status: 503, message: 'Set WORKIQ_CLIENT_ID and WORKIQ_TENANT_ID in .env to your own Microsoft Entra public-client registration, then restart. Follow the registration and consent steps in README.md; do not add a client secret.' },
  unsupported_activity: { status: 400, message: 'Only text messages can be sent. Uploads, card submissions, events, and speech are not supported.' },
  forbidden: { status: 403, message: 'This local app only accepts requests from its own loopback origin.' },
  session_expired: { status: 401, message: 'This browser session expired or the server restarted. Reload the page to reconnect.' },
  not_found: { status: 404, message: 'This conversation does not belong to this browser session.' },
  busy: { status: 409, message: 'A request is already running. Wait for it to finish, or use New chat to leave this conversation.' },
  duplicate_activity: { status: 409, message: 'This message was already submitted. It has not been sent again.' },
  chat_replaced: { status: 410, message: 'This conversation was replaced. Its late response has been discarded.' },
  new_chat_required: { status: 409, message: 'Start a new chat before sending another message; the previous turn did not finish reliably.' },
  limit_reached: { status: 429, message: 'The local session limit was reached. Close unused tabs or start a new chat.' },
  auth_required: { status: 401, message: 'Sign in with your Microsoft work account.' },
  auth_failed: { status: 502, message: 'Microsoft sign-in could not be completed. No authorization was accepted. Start sign-in again; tenant restrictions may require administrator help.' },
  auth_exchange_failed: { status: 502, message: 'Microsoft returned to the callback, but the backend could not exchange the authorization code. Verify the client uses a Mobile and desktop redirect of http://localhost:12798/callback and that tenant consent is granted, then start sign-in again in this tab.' },
  auth_identity_failed: { status: 502, message: 'The returned authorization did not match this sign-in attempt or the configured tenant. It was discarded. Start sign-in again in the original chat tab with the intended account.' },
  auth_cancelled: { status: 409, message: 'Sign-in was canceled or declined. The app has not connected to WorkIQ.' },
  auth_expired: { status: 408, message: 'This sign-in attempt expired. Start a new sign-in attempt from the app.' },
  auth_port_busy: { status: 409, message: 'The WorkIQ sign-in callback port 12798 is in use. Finish any other local sign-in, then try again. This app will not stop another process.' },
  access_denied: { status: 403, message: 'WorkIQ returned HTTP 403 (Forbidden). This alone does not establish missing admin consent. Check the error details and your WorkIQ entitlement, agent access, and tenant policy. No request was retried.' },
  capability_missing: { status: 503, message: 'WorkIQ does not expose the required agent catalog or agent-bound chat capabilities for this account or client. No default agent or alternative transport will be substituted.' },
  workiq_error: { status: 502, message: 'WorkIQ reported a failed turn. Any partial reply is incomplete; the request was not retried.' },
  workiq_unavailable: { status: 503, message: 'The WorkIQ connection was interrupted or is unavailable. Check connectivity; no submitted question was retried.' },
  conversation_unavailable: { status: 502, message: 'WorkIQ could not continue this conversation. The conversation or chat endpoint may be unavailable. No question was retried and no other agent was substituted.' },
  conversation_endpoint_unavailable: { status: 503, message: 'WorkIQ did not allow an agent-bound conversation to be created. The agent or REST endpoint may not be enabled for this account or client. Your question was not sent.' },
  conversation_creation_failed: { status: 502, message: 'WorkIQ did not confirm creation of the agent conversation. An empty conversation may have been created remotely, but your question was not sent and creation was not automatically retried.' },
  rate_limited: { status: 429, message: 'WorkIQ is rate limiting requests. Wait before starting a new chat. This request was not automatically retried.' },
  conversation_mismatch: { status: 502, message: 'WorkIQ returned a different agent or conversation identity. The response was not attached to this chat, and no question was retried.' },
  timeout: { status: 504, message: 'The WorkIQ request timed out. It may still be processing remotely; this app will not retry automatically.' },
  malformed_response: { status: 502, message: 'WorkIQ returned an unexpected or incomplete response. It was not presented as a successful answer.' },
  network_error: { status: 503, message: 'The connection to the local server was interrupted. The request may still be processing; it was not retried.' }
};

function admissionReason(code: string): string | undefined {
  switch (code) {
    case 'NoPolicy':
      return 'WorkIQ reports no billing policy for the caller\'s tenant. Ask an administrator to review WorkIQ billing configuration.';
    case 'NoEntitlements':
      return 'WorkIQ reports no AI-credit entitlement for this caller. Ask an administrator to check the user\'s WorkIQ billing-policy coverage.';
    case 'QuotaExhausted':
      return 'WorkIQ reports that the caller\'s AI-credit quota is exhausted. Ask an administrator to review the applicable quota and spending policy.';
    case 'MissingIdentity':
      return 'WorkIQ\'s admission check could not identify the caller. Share the request ID with the WorkIQ service owner.';
    default:
      return undefined;
  }
}

export class BridgeError extends Error {
  readonly code: FailureCode;
  readonly status: number;
  readonly needsNewChat: boolean;

  constructor(
    code: FailureCode, needsNewChat = false, readonly diagnostic?: WorkiqDiagnostic
  ) {
    const reason = code === 'access_denied' && diagnostic?.httpStatus === 403
      ? diagnostic.serviceCodes.map(admissionReason).find(message => message !== undefined)
      : undefined;
    super(reason ? `WorkIQ returned HTTP 403 (Forbidden). ${reason} The request was not retried.` : errors[code].message);
    this.name = 'BridgeError';
    this.code = code;
    this.status = errors[code].status;
    this.needsNewChat = needsNewChat;
  }

  get failure(): Failure {
    return {
      code: this.code, message: this.message, needsNewChat: this.needsNewChat,
      ...(this.diagnostic ? { diagnostic: this.diagnostic } : {})
    };
  }
}

export function asBridgeError(error: unknown, fallback: FailureCode): BridgeError {
  return error instanceof BridgeError ? error : new BridgeError(fallback);
}
