/**
 * IDE extension API: contract change notifications for front-end developers, and agent change
 * verification for coding agents (the MCP server in ide/mcp).
 * Specs: .archcore/frontend-assist/contract-change-notifications.spec.md,
 *        .archcore/regression/agent-change-verification.spec.md
 * Decisions: .archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md,
 *            .archcore/regression/coding-agents-verify-changes-through-mcp-over-ide-tokens.adr.md
 *
 * - `/api/ide/*` has no browser session. It authenticates with a personal IDE token
 *   (`Authorization: Bearer ide_…`) and acts as the token's owner, re-checking project access on
 *   every request, so removing a membership stops the IDE at once.
 * - An IDE token reads (events, impact, generated code, impact predictions, verifications, the UI map, screen metrics,
 *   contract operations, conformance and consumers) and acknowledges
 *   events for its owner. A personal token of a project operator may also preview an uncommitted contract
 *   edit and share it as a draft alert, and start an agent change verification and upload its JUnit test
 *   results; it never changes a contract. Teammate tokens do neither.
 * - A personal token of a project reader may ask DIA's AI about the component they selected; the project's consent for the
 *   external model applies. Teammate tokens may not, since every question uses the owner's model.
 * - Any reader's token saves the component its owner selected in the browser, for the owner's own coding agent.
 * - The test tools (test targets, test changes, verification) read for any reader of the project; uploading a
 *   test report needs a personal token of a project operator
 *   (.archcore/agent-test-checks/coding-agents-reach-dia-through-an-mcp-adapter-over-the-ide-api.adr.md).
 * - A personal token lists the next tasks that Planning suggests to its owner (.archcore/planning/planning.spec.md clause 29).
 * - A project CI token only finds its project and uploads tool reports for a commit.
 * - `/api/ide-tokens` lets a signed-in user create, list, and revoke their own tokens.
 */
import type { Express, NextFunction, Request, Response } from 'express';
import { visibleCandidates, visibleChanges, visibleStatus } from './liveSetupAccess';
import { needs } from './modules';
import { readableCallers } from '../utils/routeCallers';

type User = { sub: string; email?: string; name?: string; projects?: string[]; issued_by?: User; ci?: boolean };
type TokenRow = { token_id: string; name: string; created_at: string; expires_at: string; last_used_at: string | null;
  kind?: 'personal' | 'teammate' | 'ci'; projects?: string[] };

export interface IdeDependencies {
  apiUrl: string;
  internalSecret: string;
  webOrigin: string;
  userForToken: (authorization: string | undefined) => User | null;
  canAccessProject: (user: User, projectId: string) => boolean;
  /** Session user, for token management routes registered after session authentication. */
  getUser: (res: Response) => User | undefined;
  createToken: (user: User, name: string) => { token: string; row: TokenRow };
  listTokens: (user: User) => TokenRow[];
  revokeToken: (user: User, tokenId: string) => boolean;
  /** Teammate tokens: who may issue one for a project (project administrators), and the issuing itself. */
  canManageProject: (user: User, projectId: string) => boolean;
  /** Operators and administrators of a project: may preview and share contract drafts for it. */
  canOperateProject: (user: User, projectId: string) => boolean;
  issueTeammateToken: (issuer: User, teammate: string, projects: string[]) => { token: string; row: TokenRow };
  /** A CI token for one project, issued by one of its administrators. */
  issueCiToken: (issuer: User, projectId: string) => { token: string; row: TokenRow };
}

