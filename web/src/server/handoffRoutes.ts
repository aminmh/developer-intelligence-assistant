/**
 * Project handoff and re-entry (@.archcore/project-handoff/project-handoff-and-re-entry.spec.md).
 *
 * Membership changes and sign-ins are reported to the Python handoff service as the system user; a failure
 * never fails the membership change, and the 10-minute reconciliation repairs what an event missed (F1).
 * Pass-throughs check project access here and forward only documented fields.
 */
import type { Express, Response } from 'express';
import { moduleRoutes, moduleRunning } from './modules';

type User = { sub: string; email?: string } | null | undefined;
type Membership = { project_id: string; subject: string; role: string | null };

export const HANDOFF_SYSTEM_USER = 'system:handoff';

export interface HandoffDependencies {
  apiUrl: string;
  internalSecret: string;
  getUser: (res: Response) => User;
  canReadProject: (user: User, projectId: string) => boolean;
  isProjectAdmin: (user: User, projectId: string) => boolean;
  /** The caller's project role, sent to the handoff service; global administrators count as admins. */
  projectRole: (user: User, projectId: string) => 'viewer' | 'operator' | 'admin' | null;
  /** Every project membership, for reconciliation. */
  memberships: () => Membership[];
  /** 0 turns the scheduler off (tests). Default 10 minutes. */
  reconcileIntervalMs?: number;
  log?: (message: string) => void;
}

export interface HandoffNotifier {
  membershipChanged: (change: Membership) => Promise<boolean>;
  signedIn: (user: { sub: string; email?: string }) => Promise<boolean>;
  reconcile: () => Promise<boolean>;
}

