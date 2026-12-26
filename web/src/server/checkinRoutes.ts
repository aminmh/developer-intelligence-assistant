import type { Express, Response } from 'express';
import { moduleRoutes } from './modules';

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
  /** Event and calendar feed tokens in the auth store (check-in-event-tokens-and-calendar-feed spec). */
  tokens?: CheckInTokenFunctions;
};

type User = { sub: string; email?: string; name?: string };
export type CheckInTokenFunctions = {
  issueEventToken: (issuer: User, projectId: string, name: string) => { token: string; row: unknown };
  listEventTokens: (projectId: string) => unknown[];
  revokeEventToken: (projectId: string, tokenId: string) => boolean;
  issueFeedToken?: (user: User) => { token: string; created_at: string };
  feedTokenStatus?: (user: User) => { created_at: string; last_used_at: string | null } | null;
  revokeFeedToken?: (user: User) => boolean;
};

const STATUSES = new Set(['open', 'in_progress', 'awaiting_verification', 'resolved', 'snoozed', 'dismissed']);
const CHECK_IN_ID = /^ci_[0-9A-Za-z]{1,64}$/;
const TRANSITION_FIELDS = ['status', 'reason', 'note', 'snooze_until'] as const;
const PLAN_TASK_ID = /^ipt_[0-9a-f]{32}$/;
// `done` is not here: only a task's evidence closes it.
const PLAN_TASK_MOVES = new Set(['proposed', 'accepted', 'in_progress', 'dropped']);
const ROADMAP_CARD_ID = /^irc_[0-9a-f]{32}$/;
const ROADMAP_COLUMNS = new Set(['todo', 'in_progress', 'done']);

