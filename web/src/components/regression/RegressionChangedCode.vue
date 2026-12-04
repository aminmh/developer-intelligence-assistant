<script setup lang="ts">
/**
 * Changed code tab (triage clauses 14-15): production symbols grouped by file; tests, migrations and
 * generated code sit behind the role selector, listed but never judged.
 */
import { computed, toRef, watch } from 'vue';
import RowsPager from './RowsPager.vue';
import VerdictFilter from './VerdictFilter.vue';
import { ROLE_LABEL, VERDICT_CLASS, VERDICT_LABEL, at, groupByFile, verdictOf, type Role, type SymbolRow } from './regressionView';
import { useRegressionRows } from './useRegressionRows';

const props = defineProps<{ checkUrl: string; focus: { query: string; nonce: number } | null }>();
const { filters, rows, total, counts, roles, page, pages, pageSize, loading, error, go } =
  useRegressionRows<SymbolRow>(toRef(props, 'checkUrl'), 'symbols', { initial: { role: 'production', sort: 'path' } });
watch(() => props.focus, (focus) => {
  if (focus) { filters.role = 'production'; filters.verdict = ''; filters.coverage = ''; filters.q = focus.query; }
}, { immediate: true });

const groups = computed(() => groupByFile(rows.value));
const production = computed(() => filters.role === 'production');
const roleCount = (role: string) => (roles.value[role] || 0).toLocaleString('en-US');
const others = computed(() => (['test', 'migration', 'generated'] as Role[]).filter((role) => roles.value[role]));
const reasonsOf = (row: SymbolRow) => row.evidence.flatMap((e) => e.reasons ?? []);
const judgment = (row: SymbolRow) => row.evidence.find((e) => e.label)?.label;
const note = (row: SymbolRow) => row.evidence.find((e) => e.reason)?.reason?.replace(/_/g, ' ');
const shortName = (fqn: string) => fqn.split('\\').pop() || fqn;
</script>

<template>
  <div>
    <div class="flex flex-wrap items-center gap-2 text-xs" role="group" aria-label="Code role">
      <button type="button" class="rounded-lg border px-3 py-1.5" :class="production ? 'border-indigo-400 text-white' : 'border-slate-700 text-slate-300'"
              :aria-pressed="production" @click="filters.role = 'production'">Production code {{ roleCount('production') }}</button>
      <button v-for="role in others" :key="role" type="button" class="rounded-lg border px-3 py-1.5"
              :class="filters.role === role ? 'border-indigo-400 text-white' : 'border-slate-700 text-slate-400'"
              :aria-pressed="filters.role === role" @click="filters.role = role">{{ ROLE_LABEL[role] }} {{ roleCount(role) }}</button>
    </div>
    <p v-if="!production" class="mt-2 text-xs text-slate-500">
      {{ ROLE_LABEL[filters.role as Role] }} changes are listed for reference. They get no verdict, review or release-gate finding.
    </p>
    <div class="mt-2 flex flex-wrap items-center gap-2">
      <VerdictFilter v-if="production" v-model="filters.verdict" :counts="counts" />
      <select v-if="production" v-model="filters.coverage" class="min-h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" aria-label="Filter by coverage">
        <option value="">Any coverage</option>
        <option value="none">No test or runtime data</option>
        <option value="test">Reached by a test</option>
        <option value="route">Reached through a covered route</option>
      </select>
      <select v-model="filters.sort" class="min-h-8 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" aria-label="Sort">
        <option value="path">By file</option>
        <option value="severity">Worst first</option>
      </select>
      <input v-model="filters.q" type="search" placeholder="Search symbol or file" aria-label="Search changed code"
             class="min-h-8 min-w-48 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" />
    </div>
    <p v-if="error" class="mt-2 text-xs text-rose-300" role="alert">{{ error }}</p>
    <div class="mt-2 space-y-2">
      <details v-for="group in groups" :key="group.path" open class="rounded-lg border border-slate-800">
        <summary class="flex cursor-pointer flex-wrap items-center gap-2 px-3 py-2 text-xs">
          <span class="font-mono text-slate-200">{{ group.path }}</span>
          <span class="text-slate-500">{{ group.rows.length }} on this page</span>
          <span v-if="group.worst && group.worst !== 'unchanged'" class="rounded-full px-2 py-0.5" :class="VERDICT_CLASS[group.worst]">{{ VERDICT_LABEL[group.worst] }}</span>
        </summary>
        <ul class="divide-y divide-slate-800 border-t border-slate-800">
          <li v-for="row in group.rows" :key="row.fqn + row.change" class="px-3 py-2 text-xs">
            <div class="flex flex-wrap items-center gap-2">
              <span v-if="verdictOf(row.verdict)" class="rounded-full px-2 py-0.5" :class="VERDICT_CLASS[row.verdict!]">{{ VERDICT_LABEL[row.verdict!] }}</span>
              <span class="font-mono" :title="row.fqn">{{ shortName(row.fqn) }}</span>
              <span class="text-slate-500">{{ row.change }}<template v-if="row.line"> · line {{ row.line }}</template></span>
              <span v-if="row.coverage?.length" class="text-emerald-300/80">{{ row.coverage.join(', ') }}</span>
            </div>
            <ul v-if="reasonsOf(row).length" class="mt-1 list-disc pl-5 text-slate-300">
              <li v-for="reason in reasonsOf(row)" :key="reason.text">{{ reason.text }} <span class="font-mono text-slate-500">({{ reason.side }} {{ at(reason.path, reason.line) }})</span></li>
            </ul>
            <p v-if="judgment(row)" class="mt-1 text-[11px] text-slate-500">Equivalence verdict: {{ judgment(row) }}.</p>
            <p v-else-if="note(row)" class="mt-1 text-[11px] text-slate-500">{{ note(row) }}<template v-if="row.role_source"> · role from {{ row.role_source }}</template></p>
          </li>
        </ul>
      </details>
    </div>
    <RowsPager :page="page" :pages="pages" :total="total" :page-size="pageSize" :loading="loading" @go="go" />
  </div>
</template>
