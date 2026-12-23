/** Shapes and lookups for the UI map of a front-end project. */

export interface UiRoute {
  path: string; component: string | null; component_id: string | null; file: string | null;
  source_file: string; line: number; kind: 'config' | 'file'; lazy: boolean; redirect: string | null;
  redirect_to?: string | null; redirect_component_id?: string | null; redirect_shadowed?: boolean;
  /** Resolvers, guards, and data functions of the route (`resolve`, `canActivate`, `loader`, `beforeEnter`...). */
  hooks?: string[];
  /** Requests those hooks make for the route's screen; the unresolved ones could not be traced to the function called. */
  http_calls?: number[]; http_calls_unresolved?: number[];
  /** Ids of the layout components above the route. */
  layouts?: string[];
}
export interface UiComponent {
  id: string; name: string; kind: string; file: string; line: number; selector?: string | null;
  uses: string[]; stores: string[]; http_calls: number[]; via_imports: number[];
  /** Requests in via_imports reached only by importing a module the map could not trace to the function called. */
  via_imports_unresolved?: number[];
  /** Response fields the component reads (UI map version 13): request id, field path, where, and how it was found. */
  field_reads?: Array<{ call: number; path: string; file: string; line: number; source: 'code' | 'template' | 'type' }>;
  /** Requests whose result the component passes on where the map cannot follow it: it may read any field. */
  field_reads_incomplete?: number[];
  /** Interface (UI map version 14): inputs with whether they are required, output and slot names. */
  inputs?: Array<{ name: string; required: boolean; type: string | null }>; outputs?: string[]; slots?: string[];
  inputs_complete?: boolean;
  /** Nothing reaches it: no route, template or code reference. */
  unused?: boolean;
  /** It renders a router outlet; `layout_of` are the routes it wraps. */
  layout?: boolean; layout_of?: string[];
  /** The workspace applications that contain it; absent when the project holds one application. */
  apps?: string[];
}
export interface UiStore { id: string; name: string; kind: string; file: string; line: number }
export interface UiHttpCall {
  id: number; method: string; url: string | null; raw: string; file: string; line: number; symbol: string; client: string;
  /** The type named by the request's generic argument, `get<User>`, or null. */
  response_type?: string | null;
}
export interface UiApp {
  root: string; framework: string; meta_framework: string | null; version: string | null; inertia?: boolean;
  /** An application of an Nx or Angular CLI workspace: its name, and the folder whose map it is a part of. */
  name?: string; workspace?: string;
}
export interface UiMap {
  project_id: string; revision_id: string; framework: string | null; meta_framework: string | null;
  version: string | null; app_root: string; apps: UiApp[]; files_scanned: number;
  /** The entry of `apps` this map is for; files stay relative to `app_root`. */
  app?: string;
  routes: UiRoute[]; components: UiComponent[]; stores: UiStore[]; http_calls: UiHttpCall[]; notes: string[];
}

export const frameworkLabel = (map: Pick<UiMap, 'framework' | 'meta_framework' | 'version'>): string => {
  const names: Record<string, string> = { angular: 'Angular', react: 'React', vue: 'Vue', next: 'Next.js', nuxt: 'Nuxt',
    svelte: 'Svelte', sveltekit: 'SvelteKit' };
  const name = names[map.meta_framework || map.framework || ''] || 'Unknown';
  return map.version ? `${name} ${map.version.replace(/^[\^~]/, '')}` : name;
};

export const storeKindLabel = (kind: string): string => ({
  pinia: 'Pinia store', redux: 'Redux', store: 'Store', context: 'React context', ngrx: 'NgRx',
  zustand: 'Zustand store', service: 'Service',
} as Record<string, string>)[kind] || kind;

/** How the application picker names one entry. */
export const appLabel = (map: Pick<UiMap, 'apps'>, app: UiApp): string => {
  if (app.name) return app.name;
  if (map.apps.some((item) => item.workspace === app.root)) return `All applications${app.root ? ` in ${app.root}` : ''}`;
  return `${app.root || '(project root)'} · ${app.framework}`;
};

