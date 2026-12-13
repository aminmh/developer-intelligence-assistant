/**
 * Guided setup for the UI map's Live tab: the steps to send screen views from an application, written for the selected
 * project and its framework, and checks that say which step is still missing.
 * Spec: .archcore/frontend-assist/live-screens-for-front-end-projects.spec.md
 */

export interface ScreenSetup {
  available: boolean; reason: string | null; window_hours?: number;
  views: number; named: number; with_fcp: number; last_seen: string | null;
  untagged: Array<{ backend_project_id: string; views: number; last_seen: string | null }>;
}

export interface SetupBlock { id: string; title: string; code: string }
export interface SetupStep { id: 'backend' | 'snippet' | 'routes' | 'check'; title: string; text: string; blocks: SetupBlock[] }
export interface SetupCheck { id: 'arriving' | 'tagged' | 'named' | 'vitals'; state: 'done' | 'todo' | 'warn'; text: string }

type Framework = 'angular' | 'react' | 'vue' | 'svelte' | string | null | undefined;

const PROJECT_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const RELAY = '/_indexer/browser';
/** The first core version whose snippet reports FCP and TTFB. */
export const VITALS_VERSION = 'v0.1.4';

const ROUTE_CODE: Record<string, { title: string; code: string }> = {
  angular: {
    title: 'src/app/app.component.ts',
    code: `import { ActivatedRouteSnapshot, NavigationEnd, Router } from '@angular/router';
import { filter } from 'rxjs';

export class AppComponent {
  constructor(router: Router) {
    // Name each screen by its route template (orders/:id), never by its URL.
    router.events.pipe(filter((event) => event instanceof NavigationEnd)).subscribe(() => {
      const parts: string[] = [];
      for (let route: ActivatedRouteSnapshot | null = router.routerState.snapshot.root; route; route = route.firstChild) {
        if (route.routeConfig?.path) parts.push(route.routeConfig.path);
      }
      (window as any).indexrBrowser?.setRoute('/' + parts.join('/'));
    });
  }
}`,
  },
  vue: {
    title: 'src/router/index.ts',
    code: `// After createRouter(...): name each screen by its route template, never by its URL.
router.afterEach((to) => (window as any).indexrBrowser?.setRoute(to.matched.at(-1)?.path ?? '(unknown)'));`,
  },
  react: {
    title: 'where you call createBrowserRouter',
    code: `// Name each screen by its route template (/orders/:id), never by its URL.
const screen = (state: typeof router.state) =>
  ('/' + state.matches.map((match) => match.route.path).filter(Boolean).join('/')).replace(/\\/{2,}/g, '/');
(window as any).indexrBrowser?.setRoute(screen(router.state));
router.subscribe((state) => (window as any).indexrBrowser?.setRoute(screen(state)));`,
  },
  svelte: {
    title: 'src/routes/+layout.svelte',
    code: `<script>
  import { afterNavigate } from '$app/navigation';
  // Name each screen by its route ID (/orders/[id]), never by its URL.
  afterNavigate(({ to }) => window.indexrBrowser?.setRoute(to?.route.id ?? '(unknown)'));
</script>`,
  },
};

const PAGE_FILE: Record<string, string> = { angular: 'src/index.html', svelte: 'src/app.html' };

const PROXY: Record<string, SetupBlock> = {
  angular: { id: 'proxy', title: 'proxy.conf.json (ng serve --proxy-config proxy.conf.json)',
    code: `{\n  "/_indexer": { "target": "http://localhost:8000", "secure": false }\n}` },
  vite: { id: 'proxy', title: 'vite.config.ts',
    code: `export default defineConfig({\n  server: { proxy: { '/_indexer': 'http://localhost:8000' } },\n});` },
};

/** The setup steps for ``projectId``, a front end built with ``framework``. Throws for an invalid project ID, so
 * nothing but a validated ID is ever written into the code people copy. */
