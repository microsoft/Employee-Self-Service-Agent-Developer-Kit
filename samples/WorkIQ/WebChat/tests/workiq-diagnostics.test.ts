import { afterEach, describe, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { readWorkiqDiagnostic, responseDiagnostic, schemaValidationError, streamErrorDiagnostic } from '../server/workiq-diagnostics';
import { workiqDiagnosticSchema } from '../shared/contracts';

const clientRequestId = '11111111-1111-4111-8111-111111111111';
const requestId = '22222222-2222-4222-8222-222222222222';
const correlationId = '33333333-3333-4333-8333-333333333333';
const signal = () => new AbortController().signal;
afterEach(() => { vi.useRealTimers(); });

describe('content-free response validation diagnostics', () => {
  it('records headers without reading a successful response or reflecting an unknown media type', () => {
    const response = new Response('fixture-private-body', {
      headers: { 'Content-Type': 'application/fixture-private; secret=fixture-private', 'request-id': requestId }
    });
    expect(responseDiagnostic(response, 'chat_stream', clientRequestId)).toMatchObject({
      httpStatus: 200, requestId, bodyStatus: 'not_captured', mediaType: 'other', serviceCodes: []
    });
    expect(response.bodyUsed).toBe(false);
    expect(JSON.stringify(responseDiagnostic(response, 'chat_stream', clientRequestId))).not.toContain('fixture-private');
  });

  it('keeps canonical WorkIQ and HTTP request IDs separate, ignoring unsafe values', () => {
    const response = Response.json({}, {
      headers: { 'request-id': requestId, 'x-workiq-request-id': correlationId }
    });
    expect(responseDiagnostic(response, 'chat_stream', clientRequestId)).toMatchObject({
      requestId, workiqRequestId: correlationId
    });
    expect(responseDiagnostic(Response.json({}, {
      headers: { 'x-workiq-request-id': 'fixture-private-value' }
    }), 'chat_stream', clientRequestId).workiqRequestId).toBeUndefined();
  });

  it('bounds schema details to known field names, wildcards, and machine issue codes', () => {
    const result = z.object({
      messages: z.array(z.object({ references: z.record(z.string(), z.object({ targetLink: z.string() })) }))
    }).safeParse({
      messages: Array.from({ length: 10 }, () => ({
        references: { 'fixture-private-citation-name': { targetLink: { credential: 'fixture-private-value' } } }
      }))
    });
    if (result.success) throw new Error('Expected an invalid fixture');
    const failure = schemaValidationError('snapshot', result.error);
    const diagnostic = workiqDiagnosticSchema.parse({
      ...responseDiagnostic(Response.json({}), 'chat_stream', clientRequestId), validation: failure.validation
    });
    expect(diagnostic.validation?.issues).toHaveLength(4);
    expect(diagnostic.validation?.issues?.[0]).toEqual({
      path: ['messages', '*', 'references', '*', 'targetLink'], code: 'invalid_type'
    });
    expect(JSON.stringify(diagnostic)).not.toMatch(/fixture-private|credential|Expected|received/);
  });
});

describe('content-free REST terminal failure diagnostics', () => {
  const headers = () => responseDiagnostic(new Response(null, {
    headers: { 'Content-Type': 'text/event-stream', 'request-id': requestId, 'x-workiq-request-id': correlationId }
  }), 'chat_stream', clientRequestId);

  it('reads only public machine fields from a terminal result without mutating its HTTP diagnostic', () => {
    const base = headers();
    const before = structuredClone(base);
    const diagnostic = streamErrorDiagnostic({
      result: {
        value: 'ForbiddenRequest', errorCode: 'InvalidCopilotLicense',
        message: 'fixture-private-message', error: 'fixture-private-internal',
        ignored: { toJSON: () => { throw new Error('Unrelated content must not be serialized.'); } }
      }
    }, base);
    expect(workiqDiagnosticSchema.parse(diagnostic)).toMatchObject({
      httpStatus: 200, streamEvent: 'error', bodyStatus: 'read',
      resultCategory: 'ForbiddenRequest', serviceCodes: ['InvalidCopilotLicense'],
      requestId, workiqRequestId: correlationId
    });
    expect(base).toEqual(before);
    expect(JSON.stringify(diagnostic)).not.toMatch(/fixture-private|ignored|serialized/);
  });

  it('does not infer a downstream HTTP status from a result category or error subcode', () => {
    const diagnostic = streamErrorDiagnostic({
      result: { value: 'InvalidRequest', errorCode: 'Throttled', message: 'HTTP 500' }
    }, headers());
    expect(diagnostic).toMatchObject({
      httpStatus: 200, resultCategory: 'InvalidRequest', serviceCodes: ['Throttled']
    });
    expect(diagnostic?.downstreamHttpStatus).toBeUndefined();
  });

  it.each([undefined, null, '', 'FutureCategory', 'fixture-private@email.test'])(
    'keeps a terminal failure explicit while bounding its category and code: %s', value => {
      const diagnostic = streamErrorDiagnostic({
        result: { value, errorCode: 'Bearer fixture-token', message: 'fixture-private-message' }
      }, headers());
      expect(diagnostic).toMatchObject({ httpStatus: 200, streamEvent: 'error', bodyStatus: 'read', serviceCodes: [] });
      expect(diagnostic?.resultCategory).toBe(value === 'FutureCategory' ? value : undefined);
      expect(JSON.stringify(diagnostic)).not.toMatch(/fixture-private|Bearer/);
    }
  );

  it.each([200, 399, 600, 403.5, '403', 'fixture-private'])(
    'does not retain an invalid downstream HTTP status: %s', statusCode => {
      const diagnostic = streamErrorDiagnostic({ error: true, statusCode }, headers());
      expect(diagnostic).toMatchObject({ httpStatus: 200, streamEvent: 'error', bodyStatus: 'read' });
      expect(diagnostic?.downstreamHttpStatus).toBeUndefined();
    }
  );

  it('does not classify ordinary snapshots or result-only success as WorkIQ result failures', () => {
    expect(streamErrorDiagnostic({ id: 'conversation', messages: [] }, headers())).toBeUndefined();
    expect(streamErrorDiagnostic({ result: { value: 'Success' } }, headers())).toBeUndefined();
    expect(streamErrorDiagnostic({ result: 'invalid' }, headers())).toBeUndefined();
  });

  it('uses the same bounded result diagnostics for non-streaming HTTP errors', async () => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      result: { value: 'InvalidRequest', errorCode: 'Throttled', message: 'fixture-private-message' }
    }, { status: 400 }), 'chat_stream', clientRequestId, signal());
    expect(diagnostic).toMatchObject({
      httpStatus: 400, resultCategory: 'InvalidRequest', serviceCodes: ['Throttled'], bodyStatus: 'read'
    });
    expect(diagnostic.streamEvent).toBeUndefined();
    expect(JSON.stringify(diagnostic)).not.toContain('fixture-private');
  });
});