const PROJECT_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const COMMIT_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
const EVENT_ID = /^ce_[0-9a-f]{32}$/;
const SOURCE_ID = /^cs_[0-9a-f]{32}$/;
const VERSION_ID = /^cv_[0-9a-f]{32}$/;
const TOKEN_ID = /^[0-9a-f]{24}$/;
const VERIFICATION_ID = /^ver_[0-9a-f]{32}$/;
const ATTACHMENT_ID = /^ca_[0-9a-f]{32}$/;
const APP_ROOT = /^[A-Za-z0-9_.@-]+(\/[A-Za-z0-9_.@-]+){0,3}$/;
const HTTP_METHOD = /^(?:get|put|post|delete|options|head|patch|trace)$/i;
/** An operation path an agent names: a template (/orders/{id}) or a concrete path, with or without host. */
const OPERATION_PATH = /^(?:https?:\/\/[^\s]+|\/[^\s]*)$/;
// A response field path: `customer.name`, `items[].id`.
const RESPONSE_FIELD = /^(?=.{1,200}$)[A-Za-z_$][\w$-]*(?:\[\])*(?:\.[A-Za-z_$][\w$-]*(?:\[\])*)*$/;
const REVISION_ID = /^rev_[0-9a-f]{32}$/;
// A code quality report id, or `latest`.
const REPORT_ID = /^[A-Za-z0-9_-]{1,80}$/;
/** A verification candidate: a revision id, the newest synced working tree, or a commit SHA. */
const CANDIDATE = /^(?:rev_[0-9a-f]{32}|working_tree|[0-9a-f]{40}|[0-9a-f]{64})$/;
/** The only /api/ide routes a CI token may call (paths relative to /api/ide). */
const CI_ROUTES: Array<[string, RegExp]> = [
  ['GET', /^\/projects\/match$/],
  ['POST', /^\/projects\/[^/]+\/tool-reports$/],
];
/** The pressed element as an agent may read it: a tag and class names only, never the page's text or attributes. */
const ELEMENT_TAG = /^[a-z][a-z0-9-]{0,60}$/;
const CLASS_NAME = /^[\w:/.[\]%#()!-]{1,60}$/;
const MAX_CLASSES = 12;
const MAX_SELECTIONS = 2000;
const CONVERSATION_ID = /^[A-Za-z0-9_-]{8,64}$/;
export const MAX_QUESTION_CHARS = 4000;
const MAX_ANSWER_CHARS = 20_000;
export const MAX_RUNNING_QUESTIONS = 2;
const ASK_TIMEOUT_MS = 10 * 60 * 1000;
export const SELECTION_TTL_MS = 60 * 60 * 1000;
export const MAX_STREAM_PROJECTS = 20;
export const MAX_DRAFT_BYTES = 2 * 1024 * 1024;
export const MAX_JUNIT_BYTES = 5 * 1024 * 1024;
export const MAX_TOOL_REPORT_BYTES = 20 * 1024 * 1024;
const TOOL_REPORT_KINDS = new Set(['eslint', 'tsc', 'axe', 'npm-audit', 'npm-outdated', 'bundle', 'coverage']);
/** The test tools for coding agents (.archcore/agent-test-checks/agent-written-test-checks.spec.md, clauses 22-29). */
export const TEST_TOOLS = new Set(['test_targets', 'test_changes', 'test_verification', 'upload_test_report', 'api_fixtures']);
export const MAX_TEST_REPORT_BYTES = 10 * 1024 * 1024;

/** A git remote URL → GitHub `owner/name`, the form project Git sources are stored in; null otherwise. */
export function githubRepository(remote: string): string | null {
  const text = remote.trim();
  const match = /^(?:https?:\/\/(?:[^@/]+@)?github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+?)(?:\.git)?\/?$/i.exec(text);
  return match ? `${match[1]}/${match[2]}` : null;
}

/**
 * A git remote URL → the repository identity project Git sources are stored under: `owner/name` on
 * github.com, `host/path` (lower case) elsewhere, as in the Python service's `Remote.identity`.
 */
export function repositoryIdentity(remote: string): string | null {
  const github = githubRepository(remote);
  if (github) return github;
  const text = remote.trim();
  const match = /^(?:https?:\/\/(?:[^@/]+@)?|ssh:\/\/(?:[^@/]+@)?|[A-Za-z0-9_.-]+@)([A-Za-z0-9.-]+)(?::\d+)?[/:]((?:[A-Za-z0-9_.-]+\/)+[A-Za-z0-9_.-]+?)(?:\.git)?\/?$/.exec(text);
  return match ? `${match[1]}/${match[2]}`.toLowerCase() : null;
}

export function registerIdeApi(app: Express, deps: IdeDependencies): void {
  const python = async (path: string, init: RequestInit = {}, timeoutMs = 30_000) => {
    const response = await fetch(`${deps.apiUrl}${path}`, {
      ...init,
      headers: { 'X-Internal-Secret': deps.internalSecret, ...(init.headers as Record<string, string> || {}) },
      signal: AbortSignal.timeout(timeoutMs),
    });
    const data = await response.json().catch(() => ({ detail: 'The service returned an invalid response.' }));
    return { response, data };
  };
  const userOf = (res: Response) => (res.locals as any).ideUser as User;
  const guard = (unavailable: string, handler: (req: Request, res: Response) => Promise<unknown>) =>
    async (req: Request, res: Response) => {
      try { return await handler(req, res); } catch { return res.status(502).json({ detail: unavailable }); }
    };
  /** The project in the path, when valid and readable by the token's owner. */
  const project = (req: Request, res: Response) => {
    const projectId = req.params.projectId;
    if (!PROJECT_ID.test(projectId || '')) { res.status(400).json({ detail: 'Invalid project identity.' }); return null; }
    if (!deps.canAccessProject(userOf(res), projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    return projectId;
  };
  const event = (req: Request, res: Response) => {
    if (EVENT_ID.test(req.params.eventId || '')) return req.params.eventId;
    res.status(400).json({ detail: 'Invalid contract change.' });
    return null;
  };

  app.use('/api/ide', (req: Request, res: Response, next: NextFunction) => {
    if (req.method === 'OPTIONS') return next();
    const user = deps.userForToken(req.get('authorization'));
    if (!user) return res.status(401).json({ detail: 'A valid IDE token is required. Create one in Developer Assistant settings.' });
    if (user.ci && !CI_ROUTES.some(([method, path]) => method === req.method && path.test(req.path || ''))) {
      return res.status(403).json({ detail: 'A CI token uploads tool reports only.' });
    }
    (res.locals as any).ideUser = user;
    return next();
  });

  app.get('/api/ide/me', (_req, res) => {
    const user = userOf(res);
    // A teammate token names its projects, so the extension can use them without a git remote match.
    res.json({ user: { sub: user.sub, name: user.name, email: user.email },
      projects: user.projects ? user.projects.filter((projectId) => deps.canAccessProject(user, projectId)) : null });
  });

  // The next task suggested to the token's owner after a merge, in every project they can open. Accepting happens in the
  // browser: editor tokens stay read-only (planning spec, clause 29).
  app.get('/api/ide/next-tasks', needs('planning'), guard('Next tasks are unavailable.', async (_req, res) => {
    const user = userOf(res);
    if (user.issued_by) return res.status(403).json({ detail: 'Next tasks need a personal IDE token.' });
    const { response, data } = await python('/planning/next-tasks/mine', { headers: { 'X-User-Id': user.sub } });
    if (!response.ok) return res.status(502).json({ detail: 'Next tasks are unavailable.' });
    return res.json({ tasks: (data.tasks || []).filter((task: any) => deps.canAccessProject(user, task.project_id)) });
  }));

  // The projects with an indexed revision that the token's owner can read, for a list to choose from.
  app.get('/api/ide/projects', guard('The projects are unavailable.', async (_req, res) => {
    const { response, data } = await python('/telemetry/chat/revisions');
    if (!response.ok || !Array.isArray(data.projects)) return res.status(502).json({ detail: 'The projects are unavailable.' });
    const projects = data.projects.map((row: any) => String(row.project_id)).filter((projectId: string) => deps.canAccessProject(userOf(res), projectId));
    return res.json({ projects: projects.sort() });
  }));

  // Which projects a workspace's git remote belongs to, among those the user can read.
  app.get('/api/ide/projects/match', guard('Project matching is unavailable.', async (req, res) => {
    const remote = typeof req.query.remote === 'string' ? req.query.remote : '';
    const repository = repositoryIdentity(remote);
    if (!repository) return res.json({ repository: null, projects: [] });
    const { response, data } = await python('/telemetry/git/sources');
    if (!response.ok) return res.status(502).json({ detail: 'Project matching is unavailable.' });
    const projects = [...new Set<string>((data.sources || [])
      .filter((row: any) => String(row.repository).toLowerCase() === repository.toLowerCase())
      .map((row: any) => row.project_id))]
      .filter((projectId) => deps.canAccessProject(userOf(res), projectId))
      .sort();
    return res.json({ repository, projects });
  }));

  app.get('/api/ide/projects/:projectId/contracts', needs('frontend'), guard('API contracts are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/contracts/projects/${encodeURIComponent(projectId)}`);
    return res.status(response.status).json(data);
  }));

  // `updates=1`: the client replaces an event it already shows when it arrives again, so it may also get changes whose
  // AI review is still running.
  const wantsUpdates = (req: Request) => req.query.updates === '1';

  app.get('/api/ide/projects/:projectId/events', needs('frontend'), guard('Contract changes are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const after = Number.parseInt(String(req.query.after ?? '0'), 10);
    // `wait` turns this into a long poll (at most 25 s): it answers as soon as a change arrives. It is how
    // extensions get changes through tunnels and proxies that hold back the live stream.
    const wait = Math.min(Math.max(Number.parseInt(String(req.query.wait ?? '0'), 10) || 0, 0), 25);
    const query = new URLSearchParams({ after: String(Number.isFinite(after) && after > 0 ? after : 0),
      limit: '50', user_id: userOf(res).sub, wait: String(wait), ...(wantsUpdates(req) ? { updates: '1' } : {}) });
    const { response, data } = await python(`/contracts/projects/${encodeURIComponent(projectId)}/events?${query}`, {}, (wait + 15) * 1000);
    return res.status(response.status).json(data);
  }));

  app.get('/api/ide/projects/:projectId/events/:eventId', needs('frontend'), guard('The contract change is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    const eventId = projectId && event(req, res);
    if (!eventId) return;
    const { response, data } = await python(`/contracts/projects/${encodeURIComponent(projectId!)}/events/${eventId}`, {}, 90_000);
    return res.status(response.status).json(data);
  }));

  app.post('/api/ide/projects/:projectId/events/:eventId/ack', needs('frontend'), guard('The change could not be acknowledged.', async (req, res) => {
    const projectId = project(req, res);
    const eventId = projectId && event(req, res);
    if (!eventId) return;
    const { response, data } = await python(`/contracts/projects/${encodeURIComponent(projectId!)}/events/${eventId}/ack`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ user_id: userOf(res).sub }),
    });
    return res.status(response.status).json(data);
  }));

  /** A contract version the user can see through a project that owns or uses it; answers 400/404 otherwise. */
  const visibleVersion = async (req: Request, res: Response) => {
    const { sourceId, versionId } = req.params;
    if (!SOURCE_ID.test(sourceId || '') || !VERSION_ID.test(versionId || '')) {
      res.status(400).json({ detail: 'Invalid contract version.' });
      return null;
    }
    const found = await python(`/contracts/sources/${sourceId}`);
    const source = found.data.source;
    const projects = found.response.ok ? [source.project_id, ...(source.attachments || []).map((row: any) => row.project_id)] : [];
    if (!projects.some((projectId: string) => deps.canAccessProject(userOf(res), projectId))) {
      res.status(404).json({ detail: 'No such contract.' });
      return null;
    }
    return { sourceId, versionId };
  };

  // --- project knowledge for coding agents (the MCP server in ide/mcp) ---------------------------------
  // All reads: any reader of the project may call them, teammate tokens included.

  // The UI map of a front-end project's revision: routes, components, stores, requests and models.
  app.get('/api/ide/projects/:projectId/ui-map', needs('frontend'), guard('The UI map is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const revision = typeof req.query.revision_id === 'string' ? req.query.revision_id : '';
    const appRoot = typeof req.query.app === 'string' ? req.query.app : '';
    if (revision && !REVISION_ID.test(revision)) return res.status(400).json({ detail: 'Invalid revision.' });
    if (appRoot && (!APP_ROOT.test(appRoot) || appRoot.split('/').includes('..'))) {
      return res.status(400).json({ detail: 'Invalid application folder.' });
    }
    const query = new URLSearchParams({ ...(revision ? { revision_id: revision } : {}), ...(appRoot ? { app: appRoot } : {}) });
    const { response, data } = await python(`/frontend/projects/${encodeURIComponent(projectId)}/ui-map?${query}`, {}, 90_000);
    return res.status(response.status).json(data);
  }));

  // Code quality assessments of a project, read-only: the list (newest first), the newest one, or one by id.
  app.get('/api/ide/projects/:projectId/quality-reports', needs('code-quality'), guard('Code quality reports are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/code-quality/projects/${encodeURIComponent(projectId)}/reports`);
    return res.status(response.status).json(data);
  }));

  app.get('/api/ide/projects/:projectId/quality-reports/:reportId', needs('code-quality'), guard('The code quality report is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    let reportId = String(req.params.reportId || '');
    if (!REPORT_ID.test(reportId)) return res.status(400).json({ detail: 'Invalid report.' });
    const base = `/code-quality/projects/${encodeURIComponent(projectId)}/reports`;
    if (reportId === 'latest') {
      const listed = await python(base);
      if (!listed.response.ok) return res.status(listed.response.status).json(listed.data);
      reportId = listed.data?.reports?.[0]?.report_id;
      if (!reportId) return res.status(404).json({ detail: 'This project has no code quality assessment yet.' });
    }
    const { response, data } = await python(`${base}/${encodeURIComponent(reportId)}`);
    return res.status(response.status).json(data);
  }));

  // Existing routes, components, stores, requests and API operations for a feature description, ranked.
  app.get('/api/ide/projects/:projectId/existing', needs('frontend'), guard('Existing implementations are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const description = typeof req.query.query === 'string' ? req.query.query.trim() : '';
    if (!description || description.length > 500) {
      return res.status(400).json({ detail: 'Describe the feature in 1 to 500 characters.' });
    }
    const { response, data } = await python(
      `/frontend/projects/${encodeURIComponent(projectId)}/existing?${new URLSearchParams({ query: description })}`, {}, 90_000);
    return res.status(response.status).json(data);
  }));

  // Live screens setup for a coding agent: the changes for the front end and the back end that relays its views (the
  // back end's part only when the token's owner can open it), and the status that says which step is missing.
  app.get('/api/ide/projects/:projectId/live-setup', needs('frontend'), guard('The setup changes are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const backend = typeof req.query.backend === 'string' ? req.query.backend : '';
    if (backend && !PROJECT_ID.test(backend)) return res.status(400).json({ detail: 'Invalid back-end project.' });
    const canOpen = (id: string) => deps.canAccessProject(userOf(res), id);
    const { response, data } = await python(
      `/frontend/projects/${encodeURIComponent(projectId)}/live-setup${backend ? `?backend=${encodeURIComponent(backend)}` : ''}`, {}, 90_000);
    return res.status(response.status).json(response.ok ? visibleChanges(data, projectId, canOpen) : visibleCandidates(data, canOpen));
  }));
  app.get('/api/ide/projects/:projectId/screens-setup', needs('runtime'), guard('The setup status is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/telemetry/runtime/projects/${encodeURIComponent(projectId)}/screens-setup`);
    return res.status(response.status).json(visibleStatus(data, (id) => deps.canAccessProject(userOf(res), id)));
  }));

  // Live's figures per screen, for the browser extension's component inspector. Only the summary: single views name the
  // back end that served them, which the token's owner may not be able to open.
  app.get('/api/ide/projects/:projectId/screens', needs('runtime'), guard('Screen metrics are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/telemetry/runtime/projects/${encodeURIComponent(projectId)}/screens`);
    if (!response.ok) return res.status(response.status).json(data);
    const screens = (Array.isArray(data.screens) ? data.screens : []).map((screen: any) => ({
      route: screen.route, views: screen.views, last_view: screen.last_view, poor_share: screen.poor_share,
      lcp_p75_ms: screen.lcp_p75_ms, inp_p75_ms: screen.inp_p75_ms, cls_p75: screen.cls_p75 }));
    return res.json({ available: data.available === true, reason: data.reason ?? null, window_hours: data.window_hours ?? null,
      truncated: data.truncated === true, screens });
  }));

  // What changing one front-end component reaches: screens, requests and API operations.
  app.get('/api/ide/projects/:projectId/components/impact', needs('frontend'), guard('Component impact is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const component = typeof req.query.component === 'string' ? req.query.component.trim() : '';
    if (!component || component.length > 300) return res.status(400).json({ detail: 'Name the component by its name, file or id.' });
    const { response, data } = await python(
      `/contracts/projects/${encodeURIComponent(projectId)}/component-impact?${new URLSearchParams({ component })}`, {}, 90_000);
    return res.status(response.status).json(data);
  }));

  // The back-end code that answers a front end's requests. Only back ends the user can read are named.
  app.get('/api/ide/projects/:projectId/request-handlers', needs('frontend'), guard('The back-end code behind the requests is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/frontend/projects/${encodeURIComponent(projectId)}/request-handlers`, {}, 90_000);
    if (!response.ok) return res.status(response.status).json(data);
    const all = Array.isArray(data.back_ends) ? data.back_ends : [];
    const readable = all.filter((row: any) => deps.canAccessProject(userOf(res), String(row.project_id)));
    return res.json({ ...data, back_ends: readable, hidden: all.length - readable.length });
  }));

  // When the routes behind those requests were last recorded, and how often, in the back ends the user can read.
  app.get('/api/ide/projects/:projectId/request-usage', needs('frontend'), guard('When the requests were last used is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/frontend/projects/${encodeURIComponent(projectId)}/request-usage`, {}, 90_000);
    if (!response.ok) return res.status(response.status).json(data);
    const all = Array.isArray(data.back_ends) ? data.back_ends : [];
    const readable = all.filter((row: any) => deps.canAccessProject(userOf(res), String(row.project_id)));
    return res.json({ back_ends: readable, hidden: all.length - readable.length });
  }));

  // The back-end code that answers any one address, also one the front end does not call. Source is for personal tokens
  // only (.archcore/api-alerts-and-requests/cross-team-requests.spec.md, clauses 6-11).
  app.get('/api/ide/projects/:projectId/api-handler', needs('frontend'), guard('The back-end code behind the address is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { method, path: address, source } = req.query;
    if (typeof method !== 'string' || !HTTP_METHOD.test(method) || typeof address !== 'string' || !OPERATION_PATH.test(address) || address.length > 500) {
      return res.status(400).json({ detail: 'Name an HTTP method and a path such as /orders/{id}.' });
    }
    const wanted = source === '1' || source === 'true';
    const allowed = wanted && !userOf(res).issued_by;
    const query = new URLSearchParams({ method: method.toUpperCase(), path: address, source: String(allowed) });
    const { response, data } = await python(`/frontend/projects/${encodeURIComponent(projectId)}/api-handler?${query}`, {}, 90_000);
    if (!response.ok) return res.status(response.status).json(data);
    const all = Array.isArray(data.back_ends) ? data.back_ends : [];
    const readable = all.filter((row: any) => deps.canAccessProject(userOf(res), String(row.project_id)));
    return res.json({ ...data, back_ends: readable, hidden: all.length - readable.length,
      ...(wanted && !allowed ? { source_refused: 'Source code needs a personal IDE token. A teammate token gets the name, file and line only.' } : {}) });
  }));

  // What the back end did for one request: its queries, time and, unless `issues=false`, Sentry issues, in the back ends the user can read.
  app.get('/api/ide/projects/:projectId/request-evidence', needs('frontend'), guard('What the back end did is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const request = failedRequest({ ...req.query, ...Object.fromEntries(['status', 'at', 'ms'].map((key) => [key, Number(req.query[key] || 0)])) });
    if (!request) return res.status(400).json({ detail: 'Name the request by its method, its address in the UI map and its time.' });
    const query = new URLSearchParams({ method: request.method, url: request.url, status: String(request.status), at: String(request.at), ms: String(request.ms), exception: written(req.query.exception, 300), ...(request.trace ? { trace: request.trace } : {}), ...(req.query.issues === 'false' ? { issues: 'false' } : {}) });
    const { response, data } = await python(`/frontend/projects/${encodeURIComponent(projectId)}/request-evidence?${query}`, {}, 90_000);
    if (!response.ok) return res.status(response.status).json(data);
    const all = Array.isArray(data.back_ends) ? data.back_ends : [];
    const readable = all.filter((row: any) => deps.canAccessProject(userOf(res), String(row.project_id)));
    return res.json({ back_ends: readable, hidden: all.length - readable.length });
  }));

  // The component the token's owner selected in the browser, for their own coding agent. It is a hand-off, not project
  // data: the newest one per person and project, in memory, for an hour.
  type Selected = { component: string; app: string; revision_id: string | null; element: { tag: string; classes: string[] } | null };
  const selections = new Map<string, { at: number; selection: Selected & { request?: { text: string; answer: string | null; problem?: Problem } } }>();
  const selectionKey = (res: Response, projectId: string) => `${userOf(res).sub}\n${projectId}`;

  /** The component a request names, checked and bounded; null when the request was refused. */
  const selected = (req: Request, res: Response): Selected | null => {
    const refuse = (detail: string) => { res.status(400).json({ detail }); return null; };
    const { component, app: appRoot = '', revision_id: revision = null, element = null } = req.body || {};
    if (typeof component !== 'string' || !component.trim() || component.length > 500 || /[\u0000-\u001f]/.test(component)) {
      return refuse('Name the selected component by its id.');
    }
    if (typeof appRoot !== 'string' || (appRoot && (!APP_ROOT.test(appRoot) || appRoot.split('/').includes('..')))) return refuse('Invalid application folder.');
    if (revision !== null && !(typeof revision === 'string' && REVISION_ID.test(revision))) return refuse('Invalid revision.');
    const tag = typeof element?.tag === 'string' && ELEMENT_TAG.test(element.tag) ? element.tag : null;
    const classes = (Array.isArray(element?.classes) ? element.classes : [])
      .filter((name: unknown) => typeof name === 'string' && CLASS_NAME.test(name)).slice(0, MAX_CLASSES);
    return { component, app: appRoot, revision_id: revision, element: tag ? { tag, classes } : null };
  };
  /** What went wrong on the page, as the extension cleaned it. The back-end method behind it stays only when the user can read
   * that project. Every text here may come from the page, so readers treat it as data. */
  type FailedRequest = { method: string; url: string; status: number; at: number; ms: number; trace?: string };
  /** A failed request as the UI map names it, with when it was sent; undefined when it is not one. */
  const failedRequest = (value: any): FailedRequest | undefined => {
    const url = written(value?.url, 1000);
    const whole = (number: unknown, most: number) => Number.isInteger(number) && (number as number) >= 0 && (number as number) <= most;
    if (!url || typeof value.method !== 'string' || !/^[A-Z]{2,10}$/.test(value.method) || !value.at
      || !whole(value.at, 1e14 - 1) || !whole(value.status, 599) || !whole(value.ms, 1e8)) return undefined;
    return { method: value.method, url, status: value.status, at: value.at, ms: value.ms, ...(typeof value.trace === 'string' && /^[0-9a-f]{32}$/.test(value.trace) ? { trace: value.trace } : {}) };
  };
  type Problem = { kind: 'request' | 'error' | 'contract'; title: string; findings?: string[]; request?: FailedRequest; place?: object; server?: object; handler?: { project: string; handler: string; file: string; line: number | null } };
  const problemOf = (res: Response, value: any): Problem | undefined => {
    const title = written(value?.title, 800);
    if (!title) return undefined;
    const line = (at: unknown) => (Number.isInteger(at) && (at as number) > 0 ? at as number : null);
    const { place, server, handler } = value;
    const project = written(handler?.project, 128);
    const request = failedRequest(value.request);
    const findings = value.kind === 'contract' && Array.isArray(value.findings) ? value.findings.slice(0, 8).map((item: unknown) => written(item, 500)).filter(Boolean) : [];
    return { kind: ['error', 'contract'].includes(value.kind) ? value.kind : 'request', title, ...(findings.length ? { findings } : {}), ...(request ? { request } : {}),
      ...(written(place?.file, 400) ? { place: { file: written(place.file, 400), fn: written(place.fn, 200) } } : {}),
      ...(written(server?.exception, 300) ? { server: { exception: written(server.exception, 300), message: written(server.message, 500), file: written(server.file, 400), line: line(server.line) } } : {}),
      ...(project && written(handler.file, 400) && deps.canAccessProject(userOf(res), project)
        ? { handler: { project, handler: written(handler.handler, 300), file: written(handler.file, 400), line: line(handler.line) } } : {}) };
  };
  const written = (value: unknown, limit: number) => (typeof value === 'string'
    ? value.replace(/[\u0000-\u0008\u000b-\u001f]/g, '').trim().slice(0, limit) : '');

  app.put('/api/ide/projects/:projectId/selection', needs('frontend'), guard('The selection could not be saved.', async (req, res) => {
    const projectId = project(req, res);
    const selection = projectId && selected(req, res);
    if (!projectId || !selection) return;
    // What the user typed in the panel for their agent, and DIA's answer to it when there was one.
    const text = written(req.body.request?.text, MAX_QUESTION_CHARS);
    const problem = problemOf(res, req.body.request?.problem);
    const request = text ? { request: { text, answer: written(req.body.request?.answer, MAX_ANSWER_CHARS) || null, ...(problem ? { problem } : {}) } } : {};
    const key = selectionKey(res, projectId);
    selections.delete(key);                                                // re-added last, so the oldest is dropped first
    selections.set(key, { at: Date.now(), selection: { ...selection, ...request } });
    if (selections.size > MAX_SELECTIONS) selections.delete(selections.keys().next().value!);
    return res.json({ saved: true });
  }));

  app.get('/api/ide/projects/:projectId/selection', needs('frontend'), guard('The selection is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const key = selectionKey(res, projectId);
    const entry = selections.get(key);
    const age = entry ? Date.now() - entry.at : 0;
    if (!entry || age > SELECTION_TTL_MS) { selections.delete(key); return res.json({ selection: null }); }
    return res.json({ selection: { ...entry.selection, seconds_ago: Math.round(age / 1000) } });
  }));

  // A question about the selected component to DIA's own AI, streamed as server-sent events. It only answers: nothing is changed.
  const running = new Map<string, number>();
  app.post('/api/ide/projects/:projectId/ask', needs('chat'), guard('Developer Assistant could not answer.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const user = userOf(res);
    if (user.issued_by) return res.status(403).json({ detail: 'Asking the AI needs a personal IDE token.' });
    const selection = selected(req, res);
    if (!selection) return;
    const { question, conversation_id: conversation } = req.body;
    if (typeof question !== 'string' || !question.trim() || question.length > MAX_QUESTION_CHARS) {
      return res.status(400).json({ detail: `Ask a question of at most ${MAX_QUESTION_CHARS} characters.` });
    }
    if (typeof conversation !== 'string' || !CONVERSATION_ID.test(conversation)) return res.status(400).json({ detail: 'Invalid conversation.' });
    const already = running.get(user.sub) || 0;
    if (already >= MAX_RUNNING_QUESTIONS) return res.status(429).json({ detail: 'Two of your questions are still being answered. Wait for one, or stop it.' });
    running.set(user.sub, already + 1);
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), ASK_TIMEOUT_MS);
    res.on('close', () => stop.abort());                                   // the developer pressed Stop or left the page
    try {
      const answer = await fetch(`${deps.apiUrl}/answer/stream`, {
        method: 'POST', signal: stop.signal,
        headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub },
        body: JSON.stringify({ query: question.trim(), project_id: projectId, revision: selection.revision_id || 'latest', route: 'chat',
          use_remote: true, business_rules: false, conversation_id: conversation,
          selected_component: { id: selection.component, app: selection.app, element: selection.element, problem: problemOf(res, req.body.problem) } }),
      });
      if (!answer.ok || !answer.body) {
        const data: any = await answer.json().catch(() => ({}));
        return res.status(answer.status).json({ detail: typeof data.detail === 'string' ? data.detail : 'Developer Assistant could not answer.' });
      }
      res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no' });
      for await (const part of answer.body as any) res.write(Buffer.from(part));
      return res.end();
    } catch (error) {
      if (!res.headersSent) throw error;
      return res.end();                                                    // the reader sees a stream that ended without `done`
    } finally {
      clearTimeout(timer);
      const left = (running.get(user.sub) || 1) - 1;
      if (left > 0) running.set(user.sub, left); else running.delete(user.sub);
    }
  }));

  // How a project's code agrees with a contract it consumes (requests and models) or provides (routes).
  app.get('/api/ide/projects/:projectId/contracts/attachments/:attachmentId/conformance', needs('frontend'), guard('The contract check is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    if (!ATTACHMENT_ID.test(req.params.attachmentId || '')) return res.status(400).json({ detail: 'Invalid contract attachment.' });
    const revision = typeof req.query.revision_id === 'string' ? req.query.revision_id : '';
    if (revision && !REVISION_ID.test(revision)) return res.status(400).json({ detail: 'Invalid revision.' });
    const query = revision ? `?revision_id=${revision}` : '';
    const { response, data } = await python(
      `/contracts/projects/${encodeURIComponent(projectId)}/attachments/${req.params.attachmentId}/conformance${query}`, {}, 90_000);
    return res.status(response.status).json(data);
  }));

  // Where the front ends that consume this project's contracts call one operation. Consumers in projects the
  // caller cannot read are left out, so the answer never shows another team's code.
  app.get('/api/ide/projects/:projectId/contracts/consumers', needs('frontend'), guard('Contract consumers are unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const method = typeof req.query.method === 'string' ? req.query.method : '';
    const operationPath = typeof req.query.path === 'string' ? req.query.path : '';
    const sourceId = typeof req.query.source_id === 'string' ? req.query.source_id : '';
    const responseField = typeof req.query.field === 'string' ? req.query.field : '';
    if (!HTTP_METHOD.test(method) || !OPERATION_PATH.test(operationPath) || operationPath.length > 500
        || (sourceId && !SOURCE_ID.test(sourceId))) {
      return res.status(400).json({ detail: 'Name an HTTP method and an operation path such as /orders/{id}.' });
    }
    if (responseField && !RESPONSE_FIELD.test(responseField)) {
      return res.status(400).json({ detail: 'Name the response field as a path such as customer.name or items[].id.' });
    }
    const query = new URLSearchParams({ method, path: operationPath, ...(sourceId ? { source_id: sourceId } : {}),
      ...(responseField ? { field: responseField } : {}) });
    const { response, data } = await python(`/contracts/projects/${encodeURIComponent(projectId)}/consumers?${query}`, {}, 90_000);
    if (!response.ok) return res.status(response.status).json(data);
    const user = userOf(res);
    const consumers = (data.consumers || []).filter((row: any) => deps.canAccessProject(user, String(row.project_id)));
    return res.json({ ...data, consumers, note: 'Only consumer projects you can read are listed.' });
  }));

  // One contract version: its operations (method, path, summary) and schema names.
  app.get('/api/ide/contracts/sources/:sourceId/versions/:versionId', needs('frontend'), guard('The contract is unavailable.', async (req, res) => {
    const visible = await visibleVersion(req, res);
    if (!visible) return;
    const { response, data } = await python(`/contracts/sources/${visible.sourceId}/versions/${visible.versionId}`);
    return res.status(response.status).json(data);
  }));

  // One operation of a contract version, with the schemas it reaches.
  app.get('/api/ide/contracts/sources/:sourceId/versions/:versionId/operation', needs('frontend'), guard('The operation is unavailable.', async (req, res) => {
    const method = typeof req.query.method === 'string' ? req.query.method : '';
    const operationPath = typeof req.query.path === 'string' ? req.query.path : '';
    if (!HTTP_METHOD.test(method) || !OPERATION_PATH.test(operationPath) || operationPath.length > 500) {
      return res.status(400).json({ detail: 'Name an HTTP method and an operation path such as /orders/{id}.' });
    }
    const visible = await visibleVersion(req, res);
    if (!visible) return;
    const query = new URLSearchParams({ method, path: operationPath });
    const { response, data } = await python(`/contracts/sources/${visible.sourceId}/versions/${visible.versionId}/operation?${query}`);
    return res.status(response.status).json(data);
  }));

  // Regenerate typed client code from a contract version the user can see through one of their projects.
  app.post('/api/ide/contracts/sources/:sourceId/versions/:versionId/generate', needs('frontend'), guard('Code could not be generated.', async (req, res) => {
    const visible = await visibleVersion(req, res);
    if (!visible) return;
    const { sourceId, versionId } = visible;
    const { target, base_url, search } = req.body || {};
    const { response, data } = await python(`/contracts/sources/${sourceId}/versions/${versionId}/generate`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target, base_url, search }),
    });
    return res.status(response.status).json(data);
  }));

  // Drafts: an operator's uncommitted contract edit, judged before it lands (preview stores nothing), and
  // shared with consumers as a draft alert on request. Personal tokens only: a teammate token stays read-only.
  const draftRequest = (req: Request, res: Response) => {
    const projectId = project(req, res);
    if (!projectId) return null;
    const user = userOf(res);
    if (user.issued_by || !deps.canOperateProject(user, projectId)) {
      res.status(403).json({ detail: 'Previewing and sharing drafts needs operator access with a personal IDE token.' });
      return null;
    }
    if (!SOURCE_ID.test(req.params.sourceId || '')) { res.status(400).json({ detail: 'Invalid contract.' }); return null; }
    const content = req.body?.content;
    if (typeof content !== 'string' || !content.trim()) { res.status(400).json({ detail: 'Send the draft document as content.' }); return null; }
    if (Buffer.byteLength(content) > MAX_DRAFT_BYTES) { res.status(413).json({ detail: 'The draft exceeds the 2 MB limit.' }); return null; }
    return { projectId, user, content };
  };
  const short = (value: unknown) => (typeof value === 'string' && value.trim() ? value.slice(0, 200) : undefined);

  app.post('/api/ide/projects/:projectId/contracts/:sourceId/drafts/preview', needs('frontend'), guard('The draft could not be checked.', async (req, res) => {
    const draft = draftRequest(req, res);
    if (!draft) return;
    const { response, data } = await python(
      `/contracts/projects/${encodeURIComponent(draft.projectId)}/sources/${req.params.sourceId}/drafts/preview`,
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ content: draft.content }) },
      90_000);
    return res.status(response.status).json(data);
  }));

  app.post('/api/ide/projects/:projectId/contracts/:sourceId/drafts', needs('frontend'), guard('The draft could not be shared.', async (req, res) => {
    const draft = draftRequest(req, res);
    if (!draft) return;
    const { response, data } = await python(
      `/contracts/projects/${encodeURIComponent(draft.projectId)}/sources/${req.params.sourceId}/drafts`,
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        content: draft.content, author: { id: draft.user.sub, name: draft.user.name || draft.user.email || draft.user.sub },
        branch: short(req.body?.branch), base_commit: short(req.body?.base_commit) }) }, 90_000);
    return res.status(response.status).json(data);
  }));

  // For a back-end developer whose code moved away from the contract: an AI-proposed OpenAPI fragment to review.
  // It sends code to the configured model, so it needs a personal token of a project operator, like drafts.
  app.post('/api/ide/projects/:projectId/events/:eventId/contract-patch', needs('frontend'), guard('A contract update could not be proposed.', async (req, res) => {
    const projectId = project(req, res);
    const eventId = projectId && event(req, res);
    if (!eventId) return;
    const user = userOf(res);
    if (user.issued_by || !deps.canOperateProject(user, projectId!)) {
      return res.status(403).json({ detail: 'Proposing contract updates needs operator access with a personal IDE token.' });
    }
    const { response, data } = await python(`/contracts/projects/${encodeURIComponent(projectId!)}/events/${eventId}/contract-patch`,
      { method: 'POST' }, 180_000);
    return res.status(response.status).json(data);
  }));

  // --- agent change verification (.archcore/regression/agent-change-verification.spec.md) -------------
  // Starting one spends model budget and reads the owner's working tree, so it needs a personal token of a
  // project operator (clause 21); reading one needs project access only.
  const intentOf = (value: unknown) => (value && typeof value === 'object' && !Array.isArray(value) ? value : undefined);
  app.post('/api/ide/projects/:projectId/verifications', needs('regression'), guard('The change could not be verified.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const user = userOf(res);
    if (user.issued_by || !deps.canOperateProject(user, projectId)) {
      return res.status(403).json({ detail: 'Verifying changes needs operator access with a personal IDE token.' });
    }
    const candidate = req.body?.candidate ?? 'working_tree';
    const base = req.body?.base_revision_id;
    if (typeof candidate !== 'string' || !CANDIDATE.test(candidate)) {
      return res.status(400).json({ detail: 'candidate must be a revision id, "working_tree" or a commit SHA.' });
    }
    if (base !== undefined && (typeof base !== 'string' || !REVISION_ID.test(base))) {
      return res.status(400).json({ detail: 'base_revision_id must be a revision id.' });
    }
    const { response, data } = await python(`/projects/${encodeURIComponent(projectId)}/verifications`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User-Id': user.sub },
      body: JSON.stringify({ candidate_revision_id: candidate, base_revision_id: base, intent: intentOf(req.body?.intent) }),
    }, 60_000);
    const body = data && typeof data.detail === 'object' && data.detail ? data.detail : data;
    return res.status(response.status).json(body);
  }));

  app.get('/api/ide/projects/:projectId/verifications/:verificationId', needs('regression'), guard('The verification is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    if (!VERIFICATION_ID.test(req.params.verificationId || '')) return res.status(400).json({ detail: 'Invalid verification.' });
    const { response, data } = await python(
      `/projects/${encodeURIComponent(projectId)}/verifications/${req.params.verificationId}`,
      { headers: { 'X-User-Id': userOf(res).sub } });
    return res.status(response.status).json(data);
  }));

  // Reports the project's own CI produced for a commit: ESLint, tsc, axe, npm audit/outdated, bundle stats.
  // A project CI token or an operator's personal token may upload; Developer Assistant never runs these tools.
  app.post('/api/ide/projects/:projectId/tool-reports', guard('The tool report could not be stored.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const user = userOf(res);
    const allowed = user.ci || (!user.issued_by && deps.canOperateProject(user, projectId));
    if (!allowed) return res.status(403).json({ detail: 'Uploading tool reports needs the project CI token or operator access.' });
    const { commit, kind, report } = req.body || {};
    if (typeof commit !== 'string' || !COMMIT_SHA.test(commit)) return res.status(400).json({ detail: 'Name the full commit SHA.' });
    if (typeof kind !== 'string' || !TOOL_REPORT_KINDS.has(kind)) {
      return res.status(400).json({ detail: `kind must be one of ${[...TOOL_REPORT_KINDS].join(', ')}.` });
    }
    if (report === undefined || report === null || report === '') return res.status(400).json({ detail: 'report is required.' });
    const body = JSON.stringify({ commit, kind, report });
    if (Buffer.byteLength(body) > MAX_TOOL_REPORT_BYTES) return res.status(413).json({ detail: 'The report exceeds the 20 MB limit.' });
    const uploader = user.ci ? `${user.sub} via ${user.issued_by?.sub}` : user.sub;
    const { response, data } = await python(`/code-quality/projects/${encodeURIComponent(projectId)}/tool-reports`,
      { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User-Id': uploader }, body }, 60_000);
    return res.status(response.status).json(data);
  }));

  // Test results the agent or CI ran: JUnit XML bound to the verification's candidate (clause 14).
  app.post('/api/ide/projects/:projectId/verifications/:verificationId/test-results', needs('regression'), guard('The test results could not be stored.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const user = userOf(res);
    if (user.issued_by || !deps.canOperateProject(user, projectId)) {
      return res.status(403).json({ detail: 'Uploading test results needs operator access with a personal IDE token.' });
    }
    if (!VERIFICATION_ID.test(req.params.verificationId || '')) return res.status(400).json({ detail: 'Invalid verification.' });
    const junit = req.body?.junit_xml;
    if (typeof junit !== 'string' || !junit.trim()) return res.status(400).json({ detail: 'junit_xml is required.' });
    if (Buffer.byteLength(junit) > MAX_JUNIT_BYTES) return res.status(413).json({ detail: 'The JUnit XML exceeds the 5 MB limit.' });
    const { response, data } = await python(
      `/projects/${encodeURIComponent(projectId)}/verifications/${req.params.verificationId}/test-results`,
      { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User-Id': user.sub }, body: JSON.stringify({ junit_xml: junit }) },
      60_000);
    return res.status(response.status).json(data);
  }));

  // One call of a test tool, answered by the same handler as DIA's chat (agent-written-test-checks clauses 27-28).
  // The token is authenticated by the /api/ide middleware; project read access is re-checked here on every call.
  app.post('/api/ide/projects/:projectId/test-tools/:tool', needs('test-checks'), guard('The test tool is unavailable.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const tool = req.params.tool || '';
    if (!TEST_TOOLS.has(tool)) return res.status(404).json({ detail: 'No such test tool.' });
    const user = userOf(res);
    if (tool === 'upload_test_report' && (user.issued_by || user.ci || !deps.canOperateProject(user, projectId))) {
      return res.status(403).json({ detail: 'Uploading test reports needs operator access with a personal IDE token.' });
    }
    const source = req.body && typeof req.body === 'object' ? req.body : {};
    const { commit_sha: commit, revision_id: revision, arguments: args = {} } = source;
    if (commit !== undefined && (typeof commit !== 'string' || !COMMIT_SHA.test(commit))) {
      return res.status(400).json({ detail: 'commit_sha must be a full commit SHA.' });
    }
    if (revision !== undefined && (typeof revision !== 'string' || !REVISION_ID.test(revision))) {
      return res.status(400).json({ detail: 'revision_id must be a revision id.' });
    }
    if (!args || typeof args !== 'object' || Array.isArray(args)) return res.status(400).json({ detail: 'arguments must be an object.' });
    // Recorded fixtures come from the back end project: reading them needs access to it too (clause 45).
    const named = tool === 'api_fixtures' ? (args as { provider_project_id?: unknown }).provider_project_id : undefined;
    if (typeof named === 'string' && !deps.canAccessProject(user, named)) {
      return res.status(403).json({ detail: `You need read access to ${named} to use its recordings.` });
    }
    const body = JSON.stringify({ commit_sha: commit, revision_id: revision, arguments: args });
    if (Buffer.byteLength(body) > MAX_TEST_REPORT_BYTES + 64 * 1024) {
      return res.status(413).json({ detail: 'The report exceeds the 10 MB limit.' });
    }
    const { response, data } = await python(`/projects/${encodeURIComponent(projectId)}/test-tools/${tool}`,
      { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User-Id': user.sub }, body }, 120_000);
    const provider = tool === 'api_fixtures' && data && typeof data === 'object'
      ? (data as { provider_project_id?: unknown }).provider_project_id : undefined;
    if (provider !== undefined && (typeof provider !== 'string' || !deps.canAccessProject(user, provider))) {
      // Checked before anything recorded leaves the server: the back end it came from is named only in Python.
      return res.status(403).json({ detail: `The fixtures come from back end project ${String(provider)}; you need read access to it.` });
    }
    return res.status(response.status).json(data);
  }));

  // A prediction before the change: what depends on the symbols or files the agent plans to touch (clause 12).
  // It reads the graph only, so any reader of the project may ask.
  const names = (value: unknown, max: number) => (Array.isArray(value) && value.length <= max
    && value.every((item) => typeof item === 'string' && item.trim() && item.length <= 500) ? value as string[] : undefined);
  app.post('/api/ide/projects/:projectId/impact-predictions', needs('regression'), guard('The impact could not be predicted.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const revision = req.body?.revision;
    if (revision !== undefined && (typeof revision !== 'string' || !CANDIDATE.test(revision))) {
      return res.status(400).json({ detail: 'revision must be a revision id, "working_tree" or a commit SHA.' });
    }
    const symbols = req.body?.symbols === undefined ? undefined : names(req.body.symbols, 50);
    const paths = req.body?.paths === undefined ? undefined : names(req.body.paths, 200);
    if ((req.body?.symbols !== undefined && !symbols) || (req.body?.paths !== undefined && !paths) || (!symbols && !paths)) {
      return res.status(400).json({ detail: 'Name up to 50 symbols and/or up to 200 paths you plan to change.' });
    }
    const { response, data } = await python(`/projects/${encodeURIComponent(projectId)}/impact-predictions`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User-Id': userOf(res).sub },
      body: JSON.stringify({ revision, symbols, paths }),
    }, 90_000);
    return res.status(response.status).json(data);
  }));

  // The linked front ends that call these routes, in the live and in the newest code (spec linked-repositories).
  app.post('/api/ide/projects/:projectId/route-callers', needs('frontend'), guard('The front-end callers could not be checked.', async (req, res) => {
    const projectId = project(req, res);
    if (!projectId) return;
    const { response, data } = await python(`/frontend/projects/${encodeURIComponent(projectId)}/route-callers`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ routes: req.body?.routes }),
    }, 90_000);
    return res.status(response.status).json(response.ok ? readableCallers(data, (id) => deps.canAccessProject(userOf(res), id)) : data);
  }));

  // Live events for up to MAX_STREAM_PROJECTS projects, as server-sent events.
  app.get('/api/ide/events/stream', needs('frontend'), async (req, res) => {
    const projects = [...new Set(String(req.query.projects || '').split(',').map((part) => part.trim()).filter(Boolean))];
    if (!projects.length || projects.length > MAX_STREAM_PROJECTS || projects.some((id) => !PROJECT_ID.test(id))) {
      return res.status(400).json({ detail: `Name between 1 and ${MAX_STREAM_PROJECTS} projects.` });
    }
    if (projects.some((projectId) => !deps.canAccessProject(userOf(res), projectId))) {
      return res.status(403).json({ detail: 'Project access denied.' });
    }
    await pipeEventStream(res, `${deps.apiUrl}/contracts/events/stream?projects=${encodeURIComponent(projects.join(','))}${wantsUpdates(req) ? '&updates=1' : ''}`,
      deps.internalSecret);
  });

  // --- project handoff and the agent work log (.archcore/project-handoff/*.spec.md) -----------------------------
  // Reads need project access (CI tokens are refused by the middleware); every answer is for the token's own user.
  const handoff = (projectId: string, path: string) => `/handoff/projects/${encodeURIComponent(projectId)}${path}`;
  const asOwner = async (res: Response, path: string, init: RequestInit = {}) => {
    const { response, data } = await python(path, {
      ...init, headers: { 'Content-Type': 'application/json', 'X-User-Id': userOf(res).sub, ...(init.headers as any || {}) },
    }, 60_000);
    return res.status(response.status).json(data);
  };
  const query = (req: Request, names: string[]) => {
    const params = new URLSearchParams();
    for (const name of names) if (typeof req.query[name] === 'string') params.set(name, (req.query[name] as string).slice(0, 200));
    return params.size ? `?${params}` : '';
  };
  app.get('/api/ide/projects/:projectId/context', needs('handoff'), guard('Project context is unavailable.', async (req, res) => {
    const projectId = project(req, res); if (!projectId) return;
    return asOwner(res, handoff(projectId, '/context'));
  }));
  // Handoff clause 50: the brief is always the token owner's; no member parameter is passed on.
  app.get('/api/ide/projects/:projectId/reentry-brief', needs('handoff'), guard('Your brief is unavailable.', async (req, res) => {
    const projectId = project(req, res); if (!projectId) return;
    return asOwner(res, handoff(projectId, `/brief${query(req, ['prose'])}`));
  }));
  app.get('/api/ide/projects/:projectId/handoff-notes', needs('handoff'), guard('Handoff notes are unavailable.', async (req, res) => {
    const projectId = project(req, res); if (!projectId) return;
    return asOwner(res, handoff(projectId, `/notes${query(req, ['since', 'limit'])}`));
  }));
  // Handoff clause 51: a personal token of a project member saves a draft as its owner's.
  app.post('/api/ide/projects/:projectId/handoff-notes/draft', needs('handoff'), guard('The draft could not be saved.', async (req, res) => {
    const projectId = project(req, res); if (!projectId) return;
    if (userOf(res).issued_by) return res.status(403).json({ detail: 'Saving a handoff draft needs a personal IDE token.' });
    const body = req.body && typeof req.body === 'object' ? req.body : {};
    return asOwner(res, handoff(projectId, '/notes/agent-draft'), { method: 'POST',
      body: JSON.stringify({ sections: body.sections, refs: body.refs, successor: body.successor }) });
  }));
  // Handoff clause 52: publishing, withdrawing, transferring and undoing are for people in the app.
  const refuse = (_req: Request, res: Response) =>
    res.status(403).json({ detail: 'Publish, withdraw, transfer and undo in the Developer Assistant app; IDE tokens cannot.' });
  for (const path of ['/handoff-notes/:noteId/publish', '/handoff-notes/:noteId/withdraw', '/transfers', '/transfers/:batchId/undo']) {
    app.post(`/api/ide/projects/:projectId${path}`, needs('handoff'), refuse);
  }
  // Work-log clause 1: a personal token whose owner operates the project; the client is described, never trusted.
  app.post('/api/ide/projects/:projectId/work-log', needs('handoff'), guard('The work log could not be reached; nothing was saved.', async (req, res) => {
    const projectId = project(req, res); if (!projectId) return;
    const user = userOf(res);
    if (user.issued_by || !deps.canOperateProject(user, projectId)) {
      return res.status(403).json({ detail: 'Recording work needs operator access with a personal IDE token.' });
    }
    const body = req.body && typeof req.body === 'object' ? req.body : {};
    const fields = ['goal', 'done', 'decisions', 'dropped', 'open', 'verification_ids', 'commits', 'branch', 'client_name', 'client_version'];
    return asOwner(res, handoff(projectId, '/work-log'), { method: 'POST',
      body: JSON.stringify(Object.fromEntries(fields.filter((key) => key in body).map((key) => [key, body[key]]))) });
  }));
  app.get('/api/ide/projects/:projectId/work-log', needs('handoff'), guard('The work log is unavailable.', async (req, res) => {
    const projectId = project(req, res); if (!projectId) return;
    return asOwner(res, handoff(projectId, `/work-log${query(req, ['author', 'since', 'limit'])}`));
  }));
}

