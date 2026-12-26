/**
 * Planning: what a project should do next (.archcore/planning/planning.spec.md, Surface).
 *
 * The Python service trusts the internal secret only, so this server decides who may do what: every member reads and
 * adds requests, operators change the plan and decide, and project admins allow the external model.
 */
import express, { type Express, type Request, type Response } from 'express';
import { moduleRoutes } from './modules';

type User = { sub: string; email?: string; name?: string; email_verified?: boolean } | null | undefined;
type Role = 'viewer' | 'operator' | 'admin';
export interface PlanningDependencies {
  apiUrl: string;
  internalSecret: string;
  getUser: (res: Response) => User;
  /** The caller's role in the project; global administrators count as admins. */
  projectRole: (user: User, projectId: string) => Role | null;
}

/** What a viewer may write: a request, and what concerns only themselves. The sign-in guard lets it pass; the route here still checks the membership. */
export const isMemberRequest = (method: string, path: string) => method === 'POST' && /^\/planning\/projects\/[^/]+\/(requests|me\/claim|me\/tasks\/[a-z]{3}_[0-9a-f]{32}\/(accept|skip))\/?$/i.test(path);

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };
const REFUSED: Record<Role, string> = { viewer: 'Project access denied.', operator: 'Operator access to this project is required.', admin: 'Project admin access is required.' };
const ID = /^[a-z]{3}_[0-9a-f]{32}$/;
const MAX_FILE = '20mb';

export function registerPlanningRoutes(server: Express, deps: PlanningDependencies): void {
  const app = moduleRoutes(server, 'planning');
  const allowed = (req: Request, res: Response, needed: Role) => {
    const user = deps.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use Planning.' }); return null; }
    const role = deps.projectRole(user, req.params.projectId);
    if (!role || RANK[role] < RANK[needed]) { res.status(403).json({ detail: REFUSED[role ? needed : 'viewer'] }); return null; }
    // The API links a person to an account by address only when the sign-in provider has verified that address.
    const about: Record<string, string> = { ...(user.email && user.email_verified && /^[\x21-\x7e]+$/.test(user.email) ? { 'X-User-Verified-Email': user.email } : {}),
      'X-User-Label': encodeURIComponent((user.name || user.email || user.sub).slice(0, 200)) };
    return { sub: user.sub, role, about };
  };
  const forward = async (req: Request, res: Response, sub: string, path: string, init: RequestInit, more: Record<string, unknown> = {}) => {
    const fallback = 'Planning is unavailable. Try again in a moment.';
    try {
      const upstream = await fetch(`${deps.apiUrl}/planning/projects/${encodeURIComponent(req.params.projectId)}${path}`, { ...init, method: req.method,
        headers: { ...(init.headers as Record<string, string>), 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': sub }, signal: AbortSignal.timeout(200_000) });
      if (upstream.status === 204) return res.status(204).end();
      const body: any = await upstream.json().catch(() => ({ detail: fallback }));
      // FastAPI lists what is wrong with a field; the page shows the first reason.
      if (Array.isArray(body?.detail)) body.detail = String(body.detail[0]?.msg ?? fallback).replace(/^Value error, /, '');
      return res.status(upstream.status).json(upstream.ok ? { ...body, ...more } : body);
    } catch { return res.status(502).json({ detail: fallback }); }
  };
  const route = (method: 'get' | 'post' | 'put' | 'patch' | 'delete', path: string, needed: Role) => {
    app[method](`/api/planning/projects/:projectId${path}`, async (req, res) => {
      const caller = allowed(req, res, needed); if (!caller) return;
      const { id } = req.params as { id?: string };
      if (id !== undefined && !ID.test(id)) return res.status(404).json({ detail: 'It was not found. Reload the page.' });
      const json = ['post', 'put', 'patch'].includes(method) && !['/recommendations', '/jira/check', '/jira/sync'].includes(path);
      const about = path.startsWith('/me') ? caller.about : {};
      return forward(req, res, caller.sub, path.replace(':id', id ?? ''), json
        ? { headers: { ...about, 'Content-Type': 'application/json' }, body: JSON.stringify(req.body ?? {}) } : { headers: about }, method === 'get' && !path ? { role: caller.role } : {});
    });
  };

  route('get', '', 'viewer');
  route('get', '/decisions', 'viewer');
  route('post', '/requests', 'viewer');
  route('patch', '/requests/:id', 'operator');
  route('delete', '/requests/:id', 'operator');
  route('put', '/settings', 'admin');
  route('post', '/imports/apply', 'operator');
  route('delete', '/roadmaps/:id', 'operator');
  route('patch', '/items/:id', 'operator');
  route('post', '/goals', 'operator');
  route('put', '/goals/:id', 'operator');
  route('delete', '/goals/:id', 'operator');
  route('post', '/capacity', 'operator');
  route('delete', '/capacity/:id', 'operator');
  route('post', '/recommendations', 'operator');
  route('post', '/recommendations/:id/decisions', 'operator');
  route('put', '/suggestions/:id', 'operator');
  // Suggestions hold figures about people, so members never reach them. `/me` answers for the caller only.
  route('get', '/team', 'operator');
  route('patch', '/team/:id', 'operator');
  route('get', '/assignments', 'operator');
  route('post', '/assignments', 'operator');
  route('get', '/me', 'viewer');
  route('post', '/me/claim', 'viewer');
  // The API answers only for the task that was suggested to the caller.
  route('post', '/me/tasks/:id/accept', 'viewer');
  route('post', '/me/tasks/:id/skip', 'viewer');
  route('get', '/next-tasks', 'operator');
  route('put', '/next-tasks/:id', 'operator');
  route('delete', '/next-tasks/:id', 'operator');
  route('put', '/merges/:id/author', 'operator');
  route('delete', '/repositories/:id', 'admin');
  app.post('/api/planning/projects/:projectId/repositories', (req, res) => {
    const caller = allowed(req, res, 'admin'); if (!caller) return;
    // Another project's repository is read with that project's token, so its admin has to be the one who lends it.
    const source = req.body?.source_project_id;
    if (source != null && (typeof source !== 'string' || deps.projectRole(deps.getUser(res), source) !== 'admin')) {
      return res.status(403).json({ detail: 'You must also be an admin of the project whose repository you link.' });
    }
    return forward(req, res, caller.sub, '/repositories', { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(req.body ?? {}) });
  });
  // The Jira token goes one way: into the API, which keeps it encrypted. No answer holds it.
  route('put', '/jira', 'admin');
  route('delete', '/jira', 'admin');
  route('post', '/jira/check', 'admin');
  route('post', '/jira/links', 'operator');
  route('delete', '/jira/links/:id', 'operator');
  route('post', '/jira/sync', 'operator');

  // The file itself is the body, so it is read only after the caller may import.
  const file = express.raw({ type: 'application/octet-stream', limit: MAX_FILE });
  app.post('/api/planning/projects/:projectId/imports/preview', (req, res) => {
    const caller = allowed(req, res, 'operator'); if (!caller) return;
    file(req, res, (error?: unknown) => {
      if (error) return res.status(413).json({ detail: 'The file is larger than 20 MB. Remove images and unused sheets, then upload it again.' });
      const [name, options] = ['x-file-name', 'x-import-options'].map((header) => req.get(header) ?? '');
      if (!Buffer.isBuffer(req.body) || !name) return res.status(400).json({ detail: 'Choose a file to import.' });
      return forward(req, res, caller.sub, '/imports/preview', { body: new Uint8Array(req.body),
        headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': name, 'X-Import-Options': options } });
    });
  });
}