describe('bounded, identifier-only WorkIQ error diagnostics', () => {
  it.each([
    ['', 'empty', []],
    ['   ', 'empty', []],
    ['{"error":{"code":"BadRequest","message":"fixture-private-text"}}', 'read', ['BadRequest']],
    ['{', 'invalid_json', []],
    ['<h1>fixture-private-text</h1>', 'invalid_json', []]
  ] as const)('examines a body without Content-Type without retaining its contents: %s', async (body, bodyStatus, serviceCodes) => {
    const response = new Response(new TextEncoder().encode(body), {
      status: 400, headers: { 'request-id': requestId, 'x-workiq-request-id': correlationId }
    });
    expect(response.headers.has('Content-Type')).toBe(false);
    const diagnostic = workiqDiagnosticSchema.parse(
      await readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, signal())
    );
    expect(diagnostic).toMatchObject({
      operation: 'chat_stream', httpStatus: 400, requestId, workiqRequestId: correlationId,
      mediaType: 'missing', bodyStatus, serviceCodes
    });
    expect(response.bodyUsed).toBe(true);
    expect(JSON.stringify(diagnostic)).not.toContain('fixture-private');
  });

  it.each(['error', 'Error'])('reads the actual flat REST admission envelope: %s', async field => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      [field]: 'NoPolicy', message: 'fixture-private-question fixture-secret-token',
      Message: 'fixture@example.test', requestId
    }, { status: 403 }), 'chat_stream', clientRequestId, signal());
    expect(workiqDiagnosticSchema.parse(diagnostic)).toMatchObject({
      operation: 'chat_stream', httpStatus: 403, requestId, serviceCodes: ['NoPolicy'], bodyStatus: 'read'
    });
    expect(JSON.stringify(diagnostic)).not.toMatch(/fixture-private|fixture-secret|fixture@example/);
  });

  it('retains bounded nested error codes when the envelope uses Pascal case', async () => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      Error: { Code: 'Forbidden', innerError: { code: 'PolicyDenied' } }
    }, { status: 403 }), 'chat_stream', clientRequestId, signal());
    expect(diagnostic.serviceCodes).toEqual(['Forbidden', 'PolicyDenied']);
  });

  it('does not treat a flat free-form message or token as a service code', async () => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      error: 'No policy exists for fixture@example.test; Bearer fixture-token',
      message: 'NoPolicy', requestId
    }, { status: 403 }), 'chat_stream', clientRequestId, signal());
    expect(diagnostic).toMatchObject({ requestId, serviceCodes: [], bodyStatus: 'read' });
    expect(JSON.stringify(diagnostic)).not.toMatch(/fixture|NoPolicy/);
  });

  it('keeps the four-code limit when flat and nested fields are both present', async () => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      error: 'NoPolicy', code: 'First', innerError: {
        code: 'Second', innerError: { code: 'Third', innerError: { code: 'Fourth', requestId } }
      }
    }, { status: 403 }), 'chat_stream', clientRequestId, signal());
    expect(workiqDiagnosticSchema.parse(diagnostic)).toMatchObject({
      serviceCodes: ['NoPolicy', 'First', 'Second', 'Third'], requestId
    });
  });

  it('preserves operation, status, time and safe identifiers, not raw messages or request contents', async () => {
    const response = Response.json({
      error: {
        code: 'Forbidden', message: 'fixture-private-question and fixture-secret-token',
        innerError: { code: 'PolicyDenied', 'request-id': requestId, correlationId },
        conversationId: 'private-conversation-id', user: 'fixture@example.test'
      }
    }, { status: 403 });
    const diagnostic = await readWorkiqDiagnostic(response, 'conversation_creation', clientRequestId, signal());
    expect(workiqDiagnosticSchema.parse(diagnostic)).toMatchObject({
      operation: 'conversation_creation', httpStatus: 403, clientRequestId, requestId, correlationId,
      serviceCodes: ['Forbidden', 'PolicyDenied'], bodyStatus: 'read'
    });
    expect(JSON.stringify(diagnostic)).not.toMatch(/fixture-private|fixture-secret|private-conversation|fixture@example/);
  });

  it('prefers safe response header IDs and supports JSON problem responses', async () => {
    const diagnostic = await readWorkiqDiagnostic(new Response(JSON.stringify({
      code: 'Authorization_RequestDenied', requestId: correlationId,
      innererror: { code: 'AADSTS65001' }
    }), {
      status: 403,
      headers: {
        'Content-Type': 'application/problem+json; charset=utf-8',
        'request-id': requestId, 'x-ms-correlation-request-id': correlationId
      }
    }), 'chat_stream', clientRequestId, signal());
    expect(diagnostic).toMatchObject({
      requestId, correlationId, serviceCodes: ['Authorization_RequestDenied', 'AADSTS65001']
    });
  });

  it('rejects token-shaped, free-form and non-identifier metadata without exposing it', async () => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      error: {
        code: 'Bearer fixture-token',
        requestId: 'fixture@example.test',
        innerError: {
          code: `eyJ${'a'.repeat(1500)}.fixture.signature`,
          correlationId: 'https://example.test/?token=fixture-secret',
          innerError: { code: 'name@example.test' }
        }
      }
    }, {
      status: 403,
      headers: { 'request-id': 'fixture-secret-token', 'x-ms-correlation-request-id': 'not-a-correlation-id' }
    }), 'agent_discovery', clientRequestId, signal());
    expect(diagnostic).toMatchObject({ serviceCodes: [], requestId: undefined, correlationId: undefined });
    expect(JSON.stringify(diagnostic)).not.toMatch(/fixture|example\.test|signature/);
  });

  it('bounds nested error traversal and never recursively serializes an upstream payload', async () => {
    const diagnostic = await readWorkiqDiagnostic(Response.json({
      error: { code: 'First', innerError: { code: 'Second', innerError: {
        code: 'Third', innerError: { code: 'Fourth', innerError: { code: 'Fifth' } }
      } } }
    }, { status: 403 }), 'chat_stream', clientRequestId, signal());
    expect(diagnostic.serviceCodes).toEqual(['First', 'Second', 'Third', 'Fourth']);
  });

  it('cancels non-JSON errors without reading or reflecting HTML', async () => {
    const cancelled = vi.fn();
    const response = new Response(new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new TextEncoder().encode('<h1>fixture-private-text</h1>')); },
      cancel: cancelled
    }), { status: 403, headers: { 'Content-Type': 'text/html', 'x-ms-request-id': requestId } });
    const diagnostic = await readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, signal());
    expect(diagnostic).toMatchObject({ requestId, serviceCodes: [], bodyStatus: 'not_json' });
    expect(cancelled).toHaveBeenCalledOnce();
    expect(JSON.stringify(diagnostic)).not.toContain('fixture-private');
  });

  it.each(['application/json', undefined])('bounds oversized error bodies with Content-Type %s', async contentType => {
    const cancelled = vi.fn();
    const response = new Response(new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new Uint8Array(16_385).fill(32)); },
      cancel: cancelled
    }), { status: 403, headers: { ...(contentType ? { 'Content-Type': contentType } : {}), 'request-id': requestId } });
    const diagnostic = await readWorkiqDiagnostic(response, 'conversation_creation', clientRequestId, signal());
    expect(diagnostic).toMatchObject({ requestId, serviceCodes: [], bodyStatus: 'too_large' });
    expect(cancelled).toHaveBeenCalledOnce();
  });

  it.each([
    ['', 'empty'], ['{', 'invalid_json'], ['null', 'read'], ['[]', 'read']
  ])('handles an empty, malformed, or unrecognized JSON body: %s', async (body, bodyStatus) => {
    const response = new Response(body, { status: 403, headers: { 'Content-Type': 'application/json' } });
    expect(await readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, signal()))
      .toMatchObject({ httpStatus: 403, serviceCodes: [], bodyStatus });
  });

  it.each(['application/json', undefined])('rejects malformed UTF-8 with Content-Type %s', async contentType => {
    const response = new Response(new Uint8Array([0xff]), {
      status: 403, headers: contentType ? { 'Content-Type': contentType } : {}
    });
    expect(await readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, signal()))
      .toMatchObject({ httpStatus: 403, bodyStatus: 'invalid_json' });
  });

  it.each(['application/json', undefined])('bounds stalled error bodies with Content-Type %s', async contentType => {
    vi.useFakeTimers();
    const cancelled = vi.fn(() => new Promise<void>(() => {}));
    const response = new Response(new ReadableStream<Uint8Array>({ cancel: cancelled }), {
      status: 403, headers: { ...(contentType ? { 'Content-Type': contentType } : {}), 'request-id': requestId }
    });
    const pending = readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, signal());
    await vi.advanceTimersByTimeAsync(1500);
    expect(await pending).toMatchObject({ httpStatus: 403, requestId, bodyStatus: 'timed_out' });
    expect(cancelled).toHaveBeenCalledOnce();
    expect(response.body?.locked).toBe(false);
  });

  it.each(['application/json', undefined])('honors cancellation with Content-Type %s', async contentType => {
    const cancelled = vi.fn();
    const abort = new AbortController();
    const response = new Response(new ReadableStream<Uint8Array>({ cancel: cancelled }), {
      status: 403, headers: contentType ? { 'Content-Type': contentType } : {}
    });
    const pending = readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, abort.signal);
    abort.abort(new Error('fixture-cancellation'));
    await expect(pending).rejects.toThrow('fixture-cancellation');
    expect(cancelled).toHaveBeenCalledOnce();
    expect(response.body?.locked).toBe(false);
  });

  it('reports a failed body read without exposing the stream error', async () => {
    const logged = vi.spyOn(console, 'warn').mockImplementation(() => {});
    try {
      const response = new Response(new ReadableStream<Uint8Array>({
        start(controller) { controller.error(new Error('fixture-private-network-diagnostics')); }
      }), { status: 403, headers: { 'Content-Type': 'application/json' } });
      const diagnostic = await readWorkiqDiagnostic(response, 'chat_stream', clientRequestId, signal());
      expect(diagnostic).toMatchObject({ httpStatus: 403, bodyStatus: 'read_failed' });
      expect(JSON.stringify({ diagnostic, logs: logged.mock.calls })).not.toContain('fixture-private');
    } finally {
      logged.mockRestore();
    }
  });
});
