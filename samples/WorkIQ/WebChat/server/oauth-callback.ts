import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { BridgeError } from '../shared/errors';

type Callback = {
  receive(req: IncomingMessage, res: ServerResponse): Promise<void>;
  fail(error: BridgeError): void;
};

// Only the loopback socket is shared. Each state routes to its owning tab's authentication object.
export class OAuthCallbackServer {
  readonly #callbacks = new Map<string, Callback>();
  #server?: Server;
  #opening?: Promise<string>;
  #closed = false;

  constructor(private readonly port = 12798) {}

  async register(state: string, callback: Callback, signal: AbortSignal) {
    if (this.#closed || this.#callbacks.has(state)) throw new BridgeError('auth_failed');
    signal.throwIfAborted();
    this.#callbacks.set(state, callback);
    const release = () => {
      if (this.#callbacks.get(state) === callback) this.#callbacks.delete(state);
      signal.removeEventListener('abort', release);
    };
    signal.addEventListener('abort', release, { once: true });
    try {
      const redirectUri = await this.listen();
      signal.throwIfAborted();
      if (this.#closed) throw new BridgeError('auth_failed');
      return { redirectUri, release };
    } catch (error) {
      release();
      throw error;
    }
  }

  private listen(): Promise<string> {
    const address = this.#server?.address();
    if (address && typeof address !== 'string') {
      return Promise.resolve(`http://localhost:${address.port}/callback`);
    }
    if (this.#opening) return this.#opening;
    const server = createServer((req, res) => this.receive(server, req, res));
    this.#server = server;
    server.requestTimeout = 10_000;
    server.headersTimeout = 10_000;
    server.keepAliveTimeout = 1000;
    this.#opening = new Promise<string>((resolve, reject) => {
      server.on('error', error => {
        const failure = new BridgeError(
          'code' in error && error.code === 'EADDRINUSE' ? 'auth_port_busy' : 'auth_failed'
        );
        reject(failure);
        for (const callback of [...this.#callbacks.values()]) callback.fail(failure);
        if (this.#server === server) this.#server = undefined;
        server.close();
      });
      server.listen(this.port, '127.0.0.1', () => {
        const bound = server.address();
        if (this.#closed || !bound || typeof bound === 'string') {
          server.close();
          reject(new BridgeError('auth_failed'));
          return;
        }
        resolve(`http://localhost:${bound.port}/callback`);
      });
    }).finally(() => { this.#opening = undefined; });
    return this.#opening;
  }

  private receive(server: Server, req: IncomingMessage, res: ServerResponse): void {
    const address = server.address();
    if (!address || typeof address === 'string') {
      callbackPage(res, 400, 'Sign-in callback unavailable', 'Start sign-in again from your original chat tab.');
      return;
    }
    const expected = `http://localhost:${address.port}/callback`;
    let url: URL;
    try {
      url = new URL(req.url ?? '/', expected);
    } catch {
      callbackPage(res, 400, 'Invalid sign-in callback', 'The callback URL was not accepted.');
      return;
    }
    const states = url.searchParams.getAll('state');
    const hostAllowed = req.headers.host === `localhost:${address.port}` ||
      req.headers.host === `127.0.0.1:${address.port}`;
    const callback = states.length === 1 ? this.#callbacks.get(states[0]!) : undefined;
    if (!hostAllowed || req.method !== 'GET' || url.origin !== new URL(expected).origin ||
        url.pathname !== '/callback' || (req.url?.length ?? 0) > 16_384 || !callback) {
      callbackPage(res, 400, 'Invalid or expired sign-in callback',
        'This attempt is no longer active. Keep your original chat tab open and start sign-in again there.');
      return;
    }
    void callback.receive(req, res).catch(() => {
      console.error('[auth] auth_failed; callback handler did not complete.');
      callback.fail(new BridgeError('auth_failed'));
      if (!res.writableEnded) callbackPage(res, 500, 'Sign-in not completed', new BridgeError('auth_failed').message);
    });
  }

  close(): void {
    this.#closed = true;
    for (const callback of [...this.#callbacks.values()]) callback.fail(new BridgeError('auth_cancelled'));
    this.#callbacks.clear();
    this.#server?.close();
    this.#server?.closeAllConnections();
    this.#server = undefined;
  }
}

export function callbackPage(res: ServerResponse, status: number, title: string, message: string): void {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('Referrer-Policy', 'no-referrer');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Content-Security-Policy', "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  const escape = (value: string) => value.replace(/[&<>"']/g, character =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]!);
  res.writeHead(status);
  res.end(`<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${escape(title)}</title></head><body><h1>${escape(title)}</h1><p>${escape(message)}</p><p>Close this sign-in window and return to the original WorkIQ chat tab. A new chat tab has its own separate sign-in.</p></body></html>`);
}
