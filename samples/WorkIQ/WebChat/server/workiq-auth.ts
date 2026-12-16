import { randomBytes, timingSafeEqual } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';
import {
  CryptoProvider, PublicClientApplication,
  type AccountInfo, type AuthenticationResult, type Configuration
} from '@azure/msal-node';
import { z } from 'zod';
import type { AuthStatus, Failure, FailureCode } from '../shared/contracts';
import { asBridgeError, BridgeError } from '../shared/errors';
import { callbackPage, OAuthCallbackServer } from './oauth-callback';

export const WORKIQ_SCOPE = 'api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask';
const SCOPES = [WORKIQ_SCOPE, 'offline_access'];
const configurationSchema = z.object({ clientId: z.string().uuid(), tenantId: z.string().uuid() });
export type AuthConfiguration = z.infer<typeof configurationSchema>;
export type AuthClient = Pick<PublicClientApplication, 'getAuthCodeUrl' | 'acquireTokenByCode' | 'acquireTokenSilent'>;
export type AuthClientFactory = (configuration: Configuration) => AuthClient;

export interface WorkiqAccess {
  readonly revision: number;
  getAccessToken(signal: AbortSignal): Promise<string>;
  invalidate(): void;
}

export interface AuthController {
  start(): Promise<AuthStatus>;
  status(): AuthStatus;
  cancel(): void;
  close(): void;
  onAuthenticated?: () => void;
}

type AuthFlow = {
  client: AuthClient;
  releaseCallback?: () => void;
  redirectUri: string;
  state: string;
  nonce: string;
  verifier?: string;
  authorizationUrl?: string;
  expires: number;
  claimed: boolean;
  controller: AbortController;
  timer?: ReturnType<typeof setTimeout>;
};

export class WorkiqOAuth implements AuthController, WorkiqAccess {
  #configuration?: AuthConfiguration;
  #session?: { client: AuthClient; account: AccountInfo };
  #flow?: AuthFlow;
  #failure?: Failure;
  #stopped = false;
  #revision = 0;
  private readonly lifetime = new AbortController();
  private readonly createClient: AuthClientFactory;
  private readonly now: () => number;
  onAuthenticated?: () => void;

  constructor(
    appOrigin: string,
    private readonly callbacks: OAuthCallbackServer,
    options: {
      configuration?: AuthConfiguration;
      createClient?: AuthClientFactory;
      now?: () => number;
    } = {}
  ) {
    const origin = new URL(appOrigin);
    if (origin.origin !== appOrigin || origin.hostname !== '127.0.0.1' || origin.protocol !== 'http:') {
      throw new Error('OAuth must return to the local app origin.');
    }
    const parsed = configurationSchema.safeParse(options.configuration ?? {
      clientId: process.env.WORKIQ_CLIENT_ID,
      tenantId: process.env.WORKIQ_TENANT_ID
    });
    if (parsed.success) this.#configuration = parsed.data;
    this.createClient = options.createClient ?? (configuration => new PublicClientApplication(configuration));
    this.now = options.now ?? Date.now;
  }

