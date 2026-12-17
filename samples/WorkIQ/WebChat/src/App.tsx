import { useEffect, useRef, useState } from 'react';
import { displayAgentName, type Agent, type AuthStatus, type ConnectionState, type Failure, type WorkiqDiagnostic } from '../shared/contracts';
import { BridgeError } from '../shared/errors';
import { failureOf, LocalApi } from './api';
import Chat from './Chat';
import { Icon } from './Icon';
import { WorkiqChatAdapter } from './workiq-chat-adapter';

const initialConnection: ConnectionState = {
  phase: 'idle', message: 'Connecting to the local chat bridge.'
};

function stateFromFailure(failure: Failure, previous: ConnectionState): ConnectionState {
  const phase = failure.code === 'auth_scope_missing' || failure.code === 'auth_identity_failed' ? 'auth_required' : failure.code === 'auth_required' ||
    failure.code === 'access_denied' || failure.code === 'capability_missing' ? failure.code : 'error';
  return { ...previous, phase, message: failure.message };
}

function Setup({ connection }: { connection: ConnectionState }) {
  const needsSignIn = connection.phase === 'auth_required';
  return (
    <div className="setup-message" role="status">
      <h2>{needsSignIn ? 'Sign in to WorkIQ' : 'Connection needs attention'}</h2>
      <p>{connection.message}</p>
      {connection.phase === 'access_denied' && (
        <a href="https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/enable-work-iq"
          target="_blank" rel="noopener noreferrer">Tenant administrator guide <Icon name="external" /></a>
      )}
      {!needsSignIn && connection.phase !== 'access_denied' && (
        <p>Check the registration and setup steps in README.md.</p>
      )}
    </div>
  );
}

function ErrorDetails({ diagnostic }: { diagnostic: WorkiqDiagnostic }) {
  const operations = {
    agent_discovery: 'Agent discovery', conversation_creation: 'Conversation creation', chat_stream: 'Chat streaming'
  };
  return (
    <details className="error-diagnostics">
      <summary>WorkIQ error details</summary>
      <dl>
        <dt>Operation</dt><dd>{operations[diagnostic.operation]}</dd>
        <dt>HTTP status</dt><dd>{diagnostic.httpStatus}</dd>
        {diagnostic.mediaType && <><dt>Response format</dt><dd>{diagnostic.mediaType.replaceAll('_', ' ')}</dd></>}
        {diagnostic.validation && <>
          <dt>Validation stage</dt><dd><code>{diagnostic.validation.stage}</code></dd>
          <dt>Validation reason</dt><dd><code>{diagnostic.validation.reason}</code></dd>
          {diagnostic.validation.eventType && <><dt>Event type</dt><dd>{diagnostic.validation.eventType}</dd></>}
          {diagnostic.validation.issues?.length ? <>
            <dt>Invalid fields</dt><dd><code>{diagnostic.validation.issues.map(issue =>
              `${issue.path.join('.') || '(root)'}: ${issue.code}`).join('; ')}</code></dd>
          </> : null}
        </>}
        {diagnostic.streamEvent && <><dt>Stream event</dt><dd>{diagnostic.streamEvent} (HTTP success is not a completed answer)</dd></>}
        {diagnostic.resultCategory && <><dt>Service result category</dt><dd><code>{diagnostic.resultCategory}</code></dd></>}
        {diagnostic.downstreamHttpStatus && <><dt>Downstream HTTP status</dt><dd>{diagnostic.downstreamHttpStatus}</dd></>}
        <dt>Service codes</dt><dd><code>{diagnostic.serviceCodes.join(', ') || 'No service error code captured'}</code></dd>
        {diagnostic.workiqRequestId && <><dt>WorkIQ request ID</dt><dd><code>{diagnostic.workiqRequestId}</code></dd></>}
        <dt>Request ID</dt><dd><code>{diagnostic.requestId ?? 'No service request ID captured'}</code></dd>
        {diagnostic.correlationId && <><dt>Correlation ID</dt><dd><code>{diagnostic.correlationId}</code></dd></>}
        <dt>Client request ID</dt><dd><code>{diagnostic.clientRequestId}</code></dd>
        <dt>Time (UTC)</dt><dd><time dateTime={diagnostic.occurredAt}>{diagnostic.occurredAt}</time></dd>
        {diagnostic.bodyStatus !== 'read' && <><dt>Error body</dt><dd>{diagnostic.bodyStatus.replaceAll('_', ' ')}</dd></>}
      </dl>
    </details>
  );
}

