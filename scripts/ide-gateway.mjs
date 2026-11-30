#!/usr/bin/env node
/**
 * IDE gateway: the only part of Developer Assistant meant to be reachable from outside your network.
 * Decision: .archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md
 *
 * It forwards `/api/ide/*` (token-authenticated contract change routes) and the GitLab push webhook
 * (`POST /api/git/gitlab/webhook`, checked with its shared secret) to the web app, and answers 404 to
 * everything else, so the web UI, token management, chat, and admin APIs stay private
 * even though the public address points here. Cookies are never forwarded, so a browser session cannot
 * be used through it. Put an HTTPS tunnel (for example `cloudflared tunnel --url http://localhost:3080`)
 * in front of it; it does not terminate TLS itself.
 *
 *   IDE_GATEWAY_PORT=3080 IDE_GATEWAY_TARGET=http://127.0.0.1:3000 node scripts/ide-gateway.mjs
 */
import http from 'node:http';
import { pathToFileURL } from 'node:url';

const PORT = Number(process.env.IDE_GATEWAY_PORT || 3080);
const HOST = process.env.IDE_GATEWAY_HOST || '127.0.0.1';
const TARGET = new URL(process.env.IDE_GATEWAY_TARGET || 'http://127.0.0.1:3000');
const MAX_BODY_BYTES = 64 * 1024;
const STREAM_PADDING = `:${' '.repeat(Number(process.env.IDE_GATEWAY_STREAM_PADDING || 4096))}\n\n`;
const ALLOWED_METHODS = new Set(['GET', 'POST', 'OPTIONS']);
// Only these request headers reach the web app.
const FORWARDED_HEADERS = ['authorization', 'accept', 'content-type', 'content-length', 'user-agent', 'last-event-id'];

// The provider webhook: POST only, and its two headers are forwarded for it alone.
export const WEBHOOK_PATH = '/api/git/gitlab/webhook';
const WEBHOOK_HEADERS = ['x-gitlab-token', 'x-gitlab-event'];

/** True for the IDE API and nothing else (not `/api/ide-tokens`, which needs a browser session). */
export function isIdePath(pathname) {
  return /^\/api\/ide\/[A-Za-z0-9._~\-/%]*$/.test(pathname) && !pathname.includes('..');
}

function refuse(res, status, detail) {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' });
  res.end(JSON.stringify({ detail }));
}

export function createGateway(target = TARGET) {
  return http.createServer((req, res) => {
    let url;
    try { url = new URL(req.url || '/', 'http://gateway'); } catch { return refuse(res, 400, 'Bad request.'); }
    if (url.pathname === '/healthz') return refuse(res, 200, 'ok');
    const webhook = url.pathname === WEBHOOK_PATH;
    if (!webhook && !isIdePath(url.pathname)) return refuse(res, 404, 'Not found.');
    if (!ALLOWED_METHODS.has(req.method || '') || (webhook && req.method !== 'POST')) {
      return refuse(res, 405, 'Method not allowed.');
    }
    const declared = Number(req.headers['content-length'] || 0);
    if (declared > MAX_BODY_BYTES) return refuse(res, 413, 'Request too large.');

    const headers = {};
    for (const name of webhook ? [...FORWARDED_HEADERS, ...WEBHOOK_HEADERS] : FORWARDED_HEADERS) {
      if (req.headers[name]) headers[name] = req.headers[name];
    }
    headers['x-forwarded-for'] = req.socket.remoteAddress || '';
    const upstream = http.request({
      protocol: target.protocol, hostname: target.hostname, port: target.port,
      method: req.method, path: url.pathname + url.search, headers,
    }, (answer) => {
      const out = { ...answer.headers };
      delete out['set-cookie'];
      delete out['access-control-allow-origin'];
      delete out['access-control-allow-credentials'];
      res.writeHead(answer.statusCode || 502, out);
      if (!String(answer.headers['content-type'] || '').startsWith('text/event-stream')) {
        answer.pipe(res);
        return;
      }
      // Tunnels and proxies can hold back small streamed chunks (cloudflared does on its HTTP/2 transport).
      // Each chunk is followed by an SSE comment that fills their buffer, so events arrive at once.
      // Comments are ignored by every SSE client, so the stream's meaning is unchanged.
      res.write(STREAM_PADDING);
      answer.on('data', (chunk) => { res.write(chunk); res.write(STREAM_PADDING); });
      answer.on('end', () => res.end());
    });
    upstream.on('error', () => (res.headersSent ? res.end() : refuse(res, 502, 'Developer Assistant is not reachable.')));
    res.on('close', () => upstream.destroy());
    let received = 0;
    req.on('data', (chunk) => {
      received += chunk.length;
      if (received > MAX_BODY_BYTES) { upstream.destroy(); if (!res.headersSent) refuse(res, 413, 'Request too large.'); req.destroy(); }
    });
    req.pipe(upstream);
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  createGateway().listen(PORT, HOST, () => {
    console.log(`IDE gateway on http://${HOST}:${PORT} → ${TARGET.origin} (only /api/ide/* and the GitLab webhook are forwarded)`);
  });
}
