import { existsSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';
import express from 'express';
import { z } from 'zod';
import { createApp } from './app';
import { OAuthCallbackServer } from './oauth-callback';
import { WorkiqOAuth } from './workiq-auth';
import { WorkiqBridge } from './workiq';

if (existsSync('.env')) process.loadEnvFile('.env');
const port = z.coerce.number().int().min(1024).max(65535).parse(process.env.PORT ?? '4317');
const production = process.argv.includes('--production');
const origin = `http://127.0.0.1:${port}`;
const callbacks = new OAuthCallbackServer();
const { app, conversations } = createApp(() => {
  const auth = new WorkiqOAuth(origin, callbacks);
  return { auth, workiq: new WorkiqBridge(auth) };
}, origin, production);
const httpServer = createServer(app);

let closeVite: (() => Promise<void>) | undefined;
if (production) {
  const dist = path.resolve('dist');
  if (!existsSync(path.join(dist, 'index.html'))) throw new Error('Run npm run build before npm start.');
  app.use(express.static(dist, { etag: false }));
} else {
  const { createServer: createViteServer } = await import('vite');
  const vite = await createViteServer({
    server: { middlewareMode: true, hmr: { server: httpServer } },
    appType: 'spa'
  });
  app.use(vite.middlewares);
  closeVite = () => vite.close();
}

const pruneTimer = setInterval(() => conversations.prune(), 60_000).unref();
let shuttingDown = false;
async function shutdown() {
  if (shuttingDown) return;
  shuttingDown = true;
  clearInterval(pruneTimer);
  const closing = conversations.close();
  callbacks.close();
  httpServer.close();
  httpServer.closeAllConnections();
  await closing;
  await closeVite?.();
}
process.once('SIGINT', () => { void shutdown(); });
process.once('SIGTERM', () => { void shutdown(); });
httpServer.on('error', error => {
  console.error(`[server] ${'code' in error ? error.code : error.name}; unable to listen on ${origin}.`);
  void shutdown().then(() => { process.exitCode = 1; });
});
httpServer.listen(port, '127.0.0.1', () => {
  console.log(`WorkIQ Web Chat: ${origin} (REST)`);
  console.log('Local, single-user only. Each chat tab has an isolated sign-in; OAuth tokens stay in its backend session.');
});
