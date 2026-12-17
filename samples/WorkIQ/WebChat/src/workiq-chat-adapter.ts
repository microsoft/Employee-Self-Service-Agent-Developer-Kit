import { BehaviorSubject } from 'rxjs/BehaviorSubject.js';
import { Observable } from 'rxjs/Observable.js';
import { ReplaySubject } from 'rxjs/ReplaySubject.js';
import { Subject } from 'rxjs/Subject.js';
import { z } from 'zod';
import { outgoingMessageSchema, type Conversation, type Failure, type MessageActivity } from '../shared/contracts';
import { BridgeError } from '../shared/errors';
import { ApiError, failureOf, type ChatApi } from './api';

export type AdapterState = {
  pending: boolean;
  streaming: boolean;
  hasMessages: boolean;
  error: Failure | null;
  nativeConversationId: string | null;
};
type ConnectionStatus = 0 | 1 | 2 | 3 | 4 | 5;
export type StreamingActivity = Omit<MessageActivity, 'type' | 'channelData'> & {
  type: 'typing';
  channelData: {
    streamType: 'streaming';
    streamSequence: number;
    streamId: string;
    nativeConversationId?: string;
  };
};
type FinalActivity = MessageActivity & {
  channelData: { streamType: 'final'; streamId: string; workiqIncomplete: boolean; nativeConversationId?: string };
};
export type ChatActivity = MessageActivity | StreamingActivity | FinalActivity;

export interface WebChatAdapter {
  readonly activity$: Observable<ChatActivity>;
  readonly connectionStatus$: Observable<ConnectionStatus>;
  postActivity(activity: unknown): Observable<string>;
  end(): void;
}

const outgoingEnvelope = z.object({
  type: z.literal('message'),
  text: z.string(),
  channelData: z.object({ clientActivityID: z.string() }),
  attachments: z.array(z.never()).optional(),
  value: z.never().optional()
});

export class WorkiqChatAdapter implements WebChatAdapter {
  readonly key = crypto.randomUUID();
  private readonly activities = new Subject<ChatActivity>();
  private readonly statuses = new BehaviorSubject<ConnectionStatus>(0);
  private readonly states = new BehaviorSubject<AdapterState>({ pending: false, streaming: false, hasMessages: false, error: null, nativeConversationId: null });
  readonly activity$: Observable<ChatActivity> = this.activities.asObservable();
  readonly connectionStatus$: BehaviorSubject<ConnectionStatus> = this.statuses;
  readonly state$: Observable<AdapterState> = this.states.asObservable();
  private ended = false;
  private controller?: AbortController;

  constructor(private readonly api?: ChatApi, readonly conversation?: Conversation) {
    // Local API connectivity is separate from upstream authorization and agent selection.
    if (api) this.statuses.next(2);
  }

  get state(): AdapterState {
    return this.states.value;
  }

  postActivity(activity: unknown): Observable<string> {
    const acknowledgement = new ReplaySubject<string>(1);
    let started = false;
    return new Observable<string>(observer => {
      const subscription = acknowledgement.subscribe(observer);
      if (!started) {
        started = true;
        void this.send(activity, acknowledgement);
      }
      // The connection owns reply reception; Web Chat unsubscribes after the send acknowledgement.
      return () => subscription.unsubscribe();
    });
  }

  private reject(ack: ReplaySubject<string>, error: BridgeError): void {
    if (!this.ended) this.states.next({ ...this.state, error: error.failure });
    ack.error(new ApiError(error.failure));
  }

