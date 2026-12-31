<script setup lang="ts">
/**
 * Replay & tests tab: how to start both versions, replay, other replayed requests that differ,
 * characterization tests, and the reports that show whether they hold. Replay itself is unchanged (@.archcore/regression/regression-check.spec.md 10-21).
 */
import { ref, toRef } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import ReplayPanel from './ReplayPanel.vue';
import RowsPager from './RowsPager.vue';
import VerificationPanel from './VerificationPanel.vue';
import { at, show, type Difference } from './regressionView';
import { useRegressionRows } from './useRegressionRows';
import { useModules } from '../../composables/useModules';

const modules = useModules();

type ChecklistItem = { kind: string; name: string; detail: string; file: string; line: number | null };
type OtherRequest = { method: string; path: string; equal: boolean | null; differences: Difference[] };

const props = defineProps<{ projectId: string; checkId: string; checkUrl: string; checklist: ChecklistItem[] }>();
const emit = defineEmits<{ reportChanged: []; evidenceChanged: [] }>();
const others = useRegressionRows<OtherRequest>(toRef(props, 'checkUrl'), 'other_requests', { pageSize: 20 });
const downloading = ref(false);
const error = ref('');

async function downloadTests() {
  downloading.value = true; error.value = '';
  try {
    const response = await makeRequest(`${props.checkUrl}/tests?format=zip`, { method: 'POST' });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === 'string' ? body.detail : 'Tests could not be generated.');
    }
    const url = URL.createObjectURL(await response.blob());
    Object.assign(document.createElement('a'), { href: url, download: `regression-tests-${props.checkId}.zip` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (cause: any) { error.value = cause.message; } finally { downloading.value = false; }
}
function changed() { emit('reportChanged'); void others.load(); }
</script>

<template>
  <div class="space-y-5">
    <details v-if="props.checklist.length" class="rounded-lg border border-slate-800 p-3 text-xs">
      <summary class="cursor-pointer text-sm font-semibold">How to start both versions</summary>
      <p class="mt-2 text-slate-500">The app never runs your project. Start the base and candidate versions yourself; these steps come from the project's files.</p>
      <ul class="mt-2 space-y-1">
        <li v-for="item in props.checklist" :key="item.kind + item.name"><span class="text-slate-500">{{ item.kind }}</span> <span class="font-mono">{{ item.name }}</span> — {{ item.detail }} <span v-if="item.file" class="text-slate-500">({{ at(item.file, item.line) }})</span></li>
      </ul>
    </details>

    <ReplayPanel :project-id="props.projectId" :check-id="props.checkId" @report-changed="changed" />

    <section v-if="others.total.value" class="rounded-xl border border-slate-800 p-4" aria-label="Other replayed requests">
      <h4 class="text-sm font-semibold">Other replayed requests ({{ others.total.value }})</h4>
      <p class="mt-1 text-xs text-slate-500">Requests outside the changed routes. Those that differ are in the attention list too.</p>
      <ul class="mt-2 space-y-1 text-xs">
        <li v-for="row in others.rows.value" :key="row.method + row.path">
          <span class="font-mono">{{ row.method }} {{ row.path }}</span>
          <span v-if="row.equal" class="ml-2 text-emerald-300">same</span>
          <span v-for="diff in row.differences.slice(0, 3)" :key="diff.where + diff.path" class="ml-2 font-mono text-slate-400">{{ diff.where }} {{ diff.path }}: {{ show(diff.base) }} → <span class="text-rose-200">{{ show(diff.candidate) }}</span></span>
        </li>
      </ul>
      <RowsPager :page="others.page.value" :pages="others.pages.value" :total="others.total.value" :page-size="others.pageSize" :loading="others.loading.value" @go="others.go" />
    </section>

    <section class="rounded-xl border border-slate-800 p-4" aria-label="Characterization tests">
      <h4 class="text-sm font-semibold">Characterization tests</h4>
      <p class="mt-1 text-xs text-slate-500">
        Tests that pin what the base version returned in the recorded baseline, written for this project's test runner, plus a request
        file replay can import. Run them on the base version first (they must pass), then on the changed version, and upload the reports under Verify the tests.
        Tests for changed code without a route are written by the model and must be reviewed.
      </p>
      <p class="mt-1 text-xs text-amber-200">The files contain the recorded requests and responses. Do not commit them if the recording holds real users' data.</p>
      <p v-if="error" class="mt-2 text-xs text-rose-300" role="alert">{{ error }}</p>
      <button type="button" class="mt-3 min-h-10 rounded-lg border border-slate-700 px-4 text-sm disabled:opacity-50" :disabled="downloading" @click="downloadTests">
        {{ downloading ? 'Writing tests…' : 'Download tests (ZIP)' }}
      </button>
    </section>

    <VerificationPanel v-if="modules.on('test-checks')" :project-id="props.projectId" :check-id="props.checkId" @changed="emit('evidenceChanged')" />
  </div>
</template>
