import { createServer, request as httpRequest, type Server } from 'node:http';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createApp } from '../server/app';
import type { Conversations } from '../server/conversations';
import { conversationSchema, errorResponseSchema, sessionSchema, turnEventSchema, type TurnEvent } from '../shared/contracts';
import { BridgeError } from '../shared/errors';
import { readTurnEvents } from '../src/api';
import { alpha, beta, deferred, denialDiagnostic, FakeAuth, FakeWorkiq, outgoing, validationDiagnostic } from './fixtures';

let server: Server;
let origin: string;
let workiq: FakeWorkiq;
let conversations: Conversations;
let auth: FakeAuth;
let services: { workiq: FakeWorkiq; auth: FakeAuth }[];

beforeEach(async () => {
  server = createServer();
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('No test listener');
  origin = `http://127.0.0.1:${address.port}`;
  workiq = new FakeWorkiq();
  auth = new FakeAuth();
  services = [];
  const created = createApp(() => {
    const next = services.length ? { workiq: new FakeWorkiq(), auth: new FakeAuth() } : { workiq, auth };
    services.push(next);
    return next;
  }, origin, true);
  created.app.get('/', (_req, res) => res.send('Public app shell'));
  conversations = created.conversations;
  server.on('request', created.app);
});
afterEach(async () => {
  await conversations.close();
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
});

function post(path: string, body: unknown, token?: string) {
  return fetch(`${origin}${path}`, {
    method: 'POST',
    headers: {
      Origin: origin, 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat',
      ...(token ? { 'X-Local-Client': token } : {})
    },
    body: JSON.stringify(body)
  });
}
async function session() {
  return sessionSchema.parse(await (await post('/api/session', {})).json());
}

