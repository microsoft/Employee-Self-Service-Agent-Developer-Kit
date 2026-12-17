import type { ZodError } from 'zod';
import {
  responseFieldSchema, serviceErrorCodeSchema, serviceRequestIdSchema,
  type FailureCode, type ResponseValidation, type WorkiqDiagnostic, type WorkiqOperation
} from '../shared/contracts';
import { BridgeError } from '../shared/errors';

const MAX_ERROR_BYTES = 16_384;
const ERROR_BODY_TIMEOUT_MS = 1500;

export class ResponseValidationError extends BridgeError {
  constructor(readonly validation: ResponseValidation, code: FailureCode = 'malformed_response') {
    super(code);
  }
}

export function schemaValidationError(stage: ResponseValidation['stage'], error: ZodError): ResponseValidationError {
  return new ResponseValidationError({
    stage, reason: 'schema_mismatch',
    issues: error.issues.slice(0, 4).map(issue => ({
      code: issue.code,
      path: issue.path.slice(0, 8).map(segment => {
        const field = responseFieldSchema.safeParse(segment);
        return field.success ? field.data : '*';
      })
    }))
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function requestId(...values: unknown[]): string | undefined {
  for (const value of values) {
    const parsed = serviceRequestIdSchema.safeParse(value);
    if (parsed.success) return parsed.data;
  }
}

export function responseDiagnostic(
  response: Response, operation: WorkiqOperation, clientRequestId: string
): WorkiqDiagnostic {
  const mediaType = response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase();
  return {
    operation, httpStatus: response.status, clientRequestId, occurredAt: new Date().toISOString(),
    requestId: requestId(response.headers.get('request-id'), response.headers.get('x-ms-request-id')),
    workiqRequestId: requestId(response.headers.get('x-workiq-request-id')),
    correlationId: requestId(response.headers.get('x-ms-correlation-request-id'), response.headers.get('x-correlation-id')),
    serviceCodes: [], bodyStatus: 'not_captured',
    mediaType: !mediaType ? 'missing' : mediaType === 'text/event-stream' ? 'event_stream'
      : /^application\/(?:[a-z\d.-]+\+)?json$/.test(mediaType) ? 'json' : 'other'
  };
}

export async function readWorkiqDiagnostic(
  response: Response, operation: WorkiqOperation, clientRequestId: string, signal: AbortSignal
): Promise<WorkiqDiagnostic> {
  const diagnostic = responseDiagnostic(response, operation, clientRequestId);
  const body = await readErrorBody(response, signal);
  diagnostic.bodyStatus = body.status;
  return errorValueDiagnostic(body.value, diagnostic);
}

export function streamErrorDiagnostic(value: unknown, headers: WorkiqDiagnostic): WorkiqDiagnostic | undefined {
  if (!isRecord(value)) return undefined;
  const result = isRecord(value.result) ? value.result : undefined;
  // A terminal service failure can arrive as an unnamed frame before any snapshots.
  if (!value.error && (!result || result.value === 'Success')) return undefined;
  return errorValueDiagnostic(value, { ...headers, serviceCodes: [], bodyStatus: 'read', streamEvent: 'error' });
}

function errorValueDiagnostic(value: unknown, diagnostic: WorkiqDiagnostic): WorkiqDiagnostic {
  const root = isRecord(value) ? value : undefined;
  const result = isRecord(root?.result) ? root.result : undefined;
  if (result && result.value !== 'Success') {
    const category = serviceErrorCodeSchema.safeParse(result.value);
    if (category.success) diagnostic.resultCategory = category.data;
    const code = serviceErrorCodeSchema.safeParse(result.errorCode);
    if (code.success) diagnostic.serviceCodes.push(code.data);
  }
  const status = root?.statusCode;
  if (root?.error === true && typeof status === 'number' && Number.isInteger(status) && status >= 400 && status <= 599) {
    diagnostic.downstreamHttpStatus = status;
  }
  const envelopeError = root?.error ?? root?.Error;
  const flatCode = serviceErrorCodeSchema.safeParse(envelopeError);
  if (flatCode.success) diagnostic.serviceCodes.push(flatCode.data);
  let error = isRecord(envelopeError) ? envelopeError : root;
  for (let depth = 0; error && depth < 4; depth++) {
    const code = serviceErrorCodeSchema.safeParse(error.code ?? error.Code);
    if (code.success && diagnostic.serviceCodes.length < 4 && !diagnostic.serviceCodes.includes(code.data)) {
      diagnostic.serviceCodes.push(code.data);
    }
    diagnostic.requestId ??= requestId(error['request-id'], error.requestId);
    diagnostic.correlationId ??= requestId(error['correlation-id'], error.correlationId);
    error = isRecord(error.innerError) ? error.innerError : isRecord(error.innererror) ? error.innererror : undefined;
  }
  return diagnostic;
}

async function readErrorBody(response: Response, signal: AbortSignal): Promise<{
  status: WorkiqDiagnostic['bodyStatus']; value?: unknown;
}> {
  signal.throwIfAborted();
  if (!response.body) return { status: 'empty' };
  const contentType = response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase() ?? '';
  if (contentType && !/^application\/(?:[a-z\d.-]+\+)?json$/.test(contentType)) {
    void response.body.cancel().catch(() => console.warn('[workiq] Non-JSON error response cleanup was interrupted.'));
    return { status: 'not_json' };
  }
  const reader = response.body.getReader();
  let cleanup: Promise<void> | undefined;
  const cancel = () => {
    cleanup ??= reader.cancel().catch(() => console.warn('[workiq] Error diagnostic cleanup was interrupted.'));
  };
  let expired = false;
  const timer = setTimeout(() => { expired = true; cancel(); }, ERROR_BODY_TIMEOUT_MS).unref();
  signal.addEventListener('abort', cancel, { once: true });
  if (signal.aborted) cancel();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let size = 0;
  let text = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      if (expired) return { status: 'timed_out' };
      if (done) break;
      size += value.byteLength;
      if (size > MAX_ERROR_BYTES) return { status: 'too_large' };
      try { text += decoder.decode(value, { stream: true }); }
      catch { return { status: 'invalid_json' }; }
    }
    try {
      text += decoder.decode();
      if (!text.trim()) return { status: 'empty' };
      return { status: 'read', value: JSON.parse(text) as unknown };
    } catch {
      return { status: 'invalid_json' };
    }
  } catch {
    signal.throwIfAborted();
    return { status: expired ? 'timed_out' : 'read_failed' };
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', cancel);
    cancel();
    reader.releaseLock();
  }
}
