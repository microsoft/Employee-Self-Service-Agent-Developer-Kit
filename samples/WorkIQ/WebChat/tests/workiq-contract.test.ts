import { describe, expect, it } from 'vitest';
import { ConversationSnapshots, parseAgents, parseCreatedConversation } from '../server/workiq-contract';
import { displayAgentName } from '../shared/contracts';
import { alpha, agents, beta, snapshot } from './fixtures';
import { cardFixture, sourceCardFixture } from './card-fixtures';

describe('WorkIQ REST contracts', () => {
  it('preserves opaque routing IDs and labels without inventing required metadata', () => {
    expect(parseAgents(agents)).toEqual(agents);
    expect(parseAgents([{ ...beta, extraMetadata: { arbitrary: true } }])).toEqual([beta]);
    expect(parseAgents([{ ...alpha, name: 'A different display name' }])).toHaveLength(1);
  });

  it('preserves valid descriptors with missing display metadata and labels them by their exact ID', () => {
    const agent = { ...alpha, name: '', provider: '' };
    expect(parseAgents([agent])).toEqual([{ agentId: agent.agentId, name: '', provider: '' }]);
    expect(displayAgentName(agent)).toBe(alpha.agentId);
  });

  it.each([{}, [{ agentId: 1, name: 'Example', provider: 'Publisher' }], [alpha, alpha]])(
    'rejects malformed or ambiguous catalogs: %j', value => {
      expect(() => parseAgents(value)).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    }
  );

  it('requires exact agent-bound creation and a nonempty opaque conversation ID', () => {
    expect(parseCreatedConversation({ id: 'opaque/id?not-a-guid', agentId: alpha.agentId }, alpha.agentId))
      .toBe('opaque/id?not-a-guid');
    expect(parseCreatedConversation({ id: ' opaque/id ', agentId: alpha.agentId }, alpha.agentId))
      .toBe(' opaque/id ');
    for (const value of [{}, { id: '' }, { id: ' ' }, { id: 'valid' }]) {
      expect(() => parseCreatedConversation(value, alpha.agentId)).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    }
    expect(() => parseCreatedConversation({ id: 'valid', agentId: beta.agentId }, alpha.agentId))
      .toThrow(expect.objectContaining({ code: 'conversation_mismatch' }));
  });

  it('replaces cumulative text and emits each unique citation once', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    expect(output.accept(snapshot('Part'))?.answer).toBe('Part');
    expect(output.accept(snapshot('Part'))).toBeUndefined();
    const full = snapshot('Partial answer');
    const cited = {
      ...full,
      messages: full.messages.map(message => ({
        ...message,
        attributions: [
          { providerDisplayName: 'Policy', seeMoreWebUrl: 'https://example.com/policy' },
          { providerDisplayName: 'Policy', seeMoreWebUrl: 'https://example.com/policy' }
        ],
        references: { one: { targetLink: 'https://example.com/policy' } }
      }))
    };
    const final = output.accept(cited);
    expect(final?.answer).toBe('Partial answer\n\n**Sources**\n- [Policy](<https://example.com/policy>)');
    expect(output.accept(cited)).toBeUndefined();
    expect(output.complete()).toEqual(final);
  });

  it('accepts documented null agent metadata on an already-bound conversation snapshot', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    expect(output.accept({ ...snapshot('Part'), agentId: null })?.answer).toBe('Part');
    expect(output.accept({ ...snapshot('Complete'), agentId: null })?.answer).toBe('Complete');
    expect(output.complete()).toEqual({ answer: 'Complete', conversationId: 'remote-conversation-1' });
    expect(() => output.accept({ ...snapshot('Wrong'), agentId: beta.agentId }))
      .toThrow(expect.objectContaining({ code: 'conversation_mismatch' }));
    expect(() => output.accept({ ...snapshot('Wrong', 'another-conversation'), agentId: null }))
      .toThrow(expect.objectContaining({ code: 'conversation_mismatch' }));
  });

  it('does not re-append prior turns or citations already rendered inline', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set(['old']));
    const value = snapshot('Follow-up [policy](https://example.com/policy)', 'remote-conversation-1', 'new');
    expect(output.accept({
      ...value,
      messages: [
        ...snapshot('Previous answer must not reappear', 'remote-conversation-1', 'old').messages,
        ...value.messages.map(message => ({
          ...message, references: { policy: { targetLink: 'https://example.com/policy', isCitedInResponse: true } }
        }))
      ]
    })?.answer).toBe('Follow-up [policy](https://example.com/policy)');
    expect([...output.messageIds]).toEqual(['old', 'new']);
  });

  it('excludes an exact leading prompt recap without dropping multi-message replies', () => {
    const question = 'What can you help me with?';
    const prompt = snapshot(question, 'remote-conversation-1', 'prompt-1');
    const output = new ConversationSnapshots(prompt.id, alpha.agentId, new Set(['old']), question);
    expect(output.accept(prompt)).toBeUndefined();
    expect(output.accept({
      ...prompt,
      messages: [
        ...snapshot('Previous answer', prompt.id, 'old').messages,
        ...prompt.messages,
        ...snapshot('First reply', prompt.id, 'reply-1').messages,
        ...snapshot('Second reply', prompt.id, 'reply-2').messages
      ]
    })?.answer).toBe('First reply\n\nSecond reply');
    expect(output.complete()).toEqual({ answer: 'First reply\n\nSecond reply', conversationId: prompt.id });
    expect([...output.messageIds]).toEqual(['old', 'prompt-1', 'reply-1', 'reply-2']);
  });

  it('retains a standalone answer identical to the question at completion', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set(), 'Hello');
    expect(output.accept(snapshot('Hello'))).toBeUndefined();
    expect(output.complete()).toEqual({ answer: 'Hello', conversationId: 'remote-conversation-1' });
  });

  it.each([
    { adaptiveCards: [cardFixture()] },
    { attributions: [{ providerDisplayName: 'Policy', seeMoreWebUrl: 'https://example.com/policy' }] },
    { references: { policy: { targetLink: 'https://example.com/policy' } } }
  ])('does not discard a matching answer carrying additional response content: %j', content => {
    const value = snapshot('Question');
    const output = new ConversationSnapshots(value.id, alpha.agentId, new Set(), 'Question');
    const result = output.accept({
      ...value, messages: [
        ...value.messages.map(message => ({ ...message, ...content })),
        ...snapshot('Explanation', value.id, 'reply-2').messages
      ]
    });
    expect(result?.answer).toMatch(/^Question\n\nExplanation/);
    expect(output.complete()).toEqual(result);
  });

  it('does not discard matching text in a later reply', () => {
    const value = snapshot('First reply');
    const output = new ConversationSnapshots(value.id, alpha.agentId, new Set(), 'Question');
    expect(output.accept({
      ...value, messages: [...value.messages, ...snapshot('Question', value.id, 'reply-2').messages]
    })?.answer).toBe('First reply\n\nQuestion');
  });

  it('does not interpret a prompt recap as an agent-authored source card', () => {
    const question = JSON.stringify(sourceCardFixture('User-provided example'));
    const prompt = snapshot(question, 'remote-conversation-1', 'prompt-1');
    const output = new ConversationSnapshots(prompt.id, alpha.agentId, new Set(), question);
    expect(output.accept(prompt)).toBeUndefined();
    output.accept({
      ...prompt, messages: [...prompt.messages, ...snapshot('Answer', prompt.id, 'reply-1').messages]
    });
    expect(output.complete()).toEqual({ answer: 'Answer', conversationId: prompt.id });
  });

  it('never appends executable citation URLs or unescaped citation labels', () => {
    const value = snapshot('Answer');
    const output = new ConversationSnapshots(value.id, alpha.agentId, new Set());
    const answer = output.accept({
      ...value,
      messages: value.messages.map(message => ({
        ...message,
        attributions: [
          { providerDisplayName: '[bad](javascript:alert(1))', seeMoreWebUrl: 'https://example.com/' },
          { providerDisplayName: 'Bad', seeMoreWebUrl: 'javascript:alert(1)' },
          { providerDisplayName: 'Bad', seeMoreWebUrl: 'https://user:password@example.com/' }
        ]
      }))
    })?.answer;
    expect(answer).toContain('\\[bad\\]\\(javascript:alert\\(1\\)\\)');
    expect(answer).not.toContain('](<javascript:');
    expect(answer).not.toContain('password');
  });

  it('does not present explicitly uncited references as answer sources', () => {
    const value = snapshot('Answer');
    const output = new ConversationSnapshots(value.id, alpha.agentId, new Set());
    expect(output.accept({
      ...value,
      messages: value.messages.map(message => ({
        ...message,
        references: { unused: { targetLink: 'https://example.com/unused', isCitedInResponse: false } }
      }))
    })?.answer).toBe('Answer');
  });

  it('accepts documented reference-map annotations without rendering them as sources', () => {
    const value = snapshot('Answer');
    const output = new ConversationSnapshots(value.id, alpha.agentId, new Set());
    const metadata = { '@odata.type': '#microsoft.graph.copilotConversationReferenceMap' };
    expect(output.accept({
      ...value,
      messages: value.messages.map(message => ({
        ...message,
        references: {
          ...metadata,
          policy: {
            '@odata.type': '#microsoft.graph.copilotConversationReference',
            targetLink: 'https://example.com/policy',
            isCitedInResponse: true
          }
        }
      }))
    })?.answer).toBe('Answer\n\n**Sources**\n- [Source policy](<https://example.com/policy>)');
    expect(output.accept({
      ...value, messages: value.messages.map(message => ({ ...message, references: metadata }))
    })?.answer).toBe('Answer');
    expect(output.complete()).toEqual({ answer: 'Answer', conversationId: value.id });
  });

  it.each([
    { '@odata.type': 1 },
    { '@odata.type': '#microsoft.graph.notAReferenceMap' },
    { policy: 'https://example.com/policy' },
    { policy: { targetLink: 1 } },
    { ['x'.repeat(513)]: { targetLink: 'https://example.com/policy' } }
  ])('still rejects malformed annotated reference maps: %j', references => {
    const value = snapshot('Answer');
    const output = new ConversationSnapshots(value.id, alpha.agentId, new Set());
    expect(() => output.accept({
      ...value,
      messages: value.messages.map(message => ({
        ...message, references: { '@odata.type': '#microsoft.graph.copilotConversationReferenceMap', ...references }
      }))
    })).toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });

  it.each([
    { error: true },
    { ...snapshot(), id: 'different-conversation' },
    { ...snapshot(), agentId: beta.agentId },
    { ...snapshot(), messages: [{ id: 'no-type', text: 'Untrusted' }] },
    { ...snapshot(), messages: [...snapshot().messages, ...snapshot().messages] }
  ])('fails closed on errors, drift, or mismatched identities: %j', value => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    expect(() => output.accept(value)).toThrow();
  });

  it('requires a usable final snapshot, including after partial output is removed', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    expect(() => output.complete()).toThrow();
    output.accept(snapshot('Partial'));
    output.accept({ ...snapshot(), messages: [] });
    expect(() => output.complete()).toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });

  it('keeps text for progressive output and a separate nonduplicated final card response', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    const value = snapshot('Text version');
    const card = cardFixture();
    const update = output.accept({
      ...value, messages: value.messages.map(message => ({ ...message, adaptiveCards: [card] }))
    });
    expect(update).toMatchObject({
      answer: 'Text version',
      cardResponse: { text: '', cards: [{ ...card, fallbackText: 'Text version' }] }
    });
    expect(output.complete()).toEqual(update);
  });

  it.each([undefined, null, ''])('accepts a card-only final response with text %j', text => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    const value = snapshot();
    expect(output.accept({
      ...value, messages: value.messages.map(message => ({ ...message, text, adaptiveCards: [cardFixture()] }))
    })).toBeUndefined();
    expect(output.complete()).toMatchObject({ answer: '', cardResponse: { text: '', cards: [expect.any(Object)] } });
  });

  it('retains authoritative card-only updates even when the text has not changed', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    const value = snapshot('Same text');
    const withCard = (title: string) => ({
      ...value, messages: value.messages.map(message => ({ ...message, adaptiveCards: [cardFixture(title)] }))
    });
    output.accept(withCard('First card'));
    expect(output.accept(withCard('Updated card'))).toBeUndefined();
    expect(JSON.stringify(output.complete().cardResponse)).toContain('Updated card');
    output.accept(value);
    expect(JSON.stringify(output.complete().cardResponse)).toContain('Updated card');
    output.accept({ ...value, messages: value.messages.map(message => ({ ...message, adaptiveCards: [] })) });
    expect(output.complete().cardResponse).toBeUndefined();
  });

  it.each(['serialized', 'structured'] as const)('normalizes %s source wrappers, preserving prose, citations, and native identity', surface => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set(['old']));
    const envelope = sourceCardFixture();
    const message = {
      ...snapshot().messages[0], id: 'source-card',
      ...(surface === 'serialized' ? { text: `Related information.\n\n${JSON.stringify(envelope)}` } : { text: 'Related information.', ...envelope }),
      references: { guide: { targetLink: 'https://example.com/source' } }
    };
    const value = { ...snapshot(), messages: [
      { ...message, id: 'old', text: JSON.stringify(sourceCardFixture('Previous card')) },
      message
    ] };
    const progress = output.accept(value);
    expect(progress?.answer).toBe('Related information.\n\n**Sources**\n- [Source guide](<https://example.com/source>)');
    expect(output.accept(value)).toBeUndefined();
    const result = output.complete();
    expect(result.conversationId).toBe('remote-conversation-1');
    expect(result.cardResponse?.text).toBe(progress?.answer);
    expect(result.cardResponse?.cards).toHaveLength(1);
    expect(JSON.stringify(result)).not.toMatch(/sourceAdaptiveCard|UNTRUSTED_SOURCE_METADATA|Previous card/);
    expect([...output.messageIds]).toEqual(['old', 'source-card']);
  });

  it('retains a complete source card across omitted fields and messages without repeating it', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    const value = snapshot(JSON.stringify(sourceCardFixture()));
    output.accept(value);
    output.accept(snapshot('Additional explanation'));
    expect(output.complete().cardResponse).toMatchObject({ text: 'Additional explanation', cards: [expect.any(Object)] });
    output.accept({ ...value, messages: [{ ...value.messages[0], id: 'next', text: 'Following message' }] });
    expect(output.complete().cardResponse?.cards).toHaveLength(1);
    expect(output.complete().cardResponse?.text).toContain('Following message');
  });

  it('does not promote unfinished source JSON or a previous complete card after a truncated replacement', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    const encoded = JSON.stringify(sourceCardFixture());
    expect(output.accept(snapshot(encoded.slice(0, -20)))).toBeUndefined();
    expect(() => output.complete()).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    output.accept(snapshot(encoded));
    expect(output.complete().cardResponse?.cards).toHaveLength(1);
    output.accept(snapshot(`Safe preface.\n\n${encoded.slice(0, -20)}`));
    expect(() => output.complete()).toThrow(expect.objectContaining({ code: 'malformed_response' }));
    output.accept(snapshot(encoded));
    expect(output.complete().cardResponse?.cards).toHaveLength(1);
  });

  it('keeps ordinary JSON and restores a non-card JSON prefix on finalization', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    expect(output.accept(snapshot('{"ordinary":'))).toBeUndefined();
    expect(output.complete()).toEqual({ answer: '{"ordinary":', conversationId: 'remote-conversation-1' });
    output.accept(snapshot('{"results":[{"value":1}]}'));
    expect(output.complete()).toEqual({ answer: '{"results":[{"value":1}]}', conversationId: 'remote-conversation-1' });
  });

  it('preserves non-card text and citations but excludes previous-turn cards', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set(['old']));
    const value = snapshot('Card text');
    output.accept({
      ...value,
      messages: [
        { ...value.messages[0], id: 'old', adaptiveCards: [cardFixture('Previous turn')] },
        { ...value.messages[0], adaptiveCards: [cardFixture()], attributions: [
          { providerDisplayName: 'Source', seeMoreWebUrl: 'https://example.com/source' }
        ] },
        { ...value.messages[0], id: 'extra', text: 'Additional explanation' }
      ]
    });
    const result = output.complete();
    expect(result.cardResponse?.cards).toHaveLength(1);
    expect(result.cardResponse?.text).toBe('Additional explanation\n\n**Sources**\n- [Source](<https://example.com/source>)');
    expect(JSON.stringify(result)).not.toContain('Previous turn');
  });

  it('rejects malformed card payloads instead of dropping them or returning an empty success', () => {
    const output = new ConversationSnapshots('remote-conversation-1', alpha.agentId, new Set());
    const value = snapshot('Fallback');
    expect(() => output.accept({
      ...value, messages: value.messages.map(message => ({ ...message, adaptiveCards: [{ type: 'AdaptiveCard' }] }))
    })).toThrow(expect.objectContaining({ code: 'malformed_response' }));
  });
});
