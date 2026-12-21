import { describe, expect, it, vi } from 'vitest';
import { BridgeError } from '../shared/errors';
import { ApiError, type ChatApi } from '../src/api';
import { WorkiqChatAdapter, type ChatActivity } from '../src/workiq-chat-adapter';
import { acceptedMessage, beta, conversation, deferred, denialDiagnostic, outgoing, replyMessage, validationDiagnostic } from './fixtures';
import { cardFixture } from './card-fixtures';
import { ADAPTIVE_CARD_CONTENT_TYPE } from '../shared/adaptive-cards';
import type { MessageActivity } from '../shared/contracts';

function message(clientActivityID = 'client-1') {
  return { ...outgoing(clientActivityID), from: { id: conversation.userId, role: 'user' } };
}
function successfulApi() {
  return {
    sendActivity: vi.fn<ChatApi['sendActivity']>(async function* (_id, request) {
      yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
      yield { kind: 'reply', activity: replyMessage(request.activity) };
    })
  };
}

describe('WorkIQ Web Chat adapter lifecycle and translation', () => {
  it('uses real subscribable observables, emits one correlated user echo, and retains Markdown', async () => {
    const api = successfulApi();
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    const status: number[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.connectionStatus$.subscribe({ next: value => status.push(value) });
    const ids: string[] = [];
    const post = adapter.postActivity(message());
    post.subscribe(id => ids.push(id));
    post.subscribe(id => ids.push(id));
    await vi.waitFor(() => expect(activities).toHaveLength(2));
    expect(api.sendActivity).toHaveBeenCalledTimes(1);
    expect(ids).toEqual(['message-1', 'message-1']);
    expect(activities[0]).toMatchObject({ from: { role: 'user' }, channelData: { clientActivityID: 'client-1' } });
    expect(activities[1]).toMatchObject({ textFormat: 'markdown', replyToId: 'message-1' });
    expect(status).toEqual([2]);
    adapter.end();
    expect(status).toEqual([2, 5]);
  });

  it('continues reply reception after Web Chat unsubscribes from the send acknowledgement', async () => {
    const gate = deferred<void>();
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        await gate.promise;
        yield { kind: 'reply', activity: replyMessage(request.activity) };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    const sent = vi.fn();
    const subscription = adapter.postActivity(message()).subscribe(sent);
    await vi.waitFor(() => expect(sent).toHaveBeenCalledOnce());
    subscription.unsubscribe();
    expect(adapter.state.pending).toBe(true);
    gate.resolve();
    await vi.waitFor(() => expect(activities).toHaveLength(2));
    expect(adapter.state.pending).toBe(false);
    adapter.end();
  });

  it('aborts on end and suppresses all late emissions into a replacement chat', async () => {
    const gate = deferred<void>();
    let signal: AbortSignal | undefined;
    const api: ChatApi = {
      async *sendActivity(_id, request, requestSignal) {
        signal = requestSignal;
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        await gate.promise;
        yield { kind: 'reply', activity: replyMessage(request.activity) };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const next = vi.fn();
    const completed = vi.fn();
    adapter.activity$.subscribe({ next, complete: completed });
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(next).toHaveBeenCalledOnce());
    adapter.end();
    adapter.end();
    expect(signal?.aborted).toBe(true);
    expect(completed).toHaveBeenCalledOnce();
    gate.resolve();
    await new Promise(resolve => setTimeout(resolve, 10));
    expect(next).toHaveBeenCalledOnce();
  });

  it('rejects overlapping sends without canceling the first request', async () => {
    const gate = deferred<void>();
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        await gate.promise;
        yield { kind: 'reply', activity: replyMessage(request.activity) };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    adapter.postActivity(message()).subscribe();
    const errors: unknown[] = [];
    adapter.postActivity(message('second')).subscribe({ error: error => errors.push(error) });
    expect(errors[0]).toMatchObject({ failure: { code: 'busy' } });
    expect(adapter.state.pending).toBe(true);
    gate.resolve();
    await vi.waitFor(() => expect(adapter.state.pending).toBe(false));
    adapter.end();
  });

  it('rejects unsupported activities and uploads before making any API call', () => {
    const api = successfulApi();
    const adapter = new WorkiqChatAdapter(api, conversation);
    const errors: unknown[] = [];
    adapter.postActivity({ type: 'event', name: 'custom', value: {}, from: { id: conversation.userId } })
      .subscribe({ error: error => errors.push(error) });
    adapter.postActivity({
      ...message(), type: 'message', attachments: [{ contentType: 'image/png', contentUrl: 'https://example.com/image' }]
    }).subscribe({ error: error => errors.push(error) });
    expect(errors).toHaveLength(2);
    expect(api.sendActivity).not.toHaveBeenCalled();
    adapter.end();
  });

  it('does not send while no agent is selected or after disposal', () => {
    const api = successfulApi();
    const adapter = new WorkiqChatAdapter(api);
    const statuses: number[] = [];
    adapter.connectionStatus$.subscribe(status => statuses.push(status));
    expect(statuses).toEqual([2]);
    const errors: unknown[] = [];
    adapter.postActivity(message()).subscribe({ error: error => errors.push(error) });
    adapter.end();
    adapter.postActivity(message()).subscribe({ error: error => errors.push(error) });
    expect(errors).toHaveLength(2);
    expect(api.sendActivity).not.toHaveBeenCalled();
  });

  it('shows tool errors outside assistant activities and requires a new chat', async () => {
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        yield { kind: 'error', error: new BridgeError('auth_required', true).failure };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(adapter.state.error?.code).toBe('auth_required'));
    expect(activities).toHaveLength(1);
    expect(adapter.state.error?.needsNewChat).toBe(true);
    const error = vi.fn();
    adapter.postActivity(message('second')).subscribe({ error });
    expect(error).toHaveBeenCalledWith(expect.objectContaining({ failure: expect.objectContaining({ code: 'new_chat_required' }) }));
    adapter.end();
  });

  it.each([
    { code: 'access_denied', diagnostic: denialDiagnostic },
    { code: 'malformed_response', diagnostic: validationDiagnostic }
  ] as const)('retains safe $code diagnostics in error state, not as an assistant response', async ({ code, diagnostic }) => {
    const api = {
      sendActivity: vi.fn<ChatApi['sendActivity']>(async function* (_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        yield { kind: 'error', error: new BridgeError(code, false, diagnostic).failure };
      })
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(adapter.state.error).toMatchObject({
      code, needsNewChat: true, diagnostic
    }));
    expect(activities).toHaveLength(1);
    expect(activities[0]).toMatchObject({ from: { role: 'user' } });
    expect(api.sendActivity).toHaveBeenCalledOnce();
    adapter.end();
  });

  it('fails closed for malformed agent identity or a missing terminal reply', async () => {
    for (const malformed of [true, false]) {
      const api: ChatApi = {
        async *sendActivity(_id, request) {
          yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
          if (malformed) yield { kind: 'reply', activity: { ...replyMessage(request.activity), from: { id: beta.agentId, name: beta.name, role: 'bot' } } };
        }
      };
      const adapter = new WorkiqChatAdapter(api, conversation);
      const activities: ChatActivity[] = [];
      adapter.activity$.subscribe(activity => activities.push(activity));
      adapter.postActivity(message()).subscribe();
      await vi.waitFor(() => expect(adapter.state.error).not.toBeNull());
      expect(adapter.state.error?.code).toBe(malformed ? 'malformed_response' : 'network_error');
      expect(activities).toHaveLength(1);
      adapter.end();
    }
  });

  it('reports HTTP authentication errors before acceptance as failed sends', async () => {
    const api: ChatApi = {
      async *sendActivity() {
        throw new ApiError(new BridgeError('auth_required').failure);
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const error = vi.fn();
    adapter.postActivity(message()).subscribe({ error });
    await vi.waitFor(() => expect(error).toHaveBeenCalledOnce());
    expect(adapter.state.pending).toBe(false);
    adapter.end();
  });

  it('emits cumulative native livestream updates once and withholds final success until clean EOF', async () => {
    const finish = deferred<void>();
    const eof = deferred<void>();
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        for (const text of ['Partial', 'Partial', '**Cumulative update**']) {
          yield { kind: 'progress', activity: { ...replyMessage(request.activity), text } };
        }
        await finish.promise;
        yield { kind: 'reply', activity: replyMessage(request.activity) };
        await eof.promise;
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(activities).toHaveLength(3));
    expect(activities.slice(1)).toMatchObject([
      { type: 'typing', id: 'reply-1', channelData: { streamId: 'reply-1', streamSequence: 1, streamType: 'streaming' } },
      { type: 'typing', id: 'reply-1:2', channelData: { streamId: 'reply-1', streamSequence: 2 }, text: '**Cumulative update**' }
    ]);
    expect(adapter.state).toMatchObject({ pending: true, streaming: true });
    finish.resolve();
    await new Promise(resolve => setTimeout(resolve, 10));
    expect(activities).toHaveLength(3);
    expect(adapter.state.pending).toBe(true);
    eof.resolve();
    await vi.waitFor(() => expect(activities).toHaveLength(4));
    expect(activities[3]).toMatchObject({
      type: 'message', id: 'reply-1:final', channelData: { streamType: 'final', streamId: 'reply-1', workiqIncomplete: false }
    });
    expect(adapter.state).toMatchObject({ pending: false, streaming: false });
    adapter.end();
  });

  it('labels a partial response incomplete and never treats it as successful after a stream error', async () => {
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        yield { kind: 'progress', activity: replyMessage(request.activity) };
        yield { kind: 'error', error: new BridgeError('workiq_error', true).failure };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(adapter.state.error?.needsNewChat).toBe(true));
    expect(activities).toHaveLength(3);
    expect(activities[2]).toMatchObject({
      type: 'message', text: expect.stringContaining('Response incomplete.'),
      channelData: { streamType: 'final', workiqIncomplete: true }
    });
    adapter.end();
  });

  it.each([false, true])('keeps final card attachments only after clean completion (late error: %s)', async lateError => {
    const attachments: MessageActivity['attachments'] = [{ contentType: ADAPTIVE_CARD_CONTENT_TYPE, content: cardFixture() }];
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        yield { kind: 'progress', activity: replyMessage(request.activity) };
        yield { kind: 'reply', activity: { ...replyMessage(request.activity), text: '', attachments } };
        if (lateError) yield { kind: 'error', error: new BridgeError('workiq_error', true).failure };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(activities).toHaveLength(3));
    expect(activities[2]).toMatchObject({
      type: 'message', channelData: { streamType: 'final', workiqIncomplete: lateError }
    });
    if (lateError) expect(activities[2]).not.toHaveProperty('attachments');
    else expect(activities[2]).toMatchObject({ text: '', attachments });
    adapter.end();
  });

  it('refuses card attachments in progressive updates even from an in-memory transport', async () => {
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        yield { kind: 'progress', activity: {
          ...replyMessage(request.activity), attachments: [{ contentType: ADAPTIVE_CARD_CONTENT_TYPE, content: cardFixture() }]
        } };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    const activities: ChatActivity[] = [];
    adapter.activity$.subscribe(activity => activities.push(activity));
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(adapter.state.error?.code).toBe('malformed_response'));
    expect(activities).toHaveLength(1);
    adapter.end();
  });

  it.each(['agent', 'conversation', 'reply', 'remote'])('rejects changed %s identity after partial output', async identity => {
    const api: ChatApi = {
      async *sendActivity(_id, request) {
        yield { kind: 'accepted', activity: acceptedMessage(request.activity) };
        const valid = { ...replyMessage(request.activity), channelData: { nativeConversationId: 'remote-1' } };
        yield { kind: 'progress', activity: valid };
        const invalid = {
          ...valid,
          ...(identity === 'agent' ? { from: { ...valid.from, id: beta.agentId } } : {}),
          ...(identity === 'conversation' ? { conversation: { id: conversation.userId } } : {}),
          ...(identity === 'reply' ? { id: 'another-reply' } : {}),
          ...(identity === 'remote' ? { channelData: { nativeConversationId: 'remote-2' } } : {})
        };
        yield { kind: 'progress', activity: invalid };
      }
    };
    const adapter = new WorkiqChatAdapter(api, conversation);
    adapter.postActivity(message()).subscribe();
    await vi.waitFor(() => expect(adapter.state.error?.code).toBe('malformed_response'));
    expect(adapter.state.nativeConversationId).toBe('remote-1');
    adapter.end();
  });
});
