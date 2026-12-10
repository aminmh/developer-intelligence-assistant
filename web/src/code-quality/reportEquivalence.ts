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
