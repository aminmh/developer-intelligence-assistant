<script setup lang="ts">
/**
 * What the uploaded evidence says about a check and what is left to do, in order, with who does it
 * (@.archcore/test-bootstrapper/test-readiness.spec.md). Nothing runs here.
 */
import { ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { RESULT, STATE, stepTab, type CheckResult, type NextStep } from './nextSteps';
import type { Tab } from './regressionView';

const props = defineProps<{ checkUrl: string; version: number }>();
const emit = defineEmits<{ open: [tab: Tab] }>();
const data = ref<{ result: CheckResult; reasons: string[]; next_steps: NextStep[] } | null>(null);
const error = ref('');

async function load() {
  const url = props.checkUrl;
  error.value = '';
  try {
    const response = await makeRequest(`${url}/verification`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'The next steps are unavailable.');
    if (url === props.checkUrl) data.value = body;      // another check may have been opened meanwhile
  } catch (cause: any) { if (url === props.checkUrl) { data.value = null; error.value = cause.message; } }
}
watch(() => props.checkUrl, () => { data.value = null; });
watch(() => [props.checkUrl, props.version], load, { immediate: true });
</script>

<template>
  <section class="mt-4 rounded-xl border border-slate-800 p-4" aria-label="Result and next steps">
    <p v-if="error" class="text-xs text-rose-300" role="alert">{{ error }}</p>
    <p v-else-if="!data" class="text-xs text-slate-400" role="status">Reading the test evidence…</p>
    <template v-else>
      <h4 class="text-sm font-semibold">Result:
        <span :class="data.result === 'behavior_changed' ? 'text-rose-300' : data.result === 'not_verified' ? 'text-amber-200' : 'text-emerald-300'">{{ RESULT[data.result].label }}</span>
      </h4>
      <p class="mt-1 text-xs text-slate-400">{{ RESULT[data.result].text }}</p>
      <details v-if="data.reasons.length" class="mt-2 text-xs">
        <summary class="cursor-pointer text-slate-300">What is not verified ({{ data.reasons.length }})</summary>
        <ul class="mt-1 list-disc space-y-1 pl-5 text-slate-400"><li v-for="reason in data.reasons" :key="reason">{{ reason }}</li></ul>
      </details>
      <h5 class="mt-4 text-xs font-semibold">Next steps</h5>
      <ol class="mt-1 divide-y divide-slate-800 text-xs">
        <li v-for="step in data.next_steps" :key="step.kind" class="flex flex-wrap items-start gap-x-3 gap-y-1 py-2">
          <span class="w-16 shrink-0 font-medium" :class="step.state === 'done' ? 'text-emerald-300' : step.state === 'todo' ? 'text-amber-200' : 'text-slate-400'">{{ STATE[step.state] }}</span>
          <div class="min-w-0 flex-1 basis-60">
            <p class="font-medium text-slate-200">{{ step.title }} <span class="font-normal text-slate-500">· {{ step.who === 'agent' ? 'your coding agent, or you' : 'you' }}</span></p>
            <p class="mt-0.5 break-words text-slate-400">{{ step.detail }}</p>
          </div>
          <button type="button" class="min-h-9 shrink-0 rounded-lg border border-slate-700 px-3" :aria-label="`Open: ${step.title}`" @click="emit('open', stepTab(step.kind))">Open</button>
        </li>
      </ol>
    </template>
  </section>
</template>
