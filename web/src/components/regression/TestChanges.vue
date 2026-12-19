<script setup lang="ts">
/**
 * Weakened tests in the pair (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, clauses 5-16).
 * Findings come from comparing parsed tests, never from a model. This panel only shows them: a person accepts
 * them in the release gate, in the browser.
 */
import { computed, onMounted, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';

type Finding = { id: string; signal: string; confidence: 'confirmed' | 'probable'; file: string; test_id: string; line: number;
  before: string; after: string; reaches: string[]; behavior_changed: boolean; behavior_routes?: string[]; runner?: string;
  other_side?: { project_id?: string; revision_id?: string; operation?: string; components?: string[]; pages?: string[] } | null };
type Gap = { language: string; file: string; reason: string };
type Section = { state: string; reason?: string; findings: Finding[]; gaps: Gap[]; counts: Record<string, number>;
  tests?: { base: number; candidate: number } };

const props = defineProps<{ projectId: string; checkId: string }>();
const data = ref<Section | null>(null);
const error = ref('');

const SIGNAL: Record<string, string> = {
  test_removed: 'Test removed', test_skipped: 'Test skipped', test_focused: 'Test focused (others stop running)',
  assertions_dropped: 'Assertions dropped', assertion_loosened: 'Assertion loosened', threshold_lowered: 'Threshold lowered',
  expectation_changed: 'Expected value rewritten', mock_added: 'Mock of changed code', snapshot_rewritten: 'Snapshot rewritten',
  coverage_excluded: 'Excluded from coverage', mock_drift: 'Mock differs from the back end',
};
// Mirrors release/gate.py test_integrity_effect: which findings wait for a person in the release gate.
const CERTAIN = new Set(['test_removed', 'test_skipped', 'test_focused', 'assertions_dropped', 'assertion_loosened', 'threshold_lowered']);
const needsAcceptance = (row: Finding) => CERTAIN.has(row.signal)
  || (row.signal === 'mock_drift' && row.confidence === 'confirmed')
  || (row.signal === 'expectation_changed' && (row.behavior_changed || row.confidence === 'confirmed'));
const held = computed(() => (data.value?.findings || []).filter(needsAcceptance));
const advisory = computed(() => (data.value?.findings || []).filter((row) => !needsAcceptance(row)));

async function load() {
  error.value = '';
  try {
    const response = await makeRequest(`/api/regression/projects/${encodeURIComponent(props.projectId)}/checks/${encodeURIComponent(props.checkId)}/test-changes`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Test changes are unavailable.');
    data.value = body as Section;
  } catch (cause: any) { error.value = cause.message; }
}
onMounted(load);
watch(() => props.checkId, load);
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
          <span v-for="(count, signal) in data.counts" :key="signal" class="mr-3">{{ SIGNAL[signal] || signal }}: {{ count }}</span>
        </p>
        <template v-for="group in [{ title: 'Needs acceptance in the release gate', rows: held }, { title: 'For review', rows: advisory }]" :key="group.title">
          <template v-if="group.rows.length">
            <h5 class="mt-4 text-xs font-semibold">{{ group.title }} ({{ group.rows.length }})</h5>
            <table class="mt-1 w-full text-left text-xs">
              <thead class="text-slate-500"><tr><th class="py-1 pr-2">Change</th><th class="pr-2">Test</th><th class="pr-2">Before</th><th>After</th></tr></thead>
              <tbody>
                <tr v-for="row in group.rows" :key="row.id" class="border-t border-slate-800 align-top">
                  <td class="py-1 pr-2">
                    <span :class="needsAcceptance(row) ? 'text-rose-300' : 'text-amber-200'">{{ SIGNAL[row.signal] || row.signal }}</span>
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
