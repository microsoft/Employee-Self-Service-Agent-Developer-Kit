import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import path from 'node:path';
import express from 'express';
import { z } from 'zod';
import { createApp } from '../../server/app';
import { WorkiqBridge, WORKIQ_AGENTS_URL, WORKIQ_CONVERSATIONS_URL } from '../../server/workiq';
import { WorkiqOAuth } from '../../server/workiq-auth';
import { OAuthCallbackServer } from '../../server/oauth-callback';
import { createOfflineMsalClient, offlineConfiguration } from '../msal-fixture';
import { agents, alpha, beta } from '../agent-fixtures';

// Test-only upstream fixtures; production never imports this server.
const catalogForAccount = (account: string) => account === 'alpha' ? [alpha]
  : account === 'beta' ? [beta] : account === 'empty' ? [] : agents;
type ResponseMessage = {
  '@odata.type': string; id: string; text?: string | null; adaptiveCards?: unknown; references?: unknown
};
const responseUpdateSchema = z.object({
  cards: z.unknown().optional(), text: z.string().max(2_000_000).nullable().optional()
});
type FixtureConversation = {
  account: string;
  agentId: string; turns: number; messages: ResponseMessage[]; active: boolean; cancelled: boolean;
  control?: (action: 'update' | 'finish' | 'result-error' | 'cards',
    update?: z.infer<typeof responseUpdateSchema>) => void | Promise<void>;
};
const chats = new Map<string, FixtureConversation>();
const fixtureFetch: typeof fetch = async (input, init) => {
  const token = new Headers(init?.headers).get('Authorization') ?? '';
  const prefix = 'Bearer offline-test-token:';
  if (!token.startsWith(prefix)) return new Response(null, { status: 401 });
  const account = token.slice(prefix.length);
  if (input === WORKIQ_AGENTS_URL && init?.method === 'GET') {
    return Response.json(catalogForAccount(account));
  }
  if (input === WORKIQ_CONVERSATIONS_URL && init?.method === 'POST') {
    const { agentId } = z.strictObject({ agentId: z.string() }).parse(JSON.parse(String(init.body)));
    if (!catalogForAccount(account).some(agent => agent.agentId === agentId)) throw new Error('Unknown fixture agent');
    const id = randomUUID();
    chats.set(id, { account, agentId, turns: 0, messages: [], active: false, cancelled: false });
    return Response.json({ id, agentId });
  }
  if (typeof input !== 'string' || !input.startsWith(`${WORKIQ_CONVERSATIONS_URL}/`) ||
      !input.endsWith('/chatOverStream') || init?.method !== 'POST') throw new Error('Unexpected fixture REST request');
  const question = z.strictObject({
    message: z.strictObject({ text: z.string() }),
    locationHint: z.strictObject({ timeZone: z.string() }),
    responseOptions: z.strictObject({
      isAdaptiveCardEnabled: z.literal(true), isAnnotationsEnabled: z.literal(true), isDeltaStreamingEnabled: z.literal(false)
    })
  }).parse(JSON.parse(String(init.body))).message.text;
  const id = decodeURIComponent(input.slice(WORKIQ_CONVERSATIONS_URL.length + 1, -'/chatOverStream'.length));
  const chat = chats.get(id);
  if (!chat || chat.active) throw new Error('Invalid fixture conversation');
  if (chat.account !== account) return new Response(null, { status: 403 });
  chat.turns++;
  chat.active = true;
  const message: ResponseMessage = {
    '@odata.type': '#microsoft.graph.copilotConversationResponseMessage',
    id: randomUUID(), text: `First **update ${chat.turns}**`,
    references: { '@odata.type': '#microsoft.graph.copilotConversationReferenceMap' }
  };
  const prompt: ResponseMessage = { ...message, id: randomUUID(), text: question };
  const encoder = new TextEncoder();
  const cancel = () => { chat.active = false; chat.cancelled = true; chat.control = undefined; };
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const snapshot = (includeAnswer = true) => {
        controller.enqueue(encoder.encode(`data: ${JSON.stringify({
          id, agentId: null, messages: [...chat.messages, prompt, ...(includeAnswer ? [message] : [])]
        })}\r\n\r\n`));
      };
      snapshot(false);
      snapshot();
      chat.control = (action, cards) => {
        if (!chat.active) throw new Error('Cannot update a completed stream');
        if (action === 'update') {
          message.text = `Second **update ${chat.turns}**`;
          snapshot();
          return;
        }
        if (action === 'cards' && cards) {
          message.adaptiveCards = cards.cards;
          message.text = cards.text;
          snapshot();
          return;
        }
        if (action === 'finish') {
          if (!message.adaptiveCards) message.text = `Complete **answer ${chat.turns}** with a [source](https://example.com/source).`;
          snapshot();
          chat.messages.push({ ...prompt }, { ...message });
          controller.enqueue(encoder.encode('event: done\r\ndata:\r\n\r\n'));
        } else if (action === 'result-error') {
          controller.enqueue(encoder.encode(`data: ${JSON.stringify({
            result: { value: 'InvalidRequest', errorCode: 'Throttled',
              message: 'fixture-private-service-text', error: 'fixture-secret-diagnostic' }
          })}\r\n\r\n`));
        }
        chat.active = false;
        chat.control = undefined;
        controller.close();
      };
    },
    cancel
  });
  return new Response(body, { headers: {
    'Content-Type': 'text/event-stream', 'request-id': '66666666-6666-4666-8666-666666666666'
  } });
};
const port = 4318;
const origin = `http://127.0.0.1:${port}`;
const callbacks = new OAuthCallbackServer(0);
const { app, conversations } = createApp(() => {
  const auth = new WorkiqOAuth(origin, callbacks, {
    configuration: offlineConfiguration, createClient: createOfflineMsalClient
  });
  return { auth, workiq: new WorkiqBridge(auth, fixtureFetch) };
}, origin, true);
app.get('/__test/streams/:id', (req, res) => {
  const chat = chats.get(req.params.id);
  if (!chat) { res.sendStatus(404); return; }
  res.json({ active: chat.active, cancelled: chat.cancelled, agentId: chat.agentId, turns: chat.turns });
});
app.post('/__test/streams/:id/:action', express.json(), async (req, res) => {
  const action = z.enum(['update', 'finish', 'result-error', 'cards']).parse(req.params.action);
  const chat = chats.get(req.params.id);
  if (!chat?.control) { res.sendStatus(409); return; }
  await chat.control(action, action === 'cards' ? responseUpdateSchema.parse(req.body) : undefined);
  res.sendStatus(204);
});
const dist = path.resolve('.browser-dist');
app.use(express.static(dist, { etag: false }));
const server = createServer(app);
server.listen(port, '127.0.0.1');
for (const signal of ['SIGINT', 'SIGTERM'] as const) {
  process.once(signal, () => {
    void conversations.close().catch(() => { console.error('[browser-fixture] Session cleanup failed.'); });
    callbacks.close();
    server.close();
    server.closeAllConnections();
  });
}
