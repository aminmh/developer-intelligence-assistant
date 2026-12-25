/** A minimal IDE API harness: registered routes, a token check, and a stubbed Python service. */
import assert from 'node:assert/strict';
import { registerIdeApi } from '../src/server/ideRoutes';

type Handler = (...args: any[]) => any;
const ORIGIN = 'http://localhost:3000';

export function ideApi(access: string[], { operate = [] as string[], tokenUser = { sub: 'alice' } as Record<string, any> } = {}) {
  const routes = new Map<string, Handler>();
  let middleware: Handler | undefined;
  const app = {
    use: (_path: string, handler: Handler) => { middleware = handler; },
    ...Object.fromEntries(['get', 'post', 'put', 'delete'].map((method) => [method,
      (route: string, ...handlers: Handler[]) => routes.set(`${method.toUpperCase()} ${route}`, handlers.at(-1)!)])),
  };
  registerIdeApi(app as any, {
    apiUrl: 'http://python-api', internalSecret: 's'.repeat(40), webOrigin: ORIGIN,
    userForToken: (header: string | undefined) => (header === 'Bearer good' ? tokenUser : null),
    canAccessProject: (_user: unknown, projectId: string) => access.includes(projectId),
    canManageProject: () => false,
    canOperateProject: (_user: unknown, projectId: string) => operate.includes(projectId),
  } as any);
  const call = async (route: string, req: Record<string, any> = {}) => {
    const res = { statusCode: 200, body: undefined as any, locals: {} as Record<string, unknown>,
      status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; },
      // a streamed answer: what was written, and what to do when the reader leaves
      headersSent: false, sent: '', leave: () => {}, on(name: string, handler: () => void) { if (name === 'close') this.leave = handler; return this; },
      writeHead(code: number) { this.statusCode = code; this.headersSent = true; return this; },
      write(part: Uint8Array) { this.sent += Buffer.from(part).toString(); return true; }, end() { return this; } };
    const headers: Record<string, string> = { authorization: 'Bearer good', origin: ORIGIN, ...(req.headers || {}) };
    const request = { method: route.split(' ')[0], params: {}, query: {}, body: {}, ...req, get: (name: string) => headers[name.toLowerCase()] };
    let passed = false;
    await middleware!(request, res, () => { passed = true; });
    if (passed) await routes.get(route)!(request, res);
    return res;
  };
  return { call };
}

/** Replace fetch with a stub answering ``handler(url)``; ``run`` receives the calls made. */
export async function withPython(handler: (url: string) => [number, unknown] | unknown, run: (calls: string[]) => Promise<void>) {
  const original = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method || 'GET'} ${url}`);
    assert.equal((init?.headers as Record<string, string>)['X-Internal-Secret'], 's'.repeat(40));
    const answer = handler(url);
    const [status, body] = Array.isArray(answer) && typeof answer[0] === 'number' ? answer as [number, unknown] : [200, answer];
    return new Response(JSON.stringify(body ?? {}), { status });
  }) as typeof fetch;
  try { await run(calls); } finally { globalThis.fetch = original; }
}
