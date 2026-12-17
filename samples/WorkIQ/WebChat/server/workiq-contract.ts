import { z } from 'zod';
import { agentSchema, type Agent } from '../shared/contracts';
import { adaptiveCardsSchema, type AdaptiveCardContent } from '../shared/adaptive-cards';
import { BridgeError } from '../shared/errors';
import { ResponseValidationError, schemaValidationError } from './workiq-diagnostics';
import { isSourceCardEnvelope, mergeCards, normalizeCardResponse } from './card-response';

export type ChatInput = { question: string; agentId: string; conversationId: string; timeZone?: string };
export type ChatOutput = {
  answer: string;
  conversationId: string;
  cardResponse?: { text: string; cards: AdaptiveCardContent[] };
};
export type OnAnswer = (answer: ChatOutput) => void | Promise<void>;

export function parseAgents(value: unknown): Agent[] {
  const parsed = z.array(agentSchema).max(1000).safeParse(value);
  if (!parsed.success) throw schemaValidationError('agent_catalog', parsed.error);
  if (new Set(parsed.data.map(agent => agent.agentId)).size !== parsed.data.length) {
    throw new ResponseValidationError({ stage: 'agent_catalog', reason: 'duplicate_ids' });
  }
  return parsed.data;
}

export function parseCreatedConversation(value: unknown, selectedAgentId: string): string {
  const parsed = z.object({
    id: z.string().min(1).max(4096).refine(value => Boolean(value.trim())),
    agentId: z.string().min(1).max(4096)
  }).safeParse(value);
  if (!parsed.success) throw schemaValidationError('conversation_creation', parsed.error);
  if (parsed.data.agentId !== selectedAgentId) {
    throw new ResponseValidationError({ stage: 'conversation_creation', reason: 'identity_mismatch' }, 'conversation_mismatch');
  }
  return parsed.data.id;
}

const snapshotSchema = z.object({
  id: z.string().min(1).max(4096),
  agentId: z.string().nullish(),
  messages: z.array(z.object({
    '@odata.type': z.string(),
    id: z.string().min(1).max(4096),
    text: z.string().max(2_000_000).nullish(),
    adaptiveCards: adaptiveCardsSchema.nullish(),
    results: z.unknown().optional(),
    attributions: z.array(z.object({
      providerDisplayName: z.string().max(4096).optional(),
      seeMoreWebUrl: z.string().max(16_384).optional()
    })).max(1000).nullish(),
    references: z.looseObject({
      '@odata.type': z.literal('#microsoft.graph.copilotConversationReferenceMap').optional()
    }).transform(({ '@odata.type': _type, ...references }) => references).pipe(z.record(z.string().max(512), z.object({
      targetLink: z.string().max(16_384).nullish(),
      isCitedInResponse: z.boolean().nullish()
    }))).nullish()
  }).refine(message => message.text != null || Boolean(message.adaptiveCards?.length) || isSourceCardEnvelope(message), 'Expected text or cards')
    .transform(message => ({ ...message, text: message.text ?? '' }))).max(4096)
});

type SnapshotMessage = z.infer<typeof snapshotSchema>['messages'][number];
type NormalizedMessage = {
  source: SnapshotMessage; answer: string; text: string; cards: AdaptiveCardContent[]; standard: boolean;
};

export class ConversationSnapshots {
  private latest?: ChatOutput;
  private receivedSnapshot = false;
  private current: SnapshotMessage[] = [];
  private readonly cardMessages = new Map<string, NormalizedMessage>();
  readonly messageIds: Set<string>;

  constructor(
    private readonly conversationId: string,
    private readonly agentId: string,
    private readonly previousMessageIds: ReadonlySet<string>,
    private readonly question?: string
  ) {
    this.messageIds = new Set(previousMessageIds);
  }

