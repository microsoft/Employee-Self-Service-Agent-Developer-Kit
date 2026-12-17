import { describe, expect, it } from 'vitest';
import {
  ADAPTIVE_CARD_CONTENT_TYPE, adaptiveCardSchema, adaptiveCardsSchema, isInlineCardImage, safeCardLink
} from '../shared/adaptive-cards';
import { messageSchema, outgoingMessageSchema } from '../shared/contracts';
import { cardFixture } from './card-fixtures';
import { outgoing, replyMessage } from './fixtures';

describe('bounded Adaptive Card contracts', () => {
  it('preserves card JSON including standard nested layout and local actions', () => {
    const card = cardFixture();
    expect(adaptiveCardSchema.parse(card)).toEqual(card);
  });

  it('allows card-only bot replies but not empty messages, user cards, or card submissions', () => {
    const activity = {
      ...replyMessage(), text: '',
      attachments: [{ contentType: ADAPTIVE_CARD_CONTENT_TYPE, content: cardFixture() }]
    };
    expect(messageSchema.parse(activity)).toEqual(activity);
    expect(messageSchema.safeParse({ ...activity, attachments: [] }).success).toBe(false);
    expect(messageSchema.safeParse({ ...activity, from: { ...activity.from, role: 'user' } }).success).toBe(false);
    expect(outgoingMessageSchema.safeParse({ ...outgoing(), value: { submit: true } }).success).toBe(false);
    expect(outgoingMessageSchema.safeParse({ ...outgoing(), attachments: activity.attachments }).success).toBe(false);
  });

  it.each([
    {}, { ...cardFixture(), type: 'Other' }, { ...cardFixture(), version: 1.5 },
    { ...cardFixture(), version: 'not-a-version' }, { ...cardFixture(), extra: () => 'not JSON' },
    { ...cardFixture(), body: [{ type: 'TextBlock', text: 'x'.repeat(256_001) }] },
    { ...cardFixture(), body: Array.from({ length: 2001 }, () => null) },
    JSON.parse('{"type":"AdaptiveCard","version":"1.5","body":[{"__proto__":{"danger":true}}]}')
  ])('rejects malformed or oversized card input %#', card => {
    expect(adaptiveCardSchema.safeParse(card).success).toBe(false);
  });

  it('rejects excessive depth and cycles before the renderer sees them', () => {
    let nested: unknown = {};
    for (let depth = 0; depth < 25; depth++) nested = { child: nested };
    expect(adaptiveCardSchema.safeParse({ ...cardFixture(), nested }).success).toBe(false);
    const cycle: Record<string, unknown> = {};
    cycle.self = cycle;
    expect(adaptiveCardSchema.safeParse({ ...cardFixture(), cycle }).success).toBe(false);
    expect(adaptiveCardsSchema.safeParse([{ ...cardFixture(), cycle }]).success).toBe(false);
    expect(adaptiveCardsSchema.safeParse([{ ...cardFixture(), nested }]).success).toBe(false);
  });

  it('bounds the total card count and serialized payload across a response', () => {
    expect(adaptiveCardsSchema.safeParse(Array.from({ length: 9 }, () => cardFixture())).success).toBe(false);
    const card = { ...cardFixture(), fallbackText: 'x'.repeat(180_000) };
    expect(adaptiveCardSchema.safeParse(card).success).toBe(true);
    expect(adaptiveCardsSchema.safeParse([card, { ...card }, { ...card }]).success).toBe(false);
  });

  it('allows explicit HTTPS links, never script, local, credential-bearing, or relative targets', () => {
    expect(safeCardLink('https://example.com/policy#section')).toBe('https://example.com/policy#section');
    for (const url of ['javascript:alert(1)', 'data:text/html,example', 'file:///C:/example', '/api/auth/start',
      '//example.com/', 'http://example.com/', 'https://user:password@example.com/', 'not a URL']) {
      expect(safeCardLink(url)).toBeUndefined();
    }
  });

  it('allows bounded inline raster images without allowing remote or executable media', () => {
    expect(isInlineCardImage('data:image/png;base64,iVBORw0KGgo=')).toBe(true);
    for (const value of ['https://example.com/pixel', 'data:image/svg+xml;base64,PHN2Zz4=',
      'data:text/html;base64,PHNjcmlwdD4=', 'blob:http://127.0.0.1/image']) {
      expect(isInlineCardImage(value)).toBe(false);
    }
  });
});
