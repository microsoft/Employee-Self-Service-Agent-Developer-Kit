import { afterEach, describe, expect, it, vi } from 'vitest';
import { OAuthCallbackServer } from '../server/oauth-callback';
import { WORKIQ_SCOPE, WorkiqOAuth, type AuthClientFactory } from '../server/workiq-auth';
import { createOfflineMsalClient, offlineConfiguration } from './msal-fixture';

const callbacks = new Set<OAuthCallbackServer>();
const sessions = new Set<WorkiqOAuth>();
afterEach(() => {
  for (const session of sessions) session.close();
  for (const callback of callbacks) callback.close();
  sessions.clear();
  callbacks.clear();
});

function fixture(factory: AuthClientFactory = createOfflineMsalClient) {
  const callback = new OAuthCallbackServer(0);
  callbacks.add(callback);
  const session = new WorkiqOAuth('http://127.0.0.1:4317', callback, {
    configuration: offlineConfiguration,
    createClient: factory
  });
  sessions.add(session);
  return { session };
}

async function complete(session: WorkiqOAuth, code = 'fixture-alpha') {
  const status = await session.start();
  if (!status.authorizationUrl) throw new Error('Missing offline authorization URL');
  const authorization = new URL(status.authorizationUrl);
  const callback = new URL(authorization.searchParams.get('redirect_uri')!);
  callback.searchParams.set('state', authorization.searchParams.get('state')!);
  callback.searchParams.set('code', code);
  return fetch(callback);
}

describe('WorkIQ authentication over a real localhost callback', () => {
  it('completes and refreshes from backend memory when the original nonce is forwarded', async () => {
    const { session } = fixture();
    const response = await complete(session);
    expect(response.status).toBe(200);
    const html = await response.text();
    expect(html).toContain('original WorkIQ chat tab');
    expect(html).not.toContain('<a ');
    expect(html).not.toContain('offline-test-token');
    expect(session.status()).toEqual({ phase: 'signed_in' });
    expect(await session.getAccessToken(new AbortController().signal)).toBe('offline-test-token:alpha');
  });

  it.each(['WorkIQAgent.Ask', WORKIQ_SCOPE.toUpperCase()])('accepts the returned WorkIQ permission as %s', async scope => {
    const { session } = fixture(configuration => {
      const client = createOfflineMsalClient(configuration);
      return {
        ...client,
        acquireTokenByCode: async request => ({ ...await client.acquireTokenByCode(request), scopes: [scope] }),
        acquireTokenSilent: async request => ({ ...await client.acquireTokenSilent(request), scopes: [scope] })
      };
    });
    expect((await complete(session)).status).toBe(200);
    expect(await session.getAccessToken(new AbortController().signal)).toBe('offline-test-token:alpha');
  });

  it('refuses a sign-in result without the WorkIQ permission', async () => {
    const { session } = fixture(configuration => {
      const client = createOfflineMsalClient(configuration);
      return {
        ...client,
        acquireTokenByCode: async request => ({
          ...await client.acquireTokenByCode(request), scopes: ['openid', 'offline_access']
        })
      };
    });
    expect((await complete(session)).status).toBe(400);
    expect(session.status()).toMatchObject({ phase: 'error', error: { code: 'auth_scope_missing' } });
    await expect(session.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
  });

  it.each([
    ['account', 'auth_required'],
    ['tenant', 'auth_identity_failed'],
    ['scopes', 'auth_scope_missing']
  ])('revokes credentials when silent refresh returns conflicting %s', async (conflict, code) => {
    const { session } = fixture(configuration => {
      const client = createOfflineMsalClient(configuration);
      return {
        ...client,
        async acquireTokenSilent(request) {
          const result = await client.acquireTokenSilent(request);
          if (!result.account) throw new Error('Missing fixture account');
          if (conflict === 'account') return { ...result, account: { ...result.account, homeAccountId: 'another-account' } };
          if (conflict === 'tenant') return { ...result, tenantId: '22222222-2222-4222-8222-222222222222' };
          return { ...result, scopes: ['api://another.example/WorkIQAgent.Ask'] };
        }
      };
    });
    expect((await complete(session)).status).toBe(200);
    const revision = session.revision;
    await expect(session.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code });
    expect(session.revision).toBeGreaterThan(revision);
    expect(session.status()).toEqual({ phase: 'signed_out' });
    await expect(session.getAccessToken(new AbortController().signal)).rejects.toMatchObject({ code: 'auth_required' });
  });

  it('reports the exchange stage and safe Entra identifier, never the raw MSAL diagnostic', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const { session } = fixture();
      const response = await complete(session, 'fixture-exchange-error');
      expect(response.status).toBe(400);
      const html = await response.text();
      expect(session.status()).toMatchObject({
        phase: 'error',
        error: { code: 'auth_exchange_failed', message: expect.stringContaining('AADSTS7000218') }
      });
      const visible = JSON.stringify({ html, status: session.status(), logs: logged.mock.calls });
      expect(visible).not.toMatch(/fixture-private-diagnostic|offline-test-token|offline-test-refresh-token/);
      expect(logged).toHaveBeenCalledWith('[auth] auth_exchange_failed; AADSTS7000218');
    } finally {
      logged.mockRestore();
    }
  });
});
