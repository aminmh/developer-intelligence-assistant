// The live part of a saved report, as the view shows it (@.archcore/code-quality/live-target-evidence.spec.md
// clauses 36-42). Report fields come from code_quality/live.py `provenance` plus the stage results.
import type { LiveProvenance } from './reportEquivalence';

export type ConfirmationState = 'confirmed' | 'not_reproduced' | 'not_tested';
export type Confirmation = { state: ConfirmationState; reason?: string | null; route?: string | null; probe?: string | null };
export type LiveFinding = {
  evidence_id: string; category: string; rule: string; severity?: string; message: string; file?: string;
  live?: { method?: string; route?: string; status?: number; level?: number; route_count?: number; examples?: string[] };
};
export type RequestLogEntry = { method: string; path: string; probe: string; status: number | null; elapsed_ms?: number | null };
export type ToolRun = { status: string; reason?: string | null; version?: string | null; blocked?: { requests?: number; hosts?: number } };
export type AuditedPage = {
  route: string; path: string; source?: string; runs: number; blocked_requests?: number; blocked_hosts?: number;
  metrics: { lcp_ms?: number | null; tbt_ms?: number | null; cls?: number | null };
};
export type LiveReport = LiveProvenance & {
  reason?: string | null; seconds?: number; requests?: number; probes?: number; disposable?: boolean;
  blocked?: { requests?: number; hosts?: number }; not_sent?: Array<{ method?: string; path?: string; reason?: string }>;
  request_log?: RequestLogEntry[]; findings?: LiveFinding[]; confirmations?: Record<string, Confirmation>;
  stages?: Array<{ name: string; status: string; reason?: string }>;
  benchmark?: (ToolRun & { routes?: number; over_budget?: number }) | null;
  runtime?: { available: boolean; reason?: string | null; known_routes?: number; reached_routes?: number } | null;
  scanners?: Record<string, ToolRun & { alerts?: number; failures?: number }> | null;
  reset?: { path: string; status: number | null } | null;
  attempt_limits?: Array<{ route: string; refused?: boolean; slowed?: boolean; attempts?: number; reason?: string }> | null;
  browser?: (ToolRun & { pages?: number; not_tested?: Array<{ route: string; reason: string }> }) | null;
  audited_pages?: AuditedPage[];
};

export const OUTCOME_LABELS: Record<string, string> = {
  completed: 'Completed', partial: 'Partial', unavailable: 'Target unavailable', not_run: 'Not run',
};

// Why a check could not test something, in the words the report uses (spec clause 38).
const REASONS: Record<string, string> = {
  login_error: 'login answered a server error',
  refused_with_server_error: 'limited, but with a server error instead of 429',
  level_not_selected: 'needs a higher level', write_method_on_non_disposable_target: 'writes need a disposable target',
  not_probed: 'not probed', no_route_mapping: 'no route maps to this code', csrf_required: 'CSRF token required',
  scanner_unavailable: 'scanner not installed', scanner_failed: 'scanner failed', scan_found_no_match: 'scan found no match',
  browser_auth_unsupported: 'browser audits cannot use a Bearer token', login_failed: 'login failed',
  target_unavailable: 'target unavailable', time_limit: 'time limit reached', request_limit: 'request limit reached',
  cancelled: 'cancelled', no_benchmark_profile: 'no saved benchmark for this target', no_runner_slot: 'benchmark runner busy',
  no_api_schema: 'no API schema', runtime_unavailable: 'Runtime telemetry unavailable', no_tagged_spans: 'no tagged spans',
  no_pages: 'no pages to audit', target_unreachable: 'target unreachable', target_unhealthy: 'target not ready',
  revision_mismatch: 'target runs another commit',
};
export const reasonLabel = (reason?: string | null) => (reason ? REASONS[reason] || reason.replace(/_/g, ' ') : '');

export const confirmationLabel = (confirmation: Confirmation) =>
  confirmation.state === 'confirmed' ? 'Confirmed live'
    : confirmation.state === 'not_reproduced' ? 'Not reproduced live'
      : `Not tested live${confirmation.reason ? ` · ${reasonLabel(confirmation.reason)}` : ''}`;
// A confirmed problem is worse than a static one; a refuted one is better (tone only, scores are the API's).
export const confirmationTone = (state: ConfirmationState) => (state === 'confirmed' ? 'bad' : state === 'not_reproduced' ? 'ok' : undefined);

export const confirmationCounts = (live: LiveReport) => {
  const counts: Record<ConfirmationState, number> = { confirmed: 0, not_reproduced: 0, not_tested: 0 };
  for (const item of Object.values(live.confirmations || {})) if (item.state in counts) counts[item.state] += 1;
  return counts;
};

/** Distinct method and path pairs the target answered, with their latest status; most requested first. */
export const routesReached = (log: RequestLogEntry[] = []) => {
  const seen = new Map<string, { method: string; path: string; status: number | null; requests: number }>();
  for (const entry of log) {
    const key = `${entry.method} ${entry.path.split('?', 1)[0]}`;
    const item = seen.get(key) || { method: entry.method, path: entry.path.split('?', 1)[0], status: null, requests: 0 };
    item.requests += 1;
    item.status = entry.status ?? item.status;
    seen.set(key, item);
  }
  return [...seen.values()].sort((a, b) => b.requests - a.requests || a.path.localeCompare(b.path));
};

// Whether the live evidence came from the assessed revision's build (spec clauses 6c-6e).
const REVISION_LABELS: Record<string, string> = {
  verified: 'Runs the assessed commit', mismatch: 'Runs another commit',
  not_declared: 'Running commit not checked', not_reported: 'Running commit not reported',
};
export const revisionLabel = (state?: string | null) => (state ? REVISION_LABELS[state] || state.replace(/_/g, ' ') : '');
export const revisionTone = (state?: string | null) => (state === 'verified' ? 'ok' : state === 'mismatch' ? 'bad' : state ? 'warn' : undefined);

/** A target's "I own or may test it" statement counts only for the origin it was made for (spec clause 2). */
export const ownershipRecorded = (target: { origin: string; ownership?: { recorded_at?: string; origin?: string } | null }) =>
  Boolean(target.ownership?.recorded_at && target.ownership.origin === target.origin);
