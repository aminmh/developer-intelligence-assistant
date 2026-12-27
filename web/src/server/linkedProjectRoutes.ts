/**
 * Linked repositories: the front ends and back ends a project is paired with, how well they match, and how each repository
 * is read. Spec: .archcore/linked-repositories/linked-repositories.spec.md
 *
 * A project the user cannot open is only counted. Changing how a repository is read needs operator access to it.
 */
import type { Express, Response } from 'express';
import { readableCallers } from '../utils/routeCallers';
import { needs } from './modules';

type User = { sub: string } | null | undefined;

export interface LinkedProjectDependencies {
  apiUrl: string;
  internalSecret: string;
  webOrigin: string;
  getUser: (res: Response) => User;
  canAccessProject: (user: User, projectId: string) => boolean;
  canOperateProject: (user: User, projectId: string) => boolean;
}

const PROJECT_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;

/** The linked projects this user can read, for one chat answer. A chat never fails because of them. */
export async function readableLinkedProjects(deps: Pick<LinkedProjectDependencies, 'apiUrl' | 'internalSecret' | 'canAccessProject'>, user: User, projectId: unknown): Promise<string[]> {
  if (!user?.sub || typeof projectId !== 'string' || !PROJECT_ID.test(projectId) || !deps.canAccessProject(user, projectId)) return [];
  try {
    const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/linked-projects`, {
      headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(10_000) });
    const body: any = upstream.ok ? await upstream.json() : {};
    const names: string[] = (Array.isArray(body.projects) ? body.projects : []).map((row: any) => String(row.project_id));
    return [...new Set(names)].filter((id) => deps.canAccessProject(user, id));
  } catch {
    return [];
  }
}

export function registerLinkedProjectRoutes(app: Express, deps: LinkedProjectDependencies): void {
  // The projects this one calls and those that call it.
  app.get('/api/projects/:projectId/linked-projects', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view linked repositories.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/linked-projects`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(20_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' }));
      if (!upstream.ok) return res.status(upstream.status).json(body);
      const all: any[] = Array.isArray(body.projects) ? body.projects : [];
      const readable = all.filter((row) => deps.canAccessProject(user, String(row.project_id)));
      return res.json({ project_id: projectId, projects: readable, hidden: all.length - readable.length });
    } catch {
      return res.status(502).json({ detail: 'Linked repositories are unavailable. Retry the request.' });
    }
  });

  // How many requests of the front end the back end answers. `role` is the other project's role.
  app.get('/api/projects/:projectId/linked-projects/:otherId/matches', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view linked repositories.' });
    const { projectId, otherId } = req.params;
    if (!PROJECT_ID.test(projectId) || !PROJECT_ID.test(otherId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (req.query.role !== 'provider' && req.query.role !== 'consumer') return res.status(400).json({ detail: 'Name the role of the other project: provider or consumer.' });
    if (!deps.canAccessProject(user, projectId) || !deps.canAccessProject(user, otherId)) return res.status(403).json({ detail: 'Project access denied.' });
    const [consumer, provider] = req.query.role === 'provider' ? [projectId, otherId] : [otherId, projectId];
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(consumer)}/linked-projects/${encodeURIComponent(provider)}/matches`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(240_000) });   // a stack without a parser is read by the model
      return res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' })));
    } catch {
      return res.status(502).json({ detail: 'The match could not be checked. Retry the request.' });
    }
  });

  // The applications DIA sees in a repository. `detect` may ask the external model; a change needs operator access.
  app.get('/api/projects/:projectId/stack', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view the stack.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/stack${req.query.detect === '1' ? '?detect=true' : ''}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(150_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' }));
      return res.status(upstream.status).json(upstream.ok ? { ...body, can_change: deps.canOperateProject(user, projectId) } : body);
    } catch {
      return res.status(502).json({ detail: 'The stack is unavailable. Retry the request.' });
    }
  });

  app.put('/api/projects/:projectId/stack', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to change the stack.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (req.get('origin') !== deps.webOrigin) return res.status(403).json({ detail: 'Changes must come from the application origin.' });
    if (!deps.canOperateProject(user, projectId)) return res.status(403).json({ detail: 'Operator or administrator access is required to change the stack.' });
    const applications = req.body?.applications;
    if (applications !== null && !Array.isArray(applications)) return res.status(400).json({ detail: 'Send the applications, or null for the detected stack.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/stack`, {
        method: 'PUT', headers: { 'X-Internal-Secret': deps.internalSecret, 'Content-Type': 'application/json' },
        body: JSON.stringify({ applications, user_id: user.sub }), signal: AbortSignal.timeout(60_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' }));
      return res.status(upstream.status).json(upstream.ok ? { ...body, can_change: true } : body);
    } catch {
      return res.status(502).json({ detail: 'The stack could not be saved. Retry the request.' });
    }
  });

  // Which version of a project is live: a branch, a monitored environment, or both, chosen by an operator.
  app.get('/api/projects/:projectId/live-version', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view the live version.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/live-version`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(20_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' }));
      return res.status(upstream.status).json(upstream.ok ? { ...body, can_change: deps.canOperateProject(user, projectId) } : body);
    } catch {
      return res.status(502).json({ detail: 'The live version is unavailable. Retry the request.' });
    }
  });

  app.put('/api/projects/:projectId/live-version', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to choose the live version.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (req.get('origin') !== deps.webOrigin) return res.status(403).json({ detail: 'Changes must come from the application origin.' });
    if (!deps.canOperateProject(user, projectId)) return res.status(403).json({ detail: 'Operator or administrator access is required to choose the live version.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/live-version`, {
        method: 'PUT', headers: { 'X-Internal-Secret': deps.internalSecret, 'Content-Type': 'application/json' },
        body: JSON.stringify({ branch: req.body?.branch ?? null, environment: req.body?.environment ?? null, user_id: user.sub }), signal: AbortSignal.timeout(20_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' }));
      return res.status(upstream.status).json(upstream.ok ? { ...body, can_change: true } : body);
    } catch {
      return res.status(502).json({ detail: 'The live version could not be saved. Retry the request.' });
    }
  });

  // The linked front ends that call these routes. It reads code and changes nothing, so any reader of the project may ask.
  app.post('/api/projects/:projectId/route-callers', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view the callers of a route.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/route-callers`, {
        method: 'POST', headers: { 'X-Internal-Secret': deps.internalSecret, 'Content-Type': 'application/json' },
        body: JSON.stringify({ routes: req.body?.routes }), signal: AbortSignal.timeout(240_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The project service returned an invalid response.' }));
      return res.status(upstream.status).json(upstream.ok ? readableCallers(body, (id) => deps.canAccessProject(user, id)) : body);
    } catch {
      return res.status(502).json({ detail: 'The front-end callers could not be checked. Retry the request.' });
    }
  });
}
