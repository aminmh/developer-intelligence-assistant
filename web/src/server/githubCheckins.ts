/**
 * GitHub as a check-in source: failed CI, stale pull requests and Dependabot alerts.
 * Contract: .archcore/check-in-calendar/check-in-source-events.spec.md
 * Decision: .archcore/check-in-calendar/check-in-sources-github-polling-webhooks-and-scoped-tokens.adr.md
 *
 * GitHub data becomes normalized source events; the Python service applies the project's rules to them.
 */
export type SourceEvent = {
  source: 'github';
  type: 'ci_failed' | 'stale_pull_request' | 'dependabot_alert';
  key: string;
  state: 'active' | 'recovered';
  title: string;
  url?: string;
  severity?: 'critical' | 'high' | 'medium' | 'low';
  occurred_at?: string;
  details: Record<string, unknown>;
};

const FAILED = new Set(['failure', 'timed_out', 'startup_failure']);
const DAY_MS = 86_400_000;
const SEVERITY: Record<string, SourceEvent['severity']> = { critical: 'critical', high: 'high', moderate: 'medium', medium: 'medium', low: 'low' };
const text = (value: unknown, max: number) => (typeof value === 'string' ? value.slice(0, max) : '');

/** The latest completed run of each workflow on ``branch``: failed is active, passed is recovered, others say nothing. */
export function mapWorkflowRuns(runs: any[], branch: string): SourceEvent[] {
  const latest = new Map<number, any>();
  for (const run of runs) {
    if (run?.head_branch !== branch || run?.status !== 'completed' || typeof run.workflow_id !== 'number') continue;
    const known = latest.get(run.workflow_id);
    if (!known || String(run.created_at) > String(known.created_at)) latest.set(run.workflow_id, run);
  }
  const events: SourceEvent[] = [];
  for (const [workflowId, run] of [...latest.entries()].sort(([a], [b]) => a - b)) {
    const failed = FAILED.has(run.conclusion);
    if (!failed && run.conclusion !== 'success') continue;
    const name = text(run.name, 120) || `Workflow ${workflowId}`;
    events.push({
      source: 'github', type: 'ci_failed', key: `workflow:${workflowId}:${branch}`.slice(0, 200),
      state: failed ? 'active' : 'recovered',
      title: failed ? `${name} failed on ${branch} (${run.conclusion})` : `${name} passes on ${branch}`,
      url: text(run.html_url, 1024) || undefined, occurred_at: text(run.created_at, 40) || undefined,
      details: { branch, workflow: name, run_number: run.run_number, conclusion: run.conclusion, head_sha: text(run.head_sha, 7) },
    });
  }
  return events;
}

/** Open, non-draft pull requests with their whole days since the last update; rules decide what counts as stale. */
export function mapPullRequests(pulls: any[], now: Date = new Date()): SourceEvent[] {
  return pulls
    .filter((pull) => Number.isInteger(pull?.number) && !pull.draft)
    .map((pull) => {
      const age = Math.max(0, Math.floor((now.getTime() - new Date(pull.updated_at).getTime()) / DAY_MS));
      return {
        source: 'github' as const, type: 'stale_pull_request' as const, key: `pr:${pull.number}`, state: 'active' as const,
        title: `PR #${pull.number} “${text(pull.title, 160)}” has had no update for ${age} day${age === 1 ? '' : 's'}`,
        url: text(pull.html_url, 1024) || undefined, occurred_at: text(pull.updated_at, 40) || undefined,
        details: { age_days: age, author: text(pull.user?.login, 64) || null },
      };
    });
}

