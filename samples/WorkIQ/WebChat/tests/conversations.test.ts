import { afterEach, describe, expect, it, vi } from 'vitest';
import { Conversations } from '../server/conversations';
import { BridgeError } from '../shared/errors';
import { alpha, beta, deferred, FakeAuth, FakeWorkiq, outgoing } from './fixtures';
import { cardFixture } from './card-fixtures';

const stores: Conversations[] = [];
afterEach(async () => { await Promise.all(stores.splice(0).map(store => store.close())); });

function setup(now: () => number = Date.now) {
  const services: { workiq: FakeWorkiq; auth: FakeAuth }[] = [];
  const store = new Conversations(() => {
    const next = { workiq: new FakeWorkiq(), auth: new FakeAuth() };
    services.push(next);
    return next;
  }, now);
  stores.push(store);
  const session = store.createSession();
  const { workiq, auth } = services[0]!;
  const chat = store.newChat(session.clientToken, alpha.agentId, 1);
  return { workiq, auth, services, store, session, chat };
}

describe('isolated conversation state', () => {
  it('streams text but emits Adaptive Card attachments only on successful completion', async () => {
    const { store, workiq, session, chat } = setup();
    const card = cardFixture();
    const progress = vi.fn();
    workiq.chatOverStream.mockImplementationOnce(async (input, _signal, onAnswer) => {
      const result = {
        answer: 'Streaming text', conversationId: input.conversationId!,
        cardResponse: { text: '', cards: [card] }
      };
      await onAnswer?.(result);
      return result;
    });
    const turn = store.startTurn(session.clientToken, chat.id, { activity: outgoing() }, progress);
    const reply = await turn.completion;
    expect(progress).toHaveBeenCalledOnce();
    expect(progress.mock.calls[0]?.[0]).toMatchObject({ text: 'Streaming text' });
    expect(progress.mock.calls[0]?.[0]).not.toHaveProperty('attachments');
    expect(reply).toMatchObject({
      text: '', replyToId: turn.accepted.id,
      attachments: [{ contentType: 'application/vnd.microsoft.card.adaptive', content: card }]
    });
  });

  it('cancels output on session release without leaking it into a fresh page', async () => {
    const { store, session, workiq, chat } = setup();
    const delayed = deferred<{ answer: string; conversationId: string }>();
    workiq.chatOverStream.mockReturnValueOnce(delayed.promise);
    const turn = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    await vi.waitFor(() => expect(workiq.chatOverStream).toHaveBeenCalledOnce());
    await store.release(session.clientToken);
    expect(turn.signal.aborted).toBe(true);
    const rejected = expect(turn.completion).rejects.toMatchObject({ code: 'chat_replaced' });
    delayed.resolve({ answer: 'Must not leak', conversationId: 'remote-conversation-1' });
    await rejected;
    const fresh = store.createSession();
    expect(store.services(fresh.clientToken).auth.status()).toEqual({ phase: 'signed_out' });
    expect(store.newChat(fresh.clientToken, alpha.agentId, 1).id).not.toBe(chat.id);
  });

  it('creates agent-bound metadata before the first streamed turn and keeps every turn in that native conversation', async () => {
    const { store, workiq, session, chat } = setup();
    expect(workiq.createConversation).not.toHaveBeenCalled();
    workiq.chatOverStream.mockResolvedValueOnce({ answer: 'First answer', conversationId: 'remote-conversation-1' });
    workiq.chatOverStream.mockResolvedValueOnce({ answer: 'Second answer', conversationId: 'remote-conversation-1' });
    const first = store.startTurn(session.clientToken, chat.id, { activity: outgoing('c1', 'First') });
    expect(first.accepted).toMatchObject({ from: { role: 'user' }, channelData: { clientActivityID: 'c1' } });
    expect(await first.completion).toMatchObject({
      text: 'First answer', textFormat: 'markdown', replyToId: first.accepted.id,
      channelData: { nativeConversationId: 'remote-conversation-1' }
    });
    await store.startTurn(session.clientToken, chat.id, { activity: outgoing('c2', 'Next') }).completion;
    await store.startTurn(session.clientToken, chat.id, { activity: outgoing('c3', 'Again') }).completion;
    expect(workiq.chatOverStream.mock.calls.map(([input]) => input)).toEqual([
      { question: 'First', agentId: alpha.agentId, conversationId: 'remote-conversation-1' },
      { question: 'Next', agentId: alpha.agentId, conversationId: 'remote-conversation-1' },
      { question: 'Again', agentId: alpha.agentId, conversationId: 'remote-conversation-1' }
    ]);
    expect(workiq.createConversation).toHaveBeenCalledTimes(1);
    expect(workiq.createConversation.mock.calls[0]?.[0]).toBe(alpha.agentId);
  });

  it.each([alpha.agentId, beta.agentId])('resets remote continuity on new chat with %s', async agentId => {
    const { store, workiq, session, chat } = setup();
    await store.startTurn(session.clientToken, chat.id, { activity: outgoing() }).completion;
    const replacement = store.newChat(session.clientToken, agentId, 2);
    await store.startTurn(session.clientToken, replacement.id, { activity: outgoing() }).completion;
    expect(workiq.chatOverStream.mock.lastCall?.[0]).toEqual({ question: 'Hello', agentId, conversationId: 'remote-conversation-2' });
    expect(workiq.createConversation.mock.calls.map(([id]) => id)).toEqual([alpha.agentId, agentId]);
  });

  it('discards late responses from replaced chats even if the upstream ignores cancellation', async () => {
    const { store, workiq, session, chat } = setup();
    const delayed = deferred<{ answer: string; conversationId: string }>();
    workiq.chatOverStream.mockReturnValueOnce(delayed.promise);
    const old = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    await vi.waitFor(() => expect(workiq.chatOverStream).toHaveBeenCalledOnce());
    const oldSignal = workiq.chatOverStream.mock.calls[0]![1];
    const replacement = store.newChat(session.clientToken, beta.agentId, 2);
    expect(oldSignal.aborted).toBe(true);
    const rejected = expect(old.completion).rejects.toMatchObject({ code: 'chat_replaced' });
    delayed.resolve({ answer: 'Late old answer', conversationId: 'must-not-leak' });
    await rejected;
    await store.startTurn(session.clientToken, replacement.id, { activity: outgoing() }).completion;
    expect(workiq.chatOverStream.mock.lastCall?.[0]).toEqual({ question: 'Hello', agentId: beta.agentId, conversationId: 'remote-conversation-2' });
  });

  it('rejects out-of-order chat creation instead of resurrecting the previous selection', async () => {
    const { store, session } = setup();
    const latest = store.newChat(session.clientToken, beta.agentId, 3);
    expect(() => store.newChat(session.clientToken, alpha.agentId, 2)).toThrow(expect.objectContaining({ code: 'chat_replaced' }));
    const turn = store.startTurn(session.clientToken, latest.id, { activity: outgoing() });
    expect(turn.accepted.conversation.id).toBe(latest.id);
    await turn.completion;
  });

  it('blocks overlapping sends and duplicate client activity IDs', async () => {
    const { store, workiq, session, chat } = setup();
    const delayed = deferred<{ answer: string; conversationId: string }>();
    workiq.chatOverStream.mockReturnValueOnce(delayed.promise);
    const first = store.startTurn(session.clientToken, chat.id, { activity: outgoing('c1') });
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing('c2') }))
      .toThrow(expect.objectContaining({ code: 'busy' }));
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing('c1') }))
      .toThrow(expect.objectContaining({ code: 'duplicate_activity' }));
    delayed.resolve({ answer: 'Done', conversationId: 'remote-conversation-1' });
    await first.completion;
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing('c1') })).toThrow();
    expect(workiq.chatOverStream).toHaveBeenCalledTimes(1);
  });

  it('isolates simultaneous tabs, including new chat in only one tab', async () => {
    const { store, workiq, session, chat, services } = setup();
    const second = store.createSession();
    const secondChat = store.newChat(second.clientToken, beta.agentId, 1);
    expect(() => store.startTurn(second.clientToken, chat.id, { activity: outgoing() })).toThrow();
    await store.startTurn(second.clientToken, secondChat.id, { activity: outgoing() }).completion;
    store.newChat(session.clientToken, alpha.agentId, 2);
    await store.startTurn(second.clientToken, secondChat.id, { activity: outgoing('follow-up') }).completion;
    expect(services[1]!.workiq.chatOverStream.mock.lastCall?.[0]).toHaveProperty('conversationId', 'remote-conversation-1');
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
  });

  it('requires a new chat after uncertain failure and never auto-retries', async () => {
    const { store, workiq, session, chat } = setup();
    workiq.chatOverStream.mockRejectedValueOnce(new BridgeError('timeout'));
    await expect(store.startTurn(session.clientToken, chat.id, { activity: outgoing() }).completion)
      .rejects.toMatchObject({ code: 'timeout', needsNewChat: true });
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing('again') }))
      .toThrow(expect.objectContaining({ code: 'new_chat_required' }));
    expect(workiq.chatOverStream).toHaveBeenCalledTimes(1);
  });

  it('cancels on browser disconnect and releases state on expiration', async () => {
    let now = 0;
    const { workiq, auth, store, session, chat } = setup(() => now);
    const delayed = deferred<{ answer: string; conversationId: string }>();
    workiq.chatOverStream.mockReturnValueOnce(delayed.promise);
    const turn = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    await vi.waitFor(() => expect(workiq.chatOverStream).toHaveBeenCalledOnce());
    turn.cancel();
    expect(workiq.chatOverStream.mock.calls[0]![1].aborted).toBe(true);
    const rejected = expect(turn.completion).rejects.toMatchObject({ code: 'chat_replaced' });
    delayed.resolve({ answer: 'Late', conversationId: 'old' });
    await rejected;
    now += 4 * 60 * 60 * 1000 + 1;
    expect(() => store.authenticate(session.clientToken)).toThrow(expect.objectContaining({ code: 'session_expired' }));
    expect(auth.close).toHaveBeenCalledOnce();
    expect(workiq.close).toHaveBeenCalledOnce();
  });

  it('does not stream before creation succeeds and never silently bypasses an unavailable history endpoint', async () => {
    const { store, workiq, session, chat } = setup();
    const created = deferred<string>();
    workiq.createConversation.mockReturnValueOnce(created.promise);
    const turn = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
    const rejected = expect(turn.completion).rejects.toMatchObject({ code: 'conversation_endpoint_unavailable', needsNewChat: true });
    created.reject(new BridgeError('conversation_endpoint_unavailable'));
    await rejected;
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
    expect(workiq.createConversation).toHaveBeenCalledTimes(1);
  });

  it('never sends an old question if the chat is replaced during native metadata creation', async () => {
    const { store, workiq, session, chat } = setup();
    const created = deferred<string>();
    workiq.createConversation.mockReturnValueOnce(created.promise);
    const old = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    const replacement = store.newChat(session.clientToken, beta.agentId, 2);
    expect(workiq.createConversation.mock.calls[0]?.[1].aborted).toBe(true);
    const rejected = expect(old.completion).rejects.toMatchObject({ code: 'chat_replaced' });
    created.resolve('late-empty-conversation');
    await rejected;
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
    await store.startTurn(session.clientToken, replacement.id, { activity: outgoing() }).completion;
    expect(workiq.chatOverStream.mock.lastCall?.[0]).toEqual({
      question: 'Hello', agentId: beta.agentId, conversationId: 'remote-conversation-1'
    });
  });

  it('refuses to move a reply to a different conversation after native metadata was created', async () => {
    const { store, workiq, session, chat } = setup();
    workiq.chatOverStream.mockResolvedValueOnce({ answer: 'Unexpected context', conversationId: 'another-conversation' });
    await expect(store.startTurn(session.clientToken, chat.id, { activity: outgoing() }).completion)
      .rejects.toMatchObject({ code: 'conversation_mismatch', needsNewChat: true });
    expect(workiq.chatOverStream).toHaveBeenCalledTimes(1);
    expect(workiq.createConversation).toHaveBeenCalledTimes(1);
  });

  it('disposes credentials, callbacks, and connections only for the released session', async () => {
    const { store, session, auth, workiq, services } = setup();
    const second = store.createSession();
    const secondChat = store.newChat(second.clientToken, beta.agentId, 1);
    await store.release(session.clientToken);
    expect(auth.close).toHaveBeenCalledOnce();
    expect(auth.onAuthenticated).toBeUndefined();
    expect(workiq.close).toHaveBeenCalledOnce();
    expect(() => store.services(session.clientToken)).toThrow(expect.objectContaining({ code: 'session_expired' }));
    expect(services[1]!.auth.close).not.toHaveBeenCalled();
    expect(services[1]!.workiq.close).not.toHaveBeenCalled();
    await store.startTurn(second.clientToken, secondChat.id, { activity: outgoing() }).completion;
    await store.release(session.clientToken);
    expect(auth.close).toHaveBeenCalledOnce();
  });

  it('bounds authentication contexts and disposes every context on shutdown', async () => {
    const { store, services } = setup();
    for (let index = 1; index < 64; index++) store.createSession();
    expect(() => store.createSession()).toThrow(expect.objectContaining({ code: 'limit_reached' }));
    expect(services).toHaveLength(64);
    await store.close();
    for (const service of services) {
      expect(service.auth.close).toHaveBeenCalledOnce();
      expect(service.workiq.close).toHaveBeenCalledOnce();
    }
  });

  it('does not evict another tab chat when one account loses catalog eligibility', async () => {
    const { store, session, chat, services } = setup();
    const second = store.createSession();
    const secondChat = store.newChat(second.clientToken, beta.agentId, 1);
    store.resetIneligibleChats(session.clientToken, []);
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing() }))
      .toThrow(expect.objectContaining({ code: 'not_found' }));
    await store.startTurn(second.clientToken, secondChat.id, { activity: outgoing() }).completion;
    expect(services[1]!.workiq.chatOverStream).toHaveBeenCalledOnce();
  });

  it('rechecks current catalog membership and identity before every turn', () => {
    const { store, session, workiq, chat } = setup();
    const metadata = vi.spyOn(workiq, 'agent');
    metadata.mockImplementationOnce(() => { throw new BridgeError('agent_not_allowed'); });
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing() }))
      .toThrow(expect.objectContaining({ code: 'agent_not_allowed' }));
    metadata.mockReturnValueOnce(beta);
    expect(() => store.startTurn(session.clientToken, chat.id, { activity: outgoing() }))
      .toThrow(expect.objectContaining({ code: 'conversation_mismatch', needsNewChat: true }));
    expect(workiq.chatOverStream).not.toHaveBeenCalled();
    expect(workiq.createConversation).not.toHaveBeenCalled();
  });

  it('cancels an in-flight chat when its agent leaves the catalog without affecting a peer', async () => {
    const { store, session, workiq, chat, services } = setup();
    const peer = store.createSession();
    const peerChat = store.newChat(peer.clientToken, beta.agentId, 1);
    const delayed = deferred<{ answer: string; conversationId: string }>();
    workiq.chatOverStream.mockReturnValueOnce(delayed.promise);
    const turn = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    await vi.waitFor(() => expect(workiq.chatOverStream).toHaveBeenCalledOnce());
    store.resetIneligibleChats(session.clientToken, [beta]);
    expect(turn.signal.aborted).toBe(true);
    const rejected = expect(turn.completion).rejects.toMatchObject({ code: 'chat_replaced' });
    delayed.resolve({ answer: 'Do not display', conversationId: 'remote-conversation-1' });
    await rejected;
    await store.startTurn(peer.clientToken, peerChat.id, { activity: outgoing() }).completion;
    expect(services[1]!.workiq.chatOverStream).toHaveBeenCalledOnce();
  });

  it('cancels the old account stream on reauthentication without affecting another active tab', async () => {
    const { store, workiq, auth, session, chat, services } = setup();
    const second = store.createSession();
    const secondChat = store.newChat(second.clientToken, beta.agentId, 1);
    const one = deferred<{ answer: string; conversationId: string }>();
    const two = deferred<{ answer: string; conversationId: string }>();
    workiq.chatOverStream.mockReturnValueOnce(one.promise);
    services[1]!.workiq.chatOverStream.mockReturnValueOnce(two.promise);
    const firstTurn = store.startTurn(session.clientToken, chat.id, { activity: outgoing() });
    const secondTurn = store.startTurn(second.clientToken, secondChat.id, { activity: outgoing() });
    await vi.waitFor(() => expect(services[1]!.workiq.chatOverStream).toHaveBeenCalledOnce());
    auth.onAuthenticated?.();
    expect(firstTurn.signal.aborted).toBe(true);
    expect(secondTurn.signal.aborted).toBe(false);
    const rejected = expect(firstTurn.completion).rejects.toMatchObject({ code: 'chat_replaced' });
    one.resolve({ answer: 'Old account reply', conversationId: 'remote-conversation-1' });
    two.resolve({ answer: 'Other tab reply', conversationId: 'remote-conversation-1' });
    await rejected;
    expect(await secondTurn.completion).toMatchObject({ text: 'Other tab reply' });
  });
});
