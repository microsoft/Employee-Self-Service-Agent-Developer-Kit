import { describe, expect, it } from 'vitest';
import { readSseEvents } from '../server/sse';

async function parse(text: string, size = 1) {
  const bytes = new TextEncoder().encode(text);
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let offset = 0; offset < bytes.length; offset += size) controller.enqueue(bytes.slice(offset, offset + size));
      controller.close();
    }
  });

  const result: string[] = [];
  for await (const event of readSseEvents(body, new AbortController().signal)) result.push(event.data);
  return result;
}

describe('structured SSE events', () => {
  it.each([1, 2, 3, 7, 1024])('preserves named empty done, multiline JSON, and UTF-8 across %i-byte chunks', async size => {
    for (const eol of ['\r\n', '\r', '\n']) {
      for (const doneFields of [['event: done'], ['event: done', 'data:']]) {
        const text = [
          ': comment', '', 'event: message', 'data: {"text":', 'data: "caf\u00e9 \ud83d\udcac"}', '',
          ...doneFields, '', ''
        ].join(eol);
        const bytes = new TextEncoder().encode(text);
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            for (let offset = 0; offset < bytes.length; offset += size) controller.enqueue(bytes.slice(offset, offset + size));
            controller.close();
          }
        });
        const events: { event?: string; data: string }[] = [];
        for await (const event of readSseEvents(body, new AbortController().signal)) events.push(event);
        expect(events).toEqual([
          { event: 'message', data: '{"text":\n"caf\u00e9 \ud83d\udcac"}' }, { event: 'done', data: '' }
        ]);
      }
    }
  });

  it('does not wait for stalled upstream cleanup after a terminal event', async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new TextEncoder().encode('event: done\n\n')); },
      cancel: () => new Promise<void>(() => {})
    });
    const events = readSseEvents(body, new AbortController().signal);
    expect(await events.next()).toEqual({ done: false, value: { event: 'done', data: '' } });
    expect(await events.return(undefined)).toEqual({ done: true, value: undefined });
  });
});

describe('bounded SSE framing', () => {
  it('handles named and unnamed events, comments, and metadata across odd-sized chunks', async () => {
    const wire = [
      ': ignore', '', 'event: message', 'id: fixture-event-id', 'retry: 1', 'data: {"n":1}', '',
      'data: {"n":2}', '', ': trailing comment'
    ].join('\r\n');
    expect(await parse(wire, 7)).toEqual(['{"n":1}', '{"n":2}']);
  });

  it('rejects incomplete data at EOF instead of silently accepting the earlier partial result', async () => {
    await expect(parse('data: {"ok":1}\n\ndata: {"truncated":')).rejects.toMatchObject({ code: 'malformed_response' });
    await expect(parse('data: {"notTerminated":true}\n')).rejects.toMatchObject({ code: 'malformed_response' });
  });

  it('preserves explicit error events for provider-specific error handling', async () => {
    const events = readSseEvents(new Response('event: error\ndata: {"error":true}\n\n').body!, new AbortController().signal);
    expect(await events.next()).toMatchObject({ value: { event: 'error', data: '{"error":true}' } });
    expect(await events.next()).toMatchObject({ done: true });
  });

  it('rejects invalid UTF-8 and bounded-buffer violations', async () => {
    const invalid = new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new Uint8Array([0xc3, 0x28])); controller.close(); }
    });
    await expect(async () => {
      for await (const _event of readSseEvents(invalid, new AbortController().signal)) { /* consume */ }
    }).rejects.toMatchObject({ code: 'malformed_response' });
    await expect(parse(`data: ${'x'.repeat(8_000_001)}`, 65_536)).rejects.toMatchObject({ code: 'malformed_response' });
  });

  it('honors cancellation between frames and cancels the body on early return', async () => {
    const abort = new AbortController();
    let cancelled = false;
    const body = new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new TextEncoder().encode('data: {"n":1}\n\ndata: {"n":2}\n\n')); },
      cancel() { cancelled = true; }
    });
    const events = readSseEvents(body, abort.signal);
    expect(await events.next()).toMatchObject({ value: { data: '{"n":1}' }, done: false });
    abort.abort();
    await expect(events.next()).rejects.toBeDefined();
    expect(cancelled).toBe(true);
  });

  it('interrupts a blocked read even when the upstream body does not implement signal cancellation', async () => {
    const abort = new AbortController();
    let cancelled = false;
    const body = new ReadableStream<Uint8Array>({ cancel() { cancelled = true; } });
    const pending = readSseEvents(body, abort.signal).next();
    abort.abort();
    await expect(pending).rejects.toBeDefined();
    expect(cancelled).toBe(true);
  });
});
