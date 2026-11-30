/**
 * Release readiness gate in a browser session (@.archcore/release/release-readiness-gate.spec.md).
 *
 * Readers of the project may read a gate; an operator's read may also start a missing regression check.
 * Recording a baseline (clause 20) and accepting a finding (clause 16) are operator actions in a browser
 * session only: a request carrying an IDE token is refused with 403 (F6), even an operator's own token,
 * because an agent must never approve its own release
 * (@.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md).
 * Only the documented fields are forwarded; the recording user is always the session user.
 */
import type { Express, Request, Response } from 'express';

type User = { sub: string } | null | undefined;

/** A full Git commit SHA (SHA-1 or SHA-256) and an environment name, as the Python service validates them. */
export const COMMIT_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
export const ENVIRONMENT = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

export interface ReleaseGateDependencies {
  apiUrl: string;
  internalSecret: string;
  getUser: (res: Response) => User;
  canReadProject: (user: User, projectId: string) => boolean;
  canOperateProject: (user: User, projectId: string) => boolean;
}

const projectPath = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

export function registerReleaseGateRoutes(app: Express, deps: ReleaseGateDependencies): void {
  const access = (req: Request, res: Response, operate: boolean) => {
    if (operate && /^bearer\s+ide_/i.test(req.get('authorization') || '')) {
      res.status(403).json({ detail: 'IDE tokens read release gates only; accept findings and record baselines in the browser.' });
      return null;
    }
    const user = deps.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use the release gate.' }); return null; }
    if (!deps.canReadProject(user, req.params.projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    if (operate && !deps.canOperateProject(user, req.params.projectId)) {
      res.status(403).json({ detail: 'Operator access is required to accept findings or record baselines.' });
      return null;
    }
    return user;
  };
  const forward = async (res: Response, user: { sub: string }, path: string, fallback: string,
    init: RequestInit = {}, extra: Record<string, string> = {}) => {
    try {
      const upstream = await fetch(`${deps.apiUrl}${path}`, {
        ...init,
        headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub,
          ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...extra },
        signal: AbortSignal.timeout(60_000),
      });
      const data: any = await upstream.json().catch(() => ({ detail: fallback }));
      return res.status(upstream.status).json(data);
    } catch {
      return res.status(502).json({ detail: fallback });
    }
  };
  const text = (value: unknown) => (typeof value === 'string' ? value : '');

  app.get('/api/release/projects/:projectId/gate', async (req, res) => {
    const user = access(req, res, false); if (!user) return;
    const candidate = text(req.query.candidate), environment = text(req.query.environment), baseline = text(req.query.baseline);
    if (!COMMIT_SHA.test(candidate) || !ENVIRONMENT.test(environment) || (baseline && !COMMIT_SHA.test(baseline))) {
      return res.status(400).json({ detail: 'Name a full candidate commit SHA, an environment and, optionally, a baseline commit SHA.' });
    }
    const query = new URLSearchParams({ candidate, environment, ...(baseline ? { baseline } : {}) });
    const canStart: Record<string, string> = deps.canOperateProject(user, req.params.projectId) ? { 'X-Release-Can-Start': 'true' } : {};
    return forward(res, user, `${projectPath(req.params.projectId)}/release-gate?${query}`,
      'The release gate is unavailable.', {}, canStart);
  });

  app.put('/api/release/projects/:projectId/baselines/:environment', async (req, res) => {
    const user = access(req, res, true); if (!user) return;
    if (!ENVIRONMENT.test(req.params.environment || '')) return res.status(400).json({ detail: 'Invalid environment name.' });
    const body = { commit_sha: req.body?.commit_sha };
    return forward(res, user, `${projectPath(req.params.projectId)}/release-baselines/${encodeURIComponent(req.params.environment)}`,
      'The baseline could not be recorded.', { method: 'PUT', body: JSON.stringify(body) });
  });

  app.post('/api/release/projects/:projectId/acceptances', async (req, res) => {
    const user = access(req, res, true); if (!user) return;
    const source = req.body && typeof req.body === 'object' ? req.body : {};
    const body = { check_id: source.check_id, finding_id: source.finding_id, reason: source.reason,
      ...(source.days !== undefined ? { days: source.days } : {}) };
    return forward(res, user, `${projectPath(req.params.projectId)}/release-gate/acceptances`,
      'The finding could not be accepted.', { method: 'POST', body: JSON.stringify(body) });
  });
}
