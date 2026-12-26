/**
 * Git source handshake (@.archcore/code-quality/git-source-handshake.spec.md, clauses 9-14, F2-F4): proves each link
 * from the app to GitLab or GitHub and back — repository access with the saved token, whether that token can post
 * commit statuses, the webhook registration, and a round-trip test delivery.
 *
 * Every call goes to the source's own provider host, with the token the caller read through the desktop helper for
 * this one request; nothing here stores a token. `fetch` is passed in so tests can stand in for the provider.
 */

export type Provider = 'gitlab' | 'github';
export type StepName = 'repository' | 'status_scope' | 'webhook' | 'delivery';
export type StepState = 'passed' | 'failed' | 'unknown' | 'skipped';
export type Step = { name: StepName; state: StepState; reason: string; fix: string };
export type ProviderTarget = { provider: Provider; apiBase: string; path: string };
export type HandshakeSource = { repository: string; remote_url?: string | null; webhook_verified_at?: string | null };
type Fetch = typeof fetch;

const TIMEOUT_MS = 10_000;
const HOST = /^[a-z0-9.-]{1,253}$/;
const PATH_PART = /^[A-Za-z0-9_.-]{1,100}$/;

export const step = (name: StepName, state: StepState, reason = '', fix = ''): Step => ({ name, state, reason, fix });

/** The provider API for a stored identity: `owner/name` is github.com, `host/group/…/name` is a GitLab host. */
export function providerTarget(source: Pick<HandshakeSource, 'repository'>): ProviderTarget | null {
  const parts = String(source.repository || '').split('/');
  if (parts.length < 2 || !parts.slice(1).every((part) => PATH_PART.test(part))) return null;
  if (!parts[0].includes('.')) {
    return parts.length === 2 && PATH_PART.test(parts[0]) ? { provider: 'github', apiBase: 'https://api.github.com', path: parts.join('/') } : null;
  }
  const host = parts[0].toLowerCase();
  if (!HOST.test(host) || parts.length < 3) return null;
  return { provider: 'gitlab', apiBase: `https://${host}/api/v4`, path: parts.slice(1).join('/') };
}

export function authHeaders(target: ProviderTarget, token: string): Record<string, string> {
  return target.provider === 'gitlab' ? { 'PRIVATE-TOKEN': token }
    : { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'developer-assistant' };
}

export const repositoryUrl = (target: ProviderTarget) => target.provider === 'gitlab'
  ? `${target.apiBase}/projects/${encodeURIComponent(target.path)}` : `${target.apiBase}/repos/${target.path}`;

export async function call(fetchFn: Fetch, target: ProviderTarget, token: string, url: string, init: RequestInit = {}) {
  const response = await fetchFn(url, { ...init, signal: AbortSignal.timeout(TIMEOUT_MS),
    headers: { ...authHeaders(target, token), ...(init.body ? { 'Content-Type': 'application/json' } : {}) } });
  const data = await response.json().catch(() => ({})) as any;
  return { response, data };
}

/** The provider's own words for a refusal, short enough for a step reason. */
export function providerMessage(data: any, status: number): string {
  const raw = typeof data?.message === 'string' ? data.message : typeof data?.error === 'string' ? data.error
    : Array.isArray(data?.errors) ? data.errors.map((item: any) => item?.message || item).join('; ') : '';
  return (raw || `HTTP ${status}`).slice(0, 240);
}

const NAME: Record<Provider, string> = { gitlab: 'GitLab', github: 'GitHub' };

/**
 * Clauses 9-10: can the saved token see the repository, and can it post commit statuses? Also reports whether it may
 * manage webhooks (GitLab Maintainer or above with the `api` scope; GitHub repository admin), for registration.
 */
export async function checkAccess(target: ProviderTarget, token: string, fetchFn: Fetch):
  Promise<{ steps: [Step, Step]; canManageHooks: boolean }> {
  const name = NAME[target.provider];
  let repo;
  try { repo = await call(fetchFn, target, token, repositoryUrl(target)); }
  catch {
    return { canManageHooks: false, steps: [step('repository', 'failed', `${name} could not be reached at ${new URL(target.apiBase).host}.`,
      'Check the repository URL and that this server can reach the provider.'), step('status_scope', 'skipped')] };
  }
  if (!repo.response.ok) {
    const rejected = repo.response.status === 401;
    return { canManageHooks: false, steps: [step('repository', 'failed',
      rejected ? `${name} rejected the saved token.` : `The saved token cannot see this repository (${providerMessage(repo.data, repo.response.status)}).`,
      rejected ? 'Save a valid token in the Access token field.' : "Give the token's user access to the repository."),
    step('status_scope', 'skipped')] };
  }
  const reached = step('repository', 'passed', `The saved token can read ${target.path}.`);

  if (target.provider === 'gitlab') {
    const permissions = repo.data?.permissions || {};
    const level = Math.max(permissions.project_access?.access_level || 0, permissions.group_access?.access_level || 0);
    let scopes: string[] | null = null;
    try {
      const self = await call(fetchFn, target, token, `${target.apiBase}/personal_access_tokens/self`);
      scopes = self.response.ok && Array.isArray(self.data?.scopes) ? self.data.scopes.map(String) : null;
    } catch { scopes = null; }
    if (scopes === null) {
      return { canManageHooks: level >= 40, steps: [reached, step('status_scope', 'unknown',
        'GitLab did not say which scopes this token has.', 'The first posted status will show it; a token with the api scope can post them.')] };
    }
    const api = scopes.includes('api');
    return { canManageHooks: api && level >= 40, steps: [reached, api
      ? step('status_scope', 'passed', 'The token has the api scope, so it can post commit statuses.')
      : step('status_scope', 'failed', `The token's scopes are ${scopes.join(', ') || 'none'}; posting statuses needs api.`,
        'Create a token with the api scope and save it.')] };
  }

  const admin = repo.data?.permissions?.admin === true;
  const header = repo.response.headers.get('x-oauth-scopes');
  if (header === null) {
    return { canManageHooks: admin, steps: [reached, step('status_scope', 'unknown',
      'GitHub does not list the permissions of a fine-grained token.',
      'Give it "Commit statuses: write"; the first posted status will confirm it.')] };
  }
  const scopes = header.split(',').map((item) => item.trim()).filter(Boolean);
  const statuses = scopes.includes('repo') || scopes.includes('repo:status');
  return { canManageHooks: admin && (scopes.includes('repo') || scopes.some((item) => item.endsWith('repo_hook'))),
    steps: [reached, statuses
      ? step('status_scope', 'passed', 'The token has the repo:status scope, so it can post commit statuses.')
      : step('status_scope', 'failed', `The token's scopes are ${scopes.join(', ') || 'none'}; posting statuses needs repo:status.`,
        'Create a token with the repo:status scope and save it.')] };
}

