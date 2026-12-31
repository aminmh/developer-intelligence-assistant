<script setup lang="ts">
/**
 * Whether the generated tests are worth keeping (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md,
 * clauses 12-22). The developer runs the tests and uploads the reports; nothing runs here.
 */
import { onMounted, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import MutationTesting, { type Mutation } from './MutationTesting.vue';
import { notable, OUTCOME, type Comparison } from './nextSteps';

type Report = { report_id: string; kind: string; role: string; label: string | null; created_at: string;
  counts?: Record<string, number>; rate?: number | null; score?: number | null };
type TestRow = { kind: string; name: string; verdict: string; base_runs: number; candidate: string | null; behavior_changed: boolean };
type CoverageRow = { file: string; changed: number | null; executable: number | null; covered: number | null; missed_lines: number[]; note?: string };
type Verification = { bundle: string; tests: TestRow[]; counts: Record<string, number>; runs: Record<string, number>;
  comparison: Comparison;
  mutation: Mutation | null;
  change_coverage: { rate: number | null; executable: number; covered: number; files: CoverageRow[]; not_in_report: number } | null;
  tests_to_run: Array<{ file: string; why: string[] }>; changed_files: number; reports: Report[]; notes: string[] };

const props = defineProps<{ projectId: string; checkId: string }>();
const emit = defineEmits<{ changed: [] }>();
const data = ref<Verification | null>(null);
const role = ref<'base' | 'candidate'>('base');
const busy = ref(false);
const error = ref('');
const VERDICT: Record<string, string> = {
  stable: 'Stable on base', passed_once: 'Passed once on base', flaky: 'Flaky on base', wrong_on_base: 'Fails on base (wrong test)',
  unverified: 'Not run yet',
};
const base = () => `/api/regression/projects/${encodeURIComponent(props.projectId)}/checks/${encodeURIComponent(props.checkId)}`;
const percent = (value: number | null | undefined) => (value === null || value === undefined ? '—' : `${Math.round(value * 100)}%`);

async function load() {
  error.value = '';
  try {
    const response = await makeRequest(`${base()}/verification`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Verification is unavailable.');
    data.value = body as Verification;
  } catch (cause: any) { error.value = cause.message; }
}
async function upload(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  busy.value = true; error.value = '';
  try {
    if (file.size > 10 * 1024 * 1024) throw new Error('Reports are limited to 10 MB.');
    const response = await makeRequest(`${base()}/reports`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: role.value, label: file.name.slice(0, 120), content: await file.text() }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'The report could not be uploaded.');
    await load();
    emit('changed');
  } catch (cause: any) { error.value = cause.message; } finally { busy.value = false; input.value = ''; }
}
async function remove(reportId: string) {
  busy.value = true;
  try {
    await makeRequest(`${base()}/reports/${encodeURIComponent(reportId)}`, { method: 'DELETE' });
    await load();
    emit('changed');
  } finally { busy.value = false; }
}
onMounted(load);
watch(() => props.checkId, load);
</script>

<template>
  <section class="rounded-xl border border-slate-800 p-4" aria-label="Verify the tests">
    <h4 class="text-sm font-semibold">Verify the tests</h4>
    <p class="mt-1 text-xs text-slate-500">
      Run the same tests on both versions and upload the reports your runner writes: JUnit XML for results, a coverage report from
      the changed version (Cobertura, Clover or lcov), and a mutation report (Stryker, Infection or mutmut). Any test counts: your
      own, or the ones you download above ({{ data?.bundle || 'RegressionCheck…' }}); run those on the base version twice to check stability.
    </p>
    <div class="mt-3 flex flex-wrap items-center gap-2 text-xs">
      <label>Ran on
        <select v-model="role" class="ml-1 rounded border border-slate-700 bg-slate-900 px-2 py-1">
          <option value="base">base version</option><option value="candidate">changed version</option>
        </select>
      </label>
      <input type="file" accept=".xml,.info,.json,.txt" :disabled="busy" class="text-xs" aria-label="Upload a report" @change="upload" />
    </div>
    <p v-if="error" class="mt-2 text-xs text-rose-300">{{ error }}</p>
    <template v-if="data">
      <ul v-if="data.notes.length" class="mt-3 list-disc pl-5 text-xs text-amber-200"><li v-for="note in data.notes" :key="note">{{ note }}</li></ul>
      <ul v-if="data.reports.length" class="mt-3 space-y-1 text-xs">
        <li v-for="report in data.reports" :key="report.report_id">
          <span class="text-slate-500">{{ report.role }}</span> {{ report.kind }} {{ report.label }}
          <span v-if="report.counts" class="text-slate-400">— {{ report.counts.passed }} passed, {{ (report.counts.failed || 0) + (report.counts.error || 0) }} failed</span>
          <span v-else-if="report.rate !== undefined" class="text-slate-400">— {{ percent(report.rate) }} of lines</span>
          <span v-else-if="report.score !== undefined" class="text-slate-400">— mutation score {{ percent(report.score) }}</span>
          <button type="button" class="ml-2 text-rose-300" :disabled="busy" @click="remove(report.report_id)">Delete</button>
        </li>
      </ul>
      <template v-if="data.tests.length">
        <p class="mt-3 text-xs text-slate-300">
          <span v-for="(count, verdict) in data.counts" :key="verdict" class="mr-3">{{ VERDICT[verdict] || verdict.replace(/_/g, ' ') }}: {{ count }}</span>
        </p>
        <div class="mt-2 overflow-x-auto">
          <table class="w-full min-w-[36rem] text-left text-xs">
            <thead class="text-slate-500"><tr><th class="py-1 pr-2">Test</th><th class="pr-2">On base</th><th>On the change</th></tr></thead>
            <tbody>
              <tr v-for="row in data.tests" :key="row.kind + row.name" class="border-t border-slate-800">
                <td class="py-1 pr-2 font-mono">{{ row.name }}</td>
                <td class="pr-2" :class="row.verdict === 'wrong_on_base' || row.verdict === 'flaky' ? 'text-rose-300' : ''">{{ VERDICT[row.verdict] }} ({{ row.base_runs }} run{{ row.base_runs === 1 ? '' : 's' }})</td>
                <td :class="row.behavior_changed ? 'text-rose-300' : 'text-slate-400'">{{ row.behavior_changed ? 'Fails: behavior changed' : row.candidate || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <template v-if="data.change_coverage">
        <h5 class="mt-4 text-xs font-semibold">Change coverage: {{ percent(data.change_coverage.rate) }} of {{ data.change_coverage.executable }} changed executable lines</h5>
        <ul class="mt-1 space-y-1 text-xs">
          <li v-for="row in data.change_coverage.files.filter((f) => f.executable === null || (f.covered ?? 0) < (f.executable ?? 0)).slice(0, 15)" :key="row.file">
            <span class="font-mono">{{ row.file }}</span>
            <span v-if="row.executable === null" class="text-slate-500"> — {{ row.note }}</span>
            <span v-else class="text-slate-400"> — {{ row.covered }}/{{ row.executable }} run; not run: lines {{ row.missed_lines.join(', ') }}</span>
          </li>
        </ul>
      </template>
      <template v-if="notable(data.comparison).length || data.comparison.counts.pass_pass">
        <h5 class="mt-4 text-xs font-semibold">The same tests on both versions</h5>
        <p class="mt-1 text-xs text-slate-400">{{ data.comparison.counts.pass_pass }} pass on both.</p>
        <ul v-if="notable(data.comparison).length" class="mt-1 space-y-1 text-xs">
          <li v-for="row in notable(data.comparison).slice(0, 50)" :key="`${row.owner} ${row.name}`" class="break-words">
            <span class="font-mono">{{ row.owner }} › {{ row.name }}</span>
            <span :class="['pass_fail', 'fail_pass'].includes(row.outcome) ? 'text-rose-300' : 'text-amber-200'"> — {{ OUTCOME[row.outcome] }}</span>
          </li>
        </ul>
        <p v-if="notable(data.comparison).length > 50 || data.comparison.more" class="mt-1 text-xs text-slate-500">Not every test is listed.</p>
      </template>
      <template v-if="data.tests_to_run.length">
        <h5 class="mt-4 text-xs font-semibold">Existing tests to run for this change ({{ data.tests_to_run.length }})</h5>
        <ul class="mt-1 space-y-1 text-xs"><li v-for="row in data.tests_to_run.slice(0, 30)" :key="row.file"><span class="font-mono">{{ row.file }}</span> <span class="text-slate-500">— {{ row.why.join('; ') }}</span></li></ul>
      </template>
      <MutationTesting :mutation="data.mutation" />
    </template>
  </section>
</template>