/** Names of the workspace applications that contain a component; empty when the project holds one application. */
export const appsOf = (map: Pick<UiMap, 'apps' | 'app_root'>, component: Pick<UiComponent, 'apps'>): string[] =>
  (component.apps || []).map((root) => map.apps.find((app) => app.name && app.root === (map.app_root ? `${map.app_root}/${root}` : root))?.name || root);

/** Components that render the given component, for "used by". */
export const usedBy = (map: UiMap, componentId: string): UiComponent[] =>
  map.components.filter((component) => component.uses.includes(componentId));

/** Routes that render the given component. */
export const routesOf = (map: UiMap, componentId: string): UiRoute[] =>
  map.routes.filter((route) => route.component_id === componentId);

/** A component's requests: made in its own file, then through the modules it imports. */
export const requestsOf = (map: UiMap, component: UiComponent): Array<UiHttpCall & { direct: boolean }> => {
  const seen = new Set<number>();
  const rows: Array<UiHttpCall & { direct: boolean }> = [];
  for (const [ids, direct] of [[component.http_calls, true], [component.via_imports, false]] as const) {
    for (const id of ids) {
      const call = map.http_calls[id];
      if (call && !seen.has(id)) { seen.add(id); rows.push({ ...call, direct }); }
    }
  }
  return rows;
};

export const matches = (needle: string, ...fields: Array<string | null | undefined>): boolean => {
  const query = needle.trim().toLowerCase();
  return !query || fields.some((field) => (field || '').toLowerCase().includes(query));
};

export type CheckArea = 'accessibility' | 'security' | 'reliability' | 'performance' | 'maintainability';
export interface CheckFinding { file: string; line: number; rule: string; area: CheckArea; severity: 'ERROR' | 'WARNING' | 'INFO'; message: string }
export interface FrontendChecks {
  version: string; files_checked: number; findings: CheckFinding[]; by_area: Record<CheckArea, number>;
  rule_counts: Record<string, number>; notes: string[];
}

export const CHECK_AREAS: Array<{ id: CheckArea; label: string }> = [
  { id: 'accessibility', label: 'Accessibility' }, { id: 'security', label: 'Security' },
  { id: 'reliability', label: 'Reliability' }, { id: 'performance', label: 'Performance' },
  { id: 'maintainability', label: 'Maintainability' },
];

/** Findings of one area grouped by file, files with the most findings first. */
export const findingsByFile = (checks: FrontendChecks, area: CheckArea, needle = ''): Array<{ file: string; findings: CheckFinding[] }> => {
  const groups = new Map<string, CheckFinding[]>();
  for (const finding of checks.findings) {
    if (finding.area !== area || !matches(needle, finding.file, finding.message, finding.rule)) continue;
    groups.set(finding.file, [...(groups.get(finding.file) || []), finding]);
  }
  return [...groups.entries()].map(([file, findings]) => ({ file, findings }))
    .sort((a, b) => b.findings.length - a.findings.length || a.file.localeCompare(b.file));
};

