import { afterEach, describe, expect, it, vi } from 'vitest';
import { WorkiqBridge, WORKIQ_AGENTS_URL, WORKIQ_CONVERSATIONS_URL } from '../server/workiq';
import { BridgeError } from '../shared/errors';
import { workiqDiagnosticSchema, type ResponseValidation } from '../shared/contracts';
import { alpha, agents, beta, deferred, FakeAccess, snapshot, sseResponse } from './fixtures';

const bridges: WorkiqBridge[] = [];
afterEach(async () => { await Promise.all(bridges.splice(0).map(bridge => bridge.close())); });
const signal = () => new AbortController().signal;

function fixture() {
  const access = new FakeAccess();
  const fetcher = vi.fn<typeof fetch>(async () => Response.json(agents));
  const bridge = new WorkiqBridge(access, fetcher);
  bridges.push(bridge);
  return { access, fetcher, bridge };
}

async function connected() {
  const result = fixture();
  await result.bridge.listAgents();
  return result;
}

async function created(id = 'remote-conversation-1', status = 200) {
  const result = await connected();
  result.fetcher.mockResolvedValueOnce(Response.json({ id, agentId: alpha.agentId }, { status }));
  await result.bridge.createConversation(alpha.agentId, signal());
  return { ...result, id };
}

