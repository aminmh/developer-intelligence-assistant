import type { Express, Response } from 'express';
import { randomUUID } from 'node:crypto';
import { createCredentialHelper } from './codeQualityRoutes';
import { moduleRoutes, moduleRunning } from './modules';

/**
 * Sentry as a runtime evidence source: per-project connection, sync and imported issues.
 * Contract: .archcore/runtime-telemetry/sentry-runtime-evidence.spec.md
 *
 * The Sentry token lives in the OS credential store behind the desktop helper. Only this server
 * reads it, per sync, and hands it to the Python service in the X-Sentry-Token header; it is
 * never returned to a browser.
 */
type AuthUser = { sub: string; email?: string; name?: string } | null;

export type SentryRouteDependencies = {
  apiUrl: string;
  internalSecret: string;
  helperUrl: string;
  webOrigin: string;
  getUser: (response: Response) => AuthUser;
  canAccessProject: (user: AuthUser, projectId: string) => boolean;
  /** Operator or admin of the project: may change the connection and start a sync. */
  canOperateProject?: (user: AuthUser, projectId: string) => boolean;
  /** How often to sync every connected project; 0 disables it. Default 10 minutes. */
  syncIntervalMs?: number;
};

const SCHEDULE_USER = { sub: 'system:sentry-sync' };
const RUN_STATUSES = new Set(['queued', 'running', 'succeeded', 'failed', 'cancelled']);

