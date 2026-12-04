<script setup lang="ts">
/** Static rules tab: Semgrep findings introduced or fixed between the two revisions (paged). */
import { toRef, watch } from 'vue';
import RowsPager from './RowsPager.vue';
import VerdictFilter from './VerdictFilter.vue';
import { useRegressionRows } from './useRegressionRows';

type RuleFinding = { file: string; line: number; rule: string; severity: string; message: string; fix_diff?: string; state: 'introduced' | 'fixed' };
export type RuleSummary = { state: 'done' | 'unavailable'; reason?: string; engine?: string; blocking?: number; truncated?: boolean;
  counts?: { introduced: number; fixed: number; unchanged: number }; rule_packs?: Array<{ rule_id: string; title: string }> };

const props = defineProps<{ checkUrl: string; rules: RuleSummary | undefined; focus: { query: string; nonce: number } | null }>();
const { filters, rows, total, counts, page, pages, pageSize, loading, error, go } =
  useRegressionRows<RuleFinding>(toRef(props, 'checkUrl'), 'rules');
watch(() => props.focus, (focus) => { if (focus) { filters.verdict = ''; filters.q = focus.query; } }, { immediate: true });
const STATE_LABEL = { introduced: 'Introduced', fixed: 'Fixed' };
</script>

<template>
  <div>
    <p v-if="!props.rules" class="text-xs text-slate-500">This check has no static rule comparison.</p>
    <p v-else-if="props.rules.state !== 'done'" class="text-xs text-amber-200">{{ props.rules.reason || 'The Semgrep diff scan could not run.' }}</p>
    <template v-else>
      <p class="text-xs text-slate-500">
        The same Semgrep rules ({{ props.rules.engine }}, built-in rules plus {{ props.rules.rule_packs?.length || 0 }} enabled rule sets) ran on both
        revisions. Moved code counts as unchanged.
        <template v-if="props.rules.counts"> {{ props.rules.counts.unchanged }} findings are the same in both.</template>
      </p>
      <p v-if="props.rules.blocking" class="mt-2 text-xs"><span class="rounded bg-rose-500/15 px-1.5 py-0.5 text-rose-200">{{ props.rules.blocking }} ERROR-level finding{{ props.rules.blocking === 1 ? '' : 's' }} introduced</span></p>
      <div class="mt-2 flex flex-wrap items-center gap-2">
        <VerdictFilter v-model="filters.verdict" :counts="counts" :labels="STATE_LABEL" />
        <input v-model="filters.q" type="search" placeholder="Search rule, file or message" aria-label="Search rule findings"
               class="min-h-8 min-w-48 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" />
      </div>
      <p v-if="error" class="mt-2 text-xs text-rose-300" role="alert">{{ error }}</p>
      <ul class="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800 text-xs">
        <li v-for="(item, index) in rows" :key="`${item.state}:${item.file}:${item.line}:${item.rule}:${index}`" class="px-3 py-2">
          <span class="mr-1 text-slate-500">{{ item.state }}</span>
          <span :class="item.state === 'fixed' ? 'text-emerald-300' : item.severity === 'ERROR' ? 'text-rose-200' : 'text-amber-200'">{{ item.severity }}</span>
          <span class="ml-1 font-mono text-slate-400">{{ item.file }}:{{ item.line }}</span>
          <span class="ml-1 text-slate-300">{{ item.message }}</span>
          <details v-if="item.fix_diff" class="pl-3"><summary class="cursor-pointer text-slate-400">Suggested fix</summary><pre class="mt-1 overflow-x-auto rounded bg-slate-950/60 p-2 font-mono text-[11px] text-slate-300">{{ item.fix_diff }}</pre></details>
        </li>
      </ul>
      <RowsPager :page="page" :pages="pages" :total="total" :page-size="pageSize" :loading="loading" @go="go" />
      <p v-if="props.rules.truncated" class="mt-1 text-xs text-slate-500">The scan kept the first findings only.</p>
    </template>
  </div>
</template>
