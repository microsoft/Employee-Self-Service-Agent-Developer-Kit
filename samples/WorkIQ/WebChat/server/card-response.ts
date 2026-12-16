import { isDeepStrictEqual } from 'node:util';
import { z } from 'zod';
import { ADAPTIVE_CARD_CONTENT_TYPE, adaptiveCardsSchema, type AdaptiveCardContent } from '../shared/adaptive-cards';
import { ResponseValidationError, schemaValidationError } from './workiq-diagnostics';

const MAX_SERIALIZED_SOURCE_CARD_LENGTH = 500_000;
const sourceCardSchema = z.preprocess((value, context) => {
  if (typeof value !== 'string') return value;
  if (value.length > MAX_SERIALIZED_SOURCE_CARD_LENGTH) {
    context.addIssue({
      code: 'too_big', origin: 'string', maximum: MAX_SERIALIZED_SOURCE_CARD_LENGTH, inclusive: true
    });
    return z.NEVER;
  }
  // Some source envelopes encode the attachment as a JSON string.
  try {
    const decoded: unknown = JSON.parse(value);
    return decoded;
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
    context.addIssue({ code: 'custom', message: 'Expected a JSON-encoded source card attachment' });
    return z.NEVER;
  }
}, z.object({
  contentType: z.literal(ADAPTIVE_CARD_CONTENT_TYPE),
  content: z.record(z.string(), z.unknown())
}));

const envelopeSchema = z.object({
  results: z.array(z.object({
    sourceAdaptiveCard: sourceCardSchema
  })).min(1).max(8)
});

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function isSourceCardEnvelope(value: unknown): boolean {
  if (!isRecord(value)) return false;
  const results = Array.isArray(value.results) ? value.results : [value.results];
  return results.some(result => isRecord(result) && Object.hasOwn(result, 'sourceAdaptiveCard'));
}

function fallbackText(card: AdaptiveCardContent): string {
  const text: string[] = [];
  const visit = (value: unknown) => {
    if (Array.isArray(value)) { value.forEach(visit); return; }
    if (!isRecord(value) || value.isVisible === false) return;
    if (value.type === 'TextBlock' && typeof value.text === 'string') text.push(value.text);
    for (const key of ['body', 'items', 'columns']) if (Array.isArray(value[key])) visit(value[key]);
  };
  visit(card);
  return text.join('\n\n');
}

function sourceCards(value: unknown): AdaptiveCardContent[] {
  if (!isSourceCardEnvelope(value)) return [];
  if (isRecord(value) && Array.isArray(value.results) && value.results.length > 8) {
    throw new ResponseValidationError({ stage: 'completion', reason: 'size_limit' });
  }
  const envelope = envelopeSchema.safeParse(value);
  if (!envelope.success) throw schemaValidationError('completion', envelope.error);
  const contents = envelope.data.results.map(({ sourceAdaptiveCard }) => sourceAdaptiveCard.content);
  const cards = adaptiveCardsSchema.safeParse(contents.map(content => ({
    // Versionless source fragments use the SDK's 1.0 default, not its latest schema.
    version: '1.0', ...content
  })));
  if (!cards.success) throw schemaValidationError('completion', cards.error);
  const withFallback = adaptiveCardsSchema.safeParse(cards.data.map((card, index) => {
    let normalized = card;
    const body = card.body;
    // Text-only source fragments can omit wrapping, hiding their details and links.
    if (!Object.hasOwn(contents[index]!, 'version') && Array.isArray(body) &&
        body.every((block): block is Record<string, unknown> => isRecord(block) && block.type === 'TextBlock')) {
      normalized = { ...card, body: body.map(block => ({ wrap: true, ...block })) };
    }
    return { ...normalized, fallbackText: card.fallbackText || fallbackText(card) };
  }));
  if (!withFallback.success) throw schemaValidationError('completion', withFallback.error);
  return withFallback.data;
}

