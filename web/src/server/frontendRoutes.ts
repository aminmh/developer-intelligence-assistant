/** Front-end project understanding: the UI map of an Angular, React, Vue, or Svelte project revision. */
import type { Express, Response } from 'express';
import { visibleCandidates, visibleChanges, visibleStatus } from './liveSetupAccess';
import { needs } from './modules';

type User = { sub: string } | null | undefined;

export interface FrontendDependencies {
  apiUrl: string;
  internalSecret: string;
  getUser: (res: Response) => User;
  canAccessProject: (user: User, projectId: string) => boolean;
}

const PROJECT_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const REVISION_ID = /^rev_[0-9a-f]{32}$/;
const APP_ROOT = /^[A-Za-z0-9_.@-]+(\/[A-Za-z0-9_.@-]+){0,3}$/;

export function registerFrontendRoutes(app: Express, deps: FrontendDependencies): void {
  // Browser screen views recorded by the snippet, and one view with the requests it sent.
  const screens = async (req: any, res: any) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view screen views.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    const traceId = req.params.traceId;
    if (traceId !== undefined && !/^[0-9a-f]{32}$/.test(traceId)) return res.status(400).json({ detail: 'Invalid screen view.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/telemetry/runtime/projects/${encodeURIComponent(projectId)}/screens${traceId ? `/${traceId}` : ''}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(20_000) });
      const body = await upstream.json().catch(() => ({ detail: 'The runtime service returned an invalid response.' }));
      return res.status(upstream.status).json(traceId ? withVisibleRequests(body, projectId, user) : body);
    } catch {
      return res.status(502).json({ detail: 'Screen views are unavailable. Retry the request.' });
    }
  };
  /** A view relayed by another project (a front end with its own project) lists that back end's requests: their routes
   * and timings are shown only to someone who can open that back end; others see how many there were. */
  const withVisibleRequests = (body: any, projectId: string, user: User) => {
    const backend = body?.view?.backend_project_id;
    if (typeof backend !== 'string' || backend === projectId || deps.canAccessProject(user, backend)) return body;
    const requests = Array.isArray(body.requests) ? body.requests : [];
    return { ...body, requests: [], requests_hidden: requests.length,
      requests_hidden_reason: 'These requests were served by a back-end project you cannot open. Ask its owner for access to see them.' };
  };
  app.get('/api/projects/:projectId/screens', needs('runtime'), screens);
  app.get('/api/projects/:projectId/screens/:traceId', needs('runtime'), screens);

  // The changes that set up Live screen views: one diff per repository, as JSON or as a .patch download. The back end's
  // part is shown only to someone who can open that project; candidates to choose from likewise.
  app.get('/api/projects/:projectId/screens-setup/patch', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to set up screen views.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    const backend = typeof req.query.backend === 'string' ? req.query.backend : '';
    if (backend && !PROJECT_ID.test(backend)) return res.status(400).json({ detail: 'Invalid back-end project.' });
    const repo = req.query.repo === 'backend' ? 'backend' : 'frontend';
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/live-setup${backend ? `?backend=${encodeURIComponent(backend)}` : ''}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(60_000) });
      const canOpen = (id: string) => deps.canAccessProject(user, id);
      const raw: any = await upstream.json().catch(() => ({ detail: 'The setup service returned an invalid response.' }));
      if (!upstream.ok) return res.status(upstream.status).json(visibleCandidates(raw, canOpen));
      const body = visibleChanges(raw, projectId, canOpen);
      if (req.query.format !== 'patch') return res.json(body);
      const project = (body.projects || []).find((item: any) => item.role === repo);
      if (!project?.diff) return res.status(404).json({ detail: repo === 'backend' ? 'There is no back-end patch for you to download.' : 'The front end needs no changes.' });
      res.set('Content-Disposition', `attachment; filename="${project.project_id}-live-setup.patch"`);
      return res.type('text/x-diff').send(project.diff);
    } catch {
      return res.status(502).json({ detail: 'The setup changes are unavailable. Retry the request.' });
    }
  });

  // What the browser snippet has sent for a project, so the Live tab can say which setup step is missing. Back ends that
  // send views naming no front end are listed only when the user can open them.
  app.get('/api/projects/:projectId/screens-setup', needs('runtime'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view screen views.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    try {
      const upstream = await fetch(`${deps.apiUrl}/telemetry/runtime/projects/${encodeURIComponent(projectId)}/screens-setup`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(20_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The runtime service returned an invalid response.' }));
      return res.status(upstream.status).json(visibleStatus(body, (id) => deps.canAccessProject(user, id)));
    } catch {
      return res.status(502).json({ detail: 'The setup status is unavailable. Retry the request.' });
    }
  });

  // The setup test views as stored (spec live-screens-setup-adapts, clauses 11-15). The relay's back end is named only
  // to users who can open it.
  app.get('/api/projects/:projectId/screens-setup/verify', needs('runtime'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to test the setup.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    const trace = String(req.query.trace_id || '');
    const control = req.query.control_trace_id === undefined ? '' : String(req.query.control_trace_id);
    if (!/^[0-9a-f]{32}$/.test(trace) || (control && !/^[0-9a-f]{32}$/.test(control))) return res.status(400).json({ detail: 'Invalid test view.' });
    try {
      const query = new URLSearchParams({ trace_id: trace, ...(control ? { control_trace_id: control } : {}) });
      const upstream = await fetch(`${deps.apiUrl}/telemetry/runtime/projects/${encodeURIComponent(projectId)}/screens-setup/verify?${query}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(20_000) });
      const body: any = await upstream.json().catch(() => ({ detail: 'The runtime service returned an invalid response.' }));
      if (upstream.ok && typeof body.backend_project_id === 'string' && !deps.canAccessProject(user, body.backend_project_id)) body.backend_project_id = null;
      return res.status(upstream.status).json(body);
    } catch {
      return res.status(502).json({ detail: 'The test view could not be read. Retry the request.' });
    }
  });

  // Two revisions of the same screens compared: 75th percentiles and a verdict per vital and developer measure.
  app.get('/api/projects/:projectId/screen-comparison', needs('runtime'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to compare screen views.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    const base = String(req.query.base || '');
    const head = String(req.query.head || '');
    if (!REVISION_ID.test(base) || !REVISION_ID.test(head) || base === head) return res.status(400).json({ detail: 'Choose two different revisions.' });
    try {
      const query = new URLSearchParams({ base, head });
      const upstream = await fetch(`${deps.apiUrl}/telemetry/runtime/projects/${encodeURIComponent(projectId)}/screen-comparison?${query}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(20_000) });
      return res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: 'The runtime service returned an invalid response.' })));
    } catch {
      return res.status(502).json({ detail: 'The comparison is unavailable. Retry the request.' });
    }
  });

  app.get('/api/projects/:projectId/frontend-checks', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view front-end checks.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    const revision = typeof req.query.revision_id === 'string' ? req.query.revision_id : '';
    if (revision && !REVISION_ID.test(revision)) return res.status(400).json({ detail: 'Invalid revision.' });
    try {
      const query = revision ? `?revision_id=${revision}` : '';
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/checks${query}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(90_000) });
      return res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: 'The checks service returned an invalid response.' })));
    } catch {
      return res.status(502).json({ detail: 'Front-end checks are unavailable. Retry the request.' });
    }
  });

  app.get('/api/projects/:projectId/ui-map', needs('frontend'), async (req, res) => {
    const user = deps.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to view the UI map.' });
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Invalid project identity.' });
    if (!deps.canAccessProject(user, projectId)) return res.status(403).json({ detail: 'Project access denied.' });
    const query = new URLSearchParams();
    const revision = typeof req.query.revision_id === 'string' ? req.query.revision_id : '';
    const appRoot = typeof req.query.app === 'string' ? req.query.app : '';
    if (revision) {
      if (!REVISION_ID.test(revision)) return res.status(400).json({ detail: 'Invalid revision.' });
      query.set('revision_id', revision);
    }
    if (appRoot) {
      if (!APP_ROOT.test(appRoot) || appRoot.split('/').includes('..')) return res.status(400).json({ detail: 'Invalid application folder.' });
      query.set('app', appRoot);
    }
    try {
      const upstream = await fetch(`${deps.apiUrl}/frontend/projects/${encodeURIComponent(projectId)}/ui-map?${query}`, {
        headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(90_000) });
      return res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: 'The UI map service returned an invalid response.' })));
    } catch {
      return res.status(502).json({ detail: 'The UI map is unavailable. Retry the request.' });
    }
  });
}
