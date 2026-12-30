/**
 * Types, labels and pure helpers of the Regression check view
 * (@.archcore/regression/regression-report-triage.spec.md clauses 13-16). No Vue here, so a node test covers it.
 */
import type { ProjectRevision } from '../../code-quality/projectRevisions';

export type Verdict = 'unchanged' | 'changed_expected' | 'suspected_regression' | 'not_covered';
export type Role = 'production' | 'test' | 'migration' | 'generated';
export type Section = 'routes' | 'symbols' | 'packages' | 'rules' | 'other_requests' | 'dependencies';
export type Tab = 'tests' | 'routes' | 'symbols' | 'packages' | 'rules' | 'replay';

export type AttentionItem = { kind: string; title: string; detail: string; section: string; query: string;
  path: string | null; line: number | null };
export type Summary = {
  counts: Record<Verdict, number>; roles: Record<Role, number>; roles_known: boolean;
  attention: AttentionItem[]; attention_total: number;
  review: { reviewed: number; eligible: number; skipped: number; reason: string | null };
  impact: { coverage: string; reasons: string[] };
  sections: { routes: number; symbols: number; support: number; packages: number; rules: number; other_requests: number;
    dependencies?: number };
  uncovered: { routes: number; symbols: number };
  size_warning: string | null; notes: string[];
};
export type Difference = { where: string; path: string; base: unknown; candidate: unknown };
export type Reason = { aspect: string; text: string; side: string; path: string; line: number | null };
export type Evidence = { kind: string; label?: string; reason?: string; reasons?: Reason[]; model_verdict?: string };
export type SymbolRow = { fqn: string; path: string; line: number | null; change: string; verdict: Verdict | null;
  role?: Role; role_source?: string; coverage?: string[]; evidence: Evidence[] };
export type RouteRow = { method: string; path: string; handler_path: string; handler_line: number | null; verdict: Verdict;
  coverage?: string[]; depends_on?: string[];
  replay?: { probes: number; differing: number; differences: { path: string; differences: Difference[] }[] };
  spans?: { flags: string[]; p95_change_pct: number | null } };
export type RowsPage<T> = { section: Section; total: number; offset: number; limit: number; rows: T[];
  counts: Record<string, number>; roles?: Record<string, number> };

export const VERDICT_ORDER: Verdict[] = ['suspected_regression', 'not_covered', 'changed_expected', 'unchanged'];
export const VERDICT_LABEL: Record<Verdict, string> = {
  suspected_regression: 'Suspected regression', not_covered: 'Not verified', changed_expected: 'Changed (expected)', unchanged: 'Unchanged',
};
export const VERDICT_CLASS: Record<Verdict, string> = {
  suspected_regression: 'bg-rose-500/15 text-rose-200', not_covered: 'bg-slate-500/20 text-slate-300',
  changed_expected: 'bg-sky-500/15 text-sky-200', unchanged: 'bg-emerald-500/15 text-emerald-200',
};
export const ROLE_LABEL: Record<Role, string> = { production: 'Production', test: 'Tests', migration: 'Migrations', generated: 'Generated' };
export const ATTENTION_LABEL: Record<string, string> = {
  replay_difference: 'Replay differs', breaking_contract: 'Breaking API change', rule_error: 'New ERROR finding',
  boundary_violation: 'Boundary rule broken',
  removed_while_called: 'Removed but still called', suspected_regression: 'Model suspects a change', package_upgrade: 'Major upgrade',
};

/** A revision id short enough for a label. */
export const shortRevision = (value: string): string => value.replace(/^rev_/, '').slice(0, 8);

/** Clause 16: the newest ready, committed revision older than the candidate; else the newest other one. */
export function preselectBase(revisions: ProjectRevision[], candidateId: string): string {
  const time = (revision: ProjectRevision) => (revision.updated_at ? Date.parse(revision.updated_at) : 0);
  const candidate = revisions.find((r) => r.revision_id === candidateId);
  const bases = revisions.filter((r) => r.revision_id && r.revision_id !== candidateId && r.state === 'ready' && r.commit_sha)
    .sort((a, b) => time(b) - time(a));
  const older = candidate?.updated_at ? bases.find((r) => time(r) < time(candidate)) : undefined;
  return (older ?? bases[0])?.revision_id ?? '';
}

/** Clause 15: rows of one page grouped by file, each group with its worst verdict; page order is kept. */
export function groupByFile<T extends { path: string; verdict: Verdict | null }>(rows: T[]): { path: string; rows: T[]; worst: Verdict | null }[] {
  const groups = new Map<string, T[]>();
  for (const row of rows) groups.set(row.path || '(unknown file)', [...(groups.get(row.path || '(unknown file)') ?? []), row]);
  return [...groups].map(([path, members]) => {
    const ranked = members.map((m) => (m.verdict ? VERDICT_ORDER.indexOf(m.verdict) : VERDICT_ORDER.length));
    const best = Math.min(...ranked);
    return { path, rows: members, worst: best < VERDICT_ORDER.length ? VERDICT_ORDER[best] : null };
  });
}

/** Where an attention item opens: its tab and the search text that finds its row. */
export function attentionTarget(item: AttentionItem): { tab: Tab; query: string } {
  const tab: Tab = item.section === 'dependencies' ? 'packages'
    : item.section === 'routes' || item.section === 'symbols' || item.section === 'packages' || item.section === 'rules'
      ? item.section : 'replay';
  return { tab, query: item.section === 'contract' ? '' : item.query };
}

/** One sentence on how much of the change the model reviewed (clause 10). */
export function reviewSentence(review: Summary['review']): string {
  if (!review.eligible) return 'No modified production code needed a model review.';
  const n = (value: number) => value.toLocaleString('en-US');
  const base = `The model reviewed ${n(review.reviewed)} of ${n(review.eligible)} modified production symbols`;
  if (review.reviewed >= review.eligible) return `${base}.`;
  const why = review.reason === 'budget' ? 'its budget ran out' : review.reason === 'model_unavailable' ? 'the model was unavailable'
    : review.reason === 'source_unavailable' ? 'source code could not be read' : 'the rest were not reviewed';
  return `${base}; ${why}, so the rest are not verified.`;
}

export const at = (path: string | null | undefined, line: number | null | undefined) => (path ? `${path}${line ? `:${line}` : ''}` : '');
export const show = (value: unknown) => (typeof value === 'string' ? value : JSON.stringify(value));
export const verdictOf = (value: string | null | undefined): Verdict | null =>
  (VERDICT_ORDER as string[]).includes(value || '') ? (value as Verdict) : null;

export function rowsQuery(params: Record<string, string | number | undefined | null>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
  return query.toString();
}

/** Installed framework version against its plugin's verified range (spec framework-version-support, rule 11). */
export type FrameworkVersion = { framework: string; package: string; installed: string | null;
  source: 'lockfile' | 'constraint' | 'unknown'; supported: string | null; verified: boolean };
