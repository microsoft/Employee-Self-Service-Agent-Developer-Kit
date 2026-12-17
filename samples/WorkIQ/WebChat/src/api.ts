import type { z } from 'zod';
import {
  authStatusSchema, connectedSchema, conversationSchema, errorResponseSchema, sessionSchema,
  turnEventSchema, type ActivityRequest, type BrowserSession, type Failure, type TurnEvent
} from '../shared/contracts';
import { BridgeError } from '../shared/errors';

// Text can expand sixfold when JSON-escaped; cards add at most 500,000 serialized characters.
const MAX_EVENT_LENGTH = 13_000_000;

export class ApiError extends Error {
  constructor(readonly failure: Failure) {
    super(failure.message);
    this.name = 'ApiError';
  }
}

export function failureOf(error: unknown, needsNewChat = false): Failure {
  const failure = error instanceof ApiError ? error.failure :
    error instanceof BridgeError ? error.failure : new BridgeError('network_error').failure;
  return { ...failure, needsNewChat: failure.needsNewChat || needsNewChat };
}

async function jsonBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new ApiError(new BridgeError('malformed_response').failure);
  }
}

async function assertSuccess(response: Response): Promise<void> {
  if (response.ok) return;
  const result = errorResponseSchema.safeParse(await jsonBody(response));
  throw new ApiError(result.success ? result.data.error : new BridgeError('malformed_response').failure);
}

export async function* readTurnEvents(response: Response): AsyncGenerator<TurnEvent> {
  await assertSuccess(response);
  if (!response.body || response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase() !== 'application/x-ndjson') {
    try { await response.body?.cancel(); } catch { console.warn('[local-stream] Invalid-response cleanup was interrupted.'); }
    throw new ApiError(new BridgeError('malformed_response').failure);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let buffer = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      try {
        buffer += decoder.decode(value, { stream: !done });
      } catch {
        throw new ApiError(new BridgeError('malformed_response').failure);
      }
      let newline: number;
      while ((newline = buffer.indexOf('\n')) !== -1) {
        const line = buffer.slice(0, newline);
        buffer = buffer.slice(newline + 1);
        if (line.length > MAX_EVENT_LENGTH) throw new ApiError(new BridgeError('malformed_response').failure);
        if (!line.trim()) continue;
        let event: unknown;
        try {
          event = JSON.parse(line);
        } catch {
          throw new ApiError(new BridgeError('malformed_response').failure);
        }
        const parsed = turnEventSchema.safeParse(event);
        if (!parsed.success) throw new ApiError(new BridgeError('malformed_response').failure);
        yield parsed.data;
      }
      if (buffer.length > MAX_EVENT_LENGTH) throw new ApiError(new BridgeError('malformed_response').failure);
      if (done) break;
    }
    if (buffer.trim()) throw new ApiError(new BridgeError('malformed_response').failure);
  } finally {
    try { await reader.cancel(); } catch { console.warn('[local-stream] Response cleanup was interrupted.'); }
    reader.releaseLock();
  }
}

export interface ChatApi {
  sendActivity(chatId: string, request: ActivityRequest, signal: AbortSignal): AsyncIterable<TurnEvent>;
}

export class LocalApi implements ChatApi {
  private readonly fetcher: typeof fetch;
  private releasing?: Promise<void>;

  constructor(readonly session: BrowserSession, fetcher: typeof fetch = fetch) {
    this.fetcher = (...args) => fetcher(...args);
  }

  static async open(fetcher: typeof fetch = fetch): Promise<LocalApi> {
    const response = await fetcher('/api/session', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat' },
      body: '{}',
      credentials: 'omit',
      cache: 'no-store'
    });
    await assertSuccess(response);
    const parsed = sessionSchema.safeParse(await jsonBody(response));
    if (!parsed.success) throw new ApiError(new BridgeError('malformed_response').failure);
    return new LocalApi(parsed.data, fetcher);
  }

  private headers(): Record<string, string> {
    return {
      'Content-Type': 'application/json',
      'X-Requested-With': 'workiq-web-chat',
      'X-Local-Client': this.session.clientToken
    };
  }

  private async json<T>(path: string, schema: z.ZodType<T>, body?: unknown): Promise<T> {
    const response = await this.fetcher(path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: this.headers(),
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      credentials: 'omit',
      cache: 'no-store'
    });
    await assertSuccess(response);
    const parsed = schema.safeParse(await jsonBody(response));
    if (!parsed.success) throw new ApiError(new BridgeError('malformed_response').failure);
    return parsed.data;
  }

  connect() {
    return this.json('/api/connect', connectedSchema, {});
  }

  startAuth() {
    return this.json('/api/auth/start', authStatusSchema, {});
  }

  authStatus() {
    return this.json('/api/auth/status', authStatusSchema);
  }

  async cancelAuth(): Promise<void> {
    const response = await this.fetcher('/api/auth/cancel', {
      method: 'POST', headers: this.headers(), body: '{}', credentials: 'omit', cache: 'no-store'
    });
    await assertSuccess(response);
  }

  newChat(agentId: string, generation: number) {
    return this.json('/api/conversations', conversationSchema, { agentId, generation });
  }

  async *sendActivity(chatId: string, request: ActivityRequest, signal: AbortSignal): AsyncGenerator<TurnEvent> {
    const response = await this.fetcher(`/api/conversations/${encodeURIComponent(chatId)}/activities`, {
      method: 'POST',
      headers: this.headers(),
      body: JSON.stringify(request),
      credentials: 'omit',
      cache: 'no-store',
      signal
    });
    yield* readTurnEvents(response);
  }

  release(): Promise<void> {
    return this.releasing ??= this.fetcher('/api/session', {
      method: 'DELETE', headers: this.headers(), body: '{}', credentials: 'omit', keepalive: true
    }).then(assertSuccess).catch(error => {
      if (!(error instanceof ApiError) || error.failure.code !== 'session_expired') throw error;
    });
  }
}