describe('WorkIQ REST bridge', () => {
  it.each([200, 201])('uses production REST routing and headers after creation HTTP %i', async status => {
    const { access, fetcher, bridge, id } = await created('opaque/id?value', status);
    const updates: string[] = [];
    fetcher.mockResolvedValueOnce(sseResponse([snapshot('Part', id), snapshot('Complete', id)]));
    expect(await bridge.chatOverStream({ question: 'Hello', agentId: alpha.agentId, conversationId: id, timeZone: 'UTC' },
      signal(), result => { updates.push(result.answer); })).toEqual({ answer: 'Complete', conversationId: id });
    expect(updates).toEqual(['Part', 'Complete']);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
      WORKIQ_AGENTS_URL, 'https://workiq.svc.cloud.microsoft/rest/conversations',
      `https://workiq.svc.cloud.microsoft/rest/conversations/${encodeURIComponent(id)}/chatOverStream`
    ]);
    expect(JSON.parse(String(fetcher.mock.calls[1]?.[1]?.body))).toEqual({ agentId: alpha.agentId });
    expect(JSON.parse(String(fetcher.mock.calls[2]?.[1]?.body))).toEqual({
      message: { text: 'Hello' }, locationHint: { timeZone: 'UTC' },
      responseOptions: { isAdaptiveCardEnabled: true, isAnnotationsEnabled: true, isDeltaStreamingEnabled: false }
    });
    for (const [, options] of fetcher.mock.calls) {
      expect(new Headers(options?.headers).get('Authorization')).toBe(`Bearer ${await access.getAccessToken(signal())}`);
      expect(options?.redirect).toBe('error');
      expect(new Headers(options?.headers).get('Content-Type')).toBe('application/json');
    }
    expect(fetcher.mock.calls.map(([, options]) => new Headers(options?.headers).get('Accept')))
      .toEqual(['application/json', 'application/json', 'text/event-stream']);
    expect(JSON.stringify(bridge.status())).not.toContain('fixture-backend-token');
    expect(bridge.status()).toMatchObject({ phase: 'ready' });
  });

  it('records request correlation without logging content or agent identities', async () => {
    const log = vi.spyOn(console, 'info').mockImplementation(() => {});
    try {
      const { bridge, fetcher, id } = await created();
      const response = sseResponse([snapshot('fixture-private-answer', id)]);
      response.headers.set('x-workiq-request-id', '44444444-4444-4444-8444-444444444444');
      fetcher.mockResolvedValueOnce(response);
      await bridge.chatOverStream({ question: 'fixture-private-question', agentId: alpha.agentId, conversationId: id }, signal());
      expect(log).toHaveBeenCalledTimes(2);
      const records = log.mock.calls.map(([line]) => JSON.parse(String(line).slice('[workiq] request '.length)));
      expect(records).toMatchObject([
        { operation: 'conversation_creation', httpStatus: 200 },
        {
          operation: 'chat_stream', httpStatus: 200,
          workiqRequestId: '44444444-4444-4444-8444-444444444444'
        }
      ]);
      expect(records[1].clientRequestId).toBe(new Headers(fetcher.mock.lastCall?.[1]?.headers).get('client-request-id'));
      expect(JSON.stringify(records)).not.toMatch(/fixture-private|fixture-backend-token/);
      expect(JSON.stringify(records)).not.toContain(alpha.agentId);
      expect(JSON.stringify(records)).not.toContain(id);
    } finally { log.mockRestore(); }
  });

  it('publishes progress before the HTTP stream ends and excludes prior answer IDs on follow-up', async () => {
    const { bridge, fetcher, id } = await created();
    let writer!: ReadableStreamDefaultController<Uint8Array>;
    fetcher.mockResolvedValueOnce(new Response(new ReadableStream<Uint8Array>({ start(controller) { writer = controller; } }), {
      headers: { 'Content-Type': 'text/event-stream' }
    }));
    const update = vi.fn();
    const pending = bridge.chatOverStream({ question: 'First', agentId: alpha.agentId, conversationId: id }, signal(), update);
    const firstPrompt = snapshot('First', id, 'prompt-1');
    writer.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(firstPrompt)}\n\n`));
    writer.enqueue(new TextEncoder().encode(`data: ${JSON.stringify({
      ...snapshot('First answer'), messages: [...firstPrompt.messages, ...snapshot('First answer').messages]
    })}\n\n`));
    await vi.waitFor(() => expect(update).toHaveBeenCalledOnce());
    expect(update.mock.calls[0]?.[0].answer).toBe('First answer');
    const requestsBeforeConnect = fetcher.mock.calls.length;
    expect(await bridge.listAgents()).toEqual([alpha, beta]);
    expect(fetcher).toHaveBeenCalledTimes(requestsBeforeConnect);
    writer.close();
    await pending;
    fetcher.mockResolvedValueOnce(sseResponse([{
      ...snapshot('Second answer', id, 'answer-2'),
      messages: [
        ...firstPrompt.messages,
        ...snapshot('Old answer').messages,
        ...snapshot('Follow-up', id, 'prompt-2').messages,
        ...snapshot('Second answer', id, 'answer-2').messages.map(message => ({
          ...message, references: { '@odata.type': '#microsoft.graph.copilotConversationReferenceMap' }
        }))
      ]
    }]));
    expect(await bridge.chatOverStream({ question: 'Follow-up', agentId: alpha.agentId, conversationId: id }, signal()))
      .toEqual({ answer: 'Second answer', conversationId: id });
    expect(fetcher.mock.calls.filter(([url]) => url === WORKIQ_CONVERSATIONS_URL)).toHaveLength(1);
  });

  it('handles documented null-agent stream updates without changing the selected agent binding', async () => {
    const { bridge, fetcher, id } = await created();
    const updates: string[] = [];
    fetcher.mockResolvedValueOnce(sseResponse([
      { ...snapshot('Part', id), agentId: null },
      { ...snapshot('', id), agentId: null, messages: [] },
      { ...snapshot('Complete', id), agentId: null }
    ]));
    expect(await bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal(),
      result => { updates.push(result.answer); })).toEqual({ answer: 'Complete', conversationId: id });
    expect(updates).toEqual(['Part', 'Complete']);
    expect(JSON.parse(String(fetcher.mock.calls[1]?.[1]?.body))).toEqual({ agentId: alpha.agentId });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it.each(['event: done\n\n', 'event: done\ndata:\n\n'])(
    'finishes WorkIQ on an explicit terminal event without waiting for EOF: %j', async terminal => {
      const { bridge, fetcher, id } = await created();
      const cancelled = vi.fn();
      fetcher.mockResolvedValueOnce(new Response(new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new TextEncoder().encode(
            `data: ${JSON.stringify({ ...snapshot('Complete', id), agentId: null })}\n\n${terminal}`
          ));
        },
        cancel: cancelled
      }), { headers: { 'Content-Type': 'text/event-stream' } }));
      expect(await bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal()))
        .toEqual({ answer: 'Complete', conversationId: id });
      expect(cancelled).toHaveBeenCalledOnce();
      expect(fetcher).toHaveBeenCalledTimes(3);
    }
  );

  it.each([
    ['event: done\ndata: {"error":true}\n\n', 'malformed_response'],
    ['event: done\ndata:', 'malformed_response'],
    ['event: error\ndata: {"error":{"code":"InvalidRequest"}}\n\nevent: done\n\n', 'workiq_error']
  ])('does not turn an invalid terminal event or service error into success: %s', async (tail, code) => {
    const { bridge, fetcher, id } = await created();
    fetcher.mockResolvedValueOnce(new Response(`data: ${JSON.stringify(snapshot('Partial'))}\n\n${tail}`, {
      headers: { 'Content-Type': 'text/event-stream' }
    }));
    await expect(bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({ code });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it('does not accept a done event without an answer', async () => {
    const { bridge, fetcher, id } = await created();
    fetcher.mockResolvedValueOnce(new Response('event: done\ndata:\n\n', { headers: { 'Content-Type': 'text/event-stream' } }));
    await expect(bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({ code: 'malformed_response' });
  });

  it.each([false, true])('preserves terminal result failures instead of validating them as snapshots (partial: %s)', async partial => {
    const { bridge, fetcher, id } = await created();
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const response = sseResponse([
        ...(partial ? [snapshot('Partial', id)] : []),
        { result: { value: 'InvalidRequest', errorCode: 'Throttled',
          message: 'fixture-private-service-message', error: 'fixture-secret-diagnostic' } },
        snapshot('Must not appear', id)
      ]);
      response.headers.set('request-id', '22222222-2222-4222-8222-222222222222');
      response.headers.set('x-workiq-request-id', '44444444-4444-4444-8444-444444444444');
      fetcher.mockResolvedValueOnce(response);
      const update = vi.fn();
      const error: unknown = await bridge.chatOverStream({
        question: 'fixture-private-question', agentId: alpha.agentId, conversationId: id
      }, signal(), update).catch(failure => failure);
      if (!(error instanceof BridgeError)) throw new Error('Expected a failed WorkIQ turn');
      expect(error.code).toBe('workiq_error');
      expect(workiqDiagnosticSchema.parse(error.diagnostic)).toMatchObject({
        operation: 'chat_stream', httpStatus: 200, mediaType: 'event_stream',
        streamEvent: 'error', bodyStatus: 'read', resultCategory: 'InvalidRequest', serviceCodes: ['Throttled'],
        requestId: '22222222-2222-4222-8222-222222222222',
        workiqRequestId: '44444444-4444-4444-8444-444444444444'
      });
      expect(error.diagnostic?.validation).toBeUndefined();
      expect(error.diagnostic?.clientRequestId).toBe(new Headers(fetcher.mock.lastCall?.[1]?.headers).get('client-request-id'));
      expect(update).toHaveBeenCalledTimes(partial ? 1 : 0);
      expect(JSON.stringify({ failure: error.failure, logs: log.mock.calls })).not.toMatch(/fixture-private|fixture-secret|Must not appear/);
      expect(fetcher).toHaveBeenCalledTimes(3);
    } finally { log.mockRestore(); }
  });

  it('keeps HTTP 200 separate from a downstream status in a terminal stream error', async () => {
    const { bridge, fetcher, id } = await created();
    fetcher.mockResolvedValueOnce(sseResponse([snapshot('Partial', id), { error: true, statusCode: 403 }]));
    await expect(bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({
        code: 'workiq_error',
        diagnostic: { httpStatus: 200, downstreamHttpStatus: 403, streamEvent: 'error', bodyStatus: 'read' }
      });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it.each([{ result: { value: 'Success' } }, { result: 'invalid' }])(
    'does not promote an unsupported result-only frame into success: %j', async terminal => {
      const { bridge, fetcher, id } = await created();
      fetcher.mockResolvedValueOnce(sseResponse([snapshot('Partial', id), terminal]));
      await expect(bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal()))
        .rejects.toMatchObject({ code: 'malformed_response' });
      expect(fetcher).toHaveBeenCalledTimes(3);
    }
  );

  it('never invokes an unlisted or incorrectly bound agent, including a guessed default', async () => {
    const { bridge, fetcher, id } = await created();
    for (const agentId of ['copilot', 'unlisted-agent', alpha.agentId.split('.')[0]!]) {
      await expect(bridge.createConversation(agentId, signal())).rejects.toMatchObject({ code: 'agent_not_allowed' });
      await expect(bridge.chatOverStream({ question: 'No', agentId, conversationId: id }, signal()))
        .rejects.toMatchObject({ code: 'agent_not_allowed' });
    }
    await expect(bridge.chatOverStream({ question: 'No', agentId: beta.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({ code: 'conversation_mismatch' });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('returns a real zero-match catalog and rejects a removed selection after refresh', async () => {
    const { bridge, fetcher } = await connected();
    fetcher.mockResolvedValueOnce(Response.json([]));
    expect(await bridge.listAgents()).toEqual([]);
    expect(bridge.status().phase).toBe('ready');
    await expect(bridge.createConversation(alpha.agentId, signal())).rejects.toMatchObject({ code: 'agent_not_allowed' });
  });

  it.each([alpha.agentId, beta.agentId, 'T_example.catalogAgent.gpt.default'])(
    'accepts the complete catalog ID without suffix rules or metadata lookup: %s', async agentId => {
      const { bridge, fetcher } = fixture();
      const agent = { agentId, name: 'Any accessible agent', provider: 'Example publisher' };
      fetcher.mockResolvedValueOnce(Response.json([agent]));
      expect(await bridge.listAgents()).toEqual([agent]);
      expect(fetcher).toHaveBeenCalledOnce();
      fetcher.mockResolvedValueOnce(Response.json({ id: 'created', agentId }));
      expect(await bridge.createConversation(agentId, signal())).toBe('created');
      expect(JSON.parse(String(fetcher.mock.lastCall?.[1]?.body))).toEqual({ agentId });
      expect(fetcher.mock.calls.map(([url]) => url)).toEqual([WORKIQ_AGENTS_URL, WORKIQ_CONVERSATIONS_URL]);
    }
  );

  it('fails closed when a previously accessible catalog cannot be refreshed', async () => {
    const { bridge, fetcher } = await connected();
    fetcher.mockResolvedValueOnce(new Response(null, { status: 403 }));
    await expect(bridge.listAgents()).rejects.toMatchObject({ code: 'access_denied' });
    expect(bridge.status()).toMatchObject({ phase: 'access_denied' });
    await expect(bridge.createConversation(alpha.agentId, signal())).rejects.toMatchObject({ code: 'workiq_unavailable' });
    expect(fetcher.mock.calls.every(([url]) => url === WORKIQ_AGENTS_URL)).toBe(true);
  });

  it('retains listed bindings on refresh but invalidates a removed agent even if later listed again', async () => {
    const { bridge, fetcher, id } = await created();
    expect(await bridge.listAgents()).toEqual(agents);
    fetcher.mockResolvedValueOnce(sseResponse([snapshot('Still bound', id)]));
    expect((await bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal())).answer).toBe('Still bound');
    fetcher.mockResolvedValueOnce(Response.json([beta]));
    expect(await bridge.listAgents()).toEqual([beta]);
    expect(await bridge.listAgents()).toEqual(agents);
    const count = fetcher.mock.calls.length;
    await expect(bridge.chatOverStream({ question: 'Not sent', agentId: alpha.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({ code: 'conversation_unavailable' });
    expect(fetcher).toHaveBeenCalledTimes(count);
  });

  it('discards a late catalog from a replaced authentication revision', async () => {
    const { bridge, fetcher, access } = fixture();
    const lookup = deferred<Response>();
    fetcher.mockReturnValueOnce(lookup.promise);
    const pending = bridge.listAgents();
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledOnce());
    access.revision++;
    lookup.resolve(Response.json(agents));
    await expect(pending).rejects.toMatchObject({ code: 'auth_required' });
    expect(bridge.status()).toMatchObject({ phase: 'auth_required' });
    expect(() => bridge.agent(alpha.agentId)).toThrow(expect.objectContaining({ code: 'auth_required' }));
  });

  it.each([
    [401, 'auth_required'], [403, 'access_denied'], [404, 'capability_missing'], [405, 'capability_missing'], [429, 'rate_limited']
  ])('surfaces catalog HTTP %i without another route or automatic sign-in', async (status, code) => {
    const { bridge, fetcher } = fixture();
    fetcher.mockResolvedValueOnce(new Response('', { status }));
    await expect(bridge.listAgents()).rejects.toMatchObject({
      code, diagnostic: { operation: 'agent_discovery', httpStatus: status }
    });
    expect(fetcher).toHaveBeenCalledOnce();
  });

  it('does not issue HTTP requests without app-owned authorization', async () => {
    const { bridge, fetcher, access } = fixture();
    access.getAccessToken.mockRejectedValueOnce(new Error('No tokens'));
    await expect(bridge.listAgents()).rejects.toMatchObject({ code: 'workiq_unavailable' });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it.each([
    [{ id: 'created', agentId: beta.agentId }, 'conversation_mismatch'],
    [{ id: '', agentId: alpha.agentId }, 'malformed_response'],
    [{ id: 'created' }, 'malformed_response']
  ])('rejects invalid creation binding without a chat request: %j', async (value, code) => {
    const { bridge, fetcher } = await connected();
    fetcher.mockResolvedValueOnce(Response.json(value));
    await expect(bridge.createConversation(alpha.agentId, signal())).rejects.toMatchObject({ code });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it.each([
    [401, 'auth_required'], [403, 'access_denied'], [404, 'conversation_endpoint_unavailable'], [500, 'conversation_creation_failed']
  ])('does not retry uncertain or rejected creation (HTTP %i)', async (status, code) => {
    const { bridge, fetcher } = await connected();
    fetcher.mockResolvedValueOnce(new Response('', { status }));
    await expect(bridge.createConversation(alpha.agentId, signal())).rejects.toMatchObject({
      code, diagnostic: { operation: 'conversation_creation', httpStatus: status }
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it.each([
    [400, 'workiq_error'], [401, 'auth_required'], [403, 'access_denied'], [404, 'conversation_unavailable'],
    [429, 'rate_limited'], [500, 'workiq_error']
  ])('never retries a submitted streaming request after HTTP %i', async (status, code) => {
    const { bridge, fetcher, id } = await created();
    fetcher.mockResolvedValueOnce(new Response('', { status }));
    await expect(bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({ code, diagnostic: { operation: 'chat_stream', httpStatus: status } });
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls.every(([url]) => !String(url).endsWith('/chat'))).toBe(true);
  });

  it.each([
    ['data: {"error":true}\n\n', 'workiq_error'],
    ['data: invalid\n\n', 'malformed_response'],
    ['data: {"id":', 'malformed_response'],
    [`data: ${JSON.stringify(snapshot('Wrong', 'wrong-conversation'))}\n\n`, 'conversation_mismatch']
  ])('rejects failed or malformed streams after visible partial output: %s', async (tail, code) => {
    const { bridge, fetcher, id } = await created();
    fetcher.mockResolvedValueOnce(new Response(`data: ${JSON.stringify(snapshot('Partial'))}\n\n${tail}`, {
      headers: { 'Content-Type': 'text/event-stream' }
    }));
    const update = vi.fn();
    await expect(bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal(), update))
      .rejects.toMatchObject({ code });
    expect(update).toHaveBeenCalledOnce();
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it('rejects a mismatched account revision during discovery and in-flight streaming', async () => {
    const { bridge, fetcher, access, id } = await created();
    const gate = deferred<void>();
    fetcher.mockResolvedValueOnce(sseResponse([snapshot('Partial'), snapshot('Must not leak')]));
    const update = vi.fn(async () => { await gate.promise; });
    const turn = bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal(), update);
    await vi.waitFor(() => expect(update).toHaveBeenCalledOnce());
    access.revision++;
    const rejected = expect(turn).rejects.toMatchObject({ code: 'auth_required' });
    gate.resolve();
    await rejected;
    expect(update).toHaveBeenCalledOnce();
    expect(bridge.status().phase).toBe('auth_required');
  });

  it('cancels and discards creation that resolves after a replacement chat', async () => {
    const { bridge, fetcher } = await connected();
    const delayed = deferred<Response>();
    const abort = new AbortController();
    fetcher.mockReturnValueOnce(delayed.promise);
    const creating = bridge.createConversation(alpha.agentId, abort.signal);
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    abort.abort();
    const rejected = expect(creating).rejects.toMatchObject({ code: 'chat_replaced' });
    delayed.resolve(Response.json({ id: 'late', agentId: alpha.agentId }));
    await rejected;
    await expect(bridge.chatOverStream({ question: 'No', agentId: alpha.agentId, conversationId: 'late' }, signal()))
      .rejects.toMatchObject({ code: 'conversation_unavailable' });
  });

  it('releases old remote bindings locally without deleting stored WorkIQ conversations', async () => {
    const { bridge, fetcher, id } = await created();
    bridge.releaseConversation(id);
    await expect(bridge.chatOverStream({ question: 'No', agentId: alpha.agentId, conversationId: id }, signal()))
      .rejects.toMatchObject({ code: 'conversation_unavailable' });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('logs safe upstream identifiers and correlates the failure with its outbound request', async () => {
    const { bridge, fetcher } = await connected();
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      fetcher.mockResolvedValueOnce(Response.json({
        error: { code: 'Forbidden', message: 'fixture-private-question fixture-secret-token',
          innerError: { code: 'PolicyDenied', 'request-id': '22222222-2222-4222-8222-222222222222' } }
      }, { status: 403 }));
      const error: unknown = await bridge.createConversation(alpha.agentId, signal()).catch(failure => failure);
      if (!(error instanceof BridgeError)) throw new Error('Expected a failed WorkIQ request');
      const diagnostic = workiqDiagnosticSchema.parse(error.diagnostic);
      expect(diagnostic).toMatchObject({
        httpStatus: 403, operation: 'conversation_creation',
        serviceCodes: ['Forbidden', 'PolicyDenied'], requestId: '22222222-2222-4222-8222-222222222222'
      });
      expect(diagnostic.clientRequestId).toBe(new Headers(fetcher.mock.lastCall?.[1]?.headers).get('client-request-id'));
      expect(logged).toHaveBeenCalledWith(`[workiq] access_denied ${JSON.stringify(error.diagnostic)}`);
      expect(JSON.stringify({ failure: error.failure, logs: logged.mock.calls })).not.toMatch(/fixture-private|fixture-secret/);
      expect(fetcher).toHaveBeenCalledTimes(2);
      expect(error.message).toContain('does not establish missing admin consent');
    } finally {
      logged.mockRestore();
    }
  });

  it.each([
    { wire: 'data: fixture-private-invalid-json\n\n', stage: 'stream_json', reason: 'invalid_json' },
    { wire: 'data: {"unfinished":"fixture-private', stage: 'stream_framing', reason: 'incomplete_frame' },
    { wire: 'event: fixture-private-event\ndata: {}\n\n', stage: 'stream_event', reason: 'unsupported_event' },
    { wire: `data: ${JSON.stringify({ ...snapshot(), messages: [] })}\n\n`, stage: 'completion', reason: 'empty_answer' },
    { wire: `data: ${JSON.stringify({ ...snapshot(), messages: [{ id: 'fixture-private-id', text: 'fixture-private-text' }] })}\n\n`,
      stage: 'snapshot', reason: 'schema_mismatch' }
  ] satisfies { wire: string; stage: ResponseValidation['stage']; reason: ResponseValidation['reason'] }[])(
    'pinpoints $stage failures without retaining stream contents', async ({ wire, stage, reason }) => {
      const { bridge, fetcher, id } = await created();
      const log = vi.spyOn(console, 'error').mockImplementation(() => {});
      try {
        fetcher.mockResolvedValueOnce(new Response(wire, { headers: {
          'Content-Type': 'text/event-stream', 'request-id': '22222222-2222-4222-8222-222222222222'
        } }));
        const error: unknown = await bridge.chatOverStream({ question: 'fixture-private-question', agentId: alpha.agentId, conversationId: id }, signal())
          .catch(failure => failure);
        if (!(error instanceof BridgeError)) throw new Error('Expected a validation failure');
        expect(workiqDiagnosticSchema.parse(error.diagnostic)).toMatchObject({
          operation: 'chat_stream', httpStatus: 200, mediaType: 'event_stream', bodyStatus: 'not_captured',
          requestId: '22222222-2222-4222-8222-222222222222', validation: { stage, reason }
        });
        expect(error.diagnostic?.clientRequestId).toBe(new Headers(fetcher.mock.lastCall?.[1]?.headers).get('client-request-id'));
        expect(log).toHaveBeenCalledWith(`[workiq] malformed_response ${JSON.stringify(error.diagnostic)}`);
        expect(JSON.stringify({ failure: error.failure, logs: log.mock.calls })).not.toMatch(/fixture-private|fixture-backend-token/);
        expect(fetcher).toHaveBeenCalledTimes(3);
      } finally { log.mockRestore(); }
    }
  );

  it.each([
    { body: 'fixture-private-invalid-json', contentType: 'application/json', stage: 'json_body', reason: 'invalid_json' },
    { body: '<html>fixture-private</html>', contentType: 'text/html', stage: 'response_headers', reason: 'unexpected_content_type' },
    { body: JSON.stringify({ id: 'fixture-private-id' }), contentType: 'application/json',
      stage: 'conversation_creation', reason: 'schema_mismatch' }
  ] satisfies { body: string; contentType: string; stage: ResponseValidation['stage']; reason: ResponseValidation['reason'] }[])(
    'distinguishes creation $stage errors before any question is sent', async ({ body, contentType, stage, reason }) => {
      const { bridge, fetcher } = await connected();
      fetcher.mockResolvedValueOnce(new Response(body, { status: 201, headers: {
        'Content-Type': contentType, 'request-id': '22222222-2222-4222-8222-222222222222'
      } }));
      const error: unknown = await bridge.createConversation(alpha.agentId, signal()).catch(failure => failure);
      if (!(error instanceof BridgeError)) throw new Error('Expected a validation failure');
      expect(workiqDiagnosticSchema.parse(error.diagnostic)).toMatchObject({
        operation: 'conversation_creation', httpStatus: 201, bodyStatus: 'not_captured', validation: { stage, reason }
      });
      expect(JSON.stringify(error.failure)).not.toContain('fixture-private');
      expect(fetcher).toHaveBeenCalledTimes(2);
    }
  );

  it('retains discovery schema diagnostics without broadening the catalog', async () => {
    const { bridge, fetcher } = fixture();
    fetcher.mockResolvedValueOnce(Response.json([{ agentId: null, name: 'fixture-private', provider: 'Microsoft' }]));
    await expect(bridge.listAgents()).rejects.toMatchObject({
      code: 'malformed_response',
      diagnostic: { operation: 'agent_discovery', httpStatus: 200,
        validation: { stage: 'agent_catalog', reason: 'schema_mismatch',
          issues: [{ path: ['*', 'agentId'], code: 'invalid_type' }] } }
    });
    expect(() => bridge.agent(alpha.agentId)).toThrow(expect.objectContaining({ code: 'workiq_unavailable' }));
    expect(fetcher).toHaveBeenCalledOnce();
  });

  it('discards a late malformed response after the owning account changes', async () => {
    const { bridge, fetcher, access } = await connected();
    let writer!: ReadableStreamDefaultController<Uint8Array>;
    fetcher.mockResolvedValueOnce(new Response(new ReadableStream<Uint8Array>({
      start(controller) { writer = controller; }
    }), { headers: { 'Content-Type': 'application/json' } }));
    const pending = bridge.createConversation(alpha.agentId, signal());
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    access.revision++;
    writer.enqueue(new TextEncoder().encode('fixture-private-invalid-json'));
    writer.close();
    await expect(pending).rejects.toMatchObject({ code: 'auth_required', diagnostic: undefined });
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['NoPolicy', 'no billing policy'],
    ['NoEntitlements', 'no AI-credit entitlement'],
    ['QuotaExhausted', 'quota is exhausted'],
    ['MissingIdentity', 'could not identify the caller']
  ])('explains a returned REST admission reason without copying raw messages: %s', async (reason, explanation) => {
    const { bridge, fetcher, id } = await created();
    fetcher.mockResolvedValueOnce(Response.json({
      error: reason, message: 'fixture-private-service-message fixture-secret-token'
    }, { status: 403, headers: { 'request-id': '22222222-2222-4222-8222-222222222222' } }));
    const error: unknown = await bridge.chatOverStream({ question: 'Once', agentId: alpha.agentId, conversationId: id }, signal())
      .catch(failure => failure);
    if (!(error instanceof BridgeError)) throw new Error('Expected a denied WorkIQ turn');
    expect(error.failure).toMatchObject({
      code: 'access_denied',
      diagnostic: { operation: 'chat_stream', httpStatus: 403, serviceCodes: [reason] }
    });
    expect(error.message).toContain(explanation);
    expect(JSON.stringify(error.failure)).not.toMatch(/fixture-private|fixture-secret/);
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it('does not invalidate a replacement account when an old 401 error body finishes late', async () => {
    const { bridge, fetcher, access } = await connected();
    let writer!: ReadableStreamDefaultController<Uint8Array>;
    fetcher.mockResolvedValueOnce(new Response(new ReadableStream<Uint8Array>({
      start(controller) { writer = controller; }
    }), { status: 401, headers: { 'Content-Type': 'application/json' } }));
    const pending = bridge.createConversation(alpha.agentId, signal());
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    access.revision++;
    writer.close();
    await expect(pending).rejects.toMatchObject({ code: 'auth_required', diagnostic: undefined });
    expect(access.invalidate).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('cancels diagnostic collection on replacement instead of delivering an old account denial', async () => {
    const { bridge, fetcher } = await connected();
    const aborted = new AbortController();
    const cancelled = vi.fn();
    fetcher.mockResolvedValueOnce(new Response(new ReadableStream<Uint8Array>({ cancel: cancelled }), {
      status: 403, headers: { 'Content-Type': 'application/json' }
    }));
    const pending = bridge.createConversation(alpha.agentId, aborted.signal);
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
    aborted.abort();
    await expect(pending).rejects.toMatchObject({ code: 'chat_replaced', diagnostic: undefined });
    expect(cancelled).toHaveBeenCalledOnce();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});