export type DeviceClass = 'mobile' | 'desktop';
export interface ScreenView {
  trace_id: string; timestamp: string; route: string; duration_ms: number | null; lcp_ms: number | null; inp_ms: number | null;
  cls: number | null; errors: number; slow_interactions: number; requests: number; failed_requests: number; request_ms: number;
  /** How the requests were joined to the view: by trace ID (exact) or by the time the screen was open (approximate). */
  requests_match?: 'trace' | 'time' | null;
  /** First Contentful Paint and Time to First Byte; absent before the snippet reported them. */
  fcp_ms?: number | null; ttfb_ms?: number | null; device?: DeviceClass | null; connection?: string | null;
  poor?: boolean; compared_revision_id?: string | null;
}
export interface ScreenSummary {
  route: string; views: number; lcp_p75_ms: number | null; inp_p75_ms: number | null; cls_p75: number | null;
  fcp_p75_ms?: number | null; ttfb_p75_ms?: number | null;
  /** When the screen was last viewed; the list puts the most poor views first, then the newest. */
  last_view?: string | null;
  errors: number; slow_interactions: number; requests_per_view: number;
  poor_views?: number; poor_share?: number; devices?: { mobile: number; desktop: number; unknown: number };
}
export interface ScreenRevision { revision_id: string; views: number; latest: string; frontend: boolean }
export interface ScreenViews {
  available: boolean; reason: string | null; window_hours?: number; views: ScreenView[]; screens: ScreenSummary[]; revisions?: ScreenRevision[];
}
export interface SlowInteraction {
  timestamp: string; duration_ms: number; type?: 'pointer' | 'keyboard' | null;
  input_delay_ms?: number | null; processing_ms?: number | null; presentation_ms?: number | null;
}
export interface ScreenViewDetail {
  available: boolean; reason: string | null; view?: ScreenView;
  errors?: Array<{ timestamp: string; error_type: string }>;
  slow_interactions?: SlowInteraction[];
  measures?: Array<{ timestamp: string; name: string; duration_ms: number }>;
  attribution?: { third_party_resources: number | null; third_party_resource_ms: number | null;
    first_party_script_ms: number | null; third_party_script_ms: number | null };
  requests?: Array<{ trace_id: string; method: string; route: string; status_code: number | null; duration_ms: number | null; failed: boolean }>;
  /** Requests served by a back-end project the user cannot open: how many, and why they are not listed. */
  requests_hidden?: number; requests_hidden_reason?: string;
  requests_match?: 'trace' | 'time' | null;
}
export type Verdict = 'regressed' | 'improved' | 'unchanged' | 'too_few';
export interface ComparedValue { base: number | null; head: number | null; base_n: number; head_n: number; change_pct: number | null; verdict: Verdict }
export interface ScreenComparison {
  available: boolean; reason: string | null; base?: string; head?: string; window_hours?: number; min_compared?: number;
  screens: Array<{ route: string; base_views: number; head_views: number; metrics: { lcp_ms: ComparedValue; inp_ms: ComparedValue; cls: ComparedValue } }>;
  measures: Array<ComparedValue & { route: string; name: string }>;
  regressions?: number; improvements?: number;
}

/** Where an interaction's time went: waiting for the main thread, running handlers, waiting for the next paint. */
export const interactionPhases = (item: SlowInteraction): string => {
  const parts = ([['input delay', item.input_delay_ms], ['processing', item.processing_ms], ['paint', item.presentation_ms]] as const)
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([label, value]) => `${label} ${milliseconds(value)}`);
  return [item.type === 'keyboard' ? 'Key press' : item.type === 'pointer' ? 'Tap or click' : 'Interaction', milliseconds(item.duration_ms)]
    .join(' ') + (parts.length ? ` (${parts.join(', ')})` : '');
};

export const verdictTone = (verdict: Verdict): 'ok' | 'bad' | 'dim' | undefined =>
  ({ regressed: 'bad', improved: 'ok', too_few: 'dim', unchanged: undefined } as const)[verdict];

export const verdictLabel = (value: ComparedValue): string =>
  value.verdict === 'too_few' ? 'too few views'
    : value.change_pct === null ? value.verdict
    : `${value.change_pct > 0 ? '+' : ''}${value.change_pct}%${value.verdict === 'unchanged' ? '' : ` ${value.verdict}`}`;

export const shortRevision = (revisionId: string): string => revisionId.replace(/^rev_/, '').slice(0, 8);

export const percent = (share: number | null | undefined): string =>
  share === null || share === undefined ? '–' : `${Math.round(share * 100)}%`;

