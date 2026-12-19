<script setup lang="ts">
/**
 * UI map of a front-end project: route -> component -> child components -> stores -> HTTP requests.
 * Plan: .archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 2)
 */
import { computed, ref, watch } from 'vue';
import { Activity, Boxes, CircleAlert, CircleCheck, Database, GitCompareArrows, Gauge, LayoutPanelLeft, LoaderCircle, Route, Search, ShieldCheck, Waypoints } from 'lucide-vue-next';
import { makeRequest } from '../ui/makeRequest';
import { useProjectScope } from '../composables/useProjectScope';
import LiveSetup from './LiveSetup.vue';
import type { ScreenSetup } from '../utils/liveSetup';
import { toastMessage } from '../composables/useToasts';
import {
  ALL_SCREENS, CHECK_AREAS, COLUMN_HELP, TIME_MATCH_NOTE, componentForScreen, findingsByFile, frameworkLabel, interactionPhases, matches, milliseconds,
  percent, requestsOf, routesOf, screenLine, shortRevision, storeKindLabel, usedBy, verdictLabel, verdictTone, vitalTone,
  type CheckArea, type FrontendChecks, type ScreenComparison, type ScreenViewDetail, type ScreenViews, type UiComponent, type UiMap,
} from '../utils/uiMap';

const scope = useProjectScope();
const map = ref<UiMap | null>(null);
const loading = ref(false);
const error = toastMessage('error');
const search = ref('');
const appRoot = ref('');
const selectedId = ref('');
type Section = 'routes' | 'components' | 'requests' | 'checks' | 'live';
const section = ref<Section>('routes');
const checks = ref<FrontendChecks | null>(null);
const checksLoading = ref(false);
const checksError = toastMessage('error');
const area = ref<CheckArea>('accessibility');
const live = ref<ScreenViews | null>(null);
const liveLoading = ref(false);
const liveSetup = ref<ScreenSetup | null>(null);
const liveRoute = ref('');
const liveDetail = ref<ScreenViewDetail | null>(null);
const compareBase = ref('');
const compareHead = ref('');
const comparison = ref<ScreenComparison | null>(null);
const comparing = ref(false);

const projectId = computed(() => scope.projectId.value.trim());
const revisionId = computed(() => scope.resolvedRevision.value?.revision_id || '');

let sequence = 0;
const load = async () => {
  const current = ++sequence;
  map.value = null; error.value = ''; selectedId.value = ''; checks.value = null; checksError.value = '';
  live.value = null; liveRoute.value = ''; liveDetail.value = null; liveSetup.value = null;
  comparison.value = null; compareBase.value = ''; compareHead.value = '';
  if (!projectId.value || !revisionId.value) return;
  loading.value = true;
  try {
    const query = new URLSearchParams({ revision_id: revisionId.value });
    if (appRoot.value) query.set('app', appRoot.value);
    const response = await makeRequest(`/api/projects/${encodeURIComponent(projectId.value)}/ui-map?${query}`);
    const data = await response.json().catch(() => ({}));
    if (current !== sequence) return;
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The UI map could not be loaded.');
    map.value = data;
    if (!map.value?.routes.length && map.value?.components.length) section.value = 'components';
  } catch (cause: any) {
    if (current === sequence) error.value = cause?.message || 'The UI map could not be loaded.';
  } finally {
    if (current === sequence) loading.value = false;
  }
};
watch([projectId, revisionId], () => { appRoot.value = ''; void load(); }, { immediate: true });
const chooseApp = (root: string) => { appRoot.value = root; void load(); };

// Checks are read when their tab is first opened: they are a separate pass over the source.
const loadChecks = async () => {
  if (checks.value || checksLoading.value || !projectId.value || !revisionId.value) return;
  const current = sequence;
  checksLoading.value = true; checksError.value = '';
  try {
    const response = await makeRequest(`/api/projects/${encodeURIComponent(projectId.value)}/frontend-checks?revision_id=${revisionId.value}`);
    const data = await response.json().catch(() => ({}));
    if (current !== sequence) return;
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The checks could not be loaded.');
    checks.value = data;
    area.value = CHECK_AREAS.find((item) => data.by_area[item.id] > 0)?.id || 'accessibility';
  } catch (cause: any) {
    if (current === sequence) checksError.value = cause?.message || 'The checks could not be loaded.';
  } finally {
    checksLoading.value = false;
  }
};
const openChecks = () => { section.value = 'checks'; void loadChecks(); };

