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
  baseline: { commit_sha: string; revision_id: string | null; source: 'request' | 'recorded' | 'deployment'; recorded_by?: string } | null;
  candidate?: { commit_sha: string; revision_id: string | null };
  findings: GateFinding[]; checks: GateCheck[]; acceptances: Acceptance[]; deployed_commits?: string[];
  suggestions?: BoundarySuggestion[]; drafted_rules?: DraftedRule[];
};

// As the web server and the Python service validate them.
const COMMIT_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
const ENVIRONMENT = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
export const MAX_REASON = 500;
export const MAX_DAYS = 90;

/** The session route for a gate read; throws a readable error for anything the service would refuse. */
export function gatePath(projectId: string, request: { candidate: string; environment: string; baseline?: string }): string {
  const candidate = request.candidate.trim();
  const environment = request.environment.trim();
  const baseline = (request.baseline || '').trim();
  if (!COMMIT_SHA.test(candidate)) throw new Error('Enter the full candidate commit SHA (40 or 64 lowercase hex characters).');
  if (!ENVIRONMENT.test(environment)) throw new Error('Enter an environment name such as production or staging.');
  if (baseline && !COMMIT_SHA.test(baseline)) throw new Error('Enter the full baseline commit SHA, or leave it empty.');
  const query = new URLSearchParams({ candidate, environment, ...(baseline ? { baseline } : {}) });
  return `/api/release/projects/${encodeURIComponent(projectId)}/gate?${query}`;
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
export const shouldPoll = (gate: Pick<Gate, 'outcome' | 'reason'>) => gate.outcome === 'incomplete' && gate.reason === 'check_running';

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
