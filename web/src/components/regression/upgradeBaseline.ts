/**
 * View helpers for "Before an upgrade" (@.archcore/regression/upgrade-baseline.spec.md): package input,
 * signal notes, route filtering and the selection the developer saves. No requests here.
 */

export type Reason = { reason: 'reaches_package' | 'untested' | 'traffic' | string; detail: string };
export type RankedRoute = {
  method: string; path: string; handler?: string | null; file?: string | null; line?: number | null;
  score: number; reasons: Reason[]; requests: number; p95_ms: number | null; failures?: number;
  coverage: string[]; packages: string[]; selected: boolean;
};
export type Signals = { traffic?: string; coverage?: string; package_usage?: string };
export type BaselineSummary = {
  baseline_id: string; revision_id: string; packages: string[]; signals: Signals; created_at: string; updated_at: string;
  total: number; selected: number; probes: number; recorded_at: string | null;
};
export type RouteFilter = { q: string; show: 'all' | 'selected' | 'unselected'; reason: '' | Reason['reason'] };

/** At most 200 probes per baseline, so at most 200 routes (failure clause 4). */
export const MAX_SELECTED = 200;
export const MAX_PACKAGES = 20;
const PACKAGE = /^[a-z0-9]([_.-]?[a-z0-9]+)*\/[a-z0-9](([_.]|-{1,2})?[a-z0-9]+)*$/;

export const routeKey = (route: { method: string; path: string }) => `${route.method.toUpperCase()} ${route.path}`;

/** Package names typed as text, one per line or separated by commas or spaces. */
export function parsePackages(text: string): { packages: string[]; invalid: string[] } {
  const words = text.split(/[\s,]+/).map((word) => word.trim().toLowerCase()).filter(Boolean);
  const unique = [...new Set(words)];
  return { packages: unique.filter((word) => PACKAGE.test(word)).sort(), invalid: unique.filter((word) => !PACKAGE.test(word)) };
}

export const REASON_LABEL: Record<string, string> = {
  reaches_package: 'Uses a chosen package',
  untested: 'No test or traffic',
  traffic: 'Busy',
};

const SIGNAL_LABEL: Record<keyof Signals, string> = {
  traffic: 'Runtime traffic', coverage: 'Test coverage', package_usage: 'Package usage',
};

/** One line per signal that did not count, with its reason (clauses 5 and F2). */
export function signalNotes(signals: Signals): string[] {
  return (Object.keys(SIGNAL_LABEL) as (keyof Signals)[])
    .filter((key) => signals[key] && signals[key] !== 'available' && signals[key] !== 'no packages chosen')
    .map((key) => {
      const value = signals[key] as string;
      return value.startsWith('partial: ') ? `${SIGNAL_LABEL[key]} is incomplete: ${value.slice(9)}.`
        : `${SIGNAL_LABEL[key]} was not used: ${value}.`;
    });
}

export function filterRoutes(routes: RankedRoute[], chosen: Set<string>, filter: RouteFilter): RankedRoute[] {
  const q = filter.q.trim().toLowerCase();
  return routes.filter((route) => {
    const picked = chosen.has(routeKey(route));
    if (filter.show === 'selected' && !picked) return false;
    if (filter.show === 'unselected' && picked) return false;
    if (filter.reason && !route.reasons.some((r) => r.reason === filter.reason)) return false;
    return !q || routeKey(route).toLowerCase().includes(q) || (route.handler || '').toLowerCase().includes(q);
  });
}

export const chosenFrom = (routes: RankedRoute[]) => new Set(routes.filter((r) => r.selected).map(routeKey));

/** The body of PUT .../selection, in ranking order. */
export function selectionPayload(routes: RankedRoute[], chosen: Set<string>): { method: string; path: string }[] {
  return routes.filter((route) => chosen.has(routeKey(route))).map(({ method, path }) => ({ method, path }));
}

/** Whether the local selection differs from the saved one. */
export function selectionChanged(routes: RankedRoute[], chosen: Set<string>): boolean {
  return routes.some((route) => route.selected !== chosen.has(routeKey(route)));
}

/** Select the top ``count`` routes in ranking order, as the preselection does. */
export function topRoutes(routes: RankedRoute[], count: number): Set<string> {
  return new Set(routes.slice(0, Math.min(count, MAX_SELECTED)).map(routeKey));
}

export function baselineFor(list: BaselineSummary[], revisionId: string): BaselineSummary | null {
  return list.find((item) => item.revision_id === revisionId) || null;
}