// Live: screen views reported by the browser snippet. Read on demand; the data changes as people use the app.
const loadLive = async () => {
  if (liveLoading.value || !projectId.value) return;
  const current = sequence;
  liveLoading.value = true;
  try {
    const base = `/api/projects/${encodeURIComponent(projectId.value)}`;
    // The setup status says which step is missing; read beside the views, it never holds them up.
    const setup = makeRequest(`${base}/screens-setup`).then((reply) => reply.json()).catch(() => null);
    const response = await makeRequest(`${base}/screens`);
    const data = await response.json().catch(() => ({}));
    if (current !== sequence) return;
    void setup.then((status) => { if (current === sequence) liveSetup.value = status && typeof status.available === 'boolean' ? status : null; });
    live.value = response.ok ? data : { available: false, reason: typeof data.detail === 'string' ? data.detail : 'Screen views could not be loaded.', views: [], screens: [] };
    if (!liveRoute.value && live.value?.screens.length) liveRoute.value = ALL_SCREENS;
    // Default comparison: the previous revision against the latest one.
    const revisions = live.value?.revisions || [];
    if (!compareHead.value && revisions.length > 1) { compareHead.value = revisions[0].revision_id; compareBase.value = revisions[1].revision_id; }
  } catch {
    if (current === sequence) live.value = { available: false, reason: 'Screen views could not be loaded.', views: [], screens: [] };
  } finally {
    liveLoading.value = false;
  }
};
const openLive = () => { section.value = 'live'; liveDetail.value = null; void loadLive(); };
// Compare two revisions of the same screens: did a release make them slower, or did a fix work?
const compare = async () => {
  if (comparing.value || !compareBase.value || !compareHead.value || compareBase.value === compareHead.value) return;
  const current = sequence;
  comparing.value = true; liveDetail.value = null;
  try {
    const query = new URLSearchParams({ base: compareBase.value, head: compareHead.value });
    const response = await makeRequest(`/api/projects/${encodeURIComponent(projectId.value)}/screen-comparison?${query}`);
    const data = await response.json().catch(() => ({}));
    if (current !== sequence) return;
    comparison.value = response.ok ? data
      : { available: false, reason: typeof data.detail === 'string' ? data.detail : 'The comparison could not be loaded.', screens: [], measures: [] };
  } catch {
    if (current === sequence) comparison.value = { available: false, reason: 'The comparison could not be loaded.', screens: [], measures: [] };
  } finally {
    comparing.value = false;
  }
};
const revisionLabel = (revisionId: string) => {
  const revision = live.value?.revisions?.find((item) => item.revision_id === revisionId);
  return revision ? `${shortRevision(revisionId)} · ${revision.views} view${revision.views === 1 ? '' : 's'}${revision.frontend ? '' : ' (back end)'}` : shortRevision(revisionId);
};
const liveScreens = computed(() => (live.value?.screens || []).filter((screen) => matches(search.value, screen.route)));
const liveViews = computed(() => (live.value?.views || []).filter((view) => liveRoute.value === ALL_SCREENS || view.route === liveRoute.value));
const allScreens = computed(() => liveRoute.value === ALL_SCREENS);
const liveComponent = computed(() => componentForScreen(map.value, liveRoute.value));
const scopeProjects = computed(() => scope.projects.value.map((item) => item.project_id));
const liveInertia = computed(() => Boolean(map.value?.apps?.find((item) => item.root === map.value?.app_root)?.inertia));
const openView = async (traceId: string) => {
  liveDetail.value = null; comparison.value = null;
  try {
    const response = await makeRequest(`/api/projects/${encodeURIComponent(projectId.value)}/screens/${traceId}`);
    liveDetail.value = response.ok ? await response.json() : { available: false, reason: 'The screen view could not be loaded.' };
  } catch { liveDetail.value = { available: false, reason: 'The screen view could not be loaded.' }; }
};
const time = (value: string) => { const date = new Date(`${value.replace(' ', 'T').slice(0, 23)}Z`); return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString(); };
const checkGroups = computed(() => checks.value ? findingsByFile(checks.value, area.value, search.value) : []);

const componentsById = computed(() => new Map((map.value?.components || []).map((component) => [component.id, component])));
const storesById = computed(() => new Map((map.value?.stores || []).map((store) => [store.id, store])));
const selected = computed<UiComponent | null>(() => componentsById.value.get(selectedId.value) || null);

const routes = computed(() => (map.value?.routes || []).filter((route) => matches(search.value, route.path, route.component, route.file)));
const components = computed(() => (map.value?.components || [])
  .filter((component) => matches(search.value, component.name, component.file, component.selector))
  .sort((a, b) => a.name.localeCompare(b.name)));
const requests = computed(() => (map.value?.http_calls || []).filter((call) => matches(search.value, call.url, call.raw, call.file, call.method)));
const counts = computed(() => ({ routes: routes.value.length, components: components.value.length, requests: requests.value.length }));

