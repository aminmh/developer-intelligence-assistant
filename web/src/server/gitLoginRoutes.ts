/**
 * Git sign-in and projects added from Git (.archcore/git-sign-in/git-sign-in.spec.md).
 *
 * - `/api/auth/providers` and `/api/auth/git/:provider/…` run without a session and are registered before it.
 * - `/api/git-projects…` needs a session that started with Git: it works with that user's own Git token, which lives
 *   only in this process and only as long as the session. No response carries it.
 */
import type { Express, Request, Response } from 'express';
import { authAddGitProject, authConfigured, authIsGlobalAdmin, authKnowsProject, authOnSignOut, authProjectsFor, authReplaceGitAccess,
  authSessionKey, authStartGitFlow, authStartSession, authTakeGitFlow, authTrustsGitSource, type GitCheck } from './oidcAuth';
import { addableRepositories, authorizeUrl, canAddFrom, exchangeCode, identify, inParallel, ownerAllowed, pathOn, repository, repositoryRole,
  validPath, type GitIdentity, type LoginProvider } from './gitLogin';

export type GitSourceRow = { project_id: string; user_id: string; repository: string; remote_url?: string | null };
export type GitLoginDependencies = {
  apiUrl: string; internalSecret: string; webOrigin: string;
  providers: LoginProvider[];
  getUser: (res: Response) => { sub: string } | null | undefined;
  /** Stands in for the provider and the API in tests. */
  fetch?: typeof fetch;
};
export type SignInToken = { token: string; username: string };
type HeldToken = { sub: string; identity: GitIdentity; login: LoginProvider; token: string; expires: number };

const PROJECT_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;

