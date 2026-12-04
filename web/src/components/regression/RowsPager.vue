<script setup lang="ts">
/** Page controls under a paged regression table (@.archcore/regression/regression-report-triage.spec.md clause 14). */
const props = defineProps<{ page: number; pages: number; total: number; pageSize: number; loading: boolean }>();
const emit = defineEmits<{ go: [page: number] }>();
const n = (value: number) => value.toLocaleString('en-US');
</script>

<template>
  <div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
    <span role="status">
      <template v-if="props.total">{{ n(props.page * props.pageSize + 1) }}–{{ n(Math.min(props.total, (props.page + 1) * props.pageSize)) }} of {{ n(props.total) }}</template>
      <template v-else>No rows match.</template>
      <span v-if="props.loading" class="ml-2 text-slate-500">Loading…</span>
    </span>
    <span v-if="props.pages > 1" class="flex items-center gap-1">
      <button type="button" class="min-h-8 rounded border border-slate-700 px-2 disabled:opacity-40" :disabled="props.page === 0" @click="emit('go', props.page - 1)">Previous</button>
      <span class="px-1">Page {{ props.page + 1 }} of {{ n(props.pages) }}</span>
      <button type="button" class="min-h-8 rounded border border-slate-700 px-2 disabled:opacity-40" :disabled="props.page >= props.pages - 1" @click="emit('go', props.page + 1)">Next</button>
    </span>
  </div>
</template>
