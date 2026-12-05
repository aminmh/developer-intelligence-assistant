<script setup lang="ts">
/**
 * "Before an upgrade" (@.archcore/regression/upgrade-baseline.spec.md): rank every route of the current
 * version by package reach, missing tests and traffic, let the developer keep the top routes or change
 * them, then record the baseline that later checks of this revision replay against.
 */
import { computed, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import ReplayPanel from './ReplayPanel.vue';
import RowsPager from './RowsPager.vue';
import {
  MAX_PACKAGES, MAX_SELECTED, REASON_LABEL, baselineFor, chosenFrom, filterRoutes, parsePackages, routeKey, selectionChanged,
  selectionPayload, signalNotes, topRoutes, type BaselineSummary, type RankedRoute, type RouteFilter, type Signals,
} from './upgradeBaseline';

type Baseline = { baseline_id: string; revision_id: string; packages: string[]; signals: Signals; routes: RankedRoute[];
  total: number; selected: number; updated_at: string; runs: { state: string; kind: string; finished_at: string | null }[] };

const props = defineProps<{ projectId: string; revisionId: string; revisions: ProjectRevision[] }>();

const PAGE = 50;
const list = ref<BaselineSummary[]>([]);
const baseline = ref<Baseline | null>(null);
const revision = ref('');
const packagesText = ref('');
const chosen = ref(new Set<string>());
const filter = ref<RouteFilter>({ q: '', show: 'all', reason: '' });
const page = ref(0);  // 0-based, as RowsPager counts
const busy = ref('');
const error = ref('');
const notice = ref('');

const root = () => `/api/regression/projects/${encodeURIComponent(props.projectId)}/baselines`;
const committed = computed(() => props.revisions.filter((r) => r.revision_id && r.state === 'ready' && r.commit_sha));
const label = (r: ProjectRevision) => `${r.commit_sha ? r.commit_sha.slice(0, 12) : r.revision_id} · ${r.updated_at ? new Date(r.updated_at).toLocaleString() : ''}`;
const existing = computed(() => baselineFor(list.value, revision.value));
const parsed = computed(() => parsePackages(packagesText.value));
const notes = computed(() => (baseline.value ? signalNotes(baseline.value.signals) : []));
const visible = computed(() => (baseline.value ? filterRoutes(baseline.value.routes, chosen.value, filter.value) : []));
const pages = computed(() => Math.max(1, Math.ceil(visible.value.length / PAGE)));
const shown = computed(() => visible.value.slice(page.value * PAGE, (page.value + 1) * PAGE));
const changed = computed(() => !!baseline.value && selectionChanged(baseline.value.routes, chosen.value));
const recorded = computed(() => baseline.value?.runs.find((run) => run.kind === 'baseline' && run.state === 'completed') || null);
const sameAsSaved = computed(() => !!baseline.value
  && parsed.value.packages.join(',') === [...baseline.value.packages].sort().join(','));

async function request<T>(path: string, init?: RequestInit & { json?: unknown }): Promise<T> {
  const { json, ...rest } = init || {};
  const response = await makeRequest(path, json === undefined ? rest : { ...rest, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(json) });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'The baseline request failed.');
  return body as T;
}
async function act(name: string, work: () => Promise<void>) {
  busy.value = name; error.value = ''; notice.value = '';
  try { await work(); } catch (cause: any) { error.value = cause.message; } finally { busy.value = ''; }
}
function show(value: Baseline) {
  baseline.value = value;
  chosen.value = chosenFrom(value.routes);
  packagesText.value = value.packages.join('\n');
  page.value = 0;
}
async function loadList() {
  list.value = (await request<{ baselines: BaselineSummary[] }>(root())).baselines;
}
async function openFor(revisionId: string) {
  baseline.value = null;
  const found = baselineFor(list.value, revisionId);
  if (found) show(await request<Baseline>(`${root()}/${encodeURIComponent(found.baseline_id)}`));
}
const rank = () => act('rank', async () => {
  if (parsed.value.invalid.length) throw new Error(`Not a package name: ${parsed.value.invalid.join(', ')}. Use vendor/name, as in composer.lock.`);
  if (parsed.value.packages.length > MAX_PACKAGES) throw new Error(`Choose at most ${MAX_PACKAGES} packages.`);
  const made = await request<Baseline>(root(), { method: 'POST', json: { revision: revision.value, packages: parsed.value.packages } });
  show(made);
  await loadList();
  notice.value = `${made.total.toLocaleString('en-US')} routes ranked; the top ${made.selected} are selected.`;
});
const saveSelection = () => act('select', async () => {
  if (!baseline.value) return;
  if (chosen.value.size > MAX_SELECTED) throw new Error(`Select at most ${MAX_SELECTED} routes: a baseline holds 200 probes.`);
  show(await request<Baseline>(`${root()}/${encodeURIComponent(baseline.value.baseline_id)}/selection`,
    { method: 'PUT', json: { selection: selectionPayload(baseline.value.routes, chosen.value) } }));
  notice.value = `${baseline.value?.selected} routes selected. Propose probes for them below.`;
});
function toggle(route: RankedRoute) {
  const next = new Set(chosen.value);
  if (next.has(routeKey(route))) next.delete(routeKey(route)); else next.add(routeKey(route));
  chosen.value = next;
}
function setVisible(on: boolean) {
  const next = new Set(chosen.value);
  for (const route of visible.value) { if (on) next.add(routeKey(route)); else next.delete(routeKey(route)); }
  chosen.value = next;
}
const resetTop = () => { if (baseline.value) chosen.value = topRoutes(baseline.value.routes, 50); };
const downloadTests = () => act('tests', async () => {
  if (!baseline.value) return;
  const response = await makeRequest(`${root()}/${encodeURIComponent(baseline.value.baseline_id)}/tests?format=zip`, { method: 'POST' });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Tests could not be generated.');
  }
  const url = URL.createObjectURL(await response.blob());
  Object.assign(document.createElement('a'), { href: url, download: `baseline-tests-${baseline.value.baseline_id}.zip` }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
async function refresh() {
  if (!baseline.value) return;
  try {
    const fresh = await request<Baseline>(`${root()}/${encodeURIComponent(baseline.value.baseline_id)}`);
    baseline.value = { ...baseline.value, runs: fresh.runs };
    await loadList();
  } catch { /* the panel shows its own errors */ }
}

watch(() => [props.projectId, props.revisionId] as const, async () => {
  error.value = ''; notice.value = ''; baseline.value = null; packagesText.value = '';
  revision.value = committed.value.some((r) => r.revision_id === props.revisionId) ? props.revisionId : committed.value[0]?.revision_id || '';
  if (!props.projectId) return;
  await act('load', async () => { await loadList(); await openFor(revision.value); });
}, { immediate: true });
watch(filter, () => { page.value = 0; }, { deep: true });
</script>

<template>
  <section aria-label="Before an upgrade">
    <h4 class="text-base font-semibold">Before an upgrade</h4>
    <p class="mt-1 text-xs text-slate-500">
      Record how the current version answers before you upgrade. Developer Assistant ranks every route by whether it uses the packages
      you will upgrade, whether any test or traffic covers it, and how busy it is. Keep the top routes or change them, then record once:
      every later check from this revision replays against that recording.
    </p>

    <div class="mt-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
      <label class="text-xs text-slate-400">Current version (committed revision)
        <select v-model="revision" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm" :disabled="!committed.length || !!busy"
                @change="act('load', () => openFor(revision))">
          <option v-if="!committed.length" value="">No indexed Git revision of this project</option>
          <option v-for="r in committed" :key="r.revision_id!" :value="r.revision_id!">{{ label(r) }}{{ baselineFor(list, r.revision_id!) ? ' · has a baseline' : '' }}</option>
        </select>
      </label>
      <label class="text-xs text-slate-400">Packages you will upgrade (optional, vendor/name)
        <textarea v-model="packagesText" rows="1" placeholder="guzzlehttp/guzzle" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs" />
      </label>
      <button type="button" class="min-h-10 rounded-lg bg-indigo-500 px-4 text-sm font-medium text-white disabled:opacity-50"
              :disabled="!revision || !!busy" @click="rank">
        {{ busy === 'rank' ? 'Ranking…' : existing ? (sameAsSaved ? 'Rank again' : 'Rank with these packages') : 'Rank routes' }}
      </button>
    </div>
    <p v-if="parsed.invalid.length" class="mt-2 text-xs text-amber-200">Not a package name: {{ parsed.invalid.join(', ') }}.</p>
    <p v-if="existing && baseline && !sameAsSaved" class="mt-2 text-xs text-amber-200">Ranking again replaces the selection below.</p>
    <p v-if="error" class="mt-3 text-sm text-rose-300" role="alert">{{ error }}</p>
    <p v-if="notice" class="mt-3 text-sm text-emerald-200" role="status">{{ notice }}</p>
    <p v-if="busy === 'rank'" class="mt-3 text-sm text-slate-300" role="status">Reading routes, tests, traffic and package usage. This can take a minute on a large project.</p>

    <template v-if="baseline">
      <div class="mt-5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
        <span><strong class="text-slate-200">{{ chosen.size }}</strong> of {{ baseline.total.toLocaleString('en-US') }} routes selected</span>
        <span v-if="baseline.packages.length">packages: <span class="font-mono">{{ baseline.packages.join(', ') }}</span></span>
        <span v-if="recorded">recorded {{ new Date(recorded.finished_at || '').toLocaleString() }}</span>
        <span v-else class="text-amber-200">not recorded yet</span>
      </div>
      <ul v-if="notes.length" class="mt-2 list-disc pl-5 text-xs text-amber-200">
        <li v-for="note in notes" :key="note">{{ note }}</li>
      </ul>

      <div class="mt-3 flex flex-wrap items-center gap-2">
        <input v-model="filter.q" type="search" placeholder="Search route or handler" aria-label="Search routes"
               class="min-h-9 min-w-48 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" />
        <select v-model="filter.show" aria-label="Show" class="min-h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs">
          <option value="all">All routes</option><option value="selected">Selected</option><option value="unselected">Not selected</option>
        </select>
        <select v-model="filter.reason" aria-label="Reason" class="min-h-9 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs">
          <option value="">Any reason</option>
          <option v-for="(text, key) in REASON_LABEL" :key="key" :value="key">{{ text }}</option>
        </select>
        <button type="button" class="min-h-9 rounded-lg border border-slate-700 px-3 text-xs" @click="setVisible(true)">Select shown</button>
        <button type="button" class="min-h-9 rounded-lg border border-slate-700 px-3 text-xs" @click="setVisible(false)">Clear shown</button>
        <button type="button" class="min-h-9 rounded-lg border border-slate-700 px-3 text-xs" @click="resetTop">Top 50</button>
        <button type="button" class="min-h-9 rounded-lg bg-slate-200 px-3 text-xs font-medium text-slate-900 disabled:opacity-50"
                :disabled="!changed || !!busy" @click="saveSelection">{{ busy === 'select' ? 'Saving…' : 'Save selection' }}</button>
      </div>
      <p v-if="chosen.size > MAX_SELECTED" class="mt-2 text-xs text-rose-300" role="alert">At most {{ MAX_SELECTED }} routes: a baseline holds 200 probes.</p>

      <ul v-if="shown.length" class="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800 text-xs">
        <li v-for="route in shown" :key="routeKey(route)" class="flex items-start gap-3 px-3 py-2">
          <input type="checkbox" class="mt-0.5" :checked="chosen.has(routeKey(route))" :aria-label="`Select ${routeKey(route)}`" @change="toggle(route)" />
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-mono text-slate-200">{{ route.method }} {{ route.path }}</span>
              <span class="text-slate-500">score {{ route.score }}</span>
              <span v-for="reason in route.reasons" :key="reason.reason" :title="reason.detail"
                    class="rounded px-1.5 py-0.5" :class="reason.reason === 'reaches_package' ? 'bg-rose-500/15 text-rose-200' : reason.reason === 'untested' ? 'bg-amber-500/15 text-amber-200' : 'bg-sky-500/15 text-sky-200'">
                {{ REASON_LABEL[reason.reason] || reason.reason }}
              </span>
            </div>
            <div class="mt-0.5 truncate text-slate-500" :title="route.handler || ''">
              {{ route.handler || 'handler unknown' }}
              <template v-if="route.requests"> · {{ route.requests.toLocaleString('en-US') }} requests<template v-if="route.p95_ms"> · p95 {{ route.p95_ms }} ms</template></template>
              <template v-if="route.coverage.includes('test')"> · tested</template>
              <template v-if="route.packages.length"> · uses {{ route.packages.join(', ') }}</template>
            </div>
          </div>
        </li>
      </ul>
      <p v-else class="mt-2 text-xs text-slate-500">No route matches.</p>
      <RowsPager :page="page" :pages="pages" :total="visible.length" :page-size="PAGE" :loading="false" @go="(p: number) => (page = p)" />

      <p v-if="changed" class="mt-4 text-xs text-amber-200">Save the selection before proposing probes: probes are built for the saved selection.</p>
      <ReplayPanel :project-id="projectId" :baseline-id="baseline.baseline_id" @report-changed="refresh" />
      <div class="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" class="min-h-10 rounded-lg border border-slate-700 px-4 text-sm disabled:opacity-50"
                :disabled="!recorded || !!busy" @click="downloadTests">{{ busy === 'tests' ? 'Generating…' : 'Download characterization tests' }}</button>
        <span v-if="!recorded" class="text-xs text-slate-500">Tests are written from the recording.</span>
      </div>
    </template>
  </section>
</template>
