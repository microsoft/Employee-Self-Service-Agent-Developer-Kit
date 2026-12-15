import { describe, expect, it, vi } from 'vitest';
import { LocalApi, readTurnEvents } from '../src/api';
import { BridgeError } from '../shared/errors';
import { acceptedMessage, agents, ready, replyMessage } from './fixtures';
import { cardFixture } from './card-fixtures';
import { ADAPTIVE_CARD_CONTENT_TYPE } from '../shared/adaptive-cards';

async function collect(response: Response) {
  const events = [];
  for await (const event of readTurnEvents(response)) events.push(event);
  return events;
}

describe('local acknowledgement/progress/reply framing', () => {
  const session = {
    clientToken: 'fixture-new-page-capability-0000000000000000',
    userId: '11111111-1111-4111-8111-111111111111'
  };

  it('opens a fresh session with same-origin JSON and no browser credentials', async () => {
    const fetcher = vi.fn<typeof fetch>(async () => Response.json(session));
    const api = await LocalApi.open(fetcher);
    expect(api.session).toEqual(session);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/session', expect.objectContaining({
      method: 'POST', credentials: 'omit', cache: 'no-store', body: '{}',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'workiq-web-chat' }
    }));
  });

  it('reports an opening failure without silently creating another session', async () => {
    const fetcher = vi.fn<typeof fetch>().mockRejectedValue(new Error('Offline'));
    await expect(LocalApi.open(fetcher)).rejects.toThrow('Offline');
    expect(fetcher).toHaveBeenCalledOnce();
  });

  it.each([204, 401])('releases once during repeated page cleanup, including expired sessions (%s)', async status => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(status === 204
      ? new Response(null, { status })
      : Response.json({ error: new BridgeError('session_expired').failure }, { status }));
    const api = new LocalApi(session, fetcher);
    await Promise.all([api.release(), api.release()]);
    await api.release();
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/api/session', expect.objectContaining({
      method: 'DELETE', body: '{}', credentials: 'omit', keepalive: true,
      headers: expect.objectContaining({ 'X-Local-Client': session.clientToken })
    }));
  });

  it('reports failed cleanup rather than silently retrying', async () => {
    const fetcher = vi.fn<typeof fetch>().mockRejectedValue(new Error('Offline'));
    const api = new LocalApi(session, fetcher);
    await expect(api.release()).rejects.toThrow('Offline');
    await expect(api.release()).rejects.toThrow('Offline');
    expect(fetcher).toHaveBeenCalledOnce();
  });

  it('does not invoke the browser fetch function with LocalApi as its receiver', async () => {
    const fetcher: typeof fetch = async function (this: unknown, input, init) {
      expect(this).toBeUndefined();
      if (init?.method === 'DELETE') return new Response(null, { status: 204 });
      if (input === '/api/session') return Response.json({
        clientToken: 'a-browser-capability-not-a-workiq-credential',
        userId: '11111111-1111-4111-8111-111111111111'
      });
      return Response.json({ connection: ready, agents });
    };
    const api = await LocalApi.open(fetcher);
    expect((await api.connect()).agents).toEqual(agents);
    await api.release();
  });

  it('handles chunk boundaries within JSON and UTF-8 without duplicating replies', async () => {
    const text = [
      JSON.stringify({ kind: 'accepted', activity: acceptedMessage() }),
      JSON.stringify({ kind: 'reply', activity: { ...replyMessage(), text: 'Unicode: \u2728' } }),
      ''
    ].join('\n');
    const bytes = new TextEncoder().encode(text);
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let index = 0; index < bytes.length; index += 7) controller.enqueue(bytes.slice(index, index + 7));
        controller.close();
      }
    });
    const events = await collect(new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } }));
    expect(events).toHaveLength(2);
    expect(events[1]).toMatchObject({ activity: { text: 'Unicode: \u2728' } });
  });

  it.each(['not json\n', '{"kind":"reply"}\n', '{"kind":"reply"', 'x'.repeat(2_100_001)])
  ('rejects malformed, incomplete, or oversized records', async body => {
    await expect(collect(new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } })))
      .rejects.toMatchObject({ failure: { code: 'malformed_response' } });
  });

  it('does not treat an HTML response as chat output', async () => {
    await expect(collect(new Response('<html>wrong endpoint</html>', { headers: { 'Content-Type': 'text/html' } })))
      .rejects.toMatchObject({ failure: { code: 'malformed_response' } });
  });

  it('accepts multiple large progressive records in one byte chunk', async () => {
    const activity = { ...replyMessage(), text: 'x'.repeat(1_100_000) };
    const body = [
      { kind: 'accepted', activity: acceptedMessage() },
      { kind: 'progress', activity },
      { kind: 'reply', activity }
    ].map(event => JSON.stringify(event)).join('\n') + '\n';
    expect((await collect(new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } }))))
      .toHaveLength(3);
  });

  it('allows JSON escaping expansion within the two-million-character message contract', async () => {
    const activity = {
      ...replyMessage(), text: '\u0001'.repeat(2_000_000),
      attachments: [1, 2].map(() => ({
        contentType: ADAPTIVE_CARD_CONTENT_TYPE, content: { ...cardFixture(), fallbackText: 'x'.repeat(245_000) }
      }))
    };
    const body = JSON.stringify({ kind: 'reply', activity }) + '\n';
    expect((await collect(new Response(body, { headers: { 'Content-Type': 'application/x-ndjson' } }))))
      .toMatchObject([{ activity: { text: activity.text } }]);
  });

  it('accepts card-only final replies but rejects premature card attachments on progress', async () => {
    const activity = {
      ...replyMessage(), text: '',
      attachments: [{ contentType: ADAPTIVE_CARD_CONTENT_TYPE, content: cardFixture() }]
    };
    const response = (kind: 'reply' | 'progress') => new Response(JSON.stringify({ kind, activity }) + '\n', {
      headers: { 'Content-Type': 'application/x-ndjson' }
    });
    expect(await collect(response('reply'))).toEqual([{ kind: 'reply', activity }]);
    await expect(collect(response('progress'))).rejects.toMatchObject({ failure: { code: 'malformed_response' } });
  });
});
