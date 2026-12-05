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