/** Forward a server-sent event stream from the Python service until either side closes. */
export async function pipeEventStream(res: Response, url: string, internalSecret: string): Promise<void> {
  const controller = new AbortController();
  res.on('close', () => controller.abort());
  try {
    const upstream = await fetch(url, {
      headers: { 'X-Internal-Secret': internalSecret, Accept: 'text/event-stream' }, signal: controller.signal });
    if (!upstream.ok || !upstream.body) {
      res.status(upstream.status || 502).json({ detail: 'The update stream is unavailable.' });
      return;
    }
    res.status(200);
    res.set({ 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache, no-transform', Connection: 'keep-alive',
      'X-Accel-Buffering': 'no' });
    res.flushHeaders();
    const reader = upstream.body.getReader();
    try {
      while (!controller.signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!res.write(Buffer.from(value))) await new Promise<void>((resolve) => res.once('drain', resolve));
      }
    } finally {
      await reader.cancel().catch(() => undefined);
      if (!res.writableEnded) res.end();
    }
  } catch {
    if (!res.headersSent) res.status(502).json({ detail: 'The update stream is unavailable.' });
    else if (!res.writableEnded) res.end();
  }
}

/** Token management for the signed-in user (registered after session authentication). */
export function registerIdeTokenRoutes(app: Express, deps: IdeDependencies): void {
  const signedIn = (res: Response) => {
    const user = deps.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to manage IDE tokens.' }); return null; }
    return user;
  };
  const sameOrigin = (req: Request, res: Response) => {
    if (req.get('origin') === deps.webOrigin) return true;
    res.status(403).json({ detail: 'Requests must come from the application origin.' });
    return false;
  };

  app.get('/api/ide-tokens', (_req, res) => {
    const user = signedIn(res);
    if (user) res.json({ tokens: deps.listTokens(user) });
  });

  app.post('/api/ide-tokens', (req, res) => {
    const user = signedIn(res);
    if (!user || !sameOrigin(req, res)) return;
    const name = typeof req.body?.name === 'string' ? req.body.name : '';
    try {
      const { token, row } = deps.createToken(user, name);
      // The token text is shown once; only its hash is stored.
      return res.json({ token, row });
    } catch (error: any) {
      return res.status(409).json({ detail: error?.message || 'The token could not be created.' });
    }
  });

  // A token for a teammate without an account here; it reads only the chosen projects.
  app.post('/api/ide-tokens/teammates', (req, res) => {
    const user = signedIn(res);
    if (!user || !sameOrigin(req, res)) return;
    const teammate = typeof req.body?.teammate === 'string' ? req.body.teammate.trim() : '';
    const projects = Array.isArray(req.body?.projects) ? [...new Set<string>(req.body.projects.filter((p: unknown) => typeof p === 'string'))] : [];
    if (!teammate) return res.status(400).json({ detail: 'Name the teammate the token is for.' });
    if (!projects.length || projects.length > MAX_STREAM_PROJECTS || projects.some((projectId) => !PROJECT_ID.test(projectId))) {
      return res.status(400).json({ detail: `Choose between 1 and ${MAX_STREAM_PROJECTS} projects.` });
    }
    const refused = projects.filter((projectId) => !deps.canManageProject(user, projectId));
    if (refused.length) {
      return res.status(403).json({ detail: `You need administrator access to ${refused.join(', ')} to give a teammate access.` });
    }
    try {
      const { token, row } = deps.issueTeammateToken(user, teammate, projects);
      return res.json({ token, row });
    } catch (error: any) {
      return res.status(409).json({ detail: error?.message || 'The token could not be created.' });
    }
  });

  // A CI token for one project; only its administrators issue one.
  app.post('/api/ide-tokens/ci', (req, res) => {
    const user = signedIn(res);
    if (!user || !sameOrigin(req, res)) return;
    const projectId = typeof req.body?.project === 'string' ? req.body.project.trim() : '';
    if (!PROJECT_ID.test(projectId)) return res.status(400).json({ detail: 'Choose the project the CI token is for.' });
    if (!deps.canManageProject(user, projectId)) {
      return res.status(403).json({ detail: `You need administrator access to ${projectId} to create its CI token.` });
    }
    try {
      const { token, row } = deps.issueCiToken(user, projectId);
      return res.json({ token, row });
    } catch (error: any) {
      return res.status(409).json({ detail: error?.message || 'The token could not be created.' });
    }
  });

  app.delete('/api/ide-tokens/:tokenId', (req, res) => {
    const user = signedIn(res);
    if (!user || !sameOrigin(req, res)) return;
    if (!TOKEN_ID.test(req.params.tokenId || '')) return res.status(400).json({ detail: 'Invalid token.' });
    return deps.revokeToken(user, req.params.tokenId)
      ? res.json({ revoked: true })
      : res.status(404).json({ detail: 'No such token.' });
  });
}