export function registerGitSignIn(app: Express, deps: GitLoginDependencies) {
  const fetchFn = deps.fetch ?? fetch;
  const held = new Map<string, HeldToken>();
  const adding = new Set<string>();
  const redirectUri = (login: LoginProvider) => `${deps.webOrigin.replace(/\/+$/, '')}/api/auth/git/${login.provider}/callback`;
  const loginFor = (req: Request) => deps.providers.find((login) => login.provider === req.params.provider);
  authOnSignOut((key) => { held.delete(key); });

  const api = (path: string, init: RequestInit = {}, sub?: string) => fetchFn(`${deps.apiUrl}${path}`, { ...init, headers: {
    'X-Internal-Secret': deps.internalSecret, ...(sub ? { 'X-User-Id': sub } : {}), ...(init.body ? { 'Content-Type': 'application/json' } : {}) } });
  const gitSources = async (): Promise<GitSourceRow[]> => {
    const response = await api('/telemetry/git/sources', { signal: AbortSignal.timeout(10_000) });
    const data = await response.json().catch(() => null) as { sources?: GitSourceRow[] } | null;
    if (!response.ok || !Array.isArray(data?.sources)) throw new Error('Git sources are unavailable.');
    return data.sources;
  };
  const live = (key: string | null): HeldToken | null => {
    for (const [id, entry] of held) if (entry.expires <= Date.now()) held.delete(id);
    return (key && held.get(key)) || null;
  };

  app.get('/api/auth/providers', (_req, res) => res.json({ providers: authConfigured()
    ? deps.providers.map(({ provider, label, host }) => ({ provider, label, host })) : [] }));

  app.get('/api/auth/git/:provider/login', (req, res) => {
    const login = loginFor(req);
    if (!login || !authConfigured()) return res.redirect('/?signin=failed');
    const { state, challenge } = authStartGitFlow(res, login.provider);
    return res.redirect(authorizeUrl(login, redirectUri(login), state, challenge));
  });

  app.get('/api/auth/git/:provider/callback', async (req, res) => {
    const login = loginFor(req);
    const verifier = login && authConfigured() ? authTakeGitFlow(req, res, login.provider, req.query.state) : null;
    if (!login || !verifier || typeof req.query.code !== 'string' || !req.query.code) return res.redirect('/?signin=failed');
    let token: string; let expires: number; let identity: GitIdentity;
    try {
      ({ token, expires } = await exchangeCode(login, redirectUri(login), req.query.code, verifier, fetchFn));
      identity = await identify(login, token, fetchFn);
    } catch { return res.redirect('/?signin=failed'); }
    const user = { sub: identity.sub, name: identity.name, ...(identity.email ? { email: identity.email, email_verified: true } : {}) };
    try {
      const sources = (await gitSources()).filter((source) => authTrustsGitSource(source))
        .flatMap((source) => { const path = pathOn(login, source.repository); return path ? [{ ...source, path }] : []; });
      const checks: GitCheck[] = await inParallel(sources, async ({ project_id, repository: key, path }) => (
        { project_id, repository: key, role: await repositoryRole(login, token, identity, path, fetchFn) }));
      authReplaceGitAccess(user, checks);
      // Anyone can hold an account on a public Git host, so an account alone opens nothing.
      if (!authIsGlobalAdmin(user) && !authProjectsFor(user).length && !(await addableRepositories(login, token, '', fetchFn)).length) {
        return res.redirect(checks.some((check) => check.role === undefined) ? '/?signin=unavailable' : '/?signin=no_projects');
      }
    } catch { return res.redirect('/?signin=unavailable'); }
    held.set(authStartSession(res, user), { sub: user.sub, identity, login, token, expires });
    return res.redirect('/');
  });

  const registerProjects = () => {
    /** The caller's own Git session, or a 409 the picker turns into "connect again". */
    const connected = (req: Request, res: Response): HeldToken | null => {
      const user = deps.getUser(res);
      const entry = live(authSessionKey(req));
      if (user && entry && entry.sub === user.sub) return entry;
      res.status(409).json({ code: 'git_reconnect', detail: 'Connect to Git again to see your repositories.' });
      return null;
    };

    app.get('/api/git-projects/repositories', async (req, res) => {
      const entry = connected(req, res); if (!entry) return;
      if (!canAddFrom(entry.login)) {
        return res.json({ repositories: [], can_add: false, detail: `An administrator has not allowed adding projects from ${entry.login.host}.` });
      }
      try {
        const search = typeof req.query.search === 'string' ? req.query.search.trim().slice(0, 100) : '';
        const [found, sources] = await Promise.all([addableRepositories(entry.login, entry.token, search, fetchFn), gitSources()]);
        const used = new Set(sources.map((source) => pathOn(entry.login, source.repository)?.toLowerCase()));
        return res.json({ can_add: true, repositories: found.map((row) => ({ ...row, connected: used.has(row.path.toLowerCase()) })) });
      } catch { return res.status(502).json({ detail: `${entry.login.label} could not list your repositories. Try again.` }); }
    });

    /** Whether any store already holds this project; throws when that cannot be told. */
    const projectInUse = async (projectId: string, sources: GitSourceRow[], sub: string): Promise<boolean> => {
      const same = (value: unknown) => String(value).toLowerCase() === projectId.toLowerCase();
      if (authKnowsProject(projectId) || sources.some((source) => same(source.project_id))) return true;
      const response = await api('/data-admin/projects?refresh=true', { signal: AbortSignal.timeout(30_000) }, sub);
      const data = await response.json().catch(() => null) as { projects?: Array<{ project_id: string }> } | null;
      if (!response.ok || !Array.isArray(data?.projects)) throw new Error('The project inventory is unavailable.');
      return data.projects.some((project) => same(project.project_id));
    };

    app.post('/api/git-projects', async (req, res) => {
      if (req.get('origin') !== new URL(deps.webOrigin).origin) return res.status(403).json({ detail: 'Projects can only be added from the application.' });
      const entry = connected(req, res); if (!entry) return;
      const { login, token, identity } = entry;
      const path = req.body?.path;
      const projectId = req.body?.project_id;
      if (typeof projectId !== 'string' || !PROJECT_ID.test(projectId)) {
        return res.status(400).json({ detail: 'A project ID uses letters, digits, dots, dashes and underscores, and starts with a letter or digit.' });
      }
      if (!validPath(login, path)) return res.status(400).json({ detail: 'Choose a repository from the list.' });
      if (!ownerAllowed(login, path)) return res.status(403).json({ detail: 'An administrator has not allowed adding projects from this owner or group.' });
      const lock = projectId.toLowerCase();
      if (adding.has(lock)) return res.status(409).json({ detail: 'This project ID is being added right now.' });
      adding.add(lock);
      try {
        let repo; let key: string;
        try {
          repo = await repository(login, token, path, fetchFn);
          // The provider may answer for a renamed or moved repository, so its current owner is checked too.
          if (!repo || !ownerAllowed(login, repo.path) || await repositoryRole(login, token, identity, repo.path, fetchFn) !== 'operator') {
            return res.status(403).json({ detail: `You need write access to this repository on ${login.label}.` });
          }
          const sources = await gitSources();
          if (sources.some((source) => pathOn(login, source.repository)?.toLowerCase() === repo!.path.toLowerCase())) {
            return res.status(409).json({ detail: 'This repository already belongs to a project. Refresh your access to open it.' });
          }
          if (await projectInUse(projectId, sources, entry.sub)) return res.status(409).json({ detail: 'This project ID is already used. Choose another one.' });
        } catch { return res.status(503).json({ detail: 'The repository or project ID could not be checked. Nothing was added; try again.' }); }
        const target = `/telemetry/git/projects/${encodeURIComponent(projectId)}`;
        try {
          const saved = await api(target, { method: 'PUT', body: JSON.stringify({ repository: `${login.webBase}/${repo.path}.git`, branch: repo.default_branch }) }, entry.sub);
          const data = await saved.json().catch(() => ({})) as any;
          if (!saved.ok || typeof data.source?.repository !== 'string') {
            return res.status(saved.ok ? 502 : saved.status).json({ detail: data.detail || 'The project could not be created.' });
          }
          key = data.source.repository;
        } catch { return res.status(502).json({ detail: 'The project could not be created.' }); }
        authAddGitProject({ sub: entry.sub, name: identity.name }, { project_id: projectId, repository: key, private: repo.private });
        // From here the project exists. A failed first sync is reported, and Sync under Git source retries it.
        const synced = await api(`${target}/sync`, { method: 'POST', body: JSON.stringify(syncFields({ token, username: gitUsername(login) })) }, entry.sub)
          .then(async (response) => ({ ok: response.ok, data: await response.json().catch(() => ({})) as any })).catch(() => ({ ok: false, data: {} as any }));
        return res.status(201).json({ project_id: projectId, private: repo.private, synced: synced.ok,
          ...(synced.ok ? {} : { detail: synced.data.detail || 'The first sync failed. Retry it under Git source.' }) });
      } finally { adding.delete(lock); }
    });
  };

  return {
    /** Add the project routes. Call it after the session check is installed. */
    registerProjects,
    /** A signed-in user's own Git token for one of their Git sources, only for the exact address they signed in at. */
    tokenFor(sub: string, source: { remote_url?: string | null }): SignInToken | null {
      live(null);
      let origin = 'https://github.com';
      if (source.remote_url) { try { origin = new URL(source.remote_url).origin; } catch { return null; } }
      // The newest sign-in first: signing in again can replace an older token.
      const entry = [...held.values()].reverse().find((row) => row.sub === sub && row.login.webBase === origin);
      return entry ? { token: entry.token, username: gitUsername(entry.login) } : null;
    },
  };
}

/** GitLab takes an OAuth token over Git only with this user name. */
const gitUsername = (login: LoginProvider) => (login.provider === 'gitlab' ? 'oauth2' : 'x-access-token');
export const syncFields = ({ token, username }: SignInToken) => ({ token, token_username: username });