export function registerHandoffRoutes(server: Express, deps: HandoffDependencies): HandoffNotifier {
  const app = moduleRoutes(server, 'handoff');
  const log = deps.log ?? ((message: string) => console.warn(message));
  const call = (path: string, sub: string, init: RequestInit = {}, timeout = 30_000) => fetch(`${deps.apiUrl}${path}`, {
    ...init,
    headers: { ...(init.headers as Record<string, string> | undefined), 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': sub,
      ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
    signal: AbortSignal.timeout(timeout),
  });
  const system = async (path: string, body: unknown, what: string) => {
    if (!await moduleRunning(server, 'handoff')) return false;   // the reconciliation repairs it once the module is on
    try {
      const response = await call(path, HANDOFF_SYSTEM_USER, { method: 'POST', body: JSON.stringify(body) });
      if (!response.ok) log(`Handoff: ${what} was not recorded (HTTP ${response.status}); the next reconciliation repairs it.`);
      return response.ok;
    } catch {
      log(`Handoff: ${what} was not recorded (service unreachable); the next reconciliation repairs it.`);
      return false;
    }
  };
  const notifier: HandoffNotifier = {
    membershipChanged: (change) => system('/handoff/memberships/events',
      { project_id: change.project_id, subject: change.subject, role: change.role }, 'a membership change'),
    signedIn: async (user) => (user.email
      ? system('/handoff/identities/oidc', { subject: user.sub, email: user.email }, 'a sign-in e-mail')
      : false),
    reconcile: () => system('/handoff/memberships/reconcile', { memberships: deps.memberships() }, 'the membership reconciliation'),
  };
  const interval = deps.reconcileIntervalMs ?? 10 * 60_000;
  if (interval > 0) {
    setTimeout(() => void notifier.reconcile(), 30_000).unref?.();
    setInterval(() => void notifier.reconcile(), interval).unref?.();
  }

  const signedIn = (res: Response) => {
    const user = deps.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use project handoff.' }); return null; }
    return user;
  };
  const access = (res: Response, projectId: string, admin: boolean) => {
    const user = signedIn(res); if (!user) return null;
    if (!deps.canReadProject(user, projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    if (admin && !deps.isProjectAdmin(user, projectId)) {
      res.status(403).json({ detail: 'Project admin access is required.' }); return null;
    }
    return user;
  };
  const forward = async (res: Response, sub: string, path: string, fallback: string, init: RequestInit = {}, role = '') => {
    try {
      const upstream = await call(path, sub, role ? { ...init, headers: { 'X-Project-Role': role } } : init, 60_000);
      if (upstream.status === 204) return res.status(204).end();
      const data: any = await upstream.json().catch(() => ({ detail: fallback }));
      const body = data && typeof data.detail === 'object' && data.detail ? data.detail : data;
      return res.status(upstream.status).json(body);
    } catch {
      return res.status(502).json({ detail: fallback });
    }
  };
  const project = (projectId: string) => `/handoff/projects/${encodeURIComponent(projectId)}`;

  app.get('/api/handoff/projects/:projectId/assignments', async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user.sub, `${project(req.params.projectId)}/assignments`, 'Assignments are unavailable.');
  });

  app.get('/api/handoff/identities', async (_req, res) => {
    const user = signedIn(res); if (!user) return;
    return forward(res, user.sub, '/handoff/identities', 'Your commit addresses are unavailable.');
  });
  app.put('/api/handoff/identities', async (req, res) => {
    const user = signedIn(res); if (!user) return;
    const email = typeof req.body?.email === 'string' ? req.body.email : '';
    return forward(res, user.sub, '/handoff/identities', 'The address could not be added.',
      { method: 'PUT', body: JSON.stringify({ email }) });
  });
  app.delete('/api/handoff/identities', async (req, res) => {
    const user = signedIn(res); if (!user) return;
    const email = typeof req.query.email === 'string' ? req.query.email : '';
    return forward(res, user.sub, `/handoff/identities?${new URLSearchParams({ email })}`, 'The address could not be removed.',
      { method: 'DELETE' });
  });

  // --- notes, transfers and holds: the caller's role goes along; the service applies the per-note rules.
  const scoped = (method: 'get' | 'post' | 'patch' | 'delete', route: string, upstream: (params: Record<string, string>) => string,
    fallback: string, options: { admin?: boolean; body?: (body: any) => unknown; query?: string[] } = {}) => {
    app[method](`/api/handoff/projects/:projectId${route}`, async (req, res) => {
      const user = access(res, req.params.projectId, Boolean(options.admin)); if (!user) return;
      const role = deps.projectRole(user, req.params.projectId) || 'viewer';
      const query = new URLSearchParams();
      for (const key of options.query || []) if (typeof req.query[key] === 'string') query.set(key, req.query[key] as string);
      const path = `${project(req.params.projectId)}${upstream(req.params)}${query.size ? `?${query}` : ''}`;
      const init: RequestInit = method === 'get' ? {} : { method: method.toUpperCase(),
        ...(options.body ? { body: JSON.stringify(options.body(req.body && typeof req.body === 'object' ? req.body : {})) } : {}) };
      return forward(res, user.sub, path, fallback, init, role);
    });
  };
  const id = (value: string) => encodeURIComponent(value);
  scoped('get', '/notes', () => '/notes', 'Handoff notes are unavailable.', { query: ['since', 'limit'] });
  scoped('post', '/notes', () => '/notes', 'The handoff could not be started.');
  scoped('get', '/notes/:noteId', (p) => `/notes/${id(p.noteId)}`, 'The note is unavailable.');
  scoped('patch', '/notes/:noteId', (p) => `/notes/${id(p.noteId)}`, 'The note could not be saved.', {
    body: (b) => Object.fromEntries(['sections', 'refs', 'successor_sub'].filter((k) => k in b).map((k) => [k, b[k]])) });
  scoped('post', '/notes/:noteId/draft', (p) => `/notes/${id(p.noteId)}/draft`, 'The note could not be drafted.');
  scoped('post', '/notes/:noteId/publish', (p) => `/notes/${id(p.noteId)}/publish`, 'The note could not be published.');
  scoped('post', '/notes/:noteId/withdraw', (p) => `/notes/${id(p.noteId)}/withdraw`, 'The note could not be withdrawn.');
  scoped('get', '/transfers/candidates', () => '/transfers/candidates', 'Open items are unavailable.', { query: ['source'] });
  scoped('post', '/transfers', () => '/transfers', 'The transfer could not be applied.', {
    body: (b) => ({ source_sub: b.source_sub, target_sub: b.target_sub, items: b.items, note_id: b.note_id }) });
  scoped('post', '/transfers/:batchId/undo', (p) => `/transfers/${id(p.batchId)}/undo`, 'The transfer could not be undone.');
  scoped('get', '/unassigned', () => '/unassigned', 'Unassigned items are unavailable.', { admin: true });
  scoped('get', '/holds', () => '/holds', 'Baseline holds are unavailable.', { admin: true });
  // The brief answers for the signed-in caller only (spec clause 44): no member parameter is passed on.
  scoped('get', '/brief', () => '/brief', 'Your brief is unavailable.', { query: ['prose'] });
  scoped('get', '/context', () => '/context', 'Project context is unavailable.');
  scoped('get', '/work-log', () => '/work-log', 'The work log is unavailable.', { query: ['author', 'since', 'limit'] });
  scoped('patch', '/work-log/:entryId', (p) => `/work-log/${id(p.entryId)}`, 'The entry could not be saved.', {
    body: (b) => Object.fromEntries(['goal', 'done', 'decisions', 'dropped', 'open', 'verification_ids', 'commits', 'branch']
      .filter((k) => k in b).map((k) => [k, b[k]])) });
  scoped('delete', '/work-log/:entryId', (p) => `/work-log/${id(p.entryId)}`, 'The entry could not be deleted.');

  return notifier;
}
