import { randomBytes, randomUUID } from 'node:crypto';
import { type ActivityRequest, type Agent, type BrowserSession, type Conversation, type MessageActivity } from '../shared/contracts';
import { BridgeError, asBridgeError } from '../shared/errors';
import { ADAPTIVE_CARD_CONTENT_TYPE } from '../shared/adaptive-cards';
import type { Workiq } from './workiq';
import type { AuthController } from './workiq-auth';
import type { ChatOutput } from './workiq-contract';

export type SessionServices = { auth: AuthController; workiq: Workiq };

type Chat = {
  id: string;
  agent: Agent;
  controller: AbortController;
  nativeConversationId?: string;
  busy: boolean;
  failed: boolean;
  seen: Set<string>;
};
type Session = BrowserSession & {
  services: SessionServices;
  touched: number;
  generation: number;
  chat?: Chat;
};

export class Conversations {
  private readonly sessions = new Map<string, Session>();
  private readonly closing = new Set<Promise<void>>();
  private readonly ttl = 4 * 60 * 60 * 1000;

  constructor(private readonly createServices: () => SessionServices, private readonly now: () => number = Date.now) {}

  createSession(): BrowserSession {
    this.prune();
    if (this.sessions.size >= 64) throw new BridgeError('limit_reached');
    const session: Session = {
      clientToken: randomBytes(32).toString('base64url'),
      userId: randomUUID(),
      services: this.createServices(),
      touched: this.now(),
      generation: 0
    };
    this.sessions.set(session.clientToken, session);
    session.services.auth.onAuthenticated = () => this.resetChat(session.clientToken);
    return { clientToken: session.clientToken, userId: session.userId };
  }

  authenticate(token: string): void {
    this.session(token);
  }

  services(token: string): SessionServices {
    return this.session(token).services;
  }

  private session(token: string): Session {
    this.prune();
    const session = this.sessions.get(token);
    if (!session) throw new BridgeError('session_expired');
    session.touched = this.now();
    return session;
  }

  newChat(token: string, agentId: string, generation: number): Conversation {
    const session = this.session(token);
    if (generation <= session.generation) throw new BridgeError('chat_replaced');
    const agent = session.services.workiq.agent(agentId);
    if (agent.agentId !== agentId) throw new BridgeError('conversation_mismatch');
    session.generation = generation;
    this.disposeChat(session);
    const chat: Chat = {
      id: randomUUID(), agent, controller: new AbortController(),
      busy: false, failed: false, seen: new Set()
    };
    session.chat = chat;
    return { id: chat.id, agent, userId: session.userId };
  }

