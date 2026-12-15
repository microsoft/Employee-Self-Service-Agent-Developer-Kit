import { createParser } from 'eventsource-parser';
import { BridgeError } from '../shared/errors';
import { ResponseValidationError } from './workiq-diagnostics';

const MAX_FRAME_LENGTH = 8_000_000;

export async function* readSseEvents(
  body: ReadableStream<Uint8Array>, signal: AbortSignal
): AsyncGenerator<{ event?: string; data: string }> {
  const reader = body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  const events: { event?: string; data: string }[] = [];
  const parser = createParser({
    maxBufferSize: MAX_FRAME_LENGTH,
    onEvent(event) {
      events.push({ event: event.event, data: event.data });
    },
    onError(error) {
      if (error.type !== 'unknown-field' && error.type !== 'invalid-retry') {
        throw new ResponseValidationError({ stage: 'stream_framing', reason: 'size_limit' });
      }
    }
  });
  let pending = '';
  let frameCount = 0;
  const cancel = () => {
    void reader.cancel(signal.reason).catch(() => console.warn('[chat] Aborted-stream cleanup was interrupted.'));
  };
  signal.addEventListener('abort', cancel, { once: true });
  try {
    for (;;) {
      signal.throwIfAborted();
      const { done, value } = await reader.read();
      try {
        pending += decoder.decode(value, { stream: !done });
      } catch {
        throw new ResponseValidationError({ stage: 'stream_framing', reason: 'invalid_utf8' });
      }
      // Frame explicitly so EOF cannot silently discard an unterminated data event.
      // A single CRLF is one line ending; these are all two-line-ending boundaries.
      let boundary: RegExpExecArray | null;
      while ((boundary = /\r\n\r|\r\r|\n\n|\n\r/.exec(pending))) {
        const end = boundary.index + boundary[0].length;
        if (end > MAX_FRAME_LENGTH) throw new ResponseValidationError({ stage: 'stream_framing', reason: 'size_limit' });
        const frame = pending.slice(0, end);
        const before = events.length;
        parser.feed(frame);
        // Both services can send a terminal named event without a data field.
        const lines = frame.replace(/\r\n?/g, '\n').split('\n');
        const event = lines.filter(line => line === 'event' || line.startsWith('event:')).at(-1)?.slice(6).replace(/^ /, '');
        if (events.length === before && event === 'done' &&
            !lines.some(line => line === 'data' || line.startsWith('data:'))) {
          events.push({ event: 'done', data: '' });
        }
        pending = pending.slice(end);
        for (const data of events.splice(0)) {
          signal.throwIfAborted();
          if (++frameCount > 20_000) throw new BridgeError('limit_reached');
          yield data;
        }
      }
      if (pending.length > MAX_FRAME_LENGTH) throw new ResponseValidationError({ stage: 'stream_framing', reason: 'size_limit' });
      if (done) break;
    }
    if (pending.replace(/\r\n?/g, '\n').split('\n').some(line => line.trim() && !line.startsWith(':'))) {
      throw new ResponseValidationError({ stage: 'stream_framing', reason: 'incomplete_frame' });
    }
    signal.throwIfAborted();
  } finally {
    signal.removeEventListener('abort', cancel);
    void reader.cancel().catch(() => {
      if (!signal.aborted) console.warn('[chat] Stream cleanup did not complete; response contents withheld.');
    });
    reader.releaseLock();
  }
}
