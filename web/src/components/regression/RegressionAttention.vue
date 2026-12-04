<script setup lang="ts">
/** The attention list (triage clauses 8-9, 13): each item opens the tab that holds its evidence. */
import { ATTENTION_LABEL, at, type AttentionItem } from './regressionView';

const props = defineProps<{ items: AttentionItem[]; total: number }>();
const emit = defineEmits<{ open: [item: AttentionItem] }>();
const tone = (kind: string) => (kind === 'package_upgrade' || kind === 'suspected_regression' ? 'bg-amber-500/15 text-amber-200' : 'bg-rose-500/15 text-rose-200');
</script>

<template>
  <section v-if="props.items.length" class="mt-4 rounded-xl border border-slate-800" aria-label="Needs attention">
    <h4 class="border-b border-slate-800 px-4 py-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Needs attention</h4>
    <ul class="divide-y divide-slate-800">
      <li v-for="(item, index) in props.items" :key="item.kind + item.title + index">
        <button type="button" class="flex w-full flex-wrap items-baseline gap-x-2 gap-y-0.5 px-4 py-2 text-left text-xs hover:bg-slate-800/50" @click="emit('open', item)">
          <span class="whitespace-nowrap rounded px-1.5 py-0.5" :class="tone(item.kind)">{{ ATTENTION_LABEL[item.kind] || item.kind }}</span>
          <span class="font-mono text-slate-100">{{ item.title }}</span>
          <span class="text-slate-400">{{ item.detail }}</span>
          <span v-if="item.path" class="font-mono text-slate-500">{{ at(item.path, item.line) }}</span>
        </button>
      </li>
    </ul>
    <p v-if="props.total > props.items.length" class="border-t border-slate-800 px-4 py-2 text-xs text-slate-500">
      {{ props.total - props.items.length }} more; use the tabs below to see them all.
    </p>
  </section>
</template>
