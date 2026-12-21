// Pure helpers for the Handoff view (.archcore/project-handoff/project-handoff-and-re-entry.spec.md).

export type Coverage = { status: 'complete' | 'partial' | 'unavailable'; reasons: string[] };
export type Source = { kind: string; id: string | null };
export type NoteSections = Partial<Record<(typeof SECTIONS)[number]['key'], string>>;
export type Note = {
  note_id: string; author_sub: string; successor_sub: string | null; status: 'draft' | 'published' | 'withdrawn';
  sections: NoteSections; refs: { kind: string; id: string; title?: string }[]; published_at: string | null;
  pending?: boolean | number; drafted_by?: string; reviewed_by_author?: boolean | number; fallback_reason?: string;
};
export type OpenItem = { kind: 'check_in' | 'roadmap_card' | 'plan_task'; id: string; title: string; owner_sub: string | null };

export const SECTIONS = [
  { key: 'in_progress', label: 'In progress' },
  { key: 'decisions', label: 'Decisions' },
  { key: 'dead_ends', label: 'Dead ends' },
  { key: 'next_steps', label: 'Next steps' },
  { key: 'open_questions', label: 'Open questions' },
  { key: 'other', label: 'Other' },
] as const;

export const KIND_LABELS: Record<string, string> = {
  check_in: 'Check-in', roadmap_card: 'Roadmap card', plan_task: 'Plan task', commit: 'Commit', symbol: 'Symbol',
  contract_event: 'Contract change', rule_doc: 'Business rule', rule_link: 'Rule link', release_baseline: 'Release baseline',
  handoff_note: 'Handoff note', analysis: 'Analysis', runtime_route: 'Route', contract_source: 'Contract',
  project_link: 'Linked project', owner_map: 'Owner map', codeowners: 'CODEOWNERS',
  commit_history: 'Commit history',
};

const REASONS: Record<string, string> = {
  no_baseline: 'there is no earlier revision to compare with',
  baseline_removed: 'the revision you last saw was removed',
  baseline_moved: 'the revision you last saw was removed, so impact starts from the next newer kept revision',
  baseline_unknown: 'the commit you last saw is not known',
  no_revision: 'the project has no ready revision',
  no_history: 'the newest revision was uploaded without git history',
  beyond_history: 'the commit you last saw is older than the history DIA keeps',
  history_failed: 'the git history could not be read',
  impact_failed: 'the change-impact service failed',
  external_model_not_allowed: 'this project does not allow an external model',
  no_model_configured: 'no remote model is set up',
  model_failed: 'the model did not answer',
};

export const reasonText = (reason: string) => REASONS[reason] || reason.replace(/_/g, ' ');

/** One sentence per coverage entry: never silent about what the brief could not see (spec F3-F5). */
export function coverageSentence(label: string, coverage: Coverage | undefined): string {
  if (!coverage) return `${label}: not reported.`;
  if (coverage.status === 'complete' && !coverage.reasons.length) return `${label}: complete.`;
  const why = coverage.reasons.map(reasonText).join('; ');
  return `${label}: ${coverage.status}${why ? ` because ${why}` : ''}.`;
}

export function baselineSentence(baseline: { kind: string; source: string | null; at: string | null } | undefined): string {
  if (!baseline || baseline.kind === 'none') return 'No earlier visit: showing the project as it is now and the last 90 days of handoff notes.';
  const when = baseline.at ? ` (${baseline.at.slice(0, 10)})` : '';
  return {
    assignment_end: `Changes since you left the project${when}.`,
    last_seen: `Changes since you last opened this brief${when}.`,
    note: `Changes since the handoff note addressed to you${when}.`,
  }[baseline.source || ''] || `Changes since${when}.`;
}

/** Who may change a note (clauses 18-21): its author while drafting; an admin only when the author has left. */
export function canEdit(note: Note, me: string, admin: boolean, authorActive: boolean): boolean {
  if (note.status !== 'draft') return false;
  return note.author_sub === me || (admin && !authorActive);
}

export function noteIsEmpty(sections: NoteSections): boolean {
  return SECTIONS.every(({ key }) => !(sections[key] || '').trim());
}

/** Items grouped by kind in a fixed order, for the transfer picker. */
export function groupItems(items: OpenItem[]): { kind: OpenItem['kind']; label: string; items: OpenItem[] }[] {
  const order: OpenItem['kind'][] = ['check_in', 'roadmap_card', 'plan_task'];
  return order.map((kind) => ({ kind, label: KIND_LABELS[kind], items: items.filter((item) => item.kind === kind) }))
    .filter((group) => group.items.length);
}

export type TransferCounts = { moved: number; skipped: number; failed: number };

/** Clause 26: every outcome is reported; nothing that failed reads as moved. */
export function transferSummary(counts: TransferCounts): string {
  const parts = [`${counts.moved} moved`];
  if (counts.skipped) parts.push(`${counts.skipped} skipped because they no longer belong to the member`);
  if (counts.failed) parts.push(`${counts.failed} failed`);
  return `${parts.join(', ')}.`;
}

export const sourceLabel = (source: Source | undefined) =>
  source ? `${KIND_LABELS[source.kind] || source.kind}${source.id ? ` ${source.id.length > 14 ? source.id.slice(0, 12) + '…' : source.id}` : ''}` : '';

export type WorkLogEntry = {
  entry_id: string; author_sub: string; client_name: string | null; branch: string | null; goal: string | null;
  done: string | null; decisions: string[]; dropped: string[]; open: string[]; commits: string[]; created_at: string;
  edited_at: string | null; deleted: boolean;
  verifications?: { verification_id: string; verdict: string; tests: string }[];
};

const VERDICT_TONES: Record<string, string | undefined> = { pass: 'good', attention: 'warn', block: 'bad' };

/** Clause 14: a cited verification is shown with its current verdict and tests, never the entry's claim alone. */
export function verificationBadge(row: { verdict: string; tests: string }): { label: string; tone?: string } {
  const tests = row.tests === 'not_run' ? 'tests not run' : `tests ${row.tests}`;
  return { label: `${row.verdict} · ${tests}`, tone: VERDICT_TONES[row.verdict] };
}

export function entryByline(entry: WorkLogEntry): string {
  const parts = [entry.author_sub, entry.created_at.slice(0, 10)];
  if (entry.client_name) parts.push(`via ${entry.client_name}`);
  if (entry.branch) parts.push(entry.branch);
  if (entry.edited_at) parts.push('edited');
  return parts.join(' · ');
}
