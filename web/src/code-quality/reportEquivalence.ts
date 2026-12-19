// Producer provenance in report comparison
// (@.archcore/code-quality/language-fact-producers.spec.md, rules 15 and 39-41).
// A category's delta is non-equivalent when its producer set or tiers differ for any language.
// Where a producer ran (`ran_on`) and the worker identity are shown in a report but never compared.

export type ProducerRow = {
  language: string; category: string; producer: string; version: string; kind: string; tier: string; ran_on?: string;
};

const RUN_LOCATION_KEYS = new Set(['ran_on', 'worker_identity']);

/** A deep copy of `value` without run-location keys, for comparing coverage between reports. */
export function withoutRunLocation(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(withoutRunLocation);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value as Record<string, unknown>)
      .filter(([key]) => !RUN_LOCATION_KEYS.has(key))
      .map(([key, item]) => [key, withoutRunLocation(item)]));
  }
  return value;
}

const producerKey = (row: ProducerRow) => `${row.language}: ${row.producer} ${row.version} (${row.tier})`;

function byCategory(rows: ProducerRow[] | undefined): Map<string, Set<string>> {
  const out = new Map<string, Set<string>>();
  for (const row of rows ?? []) {
    if (!out.has(row.category)) out.set(row.category, new Set());
    out.get(row.category)!.add(producerKey(row));
  }
  return out;
}

/**
 * Categories whose producers differ between two reports, each with a short description of the difference.
 * Two reports that both predate producer provenance have no differences here.
 */
export function producerDifferences(left: ProducerRow[] | undefined, right: ProducerRow[] | undefined): Record<string, string> {
  if (!left && !right) return {};
  const before = byCategory(left);
  const after = byCategory(right);
  const out: Record<string, string> = {};
  for (const category of new Set([...before.keys(), ...after.keys()])) {
    const old = before.get(category) ?? new Set<string>();
    const now = after.get(category) ?? new Set<string>();
    if (!left || !right) {
      out[category] = `${left ? 'The newer' : 'The older'} report does not record which producers fed this category.`;
      continue;
    }
    const removed = [...old].filter((item) => !now.has(item)).sort();
    const added = [...now].filter((item) => !old.has(item)).sort();
    if (!removed.length && !added.length) continue;
    out[category] = [
      removed.length ? `Only in the older report: ${removed.join('; ')}.` : '',
      added.length ? `Only in the newer report: ${added.join('; ')}.` : '',
    ].filter(Boolean).join(' ');
  }
  return out;
}

// Live provenance in report comparison (@.archcore/code-quality/live-target-evidence.spec.md clause 43).
// Scores with live evidence describe the revision as run on one target, so a different target, level, revision verification state,
// auth mode, workload, budgets, live tool versions, audited pages or Lighthouse settings make deltas
// non-equivalent, as does live evidence in only one of the two reports. The request log, timing and
// run id describe one run and are never compared.
export type RevisionState = 'verified' | 'mismatch' | 'not_declared' | 'not_reported';
export type LiveProvenance = {
  revision?: { state?: RevisionState | null; running?: string | null; assessed?: string | null } | null;
  health_path?: string | null;
  outcome?: string; target_id?: string; target_name?: string; origin?: string; level?: number; auth_mode?: string;
  workload?: unknown; budgets?: unknown; tool_versions?: unknown; audited_pages?: unknown;
  lighthouse?: { form_factor?: string; throttling?: unknown; runs?: number } | null;
};

const LIVE_COMPARED: Array<[string, string, (live: LiveProvenance) => unknown]> = [
  ['outcome', 'live outcome', (live) => live.outcome ?? null],
  ['target', 'target', (live) => [live.target_id ?? null, live.origin ?? null]],
  ['level', 'level', (live) => live.level ?? null],
  ['revision', 'revision verification', (live) => live.revision?.state ?? null],
  ['auth_mode', 'auth mode', (live) => live.auth_mode ?? null],
  ['workload', 'benchmark workload', (live) => live.workload ?? null],
  ['budgets', 'budgets', (live) => live.budgets ?? null],
  ['tool_versions', 'live tool versions', (live) => live.tool_versions ?? null],
  ['audited_pages', 'audited pages', (live) => live.audited_pages ?? null],
  ['lighthouse', 'Lighthouse form factor or throttling',
    (live) => live.lighthouse ? [live.lighthouse.form_factor ?? null, live.lighthouse.throttling ?? null, live.lighthouse.runs ?? null] : null],
];

/** Why two reports' live evidence is non-equivalent; empty when both are static only or their live settings match. */
export function liveDifferences(left: LiveProvenance | null | undefined, right: LiveProvenance | null | undefined): string[] {
  if (!left && !right) return [];
  if (!left || !right) return ['Only one of the reports has live evidence.'];
  return LIVE_COMPARED
    .filter(([, , read]) => JSON.stringify(read(left)) !== JSON.stringify(read(right)))
    .map(([, label]) => `The ${label} differs.`);
}
