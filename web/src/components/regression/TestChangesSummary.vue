<script setup lang="ts">
/** One line about weakened tests on the Regression check tab; the Tests tab shows them. */
import { computed } from 'vue';
import { needsAcceptance, testChangesSentence } from './testChanges';
import { useTestChanges } from './useTestChanges';

const props = defineProps<{ projectId: string; checkId: string }>();
defineEmits<{ open: [] }>();
const { data, error } = useTestChanges(props);
const held = computed(() => data.value?.state === 'done' && data.value.findings.some(needsAcceptance));
</script>

<template>
  <div class="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-slate-800 px-4 py-3 text-sm" aria-label="Tests in this change" role="group">
    <span class="mr-auto min-w-0" :class="held ? 'text-rose-300' : 'text-slate-300'">
      Tests: {{ error || (data ? testChangesSentence(data) : 'loading…') }}
    </span>
    <button type="button" class="min-h-9 rounded-lg border border-slate-700 px-3 text-xs" @click="$emit('open')">Open the Tests tab</button>
  </div>
</template>
