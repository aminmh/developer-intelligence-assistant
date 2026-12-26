/**
 * Developer measures: figures about people, for project admins only (.archcore/planning/developer-measures.spec.md).
 *
 * Everyone else gets the same 404 whatever the project measures, before anything is asked of the API, which checks the
 * role once more. Members may read one thing: the notice that says what is measured. It holds no figure.
 */
import type { Express, Request, Response } from 'express';
import { moduleRoutes } from './modules';
import type { PlanningDependencies } from './planningRoutes';

const PART = /^[A-Za-z0-9_-]{1,60}$/;

export function registerDeveloperMeasuresRoutes(server: Express, deps: PlanningDependencies): void {
  const app = moduleRoutes(server, 'developer-measures');
  const route = (method: 'get' | 'post' | 'put' | 'delete', path: string, admin = true) => {
    app[method](`/api/developer-measures/projects/:projectId${path}`, async (req: Request, res: Response) => {
      const user = deps.getUser(res);
      if (!user?.sub) return res.status(401).json({ detail: 'Sign in first.' });
      const role = deps.projectRole(user, req.params.projectId);
      const { id } = req.params as { id?: string };
      if (!role || (admin && role !== 'admin') || (id !== undefined && !PART.test(id))) return res.status(404).json({ detail: 'Not found.' });
      const fallback = 'Developer measures are unavailable. Try again in a moment.';
      const days = method === 'get' && typeof req.query.days === 'string' && /^\d{1,3}$/.test(req.query.days) ? `?days=${req.query.days}` : '';
      const body = method === 'put' || method === 'post';
      try {
        const upstream = await fetch(`${deps.apiUrl}/developer-measures/projects/${encodeURIComponent(req.params.projectId)}${path.replace(':id', id ?? '')}${days}`, {
          method: req.method, signal: AbortSignal.timeout(60_000), ...(body ? { body: JSON.stringify(req.body ?? {}) } : {}),
          headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub, 'X-Project-Role': role, ...(body ? { 'Content-Type': 'application/json' } : {}) } });
        res.set('Cache-Control', 'no-store');
        if (upstream.status === 204) return res.status(204).end();
        const found: any = await upstream.json().catch(() => ({ detail: fallback }));
        if (Array.isArray(found?.detail)) found.detail = String(found.detail[0]?.msg ?? fallback).replace(/^Value error, /, '');
        return res.status(upstream.status).json(found);
      } catch { return res.status(502).json({ detail: fallback }); }
    });
  };

  route('get', '/notice', false);
  route('get', '');
  route('get', '/people/:id');
  route('get', '/views');
  route('put', '/settings');
  route('delete', '/facts');
  route('post', '/rounds');
  route('put', '/bugs/:id');
  route('put', '/authors');
  route('post', '/exclusions');
  route('delete', '/exclusions/:id');
}
