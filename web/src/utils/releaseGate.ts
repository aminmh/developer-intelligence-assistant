/**
 * Release gate panel helpers (@.archcore/release/release-readiness-gate.spec.md): how a gate is requested,
 * how its outcome reads, and which findings a person can act on. The service decides; these only present.
 */

export type Outcome = 'pass' | 'conditional' | 'block' | 'incomplete';
export type Effect = 'blocks' | 'needs_acceptance' | 'advisory';
export type Acceptance = { user: string; reason: string; created_at: string; expires_at: string; finding_id: string; check_id: string };
export type Origin = 'confirmed_source' | 'inferred';
export type GateFinding = {
  finding_id: string; category: string; severity: 'blocker' | 'high' | 'medium' | 'low';
  confidence: 'confirmed' | 'probable' | 'unknown'; effect: Effect; summary: string;
  evidence: Array<Record<string, unknown>>; acceptance: Acceptance | null;
  /** Absent on gates read under policy version 2 or earlier: those findings all came from saved sources. */
  origin?: Origin;
};
/** A boundary rule the gate proposes from the base revision's dependency direction (gap handling clauses 7-8). */
export type BoundarySuggestion = {
  rule_id: string; from: string; to: string; kind: 'forbid' | 'allow_only'; severity: 'error' | 'warning'; message: string;
  basis?: { direction_kept: string; base_edges: number };
};
export type BoundaryRule = Omit<BoundarySuggestion, 'basis'> & { version?: number };
/** A Semgrep rule set the model drafted for this change; saving it makes it a project rule pack (clause 11). */
export type DraftedRule = {
  pack_id: string; title: string | null; request: string; yaml: string; tests?: Record<string, string> | null;
  explanation?: string | null; model?: string | null; symbol?: string | null;
};
export type GateCheck = { name: string; status: 'passed' | 'failed' | 'skipped' | 'unavailable'; reason: string };
export type Gate = {
  outcome: Outcome; reason: string; message?: string; check_id: string | null; policy_version?: string;
  project_id?: string; environment?: string;
  baseline: { commit_sha: string | null; revision_id: string | null; source: 'request' | 'recorded' | 'deployment' | 'branch';
    recorded_by?: string; branch?: string } | null;
  candidate?: { commit_sha: string | null; revision_id: string | null; branch?: string };
  /** Set when a named branch's remote could not be read and its newest indexed commit was used instead. */
  remote_note?: string;
  /** False when a named branch is unknown and the project has no Git source to fetch it from. */
  git_source?: boolean;
  /** While `branch_indexing`: each pending head's index stage and percent (release-gate-branch-input clause 20). */
  indexing?: Array<{ side: 'candidate' | 'baseline'; branch: string; commit_sha: string; state: string; stage: string;
    percent: number; detail: string | null }>;
  findings: GateFinding[]; checks: GateCheck[]; acceptances: Acceptance[]; deployed_commits?: string[];
  suggestions?: BoundarySuggestion[]; drafted_rules?: DraftedRule[];
};

