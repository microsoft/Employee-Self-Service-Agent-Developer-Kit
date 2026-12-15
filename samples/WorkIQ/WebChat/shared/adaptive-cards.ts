import { z } from 'zod';

export const ADAPTIVE_CARD_CONTENT_TYPE = 'application/vnd.microsoft.card.adaptive';
const MAX_CARD_LENGTH = 256_000;
const MAX_CARDS_LENGTH = 500_000;

function boundedJson(value: unknown): boolean {
  const pending = [{ value, depth: 0 }];
  const seen = new Set<object>();
  let nodes = 0;
  while (pending.length) {
    const entry = pending.pop()!;
    if (++nodes > 2000 || entry.depth > 20) return false;
    const item = entry.value;
    if (item === null || typeof item === 'boolean') continue;
    if (typeof item === 'string') {
      if (item.length > MAX_CARD_LENGTH) return false;
      continue;
    }
    if (typeof item === 'number') {
      if (!Number.isFinite(item)) return false;
      continue;
    }
    if (typeof item !== 'object' || seen.has(item)) return false;
    seen.add(item);
    if (!Array.isArray(item) && Object.getPrototypeOf(item) !== Object.prototype && Object.getPrototypeOf(item) !== null) {
      return false;
    }
    for (const [key, child] of Object.entries(item)) {
      if (['__proto__', 'prototype', 'constructor'].includes(key)) return false;
      if (pending.length >= 2000) return false;
      pending.push({ value: child, depth: entry.depth + 1 });
    }
  }
  return JSON.stringify(value).length <= MAX_CARD_LENGTH;
}

export const adaptiveCardSchema = z.object({
  type: z.literal('AdaptiveCard'),
  version: z.string().regex(/^\d{1,2}\.\d{1,2}$/),
  fallbackText: z.string().nullish()
}).catchall(z.unknown()).refine(boundedJson, 'Adaptive Card exceeds the supported JSON limits');
export type AdaptiveCardContent = z.infer<typeof adaptiveCardSchema>;

function boundedCards(cards: AdaptiveCardContent[]): boolean {
  return cards.every(boundedJson) && JSON.stringify(cards).length <= MAX_CARDS_LENGTH;
}

export const adaptiveCardsSchema = z.array(adaptiveCardSchema).max(8)
  .refine(boundedCards, 'Adaptive Cards exceed the response limit');

export const cardAttachmentSchema = z.object({
  contentType: z.literal(ADAPTIVE_CARD_CONTENT_TYPE),
  content: adaptiveCardSchema
});
export const cardAttachmentsSchema = z.array(cardAttachmentSchema).max(8)
  .refine(cards => boundedCards(cards.map(card => card.content)),
    'Adaptive Cards exceed the response limit');

export function safeCardLink(value: string | undefined | null): string | undefined {
  if (!value || !URL.canParse(value)) return undefined;
  const url = new URL(value);
  return url.protocol === 'https:' && !url.username && !url.password ? url.href : undefined;
}

export function isInlineCardImage(value: string | undefined): boolean {
  return Boolean(value && value.length <= MAX_CARD_LENGTH &&
    /^data:image\/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(value));
}