export function mergeCards(...groups: AdaptiveCardContent[][]): AdaptiveCardContent[] {
  const cards: AdaptiveCardContent[] = [];
  for (const card of groups.flat()) {
    const { fallbackText: _fallback, ...content } = card;
    if (!cards.some(existing => {
      const { fallbackText: _existingFallback, ...existingContent } = existing;
      return isDeepStrictEqual(content, existingContent);
    })) cards.push(card);
  }
  const parsed = adaptiveCardsSchema.safeParse(cards);
  if (!parsed.success) throw schemaValidationError('completion', parsed.error);
  return parsed.data;
}

function objectEnd(text: string, start: number): number {
  let depth = 0;
  let quoted = false;
  let escaped = false;
  for (let index = start; index < text.length; index++) {
    const character = text[index];
    if (quoted) {
      if (escaped) escaped = false;
      else if (character === '\\') escaped = true;
      else if (character === '"') quoted = false;
    } else if (character === '"') quoted = true;
    else if (character === '{') depth++;
    else if (character === '}' && --depth === 0) return index + 1;
  }
  return -1;
}

function openingFence(text: string, start: number): number {
  const match = /(?:^|\n)([ \t]*```(?:json)?[ \t]*\r?\n[ \t]*)$/i.exec(text.slice(0, start));
  return match ? start - match[1]!.length : start;
}

function looksLikeSourceEnvelope(text: string): boolean {
  return /^\{\s*"results"\s*:/.test(text) && /"sourceAdaptiveCard"\s*:/.test(text);
}

export function normalizeCardResponse(text: string, structured?: unknown, final = true): {
  text: string; cards: AdaptiveCardContent[]; pending: boolean;
} {
  if (text.length > 2_000_000) throw new ResponseValidationError({ stage: 'completion', reason: 'size_limit' });
  let cards = sourceCards(structured);
  if (/^\s*(?:\[|\{)/.test(text)) {
    let value: unknown;
    let parsed = false;
    try { value = JSON.parse(text); parsed = true; } catch { /* A cumulative object or prose may follow. */ }
    if (parsed) {
      const decoded = sourceCards(value);
      return { text: decoded.length ? '' : text, cards: mergeCards(cards, decoded), pending: false };
    }
  }
  let cursor = 0;
  let copied = 0;
  let pending = false;
  const prose: string[] = [];
  while (cursor < text.length) {
    const start = text.indexOf('{', cursor);
    if (start < 0) break;
    const end = objectEnd(text, start);
    if (end < 0) {
      const tail = text.slice(start);
      if (final && looksLikeSourceEnvelope(tail)) {
        throw new ResponseValidationError({ stage: 'completion', reason: 'incomplete_frame' });
      }
      // Hold an unfinished JSON object until it can be distinguished from a card.
      if (!final && /^\{\s*(?:"|$)/.test(tail)) {
        prose.push(text.slice(copied, openingFence(text, start)));
        copied = text.length;
        pending = true;
      }
      break;
    }
    cursor = end;
    const candidate = text.slice(start, end);
    let value: unknown;
    try { value = JSON.parse(candidate); }
    catch {
      if (looksLikeSourceEnvelope(candidate)) {
        throw new ResponseValidationError({ stage: 'completion', reason: 'invalid_json' });
      }
      continue;
    }
    const decoded = sourceCards(value);
    if (!decoded.length) continue;
    cards = mergeCards(cards, decoded);
    const fenceStart = openingFence(text, start);
    const closing = /^[ \t]*\r?\n[ \t]*```(?=\s|$)/.exec(text.slice(end));
    const fenced = fenceStart !== start && closing;
    prose.push(text.slice(copied, fenced ? fenceStart : start));
    copied = fenced ? end + closing[0].length : end;
    cursor = copied;
  }
  prose.push(text.slice(copied));
  return { text: copied ? prose.join('').trim() : text, cards, pending };
}
