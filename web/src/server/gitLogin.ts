/**
 * GitLab and GitHub client for Git sign-in (.archcore/git-sign-in/git-sign-in.spec.md): the OAuth code exchange, who
 * the user is, what they may do in a repository, and which repositories they could add as projects.
 *
 * A user's token goes only to the configured provider. `fetch` is passed in so tests can stand in for the provider.
 */
import { providerTarget, type Provider } from './gitHandshake';

export type { Provider };
export type GitRole = 'viewer' | 'operator';
export type LoginProvider = {
  provider: Provider; label: string;
  /** Host as repository keys name it: `github.com`, or the GitLab host without its port. */
  host: string;
  /** Browser origin of the provider, and its REST API. */
  webBase: string; apiBase: string;
  clientId: string; clientSecret: string;
  /** Owners or groups whose repositories may be added as projects. Empty: none on a public host, all on a private one. */
  owners: string[];
};
export type GitIdentity = { sub: string; providerId: string; name: string; email?: string };
export type GitRepository = { path: string; private: boolean; default_branch: string };
type Fetch = typeof fetch;

const TIMEOUT_MS = 10_000;
const MAX_PAGES = 5;
const CONCURRENCY = 5;
const DEFAULT_TOKEN_TTL_S = 2 * 60 * 60;
const PATH_PART = /^(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}$/;

const list = (value?: string) => (value || '').split(',').map((item) => item.trim().replace(/^\/+|\/+$/g, '').toLowerCase()).filter(Boolean);

/** The sign-in providers the environment configures. A GitLab address must be a bare HTTPS origin (HTTP only on this machine). */
export function loginProviders(env: Record<string, string | undefined> = process.env): LoginProvider[] {
  const found: LoginProvider[] = [];
  if (env.GITLAB_LOGIN_CLIENT_ID && env.GITLAB_LOGIN_CLIENT_SECRET) {
    let url: URL | null = null;
    try { url = new URL(env.GITLAB_LOGIN_URL || 'https://gitlab.com'); } catch { /* reported below */ }
    const local = url?.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(url.hostname);
    if (url && (url.protocol === 'https:' || local) && url.pathname === '/' && !url.username && !url.password && !url.search && !url.hash) {
      found.push({ provider: 'gitlab', label: 'GitLab', host: url.hostname.toLowerCase(), webBase: url.origin, apiBase: `${url.origin}/api/v4`,
        clientId: env.GITLAB_LOGIN_CLIENT_ID, clientSecret: env.GITLAB_LOGIN_CLIENT_SECRET, owners: list(env.GITLAB_LOGIN_GROUPS) });
    } else console.warn('GitLab sign-in is off: GITLAB_LOGIN_URL must be an https:// address without a path.');
  }
  if (env.GITHUB_LOGIN_CLIENT_ID && env.GITHUB_LOGIN_CLIENT_SECRET) {
    found.push({ provider: 'github', label: 'GitHub', host: 'github.com', webBase: 'https://github.com', apiBase: 'https://api.github.com',
      clientId: env.GITHUB_LOGIN_CLIENT_ID, clientSecret: env.GITHUB_LOGIN_CLIENT_SECRET, owners: list(env.GITHUB_LOGIN_OWNERS) });
  }
  return found;
}

/** Whether people may add projects from this provider at all. Public hosts need a list of owners first. */
export const canAddFrom = (login: LoginProvider) => login.owners.length > 0 || !['github.com', 'gitlab.com'].includes(login.host);
export const ownerAllowed = (login: LoginProvider, path: string) => canAddFrom(login)
  && (!login.owners.length || login.owners.some((owner) => path.toLowerCase().startsWith(`${owner}/`)));

/** A repository path as a user may send it: `owner/name`, or nested groups on GitLab. */
export function validPath(login: LoginProvider, path: unknown): path is string {
  if (typeof path !== 'string') return false;
  const parts = path.split('/');
  return parts.every((part) => PATH_PART.test(part)) && (login.provider === 'github' ? parts.length === 2 : parts.length >= 2 && parts.length <= 10);
}

/** The path of a stored repository key on this provider, or null when the source lives elsewhere. */
export function pathOn(login: LoginProvider, repository: string): string | null {
  const target = providerTarget({ repository });
  if (!target || target.provider !== login.provider || !validPath(login, target.path)) return null;
  return login.provider === 'github' || new URL(target.apiBase).hostname === login.host ? target.path : null;
}