export function setupSteps(projectId: string, app: { framework: Framework; inertia?: boolean }): SetupStep[] {
  if (!PROJECT_ID.test(projectId)) throw new Error('Invalid project ID');
  const framework = String(app.framework || '');
  const env = [
    'INDEXER_OTEL_BROWSER=true',
    `INDEXER_OTEL_BROWSER_PROJECT_ID=${projectId}`,
    '# Every page load while you test; set 0.1 (10%) for production.',
    'INDEXER_OTEL_BROWSER_SAMPLE_RATE=1',
  ].join('\n');
  const route = ROUTE_CODE[framework];
  return [
    {
      id: 'backend',
      title: 'Turn on the relay in the back end that serves this front end',
      text: 'The browser never talks to the collector: it posts to a relay on the back end, which checks every field and '
        + 'forwards the views. The relay needs the developer-assistant-otel packages, version ' + VITALS_VERSION + ' or later for FCP '
        + 'and TTFB. It accepts views only from pages that carry the back end\'s session cookie.',
      blocks: [
        { id: 'laravel', title: 'Laravel', code: 'composer require aminmh/developer-assistant-otel-laravel' },
        { id: 'php', title: 'Symfony or any other PHP back end: public/index.php, before the framework boots',
          code: `// composer require aminmh/developer-assistant-otel-core\nif (Indexr\\Otel\\Core\\BrowserEndpoint::fromEnvironment()?->serve()) {\n    return;\n}` },
        { id: 'env', title: 'The back end\'s environment (.env)', code: env },
      ],
    },
    {
      id: 'snippet',
      title: 'Load the snippet in the front end',
      text: 'Add the script before the application\'s own scripts. When the front end runs on its own dev server, send '
        + `${RELAY} to the back end so the page and the relay share one origin.`,
      blocks: [
        { id: 'tag', title: PAGE_FILE[framework] || 'index.html', code: `<script src="${RELAY}/script" defer></script>` },
        ...(framework === 'angular' ? [PROXY.angular] : ['react', 'vue', 'svelte'].includes(framework) ? [PROXY.vite] : []),
      ],
    },
    {
      id: 'routes',
      title: 'Name each screen',
      text: app.inertia
        ? 'Nothing to add: with Inertia the snippet names each screen by its page component.'
        : 'Screens that are never named are reported as (unknown). Call setRoute with the route template on every navigation.',
      blocks: app.inertia || !route ? [] : [{ id: 'route', title: route.title, code: route.code }],
    },
    {
      id: 'check',
      title: 'Open a few pages, then check here',
      text: 'Views appear within a minute. The checks below say what has arrived and which step is still missing.',
      blocks: [],
    },
  ];
}

/** Which setup steps are done, from what the snippet has sent for ``projectId`` in the runtime window. */
export function setupChecks(status: ScreenSetup, projectId: string): SetupCheck[] {
  const checks: SetupCheck[] = [];
  const hours = status.window_hours ?? 24;
  checks.push(status.views > 0
    ? { id: 'arriving', state: 'done', text: `${status.views} screen view${status.views === 1 ? '' : 's'} in the last ${hours} hours.` }
    : { id: 'arriving', state: 'todo', text: `No screen views for ${projectId} in the last ${hours} hours. Open the back end's /_indexer/browser/script in the browser: `
      + 'JavaScript means the relay is reachable; a "404 page not found" means the gateway or dev-server proxy does not send /_indexer to the back end.' });
  for (const row of status.untagged) {
    checks.push({ id: 'tagged', state: 'warn',
      text: `${row.backend_project_id} sent ${row.views} view${row.views === 1 ? '' : 's'} without naming a front end. If they are this `
        + `front end's, set INDEXER_OTEL_BROWSER_PROJECT_ID=${projectId} and INDEXER_OTEL_BROWSER_REVISION_ID (the front end's revision) `
        + `in ${row.backend_project_id}'s environment; the snippet tags its views only when it has both.` });
  }
  if (status.views > 0) {
    const unnamed = status.views - status.named;
    checks.push(unnamed === 0
      ? { id: 'named', state: 'done', text: 'Every view names its screen.' }
      : { id: 'named', state: 'warn', text: `${unnamed} of ${status.views} views have no screen name. Call setRoute on every navigation (step 3).` });
    checks.push(status.with_fcp > 0
      ? { id: 'vitals', state: 'done', text: 'FCP and TTFB arrive.' }
      : { id: 'vitals', state: 'warn', text: `No view reports FCP or TTFB. Update the back end to developer-assistant-otel ${VITALS_VERSION} or later.` });
  }
  return checks;
}

