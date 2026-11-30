import type { Express, Request, Response, NextFunction } from 'express';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { assetPath, safeKind } from '../bugReportFields';

export function serverFrames(error: unknown) {
  if (!(error instanceof Error)) return [];
  const frames = [];
  for (const row of (error.stack || '').split('\n').slice(1, 32)) {
    const match = row.match(/(?:^\s*at (?:.*? \()?)(.+):(\d+):(\d+)\)?$/);
    if (!match) continue;
    const filename = match[1].startsWith('file://') ? fileURLToPath(match[1]) : match[1];
    const relative = path.relative(process.cwd(), filename);
    if (/^(?:server\.ts|src\/server\/(?:[\w-]+\/)*[\w-]+\.ts)$/.test(relative))
      frames.push({ path: `web/${relative}`, line: +match[2], column: +match[3] });
    if (frames.length === 6) break;
  }
  return frames;
}

export function registerBugReporting(app: Express, api: string, secret: string, admin: (res: Response) => boolean) {
  const prefix = '/api/bug-reporting';
  const fatalFile = path.resolve('data/bug-report-fatal.json');
  let consentGeneration: number | null = null;
  let settingChange = 0;
  let recovering = false;
  const forgetFatal = () => { try { fs.unlinkSync(fatalFile); } catch { /* No stored crash. */ } };
  const upstream = async (method: string, body?: object, suffix = '') => {
    if (!secret) throw new Error('Reporting unavailable');
    return fetch(`${api}/bug-reporting${suffix}`, { method, redirect: 'error', signal: AbortSignal.timeout(6000),
      headers: { 'X-Internal-Secret': secret, 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) });
  };
  const remember = (state: {active:boolean;generation:number}) => {
    consentGeneration = state.active && Number.isSafeInteger(state.generation) ? state.generation : null;
    if (consentGeneration === null) forgetFatal();
  };
  const recover = async () => {
    if (recovering) return;
    recovering = true;
    const revision = settingChange;
    try {
      const status = await upstream('GET');
      if (!status.ok || revision !== settingChange) return;
      const state = await status.json();
      if (revision !== settingChange) return;
      remember(state);
      if (consentGeneration === null || !fs.existsSync(fatalFile)) return;
      const record = JSON.parse(fs.readFileSync(fatalFile, 'utf8'));
      if (record.generation !== consentGeneration) { forgetFatal(); return; }
      const response = await upstream('POST', record, '/events');
      if (response.ok || response.status === 422) forgetFatal();
    } catch { /* A temporary outage leaves the crash available for a later retry. */ }
    finally { recovering = false; }
  };
  void recover();
  setInterval(recover, 60_000).unref();
  app.use(prefix, (_req, res, next) => { res.set('Cache-Control', 'no-store'); next(); });
  const sameOrigin = (req: Request) => req.get('origin') === (process.env.WEB_ORIGIN || 'http://localhost:3000');
  for (const consent of [true, false]) app.get(consent ? `${prefix}/consent` : prefix, async (_req, res) => {
    if (!consent && !admin(res)) return res.sendStatus(403);
    try {
      const response = await upstream('GET');
      if (!response.ok) return res.sendStatus(503);
      const state = await response.json();
      res.json(consent ? { active: state.active, generation: state.generation } : state);
    } catch { res.sendStatus(503); }
  });
  app.put(prefix, async (req, res) => {
    if (!admin(res) || !sameOrigin(req)) return res.sendStatus(403);
    if (!req.is('application/json') || typeof req.body?.active !== 'boolean') return res.sendStatus(400);
    settingChange++;
    consentGeneration = null;
    try {
      const response = await upstream('PUT', { active: req.body.active });
      if (!response.ok) return res.sendStatus(503);
      const state = await response.json();
      remember(state);
      res.json(state);
    } catch { res.sendStatus(503); }
  });
  const assets = new Set(fs.existsSync('dist/assets') ? fs.readdirSync('dist/assets').map(name => `assets/${name}`) : []);
  app.post(`${prefix}/events`, async (req, res) => {
    if (!sameOrigin(req)) return res.sendStatus(403);
    const { operation, frames, kind, generation } = req.body || {};
    if (!req.is('application/json') || !['render','interaction'].includes(operation) ||
      !['TypeError','RangeError','SyntaxError','ReferenceError','Error','AssertionError','UnexpectedError'].includes(kind) ||
      !Array.isArray(frames) || !frames.length || frames.length > 6 || frames.some(f => !f || !assets.has(f.path) || !assetPath.test(f.path) ||
        ![f.line,f.column].every(value => Number.isInteger(value) && value > 0 && value <= 10_000_000))) return res.sendStatus(400);
    try {
      if (!Number.isSafeInteger(generation) || generation < 0) return res.sendStatus(400);
      const response = await upstream('POST', { component:'ui', operation, kind, generation, frames: frames.map(({path,line,column}) => ({path,line,column})),
        steps:[operation === 'render' ? 'ui.render' : 'ui.interaction'] }, '/events');
      res.sendStatus(response.ok ? 204 : 503);
    } catch { res.sendStatus(503); }
  });
  let next = 0;
  const capture = (error: unknown, operation: 'request' | 'process') => {
    try {
      if (consentGeneration === null || (operation !== 'process' && Date.now() < next) || !(error instanceof Error) || error.name === 'AbortError' || error.message === 'fetch failed') return;
      const frames = serverFrames(error);
      if (!frames.length) return;
      next = Date.now() + 500;
      const event = { component:'web', operation, kind:safeKind(error), frames, generation:consentGeneration, steps: operation === 'request' ? ['request.started'] : [] };
      if (operation === 'process') {
        if (fs.existsSync(path.dirname(fatalFile))) fs.writeFileSync(fatalFile, JSON.stringify(event), {mode:0o600});
      } else void upstream('POST', event, '/events').catch(() => {});
    } catch { /* Leave application error handling intact. */ }
  };
  return { capture, middleware: (error: Error, req: Request, _res: Response, next: NextFunction) => {
    if (!req.path.startsWith(prefix) && (!(error as any).status || (error as any).status >= 500)) capture(error, 'request');
    next(error);
  } };
}