export function registerSentryRoutes(server: Express, dependencies: SentryRouteDependencies) {
  const app = moduleRoutes(server, 'check-ins');
  const { helperAuthorization } = createCredentialHelper(dependencies);
  const forward = (path: string, user: AuthUser, init: RequestInit = {}) => fetch(`${dependencies.apiUrl}${path}`, {
    ...init,
    headers: {
      'X-Internal-Secret': dependencies.internalSecret,
      ...(user?.sub ? { 'X-User-Id': user.sub } : {}),
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init.headers as Record<string, string> || {}),
    },
  });
  const reply = async (res: Response, upstream: globalThis.Response, fallback: string) =>
    res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: fallback })));
  const reader = (res: Response, projectId: string) => {
    const user = dependencies.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use Runtime.' }); return null; }
    if (!dependencies.canAccessProject(user, projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    return user;
  };
  const operator = (res: Response, projectId: string) => {
    const user = reader(res, projectId);
    if (!user) return null;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, projectId)) {
      res.status(403).json({ detail: 'Operator access is required to change the Sentry connection or sync it.' });
      return null;
    }
    return user;
  };
  const sentryPath = (projectId: string, suffix = '') => `/telemetry/sentry/${encodeURIComponent(projectId)}${suffix}`;
  const callHelper = async (projectId: string, credentialId: string,
    operation: 'code-quality-sentry-manage' | 'code-quality-sentry-fetch', method: 'POST' | 'DELETE',
    body: Record<string, unknown>) => {
    const authorization = helperAuthorization(operation, credentialId, projectId);
    const path = operation === 'code-quality-sentry-fetch' ? '/code-quality-sentry-use' : '/code-quality-sentry';
    const response = await fetch(dependencies.helperUrl + path, {
      method,
      headers: { Origin: dependencies.webOrigin, Authorization: 'Bearer ' + authorization, 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, project_id: projectId, target_id: credentialId }),
      signal: AbortSignal.timeout(15_000),
    });
    const data = await response.json().catch(() => ({ detail: 'The desktop OS credential helper returned an invalid response.' })) as any;
    if (response.status === 404) {
      // A helper started before Sentry support has no Sentry endpoints.
      data.detail = 'The desktop credential helper does not support Sentry tokens yet. Restart it (just up) and retry.';
    }
    return { response, data };
  };
  const tokenStatus = async (projectId: string, credentialId: string) => {
    try {
      const result = await callHelper(projectId, credentialId, 'code-quality-sentry-manage', 'POST', { action: 'status' });
      return result.response.ok ? result.data : { saved: false, detail: result.data.detail };
    } catch {
      return { saved: false, detail: 'The host OS credential helper is unavailable. Restart the local helper and retry.' };
    }
  };
  const connectionOf = async (projectId: string, user: AuthUser) => {
    const upstream = await forward(sentryPath(projectId, '/connection'), user);
    const data = await upstream.json().catch(() => ({})) as any;
    return { upstream, connection: upstream.ok ? data.connection ?? null : null, data };
  };

  /** Read the token from the OS store and start one sync; the token never leaves this function. */
  const startSync = async (projectId: string, credentialId: string, user: AuthUser, trigger: 'manual' | 'scheduled') => {
    const credential = await callHelper(projectId, credentialId, 'code-quality-sentry-fetch', 'POST', {});
    if (!credential.response.ok || typeof credential.data.token !== 'string') {
      return { status: credential.response.status || 503,
        data: { detail: credential.data.detail || 'The saved Sentry token could not be read from the OS credential store.' } };
    }
    const upstream = await forward(`${sentryPath(projectId, '/sync')}?trigger=${trigger}`, user,
      { method: 'POST', headers: { 'X-Sentry-Token': credential.data.token } });
    return { status: upstream.status, data: await upstream.json().catch(() => ({ detail: 'The Sentry sync could not start.' })) };
  };

  app.get('/api/runtime/projects/:projectId/sentry', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      const { upstream, connection, data } = await connectionOf(req.params.projectId, user);
      if (!upstream.ok) return res.status(upstream.status).json(data);
      const credential = connection?.credential_id ? await tokenStatus(req.params.projectId, connection.credential_id) : { saved: false };
      return res.json({ connection, credential });
    } catch { return res.status(502).json({ detail: 'Sentry settings are unavailable.' }); }
  });

  app.put('/api/runtime/projects/:projectId/sentry', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const projectId = req.params.projectId;
      const { connection: previous } = await connectionOf(projectId, user);
      const baseUrl = typeof req.body?.base_url === 'string' && req.body.base_url.trim() ? req.body.base_url.trim() : 'https://sentry.io';
      const token = typeof req.body?.token === 'string' ? req.body.token : '';
      const endpointChanged = !!previous && baseUrl.replace(/\/+$/, '') !== previous.base_url;
      if ((!previous || endpointChanged) && !token.trim()) {
        return res.status(422).json({ detail: 'Enter a Sentry auth token for this Sentry URL before saving.' });
      }
      // A token is tied to its Sentry URL: a new URL gets a new credential, never the old token.
      const credentialId = previous && !endpointChanged ? previous.credential_id : randomUUID();
      // The SDK's traces_sample_rate lets Runtime estimate real request volume from sampled traces.
      const sampleRate = typeof req.body?.traces_sample_rate === 'number' ? req.body.traces_sample_rate : null;
      const upstream = await forward(sentryPath(projectId, '/connection'), user, { method: 'PUT', body: JSON.stringify({
        base_url: baseUrl, organization: req.body?.organization, sentry_project: req.body?.sentry_project, credential_id: credentialId,
        traces_sample_rate: sampleRate,
      }) });
      const data = await upstream.json().catch(() => ({})) as any;
      if (!upstream.ok || !data.connection) return res.status(upstream.status).json(data);
      if (token.trim()) {
        const saved = await callHelper(projectId, credentialId, 'code-quality-sentry-manage', 'POST', { action: 'save', token });
        if (!saved.response.ok) {
          await (previous
            ? forward(sentryPath(projectId, '/connection'), user, { method: 'PUT', body: JSON.stringify({
              base_url: previous.base_url, organization: previous.organization, sentry_project: previous.sentry_project,
              credential_id: previous.credential_id, traces_sample_rate: previous.traces_sample_rate ?? null }) })
            : forward(sentryPath(projectId, '/connection'), user, { method: 'DELETE' })).catch(() => undefined);
          return res.status(saved.response.status).json({ detail: saved.data.detail || 'The Sentry token could not be saved.' });
        }
      }
      if (previous?.credential_id && previous.credential_id !== credentialId) {
        await callHelper(projectId, previous.credential_id, 'code-quality-sentry-manage', 'DELETE', {}).catch(() => undefined);
      }
      return res.json({ connection: data.connection, credential: await tokenStatus(projectId, credentialId) });
    } catch { return res.status(502).json({ detail: 'Sentry settings could not be saved.' }); }
  });

  app.delete('/api/runtime/projects/:projectId/sentry', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const { connection } = await connectionOf(req.params.projectId, user);
      if (connection?.credential_id) {
        const removed = await callHelper(req.params.projectId, connection.credential_id, 'code-quality-sentry-manage', 'DELETE', {});
        if (!removed.response.ok) return res.status(removed.response.status).json({ detail: removed.data.detail });
      }
      return await reply(res, await forward(sentryPath(req.params.projectId, '/connection'), user, { method: 'DELETE' }),
        'The Sentry connection could not be removed.');
    } catch { return res.status(502).json({ detail: 'The Sentry connection could not be removed.' }); }
  });

  app.post('/api/runtime/projects/:projectId/sentry/sync', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const { connection } = await connectionOf(req.params.projectId, user);
      if (!connection?.credential_id) return res.status(404).json({ detail: 'Connect a Sentry project first.' });
      const result = await startSync(req.params.projectId, connection.credential_id, user, 'manual');
      return res.status(result.status).json(result.data);
    } catch { return res.status(502).json({ detail: 'The Sentry sync could not start.' }); }
  });

  app.get('/api/runtime/projects/:projectId/sentry/issues', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      const params = new URLSearchParams();
      if (typeof req.query.revision_id === 'string' && /^rev_[0-9a-f]{32}$/.test(req.query.revision_id)) params.set('revision_id', req.query.revision_id);
      const limit = Number(req.query.limit);
      if (Number.isInteger(limit) && limit >= 1 && limit <= 1000) params.set('limit', String(limit));
      return await reply(res, await forward(sentryPath(req.params.projectId, `/issues${params.size ? `?${params}` : ''}`), user),
        'Sentry issues are unavailable.');
    } catch { return res.status(502).json({ detail: 'Sentry issues are unavailable.' }); }
  });

  // The code of the handler a slow-query issue's request runs in.
  app.get('/api/runtime/projects/:projectId/sentry/issues/:issueId/source', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(req.params.issueId)) return res.status(400).json({ detail: 'The issue id is not valid.' });
      return await reply(res, await forward(sentryPath(req.params.projectId, `/issues/${req.params.issueId}/source`), user),
        'The source is unavailable.');
    } catch { return res.status(502).json({ detail: 'The source is unavailable.' }); }
  });

  // Background runs of a project belong to the core, whichever modules run (.archcore/runs/analysis-run-store.spec.md clause 13).
  server.get('/api/runtime/projects/:projectId/runs', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      const params = new URLSearchParams({ project_id: req.params.projectId });
      if (typeof req.query.type === 'string' && /^[a-z_]{1,64}$/.test(req.query.type)) params.set('type', req.query.type);
      if (typeof req.query.status === 'string' && RUN_STATUSES.has(req.query.status)) params.set('status', req.query.status);
      const limit = Number(req.query.limit);
      if (Number.isInteger(limit) && limit >= 1 && limit <= 200) params.set('limit', String(limit));
      return await reply(res, await forward(`/runs?${params}`, user), 'Runs are unavailable.');
    } catch { return res.status(502).json({ detail: 'Runs are unavailable.' }); }
  });

  // Every 10 minutes, sync each connected project. A stopped helper, a missing token or a sync
  // that is still running only skips that project for this round.
  const runScheduledSync = async () => {
    if (!await moduleRunning(server, 'check-ins')) return;
    try {
      const listed = await forward('/telemetry/sentry/connections', SCHEDULE_USER);
      if (!listed.ok) return;
      const { connections = [] } = await listed.json().catch(() => ({})) as { connections?: { project_id: string; credential_id: string }[] };
      for (const connection of connections) {
        await startSync(connection.project_id, connection.credential_id, SCHEDULE_USER, 'scheduled').catch(() => undefined);
      }
    } catch { /* API unavailable: try again next round */ }
  };
  const interval = dependencies.syncIntervalMs ?? 10 * 60_000;
  if (interval > 0) {
    setTimeout(() => void runScheduledSync(), 45_000).unref?.();
    setInterval(() => void runScheduledSync(), interval).unref?.();
  }
  return { runScheduledSync };
}