describe('loopback HTTP boundaries', () => {
  it('serves a health check without secrets and creates distinct in-memory browser identities', async () => {
    const response = await fetch(`${origin}/api/health`);
    expect(await response.json()).toEqual({ ok: true, mode: 'local-single-user' });
    expect(response.headers.get('Access-Control-Allow-Origin')).toBeNull();
    expect(response.headers.get('Content-Security-Policy')).toContain("frame-ancestors 'none'");
    expect(response.headers.get('Content-Security-Policy')).toContain("img-src 'self' data: blob:");
    expect(response.headers.get('Cache-Control')).toBe('no-store');
    const first = await session();
    const second = await session();
    expect(first.clientToken).not.toBe(second.clientToken);
    expect(first.userId).not.toBe(second.userId);
  });

  it('rejects a forged Host header sent by a raw HTTP client', async () => {
    const status = await new Promise<number | undefined>((resolve, reject) => {
      const request = httpRequest(`${origin}/api/health`, { headers: { Host: 'attacker.example' } }, response => {
        response.resume();
        resolve(response.statusCode);
      });
      request.on('error', reject);
      request.end();
    });
    expect(status).toBe(403);
  });

  it('allows external navigation to the public shell, but not to API data', async () => {
    const navigate = (path: string) => new Promise<number | undefined>((resolve, reject) => {
      const request = httpRequest(`${origin}${path}`, {
        headers: { 'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document' }
      }, response => { response.resume(); resolve(response.statusCode); });
      request.on('error', reject);
      request.end();
    });
    expect(await navigate('/')).toBe(200);
    expect(await navigate('/api/health')).toBe(403);
  });

  it.each([
    ['Origin', 'https://attacker.example'],
    ['Origin', 'null'],
    ['Sec-Fetch-Site', 'cross-site'],
    ['Sec-Fetch-Site', 'same-site']
  ])('rejects hostile request boundary %s=%s', async (header, value) => {
    const response = await fetch(`${origin}/api/health`, { headers: { [header]: value } });
    expect(response.status).toBe(403);
    expect(workiq.listAgents).not.toHaveBeenCalled();
  });

  it('requires same-origin JSON and a custom header for mutations; it does not enable CORS', async () => {
    const deniedHeaders: Record<string, string>[] = [
      { 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat' },
      { Origin: origin, 'Content-Type': 'application/json' },
      { Origin: origin, 'Content-Type': 'text/plain', 'X-Requested-With': 'workiq-web-chat' }
    ];
    for (const headers of deniedHeaders) {
      expect((await fetch(`${origin}/api/session`, { method: 'POST', headers, body: '{}' })).status).toBe(403);
    }
    const preflight = await fetch(`${origin}/api/session`, { method: 'OPTIONS', headers: { Origin: 'https://attacker.example' } });
    expect(preflight.status).toBe(403);
    expect(preflight.headers.get('Access-Control-Allow-Origin')).toBeNull();
  });

  it('requires a per-tab capability before WorkIQ can be invoked', async () => {
    expect((await post('/api/connect', {})).status).toBe(401);
    expect(workiq.listAgents).not.toHaveBeenCalled();
    const client = await session();
    expect((await post('/api/connect', {}, client.clientToken)).status).toBe(200);
  });

  it('protects authentication controls with the same browser capability and origin boundaries', async () => {
    expect((await post('/api/auth/start', {})).status).toBe(401);
    expect(auth.start).not.toHaveBeenCalled();
    const client = await session();
    auth.start.mockResolvedValueOnce({
      phase: 'pending',
      authorizationUrl: 'https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize?state=fixture'
    });
    const response = await post('/api/auth/start', {}, client.clientToken);
    expect(response.status).toBe(200);
    expect(auth.start).toHaveBeenCalledWith();
    expect(await response.json()).not.toHaveProperty('access_token');
    expect((await post('/api/auth/cancel', {}, client.clientToken)).status).toBe(204);
    expect(auth.cancel).toHaveBeenCalledWith();
  });

  it('invalidates old conversation IDs after a new Microsoft sign-in', async () => {
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    auth.onAuthenticated?.();
    expect((await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken)).status).toBe(404);
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });

  it('cancels an owned pending sign-in when its browser session is released', async () => {
    const client = await session();
    auth.status.mockReturnValueOnce({ phase: 'pending' });
    const response = await fetch(`${origin}/api/session`, {
      method: 'DELETE',
      headers: {
        Origin: origin, 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat',
        'X-Local-Client': client.clientToken
      },
      body: '{}'
    });
    expect(response.status).toBe(204);
    expect(auth.close).toHaveBeenCalledOnce();
    expect(workiq.close).toHaveBeenCalledOnce();
    expect(auth.onAuthenticated).toBeUndefined();
  });

  it('rejects guessed agents, invalid JSON, oversized bodies, uploads, and non-message activities', async () => {
    const client = await session();
    expect((await post('/api/conversations', { agentId: 'guessed', generation: 1 }, client.clientToken)).status).toBe(400);
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    for (const activity of [
      { type: 'event', text: 'Hi' },
      { ...outgoing(), attachments: [{ contentType: 'image/png', contentUrl: 'https://example.com/image' }] },
      { ...outgoing(), agentId: 'injected-agent' },
      outgoing('too-long', 'x'.repeat(16_001))
    ]) {
      expect((await post(`/api/conversations/${chat.id}/activities`, { activity }, client.clientToken)).status).toBe(400);
    }
    const invalid = await fetch(`${origin}/api/conversations`, {
      method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat', 'X-Local-Client': client.clientToken },
      body: '{'
    });
    expect(invalid.status).toBe(400);
    expect((await post('/api/conversations', { text: 'x'.repeat(100_000) }, client.clientToken)).status).toBe(400);
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });

  it('returns the accessible catalog unchanged and accepts only an exact selected ID', async () => {
    const client = await session();
    const response = await post('/api/connect', {}, client.clientToken);
    expect((await response.json()).agents).toEqual([alpha, beta]);
    const selected = await post('/api/conversations', { agentId: beta.agentId, generation: 1 }, client.clientToken);
    expect(conversationSchema.parse(await selected.json()).agent).toEqual(beta);
    expect((await post('/api/conversations', {
      agentId: 'unlisted', agent: beta, generation: 2
    }, client.clientToken)).status).toBe(400);
    vi.spyOn(workiq, 'agent').mockReturnValue(beta);
    const denied = await post('/api/conversations', { agentId: alpha.agentId, generation: 2 }, client.clientToken);
    expect(denied.status).toBe(502);
    expect((await denied.json()).error.code).toBe('conversation_mismatch');
    expect(workiq.createConversation).not.toHaveBeenCalled();
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });

  it('acknowledges correlated activity before delivering the complete answer', async () => {
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
    expect(response.headers.get('Content-Type')).toContain('application/x-ndjson');
    const events = (await response.text()).trim().split('\n').map(line => turnEventSchema.parse(JSON.parse(line)));
    expect(events.map(event => event.kind)).toEqual(['accepted', 'reply']);
    expect(events[0]).toMatchObject({ activity: { channelData: { clientActivityID: 'client-1' } } });
    expect(events[1]).toMatchObject({
      activity: { from: { id: alpha.agentId, name: 'WorkIQ response' }, textFormat: 'markdown' }
    });
    expect(workiq.createConversation.mock.calls[0]?.[0]).toBe(alpha.agentId);
    expect(workiq.chatOverStream.mock.calls[0]?.[0]).toHaveProperty('conversationId', 'remote-conversation-1');
    expect(events[1]).toMatchObject({ activity: { channelData: { nativeConversationId: 'remote-conversation-1' } } });
  });

  it('delivers acceptance and progress over actual HTTP while the final answer is still withheld', async () => {
    const gate = deferred<void>();
    workiq.chatOverStream.mockImplementationOnce(async (input, _signal, onAnswer) => {
      const answer = { answer: 'Partial response', conversationId: input.conversationId! };
      await onAnswer?.(answer);
      await gate.promise;
      return { ...answer, answer: 'Complete response' };
    });
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
    const events = readTurnEvents(response);
    try {
      expect(await events.next()).toMatchObject({ value: { kind: 'accepted' } });
      const progress = await events.next();
      expect(progress).toMatchObject({ value: { kind: 'progress', activity: { text: 'Partial response' } } });
      gate.resolve();
      const final = await events.next();
      expect(final).toMatchObject({ value: { kind: 'reply', activity: { text: 'Complete response' } } });
      if (progress.value?.kind !== 'progress' || final.value?.kind !== 'reply') throw new Error('Missing streamed activities');
      expect(final.value.activity.id).toBe(progress.value.activity.id);
      expect(await events.next()).toMatchObject({ done: true });
    } finally {
      gate.resolve();
      await events.return(undefined);
    }
  });

  it.each(['disconnect', 'session release'])('cancels pending upstream work on %s after progress', async reason => {
    const aborted = vi.fn();
    workiq.chatOverStream.mockImplementationOnce(async (input, signal, onAnswer) => {
      await onAnswer?.({ answer: 'Partial response', conversationId: input.conversationId! });
      await new Promise<void>((_resolve, reject) => {
        const cancel = () => { aborted(); reject(new BridgeError('chat_replaced')); };
        signal.addEventListener('abort', cancel, { once: true });
        if (signal.aborted) cancel();
      });
      throw new Error('A cancelled request must not finish');
    });
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
    const events = readTurnEvents(response);
    expect(await events.next()).toMatchObject({ value: { kind: 'accepted' } });
    expect(await events.next()).toMatchObject({ value: { kind: 'progress' } });
    if (reason === 'session release') {
      const released = await fetch(`${origin}/api/session`, {
        method: 'DELETE', body: '{}', headers: {
          Origin: origin, 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat',
          'X-Local-Client': client.clientToken
        }
      });
      expect(released.status).toBe(204);
      expect(auth.close).toHaveBeenCalledOnce();
      expect(workiq.close).toHaveBeenCalledOnce();
    } else {
      await events.return(undefined);
    }
    await vi.waitFor(() => expect(aborted).toHaveBeenCalledOnce());
    await events.return(undefined);
  });

  it('does not submit the user question when native conversation creation is unavailable', async () => {
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    workiq.createConversation.mockRejectedValueOnce(new BridgeError('conversation_endpoint_unavailable'));
    const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
    const events = (await response.text()).trim().split('\n').map(line => turnEventSchema.parse(JSON.parse(line)));
    expect(events.map(event => event.kind)).toEqual(['accepted', 'error']);
    expect(events[1]).toMatchObject({ error: { code: 'conversation_endpoint_unavailable', needsNewChat: true } });
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });

  it('returns discovery diagnostics through the validated HTTP error contract', async () => {
    const client = await session();
    const diagnostic = { ...denialDiagnostic, operation: 'agent_discovery' as const };
    workiq.listAgents.mockRejectedValueOnce(new BridgeError('access_denied', false, diagnostic));
    const response = await post('/api/connect', {}, client.clientToken);
    expect(response.status).toBe(403);
    expect(errorResponseSchema.parse(await response.json())).toMatchObject({
      error: { code: 'access_denied', needsNewChat: false, diagnostic }
    });
    expect(workiq.listAgents).toHaveBeenCalledOnce();
  });

  it.each(['conversation_creation', 'chat_stream'] as const)(
    'preserves %s diagnostics through conversation wrapping and the browser NDJSON reader', async operation => {
      const client = await session();
      const chat = conversationSchema.parse(await (await post('/api/conversations',
        { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
      const diagnostic = { ...denialDiagnostic, operation };
      const failure = new BridgeError('access_denied', false, diagnostic);
      if (operation === 'conversation_creation') workiq.createConversation.mockRejectedValueOnce(failure);
      else workiq.chatOverStream.mockRejectedValueOnce(failure);
      const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
      const events: TurnEvent[] = [];
      for await (const event of readTurnEvents(response)) events.push(event);
      expect(events.map(event => event.kind)).toEqual(['accepted', 'error']);
      expect(events[1]).toMatchObject({ error: { code: 'access_denied', needsNewChat: true, diagnostic } });
      expect(workiq.createConversation).toHaveBeenCalledOnce();
      expect(workiq.chatOverStream).toHaveBeenCalledTimes(operation === 'conversation_creation' ? 0 : 1);
    }
  );

  it('preserves parsing checks and actual upstream HTTP success across the local error stream', async () => {
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations',
      { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    workiq.chatOverStream.mockRejectedValueOnce(new BridgeError('malformed_response', false, validationDiagnostic));
    const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
    const events: TurnEvent[] = [];
    for await (const event of readTurnEvents(response)) events.push(event);
    expect(events.map(event => event.kind)).toEqual(['accepted', 'error']);
    expect(events[1]).toMatchObject({
      error: { code: 'malformed_response', needsNewChat: true, diagnostic: validationDiagnostic }
    });
    expect(workiq.chatOverStream).toHaveBeenCalledOnce();
  });

  it('cannot address another tab conversation even with a valid independent browser token', async () => {
    const first = await session();
    const second = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, first.clientToken)).json());
    expect((await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, second.clientToken)).status).toBe(404);
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });

  it('returns a real error event rather than an assistant answer after WorkIQ fails', async () => {
    const client = await session();
    const chat = conversationSchema.parse(await (await post('/api/conversations', { agentId: alpha.agentId, generation: 1 }, client.clientToken)).json());
    workiq.chatOverStream.mockRejectedValueOnce(new BridgeError('auth_required'));
    const response = await post(`/api/conversations/${chat.id}/activities`, { activity: outgoing() }, client.clientToken);
    const events = (await response.text()).trim().split('\n').map(line => turnEventSchema.parse(JSON.parse(line)));
    expect(events.map(event => event.kind)).toEqual(['accepted', 'error']);
    expect(events[1]).toMatchObject({ error: { code: 'auth_required', needsNewChat: true } });
  });

  it('routes authentication status, start and cancel only to the capability-owning tab', async () => {
    const first = await session();
    const second = await session();
    auth.start.mockResolvedValue({ phase: 'pending', authorizationUrl: 'https://login.microsoftonline.com/?state=one' });
    services[1]!.auth.start.mockResolvedValue({ phase: 'pending', authorizationUrl: 'https://login.microsoftonline.com/?state=two' });
    const [one, two] = await Promise.all([
      post('/api/auth/start', {}, first.clientToken), post('/api/auth/start', {}, second.clientToken)
    ]);
    expect(await one.json()).toMatchObject({ authorizationUrl: 'https://login.microsoftonline.com/?state=one' });
    expect(await two.json()).toMatchObject({ authorizationUrl: 'https://login.microsoftonline.com/?state=two' });
    auth.status.mockReturnValue({ phase: 'signed_in' });
    services[1]!.auth.status.mockReturnValue({ phase: 'pending' });
    const status = (token: string) => fetch(`${origin}/api/auth/status`, { headers: { 'X-Local-Client': token } });
    expect(await (await status(first.clientToken)).json()).toEqual({ phase: 'signed_in' });
    expect(await (await status(second.clientToken)).json()).toEqual({ phase: 'pending' });
    expect((await post('/api/auth/cancel', {}, second.clientToken)).status).toBe(204);
    expect(auth.cancel).not.toHaveBeenCalled();
    expect(services[1]!.auth.cancel).toHaveBeenCalledOnce();
  });

  it('uses per-account catalogs and does not erase another tab chat on refresh or sign-in', async () => {
    const first = await session();
    const second = await session();
    workiq.listAgents.mockResolvedValue([alpha]);
    services[1]!.workiq.listAgents.mockResolvedValue([beta]);
    expect(await (await post('/api/connect', {}, first.clientToken)).json()).toMatchObject({ agents: [alpha] });
    expect(await (await post('/api/connect', {}, second.clientToken)).json()).toMatchObject({ agents: [beta] });
    const firstChat = conversationSchema.parse(await (await post('/api/conversations',
      { agentId: alpha.agentId, generation: 1 }, first.clientToken)).json());
    const secondChat = conversationSchema.parse(await (await post('/api/conversations',
      { agentId: beta.agentId, generation: 1 }, second.clientToken)).json());
    workiq.listAgents.mockResolvedValueOnce([]);
    expect((await post('/api/connect', {}, first.clientToken)).status).toBe(200);
    auth.onAuthenticated?.();
    expect((await post(`/api/conversations/${firstChat.id}/activities`, { activity: outgoing() }, first.clientToken)).status).toBe(404);
    const response = await post(`/api/conversations/${secondChat.id}/activities`, { activity: outgoing() }, second.clientToken);
    const events = (await response.text()).trim().split('\n').map(line => turnEventSchema.parse(JSON.parse(line)));
    expect(events.map(event => event.kind)).toEqual(['accepted', 'reply']);
    expect(services[1]!.workiq.chatOverStream).toHaveBeenCalledOnce();
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });
});
