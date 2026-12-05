import type { Express, Response } from 'express';

/**
 * Check-ins of a project, forwarded to the Python service after the project access check.
 * Contract: .archcore/check-in-calendar/check-in-lifecycle.spec.md (internal API surface).
 *
 * The Python service trusts the internal secret only, so this server is where access is decided:
 * any project member may read and move the project's check-ins; only operators set its default
 * owner. A check-in is always fetched first and must belong to the project in the URL.
 */
type AuthUser = { sub: string; email?: string; name?: string } | null;

export type CheckInRouteDependencies = {
  apiUrl: string;
  internalSecret: string;
  getUser: (response: Response) => AuthUser;
  canAccessProject: (user: AuthUser, projectId: string) => boolean;
  /** Operator or admin of the project: may set the default owner of new check-ins. */
  canOperateProject?: (user: AuthUser, projectId: string) => boolean;
};

const STATUSES = new Set(['open', 'in_progress', 'awaiting_verification', 'resolved', 'snoozed', 'dismissed']);
const CHECK_IN_ID = /^ci_[0-9A-Za-z]{1,64}$/;
const TRANSITION_FIELDS = ['status', 'reason', 'note', 'snooze_until'] as const;

export function registerCheckInRoutes(app: Express, dependencies: CheckInRouteDependencies) {
  const forward = (path: string, user: AuthUser, init: RequestInit = {}) => fetch(`${dependencies.apiUrl}${path}`, {
    ...init,
    headers: {
      'X-Internal-Secret': dependencies.internalSecret,
      ...(user?.sub ? { 'X-User-Id': user.sub } : {}),
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
    },
  });
  const reply = async (res: Response, upstream: globalThis.Response, fallback: string) =>
    res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: fallback })));
  const reader = (res: Response, projectId: string) => {
    const user = dependencies.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use check-ins.' }); return null; }
    if (!dependencies.canAccessProject(user, projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    return user;
  };
  const operator = (res: Response, projectId: string) => {
    const user = reader(res, projectId);
    if (!user) return null;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, projectId)) {
      res.status(403).json({ detail: 'Operator access is required to set the default check-in owner.' });
      return null;
    }
    return user;
  };
  /** The check-in, or null after answering 400/404 when the id is malformed or belongs elsewhere. */
  const checkInOf = async (res: Response, projectId: string, checkInId: string, user: AuthUser) => {
    if (!CHECK_IN_ID.test(checkInId)) { res.status(400).json({ detail: 'Invalid check-in id.' }); return null; }
    const upstream = await forward(`/checkins/${encodeURIComponent(checkInId)}`, user);
    if (!upstream.ok) { await reply(res, upstream, 'The check-in is unavailable.'); return null; }
    const data = await upstream.json() as { check_in?: { project_id?: string } };
    if (data.check_in?.project_id !== projectId) { res.status(404).json({ detail: 'Check-in not found.' }); return null; }
    return data;
  };
  const ownerPath = (projectId: string) => `/checkins/projects/${encodeURIComponent(projectId)}/owner`;

  app.get('/api/runtime/projects/:projectId/checkins', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      const params = new URLSearchParams({ project_id: req.params.projectId });
      if (typeof req.query.status === 'string' && STATUSES.has(req.query.status)) params.set('status', req.query.status);
      if (req.query.owner === 'mine') params.set('owner_sub', user.sub);
      const limit = Number(req.query.limit);
      if (Number.isInteger(limit) && limit >= 1 && limit <= 1000) params.set('limit', String(limit));
      return await reply(res, await forward(`/checkins?${params}`, user), 'Check-ins are unavailable.');
    } catch { return res.status(502).json({ detail: 'Check-ins are unavailable.' }); }
  });

  // Registered before /:checkInId so "owner" is never read as a check-in id.
  app.get('/api/runtime/projects/:projectId/checkins/owner', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(ownerPath(req.params.projectId), user), 'The default owner is unavailable.');
    } catch { return res.status(502).json({ detail: 'The default owner is unavailable.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/owner', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const owner = req.body?.owner_sub;
      if (owner !== null && owner !== undefined && (typeof owner !== 'string' || owner.length > 255)) {
        return res.status(400).json({ detail: 'owner_sub must be a user id or null.' });
      }
      return await reply(res, await forward(ownerPath(req.params.projectId), user,
        { method: 'PUT', body: JSON.stringify({ owner_sub: owner || null }) }), 'The default owner could not be saved.');
    } catch { return res.status(502).json({ detail: 'The default owner could not be saved.' }); }
  });

  app.get('/api/runtime/projects/:projectId/checkins/:checkInId', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      const data = await checkInOf(res, req.params.projectId, req.params.checkInId, user); if (!data) return;
      return res.json(data);
    } catch { return res.status(502).json({ detail: 'The check-in is unavailable.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/:checkInId/transition', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      if (!await checkInOf(res, req.params.projectId, req.params.checkInId, user)) return;
      const body = Object.fromEntries(TRANSITION_FIELDS
        .filter((key) => typeof req.body?.[key] === 'string')
        .map((key) => [key, req.body[key]]));
      return await reply(res, await forward(`/checkins/${encodeURIComponent(req.params.checkInId)}/transition`, user,
        { method: 'POST', body: JSON.stringify(body) }), 'The check-in could not be updated.');
    } catch { return res.status(502).json({ detail: 'The check-in could not be updated.' }); }
  });

  // AI root cause (.archcore/check-in-calendar/check-in-root-cause.spec.md). The provider is never taken from the
  // browser: the Python service uses the remote model under the project's remote-source consent.
  const analysisPath = (checkInId: string) => `/checkins/${encodeURIComponent(checkInId)}/analysis`;

  app.get('/api/runtime/projects/:projectId/checkins/:checkInId/analysis', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      if (!await checkInOf(res, req.params.projectId, req.params.checkInId, user)) return;
      return await reply(res, await forward(analysisPath(req.params.checkInId), user), 'The analysis is unavailable.');
    } catch { return res.status(502).json({ detail: 'The analysis is unavailable.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/:checkInId/analysis', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      if (!await checkInOf(res, req.params.projectId, req.params.checkInId, user)) return;
      return await reply(res, await forward(analysisPath(req.params.checkInId), user, { method: 'POST' }),
        'The analysis could not be made.');
    } catch { return res.status(502).json({ detail: 'The analysis could not be made.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/:checkInId/analysis/rating', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      if (!await checkInOf(res, req.params.projectId, req.params.checkInId, user)) return;
      const rating = req.body?.rating;
      if (rating !== 'helpful' && rating !== 'not_helpful') return res.status(400).json({ detail: 'Rate helpful or not_helpful.' });
      return await reply(res, await forward(`${analysisPath(req.params.checkInId)}/rating`, user,
        { method: 'PUT', body: JSON.stringify({ rating }) }), 'The rating could not be saved.');
    } catch { return res.status(502).json({ detail: 'The rating could not be saved.' }); }
  });
}