const detail = computed(() => {
  if (!map.value || !selected.value) return null;
  const component = selected.value;
  return {
    component,
    routes: routesOf(map.value, component.id),
    uses: component.uses.map((id) => componentsById.value.get(id)).filter(Boolean) as UiComponent[],
    usedBy: usedBy(map.value, component.id),
    stores: component.stores.map((id) => storesById.value.get(id)).filter(Boolean),
    requests: requestsOf(map.value, component),
  };
});
const select = (id: string | null | undefined) => { if (id && componentsById.value.has(id)) selectedId.value = id; };
/** Components that own a request: defined in the same file, or reaching it through imports. */
const ownersOf = (callId: number) => (map.value?.components || [])
  .filter((component) => component.http_calls.includes(callId) || component.via_imports.includes(callId)).slice(0, 6);
</script>

<template>
  <section class="kb-page" aria-label="UI map">
    <div class="kb-wrap um-wrap">
      <div v-if="!projectId" class="kb-empty">
        <div class="kb-empty-icon"><LayoutPanelLeft aria-hidden="true" /></div>
        <h3>Choose a project</h3>
        <p>Pick an Angular, React, Vue, or Svelte project in the header to see its routes, components, stores, and requests.</p>
      </div>
      <div v-else-if="!revisionId" class="kb-empty">
        <div class="kb-empty-icon"><LayoutPanelLeft aria-hidden="true" /></div>
        <h3>No indexed revision yet</h3>
        <p>The UI map is built from an indexed revision. Upload or sync the project in the Knowledge base first.</p>
      </div>
      <p v-else-if="loading" class="kb-note" role="status"><LoaderCircle class="kb-spin" aria-hidden="true" /> Reading the project's routes and components…</p>
      <div v-else-if="map && !map.framework" class="kb-empty">
        <div class="kb-empty-icon"><LayoutPanelLeft aria-hidden="true" /></div>
        <h3>No front-end application found</h3>
        <p>This revision has no package.json that depends on Angular, React, Vue, or Svelte.</p>
      </div>

      <template v-else-if="map">
        <div class="um-top">
          <span class="kb-tag" data-tone="run">{{ frameworkLabel(map) }}</span>
          <span class="kb-stat"><b>{{ map.routes.length }}</b>routes</span>
          <span class="kb-stat"><b>{{ map.components.length }}</b>components</span>
          <span class="kb-stat"><b>{{ map.stores.length }}</b>stores</span>
          <span class="kb-stat"><b>{{ map.http_calls.length }}</b>requests</span>
          <label v-if="map.apps.length > 1" class="um-app"><span class="sr-only">Application</span>
            <select class="kb-input" :value="map.app_root" @change="chooseApp(($event.target as HTMLSelectElement).value)">
              <option v-for="app in map.apps" :key="app.root" :value="app.root">{{ app.root || '(project root)' }} · {{ app.framework }}</option>
            </select>
          </label>
          <label class="um-search"><Search aria-hidden="true" /><span class="sr-only">Filter</span>
            <input v-model="search" type="search" class="kb-input" placeholder="Filter by path, component, or file" />
          </label>
        </div>
        <p v-for="note in map.notes" :key="note" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ note }}</p>

        <div class="um-body">
          <div class="kb-panel um-list">
            <div class="kb-tabs" role="tablist" aria-label="UI map sections">
              <button type="button" role="tab" :aria-selected="section === 'routes'" @click="section = 'routes'"><Route aria-hidden="true" />Routes ({{ counts.routes }})</button>
              <button type="button" role="tab" :aria-selected="section === 'components'" @click="section = 'components'"><Boxes aria-hidden="true" />Components ({{ counts.components }})</button>
              <button type="button" role="tab" :aria-selected="section === 'requests'" @click="section = 'requests'"><Waypoints aria-hidden="true" />Requests ({{ counts.requests }})</button>
              <button type="button" role="tab" :aria-selected="section === 'checks'" @click="openChecks"><ShieldCheck aria-hidden="true" />Checks<template v-if="checks"> ({{ checks.findings.length }})</template></button>
              <button type="button" role="tab" :aria-selected="section === 'live'" @click="openLive"><Activity aria-hidden="true" />Live<template v-if="live?.available"> ({{ live.views.length }})</template></button>
            </div>

            <ul v-if="section === 'routes'" class="um-rows" role="tabpanel" aria-label="Routes">
              <li v-for="route in routes" :key="`${route.source_file}:${route.line}:${route.path}`">
                <button type="button" class="um-row" :disabled="!(route.component_id || route.redirect_component_id)" :aria-current="(route.component_id || route.redirect_component_id) && (route.component_id || route.redirect_component_id) === selectedId ? 'true' : undefined" @click="select(route.component_id || route.redirect_component_id)">
                  <span class="um-path">{{ route.path }}</span>
                  <span class="um-sub">
                    <template v-if="route.redirect_shadowed">redirect never applies; the route above it handles this path</template>
                    <template v-else-if="route.redirect !== null && !route.component">redirects to {{ route.redirect_to || route.redirect || '/' }}</template>
                    <template v-else>{{ route.component || route.file || 'component not resolved' }}</template>
                    <template v-if="route.lazy"> · lazy</template><template v-if="route.kind === 'file'"> · file-based</template>
                  </span>
                </button>
              </li>
              <li v-if="!routes.length" class="kb-note">No routes match.</li>
            </ul>

            <ul v-else-if="section === 'components'" class="um-rows" role="tabpanel" aria-label="Components">
              <li v-for="component in components" :key="component.id">
                <button type="button" class="um-row" :aria-current="component.id === selectedId ? 'true' : undefined" @click="select(component.id)">
                  <span class="um-path">{{ component.name }}</span>
                  <span class="um-sub">{{ component.file }}</span>
                </button>
              </li>
              <li v-if="!components.length" class="kb-note">No components match.</li>
            </ul>

            <div v-else-if="section === 'checks'" class="um-rows" role="tabpanel" aria-label="Checks">
              <p v-if="checksLoading" class="kb-note" role="status"><LoaderCircle class="kb-spin" aria-hidden="true" /> Checking the source…</p>
              <template v-else-if="checks">
                <button v-for="item in CHECK_AREAS" :key="item.id" type="button" class="um-row" :aria-current="area === item.id ? 'true' : undefined" @click="area = item.id">
                  <span class="um-path">{{ item.label }}</span>
                  <span class="um-sub">{{ checks.by_area[item.id] }} finding{{ checks.by_area[item.id] === 1 ? '' : 's' }}</span>
                </button>
                <p class="kb-note">{{ checks.files_checked }} files checked without running the project. These rules catch common mistakes; they do not replace a linter or a manual accessibility review.</p>
                <p v-for="note in checks.notes" :key="note" class="kb-note">{{ note }}</p>
              </template>
            </div>

            <div v-else-if="section === 'live'" class="um-rows" role="tabpanel" aria-label="Live screen views">
              <p v-if="liveLoading && !live" class="kb-note" role="status"><LoaderCircle class="kb-spin" aria-hidden="true" /> Reading screen views…</p>
              <p v-else-if="live && !live.available" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ live.reason }}</p>
              <template v-else-if="live">
                <div class="um-live-bar"><button type="button" class="kb-btn" :disabled="liveLoading" @click="loadLive"><LoaderCircle v-if="liveLoading" class="kb-spin" aria-hidden="true" />Refresh</button></div>
                <button v-if="live.screens.length > 1" type="button" class="um-row" :aria-current="allScreens ? 'true' : undefined" @click="liveRoute = ALL_SCREENS; liveDetail = null">
                  <span class="um-path">All screens</span>
                  <span class="um-sub">{{ live.views.length }} view{{ live.views.length === 1 ? '' : 's' }} · newest first</span>
                </button>
                <button v-for="screen in liveScreens" :key="screen.route" type="button" class="um-row" :aria-current="liveRoute === screen.route ? 'true' : undefined" @click="liveRoute = screen.route; liveDetail = null">
                  <span class="um-path">{{ screen.route }}</span>
                  <span class="um-sub" title="Number of views, then the 75th percentile of LCP, INP, FCP and TTFB: three in four views were at least this fast. Hover a column heading in the table for what each metric means.">{{ screenLine(screen) }}<template v-if="screen.poor_views"> · <span class="kb-tag" data-tone="bad">{{ percent(screen.poor_share) }} poor</span></template></span>
                </button>
                <template v-if="!live.views.length">
                  <p class="kb-note">No screen views in the last {{ live.window_hours }} hours.</p>
                  <LiveSetup :project-id="projectId" :framework="map?.framework" :inertia="liveInertia" :status="liveSetup" :projects="scopeProjects" @refresh="loadLive" />
                </template>
                <template v-else>
                  <LiveSetup compact :project-id="projectId" :framework="map?.framework" :inertia="liveInertia" :status="liveSetup" />
                </template>
                <form v-if="(live.revisions?.length || 0) > 1" class="um-compare" aria-label="Compare revisions" @submit.prevent="compare">
                  <label>Before <select v-model="compareBase"><option v-for="revision in live.revisions" :key="revision.revision_id" :value="revision.revision_id">{{ revisionLabel(revision.revision_id) }}</option></select></label>
                  <label>After <select v-model="compareHead"><option v-for="revision in live.revisions" :key="revision.revision_id" :value="revision.revision_id">{{ revisionLabel(revision.revision_id) }}</option></select></label>
                  <button type="submit" class="kb-btn" :disabled="comparing || !compareBase || compareBase === compareHead"><LoaderCircle v-if="comparing" class="kb-spin" aria-hidden="true" /><GitCompareArrows v-else aria-hidden="true" />Compare</button>
                </form>
              </template>
            </div>

            <ul v-else class="um-rows" role="tabpanel" aria-label="Requests">
              <li v-for="call in requests" :key="call.id" class="um-row um-static">
                <span class="um-path"><b class="um-method">{{ call.method }}</b> {{ call.url || call.raw }}<span v-if="!call.url" class="kb-tag" data-tone="warn">built at run time</span></span>
                <span class="um-sub">{{ call.file }}:{{ call.line }}<template v-if="call.symbol"> · {{ call.symbol }}</template></span>
                <span v-if="ownersOf(call.id).length" class="um-chips">
                  <button v-for="owner in ownersOf(call.id)" :key="owner.id" type="button" class="um-chip" @click="select(owner.id); section = 'components'">{{ owner.name }}</button>
                </span>
              </li>
              <li v-if="!requests.length" class="kb-note">No requests match.</li>
            </ul>
          </div>

          <div class="kb-panel um-detail" aria-live="polite">
            <template v-if="section === 'live' && comparison">
              <h2 class="kb-panel-title"><GitCompareArrows aria-hidden="true" />Before and after</h2>
              <p v-if="!comparison.available" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ comparison.reason }}</p>
              <template v-else>
                <p class="kb-note">75th percentiles of {{ shortRevision(comparison.base || '') }} (before) and {{ shortRevision(comparison.head || '') }} (after) in the last {{ comparison.window_hours }} hours. A change counts when it is over 10% and each side has at least {{ comparison.min_compared }} values. {{ comparison.regressions }} regression{{ comparison.regressions === 1 ? '' : 's' }}, {{ comparison.improvements }} improvement{{ comparison.improvements === 1 ? '' : 's' }}.</p>
                <table v-if="comparison.screens.length" class="um-table">
                  <thead><tr><th scope="col">Screen</th><th scope="col">Views</th><th scope="col">LCP</th><th scope="col">INP</th><th scope="col">CLS</th></tr></thead>
                  <tbody>
                    <tr v-for="item in comparison.screens" :key="item.route">
                      <td class="um-path">{{ item.route }}</td><td>{{ item.base_views }} → {{ item.head_views }}</td>
                      <td v-for="metric in (['lcp_ms', 'inp_ms', 'cls'] as const)" :key="metric">
                        {{ metric === 'cls' ? (item.metrics[metric].base ?? '–') : milliseconds(item.metrics[metric].base) }} → {{ metric === 'cls' ? (item.metrics[metric].head ?? '–') : milliseconds(item.metrics[metric].head) }}
                        <span class="kb-tag" :data-tone="verdictTone(item.metrics[metric].verdict)">{{ verdictLabel(item.metrics[metric]) }}</span>
                      </td>
                    </tr>
                  </tbody>
                </table>
                <p v-else class="kb-note">Neither revision has screen views in the window.</p>
                <h3 class="um-heading"><Gauge aria-hidden="true" />Your measures</h3>
                <table v-if="comparison.measures.length" class="um-table">
                  <thead><tr><th scope="col">Screen</th><th scope="col">Measure</th><th scope="col">Before → after</th><th scope="col">Change</th></tr></thead>
                  <tbody>
                    <tr v-for="item in comparison.measures" :key="`${item.route}:${item.name}`">
                      <td class="um-path">{{ item.route }}</td><td>{{ item.name }}</td>
                      <td>{{ milliseconds(item.base) }} → {{ milliseconds(item.head) }}</td>
                      <td><span class="kb-tag" :data-tone="verdictTone(item.verdict)">{{ verdictLabel(item) }}</span></td>
                    </tr>
                  </tbody>
                </table>
                <p v-else class="kb-note">No measures. Add <code>performance.measure('app:…')</code> calls around code you want to time.</p>
              </template>
              <button type="button" class="kb-btn" @click="comparison = null">Back to screen views</button>
            </template>
            <template v-else-if="section === 'live'">
              <h2 class="kb-panel-title"><Activity aria-hidden="true" />{{ allScreens ? 'All screen views' : liveRoute || 'Screen views' }}</h2>
              <p v-if="liveComponent" class="kb-project-meta">Built in <button type="button" class="um-chip" @click="select(liveComponent.id); section = 'components'">{{ liveComponent.name }}</button> {{ liveComponent.file }}</p>
              <p class="kb-note">Timings are reported by users' browsers. A view is sampled, so counts are a share of real traffic.</p>
              <table v-if="liveViews.length" class="um-table">
                <thead><tr>
                  <th scope="col" :title="COLUMN_HELP.time">Time</th>
                  <th v-if="allScreens" scope="col" :title="COLUMN_HELP.screen">Screen</th>
                  <th scope="col" :title="COLUMN_HELP.lcp">LCP</th><th scope="col" :title="COLUMN_HELP.inp">INP</th><th scope="col" :title="COLUMN_HELP.cls">CLS</th>
                  <th scope="col" :title="COLUMN_HELP.fcp">FCP</th><th scope="col" :title="COLUMN_HELP.ttfb">TTFB</th>
                  <th scope="col" :title="COLUMN_HELP.requests">Requests</th><th scope="col" :title="COLUMN_HELP.errors">Errors</th>
                </tr></thead>
                <tbody>
                  <tr v-for="view in liveViews" :key="view.trace_id" class="um-view" :aria-current="liveDetail?.view?.trace_id === view.trace_id ? 'true' : undefined" tabindex="0" role="button" @click="openView(view.trace_id)" @keydown.enter="openView(view.trace_id)">
                    <td>{{ time(view.timestamp) }}</td>
                    <td v-if="allScreens" class="um-path">{{ view.route }}</td>
                    <td><span class="kb-tag" :data-tone="vitalTone('lcp', view.lcp_ms)" :title="COLUMN_HELP.lcp">{{ milliseconds(view.lcp_ms) }}</span></td>
                    <td><span class="kb-tag" :data-tone="vitalTone('inp', view.inp_ms)" :title="COLUMN_HELP.inp">{{ milliseconds(view.inp_ms) }}</span></td>
                    <td><span class="kb-tag" :data-tone="vitalTone('cls', view.cls)" :title="COLUMN_HELP.cls">{{ view.cls ?? '–' }}</span></td>
                    <td><span class="kb-tag" :data-tone="vitalTone('fcp', view.fcp_ms)" :title="COLUMN_HELP.fcp">{{ milliseconds(view.fcp_ms) }}</span></td>
                    <td><span class="kb-tag" :data-tone="vitalTone('ttfb', view.ttfb_ms)" :title="COLUMN_HELP.ttfb">{{ milliseconds(view.ttfb_ms) }}</span></td>
                    <td :title="COLUMN_HELP.requests"><template v-if="view.requests"><span v-if="view.requests_match === 'time'" :title="TIME_MATCH_NOTE">≈ </span>{{ view.requests }}<template v-if="view.failed_requests"> ({{ view.failed_requests }} failed)</template> · {{ milliseconds(view.request_ms) }}</template><template v-else>–</template></td>
                    <td :title="COLUMN_HELP.errors">{{ view.errors }}</td>
                  </tr>
                </tbody>
              </table>
              <template v-if="liveDetail">
                <p v-if="!liveDetail.available" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ liveDetail.reason }}</p>
                <template v-else>
                  <h3 class="um-heading"><Waypoints aria-hidden="true" />{{ liveDetail.requests_match === 'time' ? 'Requests while this view was open' : liveDetail.requests_match === 'trace' ? 'Requests this view sent' : 'Back-end requests' }}</h3>
                  <p v-if="liveDetail.requests_match === 'time'" class="kb-note">{{ TIME_MATCH_NOTE }}</p>
                  <table v-if="liveDetail.requests?.length" class="um-table">
                    <thead><tr><th scope="col">Method</th><th scope="col">Route</th><th scope="col">Status</th><th scope="col">Time</th></tr></thead>
                    <tbody>
                      <tr v-for="request in liveDetail.requests" :key="request.trace_id">
                        <td class="um-method">{{ request.method }}</td><td class="um-path">{{ request.route }}</td>
                        <td><span class="kb-tag" :data-tone="request.failed ? 'bad' : 'ok'">{{ request.status_code ?? '–' }}</span></td>
                        <td>{{ milliseconds(request.duration_ms) }}</td>
                      </tr>
                    </tbody>
                  </table>
                  <p v-else-if="liveDetail.requests_hidden" class="kb-note">{{ liveDetail.requests_hidden }} request{{ liveDetail.requests_hidden === 1 ? '' : 's' }}. {{ liveDetail.requests_hidden_reason }}</p>
                  <p v-else class="kb-note">No back-end request was recorded for this view, by trace ID or by time. Usually the screen made no API call while it was open (a redirect, a cached page, or a screen that only shows data it already had). If you expect calls, check that the back end records requests for this project in Runtime, and that the view's open time covers them: very short views, such as a redirect, end before their calls arrive.</p>
                  <p v-if="liveDetail.errors?.length" class="kb-note"><b>JavaScript errors:</b> {{ liveDetail.errors.map((item) => item.error_type).join(', ') }}</p>
                  <h3 class="um-heading"><Gauge aria-hidden="true" />Where the time went</h3>
                  <ul class="um-plain">
                    <li v-if="liveDetail.view?.device || liveDetail.view?.connection">{{ liveDetail.view?.device === 'mobile' ? 'Touch device' : liveDetail.view?.device === 'desktop' ? 'Desktop' : 'Unknown device' }}<template v-if="liveDetail.view?.connection"> · {{ liveDetail.view.connection }} connection</template></li>
                    <li v-if="liveDetail.view?.ttfb_ms !== null && liveDetail.view?.ttfb_ms !== undefined">Server response {{ milliseconds(liveDetail.view.ttfb_ms) }} · first paint {{ milliseconds(liveDetail.view.fcp_ms) }}</li>
                    <li v-for="item in liveDetail.slow_interactions || []" :key="`i:${item.timestamp}`">{{ interactionPhases(item) }}</li>
                    <li v-for="item in liveDetail.measures || []" :key="`m:${item.timestamp}:${item.name}`"><b>{{ item.name }}</b> {{ milliseconds(item.duration_ms) }}</li>
                    <li v-if="liveDetail.attribution?.third_party_resources !== null && liveDetail.attribution?.third_party_resources !== undefined">{{ liveDetail.attribution.third_party_resources }} third-party resource{{ liveDetail.attribution.third_party_resources === 1 ? '' : 's' }} · {{ milliseconds(liveDetail.attribution.third_party_resource_ms) }} summed load time</li>
                    <li v-if="liveDetail.attribution?.third_party_script_ms !== null && liveDetail.attribution?.third_party_script_ms !== undefined">Script time in long frames: your scripts {{ milliseconds(liveDetail.attribution.first_party_script_ms) }}, third-party {{ milliseconds(liveDetail.attribution.third_party_script_ms) }}</li>
                    <li v-else class="kb-note">Script time per origin is reported by Chromium browsers only.</li>
                  </ul>
                  <p v-if="!liveDetail.measures?.length" class="kb-note">To time your own code on this screen, add <code>performance.measure('app:…')</code> calls.</p>
                </template>
              </template>
            </template>
            <template v-else-if="section === 'checks'">
              <h2 class="kb-panel-title"><ShieldCheck aria-hidden="true" />{{ CHECK_AREAS.find((item) => item.id === area)?.label }}</h2>
              <p v-if="checks && !checkGroups.length" class="kb-rev-note" data-tone="ok"><CircleCheck aria-hidden="true" />No findings in this area{{ search ? ' match the filter' : '' }}.</p>
              <section v-for="group in checkGroups" :key="group.file" class="um-check-file">
                <h3 class="um-heading">{{ group.file }} <span class="kb-tag">{{ group.findings.length }}</span></h3>
                <ul class="um-plain">
                  <li v-for="finding in group.findings" :key="`${finding.rule}:${finding.line}`"><b class="um-method">{{ finding.line }}</b> {{ finding.message }}</li>
                </ul>
              </section>
            </template>
            <template v-else-if="detail">
              <h2 class="kb-panel-title"><Boxes aria-hidden="true" />{{ detail.component.name }}</h2>
              <p class="kb-project-meta">{{ detail.component.file }}:{{ detail.component.line }}<template v-if="detail.component.selector"> · &lt;{{ detail.component.selector }}&gt;</template></p>

              <h3 class="um-heading"><Route aria-hidden="true" />Shown at</h3>
              <p v-if="detail.routes.length" class="um-chips"><span v-for="route in detail.routes" :key="route.path" class="kb-tag">{{ route.path }}</span></p>
              <p v-else class="kb-note">No route renders this component directly.</p>

              <h3 class="um-heading"><Boxes aria-hidden="true" />Uses</h3>
              <p v-if="detail.uses.length" class="um-chips"><button v-for="child in detail.uses" :key="child.id" type="button" class="um-chip" @click="select(child.id)">{{ child.name }}</button></p>
              <p v-else class="kb-note">No project components.</p>

              <h3 class="um-heading"><Boxes aria-hidden="true" />Used by</h3>
              <p v-if="detail.usedBy.length" class="um-chips"><button v-for="parent in detail.usedBy" :key="parent.id" type="button" class="um-chip" @click="select(parent.id)">{{ parent.name }}</button></p>
              <p v-else class="kb-note">No other component.</p>

              <h3 class="um-heading"><Database aria-hidden="true" />Stores and services</h3>
              <ul v-if="detail.stores.length" class="um-plain">
                <li v-for="store in detail.stores" :key="store!.id"><b>{{ store!.name }}</b> · {{ storeKindLabel(store!.kind) }} · {{ store!.file }}:{{ store!.line }}</li>
              </ul>
              <p v-else class="kb-note">None.</p>

              <h3 class="um-heading"><Waypoints aria-hidden="true" />Requests</h3>
              <table v-if="detail.requests.length" class="um-table">
                <thead><tr><th scope="col">Method</th><th scope="col">Address</th><th scope="col">Made in</th></tr></thead>
                <tbody>
                  <tr v-for="call in detail.requests" :key="call.id">
                    <td class="um-method">{{ call.method }}</td>
                    <td class="um-path">{{ call.url || call.raw }}<span v-if="!call.url" class="kb-tag" data-tone="warn">built at run time</span></td>
                    <td>{{ call.file }}:{{ call.line }}<template v-if="!call.direct"> · through imports</template></td>
                  </tr>
                </tbody>
              </table>
              <p v-else class="kb-note">This component makes no requests itself or through the modules it imports.</p>
            </template>
            <div v-else class="kb-empty um-hint">
              <div class="kb-empty-icon"><LayoutPanelLeft aria-hidden="true" /></div>
              <h3>Select a route or component</h3>
              <p>See which components it uses, which stores it reads, and which requests it makes.</p>
            </div>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.um-live-bar { display: flex; justify-content: flex-end; margin-bottom: 0.375rem; }