export function registerCheckInRoutes(server: Express, dependencies: CheckInRouteDependencies) {
  const app = moduleRoutes(server, 'check-ins');
  const forward = (path: string, user: AuthUser, init: RequestInit = {}) => fetch(`${dependencies.apiUrl}${path}`, {
    ...init,
    headers: {
      'X-Internal-Secret': dependencies.internalSecret,
      ...(user?.sub ? { 'X-User-Id': user.sub } : {}),
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
    },
  });
  // A bare "Not Found" is FastAPI's answer for a route it does not have, which means the API is older than
  // this web app. Say that instead of leaving the user to guess what was not found.
  const reply = async (res: Response, upstream: globalThis.Response, fallback: string) => {
    const body = await upstream.json().catch(() => ({ detail: fallback })) as { detail?: unknown };
    if (upstream.status === 404 && body?.detail === 'Not Found') {
      return res.status(404).json({ detail: `${fallback.replace(/\.$/, '')}: the API does not offer this check-in feature. Update and restart the API service.` });
    }
    return res.status(upstream.status).json(body);
  };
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
      res.status(403).json({ detail: 'Operator access to this project is required.' });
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

  // Rules, dry runs and the CODEOWNERS owner map (.archcore/check-in-calendar/check-in-rules.spec.md clause 20).
  // Registered before /:checkInId: members read them, operators change or try them.
  const projectPath = (projectId: string, suffix: string) => `/checkins/projects/${encodeURIComponent(projectId)}${suffix}`;
  const RULE_ID = /^[a-z0-9][a-z0-9-]{0,63}$/;
  const isText = (value: unknown, max: number) => typeof value === 'string' && value.length <= max;

  app.get('/api/runtime/projects/:projectId/checkins/rules', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(projectPath(req.params.projectId, '/rules'), user), 'Rules are unavailable.');
    } catch { return res.status(502).json({ detail: 'Rules are unavailable.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/rules', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const rules = req.body?.rules;
      if (!Array.isArray(rules) || rules.length > 50 || !rules.every((rule) => isText(rule, 16_384))) {
        return res.status(400).json({ detail: 'rules must be a list of at most 50 YAML texts.' });
      }
      return await reply(res, await forward(projectPath(req.params.projectId, '/rules'), user,
        { method: 'PUT', body: JSON.stringify({ rules }) }), 'The rules could not be saved.');
    } catch { return res.status(502).json({ detail: 'The rules could not be saved.' }); }
  });

  app.get('/api/runtime/projects/:projectId/checkins/rules/:ruleId/versions', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      if (!RULE_ID.test(req.params.ruleId)) return res.status(400).json({ detail: 'Invalid rule id.' });
      return await reply(res, await forward(projectPath(req.params.projectId, `/rules/${req.params.ruleId}/versions`), user),
        'Rule versions are unavailable.');
    } catch { return res.status(502).json({ detail: 'Rule versions are unavailable.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/rules/dry-run', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const rule = req.body?.rule;
      if (!isText(rule, 16_384)) return res.status(400).json({ detail: 'rule must be YAML text.' });
      return await reply(res, await forward(projectPath(req.params.projectId, '/rules/dry-run'), user,
        { method: 'POST', body: JSON.stringify({ rule }) }), 'The rule could not be tried.');
    } catch { return res.status(502).json({ detail: 'The rule could not be tried.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/rules/draft', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const description = req.body?.description;
      if (typeof description !== 'string' || !description.trim() || description.length > 1500) {
        return res.status(400).json({ detail: 'description must be 1 to 1500 characters.' });
      }
      return await reply(res, await forward(projectPath(req.params.projectId, '/rules/draft'), user,
        { method: 'POST', body: JSON.stringify({ description }) }), 'The rule could not be drafted.');
    } catch { return res.status(502).json({ detail: 'The rule could not be drafted.' }); }
  });

  app.get('/api/runtime/projects/:projectId/checkins/owner-map', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(projectPath(req.params.projectId, '/owner-map'), user), 'The owner map is unavailable.');
    } catch { return res.status(502).json({ detail: 'The owner map is unavailable.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/owner-map', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const ownerMap = req.body?.owner_map;
      if (!ownerMap || typeof ownerMap !== 'object' || Array.isArray(ownerMap)
        || Object.keys(ownerMap).length > 500 || !Object.values(ownerMap).every((sub) => isText(sub, 255))) {
        return res.status(400).json({ detail: 'owner_map must map CODEOWNERS handles to member ids.' });
      }
      return await reply(res, await forward(projectPath(req.params.projectId, '/owner-map'), user,
        { method: 'PUT', body: JSON.stringify({ owner_map: ownerMap }) }), 'The owner map could not be saved.');
    } catch { return res.status(502).json({ detail: 'The owner map could not be saved.' }); }
  });

  // Event tokens: operators let scripts post custom events for this project; the text is shown once.
  const TOKEN_ID = /^[0-9a-f]{24}$/;
  const tokens = dependencies.tokens;
  app.get('/api/runtime/projects/:projectId/checkins/event-tokens', (req, res) => {
    const user = operator(res, req.params.projectId); if (!user) return;
    if (!tokens) return res.status(503).json({ detail: 'Event tokens are not available.' });
    return res.json({ tokens: tokens.listEventTokens(req.params.projectId) });
  });
  app.post('/api/runtime/projects/:projectId/checkins/event-tokens', (req, res) => {
    const user = operator(res, req.params.projectId); if (!user) return;
    if (!tokens) return res.status(503).json({ detail: 'Event tokens are not available.' });
    const name = typeof req.body?.name === 'string' ? req.body.name : '';
    try { return res.status(201).json(tokens.issueEventToken(user, req.params.projectId, name)); }
    catch (error) { return res.status(409).json({ detail: error instanceof Error ? error.message : 'The token could not be created.' }); }
  });
  app.delete('/api/runtime/projects/:projectId/checkins/event-tokens/:tokenId', (req, res) => {
    const user = operator(res, req.params.projectId); if (!user) return;
    if (!tokens) return res.status(503).json({ detail: 'Event tokens are not available.' });
    if (!TOKEN_ID.test(req.params.tokenId) || !tokens.revokeEventToken(req.params.projectId, req.params.tokenId)) {
      return res.status(404).json({ detail: 'Event token not found.' });
    }
    return res.json({ revoked: true });
  });

  // The personal calendar feed address: one per user, replaced on each request, shown once.
  const signedIn = (res: Response) => {
    const user = dependencies.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use check-ins.' }); return null; }
    return user;
  };
  app.get('/api/checkins/feed-token', (_req, res) => {
    const user = signedIn(res); if (!user) return;
    if (!tokens?.feedTokenStatus) return res.status(503).json({ detail: 'Calendar feeds are not available.' });
    return res.json({ feed: tokens.feedTokenStatus(user) });
  });
  app.post('/api/checkins/feed-token', (_req, res) => {
    const user = signedIn(res); if (!user) return;
    if (!tokens?.issueFeedToken) return res.status(503).json({ detail: 'Calendar feeds are not available.' });
    const { token, created_at: createdAt } = tokens.issueFeedToken(user);
    return res.status(201).json({ token, created_at: createdAt, path: `/api/checkin-feed/${token}.ics` });
  });
  app.delete('/api/checkins/feed-token', (_req, res) => {
    const user = signedIn(res); if (!user) return;
    if (!tokens?.revokeFeedToken) return res.status(503).json({ detail: 'Calendar feeds are not available.' });
    return res.json({ revoked: tokens.revokeFeedToken(user) });
  });

  // The daily digest and weekly budget of the signed-in user (check-in-digest-and-noise-budget spec).
  app.get('/api/checkins/digest', async (_req, res) => {
    try {
      const user = signedIn(res); if (!user) return;
      return await reply(res, await forward('/checkins/digest/subscription', user), 'The digest settings are unavailable.');
    } catch { return res.status(502).json({ detail: 'The digest settings are unavailable.' }); }
  });
  app.put('/api/checkins/digest', async (req, res) => {
    try {
      const user = signedIn(res); if (!user) return;
      const { email, hour_utc: hour, weekly_budget: budget } = req.body ?? {};
      if (!isText(email, 254) || !Number.isInteger(hour) || hour < 0 || hour > 23
        || (budget !== undefined && budget !== null && !Number.isInteger(budget))) {
        return res.status(400).json({ detail: 'Give an e-mail address, a UTC hour from 0 to 23 and a whole weekly budget.' });
      }
      return await reply(res, await forward('/checkins/digest/subscription', user, { method: 'PUT',
        body: JSON.stringify({ email, hour_utc: hour, ...(budget === undefined || budget === null ? {} : { weekly_budget: budget }) }) }),
      'The digest settings could not be saved.');
    } catch { return res.status(502).json({ detail: 'The digest settings could not be saved.' }); }
  });
  app.delete('/api/checkins/digest', async (_req, res) => {
    try {
      const user = signedIn(res); if (!user) return;
      return await reply(res, await forward('/checkins/digest/subscription', user, { method: 'DELETE' }),
        'The digest could not be turned off.');
    } catch { return res.status(502).json({ detail: 'The digest could not be turned off.' }); }
  });
  app.get('/api/checkins/digest/preview', async (_req, res) => {
    try {
      const user = signedIn(res); if (!user) return;
      return await reply(res, await forward('/checkins/digest/preview', user), 'The digest preview is unavailable.');
    } catch { return res.status(502).json({ detail: 'The digest preview is unavailable.' }); }
  });
  app.get('/api/runtime/projects/:projectId/checkins/rules/stats', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(projectPath(req.params.projectId, '/rules/stats'), user), 'Rule stats are unavailable.');
    } catch { return res.status(502).json({ detail: 'Rule stats are unavailable.' }); }
  });

  // Project improvement plan (.archcore/check-in-calendar/check-in-improvement-plan.spec.md). Registered before the
  // check-in routes so `plan` is never read as a check-in id. Members read it, refresh it and move tasks; writing a
  // version (team-wide, spends remote calls), assigning and settings are for operators.
  const planPath = (projectId: string, suffix = '') => projectPath(projectId, `/plan${suffix}`);
  const PLAN_DATE = /^\d{4}-\d{2}-\d{2}$/;

  app.get('/api/runtime/projects/:projectId/checkins/plan', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(planPath(req.params.projectId), user), 'The plan is unavailable.');
    } catch { return res.status(502).json({ detail: 'The plan is unavailable.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/plan', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const body: Record<string, string> = {};
      for (const key of ['period_from', 'period_to'] as const) {
        const value = req.body?.[key];
        if (value === undefined || value === null || value === '') continue;
        if (typeof value !== 'string' || !PLAN_DATE.test(value)) return res.status(400).json({ detail: 'The evidence period needs dates as YYYY-MM-DD.' });
        body[key] = value;
      }
      return await reply(res, await forward(planPath(req.params.projectId), user, { method: 'POST', body: JSON.stringify(body) }),
        'The plan could not be started.');
    } catch { return res.status(502).json({ detail: 'The plan could not be started.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/plan/refresh', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(planPath(req.params.projectId, '/refresh'), user, { method: 'POST' }),
        'The plan could not be refreshed.');
    } catch { return res.status(502).json({ detail: 'The plan could not be refreshed.' }); }
  });

  app.get('/api/runtime/projects/:projectId/checkins/plan/history', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(planPath(req.params.projectId, '/history'), user), 'Plan history is unavailable.');
    } catch { return res.status(502).json({ detail: 'Plan history is unavailable.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/plan/tasks/:taskId', async (req, res) => {
    try {
      const assigning = req.body?.assign === true;
      const user = (assigning ? operator : reader)(res, req.params.projectId); if (!user) return;
      if (!PLAN_TASK_ID.test(req.params.taskId)) return res.status(400).json({ detail: 'Invalid plan task id.' });
      const status = req.body?.status;
      if (status !== undefined && !PLAN_TASK_MOVES.has(status)) return res.status(400).json({ detail: 'Unknown plan task status.' });
      const owner = req.body?.owner_sub;
      if (assigning && owner !== null && (typeof owner !== 'string' || owner.length > 255)) {
        return res.status(400).json({ detail: 'An owner is a member id or null.' });
      }
      const body = { ...(status !== undefined ? { status } : {}), ...(assigning ? { assign: true, owner_sub: owner } : {}) };
      return await reply(res, await forward(planPath(req.params.projectId, `/tasks/${req.params.taskId}`), user,
        { method: 'PUT', body: JSON.stringify(body) }), 'The plan task could not be updated.');
    } catch { return res.status(502).json({ detail: 'The plan task could not be updated.' }); }
  });

  app.get('/api/runtime/projects/:projectId/checkins/plan/settings', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(planPath(req.params.projectId, '/settings'), user), 'Plan settings are unavailable.');
    } catch { return res.status(502).json({ detail: 'Plan settings are unavailable.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/plan/settings', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const { weekly_refresh: weekly, auto_regenerate: auto } = req.body ?? {};
      if (typeof weekly !== 'boolean' || typeof auto !== 'boolean') {
        return res.status(400).json({ detail: 'Plan settings are two switches: weekly_refresh and auto_regenerate.' });
      }
      return await reply(res, await forward(planPath(req.params.projectId, '/settings'), user,
        { method: 'PUT', body: JSON.stringify({ weekly_refresh: weekly, auto_regenerate: auto }) }), 'Plan settings could not be saved.');
    } catch { return res.status(502).json({ detail: 'Plan settings could not be saved.' }); }
  });

  // Plan exports and the roadmap (.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md). Members read,
  // export, move cards and tick steps; saving a plan to the roadmap, assigning and removing cards are for operators.
  app.get('/api/runtime/projects/:projectId/checkins/plan/export', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      const format = req.query?.format === 'txt' ? 'txt' : 'md';
      return await reply(res, await forward(`${planPath(req.params.projectId, '/export')}?format=${format}`, user),
        'The plan could not be exported.');
    } catch { return res.status(502).json({ detail: 'The plan could not be exported.' }); }
  });

  const roadmapPath = (projectId: string, suffix = '') => projectPath(projectId, `/roadmap${suffix}`);
  app.get('/api/runtime/projects/:projectId/checkins/roadmap', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(roadmapPath(req.params.projectId), user), 'The roadmap is unavailable.');
    } catch { return res.status(502).json({ detail: 'The roadmap is unavailable.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/roadmap', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(roadmapPath(req.params.projectId), user, { method: 'POST' }),
        'The plan could not be saved to the roadmap.');
    } catch { return res.status(502).json({ detail: 'The plan could not be saved to the roadmap.' }); }
  });

  app.put('/api/runtime/projects/:projectId/checkins/roadmap/cards/:cardId', async (req, res) => {
    try {
      const assigning = req.body?.assign === true;
      const user = (assigning ? operator : reader)(res, req.params.projectId); if (!user) return;
      if (!ROADMAP_CARD_ID.test(req.params.cardId)) return res.status(400).json({ detail: 'Invalid roadmap card id.' });
      const { column, before, step, done, owner_sub: owner } = req.body ?? {};
      if (column !== undefined && !ROADMAP_COLUMNS.has(column)) return res.status(400).json({ detail: 'Unknown roadmap column.' });
      if (before !== undefined && before !== null && !ROADMAP_CARD_ID.test(before)) return res.status(400).json({ detail: 'Invalid roadmap card id.' });
      if (step !== undefined && (!Number.isInteger(step) || step < 0 || typeof done !== 'boolean')) {
        return res.status(400).json({ detail: 'A step is its number on the card and whether it is done.' });
      }
      if (assigning && owner !== null && (typeof owner !== 'string' || owner.length > 255)) {
        return res.status(400).json({ detail: 'An owner is a member id or null.' });
      }
      const body = {
        ...(column !== undefined ? { column, before: before ?? null } : {}),
        ...(step !== undefined ? { step, done } : {}),
        ...(assigning ? { assign: true, owner_sub: owner } : {}),
      };
      return await reply(res, await forward(roadmapPath(req.params.projectId, `/cards/${req.params.cardId}`), user,
        { method: 'PUT', body: JSON.stringify(body) }), 'The roadmap card could not be updated.');
    } catch { return res.status(502).json({ detail: 'The roadmap card could not be updated.' }); }
  });

  app.delete('/api/runtime/projects/:projectId/checkins/roadmap/cards/:cardId', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      if (!ROADMAP_CARD_ID.test(req.params.cardId)) return res.status(400).json({ detail: 'Invalid roadmap card id.' });
      return await reply(res, await forward(roadmapPath(req.params.projectId, `/cards/${req.params.cardId}`), user,
        { method: 'DELETE' }), 'The roadmap card could not be removed.');
    } catch { return res.status(502).json({ detail: 'The roadmap card could not be removed.' }); }
  });

  // Sentry backlog (.archcore/check-in-calendar/check-in-rules.spec.md 23-26): members see the untouched check-ins of
  // issues older than the first sync; only operators move them off the calendar, with the count they confirmed.
  app.get('/api/runtime/projects/:projectId/checkins/backlog', async (req, res) => {
    try {
      const user = reader(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(projectPath(req.params.projectId, '/backlog'), user), 'The backlog is unavailable.');
    } catch { return res.status(502).json({ detail: 'The backlog is unavailable.' }); }
  });

  app.post('/api/runtime/projects/:projectId/checkins/backlog/release', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const expected = req.body?.expected;
      if (!Number.isInteger(expected) || expected < 1) return res.status(400).json({ detail: 'Confirm how many check-ins to move.' });
      return await reply(res, await forward(projectPath(req.params.projectId, '/backlog/release'), user,
        { method: 'POST', body: JSON.stringify({ expected }) }), 'The backlog could not be moved.');
    } catch { return res.status(502).json({ detail: 'The backlog could not be moved.' }); }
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