export function authorizeUrl(login: LoginProvider, redirectUri: string, state: string, challenge: string): string {
  const url = new URL(login.provider === 'gitlab' ? `${login.webBase}/oauth/authorize` : `${login.webBase}/login/oauth/authorize`);
  url.search = new URLSearchParams({ response_type: 'code', client_id: login.clientId, redirect_uri: redirectUri, state,
    code_challenge: challenge, code_challenge_method: 'S256',
    // A GitHub App takes its permissions from its registration, not from scopes.
    ...(login.provider === 'gitlab' ? { scope: 'read_api read_repository' } : {}) }).toString();
  return url.toString();
}

export async function exchangeCode(login: LoginProvider, redirectUri: string, code: string, verifier: string, fetchFn: Fetch):
  Promise<{ token: string; expires: number }> {
  const response = await fetchFn(login.provider === 'gitlab' ? `${login.webBase}/oauth/token` : `${login.webBase}/login/oauth/access_token`, {
    method: 'POST', signal: AbortSignal.timeout(TIMEOUT_MS), redirect: 'error',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json' },
    body: new URLSearchParams({ grant_type: 'authorization_code', client_id: login.clientId, client_secret: login.clientSecret,
      code, redirect_uri: redirectUri, code_verifier: verifier }) });
  const data = await response.json().catch(() => ({})) as any;
  // GitHub answers a refused code with 200 and an `error` field.
  if (!response.ok || data.error || typeof data.access_token !== 'string' || !data.access_token) throw new Error('The code exchange failed.');
  const seconds = Number(data.expires_in) > 0 ? Number(data.expires_in) : DEFAULT_TOKEN_TTL_S;
  return { token: data.access_token, expires: Date.now() + seconds * 1000 };
}

async function get(login: LoginProvider, token: string, path: string, fetchFn: Fetch) {
  const response = await fetchFn(`${login.apiBase}${path}`, { signal: AbortSignal.timeout(TIMEOUT_MS), headers: {
    Authorization: `Bearer ${token}`,
    ...(login.provider === 'github' ? { Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'developer-assistant' } : { Accept: 'application/json' }) } });
  return { status: response.status, ok: response.ok, headers: response.headers, data: await response.json().catch(() => null) as any };
}

/** The signed-in Git user. Only an address the provider has verified is kept: it is matched against commits. */
export async function identify(login: LoginProvider, token: string, fetchFn: Fetch): Promise<GitIdentity> {
  const { ok, data } = await get(login, token, '/user', fetchFn);
  if (!ok || !Number.isSafeInteger(data?.id) || data.id <= 0) throw new Error('The provider did not identify the user.');
  const providerId = String(data.id);
  const name = String(data.name || data.login || data.username || providerId).slice(0, 200);
  if (login.provider === 'gitlab') {
    return { sub: `gitlab:${login.host}:${providerId}`, providerId, name,
      ...(typeof data.email === 'string' && data.email && data.confirmed_at ? { email: data.email } : {}) };
  }
  const emails = await get(login, token, '/user/emails', fetchFn).catch(() => null);
  const primary = emails?.ok && Array.isArray(emails.data) ? emails.data.find((row: any) => row?.primary && row?.verified) : null;
  return { sub: `github:${providerId}`, providerId, name, ...(typeof primary?.email === 'string' ? { email: primary.email } : {}) };
}

const gitlabRole = (level: number): GitRole | null => (level >= 30 ? 'operator' : level >= 20 ? 'viewer' : null);
const encoded = (path: string) => encodeURIComponent(path);

/**
 * What the user may do here: a role, null when the provider says they are no member, undefined when it could not be
 * asked (timeout, server error, rate limit, rejected token). Admin is never granted from Git.
 */
