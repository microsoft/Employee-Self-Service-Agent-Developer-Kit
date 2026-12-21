import { randomUUID } from 'node:crypto';
import type { Agent, ConnectionState, FailureCode, WorkiqDiagnostic, WorkiqOperation } from '../shared/contracts';
import { asBridgeError, BridgeError } from '../shared/errors';
import type { WorkiqAccess } from './workiq-auth';
import { readJson } from './http-json';
import {
  ConversationSnapshots, parseAgents, parseCreatedConversation,
  type ChatInput, type ChatOutput, type OnAnswer
} from './workiq-contract';
import { readSseEvents } from './sse';
import { readWorkiqDiagnostic, responseDiagnostic, ResponseValidationError, streamErrorDiagnostic } from './workiq-diagnostics';

export const WORKIQ_AGENTS_URL = 'https://workiq.svc.cloud.microsoft/a2a/.agents';
export const WORKIQ_CONVERSATIONS_URL = 'https://workiq.svc.cloud.microsoft/rest/conversations';
const unavailableCodes = {
  agent_discovery: 'capability_missing',
  conversation_creation: 'conversation_endpoint_unavailable',
  chat_stream: 'conversation_unavailable'
} satisfies Record<WorkiqOperation, FailureCode>;

export interface Workiq {
  status(): ConnectionState;
  listAgents(signal?: AbortSignal): Promise<Agent[]>;
  agent(id: string): Agent;
  createConversation(agentId: string, signal: AbortSignal): Promise<string>;
  chatOverStream(input: ChatInput, signal: AbortSignal, onAnswer?: OnAnswer): Promise<ChatOutput>;
  releaseConversation(id: string): void;
  close(): Promise<void>;
}

type Binding = { agentId: string; messageIds: Set<string>; busy: boolean };

export class WorkiqBridge implements Workiq {
  private catalog: Agent[] = [];
  private catalogRevision = -1;
  private readonly bindings = new Map<string, Binding>();
  private readonly lifetime = new AbortController();
  private connecting?: Promise<Agent[]>;
  private activeOperations = 0;
  private connection: ConnectionState = {
    phase: 'idle', message: 'Sign in with your Microsoft work account.'
  };

  constructor(
    private readonly access: WorkiqAccess,
    private readonly fetcher: typeof fetch = fetch
  ) {}

  private failure(error: unknown, fallback: FailureCode, responseDetails?: WorkiqDiagnostic): BridgeError {
    const failure = asBridgeError(error, fallback);
    const diagnostic = failure.diagnostic ?? (responseDetails && error instanceof ResponseValidationError
      ? { ...responseDetails, validation: error.validation } : undefined);
    return new BridgeError(failure.code, failure.needsNewChat, diagnostic);
  }

  status(): ConnectionState {
    if (this.connection.phase === 'ready' && this.catalogRevision !== this.access.revision) {
      return { ...this.connection, phase: 'auth_required', message: new BridgeError('auth_required').message };
    }
    return { ...this.connection };
  }

  listAgents(signal?: AbortSignal): Promise<Agent[]> {
    if (signal?.aborted) return Promise.reject(signal.reason);
    if (this.lifetime.signal.aborted) return Promise.reject(new BridgeError('workiq_unavailable'));
    if (this.connecting) return this.connecting;
    if (this.activeOperations) {
      if (this.status().phase === 'ready') return Promise.resolve(this.catalog.map(agent => ({ ...agent })));
      return Promise.reject(new BridgeError('busy'));
    }
    this.connecting = this.discover(signal).finally(() => { this.connecting = undefined; });
    return this.connecting;
  }

  private async discover(callerSignal?: AbortSignal): Promise<Agent[]> {
    const revision = this.access.revision;
    if (revision !== this.catalogRevision) this.bindings.clear();
    this.connection = { ...this.connection, phase: 'connecting', message: 'Discovering your WorkIQ agents...' };
    const signal = AbortSignal.any([this.lifetime.signal, AbortSignal.timeout(30_000), ...(callerSignal ? [callerSignal] : [])]);
    let responseDetails: WorkiqDiagnostic | undefined;
    try {
      const { response, clientRequestId } = await this.request(WORKIQ_AGENTS_URL, { method: 'GET' }, signal, revision, 'agent_discovery');
      responseDetails = responseDiagnostic(response, 'agent_discovery', clientRequestId);
      const catalog = parseAgents(await readJson(response, signal));
      this.assertCurrent(signal, revision);
      this.catalog = catalog;
      for (const [id, binding] of this.bindings) {
        if (!catalog.some(agent => agent.agentId === binding.agentId)) this.bindings.delete(id);
      }
      this.catalogRevision = revision;
      this.connection = {
        phase: 'ready', message: 'Connected to the WorkIQ agent catalog.'
      };
      return this.catalog.map(agent => ({ ...agent }));
    } catch (error) {
      this.catalog = [];
      const failure = signal.aborted ? new BridgeError('workiq_unavailable')
        : error instanceof ResponseValidationError && revision !== this.access.revision ? new BridgeError('auth_required')
        : error instanceof ResponseValidationError ? this.failure(error, 'malformed_response', responseDetails)
          : error instanceof BridgeError ? error
          : this.failure(error, 'workiq_unavailable');
      this.recordFailure(failure);
      throw failure;
    }
  }

