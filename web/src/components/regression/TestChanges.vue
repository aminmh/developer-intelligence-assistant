<script setup lang="ts">
/**
 * Weakened tests in the pair (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, clauses 5-16).
 * Findings come from comparing parsed tests, never from a model. This panel only shows them: a person accepts
 * them in the release gate, in the browser.
 */
import { computed } from 'vue';
import { SIGNAL_LABEL, needsAcceptance } from './testChanges';
import { useTestChanges } from './useTestChanges';

const props = defineProps<{ projectId: string; checkId: string }>();
const { data, error } = useTestChanges(props);
const held = computed(() => (data.value?.findings || []).filter(needsAcceptance));
const advisory = computed(() => (data.value?.findings || []).filter((row) => !needsAcceptance(row)));
</script>

<template>
  <section class="mt-6 rounded-xl border border-slate-800 p-4" aria-label="Test changes">
    <h4 class="text-sm font-semibold">Test changes</h4>
    <p class="mt-1 text-xs text-slate-500">
      Tests compared between the two versions: removed, skipped or focused tests, fewer or looser assertions, rewritten expected values,
      new mocks of changed code, rewritten snapshots, coverage exclusions and lowered thresholds. Findings that need a person's
      acceptance hold the release gate until someone accepts them there.
    </p>
    <p v-if="error" class="mt-2 text-xs text-rose-300">{{ error }}</p>
    <template v-if="data">
      <p v-if="data.state !== 'done'" class="mt-2 text-xs text-amber-200">{{ data.reason }}</p>
      <template v-else>
        <p class="mt-2 text-xs text-slate-300">
          <span v-if="data.tests">{{ data.tests.base }} tests on base, {{ data.tests.candidate }} on the change. </span>
          <span v-if="!data.findings.length">No weakened tests found.</span>
          <span v-for="(count, signal) in data.counts" :key="signal" class="mr-3">{{ SIGNAL_LABEL[signal] || signal }}: {{ count }}</span>
        </p>
        <template v-for="group in [{ title: 'Needs acceptance in the release gate', rows: held }, { title: 'For review', rows: advisory }]" :key="group.title">
          <template v-if="group.rows.length">
            <h5 class="mt-4 text-xs font-semibold">{{ group.title }} ({{ group.rows.length }})</h5>
            <div class="mt-1 overflow-x-auto">
              <table class="w-full min-w-[36rem] text-left text-xs">
                <thead class="text-slate-500"><tr><th class="py-1 pr-2">Change</th><th class="pr-2">Test</th><th class="pr-2">Before</th><th>After</th></tr></thead>
                <tbody>
                  <tr v-for="row in group.rows" :key="row.id" class="border-t border-slate-800 align-top">
                    <td class="py-1 pr-2">
                      <span :class="needsAcceptance(row) ? 'text-rose-300' : 'text-amber-200'">{{ SIGNAL_LABEL[row.signal] || row.signal }}</span>
                      <span class="block text-slate-500">{{ row.confidence }}</span>
                    </td>
                    <td class="pr-2">
                      <span class="font-mono">{{ row.test_id || '—' }}</span>
                      <span class="block font-mono text-slate-500">{{ row.file }}:{{ row.line }}</span>
                      <span v-if="row.reaches.length" class="block text-slate-500">reaches {{ row.reaches.slice(0, 3).join(', ') }}</span>
                      <span v-if="row.behavior_changed" class="block text-rose-300">behavior changed{{ row.behavior_routes?.length ? `: ${row.behavior_routes.join(', ')}` : '' }}</span>
                      <span v-if="row.other_side" class="block text-slate-400">other side: {{ row.other_side.operation }} {{ (row.other_side.components || []).join(', ') }}</span>
                    </td>
                    <td class="pr-2 font-mono text-slate-400">{{ row.before }}</td>
                    <td class="font-mono">{{ row.after }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </template>
        <template v-if="data.gaps.length">
          <h5 class="mt-4 text-xs font-semibold">Not compared ({{ data.gaps.length }})</h5>
          <ul class="mt-1 space-y-1 text-xs text-slate-400">
            <li v-for="gap in data.gaps" :key="gap.language + gap.file"><span class="font-mono">{{ gap.file || gap.language }}</span> — {{ gap.reason }}</li>
          </ul>
        </template>
      </template>
    </template>
  </section>
</template>