  startTurn(token: string, chatId: string, request: ActivityRequest, onProgress?: (activity: MessageActivity) => void | Promise<void>): {
    accepted: MessageActivity;
    completion: Promise<MessageActivity>;
    cancel: () => void;
    signal: AbortSignal;
  } {
    const session = this.session(token);
    const { workiq } = session.services;
    const chat = session.chat;
    if (!chat || chat.id !== chatId) throw new BridgeError('not_found');
    const currentAgent = workiq.agent(chat.agent.agentId);
    if (currentAgent.agentId !== chat.agent.agentId) throw new BridgeError('conversation_mismatch', true);
    if (chat.failed || chat.controller.signal.aborted) throw new BridgeError('new_chat_required', true);
    const clientId = request.activity.channelData.clientActivityID;
    if (chat.seen.has(clientId)) throw new BridgeError('duplicate_activity');
    if (chat.busy) throw new BridgeError('busy');
    if (chat.seen.size >= 256) throw new BridgeError('limit_reached', true);
    chat.busy = true;
    chat.seen.add(clientId);

    const accepted: MessageActivity = {
      type: 'message',
      id: randomUUID(),
      timestamp: new Date(this.now()).toISOString(),
      channelId: 'webchat',
      conversation: { id: chat.id },
      from: { id: session.userId, name: 'You', role: 'user' },
      text: request.activity.text,
      textFormat: 'plain',
      channelData: { clientActivityID: clientId }
    };
    const replyId = randomUUID();
    const reply = (result: ChatOutput, final = false): MessageActivity => {
      if (session.chat !== chat || chat.controller.signal.aborted) throw new BridgeError('chat_replaced');
      if (result.conversationId !== chat.nativeConversationId) {
        throw new BridgeError('conversation_mismatch');
      }
      return {
        type: 'message', id: replyId, timestamp: new Date(this.now()).toISOString(),
        channelId: 'webchat', conversation: { id: chat.id },
        from: {
          id: chat.agent.agentId, role: 'bot',
          name: 'WorkIQ response'
        },
        text: final && result.cardResponse ? result.cardResponse.text : result.answer, textFormat: 'markdown',
        ...(final && result.cardResponse ? {
          attachments: result.cardResponse.cards.map(content => ({
            contentType: ADAPTIVE_CARD_CONTENT_TYPE, content
          }))
        } : {}),
        channelData: { nativeConversationId: chat.nativeConversationId }, replyToId: accepted.id
      };
    };
    const completion = (async (): Promise<MessageActivity> => {
      try {
        if (!chat.nativeConversationId) {
          const createdId = await workiq.createConversation(chat.agent.agentId, chat.controller.signal);
          if (session.chat !== chat || chat.controller.signal.aborted) {
            workiq.releaseConversation(createdId);
            throw new BridgeError('chat_replaced');
          }
          chat.nativeConversationId = createdId;
        }
        const result = await workiq.chatOverStream({
          question: request.activity.text,
          agentId: chat.agent.agentId,
          conversationId: chat.nativeConversationId,
          ...(request.timeZone ? { timeZone: request.timeZone } : {})
        }, chat.controller.signal, async update => { await onProgress?.(reply(update)); });
        if (session.chat !== chat || chat.controller.signal.aborted) {
          workiq.releaseConversation(result.conversationId);
          throw new BridgeError('chat_replaced');
        }
        return reply(result, true);
      } catch (error) {
        chat.failed = true;
        if (session.chat !== chat || chat.controller.signal.aborted) throw new BridgeError('chat_replaced');
        const failure = asBridgeError(error, 'workiq_error');
        throw new BridgeError(failure.code, true, failure.diagnostic);
      } finally {
        chat.busy = false;
        session.touched = this.now();
      }
    })();
    return {
      accepted,
      completion,
      signal: chat.controller.signal,
      cancel() {
        chat.failed = true;
        chat.controller.abort();
      }
    };
  }

  release(token: string): Promise<void> {
    const session = this.sessions.get(token);
    if (!session) return Promise.resolve();
    this.disposeChat(session);
    this.sessions.delete(token);
    session.services.auth.onAuthenticated = undefined;
    session.services.auth.close();
    const closing = session.services.workiq.close().finally(() => { this.closing.delete(closing); });
    this.closing.add(closing);
    return closing;
  }

  private disposeChat(session: Session): void {
    const chat = session.chat;
    chat?.controller.abort();
    if (chat?.nativeConversationId) session.services.workiq.releaseConversation(chat.nativeConversationId);
    session.chat = undefined;
  }

  prune(): void {
    for (const [token, session] of this.sessions) {
      if (this.now() - session.touched > this.ttl) {
        void this.release(token).catch(error => {
          console.error(`[session] ${asBridgeError(error, 'workiq_error').code}; expired connection cleanup failed.`);
        });
      }
    }
  }

  private resetChat(token: string): void {
    this.disposeChat(this.session(token));
  }

  resetIneligibleChats(token: string, agents: readonly Agent[]): void {
    const session = this.session(token);
    const selected = session.chat?.agent;
    if (selected && !agents.some(agent => agent.agentId === selected.agentId)) this.disposeChat(session);
  }

  async close(): Promise<void> {
    const releases = [...this.sessions.keys()].map(token => this.release(token));
    await Promise.all([...releases, ...this.closing]);
  }
}