  agent(id: string): Agent {
    if (this.status().phase === 'auth_required') throw new BridgeError('auth_required');
    if (this.lifetime.signal.aborted || this.connection.phase !== 'ready') throw new BridgeError('workiq_unavailable');
    const agent = this.catalog.find(candidate => candidate.agentId === id);
    if (!agent) throw new BridgeError('agent_not_allowed');
    return { ...agent };
  }

  async createConversation(agentId: string, signal: AbortSignal): Promise<string> {
    this.agent(agentId);
    if (this.bindings.size >= 64) throw new BridgeError('limit_reached');
    const revision = this.access.revision;
    const deadline = AbortSignal.timeout(30_000);
    const requestSignal = AbortSignal.any([signal, deadline, this.lifetime.signal]);
    this.activeOperations++;
    let responseDetails: WorkiqDiagnostic | undefined;
    try {
      const { response, clientRequestId } = await this.request(WORKIQ_CONVERSATIONS_URL, {
        method: 'POST', body: JSON.stringify({ agentId })
      }, requestSignal, revision, 'conversation_creation');
      responseDetails = responseDiagnostic(response, 'conversation_creation', clientRequestId);
      const id = parseCreatedConversation(await readJson(response, requestSignal), agentId);
      this.assertCurrent(requestSignal, revision);
      if (this.bindings.has(id)) {
        throw new ResponseValidationError({ stage: 'conversation_creation', reason: 'identity_mismatch' }, 'conversation_mismatch');
      }
      this.bindings.set(id, { agentId, messageIds: new Set(), busy: false });
      this.recordRequest(responseDetails);
      return id;
    } catch (error) {
      const failure = signal.aborted ? new BridgeError('chat_replaced') :
        deadline.aborted ? new BridgeError('timeout') :
          error instanceof ResponseValidationError && revision !== this.access.revision ? new BridgeError('auth_required') :
            this.failure(error, 'conversation_creation_failed', responseDetails);
      this.recordFailure(failure);
      throw failure;
    } finally {
      this.activeOperations--;
    }
  }

  async chatOverStream(input: ChatInput, signal: AbortSignal, onAnswer?: OnAnswer): Promise<ChatOutput> {
    this.agent(input.agentId);
    const conversationId = input.conversationId;
    const binding = this.bindings.get(conversationId);
    if (!binding) throw new BridgeError('conversation_unavailable');
    if (binding.agentId !== input.agentId) throw new BridgeError('conversation_mismatch');
    if (binding.busy) throw new BridgeError('busy');
    const revision = this.access.revision;
    const deadline = AbortSignal.timeout(300_000);
    const requestSignal = AbortSignal.any([signal, deadline, this.lifetime.signal]);
    binding.busy = true;
    this.activeOperations++;
    let responseDetails: WorkiqDiagnostic | undefined;
    try {
      // POST .../{id}/chat is the synchronous alternative. Never replay a submitted
      // chatOverStream request against /chat: a retry could create a duplicate turn.
      const { response, clientRequestId } = await this.request(
        `${WORKIQ_CONVERSATIONS_URL}/${encodeURIComponent(conversationId)}/chatOverStream`,
        {
          method: 'POST',
          headers: { Accept: 'text/event-stream' },
          body: JSON.stringify({
            message: { text: input.question },
            locationHint: { timeZone: input.timeZone ?? Intl.DateTimeFormat().resolvedOptions().timeZone },
            responseOptions: { isAdaptiveCardEnabled: true, isAnnotationsEnabled: true, isDeltaStreamingEnabled: false }
          })
        }, requestSignal, revision, 'chat_stream'
      );
      responseDetails = responseDiagnostic(response, 'chat_stream', clientRequestId);
      if (!response.body || response.headers.get('Content-Type')?.split(';')[0]?.trim().toLowerCase() !== 'text/event-stream') {
        void response.body?.cancel().catch(() => console.warn('[chat] Invalid-stream cleanup was interrupted.'));
        throw new ResponseValidationError({
          stage: 'response_headers', reason: response.body ? 'unexpected_content_type' : 'missing_body'
        });
      }
      this.recordRequest(responseDetails);
      const snapshots = new ConversationSnapshots(conversationId, input.agentId, binding.messageIds, input.question);
      const frames = readSseEvents(response.body, requestSignal);
      for await (const frame of frames) {
        this.assertCurrent(requestSignal, revision);
        if (this.bindings.get(conversationId) !== binding) throw new BridgeError('chat_replaced');
        if (frame.event === 'error') {
          const headers = new Headers(response.headers);
          headers.set('Content-Type', 'application/json');
          const diagnostic = await readWorkiqDiagnostic(
            new Response(frame.data, { status: response.status, headers }), 'chat_stream', clientRequestId, requestSignal
          );
          this.assertCurrent(requestSignal, revision);
          throw new BridgeError('workiq_error', false,
            { ...diagnostic, mediaType: 'event_stream', streamEvent: 'error' });
        }
        if (frame.event === 'done') {
          if (frame.data.length) {
            throw new ResponseValidationError({ stage: 'stream_event', reason: 'invalid_terminal_event', eventType: 'done' });
          }
          break;
        }
        if (frame.event && frame.event !== 'message') {
          throw new ResponseValidationError({ stage: 'stream_event', reason: 'unsupported_event', eventType: 'other' });
        }
        let value: unknown;
        try { value = JSON.parse(frame.data); }
        catch { throw new ResponseValidationError({ stage: 'stream_json', reason: 'invalid_json' }); }
        const failure = streamErrorDiagnostic(value, responseDetails);
        if (failure) throw new BridgeError('workiq_error', false, failure);
        const update = snapshots.accept(value);
        if (update) await onAnswer?.(update);
      }
      // A clean EOF or an explicit done event completes a WorkIQ stream.
      this.assertCurrent(requestSignal, revision);
      if (this.bindings.get(conversationId) !== binding) throw new BridgeError('chat_replaced');
      const result = snapshots.complete();
      binding.messageIds = snapshots.messageIds;
      return result;
    } catch (error) {
      const failure = signal.aborted ? new BridgeError('chat_replaced') :
        deadline.aborted ? new BridgeError('timeout') :
          error instanceof ResponseValidationError && revision !== this.access.revision ? new BridgeError('auth_required') :
          this.failure(error, 'workiq_unavailable', responseDetails);
      this.recordFailure(failure);
      throw failure;
    } finally {
      binding.busy = false;
      this.activeOperations--;
    }
  }

