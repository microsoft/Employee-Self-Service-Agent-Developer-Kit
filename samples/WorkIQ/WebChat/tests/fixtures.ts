import { vi } from 'vitest';
import type { Agent, AuthStatus, ConnectionState, Conversation, MessageActivity, OutgoingMessage, WorkiqDiagnostic } from '../shared/contracts';
import { BridgeError } from '../shared/errors';
import type { Workiq } from '../server/workiq';
import type { AuthController, WorkiqAccess } from '../server/workiq-auth';
import { agents, alpha } from './agent-fixtures';

export { agents, alpha, beta } from './agent-fixtures';
export const ready: ConnectionState = {
  phase: 'ready', message: 'Connected.'
};
export const denialDiagnostic: WorkiqDiagnostic = {
  operation: 'conversation_creation', httpStatus: 403, occurredAt: '2026-10-07T12:00:00.000Z',
  clientRequestId: '55555555-5555-4555-8555-555555555555',
  requestId: '66666666-6666-4666-8666-666666666666', serviceCodes: ['Forbidden', 'PolicyDenied'], bodyStatus: 'read'
};
export const validationDiagnostic: WorkiqDiagnostic = {
  ...denialDiagnostic, operation: 'chat_stream', httpStatus: 200, serviceCodes: [],
  bodyStatus: 'not_captured', mediaType: 'event_stream',
  validation: { stage: 'snapshot', reason: 'schema_mismatch', issues: [
    { path: ['messages', '*', 'text'], code: 'invalid_type' }
  ] }
};
export class FakeAccess implements WorkiqAccess {
  revision = 0;
  getAccessToken = vi.fn<WorkiqAccess['getAccessToken']>(async () => 'fixture-backend-token');
  invalidate = vi.fn(() => { this.revision++; });
}
export function snapshot(text = 'An answer', id = 'remote-conversation-1', messageId = 'answer-1') {
  return {
    id, state: 'active', turnCount: 1,
    messages: [{ '@odata.type': '#microsoft.graph.copilotConversationResponseMessage', id: messageId, text }]
  };
}
export function sseResponse(values: unknown[]): Response {
  return new Response(values.map(value => `data: ${JSON.stringify(value)}\r\n\r\n`).join(''), {
    headers: { 'Content-Type': 'text/event-stream; charset=utf-8' }
  });
}
export function outgoing(clientActivityID = 'client-1', text = 'Hello'): OutgoingMessage {
  return { type: 'message', text, channelData: { clientActivityID } };
}
export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
export class FakeWorkiq implements Workiq {
  private createdCount = 0;
  status = vi.fn(() => ({ ...ready }));
  listAgents = vi.fn(async () => agents);
  createConversation = vi.fn<Workiq['createConversation']>(async () => `remote-conversation-${++this.createdCount}`);
  chatOverStream = vi.fn<Workiq['chatOverStream']>(async input => ({ answer: 'An answer', conversationId: input.conversationId }));
  close = vi.fn(async () => {});
  releaseConversation = vi.fn<Workiq['releaseConversation']>(() => {});
  agent(id: string): Agent {
    const agent = agents.find(candidate => candidate.agentId === id);
    if (!agent) throw new BridgeError('agent_not_allowed');
    return agent;
  }
}
export class FakeAuth implements AuthController {
  onAuthenticated?: () => void;
  start = vi.fn<AuthController['start']>(async () => ({ phase: 'signed_out' }));
  status = vi.fn<() => AuthStatus>(() => ({ phase: 'signed_out' }));
  cancel = vi.fn<AuthController['cancel']>(() => {});
  close = vi.fn<AuthController['close']>(() => {});
}
export const conversation: Conversation = {
  id: '33333333-3333-4333-8333-333333333333',
  userId: '11111111-1111-4111-8111-111111111111',
  agent: alpha
};
export function acceptedMessage(request = outgoing(), chat = conversation): MessageActivity {
  return {
    ...request,
    id: 'message-1',
    timestamp: '2026-10-07T12:00:00.000Z',
    channelId: 'webchat',
    conversation: { id: chat.id },
    from: { id: chat.userId, name: 'You', role: 'user' },
    textFormat: 'plain'
  };
}
export function replyMessage(request = outgoing(), chat = conversation): MessageActivity {
  return {
    ...acceptedMessage(request, chat),
    id: 'reply-1',
    from: { id: chat.agent.agentId, name: chat.agent.name, role: 'bot' },
    text: '**An answer** with a [source](https://example.com/source)',
    textFormat: 'markdown',
    replyToId: 'message-1',
    channelData: undefined
  };
}