/** The setup changes Developer Assistant builds for a front end and its back end (spec live-screens-setup-patch). */
export interface SetupChanges {
  frontend: string;
  backend: { project_id: string; how_found: 'contracts' | 'named'; kind?: string | null };
  backend_hidden?: boolean;
  projects: Array<{ role: 'frontend' | 'backend'; project_id: string; commit_sha: string | null; framework?: string | null; files: string[]; diff: string }>;
  commands: string[];
  env: { file: string; lines: string[] } | null;
  manual: string[];
  notes: string[];
}

const segment = (projectId: string) => {
  if (!PROJECT_ID.test(projectId)) throw new Error('Invalid project ID');
  return encodeURIComponent(projectId);
};

/** Where the changes are read, for ``frontend`` and the back end it names (or the one found from its contracts). */
export const changesPath = (frontend: string, backend = ''): string =>
  `/api/projects/${segment(frontend)}/screens-setup/patch${backend ? `?backend=${segment(backend)}` : ''}`;

/** The .patch download of one repository. */
export const patchPath = (frontend: string, backend: string, repo: 'frontend' | 'backend'): string =>
  `/api/projects/${segment(frontend)}/screens-setup/patch?${backend ? `backend=${segment(backend)}&` : ''}repo=${repo}&format=patch`;

/** The patch file a project's download is saved as. */
export const patchFileName = (projectId: string): string => `${projectId}-live-setup.patch`;

/** What to run after downloading: apply each patch in its repository, finish the back end, add the local .env lines. */
export function finishSteps(changes: SetupChanges): Array<{ where: string; code: string }> {
  const steps: Array<{ where: string; code: string }> = [];
  for (const project of changes.projects) {
    if (!project.diff) continue;
    const commands = [`git apply --3way ${patchFileName(project.project_id)}`, ...(project.role === 'backend' ? changes.commands : [])];
    steps.push({ where: `${project.project_id}${project.commit_sha ? ` at ${project.commit_sha.slice(0, 7)}` : ''}`, code: commands.join('\n') });
  }
  if (changes.env?.lines.length) {
    steps.push({ where: `${changes.backend.project_id}: ${changes.env.file}`, code: changes.env.lines.join('\n') });
  }
  return steps;
}

/** The back ends to choose from: the candidates the contracts name, else every other project the user can open. */
export const backendOptions = (candidates: string[], projects: string[], frontend: string): string[] =>
  [...new Set(candidates.length ? candidates : projects.filter((id) => id !== frontend))].sort();

/** The local desktop helper (started by `just up`) and the first API version that applies Live setup patches. */
export const LOCAL_HELPER = 'http://127.0.0.1:47831';
export const LIVE_SETUP_HELPER_VERSION = 44;

export const helperSupportsLiveSetup = (health: { ok?: boolean; api_version?: number } | null | undefined): boolean =>
  Boolean(health?.ok) && Number(health?.api_version) >= LIVE_SETUP_HELPER_VERSION;

/** How the page talks to the helper: a fresh short-lived token per request, and a JSON POST. */
export interface HelperCalls {
  token: () => Promise<string>;
  post: (path: string, body: unknown, token: string) => Promise<{ ok: boolean; status: number; body: any }>;
}

