/**
 * Posts release gate outcomes as commit statuses, so a branch protection rule enforces the gate without a CI file
 * (@.archcore/release/release-gate-automation.spec.md clauses 7-10, 14, F3;
 * @.archcore/release/dia-posts-gate-statuses-with-the-git-source-token.adr.md).
 *
 * The Python service keeps the queue and decides what changed; this loop only reads the token the project's Git
 * source already saved in the desktop helper, posts, and acknowledges. A failed post stays queued with its reason
 * and is retried next round. Statuses never accept anything: acceptance stays a browser action.
 */

export type StatusItem = {
  project_id: string; environment: string; commit_sha: string;
  outcome: string; state: 'success' | 'pending' | 'failure'; context: string; description: string; link: string;
  git_source: { repository: string; remote_url: string | null; credential_id: string; user_id: string; host: string; path: string };
};

export type PublisherDependencies = {
  apiUrl: string;
  internalSecret: string;
  webOrigin: string;
  /** The saved Git source token, or null when none is saved or the desktop helper is unreachable. */
  gitToken: (projectId: string, credentialId: string) => Promise<string | null>;
  fetchImpl?: typeof fetch;
  /** Whether the Release gate module runs; a round is skipped while it does not. */
  running?: () => Promise<boolean>;
};

const GITLAB_STATE = { success: 'success', pending: 'pending', failure: 'failed' } as const;

/** Where and what to post: GitHub for github.com, the GitLab API of the source's host otherwise. */
export function statusRequest(item: StatusItem, webOrigin: string, token: string): { url: string; init: RequestInit } {
  const { host, path } = item.git_source;
  const targetUrl = new URL(item.link, webOrigin).toString();
  if (host === 'github.com') {
    return {
      url: `https://api.github.com/repos/${path}/statuses/${item.commit_sha}`,
      init: { method: 'POST', headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json',
        'User-Agent': 'developer-assistant-release-gate', 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: item.state, target_url: targetUrl, description: item.description, context: item.context }) },
    };
  }
  // [assumption] Any host other than github.com is a GitLab instance; GitHub Enterprise is not supported yet.
  return {
    url: `https://${host}/api/v4/projects/${encodeURIComponent(path)}/statuses/${item.commit_sha}`,
    init: { method: 'POST', headers: { 'PRIVATE-TOKEN': token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: GITLAB_STATE[item.state], target_url: targetUrl, description: item.description, name: item.context }) },
  };
}

/** F3: a token without access is named as such, so the panel can tell the operator which scope to add. */
export function postError(status: number): string {
  return [401, 403, 404].includes(status) ? 'token_lacks_access' : `http_${status}`;
}

export function createReleaseStatusPublisher(deps: PublisherDependencies) {
  const fetchImpl = deps.fetchImpl ?? fetch;
  const internal = { 'X-Internal-Secret': deps.internalSecret, 'Content-Type': 'application/json' };

  const ack = (item: StatusItem, error?: string) => fetchImpl(`${deps.apiUrl}/release/status-queue/ack`, {
    method: 'POST', headers: internal, signal: AbortSignal.timeout(10_000),
    body: JSON.stringify({ project_id: item.project_id, environment: item.environment, commit_sha: item.commit_sha,
      state: item.state, outcome: item.outcome, ...(error ? { error } : {}) }),
  });

  const post = async (item: StatusItem, tokens: Map<string, Promise<string | null>>): Promise<string | undefined> => {
    const key = `${item.project_id}\u0000${item.git_source.credential_id}`;
    if (!tokens.has(key)) tokens.set(key, deps.gitToken(item.project_id, item.git_source.credential_id).catch(() => null));
    const token = await tokens.get(key);
    if (!token) return 'token_unavailable';
    const { url, init } = statusRequest(item, deps.webOrigin, token);
    try {
      const response = await fetchImpl(url, { ...init, signal: AbortSignal.timeout(15_000) });
      return response.ok ? undefined : postError(response.status);
    } catch { return 'unreachable'; }
  };

  /** One round: read the queue, post each item, acknowledge each. Returns how many posted and failed. */
  const runOnce = async (): Promise<{ posted: number; failed: number }> => {
    if (deps.running && !await deps.running()) return { posted: 0, failed: 0 };
    const listed = await fetchImpl(`${deps.apiUrl}/release/status-queue`, { headers: internal, signal: AbortSignal.timeout(30_000) });
    if (!listed.ok) return { posted: 0, failed: 0 };
    const { items = [] } = await listed.json().catch(() => ({})) as { items?: StatusItem[] };
    const tokens = new Map<string, Promise<string | null>>();  // one helper call per credential per round
    let posted = 0; let failed = 0;
    for (const item of items) {
      const error = await post(item, tokens);
      if (error) failed += 1; else posted += 1;
      await ack(item, error).catch(() => undefined);  // an unacknowledged post is simply posted again next round
    }
    return { posted, failed };
  };

  const start = (intervalMs: number) => {
    if (intervalMs <= 0) return;
    let running = false;
    const tick = async () => {
      if (running) return;
      running = true;
      try { await runOnce(); } catch { /* API unavailable: next round retries */ } finally { running = false; }
    };
    setInterval(() => void tick(), intervalMs).unref?.();
  };

  return { runOnce, start };
}

// ----- Deploy events record the environment's baseline (automation spec clauses 5-6, F2) -----

export type DeployEvent = { repository: string; environment: string; commit_sha: string };
const FULL_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;

/** A GitHub `deployment_status` event that reports success, or null for anything else. */
export function deployEventFromGitHub(payload: any): DeployEvent | null {
  const sha = String(payload?.deployment?.sha || '').toLowerCase();
  const environment = payload?.deployment?.environment ?? payload?.deployment_status?.environment;
  const repository = payload?.repository?.full_name;
  if (payload?.deployment_status?.state !== 'success' || !FULL_SHA.test(sha)
    || typeof environment !== 'string' || typeof repository !== 'string') return null;
  return { repository, environment, commit_sha: sha };
}

/** A GitLab Deployment Hook that reports success; the full SHA comes from `commit_url`, not `short_sha`. */
export function deployEventFromGitLab(payload: any): DeployEvent | null {
  const sha = String(payload?.commit_url || '').split('/').pop()?.toLowerCase() || '';
  const repository = payload?.project?.web_url;
  if (payload?.status !== 'success' || !FULL_SHA.test(sha) || typeof payload?.environment !== 'string'
    || typeof repository !== 'string') return null;
  return { repository, environment: payload.environment, commit_sha: sha };
}

/** Forward a verified deploy event; the service ignores unknown repositories and commits with 202. */
export async function forwardDeployEvent(apiUrl: string, internalSecret: string, event: DeployEvent,
  fetchImpl: typeof fetch = fetch): Promise<{ status: number; body: unknown }> {
  const response = await fetchImpl(`${apiUrl}/release/deploy-events`, {
    method: 'POST', headers: { 'X-Internal-Secret': internalSecret, 'Content-Type': 'application/json' },
    body: JSON.stringify(event), signal: AbortSignal.timeout(10_000),
  });
  const body = await response.json().catch(() => ({}));
  // A name the gate refuses (422) is the sender's data, not our failure: acknowledge so it is not redelivered.
  return { status: response.status >= 500 ? 503 : 202, body };
}