// As the web server and the Python service validate them.
const COMMIT_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
const ENVIRONMENT = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
// A Git branch name as the Git source accepts it (@.archcore/release/release-gate-branch-input.spec.md, F3).
const BRANCH = /^(?![-.])(?!.*\.\.)(?!.*\/\/)(?!.*@\{)(?!.*\.lock(?:\/|$))(?!.*\/\.)[A-Za-z0-9._\/-]{1,255}(?<![./])$/;
export const MAX_REASON = 500;
export const MAX_DAYS = 90;

/**
 * The session route for a gate read; throws a readable error for anything the service would refuse. Each side is a
 * full commit SHA or a branch name (release-gate-branch-input clauses 1-3, 8); an empty baseline means the commit
 * deployed in the environment.
 */
export function gatePath(projectId: string, request: { candidate: string; environment: string; baseline?: string },
  fetchBranches: FetchMode = 'auto'): string {
  const candidate = request.candidate.trim();
  const environment = request.environment.trim();
  const baseline = (request.baseline || '').trim();
  if (!candidate) throw new Error('Choose a candidate branch, or enter a full commit SHA.');
  if (!COMMIT_SHA.test(candidate) && !BRANCH.test(candidate)) {
    throw new Error('The candidate is neither a full commit SHA nor a valid branch name.');
  }
  if (!ENVIRONMENT.test(environment)) throw new Error('Enter an environment name such as production or staging.');
  if (baseline && !COMMIT_SHA.test(baseline) && !BRANCH.test(baseline)) {
    throw new Error('The baseline is neither a full commit SHA nor a valid branch name; leave it empty for the deployed commit.');
  }
  const side = (name: string, value: string) => (COMMIT_SHA.test(value) ? { [name]: value } : { [`${name}_branch`]: value });
  const query = new URLSearchParams({ ...side('candidate', candidate), environment, ...(baseline ? side('baseline', baseline) : {}),
    ...(fetchBranches === 'ask' ? { fetch_branches: 'ask' } : {}) });
  return `/api/release/projects/${encodeURIComponent(projectId)}/gate?${query}`;
}

/**
 * Fetching an unindexed branch (release-gate-branch-input clauses 13-18): on the latest revision the read fetches it;
 * on an older revision the panel asks first whether to add a new revision or replace the picked one.
 */
export type FetchMode = 'auto' | 'ask';
export const fetchModeFor = (pickerRevision: string): FetchMode => (pickerRevision === 'latest' ? 'auto' : 'ask');

/** The sides named by branch, which a fetch indexes; sides named by commit are never fetched. */
export function branchesToFetch(request: { candidate: string; baseline?: string }): string[] {
  return [request.candidate, request.baseline || ''].map((value) => value.trim())
    .filter((value) => value && !COMMIT_SHA.test(value) && BRANCH.test(value));
}

/** Clause 18: the branch is unknown and there is no Git source to fetch it from. */
export const needsGitSource = (gate: Pick<Gate, 'outcome' | 'reason' | 'git_source'>) =>
  gate.outcome === 'incomplete' && gate.reason === 'branch_unknown' && gate.git_source === false;

/** Clause 17: the replacement candidate is indexed (a check may still run), so the picked revision can go. */
export function replacementReady(gate: Pick<Gate, 'outcome' | 'reason' | 'candidate'>): boolean {
  if (!gate.candidate?.revision_id) return false;
  return !(gate.outcome === 'incomplete' && ['branch_indexing', 'branch_not_indexed', 'branch_unknown'].includes(gate.reason));
}

export type BranchRow = { name: string; commit: string | null; indexed_commit: string | null; indexed: boolean; is_default: boolean };
export type BranchList = { branches: BranchRow[]; source: 'remote' | 'indexed_only'; truncated: boolean; reason: string };

/**
 * One dropdown option: the branch name as value, its commit and indexed state as label (clauses 10-11). A row
 * without a remote commit is gone from the remote only when the remote was listed; in an indexed-only list there
 * was no remote to ask, so it is simply indexed.
 */
export function branchOption(row: BranchRow, source: BranchList['source'] = 'remote'): { value: string; label: string } {
  const commit = (row.commit ?? row.indexed_commit ?? '').slice(0, 12);
  const state = row.commit === null
    ? (source === 'indexed_only' ? 'indexed' : 'indexed (not on the remote)')
    : row.indexed ? 'indexed' : 'will be indexed';
  return { value: row.name, label: [row.name, commit, ...(row.is_default ? ['default'] : []), state].filter(Boolean).join(' · ') };
}

/** Clause 12: with nothing deployed or recorded in the environment, the default branch is the baseline. */
export function fallbackBaseline(gate: Pick<Gate, 'outcome' | 'reason'>, list: BranchList | null): string | null {
  if (gate.outcome !== 'incomplete' || gate.reason !== 'baseline_unknown') return null;
  return list?.branches.find((row) => row.is_default)?.name ?? null;
}

const INCOMPLETE: Record<string, string> = {
  candidate_not_indexed: 'The candidate commit is not indexed yet. Sync or upload it, then read the gate again.',
  baseline_unknown: 'No baseline is named, recorded or reported running in this environment. Record the deployed commit below.',
  baseline_ambiguous: 'More than one commit runs in this environment. Name the baseline, or record the deployed commit below.',
  baseline_not_indexed: 'The baseline commit is not indexed. Sync or upload it, then read the gate again.',
  check_missing: 'No regression check compares these commits yet. An operator can start one by reading the gate.',
  check_running: 'A regression check is running for these commits. This page refreshes when it finishes.',
  check_busy: 'Another regression check is running for this project. Read the gate again when it finishes.',
  check_unavailable: 'A regression check could not start for these commits.',
  check_failed: 'The regression check failed. Start a new one from the Regression check tab.',
  impact_unavailable: 'Change impact could not be computed for these commits, so nothing proves the release is safe.',
  static_rules_unavailable: 'The Semgrep rule diff could not run, so a blocking finding could be missed.',
  branch_indexing: "The branch's newest commit is being fetched and is waiting for indexing. This page refreshes when it is ready.",
  branch_unknown: 'No indexed commit is recorded on this branch.',
  branch_not_indexed: "The branch's newest commit is not indexed yet. Choose whether to add it as a new revision or replace the picked one.",
};

/** Headline and tone for an outcome; `incomplete` always explains what is missing and is never shown as a pass. */
export function outcomeView(gate: Pick<Gate, 'outcome' | 'reason'>): { label: string; tone: 'good' | 'warn' | 'bad' | 'unknown'; detail: string } {
  switch (gate.outcome) {
    case 'pass':
      return { label: 'Pass', tone: 'good', detail: gate.reason === 'accepted'
        ? 'Nothing blocks, and every finding that needs acceptance is accepted.' : 'Nothing blocks and nothing needs acceptance.' };
    case 'block':
      return { label: 'Blocked', tone: 'bad', detail: 'A confirmed finding blocks this release. Fix it; it cannot be accepted.' };
    case 'conditional':
      return { label: 'Needs acceptance', tone: 'warn', detail: 'Nothing blocks, but some findings need an operator to accept them.' };
    default:
      return { label: 'Incomplete', tone: 'unknown',
        detail: INCOMPLETE[gate.reason] ?? `The gate could not decide (${gate.reason}).` };
  }
}

/** Findings by what a person can do: fix (blocks), accept (pending), nothing more (accepted), or read (advisory). */
export function groupFindings(findings: GateFinding[]) {
  return {
    blocks: findings.filter((f) => f.effect === 'blocks'),
    pending: findings.filter((f) => f.effect === 'needs_acceptance' && !f.acceptance),
    accepted: findings.filter((f) => f.effect === 'needs_acceptance' && f.acceptance),
    advisory: findings.filter((f) => f.effect === 'advisory'),
  };
}

/** Poll only while a check this gate depends on is running. */
export const shouldPoll = (gate: Pick<Gate, 'outcome' | 'reason'>) =>
  gate.outcome === 'incomplete' && (gate.reason === 'check_running' || gate.reason === 'branch_indexing');

/** The acceptance request body, refusing what the service would refuse. */
export function acceptanceBody(checkId: string, findingId: string, reason: string, days: number) {
  const text = reason.trim();
  if (!text || text.length > MAX_REASON) throw new Error(`Give a reason of 1–${MAX_REASON} characters.`);
  if (!Number.isInteger(days) || days < 1 || days > MAX_DAYS) throw new Error(`An acceptance lasts 1–${MAX_DAYS} days.`);
  return { check_id: checkId, finding_id: findingId, reason: text, days };
}

export type GateLink = { project: string; candidate: string; environment: string; finding: string };

/**
 * The gate a link opens (@.archcore/release/release-gate-automation.spec.md clauses 11-13): a commit status or
 * CI step links to `?tab=code-quality&panel=release-gate&project=…&gate_candidate=…&gate_env=…[&finding=…]`.
 * Returns null for anything the gate would refuse, so a malformed link only opens the panel.
 */
export function gateLinkFrom(search: string): GateLink | null {
  const params = new URLSearchParams(search);
  const candidate = params.get('gate_candidate') || '';
  const environment = params.get('gate_env') || 'production';
  const finding = params.get('finding') || '';
  if (!COMMIT_SHA.test(candidate) || !ENVIRONMENT.test(environment)) return null;
  return { project: params.get('project') || '', candidate, environment, finding: /^[A-Za-z0-9_.:-]{1,128}$/.test(finding) ? finding : '' };
}

/**
 * Gate links posted before the release gate had its own tab say `panel=regression`: the query string that opens the
 * same gate on the release gate tab, or null for any other URL. Statuses already on commits keep opening the gate.
 */
export function legacyGateLinkSearch(search: string): string | null {
  const params = new URLSearchParams(search);
  if (params.get('panel') !== 'regression' || !params.get('gate_candidate')) return null;
  params.set('panel', 'release-gate');
  return `?${params}`;
}

export function openLegacyGateLink(): boolean {
  const search = legacyGateLinkSearch(window.location.search);
  if (search === null) return false;
  window.history.replaceState(window.history.state, '', `${window.location.pathname}${search}${window.location.hash}`);
  return true;
}

/**
 * Release gate gap handling (@.archcore/release/release-gate-gap-handling.spec.md): findings inferred from code
 * because the project has no contract file or rule pack, and the drafts and suggestions a person may save.
 */
export const isInferred = (finding: Pick<GateFinding, 'origin'>) => finding.origin === 'inferred';

/** How an inferred finding was derived, for its badge; null for a finding from a saved contract or rule. */
export function inferredBy(finding: Pick<GateFinding, 'origin' | 'evidence'>): string | null {
  if (!isInferred(finding)) return null;
  const how = finding.evidence.find((item) => typeof item.inferred_by === 'string')?.inferred_by;
  return how === 'model' ? 'drafted by the model' : how === 'route_analysis' ? 'inferred from routes' : 'inferred';
}

/** The request that saves a drafted rule set as a project rule pack, enabled for every later check of the project. */
export function draftedRuleBody(projectId: string, rule: DraftedRule) {
  const title = (rule.title || rule.request || 'Drafted rules').trim().slice(0, 100);
  return { title, yaml: rule.yaml, tests: rule.tests ?? {}, scope: 'project' as const, project_id: projectId };
}

/**
 * The project's boundary rules with one suggestion added. The route replaces the whole list, so the current rules
 * travel with it; a rule id already present is left as it is.
 */
export function withSuggestion(current: BoundaryRule[], suggestion: BoundarySuggestion): BoundaryRule[] {
  const fields = ({ rule_id, from, to, kind, severity, message }: BoundaryRule) => ({ rule_id, from, to, kind, severity, message });
  const rules = current.map(fields);
  return rules.some((rule) => rule.rule_id === suggestion.rule_id) ? rules : [...rules, fields(suggestion)];
}

export type ProgressRow = { key: string; label: string; stage: string; percent: number; indeterminate: boolean };

/**
 * Clause 21: what the panel shows while it waits. A head being indexed has a stage and a percent; a head still being
 * fetched, and the regression check, have no percent, so their bar moves without one.
 */
export function progressRows(gate: Pick<Gate, 'outcome' | 'reason' | 'indexing'>): ProgressRow[] {
  if (gate.outcome !== 'incomplete') return [];
  if (gate.reason === 'check_running') {
    return [{ key: 'check', label: 'Regression check', stage: 'Comparing the two revisions', percent: 0, indeterminate: true }];
  }
  if (gate.reason !== 'branch_indexing') return [];
  if (!gate.indexing?.length) return [{ key: 'indexing', label: 'Branch', stage: 'Fetching and indexing', percent: 0, indeterminate: true }];
  return gate.indexing.map((row) => ({
    key: row.side, label: `${row.side === 'candidate' ? 'Candidate' : 'Baseline'} ${row.branch}`,
    stage: row.detail ? `${row.stage} · ${row.detail}` : row.stage,
    percent: Math.max(0, Math.min(100, Math.round(row.percent))), indeterminate: row.state === 'fetching' || row.percent <= 0,
  }));
}