const helperToken = async (calls: HelperCalls) => {
  try { return await calls.token(); } catch (cause: any) {
    throw new Error(`${cause?.message || 'The desktop helper is not authorized.'} Download the patch instead.`);
  }
};

/** The helper asks the developer to choose the checkout folder and checks the patch applies there; nothing changes. */
export async function previewLocally(calls: HelperCalls, projectId: string, diff: string) {
  const reply = await calls.post('/live-setup/plan', { project_id: projectId, diff }, await helperToken(calls));
  if (!reply.ok) throw new Error(reply.body?.detail || 'The desktop helper could not preview the changes.');
  return { planId: String(reply.body.plan_id), folder: String(reply.body.folder), files: (reply.body.files || []) as string[], git: Boolean(reply.body.git) };
}

/** The helper applies the previewed patch after its own desktop approval; returns what changed, in words. */
export async function applyLocally(calls: HelperCalls, planId: string): Promise<string> {
  const reply = await calls.post('/live-setup/apply', { plan_id: planId }, await helperToken(calls));
  if (!reply.ok) throw new Error(reply.body?.detail || 'The desktop helper could not apply the changes.');
  const files = (reply.body.files || []) as string[];
  return `Changed ${files.length} file${files.length === 1 ? '' : 's'} in ${reply.body.folder}. Nothing is committed: review them with git diff.`;
}


/** The first helper that receives views from the Live screens extension (POST /live-views, POST /live-views/site). */
export const LIVE_VIEWS_HELPER_VERSION = 46;

export const helperSupportsLiveViews = (health: { ok?: boolean; api_version?: number } | null | undefined): boolean =>
  Boolean(health?.ok) && Number(health?.api_version) >= LIVE_VIEWS_HELPER_VERSION;

/** The host the extension tracks, from what the developer typed: an address or a bare host, without port or path. */
export function siteHost(value: string): string {
  const text = value.trim();
  let host = '';
  try { host = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `http://${text}`).hostname.toLowerCase(); } catch { host = ''; }
  if (!/^[a-z0-9][a-z0-9.-]{0,252}$/.test(host)) throw new Error('Enter the address of the app, for example https://shop.example.localhost:4200.');
  return host;
}

/** The part of the UI map that registering a site needs. */
export interface MapForSite { revision_id?: string; routes?: Array<{ path?: string }> }

/** Tell the helper which project and route templates a host belongs to; the extension then reports that host's views. */
export async function registerSite(calls: HelperCalls, projectId: string, address: string, map: MapForSite) {
  const host = siteHost(address);
  if (!map.revision_id) throw new Error('This project has no indexed revision yet. Index it first.');
  const templates = [...new Set((map.routes || []).map((route) => route.path).filter((path): path is string => typeof path === 'string' && path.startsWith('/')))];
  const reply = await calls.post('/live-views/site', { host, project_id: projectId, revision_id: map.revision_id, templates }, await helperToken(calls));
  if (!reply.ok) throw new Error(reply.body?.detail || 'The desktop helper could not register the site.');
  return { host, routes: Number(reply.body?.routes ?? templates.length) };
}

export interface TrackedSite { host: string; project_id: string; revision_id: string; routes: number }

/** The sites registered with the helper, so the list survives a page reload. */
export async function trackedSites(calls: HelperCalls): Promise<TrackedSite[]> {
  const reply = await calls.post('/live-views/sites', {}, await helperToken(calls));
  if (!reply.ok) throw new Error(reply.body?.detail || 'The desktop helper could not list the tracked sites.');
  return Array.isArray(reply.body?.sites) ? reply.body.sites : [];
}

export async function stopTracking(calls: HelperCalls, host: string): Promise<void> {
  const reply = await calls.post('/live-views/site/remove', { host }, await helperToken(calls));
  if (!reply.ok) throw new Error(reply.body?.detail || 'The desktop helper could not stop tracking the site.');
}
