import {
  PublicClientApplication, type Configuration, type INetworkModule, type NetworkRequestOptions,
  type NetworkResponse
} from '@azure/msal-node';
import { WORKIQ_SCOPE, type AuthClient } from '../server/workiq-auth';

export const offlineConfiguration = {
  clientId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  tenantId: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
};

// Real MSAL protocol/cache handling, with all identity-provider I/O replaced by synthetic test data.
export function createOfflineMsalClient(configuration: Configuration): AuthClient {
  const authority = `https://login.microsoftonline.com/${offlineConfiguration.tenantId}`;
  const tokenEndpoint = `${authority}/oauth2/v2.0/token`;
  let nonce = '';
  const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
  const network: INetworkModule = {
    async sendGetRequestAsync(): Promise<never> {
      throw new Error('An offline MSAL fixture must not perform discovery requests.');
    },
    async sendPostRequestAsync<T>(url: string, request?: NetworkRequestOptions): Promise<NetworkResponse<T>> {
      const endpoint = new URL(url);
      endpoint.search = '';
      if (endpoint.href !== tokenEndpoint) throw new Error('Unexpected offline MSAL endpoint.');
      const form = new URLSearchParams(request?.body);
      const code = form.get('code') ?? '';
      const grant = form.get('grant_type') ?? '';
      const refreshing = grant === 'refresh_token';
      const identity = refreshing
        ? form.get('refresh_token')?.replace(/^offline-test-refresh-token:/, '') ?? ''
        : code.slice('fixture-'.length);
      if ((!refreshing && (grant !== 'authorization_code' || !/^fixture-[a-z-]+$/.test(code))) ||
          (refreshing && !/^offline-test-refresh-token:[a-z-]+$/.test(form.get('refresh_token') ?? ''))) {
        throw new Error('Unexpected offline MSAL token request.');
      }
      const scopes = (form.get('scope') ?? '').split(' ').filter(scope => scope && !['openid', 'profile', 'offline_access'].includes(scope));
      if (scopes.length !== 1 || scopes[0] !== WORKIQ_SCOPE) throw new Error('The offline token request must use only WorkIQAgent.Ask.');
      let status = 200;
      let body: unknown;
      if (code === 'fixture-exchange-error') {
        status = 400;
        body = {
          error: 'invalid_client',
          error_description: 'AADSTS7000218: fixture-private-diagnostic must never be logged or displayed.'
        };
      } else {
        const issued = Math.floor(Date.now() / 1000);
        const claims = {
          aud: offlineConfiguration.clientId, iss: `${authority}/v2.0`,
          tid: offlineConfiguration.tenantId, oid: identity, sub: identity,
          preferred_username: `${identity}@example.test`, iat: issued, nbf: issued,
          exp: issued + 3600, nonce
        };
        body = {
          token_type: 'Bearer', scope: scopes.join(' '), expires_in: 3600, ext_expires_in: 3600,
          access_token: `offline-test-token:${identity}`,
          refresh_token: `offline-test-refresh-token:${identity}`,
          id_token: `${encode({ alg: 'RS256', typ: 'JWT' })}.${encode(claims)}.offline-test-signature`,
          client_info: encode({ uid: identity, utid: offlineConfiguration.tenantId })
        };
      }
      // The generic is defined by MSAL's network interface; no real network response enters this fixture.
      return { status, headers: {}, body: body as T };
    }
  };
  const client = new PublicClientApplication({
    ...configuration,
    auth: {
      ...configuration.auth,
      knownAuthorities: ['login.microsoftonline.com'],
      authorityMetadata: JSON.stringify({
        authorization_endpoint: `${authority}/oauth2/v2.0/authorize`,
        token_endpoint: tokenEndpoint, issuer: `${authority}/v2.0`,
        jwks_uri: `${authority}/discovery/v2.0/keys`,
        end_session_endpoint: `${authority}/oauth2/v2.0/logout`
      })
    },
    system: { ...configuration.system, networkClient: network }
  });
  return {
    getAuthCodeUrl(request) {
      nonce = request.nonce ?? '';
      return client.getAuthCodeUrl(request);
    },
    acquireTokenByCode: request => client.acquireTokenByCode(request),
    acquireTokenSilent: request => client.acquireTokenSilent(request)
  };
}