/** Google's published thresholds (web.dev): good up to the first value, poor above the second. */
export const vitalTone = (metric: 'lcp' | 'inp' | 'cls' | 'fcp' | 'ttfb', value: number | null | undefined): 'ok' | 'warn' | 'bad' | 'dim' => {
  if (value === null || value === undefined) return 'dim';
  const [good, poor] = { lcp: [2500, 4000], inp: [200, 500], cls: [0.1, 0.25], fcp: [1800, 3000], ttfb: [800, 1800] }[metric];
  return value <= good ? 'ok' : value <= poor ? 'warn' : 'bad';
};

export const milliseconds = (value: number | null | undefined): string =>
  value === null || value === undefined ? '–' : value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`;

/** The component a screen name refers to: an Inertia page ("Admin/Orders") or a route path. */
export const componentForScreen = (map: UiMap | null, route: string): UiComponent | null => {
  if (!map) return null;
  const routed = map.routes.find((item) => item.path === route && item.component_id);
  if (routed) return map.components.find((component) => component.id === routed.component_id) || null;
  const suffix = `/${route.replace(/^\/+/, '')}.`;
  return map.components.find((component) => `/${component.file}`.toLowerCase().includes(`/pages${suffix}`.toLowerCase())) || null;
};

/** One screen's summary line: views, then LCP, FCP and TTFB at the 75th percentile, then errors when there are any. */
export const screenLine = (screen: ScreenSummary): string =>
  `${screen.views} view${screen.views === 1 ? '' : 's'} · LCP ${milliseconds(screen.lcp_p75_ms)} · INP ${milliseconds(screen.inp_p75_ms)}`
  + ` · FCP ${milliseconds(screen.fcp_p75_ms)}`
  + ` · TTFB ${milliseconds(screen.ttfb_p75_ms)}${screen.errors ? ` · ${screen.errors} error${screen.errors === 1 ? '' : 's'}` : ''}`;

export type LiveColumn = 'time' | 'screen' | 'lcp' | 'inp' | 'cls' | 'fcp' | 'ttfb' | 'requests' | 'errors';

/** What each column of the screen-view table means, for its tooltip. Thresholds are Google's published Web Vitals ones. */
export const COLUMN_HELP: Record<LiveColumn, string> = {
  time: 'When the screen was opened in the browser (your local time).',
  screen: 'The screen, named by its route template from the UI map, for example /orders/:id.',
  lcp: 'Largest Contentful Paint: how long until the biggest visible element (hero image, heading, block of text) is drawn. Good ≤ 2.5 s, poor > 4 s.',
  inp: 'Interaction to Next Paint: how long the page takes to respond after a click, tap or key press, worst case. Good ≤ 200 ms, poor > 500 ms. Empty when nobody interacted with the page, or when the browser does not report it (Safari, and Firefox before version 144).',
  cls: 'Cumulative Layout Shift: how much visible content jumped around while loading. It has no unit. Good ≤ 0.1, poor > 0.25.',
  fcp: 'First Contentful Paint: how long until the first text or image appears. Good ≤ 1.8 s, poor > 3 s. Only measured on a full page load, not on in-app navigation (empty is not zero).',
  ttfb: 'Time To First Byte: how long the server took to start answering the page request. Good ≤ 0.8 s, poor > 1.8 s. Only measured on a full page load.',
  requests: 'Back-end requests this view sent that were recorded, with how many failed, and their combined server time. A dash means no recorded request is linked to this view. A leading ≈ means the requests were matched by time: they reached the back end while this screen was open, so another tab or user could be included.',
  errors: 'Uncaught JavaScript errors raised while this screen was open.',
};

export const ALL_SCREENS = '*';

export const TIME_MATCH_NOTE = 'Matched by time: these requests reached the back end while this screen was open. The browser could not tag them with the view, for example because the API is on another origin that does not allow the traceparent header. Requests from another tab or user at the same moment can be included.';