  get revision(): number { return this.#revision; }

  status(): AuthStatus {
    if (!this.#configuration) return { phase: 'error', error: new BridgeError('auth_configuration').failure };
    if (this.#flow && this.now() >= this.#flow.expires) this.fail(this.#flow, new BridgeError('auth_expired'));
    if (this.#session) return { phase: 'signed_in' };
    if (this.#flow) return {
      phase: 'pending',
      ...(!this.#flow.claimed && this.#flow.authorizationUrl ? { authorizationUrl: this.#flow.authorizationUrl } : {}),
      expiresAt: new Date(this.#flow.expires).toISOString()
    };
    if (this.#failure) return { phase: 'error', error: this.#failure };
    return { phase: 'signed_out' };
  }

  async start(): Promise<AuthStatus> {
    if (!this.#configuration) throw new BridgeError('auth_configuration');
    if (this.#stopped) throw new BridgeError('auth_failed');
    this.status();
    if (this.#session) return { phase: 'signed_in' };
    if (this.#flow) return this.status();
    this.invalidate();
    this.#failure = undefined;
    const client = this.createClient({
      auth: {
        clientId: this.#configuration.clientId,
        authority: `https://login.microsoftonline.com/${this.#configuration.tenantId}`
      },
      system: {
        disableInternalRetries: true,
        loggerOptions: { piiLoggingEnabled: false, loggerCallback: () => {} }
      }
    });
    const flow: AuthFlow = {
      client, claimed: false, redirectUri: '',
      state: randomBytes(32).toString('base64url'),
      nonce: randomBytes(32).toString('base64url'),
      expires: this.now() + 10 * 60_000, controller: new AbortController()
    };
    this.#flow = flow;
    flow.timer = setTimeout(() => this.fail(flow, new BridgeError('auth_expired')), 10 * 60_000).unref();
    try {
      const registration = await this.callbacks.register(flow.state, {
        receive: (req, res) => this.callback(flow, req, res),
        fail: error => { this.fail(flow, error); }
      }, flow.controller.signal);
      flow.releaseCallback = registration.release;
      this.assertFlow(flow);
      flow.redirectUri = registration.redirectUri;
      const pkce = await new CryptoProvider().generatePkceCodes();
      this.assertFlow(flow);
      flow.verifier = pkce.verifier;
      const url = new URL(await interruptible(client.getAuthCodeUrl({
        scopes: [...SCOPES], redirectUri: flow.redirectUri,
        codeChallenge: pkce.challenge, codeChallengeMethod: 'S256',
        state: flow.state, nonce: flow.nonce, prompt: 'select_account'
      }), AbortSignal.any([flow.controller.signal, AbortSignal.timeout(30_000)])));
      this.assertFlow(flow);
      if (url.origin !== 'https://login.microsoftonline.com' ||
          url.pathname.toLowerCase() !== `/${this.#configuration.tenantId}/oauth2/v2.0/authorize`.toLowerCase() ||
          url.searchParams.get('client_id') !== this.#configuration.clientId ||
          url.searchParams.get('redirect_uri') !== flow.redirectUri ||
          url.searchParams.get('response_type') !== 'code' ||
          url.searchParams.get('code_challenge_method') !== 'S256' ||
          url.searchParams.get('code_challenge') !== pkce.challenge ||
          url.searchParams.get('nonce') !== flow.nonce ||
          !matches(flow.state, url.searchParams.get('state') ?? '')) {
        throw new BridgeError('auth_failed');
      }
      flow.authorizationUrl = url.href;
      return this.status();
    } catch (error) {
      const failure = typeof error === 'object' && error !== null && 'code' in error && error.code === 'EADDRINUSE'
        ? new BridgeError('auth_port_busy') : asBridgeError(error, 'auth_failed');
      this.fail(flow, failure, error);
      throw failure;
    }
  }

  async getAccessToken(signal: AbortSignal): Promise<string> {
    signal.throwIfAborted();
    if (!this.#configuration) throw new BridgeError('auth_configuration');
    const session = this.#session;
    if (!session || this.#stopped) throw new BridgeError('auth_required');
    try {
      const result = await interruptible(session.client.acquireTokenSilent({
        scopes: [...SCOPES], account: session.account
      }), AbortSignal.any([signal, this.lifetime.signal, AbortSignal.timeout(30_000)]));
      if (this.#session !== session || this.#stopped) throw new BridgeError('auth_required');
      this.assertIdentity(result);
      this.assertScopes(result);
      if (result.account.homeAccountId !== session.account.homeAccountId) throw new BridgeError('auth_required');
      return result.accessToken;
    } catch (error) {
      if (signal.aborted) throw signal.reason;
      if (this.#session === session) this.invalidate();
      const failure = asBridgeError(error, 'auth_required');
      console.error(`[auth] ${failure.code}; refresh diagnostics withheld.`);
      throw failure;
    }
  }

  invalidate(): void {
    this.#session = undefined;
    this.#revision++;
  }

  private assertFlow(flow: AuthFlow): void {
    if (this.#stopped || this.#flow !== flow || flow.controller.signal.aborted || this.now() >= flow.expires) {
      throw new BridgeError('auth_expired');
    }
  }

  private assertIdentity(result: AuthenticationResult): asserts result is AuthenticationResult & { account: AccountInfo } {
    if (!result.accessToken || !result.account || !this.#configuration ||
        result.tenantId.toLowerCase() !== this.#configuration.tenantId.toLowerCase() ||
        result.account.tenantId.toLowerCase() !== this.#configuration.tenantId.toLowerCase()) {
      throw new BridgeError('auth_identity_failed');
    }
  }

  private assertScopes(result: AuthenticationResult): void {
    const prefix = 'api://workiq.svc.cloud.microsoft/';
    const normalize = (scope: string) => {
      const normalized = scope.toLowerCase();
      return normalized.startsWith(prefix) ? normalized.slice(prefix.length) : normalized;
    };
    const granted = new Set(result.scopes.map(normalize));
    if (!granted.has(normalize(WORKIQ_SCOPE))) throw new BridgeError('auth_scope_missing');
  }

  private async callback(flow: AuthFlow, req: IncomingMessage, res: ServerResponse): Promise<void> {
    let stage: FailureCode = 'auth_failed';
    try {
      const expected = new URL(flow.redirectUri);
      const url = new URL(req.url ?? '/', flow.redirectUri);
      const hostAllowed = req.headers.host === expected.host || req.headers.host === `127.0.0.1:${expected.port}`;
      const state = url.searchParams.getAll('state');
      if (!hostAllowed || req.method !== 'GET' || url.pathname !== '/callback' ||
          (req.url?.length ?? 0) > 16_384 || this.#flow !== flow || flow.claimed ||
          this.now() >= flow.expires || state.length !== 1 || !matches(flow.state, state[0]!)) {
        callbackPage(res, 400, 'Invalid or expired sign-in callback',
          'Keep your original chat tab open and start sign-in again there. This callback was not accepted.');
        return;
      }
      flow.claimed = true;
      if (url.searchParams.has('error')) {
        const failure = this.fail(flow,
          new BridgeError(url.searchParams.get('error') === 'access_denied' ? 'auth_cancelled' : 'auth_failed'),
          url.searchParams.get('error_description'));
        callbackPage(res, 400, 'Sign-in not completed', failure.message);
        return;
      }
      const codes = url.searchParams.getAll('code');
      if (codes.length !== 1 || !codes[0] || codes[0].length > 8192 || !flow.verifier) throw new BridgeError('auth_failed');
      stage = 'auth_exchange_failed';
      const result = await interruptible(flow.client.acquireTokenByCode({
        code: codes[0], scopes: [...SCOPES], redirectUri: flow.redirectUri,
        codeVerifier: flow.verifier, nonce: flow.nonce
      }), AbortSignal.any([flow.controller.signal, AbortSignal.timeout(30_000)]));
      this.assertFlow(flow);
      this.assertIdentity(result);
      this.assertScopes(result);
      const claims = z.object({ nonce: z.string() }).safeParse(result.idTokenClaims);
      if (!claims.success || claims.data.nonce !== flow.nonce) throw new BridgeError('auth_identity_failed');
      this.onAuthenticated?.();
      this.#session = { client: flow.client, account: result.account };
      this.#revision++;
      this.#flow = undefined;
      this.#failure = undefined;
      this.clearFlow(flow);
      callbackPage(res, 200, 'WorkIQ sign-in complete',
        'Only the original chat tab is signed in. Your tokens stay in its isolated backend session; choose an agent there.');
    } catch (error) {
      const failure = this.fail(flow, asBridgeError(error, stage), error);
      if (!res.writableEnded) callbackPage(res, 400, 'Sign-in not completed', failure.message);
    }
  }

  private clearFlow(flow: AuthFlow): void {
    flow.releaseCallback?.();
    flow.releaseCallback = undefined;
    flow.state = '';
    flow.nonce = '';
    flow.verifier = undefined;
    flow.authorizationUrl = undefined;
    clearTimeout(flow.timer);
  }

  private fail(flow: AuthFlow, error: BridgeError, cause?: unknown): Failure {
    // Only a bounded Entra error identifier is safe to expose, never the raw OAuth/MSAL diagnostics.
    const diagnostics = cause instanceof Error ? cause.message : typeof cause === 'string' ? cause : '';
    const entraCode = diagnostics.match(/\bAADSTS\d{4,10}\b/)?.[0];
    const failure = {
      ...error.failure,
      message: `${error.message}${entraCode ? ` Microsoft reported ${entraCode}.` : ''}`
    };
    flow.controller.abort();
    this.clearFlow(flow);
    if (this.#flow !== flow) return failure;
    this.#flow = undefined;
    this.#failure = failure;
    console.error(`[auth] ${error.code}${entraCode ? `; ${entraCode}` : ''}`);
    return failure;
  }

  cancel(): void {
    if (this.#flow) this.fail(this.#flow, new BridgeError('auth_cancelled'));
  }

  close(): void {
    this.#stopped = true;
    this.lifetime.abort();
    if (this.#flow) {
      const flow = this.#flow;
      this.fail(flow, new BridgeError('auth_cancelled'));
    }
    this.invalidate();
  }
}

function matches(expected: string, actual: string): boolean {
  const left = Buffer.from(expected);
  const right = Buffer.from(actual);
  return left.length > 0 && left.length === right.length && timingSafeEqual(left, right);
}

function interruptible<T>(pending: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(signal.reason);
    signal.addEventListener('abort', abort, { once: true });
    if (signal.aborted) abort();
    pending.then(
      value => { signal.removeEventListener('abort', abort); resolve(value); },
      error => { signal.removeEventListener('abort', abort); reject(error); }
    );
  });
}