/** Open Dependabot alerts with the advisory's severity (GitHub's "moderate" is medium). */
export function mapDependabotAlerts(alerts: any[]): SourceEvent[] {
  return alerts
    .filter((alert) => Number.isInteger(alert?.number) && alert.state === 'open')
    .map((alert) => {
      const pkg = alert.dependency?.package ?? {};
      const advisory = alert.security_advisory ?? {};
      const name = text(pkg.name, 120) || 'dependency';
      return {
        source: 'github' as const, type: 'dependabot_alert' as const, key: `dependabot:${alert.number}`, state: 'active' as const,
        title: `${name} (${text(pkg.ecosystem, 32) || 'unknown'}): ${text(advisory.summary, 160) || 'security advisory'}`,
        url: text(alert.html_url, 1024) || undefined, severity: SEVERITY[advisory.severity] ?? 'medium',
        occurred_at: text(alert.created_at, 40) || undefined,
        details: { package: name, ecosystem: text(pkg.ecosystem, 32) || null, manifest: text(alert.dependency?.manifest_path, 255) || null,
          ghsa: text(advisory.ghsa_id, 64) || null },
      };
    });
}

// ---- polling (spec 11, F1-F2) ------------------------------------------------------------------------------------------

export type GitSource = { project_id: string; repository: string; branch: string; credential_id: string };
export type PollReport = { project_id: string; status: 'posted' | 'not_github' | 'no_token' | 'failed'; skipped: string[] };
export type GitHubCheckinPollerOptions = {
  apiUrl: string;
  internalSecret: string;
  /** The project's Git token from the desktop helper, or null when it cannot be read. */
  gitToken: (projectId: string, credentialId: string) => Promise<string | null>;
  /** How often to poll every GitHub source; 0 disables the timer. Default 10 minutes. */
  intervalMs?: number;
  /** Whether the Check-ins module runs; a round is skipped while it does not. */
  running?: () => Promise<boolean>;
  fetchImpl?: typeof fetch;
  /** Where skipped signals and unpolled sources are reported (spec F1). Default `console.warn`. */
  log?: (message: string) => void;
};

const GITHUB_API = 'https://api.github.com';
const PAGE = 100;
const POLL_USER = 'system:github-sync';
const OWNER_NAME = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;  // github.com sources are stored as owner/name

class SignalUnreadable extends Error {}

