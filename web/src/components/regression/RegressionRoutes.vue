<script setup lang="ts">
/** Routes tab: impacted routes, worst verdict first, paged and filtered on the server (triage clause 14). */
import { computed, ref, toRef, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { useModules } from '../../composables/useModules';
import { callerLabel, callersOf, type RouteCallers } from '../../utils/routeCallers';
import RowsPager from './RowsPager.vue';
import VerdictFilter from './VerdictFilter.vue';
import { VERDICT_CLASS, VERDICT_LABEL, at, show, verdictOf, type RouteRow } from './regressionView';
import { useRegressionRows } from './useRegressionRows';

const props = defineProps<{ projectId: string; checkUrl: string; focus: { query: string; nonce: number } | null }>();
const { filters, rows, total, counts, page, pages, pageSize, loading, error, go } =
  useRegressionRows<RouteRow>(toRef(props, 'checkUrl'), 'routes');
watch(() => props.focus, (focus) => { if (focus) { filters.verdict = ''; filters.coverage = ''; filters.q = focus.query; } }, { immediate: true });

// Asked for the rows on screen and never stored with the report: its readers may not open the front end.
const modules = useModules();
const callers = ref<RouteCallers | null>(null);
const callersFailed = ref('');
const checkingCallers = ref(false);
let asked = 0;
watch(rows, async (shown) => {
  const current = ++asked;
  callers.value = null; callersFailed.value = ''; checkingCallers.value = false;
  if (!shown.length || !modules.on('frontend')) return;
  checkingCallers.value = true;
  try {
    const response = await makeRequest(`/api/projects/${encodeURIComponent(props.projectId)}/route-callers`, { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ routes: shown.slice(0, 50).map(({ method, path }) => ({ method, path })) }) });
    const data = await response.json().catch(() => ({}));
    if (current !== asked) return;
    if (response.ok) callers.value = data; else callersFailed.value = typeof data.detail === 'string' ? data.detail : 'The front-end callers could not be checked.';
  } catch {
    if (current === asked) callersFailed.value = 'The front-end callers could not be checked.';
  } finally {
    if (current === asked) checkingCallers.value = false;
  }
}, { immediate: true });
const linked = computed(() => Boolean(callers.value && (callers.value.front_ends.length || callers.value.hidden)));
</script>

<template>
  <div>
    <div class="flex flex-wrap items-center gap-2">
      <VerdictFilter v-model="filters.verdict" :counts="counts" />
      <select v-model="filters.coverage" class="min-h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" aria-label="Filter by coverage">
        <option value="">Any coverage</option>
        <option value="none">No test or runtime data</option>
        <option value="test">Covered by a test</option>
        <option value="runtime">Seen at runtime</option>
        <option value="replay">Replayed</option>
      </select>
      <input v-model="filters.q" type="search" placeholder="Search route or handler" aria-label="Search routes"
             class="min-h-8 min-w-48 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" />
    </div>
    <p v-if="error" class="mt-2 text-xs text-rose-300" role="alert">{{ error }}</p>
    <div v-if="rows.length" class="mt-2 overflow-x-auto rounded-lg border border-slate-800">
      <table class="w-full min-w-[36rem] text-left text-xs">
        <thead class="bg-slate-950/60 text-slate-400"><tr><th class="px-3 py-2">Route</th><th class="px-3 py-2">Verdict</th><th class="px-3 py-2">Covered by</th><th class="px-3 py-2">Replay</th></tr></thead>
        <tbody class="divide-y divide-slate-800">
          <tr v-for="route in rows" :key="route.method + route.path" class="align-top">
            <td class="px-3 py-2">
              <div class="font-mono">{{ route.method }} {{ route.path }}</div>
              <details class="mt-0.5 text-slate-500">
                <summary class="cursor-pointer">Handler and changed code</summary>
                <div class="mt-1 font-mono">{{ at(route.handler_path, route.handler_line) }}</div>
                <div v-for="fqn in route.depends_on || []" :key="fqn" class="font-mono">← {{ fqn }}</div>
              </details>
              <!-- Under the route, not in a column of its own: the table is already as wide as a small window. -->
              <template v-for="found in linked ? [callersOf(callers!, route)] : []" :key="found.status">
                <component :is="found.callers.length ? 'details' : 'div'" class="mt-1">
                  <component :is="found.callers.length ? 'summary' : 'span'" :class="[found.callers.length ? 'cursor-pointer' : '',
                    route.verdict === 'unchanged' || found.tone === 'none' ? 'text-slate-400' : found.tone === 'bad' ? 'text-rose-200' : 'text-amber-200']">Front end: {{ found.text }}</component>
                  <div v-for="caller in found.callers" :key="caller.project_id + caller.request" class="mt-1 pl-3 text-slate-400">
                    <div class="text-slate-300">{{ caller.project_id }} · {{ callerLabel(caller.when, caller.possible) }}{{ caller.found_by === 'ai' ? ' · found by AI' : '' }}</div>
                    <div v-for="screen in caller.screens" :key="`${screen.app}${screen.path}`">Screen {{ screen.path }}<template v-if="screen.app"> ({{ screen.app }})</template></div>
                    <div v-for="component in caller.components" :key="component.file + component.name">{{ component.name }}</div>
                    <div v-for="file in caller.files" :key="`${file.file}:${file.line}`" class="break-all font-mono">{{ at(file.file, file.line) }}</div>
                  </div>
                </component>
              </template>
            </td>
            <td class="px-3 py-2"><span v-if="verdictOf(route.verdict)" class="whitespace-nowrap rounded-full px-2 py-0.5" :class="VERDICT_CLASS[route.verdict]">{{ VERDICT_LABEL[route.verdict] }}</span></td>
            <td class="px-3 py-2">{{ route.coverage?.length ? route.coverage.join(', ') : 'Nothing' }}</td>
            <td class="px-3 py-2">
              <template v-if="route.replay">{{ route.replay.differing ? `${route.replay.differing} of ${route.replay.probes} differ` : `${route.replay.probes} match` }}</template>
              <template v-else>—</template>
              <div v-if="route.spans?.flags?.length" class="text-amber-200">{{ route.spans.flags.join(', ').replace(/_/g, ' ') }}</div>
              <details v-if="route.replay?.differing" class="mt-1">
                <summary class="cursor-pointer text-rose-200">Show differences</summary>
                <div v-for="probe in route.replay.differences" :key="probe.path" class="mt-1">
                  <div class="font-mono text-slate-400">{{ probe.path }}</div>
                  <div v-for="diff in probe.differences" :key="diff.where + diff.path" class="font-mono">
                    {{ diff.where }} {{ diff.path }}: <span class="text-slate-400">{{ show(diff.base) }}</span> → <span class="text-rose-200">{{ show(diff.candidate) }}</span>
                  </div>
                </div>
              </details>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="checkingCallers" class="mt-2 text-xs text-slate-400" role="status">Checking which linked front ends call these routes…</p>
    <p v-else-if="callersFailed" class="mt-2 text-xs text-amber-200">{{ callersFailed }}</p>
    <ul v-else-if="linked" class="mt-2 space-y-1 text-xs text-slate-400" aria-label="How front-end callers were checked">
      <li v-for="note in callers!.notes" :key="note">{{ note }}</li>
    </ul>
    <RowsPager :page="page" :pages="pages" :total="total" :page-size="pageSize" :loading="loading" @go="go" />
  </div>
</template>