export async function repositoryRole(login: LoginProvider, token: string, user: GitIdentity, path: string, fetchFn: Fetch):
  Promise<GitRole | null | undefined> {
  try {
    if (login.provider === 'gitlab') {
      const member = await get(login, token, `/projects/${encoded(path)}/members/all/${user.providerId}`, fetchFn);
      if (member.ok) {
        // An invitation still waiting for approval is no membership yet.
        return member.data?.state && member.data.state !== 'active' ? null : gitlabRole(Number(member.data?.access_level) || 0);
      }
      if (member.status !== 404 && member.status !== 403) return undefined;
      // Membership through an invited private group can be hidden from the member list, not from the project itself.
      const project = await get(login, token, `/projects/${encoded(path)}`, fetchFn);
      if (!project.ok) return project.status === 404 || project.status === 403 ? null : undefined;
      const permissions = project.data?.permissions || {};
      return gitlabRole(Math.max(Number(permissions.project_access?.access_level) || 0, Number(permissions.group_access?.access_level) || 0));
    }
    const repo = await get(login, token, `/repos/${path}`, fetchFn);
    if (!repo.ok) {
      const limited = repo.headers.get('x-ratelimit-remaining') === '0' || repo.headers.has('retry-after');
      return repo.status === 404 || (repo.status === 403 && !limited) ? null : undefined;
    }
    const can = repo.data?.permissions || {};
    if (can.push || can.maintain || can.admin) return 'operator';
    // Everyone can read a public repository, so reading one says nothing about membership.
    return can.triage || (can.pull && repo.data?.private === true) ? 'viewer' : null;
  } catch { return undefined; }
}

/** Run `work` over `items`, a few at a time, keeping their order. */
export async function inParallel<T, R>(items: T[], work: (item: T) => Promise<R>): Promise<R[]> {
  const results = new Array<R>(items.length);
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, items.length) }, async () => {
    while (next < items.length) { const index = next++; results[index] = await work(items[index]); }
  }));
  return results;
}

const shape = (login: LoginProvider, row: any): GitRepository | null => {
  const path = login.provider === 'gitlab' ? row?.path_with_namespace : row?.full_name;
  return validPath(login, path) && typeof row.default_branch === 'string' && row.default_branch
    ? { path, default_branch: row.default_branch, private: login.provider === 'gitlab' ? row.visibility !== 'public' : row.private !== false } : null;
};

/** One repository's details, or null when the user cannot see it or it has no branch yet. */
export async function repository(login: LoginProvider, token: string, path: string, fetchFn: Fetch): Promise<GitRepository | null> {
  const { ok, status, data } = await get(login, token, login.provider === 'gitlab' ? `/projects/${encoded(path)}` : `/repos/${path}`, fetchFn);
  if (!ok && status !== 404 && status !== 403) throw new Error('The provider could not be asked.');
  return ok ? shape(login, data) : null;
}

async function pages(login: LoginProvider, token: string, path: string, rows: (data: any) => any[], fetchFn: Fetch): Promise<any[]> {
  const found: any[] = [];
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    const { ok, data } = await get(login, token, `${path}${path.includes('?') ? '&' : '?'}per_page=100&page=${page}`, fetchFn);
    if (!ok) throw new Error('The provider could not list repositories.');
    const batch = rows(data);
    found.push(...batch);
    if (batch.length < 100) break;
  }
  return found;
}

/** Repositories the user can write to and may add as projects, at most a few hundred; `search` narrows by path. */
export async function addableRepositories(login: LoginProvider, token: string, search: string, fetchFn: Fetch): Promise<GitRepository[]> {
  if (!canAddFrom(login)) return [];
  let rows: any[];
  if (login.provider === 'gitlab') {
    const query = new URLSearchParams({ membership: 'true', min_access_level: '30', archived: 'false', order_by: 'last_activity_at',
      ...(search ? { search, search_namespaces: 'true' } : {}) });
    rows = await pages(login, token, `/projects?${query}`, (data) => (Array.isArray(data) ? data : []), fetchFn);
  } else {
    // Only repositories the GitHub App is installed on: the app cannot fetch any other private one.
    const installations = (await pages(login, token, '/user/installations', (data) => data?.installations ?? [], fetchFn))
      .filter((row) => login.owners.includes(String(row?.account?.login || '').toLowerCase()));
    rows = (await inParallel(installations, (row) => pages(login, token, `/user/installations/${Number(row.id)}/repositories`,
      (data) => data?.repositories ?? [], fetchFn))).flat().filter((row) => row?.permissions?.push && !row.archived);
  }
  const wanted = search.toLowerCase();
  return rows.map((row) => shape(login, row)).filter((row): row is GitRepository => Boolean(row
    && ownerAllowed(login, row.path) && row.path.toLowerCase().includes(wanted)));
}
