/**
 * Project handoff and re-entry (@.archcore/project-handoff/project-handoff-and-re-entry.spec.md).
 *
 * Membership changes and sign-ins are reported to the Python handoff service as the system user; a failure
 * never fails the membership change, and the 10-minute reconciliation repairs what an event missed (F1).
 * Pass-throughs check project access here and forward only documented fields.
 */
import type { Express, Response } from 'express';

type User = { sub: string; email?: string } | null | undefined;
type Membership = { project_id: string; subject: string; role: string | null };

export const HANDOFF_SYSTEM_USER = 'system:handoff';

export interface HandoffDependencies {
  apiUrl: string;
  internalSecret: string;
  getUser: (res: Response) => User;
  canReadProject: (user: User, projectId: string) => boolean;
  isProjectAdmin: (user: User, projectId: string) => boolean;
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

export function registerHandoffRoutes(app: Express, deps: HandoffDependencies): HandoffNotifier {
  const log = deps.log ?? ((message: string) => console.warn(message));
  const call = (path: string, sub: string, init: RequestInit = {}, timeout = 30_000) => fetch(`${deps.apiUrl}${path}`, {
    ...init,
    headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': sub,
      ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
    signal: AbortSignal.timeout(timeout),
  });
  const system = async (path: string, body: unknown, what: string) => {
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
  const forward = async (res: Response, sub: string, path: string, fallback: string, init: RequestInit = {}) => {
    try {
      const upstream = await call(path, sub, init, 60_000);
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

  return notifier;
}
