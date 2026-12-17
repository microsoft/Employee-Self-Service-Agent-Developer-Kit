import express, { type ErrorRequestHandler } from 'express';
import { once } from 'node:events';
import { z } from 'zod';
import { activityRequestSchema, newChatSchema, type TurnEvent } from '../shared/contracts';
import { BridgeError, asBridgeError } from '../shared/errors';
import { Conversations, type SessionServices } from './conversations';

export function createApp(createServices: () => SessionServices, origin: string, production: boolean) {
  const app = express();
  const conversations = new Conversations(createServices);
  const trusted = new URL(origin);
  if (trusted.hostname !== '127.0.0.1' || trusted.protocol !== 'http:') {
    throw new Error('The app must use an HTTP IPv4 loopback origin.');
  }
  app.disable('x-powered-by');
  app.set('trust proxy', false);
  app.use((req, res, next) => {
    res.set({
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'X-Frame-Options': 'DENY',
      'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
      'Content-Security-Policy': [
        "default-src 'self'",
        `script-src 'self'${production ? '' : " 'unsafe-inline'"}`,
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self' data:",
        `connect-src 'self'${production ? '' : ` ws://${trusted.host}`}`,
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
        "form-action 'none'"
      ].join('; ')
    });
    const site = req.get('Sec-Fetch-Site');
    const publicNavigation = req.method === 'GET' && req.path === '/' &&
      req.get('Sec-Fetch-Mode') === 'navigate' && req.get('Sec-Fetch-Dest') === 'document';
    if (req.get('Host') !== trusted.host ||
        (req.get('Origin') !== undefined && req.get('Origin') !== origin) ||
        (site !== undefined && site !== 'same-origin' && site !== 'none' && !publicNavigation)) {
      next(new BridgeError('forbidden'));
      return;
    }
    next();
  });

  app.get('/api/health', (_req, res) => res.json({ ok: true, mode: 'local-single-user' }));
  app.use('/api', (req, _res, next) => {
    if (req.method === 'OPTIONS' ||
        (req.method !== 'GET' && (req.get('Origin') !== origin ||
          req.get('X-Requested-With') !== 'workiq-web-chat' || !req.is('application/json')))) {
      next(new BridgeError('forbidden'));
      return;
    }
    next();
  });
  app.use('/api', express.json({ limit: '96kb', strict: true }));

  app.post('/api/session', (req, res) => {
    if (!z.strictObject({}).safeParse(req.body).success) throw new BridgeError('invalid_request');
    res.status(201).json(conversations.createSession());
  });
  app.use('/api', (req, _res, next) => {
    const token = req.get('X-Local-Client') ?? '';
    conversations.authenticate(token);
    next();
  });
  app.delete('/api/session', async (req, res) => {
    await conversations.release(req.get('X-Local-Client') ?? '');
    res.status(204).end();
  });
  app.get('/api/auth/status', (req, res) => res.json(conversations.services(req.get('X-Local-Client') ?? '').auth.status()));
  app.post('/api/auth/start', async (req, res) => {
    res.json(await conversations.services(req.get('X-Local-Client') ?? '').auth.start());
  });
  app.post('/api/auth/cancel', (req, res) => {
    conversations.services(req.get('X-Local-Client') ?? '').auth.cancel();
    res.status(204).end();
  });
  app.post('/api/connect', async (req, res) => {
    const token = req.get('X-Local-Client') ?? '';
    const { workiq } = conversations.services(token);
    const agents = await workiq.listAgents();
    conversations.resetIneligibleChats(token, agents);
    res.json({ connection: workiq.status(), agents });
  });
  app.post('/api/conversations', (req, res) => {
    const parsed = newChatSchema.safeParse(req.body);
    if (!parsed.success) throw new BridgeError('invalid_request');
    res.status(201).json(conversations.newChat(
      req.get('X-Local-Client') ?? '', parsed.data.agentId, parsed.data.generation
    ));
  });
  app.post('/api/conversations/:id/activities', async (req, res) => {
    const parsed = activityRequestSchema.safeParse(req.body);
    if (!parsed.success) throw new BridgeError('unsupported_activity');
    if (!z.string().uuid().safeParse(req.params.id).success) throw new BridgeError('invalid_request');
    let acknowledge!: () => void;
    const acknowledged = new Promise<void>(resolve => { acknowledge = resolve; });
    const turn = conversations.startTurn(req.get('X-Local-Client') ?? '', req.params.id, parsed.data, async activity => {
      await acknowledged;
      await send({ kind: 'progress', activity });
    });
    const completion = turn.completion.then(
      activity => ({ ok: true as const, activity }),
      error => ({ ok: false as const, error: asBridgeError(error, 'workiq_error') })
    );
    res.status(200).type('application/x-ndjson');
    res.flushHeaders();
    const send = async (event: TurnEvent) => {
      if (res.destroyed || turn.signal.aborted) throw new BridgeError('chat_replaced');
      if (!res.write(`${JSON.stringify(event)}\n`)) await once(res, 'drain', { signal: turn.signal });
    };
    const disconnected = () => { if (!res.writableEnded) turn.cancel(); };
    res.on('close', disconnected);
    try {
      await send({ kind: 'accepted', activity: turn.accepted });
      acknowledge();
      const result = await completion;
      if (!result.ok) throw result.error;
      await send({ kind: 'reply', activity: result.activity });
    } catch (error) {
      const failure = asBridgeError(error, 'workiq_error');
      if (failure.code !== 'chat_replaced') console.error(`[turn] ${failure.code}`);
      if (!res.destroyed && !turn.signal.aborted) {
        try { await send({ kind: 'error', error: failure.failure }); }
        catch { console.warn('[turn] Error delivery interrupted; no request was retried.'); }
      }
    } finally {
      acknowledge();
      res.off('close', disconnected);
      res.end();
    }
  });
  app.use('/api', () => { throw new BridgeError('not_found'); });

  const errorHandler: ErrorRequestHandler = (error: unknown, _req, res, _next) => {
    const malformedBody = error instanceof SyntaxError ||
      (typeof error === 'object' && error !== null && 'type' in error && error.type === 'entity.too.large');
    const failure = malformedBody ? new BridgeError('invalid_request') : asBridgeError(error, 'workiq_error');
    console.error(`[api] ${failure.code}`);
    res.status(failure.status).json({ error: failure.failure });
  };
  app.use(errorHandler);
  return { app, conversations };
}
