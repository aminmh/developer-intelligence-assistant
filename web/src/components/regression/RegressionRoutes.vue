<script setup lang="ts">
/** Routes tab: impacted routes, worst verdict first, paged and filtered on the server (triage clause 14). */
import { toRef, watch } from 'vue';
import RowsPager from './RowsPager.vue';
import VerdictFilter from './VerdictFilter.vue';
import { VERDICT_CLASS, VERDICT_LABEL, at, show, verdictOf, type RouteRow } from './regressionView';
import { useRegressionRows } from './useRegressionRows';

const props = defineProps<{ checkUrl: string; focus: { query: string; nonce: number } | null }>();
const { filters, rows, total, counts, page, pages, pageSize, loading, error, go } =
  useRegressionRows<RouteRow>(toRef(props, 'checkUrl'), 'routes');
watch(() => props.focus, (focus) => { if (focus) { filters.verdict = ''; filters.coverage = ''; filters.q = focus.query; } }, { immediate: true });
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
    <RowsPager :page="page" :pages="pages" :total="total" :page-size="pageSize" :loading="loading" @go="go" />
  </div>
</template>