.um-wrap { max-width: 90rem; }
.um-top { display: flex; flex-wrap: wrap; align-items: center; gap: 0.625rem 1rem; }
.um-search { position: relative; flex: 1 1 16rem; min-width: 12rem; margin-left: auto; }
.um-search svg { position: absolute; top: 50%; left: 0.625rem; width: 0.9375rem; height: 0.9375rem; transform: translateY(-50%); color: var(--shell-text-3); pointer-events: none; }
.um-search .kb-input { width: 100%; padding-left: 2rem; }
.um-app { flex: 0 1 16rem; }
.um-body { display: grid; grid-template-columns: minmax(0, 28rem) minmax(0, 1fr); gap: 1rem; align-items: start; }
@media (max-width: 64rem) { .um-body { grid-template-columns: minmax(0, 1fr); } }
.um-list { display: flex; flex-direction: column; gap: 0.75rem; }
.um-rows { display: flex; flex-direction: column; gap: 0.25rem; max-height: calc(100vh - 20rem); min-height: 12rem; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
.um-row { display: flex; flex-direction: column; gap: 0.125rem; width: 100%; padding: 0.4375rem 0.625rem; border: 1px solid transparent; border-radius: 0.5rem; background: transparent; color: var(--shell-text); font-size: 0.8125rem; text-align: left; }
button.um-row:not(:disabled) { cursor: pointer; }
button.um-row:not(:disabled):hover, .um-row[aria-current="true"] { border-color: rgb(var(--shell-grad-a-rgb) / 0.5); background: rgb(var(--shell-grad-a-rgb) / 0.08); }
.um-static { border-color: var(--shell-line); }
.um-path { font-family: var(--font-mono); overflow-wrap: anywhere; }
.um-path .kb-tag { margin-left: 0.5rem; }
.um-sub { color: var(--shell-text-3); font-size: 0.75rem; overflow-wrap: anywhere; }
.um-method { font-family: var(--font-mono); font-weight: 700; color: rgb(var(--shell-grad-a-rgb)); }
.um-detail { min-height: 16rem; }
.um-heading { display: flex; align-items: center; gap: 0.375rem; margin: 1rem 0 0.375rem; font-size: 0.8125rem; font-weight: 600; color: var(--shell-text-2); }
.um-heading svg { width: 0.875rem; height: 0.875rem; }
.um-chips { display: flex; flex-wrap: wrap; gap: 0.375rem; margin: 0; }
.um-chip { padding: 0.1875rem 0.5625rem; border: 1px solid var(--shell-line-strong); border-radius: 999px; background: transparent; color: var(--shell-text); font-family: var(--font-mono); font-size: 0.75rem; cursor: pointer; }
.um-chip:hover { border-color: rgb(var(--shell-grad-a-rgb) / 0.6); color: rgb(var(--shell-grad-a-rgb)); }
.um-plain { margin: 0; padding: 0; list-style: none; font-size: 0.8125rem; overflow-wrap: anywhere; }
.um-plain li + li { margin-top: 0.25rem; }
.um-table { width: 100%; border-collapse: collapse; font-size: 0.8125rem; }
.um-table th { padding: 0.375rem 0.5rem; color: var(--shell-text-2); font-weight: 600; text-align: left; }
.um-table td { padding: 0.375rem 0.5rem; border-top: 1px solid var(--shell-line); vertical-align: top; overflow-wrap: anywhere; }
.um-hint { border: 0; }
.um-check-file + .um-check-file { margin-top: 0.5rem; }
.um-view { cursor: pointer; }
.um-view:hover td, .um-view[aria-current="true"] td { background: rgb(var(--shell-grad-a-rgb) / 0.08); }
.um-check-file .um-heading { font-family: var(--font-mono); overflow-wrap: anywhere; }
.um-compare { display: flex; flex-wrap: wrap; align-items: end; gap: 0.5rem; margin-top: 0.75rem; padding-top: 0.75rem; border-top: 1px solid var(--shell-line); font-size: 0.75rem; color: var(--shell-text-2); }
.um-compare label { display: flex; flex-direction: column; gap: 0.25rem; }
.um-compare select { max-width: 13rem; font-family: var(--font-mono); font-size: 0.75rem; }
.um-table .kb-tag { margin-left: 0.25rem; }
</style>
