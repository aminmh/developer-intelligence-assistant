<script setup lang="ts">
/**
 * What an uploaded mutation report says about the tests of a change, or how to get one
 * (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md, clause 18). The developer runs the tool; nothing runs here.
 */
import { computed } from 'vue';

export type Survivor = { file: string; line: number | null; mutator: string; replacement: string };
export type Mutation = { tool: string; role: string; score: number | null; totals: Record<string, number>;
  files: Array<{ file: string; killed: number; survived: number; no_coverage?: number }>; survivors: Survivor[]; survivors_note?: string;
  /** Missing when the change's lines could not be read, or nothing changed. */
  changed_lines?: { survivors: number; rows: Survivor[] } };

const props = defineProps<{ mutation: Mutation | null }>();
const TOOL: Record<string, string> = { 'mutation-testing-report-schema': 'Stryker', infection: 'Infection', mutmut: 'mutmut' };
const REPORTS = [
  { tool: 'Stryker', languages: 'JavaScript, TypeScript', how: 'npx stryker run --reporters json', file: 'reports/mutation/mutation.json' },
  { tool: 'Infection', languages: 'PHP', how: 'add "logs": {"json": "infection-log.json"} to infection.json5, then run vendor/bin/infection', file: 'infection-log.json' },
  { tool: 'mutmut', languages: 'Python', how: 'mutmut run, then mutmut export-cicd-stats', file: 'mutants/mutmut-cicd-stats.json' },
];
const percent = computed(() => (props.mutation?.score == null ? '—' : `${Math.round(props.mutation.score * 100)}%`));
// Line numbers of a run on the base version do not belong to the changed version, so they are not matched to the change.
const onChange = computed(() => (props.mutation?.role === 'candidate' && !props.mutation.survivors_note ? props.mutation.changed_lines ?? null : null));
const onChangeNote = computed(() => {
  const mutation = props.mutation;
  if (!mutation || onChange.value) return '';
  if (mutation.survivors_note) return 'mutmut reports totals only, so the surviving mutants cannot be listed.';
  if (mutation.role !== 'candidate') return 'This report is from the base version. Upload one from the changed version to see the surviving mutants on the lines you changed.';
  return 'The lines this change touched are not known, so the surviving mutants cannot be matched to them.';
});
const place = (row: Survivor) => (row.line === null ? row.file : `${row.file}:${row.line}`);
</script>

<template>
  <section class="mt-4 rounded-lg border border-slate-800 p-3 text-xs" aria-label="Mutation testing">
    <h5 class="text-sm font-semibold">Mutation testing<template v-if="mutation"> ({{ TOOL[mutation.tool] || mutation.tool }}): score {{ percent }}</template></h5>
    <p class="mt-1 text-slate-500">
      A mutation tool makes small changes to your code and runs your tests against each one. A change that no test notices is a
      surviving mutant: your tests run that line, but do not check what it does.
    </p>

    <template v-if="mutation">
      <p class="mt-2 text-slate-300">
        {{ mutation.totals.killed || 0 }} killed, {{ mutation.totals.survived || 0 }} survived<template v-if="mutation.totals.no_coverage">, {{ mutation.totals.no_coverage }} not reached by any test</template>.
      </p>
      <p v-if="onChangeNote" class="mt-2 text-amber-200">{{ onChangeNote }}</p>
      <template v-else-if="onChange">
        <h6 class="mt-3 font-semibold">Surviving mutants on the lines you changed ({{ onChange.survivors }})</h6>
        <p v-if="!onChange.survivors" class="mt-1 text-slate-400">None in this report.</p>
        <div v-else class="mt-1 overflow-x-auto">
          <table class="w-full min-w-[32rem] text-left">
            <thead class="text-slate-500"><tr><th class="py-1 pr-2">Line</th><th class="pr-2">Mutator</th><th>Changed to</th></tr></thead>
            <tbody>
              <tr v-for="(row, index) in onChange.rows" :key="index" class="border-t border-slate-800 align-top">
                <td class="py-1 pr-2 font-mono">{{ place(row) }}</td>
                <td class="pr-2">{{ row.mutator || '—' }}</td>
                <td class="break-all font-mono text-slate-400">{{ row.replacement || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="onChange.survivors > onChange.rows.length" class="mt-1 text-slate-500">The first {{ onChange.rows.length }} are shown.</p>
        <p v-if="mutation.survivors.length < (mutation.totals.survived || 0)" class="mt-1 text-slate-500">
          Only {{ mutation.survivors.length }} of the report's {{ mutation.totals.survived }} surviving mutants were kept, so there can be more on these lines.
        </p>
      </template>
      <template v-if="mutation.files.length">
        <h6 class="mt-3 font-semibold">Files with most surviving mutants</h6>
        <ul class="mt-1 space-y-1"><li v-for="row in mutation.files.slice(0, 10)" :key="row.file"><span class="font-mono">{{ row.file }}</span> — {{ row.survived }} survived, {{ row.killed }} killed</li></ul>
      </template>
    </template>

    <details class="mt-3" :open="!mutation">
      <summary class="cursor-pointer font-semibold">How to get a report</summary>
      <p class="mt-1 text-slate-500">Run the tool yourself on the changed version, choose <b>changed version</b> above, and upload its JSON file.</p>
      <ul class="mt-1 space-y-1">
        <li v-for="item in REPORTS" :key="item.tool"><b>{{ item.tool }}</b> <span class="text-slate-500">({{ item.languages }})</span>: {{ item.how }}. Upload <span class="font-mono">{{ item.file }}</span>.</li>
      </ul>
    </details>
  </section>
</template>
