import { createHash } from 'node:crypto';
import { createServer, request as httpRequest } from 'node:http';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AuthenticationResult } from '@azure/msal-node';
import { WorkiqOAuth, WORKIQ_SCOPE, type AuthClient, type AuthClientFactory } from '../server/workiq-auth';
import { OAuthCallbackServer } from '../server/oauth-callback';
import { deferred } from './fixtures';

const configuration = {
  clientId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  tenantId: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
};
const account = {
  homeAccountId: 'fixture-home', environment: 'login.microsoftonline.com',
  tenantId: configuration.tenantId, username: 'fixture@example.test', localAccountId: 'fixture-local'
};
const controllers: WorkiqOAuth[] = [];
const listeners: OAuthCallbackServer[] = [];
afterEach(() => {
  for (const controller of controllers.splice(0)) controller.close();
  for (const listener of listeners.splice(0)) listener.close();
});

function listener(port = 0) {
  const callbacks = new OAuthCallbackServer(port);
  listeners.push(callbacks);
  return callbacks;
}

function fixture(options: {
  waitForExchange?: Promise<void>; now?: () => number; port?: number; badHost?: boolean;
  wrongTenant?: boolean; wrongNonce?: boolean; callbacks?: OAuthCallbackServer; user?: string;
} = {}) {
  const principal = {
    ...account, homeAccountId: options.user ?? account.homeAccountId,
    username: `${options.user ?? 'fixture'}@example.test`
  };
  function makeClient(): AuthClient {
    let nonce = '';
    let challenge = '';
    const result = (): AuthenticationResult => ({
      authority: `https://login.microsoftonline.com/${configuration.tenantId}`,
      uniqueId: account.localAccountId,
      tenantId: options.wrongTenant ? configuration.clientId : configuration.tenantId,
      scopes: [WORKIQ_SCOPE],
      account: principal,
      idToken: 'fixture-id-token',
      idTokenClaims: { nonce: options.wrongNonce ? 'wrong-nonce' : nonce },
      accessToken: `${options.user ?? 'fixture'}-access-token`,
      fromCache: false,
      expiresOn: new Date(Date.now() + 3600_000),
      tokenType: 'Bearer',
      correlationId: 'fixture-correlation'
    });
    return {
      getAuthCodeUrl: vi.fn<AuthClient['getAuthCodeUrl']>(async request => {
        nonce = request.nonce ?? '';
        challenge = request.codeChallenge ?? '';
        const url = new URL(`https://${options.badHost ? 'attacker.example' : 'login.microsoftonline.com'}/${configuration.tenantId}/oauth2/v2.0/authorize`);
        url.searchParams.set('client_id', configuration.clientId);
        url.searchParams.set('redirect_uri', request.redirectUri);
        url.searchParams.set('response_type', 'code');
        url.searchParams.set('state', request.state ?? '');
        url.searchParams.set('nonce', nonce);
        url.searchParams.set('code_challenge', challenge);
        url.searchParams.set('code_challenge_method', request.codeChallengeMethod ?? '');
        url.searchParams.set('prompt', request.prompt ?? '');
        return url.href;
      }),
      acquireTokenByCode: vi.fn<AuthClient['acquireTokenByCode']>(async request => {
        expect(request.scopes).toEqual([WORKIQ_SCOPE, 'offline_access']);
        expect(request.code).toBe('fixture-authorization-code');
        expect(request.nonce).toBe(nonce);
        expect(createHash('sha256').update(request.codeVerifier ?? '').digest('base64url')).toBe(challenge);
        await options.waitForExchange;
        return result();
      }),
      acquireTokenSilent: vi.fn<AuthClient['acquireTokenSilent']>(async request => {
        expect(request.scopes).toEqual([WORKIQ_SCOPE, 'offline_access']);
        expect(request.account).toEqual(principal);
        return result();
      })
    };
  }
  const client = makeClient();
  const clients: AuthClient[] = [];
  const createClient = vi.fn<AuthClientFactory>(received => {
    expect(received.auth).toEqual({
      clientId: configuration.clientId,
      authority: `https://login.microsoftonline.com/${configuration.tenantId}`
    });
    expect(received.cache).toBeUndefined();
    expect(received.broker).toBeUndefined();
    expect(received.auth.clientSecret).toBeUndefined();
    const next = clients.length ? makeClient() : client;
    clients.push(next);
    return next;
  });
  const callbacks = options.callbacks ?? listener(options.port);
  const controller = new WorkiqOAuth('http://127.0.0.1:4317', callbacks, {
    configuration, createClient, now: options.now
  });
  controllers.push(controller);
  return { controller, client, clients, createClient, callbacks };
}