  accept(value: unknown): ChatOutput | undefined {
    if (typeof value === 'object' && value !== null && 'error' in value && value.error) {
      throw new BridgeError('workiq_error');
    }
    const parsed = snapshotSchema.safeParse(value);
    if (!parsed.success) throw schemaValidationError('snapshot', parsed.error);
    const snapshot = parsed.data;
    if (snapshot.id !== this.conversationId || (snapshot.agentId != null && snapshot.agentId !== this.agentId)) {
      throw new ResponseValidationError({ stage: 'snapshot', reason: 'identity_mismatch' }, 'conversation_mismatch');
    }
    if (new Set(snapshot.messages.map(message => message.id)).size !== snapshot.messages.length) {
      throw new ResponseValidationError({ stage: 'snapshot', reason: 'duplicate_ids' });
    }
    const responses = snapshot.messages.filter(message =>
      message['@odata.type'] === '#microsoft.graph.copilotConversationResponseMessage');
    this.current = responses.filter(message => !this.previousMessageIds.has(message.id));
    for (const message of responses) this.messageIds.add(message.id);
    if (this.messageIds.size > 4096) throw new BridgeError('limit_reached');
    this.receivedSnapshot = true;

    // ResponseMessage also represents prompt recaps. Exclude only an exact,
    // plain leading match when a separate reply exists; keep standalone replies.
    const first = this.current[0];
    const prompt = first && first.text === this.question && !first.adaptiveCards?.length &&
      first.results == null && !first.attributions?.length && !Object.keys(first.references ?? {}).length &&
      !this.cardMessages.has(first.id) ? first : undefined;
    if (prompt) {
      if (this.current.length === 1) return undefined;
      this.current = this.current.slice(1);
    }

    const result = this.normalize(false);
    const changed = result.answer !== this.latest?.answer;
    this.latest = result;
    return changed && result.answer.trim() ? result : undefined;
  }

  private normalize(final: boolean): ChatOutput {
    const normalized = new Map<string, NormalizedMessage>();
    for (const message of this.current) {
      const wrapped = normalizeCardResponse(message.text, message, final);
      const standard = message.adaptiveCards ?? [];
      const cards = mergeCards(wrapped.cards, standard.map(card => ({
        ...card, fallbackText: card.fallbackText || wrapped.text
      })));
      let entry: NormalizedMessage = {
        source: message, answer: wrapped.text,
        text: standard.length && !wrapped.cards.length ? '' : wrapped.text,
        cards, standard: Boolean(standard.length)
      };
      const previous = this.cardMessages.get(message.id);
      if (!cards.length && message.adaptiveCards == null && previous) {
        entry = {
          ...previous, answer: wrapped.text, text: previous.standard ? '' : wrapped.text,
          source: { ...message, attributions: message.attributions ?? previous.source.attributions,
            references: message.references ?? previous.source.references }
        };
      }
      if (entry.cards.length) this.cardMessages.set(message.id, entry);
      else this.cardMessages.delete(message.id);
      normalized.set(message.id, entry);
    }
    for (const [id, entry] of this.cardMessages) if (!normalized.has(id)) normalized.set(id, entry);
    const current = [...this.messageIds].flatMap(id => normalized.has(id) ? [normalized.get(id)!] : []);
    const text = current.map(message => message.answer).filter(Boolean).join('\n\n');
    const cards = adaptiveCardsSchema.safeParse(current.flatMap(message => message.cards));
    if (!cards.success) throw schemaValidationError('snapshot', cards.error);
    const sources = new Map<string, string>();
    for (const { source: message } of current) {
      for (const attribution of message.attributions ?? []) {
        const url = safeWebUrl(attribution.seeMoreWebUrl);
        if (url) sources.set(url, attribution.providerDisplayName?.trim() || 'Source');
      }
      for (const [key, reference] of Object.entries(message.references ?? {})) {
        if (reference.isCitedInResponse === false) continue;
        const url = safeWebUrl(reference.targetLink);
        if (url && !sources.has(url)) sources.set(url, `Source ${key}`);
      }
    }
    const withSources = (body: string): string => {
      const links = [...sources].filter(([url]) => !body.includes(url))
        .map(([url, title]) => `- [${escapeMarkdown(title)}](<${url}>)`);
      return body + (links.length ? `${body ? '\n\n' : ''}**Sources**\n${links.join('\n')}` : '');
    };
    const answer = text.trim() ? withSources(text) : '';
    const cardResponse = cards.data.length ? {
      text: withSources(current.map(message => message.text).filter(Boolean).join('\n\n')),
      cards: cards.data
    } : undefined;
    if (answer.length > 2_000_000 || (cardResponse && cardResponse.text.length > 2_000_000)) {
      throw new ResponseValidationError({ stage: 'snapshot', reason: 'size_limit' });
    }
    return { answer, conversationId: this.conversationId, ...(cardResponse ? { cardResponse } : {}) };
  }

  complete(): ChatOutput {
    const result = this.receivedSnapshot && this.normalize(true);
    if (!result || (!result.answer.trim() && !result.cardResponse?.cards.length)) {
      throw new ResponseValidationError({ stage: 'completion', reason: 'empty_answer' });
    }
    return result;
  }
}

function safeWebUrl(value: string | null | undefined): string | undefined {
  if (!value || !URL.canParse(value)) return undefined;
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return undefined;
  return url.href.replace(/</g, '%3C').replace(/>/g, '%3E');
}

function escapeMarkdown(value: string): string {
  return value.replace(/[\r\n\t]/g, ' ').replace(/[\\`*_[\]{}()<>!|]/g, '\\$&');
}
