import { describe, expect, it, vi } from 'vitest';
import { normalizeCardResponse } from '../server/card-response';
import { cardFixture, serializedSourceCardFixture, sourceCardFixture, sourceTextFragmentFixture } from './card-fixtures';

describe('recognized source Adaptive Card envelopes', () => {
  it.each(['answer', 'structured', 'fenced'] as const)('normalizes the upstream string-valued sourceAdaptiveCard in %s', surface => {
    const source = serializedSourceCardFixture();
    const result = surface === 'structured' ? normalizeCardResponse('', source)
      : normalizeCardResponse(surface === 'answer' ? JSON.stringify(source) : `\`\`\`json\n${JSON.stringify(source)}\n\`\`\``);
    expect(result).toEqual(normalizeCardResponse('', sourceCardFixture()));
    expect(typeof source.results[0]!.sourceAdaptiveCard).toBe('string');
    expect(JSON.stringify(result)).not.toMatch(/sourceAdaptiveCard|UNTRUSTED_SOURCE_METADATA/);
  });

  it.each([false, true])('wraps text-only source fragments without changing their text or input (encoded=%s)', encoded => {
    const source = sourceTextFragmentFixture();
    const before = JSON.stringify(source);
    const envelope = encoded ? { results: source.results.map(result => ({
      ...result, sourceAdaptiveCard: JSON.stringify(result.sourceAdaptiveCard)
    })) } : source;
    const result = normalizeCardResponse(JSON.stringify(envelope));
    expect(result.cards[0]?.body).toEqual(source.results[0]!.sourceAdaptiveCard.content.body.map(block => ({
      ...block, wrap: true
    })));
    expect(result.cards[0]?.fallbackText).toBe(source.results[0]!.sourceAdaptiveCard.content.body.map(block => block.text).join('\n\n'));
    expect(JSON.stringify(source)).toBe(before);
    expect(result.text).toBe('');
  });

  it('preserves explicit wrapping and line limits in source fragments', () => {
    const source = sourceTextFragmentFixture();
    const attachment = source.results[0]!.sourceAdaptiveCard;
    const body = [
      { ...attachment.content.body[0], wrap: false, maxLines: 1 },
      { ...attachment.content.body[1], wrap: true, maxLines: 3 }
    ];
    const result = normalizeCardResponse('', { results: [{
      sourceAdaptiveCard: { ...attachment, content: { ...attachment.content, body } }
    }] });
    expect(result.cards[0]?.body).toEqual(body);
  });

  it.each(['versioned', 'mixed-body'] as const)('does not override authored %s source-card layout defaults', kind => {
    const attachment = sourceTextFragmentFixture().results[0]!.sourceAdaptiveCard;
    const content = kind === 'versioned' ? { ...attachment.content, version: '1.0' }
      : { ...attachment.content, body: [
        ...attachment.content.body, { type: 'Container', items: [{ type: 'TextBlock', text: 'Nested authored text' }] }
      ] };
    const result = normalizeCardResponse('', { results: [{ sourceAdaptiveCard: { ...attachment, content } }] });
    expect(result.cards[0]?.body).toEqual(content.body);
  });

  it('supports mixed object and JSON-string source cards without duplicates across representations', () => {
    const source = { results: [
      ...serializedSourceCardFixture('First card').results, ...sourceCardFixture('Second card').results
    ] };
    const result = normalizeCardResponse(JSON.stringify(source), {
      results: [...sourceCardFixture('First card').results, ...serializedSourceCardFixture('Second card').results]
    });
    expect(result.text).toBe('');
    expect(result.cards).toHaveLength(2);
    expect(result.cards.map(card => card.fallbackText?.split('\n')[0])).toEqual(['First card', 'Second card']);
  });

  it('holds escaped JSON-string card prefixes until the outer envelope completes', () => {
    const text = JSON.stringify(serializedSourceCardFixture('Example {ticket} "details"'));
    for (let length = 1; length < text.length; length++) {
      expect(normalizeCardResponse(text.slice(0, length), undefined, false)).toEqual({
        text: '', cards: [], pending: true
      });
    }
    expect(normalizeCardResponse(text).cards).toHaveLength(1);
    expect(() => normalizeCardResponse(text.slice(0, -20))).toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });

  it.each([
    'not JSON', '<script>untrusted()</script>', '{"content":', 'null', '42', '[]',
    JSON.stringify(cardFixture()),
    JSON.stringify({ ...sourceCardFixture().results[0]!.sourceAdaptiveCard, contentType: 'text/html' }),
    JSON.stringify(JSON.stringify(sourceCardFixture().results[0]!.sourceAdaptiveCard))
  ])('rejects malformed or unsupported encoded cards without recursive decoding: %#', sourceAdaptiveCard => {
    expect(() => normalizeCardResponse('', { results: [{ sourceAdaptiveCard }] }))
      .toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });

  it('bounds a serialized card field before JSON parsing and never includes its contents in diagnostics', () => {
    const source = { results: [{ sourceAdaptiveCard: `fixture-private-${' '.repeat(500_000)}` }] };
    const parse = vi.spyOn(JSON, 'parse');
    try {
      expect(() => normalizeCardResponse('', source)).toThrow(expect.objectContaining({
        code: 'malformed_response',
        validation: { stage: 'completion', reason: 'schema_mismatch', issues: [
          { code: 'too_big', path: ['results', '*', 'sourceAdaptiveCard'] }
        ] }
      }));
      expect(parse).not.toHaveBeenCalled();
    } finally {
      parse.mockRestore();
    }
  });

  it('still applies card JSON depth, size, version, and dangerous-key validation after decoding', () => {
    const attachment = sourceCardFixture().results[0]!.sourceAdaptiveCard;
    let nested: unknown = {};
    for (let depth = 0; depth < 25; depth++) nested = { child: nested };
    for (const content of [
      { type: 'AdaptiveCard', version: null },
      { type: 'AdaptiveCard', body: [{ type: 'TextBlock', text: 'x'.repeat(256_001) }] },
      { type: 'AdaptiveCard', nested },
      JSON.parse('{"type":"AdaptiveCard","body":[{"__proto__":{"unsafe":true}}]}')
    ]) {
      expect(() => normalizeCardResponse('', { results: [{
        sourceAdaptiveCard: JSON.stringify({ ...attachment, content })
      }] })).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    }
  });

  it.each(['serialized', 'structured'] as const)('normalizes a %s versionless source card without its metadata', surface => {
    const source = sourceCardFixture();
    const result = surface === 'serialized'
      ? normalizeCardResponse(JSON.stringify(source))
      : normalizeCardResponse('', source);
    expect(result).toEqual({
      text: '', pending: false, cards: [{
        ...source.results[0]!.sourceAdaptiveCard.content, version: '1.0',
        body: source.results[0]!.sourceAdaptiveCard.content.body.map(block => ({ wrap: true, ...block })),
        fallbackText: 'Example request\n\n**Status:** In progress\n\n[Open request](https://example.com/requests/demo)'
      }]
    });
    expect(JSON.stringify(result)).not.toContain('UNTRUSTED_SOURCE_METADATA');
    expect(source.results[0]!.sourceAdaptiveCard.content).not.toHaveProperty('version');
  });

  it('keeps explicit versions and card content unchanged, including unsupported versions for the renderer fallback', () => {
    const source = sourceCardFixture();
    const result = normalizeCardResponse('', { results: [{
      sourceAdaptiveCard: { ...source.results[0]!.sourceAdaptiveCard, content: { ...cardFixture(), version: '99.0' } }
    }] });
    expect(result.cards[0]).toMatchObject({ ...cardFixture(), version: '99.0' });
    expect(result.cards[0]?.fallbackText).toContain('Example request summary');
  });

  it('preserves mixed Markdown prose and multiple fenced or unfenced cards without their envelopes', () => {
    const first = JSON.stringify(sourceCardFixture('First {example} "request"'));
    const second = JSON.stringify(sourceCardFixture('Second request'));
    const result = normalizeCardResponse(`Intro [source](https://example.com/source).\n\n\`\`\`json\n${first}\n\`\`\`\n\nMore details.\n\n${second}\n\nEnd.`);
    expect(result.cards).toHaveLength(2);
    expect(result.text).toContain('Intro [source](https://example.com/source).');
    expect(result.text).toContain('More details.');
    expect(result.text).toContain('End.');
    expect(result.text).not.toMatch(/sourceAdaptiveCard|results|```|UNTRUSTED_SOURCE_METADATA/);
  });

  it('deduplicates the same card provided in both text and structured results', () => {
    const source = sourceCardFixture();
    expect(normalizeCardResponse(JSON.stringify(source), source).cards).toHaveLength(1);
    expect(normalizeCardResponse('Related information.', source).text).toBe('Related information.');
  });

  it.each([
    'An ordinary answer with {braces}.',
    '{"results":[{"value":1}]}',
    '{"sourceAdaptiveCard":"just a field"}',
    '{"results":[{"value":',
    JSON.stringify({ example: sourceCardFixture() }),
    JSON.stringify([sourceCardFixture()]),
    JSON.stringify(cardFixture())
  ])('leaves unrelated text and JSON untouched: %#', text => {
    expect(normalizeCardResponse(text)).toEqual({ text, cards: [], pending: false });
  });

  it('holds every unfinished prefix of the captured wrapper, then emits just the completed card', () => {
    const text = JSON.stringify(sourceCardFixture());
    for (let length = 1; length < text.length; length++) {
      expect(normalizeCardResponse(text.slice(0, length), undefined, false)).toEqual({
        text: '', cards: [], pending: true
      });
    }
    expect(normalizeCardResponse(text, undefined, false)).toMatchObject({ text: '', pending: false });
    expect(normalizeCardResponse(text).cards).toHaveLength(1);
  });

  it('restores ordinary JSON at completion after holding its ambiguous prefix', () => {
    expect(normalizeCardResponse('{"ordinary":', undefined, false)).toMatchObject({ text: '', pending: true });
    expect(normalizeCardResponse('{"ordinary":1}')).toEqual({ text: '{"ordinary":1}', cards: [], pending: false });
    expect(normalizeCardResponse('{"ordinary":')).toEqual({ text: '{"ordinary":', cards: [], pending: false });
  });

  it('keeps safe prose and a completed card while another is pending, but fails a truncated final envelope', () => {
    const text = `Intro.\n\n${JSON.stringify(sourceCardFixture('Complete card'))}\n\n\`\`\`json\n${JSON.stringify(sourceCardFixture()).slice(0, -20)}`;
    const partial = normalizeCardResponse(text, undefined, false);
    expect(partial).toMatchObject({ text: 'Intro.', pending: true });
    expect(partial.cards).toHaveLength(1);
    expect(() => normalizeCardResponse(text)).toThrow(expect.objectContaining({
      code: 'malformed_response', validation: { stage: 'completion', reason: 'incomplete_frame' }
    }));
  });

  it.each([
    { results: [{ sourceAdaptiveCard: {} }] },
    { results: [{ sourceAdaptiveCard: { contentType: 'text/html', content: { type: 'AdaptiveCard' } } }] },
    { results: [{ sourceAdaptiveCard: { ...sourceCardFixture().results[0]!.sourceAdaptiveCard, content: { type: 'Other' } } }] },
    { results: [{ sourceAdaptiveCard: { ...sourceCardFixture().results[0]!.sourceAdaptiveCard, content: { type: 'AdaptiveCard', version: null } } }] },
    { results: [...sourceCardFixture().results, { text: 'Unrecognized result must not silently disappear' }] },
    { results: sourceCardFixture().results[0] },
    { results: Array.from({ length: 9 }, () => sourceCardFixture().results[0]) },
    { results: [{ sourceAdaptiveCard: { ...sourceCardFixture().results[0]!.sourceAdaptiveCard, content: {
      type: 'AdaptiveCard', body: [{ type: 'TextBlock', text: 'x'.repeat(256_001) }]
    } } }] },
    { results: [{ sourceAdaptiveCard: { ...sourceCardFixture().results[0]!.sourceAdaptiveCard, content: JSON.parse(
      '{"type":"AdaptiveCard","body":[{"constructor":{"danger":true}}]}'
    ) } }] }
  ])('rejects malformed or excessive recognized payloads explicitly: %#', source => {
    for (const normalize of [() => normalizeCardResponse('', source), () => normalizeCardResponse(JSON.stringify(source))]) {
      expect(normalize).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    }
  });

  it('rejects invalid JSON in a recognized wrapper without showing its raw contents', () => {
    expect(() => normalizeCardResponse('{"results":[{"sourceAdaptiveCard":invalid}]}'))
      .toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });

  it('enforces aggregate card and text bounds across separate envelopes', () => {
    const text = Array.from({ length: 9 }, (_, index) => JSON.stringify(sourceCardFixture(`Card ${index}`))).join('\n\n');
    expect(() => normalizeCardResponse(text)).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    expect(() => normalizeCardResponse('x'.repeat(2_000_001))).toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });
});