async function callbackUrl(controller: WorkiqOAuth) {
  const status = await controller.start();
  if (!status.authorizationUrl) throw new Error('No authorization URL');
  const authorization = new URL(status.authorizationUrl);
  const redirect = authorization.searchParams.get('redirect_uri');
  if (!redirect) throw new Error('No redirect URI');
  const callback = new URL(redirect);
  callback.hostname = '127.0.0.1';
  callback.searchParams.set('state', authorization.searchParams.get('state') ?? '');
  callback.searchParams.set('code', 'fixture-authorization-code');
  return { callback, authorization };
}

describe('backend-only MSAL public-client authorization', () => {
  it('requires valid tenant-owned configuration instead of borrowing a Microsoft client ID', async () => {
    const controller = new WorkiqOAuth('http://127.0.0.1:4317', listener(), {
      configuration: { clientId: '', tenantId: '' }
    });
    controllers.push(controller);
    expect(controller.status()).toMatchObject({ phase: 'error', error: { code: 'auth_configuration' } });
    await expect(controller.start()).rejects.toMatchObject({ code: 'auth_configuration' });
  });

  it('prepares nonce/state/PKCE with no tokens in browser-visible status', async () => {
    const { controller, client, callbacks } = fixture();
    const { authorization } = await callbackUrl(controller);
    expect(authorization.origin).toBe('https://login.microsoftonline.com');
    expect(authorization.searchParams.get('state')).toHaveLength(43);
    expect(authorization.searchParams.get('nonce')).toHaveLength(43);
    expect(authorization.searchParams.get('code_challenge_method')).toBe('S256');
    expect(authorization.searchParams.get('prompt')).toBe('select_account');
    expect(client.acquireTokenByCode).not.toHaveBeenCalled();
    expect(JSON.stringify(controller.status())).not.toMatch(/accessToken|refreshToken|codeVerifier/);
    expect(fixture({ callbacks }).controller.status()).toEqual({ phase: 'signed_out' });
  });

  it('rejects incorrect and duplicate state before MSAL exchanges a code', async () => {
    const { controller, client } = fixture();
    const { callback } = await callbackUrl(controller);
    const correctState = callback.searchParams.get('state')!;
    callback.searchParams.set('state', 'incorrect');
    expect((await fetch(callback)).status).toBe(400);
    callback.searchParams.set('state', correctState);
    callback.searchParams.append('state', correctState);
    expect((await fetch(callback)).status).toBe(400);
    expect(client.acquireTokenByCode).not.toHaveBeenCalled();
    expect(controller.status().phase).toBe('pending');
  });

  it('accepts one valid callback, resets chats, and silently refreshes only in backend RAM', async () => {
    const { controller, client } = fixture();
    controller.onAuthenticated = vi.fn();
    const revision = controller.revision;
    const { callback } = await callbackUrl(controller);
    const response = await fetch(callback);
    expect(response.status).toBe(200);
    const html = await response.text();
    expect(html).toContain('WorkIQ sign-in complete');
    expect(html).not.toContain('fixture-access-token');
    expect(html).not.toContain('fixture-authorization-code');
    expect(controller.onAuthenticated).toHaveBeenCalledOnce();
    expect(client.acquireTokenByCode).toHaveBeenCalledOnce();
    expect(controller.status()).toEqual({ phase: 'signed_in' });
    expect(controller.revision).toBeGreaterThan(revision);
    expect(await controller.getAccessToken(new AbortController().signal)).toBe('fixture-access-token');
    expect(client.acquireTokenSilent).toHaveBeenCalledOnce();
    expect(JSON.stringify(controller)).not.toContain('fixture-access-token');
    expect(JSON.stringify(controller.status())).not.toContain('fixture-access-token');
    expect(html).toContain('original WorkIQ chat tab');
    expect(html).not.toContain('<a ');
    expect((await fetch(callback)).status).toBe(400);
  });

  it('rejects callback replay during token exchange', async () => {
    const gate = deferred<void>();
    const { controller, client } = fixture({ waitForExchange: gate.promise });
    const { callback } = await callbackUrl(controller);
    const first = fetch(callback);
    await vi.waitFor(() => expect(client.acquireTokenByCode).toHaveBeenCalledOnce());
    expect((await fetch(callback)).status).toBe(400);
    gate.resolve();
    expect((await first).status).toBe(200);
    expect(client.acquireTokenByCode).toHaveBeenCalledOnce();
  });

  it('rejects a forged callback Host without consuming the sign-in attempt', async () => {
    const { controller, client } = fixture();
    const { callback } = await callbackUrl(controller);
    const status = await new Promise<number | undefined>((resolve, reject) => {
      const request = httpRequest(callback, { headers: { Host: 'attacker.example' } }, response => {
        response.resume();
        resolve(response.statusCode);
      });
      request.on('error', reject);
      request.end();
    });
    expect(status).toBe(400);
    expect(client.acquireTokenByCode).not.toHaveBeenCalled();
    expect(controller.status().phase).toBe('pending');
  });

  it('never accepts consent for the user or exchanges a declined code', async () => {
    const { controller, client } = fixture();
    const { callback } = await callbackUrl(controller);
    callback.searchParams.delete('code');
    callback.searchParams.set('error', 'access_denied');
    expect((await fetch(callback)).status).toBe(400);
    expect(controller.status()).toMatchObject({ phase: 'error', error: { code: 'auth_cancelled' } });
    expect(client.acquireTokenByCode).not.toHaveBeenCalled();
  });

  it('routes simultaneous out-of-order callbacks to separate MSAL clients and accounts on one port', async () => {
    const first = fixture({ user: 'tab-one' });
    const second = fixture({ callbacks: first.callbacks, user: 'tab-two' });
    first.controller.onAuthenticated = vi.fn();
    second.controller.onAuthenticated = vi.fn();
    const [one, two] = await Promise.all([callbackUrl(first.controller), callbackUrl(second.controller)]);
    expect(one.callback.origin).toBe(two.callback.origin);
    for (const parameter of ['state', 'nonce', 'code_challenge']) {
      expect(one.authorization.searchParams.get(parameter)).not.toBe(two.authorization.searchParams.get(parameter));
    }
    expect(first.client).not.toBe(second.client);
    expect((await fetch(two.callback)).status).toBe(200);
    expect(second.controller.status()).toEqual({ phase: 'signed_in' });
    expect(first.controller.status().phase).toBe('pending');
    expect(first.controller.onAuthenticated).not.toHaveBeenCalled();
    expect(first.client.acquireTokenByCode).not.toHaveBeenCalled();
    await expect(first.controller.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
    expect((await fetch(one.callback)).status).toBe(200);
    expect(await first.controller.getAccessToken(new AbortController().signal)).toBe('tab-one-access-token');
    expect(await second.controller.getAccessToken(new AbortController().signal)).toBe('tab-two-access-token');
    expect(first.controller.onAuthenticated).toHaveBeenCalledOnce();
    expect(second.controller.onAuthenticated).toHaveBeenCalledOnce();
  });

  it.each(['cancel', 'close'] as const)('%s affects only its own pending sign-in and leaves the callback listener usable', async action => {
    const first = fixture();
    const second = fixture({ callbacks: first.callbacks });
    const [one, two] = await Promise.all([callbackUrl(first.controller), callbackUrl(second.controller)]);
    first.controller[action]();
    expect((await fetch(one.callback)).status).toBe(400);
    expect(first.client.acquireTokenByCode).not.toHaveBeenCalled();
    expect(second.controller.status().phase).toBe('pending');
    expect((await fetch(two.callback)).status).toBe(200);
    expect(second.controller.status().phase).toBe('signed_in');
  });

  it('does not replace this tab attempt when Start is pressed again', async () => {
    const { controller, createClient } = fixture();
    const first = await controller.start();
    expect(await controller.start()).toEqual(first);
    expect(createClient).toHaveBeenCalledOnce();
  });

  it('expires attempts and creates a fresh MSAL client and nonce on retry', async () => {
    let now = 0;
    const { controller, createClient, clients, callbacks } = fixture({ now: () => now });
    const peer = fixture({ callbacks });
    const peerCallback = await callbackUrl(peer.controller);
    const first = await controller.start();
    now = 10 * 60_000 + 1;
    expect(controller.status()).toMatchObject({ phase: 'error', error: { code: 'auth_expired' } });
    expect(peer.controller.status().phase).toBe('pending');
    expect((await fetch(peerCallback.callback)).status).toBe(200);
    const second = await controller.start();
    expect(second.authorizationUrl).not.toBe(first.authorizationUrl);
    expect(createClient).toHaveBeenCalledTimes(2);
    expect(clients[0]).not.toBe(clients[1]);
  });

  it('does not install late credentials after cancellation or into a replacement sign-in', async () => {
    const gate = deferred<void>();
    const { controller, client } = fixture({ waitForExchange: gate.promise });
    const { callback } = await callbackUrl(controller);
    const first = fetch(callback);
    await vi.waitFor(() => expect(client.acquireTokenByCode).toHaveBeenCalledOnce());
    controller.cancel();
    await controller.start();
    gate.resolve();
    expect((await first).status).toBe(400);
    expect(controller.status().phase).toBe('pending');
    await expect(controller.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
  });

  it.each([{ wrongTenant: true }, { wrongNonce: true }])('rejects wrong tenant or nonce: %j', async options => {
    const { controller } = fixture(options);
    const { callback } = await callbackUrl(controller);
    expect((await fetch(callback)).status).toBe(400);
    expect(controller.status()).toMatchObject({ phase: 'error', error: { code: 'auth_identity_failed' } });
  });

  it('does not redirect authorization to an unexpected host', async () => {
    const { controller } = fixture({ badHost: true });
    await expect(controller.start()).rejects.toMatchObject({ code: 'auth_failed' });
  });

  it('reports callback port collision without stopping another process', async () => {
    const occupied = createServer();
    await new Promise<void>(resolve => occupied.listen(0, '127.0.0.1', resolve));
    try {
      const address = occupied.address();
      if (!address || typeof address === 'string') throw new Error('Missing occupied address');
      const { controller } = fixture({ port: address.port });
      await expect(controller.start()).rejects.toMatchObject({ code: 'auth_port_busy' });
      expect(occupied.listening).toBe(true);
    } finally {
      await new Promise<void>(resolve => occupied.close(() => resolve()));
    }
  });

  it('requires sign-in after refresh failure and never exposes its diagnostics', async () => {
    const { controller, client } = fixture();
    const { callback } = await callbackUrl(controller);
    await fetch(callback);
    const revision = controller.revision;
    vi.mocked(client.acquireTokenSilent).mockRejectedValueOnce(new Error('fixture-secret-token'));
    await expect(controller.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
    expect(controller.revision).toBeGreaterThan(revision);
    expect(controller.status()).toEqual({ phase: 'signed_out' });
    expect(JSON.stringify(controller.status())).not.toContain('fixture-secret-token');
  });

  it('does not start silent token acquisition for an already-aborted turn', async () => {
    const { controller, client } = fixture();
    const { callback } = await callbackUrl(controller);
    await fetch(callback);
    const abort = new AbortController();
    abort.abort();
    await expect(controller.getAccessToken(abort.signal)).rejects.toBeDefined();
    expect(client.acquireTokenSilent).not.toHaveBeenCalled();
    expect(controller.status().phase).toBe('signed_in');
  });

  it('isolates a refresh failure and reauthentication from another signed-in account', async () => {
    const first = fixture({ user: 'tab-one' });
    const second = fixture({ callbacks: first.callbacks, user: 'tab-two' });
    await fetch((await callbackUrl(first.controller)).callback);
    await fetch((await callbackUrl(second.controller)).callback);
    const peerRevision = second.controller.revision;
    vi.mocked(first.client.acquireTokenSilent).mockRejectedValueOnce(new Error('fixture-secret-token'));
    await expect(first.controller.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
    expect(first.controller.status().phase).toBe('signed_out');
    expect(second.controller.revision).toBe(peerRevision);
    expect(await second.controller.getAccessToken(new AbortController().signal)).toBe('tab-two-access-token');
    await fetch((await callbackUrl(first.controller)).callback);
    expect(second.controller.status().phase).toBe('signed_in');
    expect(second.controller.revision).toBe(peerRevision);
    expect(first.clients[0]).not.toBe(first.clients[1]);
  });

  it('cannot restore a released session from an in-flight silent refresh', async () => {
    const { controller, client } = fixture();
    await fetch((await callbackUrl(controller)).callback);
    const result = await client.acquireTokenSilent({ scopes: [WORKIQ_SCOPE, 'offline_access'], account });
    const delayed = deferred<AuthenticationResult>();
    vi.mocked(client.acquireTokenSilent).mockReturnValueOnce(delayed.promise);
    const refresh = controller.getAccessToken(new AbortController().signal);
    controller.close();
    await expect(refresh).rejects.toMatchObject({ code: 'auth_required' });
    delayed.resolve(result);
    await Promise.resolve();
    expect(controller.status().phase).toBe('signed_out');
    await expect(controller.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
  });

  it('rejects a malformed absolute callback URL without crashing or consuming the pending attempt', async () => {
    const { controller, client } = fixture();
    const { callback } = await callbackUrl(controller);
    const status = await new Promise<number | undefined>((resolve, reject) => {
      const request = httpRequest(callback, { path: 'http://[' }, response => {
        response.resume();
        resolve(response.statusCode);
      });
      request.on('error', reject);
      request.end();
    });
    expect(status).toBe(400);
    expect(client.acquireTokenByCode).not.toHaveBeenCalled();
    expect(controller.status().phase).toBe('pending');
  });
});