  releaseConversation(id: string): void {
    this.bindings.delete(id);
  }

  private async request(
    url: string, init: RequestInit, signal: AbortSignal, revision: number, operation: WorkiqOperation
  ): Promise<{ response: Response; clientRequestId: string }> {
    this.assertCurrent(signal, revision);
    const token = await this.access.getAccessToken(signal);
    this.assertCurrent(signal, revision);
    const headers = new Headers(init.headers);
    headers.set('Authorization', `Bearer ${token}`);
    headers.set('Content-Type', 'application/json');
    const clientRequestId = randomUUID();
    headers.set('client-request-id', clientRequestId);
    if (!headers.has('Accept')) headers.set('Accept', 'application/json');
    const response = await this.fetcher(url, { ...init, headers, signal, redirect: 'error' });
    try {
      this.assertCurrent(signal, revision);
      await this.assertResponse(response, operation, clientRequestId, signal, revision);
    } catch (error) {
      void response.body?.cancel().catch(() => console.warn('[workiq] Response cleanup did not complete.'));
      throw error;
    }
    return { response, clientRequestId };
  }

  private assertCurrent(signal: AbortSignal, revision: number): void {
    signal.throwIfAborted();
    if (revision !== this.access.revision) throw new BridgeError('auth_required');
  }

  private async assertResponse(
    response: Response, operation: WorkiqOperation, clientRequestId: string, signal: AbortSignal, revision: number
  ): Promise<void> {
    if (response.ok) return;
    const diagnostic = await readWorkiqDiagnostic(response, operation, clientRequestId, signal);
    this.assertCurrent(signal, revision);
    if (response.status === 401) this.access.invalidate();
    const code = response.status === 401 ? 'auth_required' :
      response.status === 403 ? 'access_denied' :
      response.status === 404 || response.status === 405 ? unavailableCodes[operation] :
      response.status === 429 ? 'rate_limited' :
      operation === 'conversation_creation' ? 'conversation_creation_failed' : 'workiq_error';
    throw new BridgeError(code, false, diagnostic);
  }

  private recordFailure(error: BridgeError): void {
    if (['auth_required', 'auth_configuration', 'auth_scope_missing', 'auth_identity_failed', 'access_denied', 'capability_missing', 'workiq_unavailable'].includes(error.code)) {
      const phase = error.code === 'auth_scope_missing' || error.code === 'auth_identity_failed' ? 'auth_required'
        : error.code === 'auth_required' || error.code === 'access_denied' || error.code === 'capability_missing' ? error.code : 'error';
      this.connection = { ...this.connection, phase, message: error.message };
    }
    if (error.code !== 'chat_replaced') {
      console.error(`[workiq] ${error.code}${error.diagnostic ? ` ${JSON.stringify(error.diagnostic)}` : ''}`);
    }
  }

  private recordRequest(response: WorkiqDiagnostic): void {
    console.info(`[workiq] request ${JSON.stringify({
      operation: response.operation, httpStatus: response.httpStatus, occurredAt: response.occurredAt,
      clientRequestId: response.clientRequestId, requestId: response.requestId, workiqRequestId: response.workiqRequestId,
      correlationId: response.correlationId
    })}`);
  }

  async close(): Promise<void> {
    this.lifetime.abort();
    if (this.connecting) await Promise.allSettled([this.connecting]);
    this.catalog = [];
    this.bindings.clear();
    this.connection = { ...this.connection, phase: 'idle', message: 'Disconnected.' };
  }
}