export default function App() {
  const api = useRef<LocalApi>();
  const authWindow = useRef<Window | null>(null);
  const mounted = useRef(true);
  const generation = useRef(0);
  const connectionAttempt = useRef(0);
  const [adapter, setAdapter] = useState(() => new WorkiqChatAdapter());
  const adapterRef = useRef(adapter);
  const [chatState, setChatState] = useState(adapter.state);
  const [connection, setConnection] = useState(initialConnection);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [pageError, setPageError] = useState<Failure | null>(null);
  const [authState, setAuthState] = useState<AuthStatus>({ phase: 'signed_out' });
  const [preparingAuth, setPreparingAuth] = useState(false);
  const [signInOpened, setSignInOpened] = useState(false);
  const selected = agents.find(agent => agent.agentId === selectedId);
  const ready = connection.phase === 'ready';
  const needsSetup = !loading && !ready;

  function installAdapter(next: WorkiqChatAdapter) {
    adapterRef.current.end();
    adapterRef.current = next;
    setAdapter(next);
    setChatState(next.state);
  }

  async function connect() {
    if (!mounted.current) return;
    const attempt = ++connectionAttempt.current;
    setLoading(true);
    setPageError(null);
    setConnection(previous => ({ ...previous, phase: 'connecting', message: 'Discovering your WorkIQ agents...' }));
    try {
      const client = api.current ?? await LocalApi.open();
      if (!mounted.current || attempt !== connectionAttempt.current) {
        if (client !== api.current) await client.release().catch(() => {
          console.warn('[local-session] Cleanup could not reach the server; idle expiration remains active.');
        });
        return;
      }
      api.current = client;
      if (!adapterRef.current.conversation) installAdapter(new WorkiqChatAdapter(client));
      const authorization = await client.authStatus();
      if (!mounted.current || attempt !== connectionAttempt.current) return;
      setAuthState(authorization);
      const result = await client.connect();
      if (!mounted.current || attempt !== connectionAttempt.current) return;
      setConnection(result.connection);
      setAgents(result.agents);
      if (adapterRef.current.conversation &&
          !result.agents.some(agent => agent.agentId === adapterRef.current.conversation?.agent.agentId)) {
        generation.current++;
        installAdapter(new WorkiqChatAdapter(client));
        setSelectedId('');
      }
    } catch (error) {
      if (mounted.current && attempt === connectionAttempt.current) {
        const failure = failureOf(error);
        setConnection(previous => stateFromFailure(failure, previous));
        setAgents([]);
        if (failure.code === 'session_expired' || failure.diagnostic) setPageError(failure);
      }
    } finally {
      if (mounted.current && attempt === connectionAttempt.current) setLoading(false);
    }
  }

  async function startChat(agentId: string) {
    const client = api.current;
    if (!mounted.current || !client || !agentId) return;
    const selectedAgent = agents.find(agent => agent.agentId === agentId);
    if (!selectedAgent) {
      generation.current++;
      installAdapter(new WorkiqChatAdapter(client));
      setSelectedId('');
      setPageError(new BridgeError('agent_not_allowed').failure);
      return;
    }
    const current = ++generation.current;
    setSelectedId(agentId);
    setStarting(true);
    setPageError(null);
    installAdapter(new WorkiqChatAdapter(client));
    try {
      const conversation = await client.newChat(agentId, current);
      if (conversation.agent.agentId !== agentId || conversation.userId !== client.session.userId) {
        throw new BridgeError('conversation_mismatch');
      }
      if (mounted.current && current === generation.current) {
        installAdapter(new WorkiqChatAdapter(client, conversation));
      }
    } catch (error) {
      if (mounted.current && current === generation.current) setPageError(failureOf(error));
    } finally {
      if (mounted.current && current === generation.current) setStarting(false);
    }
  }

  async function signIn() {
    const client = api.current;
    if (!mounted.current || !client) return;
    const popup = window.open('about:blank', '_blank', 'popup,width=560,height=720');
    if (popup) {
      popup.opener = null;
      popup.document.title = 'Preparing Microsoft sign-in';
      popup.document.body.textContent = 'Preparing Microsoft sign-in. Keep the original chat tab open.';
    }
    authWindow.current = popup;
    setSignInOpened(false);
    setPreparingAuth(true);
    setPageError(null);
    try {
      const result = await client.startAuth();
      if (!mounted.current || client !== api.current) { popup?.close(); return; }
      setAuthState(result);
      if (result.phase === 'pending' && result.authorizationUrl) {
        if (popup && !popup.closed) {
          popup.location.replace(result.authorizationUrl);
          setSignInOpened(true);
        }
      } else {
        popup?.close();
        if (result.phase === 'signed_in') await connect();
      }
    } catch (error) {
      popup?.close();
      if (mounted.current && client === api.current) setPageError(failureOf(error));
    } finally {
      if (mounted.current && client === api.current) setPreparingAuth(false);
    }
  }

  async function cancelSignIn() {
    const client = api.current;
    if (!mounted.current || !client) return;
    try {
      await client.cancelAuth();
      if (!mounted.current || client !== api.current) return;
      authWindow.current?.close();
      setAuthState({ phase: 'signed_out' });
    } catch (error) {
      if (mounted.current && client === api.current) setPageError(failureOf(error));
    }
  }

  async function signOut() {
    const client = api.current;
    if (!mounted.current || !client) return;
    const attempt = ++connectionAttempt.current;
    api.current = undefined;
    generation.current++;
    installAdapter(new WorkiqChatAdapter());
    setSelectedId('');
    setAgents([]);
    setStarting(false);
    setLoading(true);
    setPageError(null);
    try {
      await client.release();
      if (!mounted.current || attempt !== connectionAttempt.current) return;
      setAuthState({ phase: 'signed_out' });
      await connect();
    } catch (error) {
      if (mounted.current && attempt === connectionAttempt.current) {
        setAuthState({ phase: 'signed_out' });
        setPageError(failureOf(error));
        setLoading(false);
        setConnection(previous => stateFromFailure(failureOf(error), previous));
      }
    }
  }

  useEffect(() => {
    const client = api.current;
    if (authState.phase !== 'pending' || !client) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        if (stopped || !mounted.current || client !== api.current) return;
        const result = await client.authStatus();
        if (stopped || !mounted.current || client !== api.current) return;
        setAuthState(result);
        if (result.phase === 'signed_in') {
          generation.current++;
          installAdapter(new WorkiqChatAdapter(client));
          setSelectedId('');
          await connect();
        } else if (result.phase === 'error' && result.error) {
          setPageError(result.error);
        } else if (result.phase === 'pending') {
          timer = setTimeout(() => { void poll(); }, 1500);
        }
      } catch (error) {
        if (!stopped && mounted.current && client === api.current) {
          setPageError(failureOf(error));
          setAuthState({ phase: 'signed_out' });
        }
      }
    };
    timer = setTimeout(() => { void poll(); }, 1500);
    return () => { stopped = true; clearTimeout(timer); };
  }, [authState.phase]);

  useEffect(() => {
    mounted.current = true;
    const dispose = () => {
      if (!mounted.current) return;
      mounted.current = false;
      connectionAttempt.current++;
      generation.current++;
      authWindow.current?.close();
      adapterRef.current.end();
      const client = api.current;
      api.current = undefined;
      void client?.release().catch(() => {
        console.warn('[local-session] Cleanup could not reach the server; idle expiration remains active.');
      });
    };
    const restore = (event: PageTransitionEvent) => { if (event.persisted) window.location.reload(); };
    window.addEventListener('pagehide', dispose);
    window.addEventListener('pageshow', restore);
    void connect();
    return () => {
      window.removeEventListener('pagehide', dispose);
      window.removeEventListener('pageshow', restore);
      dispose();
    };
  }, []);

  useEffect(() => {
    const subscription = adapter.state$.subscribe(state => {
      if (!mounted.current) return;
      setChatState(state);
      if (state.error && ['auth_required', 'auth_scope_missing', 'auth_identity_failed', 'access_denied', 'workiq_unavailable'].includes(state.error.code)) {
        const failure = state.error;
        setConnection(previous => stateFromFailure(failure, previous));
      }
    });
    return () => subscription.unsubscribe();
  }, [adapter]);

  const error = pageError ?? chatState.error;
  const composerDisabled = !ready || !adapter.conversation || starting || chatState.pending || !!error?.needsNewChat;
  const nextStep = loading || starting || preparingAuth || authState.phase === 'pending' || error || adapter.conversation ? null
    : !ready ? connection.phase === 'auth_required' || authState.phase !== 'signed_in'
      ? 'Sign in to choose an agent.' : 'Check the connection settings to continue.'
    : agents.length ? 'Choose an agent to start a chat.' : 'Refresh agents or sign in with another account.';

  return (
    <div className="app-shell">
      <a className="skip-link" href="#conversation">Skip to conversation</a>
      <header className="app-header">
        <h1>WorkIQ Agent Chat</h1>
      </header>

      <main className="workspace">
        <aside className="sidebar" aria-label="Agent and connection settings">
          <div className="agent-panel">
            <label className="field-label" htmlFor="agent-picker">Agent</label>
            <select id="agent-picker" value={selectedId} disabled={!ready || loading || !agents.length}
              onChange={event => void startChat(event.target.value)}
              aria-describedby={ready && !agents.length ? 'agent-help' : undefined}>
              <option value="" disabled>{loading ? 'Discovering agents...' : 'Select an agent'}</option>
              {agents.map(agent => <option key={agent.agentId} value={agent.agentId}>
                {displayAgentName(agent)} ({agent.provider || 'Provider not supplied'})
              </option>)}
            </select>
            {ready && !agents.length && <p id="agent-help" className="field-help">No WorkIQ agents are available for this account.</p>}
            {selected && (
              <details className="agent-details">
                <summary>Agent ID</summary>
                <code>{selected.agentId}</code>
              </details>
            )}
          </div>

          <section className="connection-panel" aria-label="WorkIQ connection">
            {needsSetup && <Setup connection={connection} />}
            {needsSetup && (connection.phase === 'auth_required' || authState.phase !== 'signed_in') && (
              <div className="sign-in-controls">
                {authState.phase === 'pending' ? (
                  <>
                    {authState.authorizationUrl && (
                      <a className="button sign-in-link" href={authState.authorizationUrl}
                        target="_blank" rel="noopener noreferrer">Continue to Microsoft sign-in <Icon name="external" /></a>
                    )}
                    <p className="field-help" role="status">{signInOpened
                      ? 'Finish signing in in the opened window.'
                      : 'Window blocked or closed? Use the sign-in link above.'}</p>
                    <button className="button connection-button" onClick={() => void cancelSignIn()}>Cancel sign-in</button>
                  </>
                ) : (
                  <button className="button sign-in-link" onClick={() => void signIn()}
                    disabled={preparingAuth || !api.current}>
                    {preparingAuth ? 'Preparing sign-in...' : 'Sign in to WorkIQ'}
                  </button>
                )}
              </div>
            )}
            <button className="button connection-button" onClick={() => void connect()}
              disabled={loading || chatState.pending || starting || authState.phase === 'pending' || preparingAuth}>
              <Icon name="refresh" />
              {loading ? 'Connecting...' : ready ? 'Refresh agents' : 'Retry connection'}
            </button>
            {(ready || authState.phase === 'signed_in') && (
              <button className="button connection-button" onClick={() => void signOut()}
                disabled={loading || preparingAuth}>Sign out of this tab</button>
            )}
          </section>
        </aside>

        <section id="conversation" className="conversation-card" aria-labelledby="conversation-title" tabIndex={-1}>
          <header className="conversation-header">
            <div className="conversation-identity">
              <h2 id="conversation-title">{selected ? displayAgentName(selected) : 'Conversation'}</h2>
              <p className={`turn-status ${chatState.pending ? 'is-pending' : ''}`}
                role="status" aria-live="polite" aria-atomic="true">
                {chatState.pending ? chatState.streaming ? 'Responding...' : 'Waiting for response...'
                  : starting ? 'Starting chat...' : ''}
              </p>
            </div>
            <button className="button new-chat-button" onClick={() => void startChat(selectedId)}
              disabled={!selectedId || !ready || starting}><Icon name="plus" /> New chat</button>
            {chatState.pending && (
              <div className="response-progress" aria-hidden="true"><span /></div>
            )}
          </header>

          {error && (
            <div className="error-banner" role="alert">
              <strong>{error.code === 'session_expired' ? 'Reload this page to reconnect.' : 'The request did not complete.'}</strong>
              <span>{error.message}{error.needsNewChat ? ' Use New chat before sending again.' : ''}</span>
              {error.diagnostic && <ErrorDetails diagnostic={error.diagnostic} />}
            </div>
          )}

          <div className="chat-stage">
            {!chatState.hasMessages && nextStep && <p className="chat-next-step">{nextStep}</p>}
            <Chat adapter={adapter} disabled={composerDisabled} />
          </div>
          <details className="conversation-details">
            <summary>Connection details</summary>
            <p>WorkIQ REST chat and agent discovery.</p>
            <p>The full selected agent ID is sent at creation. Agent execution is not independently verified.</p>
            {chatState.nativeConversationId && (
              <div className="conversation-reference">
                <strong>Conversation ID</strong>
                <code>{chatState.nativeConversationId}</code>
                <p>Used for API follow-ups, not a link to Microsoft 365 history.</p>
              </div>
            )}
          </details>
        </section>
      </main>
    </div>
  );
}