  private async send(activity: unknown, ack: ReplaySubject<string>): Promise<void> {
    if (this.ended) return this.reject(ack, new BridgeError('chat_replaced'));
    if (!this.api || !this.conversation) return this.reject(ack, new BridgeError('new_chat_required'));
    if (this.state.pending) return this.reject(ack, new BridgeError('busy'));
    if (this.state.error?.needsNewChat) return this.reject(ack, new BridgeError('new_chat_required', true));
    const envelope = outgoingEnvelope.safeParse(activity);
    if (!envelope.success) return this.reject(ack, new BridgeError('unsupported_activity'));
    const parsed = outgoingMessageSchema.safeParse(envelope.data);
    if (!parsed.success) return this.reject(ack, new BridgeError('invalid_request'));

    const conversation = this.conversation;
    const controller = new AbortController();
    this.controller = controller;
    this.states.next({ ...this.state, pending: true, streaming: false, hasMessages: true, error: null });
    let acceptedId: string | undefined;
    let finalReply: MessageActivity | undefined;
    let partialReply: MessageActivity | undefined;
    let replyId: string | undefined;
    let streamSequence = 0;
    let timedOut = false;
    const timeout = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, 390_000);
    try {
      for await (const event of this.api.sendActivity(conversation.id, {
        activity: parsed.data,
        timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone
      }, controller.signal)) {
        if (this.ended) return;
        if (finalReply) throw new BridgeError('malformed_response');
        if (event.kind === 'error') throw new ApiError(event.error);
        if (event.activity.conversation.id !== conversation.id) throw new BridgeError('malformed_response');
        if (event.kind === 'accepted') {
          if (acceptedId || event.activity.from.id !== conversation.userId || event.activity.from.role !== 'user' ||
              event.activity.channelData?.clientActivityID !== parsed.data.channelData.clientActivityID ||
              event.activity.text !== parsed.data.text) {
            throw new BridgeError('malformed_response');
          }
          acceptedId = event.activity.id;
          this.activities.next(event.activity);
          ack.next(acceptedId);
          ack.complete();
        } else {
          if (!acceptedId || event.activity.replyToId !== acceptedId || event.activity.from.role !== 'bot' ||
              event.activity.from.id !== conversation.agent.agentId || event.activity.id === acceptedId ||
              (replyId !== undefined && event.activity.id !== replyId) ||
              (event.activity.channelData?.nativeConversationId && this.state.nativeConversationId &&
                event.activity.channelData.nativeConversationId !== this.state.nativeConversationId)) {
            throw new BridgeError('malformed_response');
          }
          replyId = event.activity.id;
          this.states.next({
            ...this.state,
            nativeConversationId: event.activity.channelData?.nativeConversationId ?? this.state.nativeConversationId
          });
          if (event.kind === 'progress') {
            if (event.activity.attachments?.length) throw new BridgeError('malformed_response');
            if (partialReply?.text !== event.activity.text) {
              partialReply = event.activity;
              streamSequence++;
              this.activities.next({
                ...event.activity, type: 'typing',
                id: streamSequence === 1 ? replyId : `${replyId}:${streamSequence}`,
                channelData: {
                  ...event.activity.channelData,
                  streamId: replyId, streamSequence, streamType: 'streaming'
                }
              });
              this.states.next({ ...this.state, streaming: true });
            }
          } else {
            finalReply = event.activity;
          }
        }
      }
      if (!finalReply) throw new BridgeError('network_error');
      if (!this.ended) {
        this.activities.next(partialReply ? this.finishStream(finalReply, false) : finalReply);
        this.states.next({ ...this.state, pending: false, streaming: false, hasMessages: true, error: null });
      }
    } catch (error) {
      if (!this.ended) {
        const cause = timedOut ? new BridgeError('timeout') : error;
        const failure = failureOf(cause, true);
        if (partialReply) this.activities.next(this.finishStream(partialReply, true));
        this.states.next({ ...this.state, pending: false, streaming: false, error: failure });
        if (!acceptedId) ack.error(new ApiError(failure));
      }
    } finally {
      clearTimeout(timeout);
      if (this.controller === controller) this.controller = undefined;
      if (this.ended && !acceptedId) ack.complete();
    }
  }

  private finishStream(activity: MessageActivity, incomplete: boolean): FinalActivity {
    return {
      ...activity, id: `${activity.id}:final`,
      text: incomplete ? `**Response incomplete. WorkIQ did not finish this turn.**\n\n${activity.text}` : activity.text,
      channelData: {
        ...activity.channelData, streamType: 'final', streamId: activity.id, workiqIncomplete: incomplete
      }
    };
  }

  end(): void {
    if (this.ended) return;
    this.ended = true;
    this.controller?.abort();
    this.statuses.next(5);
    this.statuses.complete();
    this.activities.complete();
    this.states.complete();
  }
}
