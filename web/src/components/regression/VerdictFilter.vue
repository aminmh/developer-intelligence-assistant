<script setup lang="ts">
/** Verdict chips with counts that filter a paged regression table; "All" clears the filter. */
import { computed } from 'vue';
import { VERDICT_CLASS, VERDICT_LABEL, VERDICT_ORDER } from './regressionView';

const props = defineProps<{ counts: Record<string, number>; labels?: Record<string, string> }>();
const model = defineModel<string>({ required: true });
const options = computed(() => {
  if (props.labels) return Object.keys(props.labels).filter((key) => props.counts[key]);
  return [...VERDICT_ORDER.filter((verdict) => props.counts[verdict]), ...(props.counts.none ? ['none'] : [])];
});
const all = computed(() => Object.values(props.counts).reduce((sum, value) => sum + value, 0));
const label = (key: string) => props.labels?.[key] ?? (VERDICT_LABEL as Record<string, string>)[key] ?? 'No verdict';
const tone = (key: string) => (props.labels ? 'bg-slate-800 text-slate-200' : (VERDICT_CLASS as Record<string, string>)[key] ?? 'bg-slate-800 text-slate-300');
</script>

<template>
  <div class="flex flex-wrap gap-1.5 text-xs" role="group" aria-label="Filter by verdict">
    <button type="button" class="rounded-full border px-2.5 py-1" :class="model === '' ? 'border-indigo-400 text-white' : 'border-transparent bg-slate-800 text-slate-300'"
            :aria-pressed="model === ''" @click="model = ''">All {{ all.toLocaleString('en-US') }}</button>
    <button v-for="key in options" :key="key" type="button" class="rounded-full border px-2.5 py-1"
            :class="[tone(key), model === key ? 'border-indigo-400' : 'border-transparent']" :aria-pressed="model === key"
            @click="model = model === key ? '' : key">
      {{ label(key) }} {{ (props.counts[key] || 0).toLocaleString('en-US') }}
    </button>
  </div>
</template>