export const WEBHOOK_EVENTS: Record<Provider, string[]> = {
  gitlab: ['Push events', 'Merge request events', 'Deployment events'], github: ['push', 'deployment_status'] };

const hooksUrl = (target: ProviderTarget) => `${repositoryUrl(target)}/hooks`;

/** The provider's webhook for `webhookUrl` on this repository, or null (one webhook per source). */
export async function findHook(target: ProviderTarget, token: string, webhookUrl: string, fetchFn: Fetch): Promise<{ id: string } | null> {
  const { response, data } = await call(fetchFn, target, token, `${hooksUrl(target)}?per_page=100`);
  if (!response.ok || !Array.isArray(data)) return null;
  const hook = data.find((item: any) => (target.provider === 'gitlab' ? item?.url : item?.config?.url) === webhookUrl);
  return hook && hook.id !== undefined ? { id: String(hook.id) } : null;
}

/**
 * Clauses 11-12 and F3: create the source's webhook, or update the one already pointing at `webhookUrl`, with the
 * secret, the address and the events in `WEBHOOK_EVENTS`. A refusal comes back with the provider's reason.
 */
export async function registerHook(target: ProviderTarget, token: string, webhookUrl: string, secret: string, fetchFn: Fetch):
  Promise<{ ok: true; id: string } | { ok: false; reason: string }> {
  const existing = await findHook(target, token, webhookUrl, fetchFn);
  const body = target.provider === 'gitlab'
    ? { url: webhookUrl, token: secret, push_events: true, merge_requests_events: true, deployment_events: true, enable_ssl_verification: webhookUrl.startsWith('https://') }
    : { ...(existing ? {} : { name: 'web' }), active: true, events: WEBHOOK_EVENTS.github,
      config: { url: webhookUrl, content_type: 'json', secret, insecure_ssl: '0' } };
  const url = existing ? `${hooksUrl(target)}/${encodeURIComponent(existing.id)}` : hooksUrl(target);
  const method = existing ? (target.provider === 'gitlab' ? 'PUT' : 'PATCH') : 'POST';
  try {
    const { response, data } = await call(fetchFn, target, token, url, { method, body: JSON.stringify(body) });
    if (!response.ok) return { ok: false, reason: `${NAME[target.provider]} refused the webhook: ${providerMessage(data, response.status)}` };
    return { ok: true, id: String(data?.id ?? existing?.id ?? '') };
  } catch {
    return { ok: false, reason: `${NAME[target.provider]} could not be reached to register the webhook.` };
  }
}

/** Clause 14: ask the provider to send a test event to the source's webhook (GitLab push event, GitHub ping). */
export async function requestTestDelivery(target: ProviderTarget, token: string, hookId: string, fetchFn: Fetch):
  Promise<{ ok: true } | { ok: false; reason: string }> {
  const url = target.provider === 'gitlab'
    ? `${hooksUrl(target)}/${encodeURIComponent(hookId)}/test/push_events` : `${hooksUrl(target)}/${encodeURIComponent(hookId)}/pings`;
  try {
    const { response, data } = await call(fetchFn, target, token, url, { method: 'POST' });
    return response.ok ? { ok: true }
      : { ok: false, reason: `${NAME[target.provider]} would not send a test delivery: ${providerMessage(data, response.status)}` };
  } catch {
    return { ok: false, reason: `${NAME[target.provider]} could not be reached to send a test delivery.` };
  }
}

/** The registry's timestamp form (UTC, to the second), so a delivery time compares as text. */
export const registryNow = () => new Date().toISOString().slice(0, 19).replace('T', ' ');

/** F4: poll until a verified delivery is recorded at or after `since`, or the time runs out. */
export async function waitForDelivery(readVerifiedAt: () => Promise<string | null>, since: string, timeoutMs: number,
  pollMs: number): Promise<string | null> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const at = await readVerifiedAt().catch(() => null);
    if (at && at >= since) return at;
    if (Date.now() >= deadline) return null;
    await new Promise((resolve) => setTimeout(resolve, Math.min(pollMs, Math.max(0, deadline - Date.now()))));
  }
}
