<script setup lang="ts">
/**
 * The verdict header (triage clause 13): one headline on what the code comparison found (the result of the tests is in NextSteps.vue), then counts and
 * how much the check could not verify. Detail lives in the tabs below.
 */
import { computed } from 'vue';
import { VERDICT_CLASS, VERDICT_LABEL, VERDICT_ORDER, reviewSentence, type FrameworkVersion, type Summary } from './regressionView';

type Partial = { capability: string; affects: string; reasons: string[] };
const props = withDefaults(defineProps<{ summary: Summary; tier: string; partial: Partial[]; notes: string[];
  frameworkVersions?: FrameworkVersion[] }>(), { frameworkVersions: () => [] });
const unverifiedFrameworks = computed(() => props.frameworkVersions.filter((row) => !row.verified));
const n = (value: number) => value.toLocaleString('en-US');
const count = (value: number, word: string) => `${n(value)} ${word}${value === 1 ? '' : 's'}`;

const headline = computed(() => {
  const s = props.summary;
  if (s.attention_total) return { tone: 'border-rose-500/40 bg-rose-500/10 text-rose-100',
    text: `${n(s.attention_total)} item${s.attention_total === 1 ? '' : 's'} need${s.attention_total === 1 ? 's' : ''} attention before merging` };
  const unverified = s.uncovered.routes + s.uncovered.symbols;
  if (unverified) return { tone: 'border-amber-500/40 bg-amber-500/10 text-amber-100',
    text: `The code comparison found no suspected regression, but ${count(s.uncovered.routes, 'route')} and ${count(s.uncovered.symbols, 'symbol')} have no test, runtime or replay evidence` };
  return { tone: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-100', text: 'The code comparison found no suspected regression, and every changed route has evidence' };
});
const leftOut = computed(() => {
  const roles = props.summary.roles;
  const parts = [['test', roles.test], ['migration', roles.migration], ['generated', roles.generated]]
    .filter(([, count]) => Number(count) > 0).map(([role, count]) => `${n(Number(count))} ${role}`);
  return parts.length ? `Left out of the verdicts: ${parts.join(', ')} symbols.` : '';
});
const TIER_LABEL: Record<string, string> = { static: 'code only', replay: 'code and replayed requests', telemetry: 'code, replay and runtime spans' };
</script>

<template>
  <div class="mt-5 space-y-3" aria-label="Summary">
    <p class="rounded-xl border px-4 py-3 text-sm font-medium" :class="headline.tone" role="status">{{ headline.text }}</p>
    <div class="flex flex-wrap gap-2 text-xs">
      <span v-for="verdict in VERDICT_ORDER" :key="verdict" class="rounded-full px-2.5 py-1" :class="VERDICT_CLASS[verdict]">
        {{ VERDICT_LABEL[verdict] }}: {{ n(props.summary.counts[verdict] || 0) }}
      </span>
      <span class="rounded-full bg-slate-800 px-2.5 py-1 text-slate-300">Evidence: {{ TIER_LABEL[props.tier] || props.tier }}</span>
    </div>
    <ul class="space-y-1 text-xs text-slate-400">
      <li>{{ reviewSentence(props.summary.review) }}</li>
      <li v-if="leftOut">{{ leftOut }}</li>
      <li v-for="reason in props.summary.impact.reasons" :key="reason" class="text-amber-200">{{ reason }}</li>
      <li v-if="props.summary.size_warning" class="text-amber-200">{{ props.summary.size_warning }}</li>
      <li v-for="note in [...props.summary.notes, ...props.notes]" :key="note" class="text-amber-200">{{ note }}</li>
    </ul>
    <p v-if="props.frameworkVersions.length" class="text-xs" :class="unverifiedFrameworks.length ? 'text-amber-200' : 'text-slate-400'">
      Frameworks:
      <span v-for="(row, index) in props.frameworkVersions" :key="row.framework">{{ index ? ' · ' : '' }}{{ row.framework }}
        {{ row.installed ?? 'unknown version' }}<template v-if="row.installed"> ({{ row.source }})</template>,
        {{ row.verified ? 'verified' : `not verified (range ${row.supported || 'none yet'})` }}</span>.
      <template v-if="unverifiedFrameworks.length"> Findings from unverified versions are kept but may be wrong.</template>
    </p>
    <details v-if="props.partial.length" class="text-xs">
      <summary class="cursor-pointer text-amber-200">Incomplete evidence ({{ props.partial.length }})</summary>
      <ul class="mt-1 list-disc pl-5 text-amber-200">
        <li v-for="item in props.partial" :key="item.capability">{{ item.capability.replace(/_/g, ' ') }}: {{ item.affects }}. <span class="text-slate-400">{{ item.reasons.join(' ') }}</span></li>
      </ul>
    </details>
  </div>
</template>