export function createGitHubCheckinPoller(options: GitHubCheckinPollerOptions) {
  const fetchImpl = options.fetchImpl ?? fetch;
  const log = options.log ?? ((message: string) => console.warn(message));
  const internal = (path: string, init: RequestInit = {}) => fetchImpl(`${options.apiUrl}${path}`, {
    ...init,
    headers: { 'X-Internal-Secret': options.internalSecret, 'X-User-Id': POLL_USER,
      ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
  });
  const github = async (token: string, path: string) => {
    const response = await fetchImpl(`${GITHUB_API}${path}`, { headers: {
      Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'developer-assistant-checkins' } });
    if ([401, 403, 404].includes(response.status)) throw new SignalUnreadable(String(response.status));
    if (!response.ok) throw new Error(`GitHub answered ${response.status}`);
    return response.json();
  };

  const pollSource = async (source: GitSource): Promise<PollReport> => {
    if (!OWNER_NAME.test(source.repository)) return { project_id: source.project_id, status: 'not_github', skipped: [] };
    const token = await options.gitToken(source.project_id, source.credential_id).catch(() => null);
    if (!token) return { project_id: source.project_id, status: 'no_token', skipped: [] };
    const repo = source.repository.split('/').map(encodeURIComponent).join('/');
    const events: SourceEvent[] = [];
    const complete: string[] = [];
    const skipped: string[] = [];
    const signals: Array<[SourceEvent['type'], () => Promise<void>]> = [
      ['ci_failed', async () => {
        const data = await github(token, `/repos/${repo}/actions/runs?branch=${encodeURIComponent(source.branch)}&per_page=50`);
        events.push(...mapWorkflowRuns(Array.isArray(data?.workflow_runs) ? data.workflow_runs : [], source.branch));
      }],
      ['stale_pull_request', async () => {
        const pulls = await github(token, `/repos/${repo}/pulls?state=open&per_page=${PAGE}`);
        const list = Array.isArray(pulls) ? pulls : [];
        events.push(...mapPullRequests(list));
        if (list.length < PAGE) complete.push('stale_pull_request');  // a full page may hide more: never "complete"
      }],
      ['dependabot_alert', async () => {
        const alerts = await github(token, `/repos/${repo}/dependabot/alerts?state=open&per_page=${PAGE}`);
        const list = Array.isArray(alerts) ? alerts : [];
        events.push(...mapDependabotAlerts(list));
        if (list.length < PAGE) complete.push('dependabot_alert');
      }],
    ];
    for (const [type, read] of signals) {
      try { await read(); } catch { skipped.push(type); }  // F1: an unreadable signal is skipped and logged
    }
    const posted = await internal(`/checkins/projects/${encodeURIComponent(source.project_id)}/events`, {
      method: 'POST', body: JSON.stringify({ source: 'github', events: events.slice(0, 200), complete_types: complete }) });
    return { project_id: source.project_id, status: posted.ok ? 'posted' : 'failed', skipped };
  };

  const pollOnce = async (): Promise<PollReport[]> => {
    if (options.running && !await options.running()) return [];
    const listed = await internal('/telemetry/git/sources');
    if (!listed.ok) return [];
    const { sources = [] } = await listed.json().catch(() => ({})) as { sources?: GitSource[] };
    const reports: PollReport[] = [];
    for (const source of sources) {
      // F2: a stopped helper, missing token or unreachable GitHub only skips this source until the next round.
      const report = await pollSource(source).catch(() => ({ project_id: source.project_id, status: 'failed' as const, skipped: [] }));
      if (report.skipped.length) {
        log(`GitHub check-ins: project ${report.project_id} skipped ${report.skipped.join(', ')}; the Git token cannot read them or GitHub failed.`);
      }
      if (report.status === 'no_token' || report.status === 'failed') log(`GitHub check-ins: project ${report.project_id} was not polled (${report.status}).`);
      reports.push(report);
    }
    return reports;
  };

  let running = false;
  const tick = async () => {
    if (running) return;
    running = true;
    try { await pollOnce(); } catch { /* API unavailable: try again next round */ } finally { running = false; }
  };
  const interval = options.intervalMs ?? 10 * 60_000;
  if (interval > 0) {
    setTimeout(() => void tick(), 75_000).unref?.();
    setInterval(() => void tick(), interval).unref?.();
  }
  return { pollOnce };
}

// ---- webhooks (spec 12) ------------------------------------------------------------------------------------------------

export const CHECKIN_WEBHOOK_EVENTS = new Set(['workflow_run', 'pull_request', 'dependabot_alert']);
const ALERT_GONE = new Set(['fixed', 'dismissed', 'auto_dismissed']);

/** The source events one verified GitHub delivery reports for a source tracking ``branch``; [] when it says nothing. */
export function mapWebhookEvent(event: string, payload: any, branch: string): SourceEvent[] {
  if (event === 'workflow_run' && payload?.action === 'completed') {
    return mapWorkflowRuns(payload.workflow_run ? [payload.workflow_run] : [], branch);
  }
  if (event === 'pull_request' && payload?.action === 'closed' && Number.isInteger(payload.number)) {
    const pull = payload.pull_request ?? {};
    return [{ source: 'github', type: 'stale_pull_request', key: `pr:${payload.number}`, state: 'recovered',
      title: `PR #${payload.number} “${text(pull.title, 160)}” was ${pull.merged ? 'merged' : 'closed'}`,
      url: text(pull.html_url, 1024) || undefined, details: {} }];
  }
  if (event === 'dependabot_alert' && Number.isInteger(payload?.alert?.number)) {
    if (['created', 'reopened', 'reintroduced'].includes(payload.action)) return mapDependabotAlerts([{ ...payload.alert, state: 'open' }]);
    if (ALERT_GONE.has(payload.action)) {
      return [{ source: 'github', type: 'dependabot_alert', key: `dependabot:${payload.alert.number}`, state: 'recovered',
        title: `Dependabot alert #${payload.alert.number} ${String(payload.action).replace('_', ' ')}`,
        url: text(payload.alert.html_url, 1024) || undefined, details: {} }];
    }
  }
  return [];
}
