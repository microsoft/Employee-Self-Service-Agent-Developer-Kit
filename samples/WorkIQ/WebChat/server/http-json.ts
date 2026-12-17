import { ResponseValidationError } from './workiq-diagnostics';

export async function readJson(response: Response, signal: AbortSignal): Promise<unknown> {
  if (!response.body || response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase() !== 'application/json') {
    void response.body?.cancel().catch(() => console.warn('[chat] Invalid-JSON cleanup was interrupted.'));
    throw new ResponseValidationError({
      stage: 'response_headers', reason: response.body ? 'unexpected_content_type' : 'missing_body'
    });
  }
  const reader = response.body.getReader();
  const cancel = () => { void reader.cancel().catch(() => console.warn('[chat] JSON cancellation cleanup interrupted.')); };
  signal.addEventListener('abort', cancel, { once: true });
  if (signal.aborted) cancel();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let text = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      signal.throwIfAborted();
      try { text += decoder.decode(value, { stream: !done }); }
      catch { throw new ResponseValidationError({ stage: 'json_body', reason: 'invalid_utf8' }); }
      if (text.length > 8_000_000) throw new ResponseValidationError({ stage: 'json_body', reason: 'size_limit' });
      if (done) break;
    }
    try { return JSON.parse(text); }
    catch { throw new ResponseValidationError({ stage: 'json_body', reason: 'invalid_json' }); }
  } catch (error) {
    signal.throwIfAborted();
    if (error instanceof ResponseValidationError) throw error;
    throw new ResponseValidationError({ stage: 'json_body', reason: 'read_failed' });
  } finally {
    signal.removeEventListener('abort', cancel);
    void reader.cancel().catch(() => console.warn('[chat] JSON response cleanup did not complete.'));
    reader.releaseLock();
  }
}
