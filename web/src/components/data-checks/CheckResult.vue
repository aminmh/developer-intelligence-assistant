<script setup lang="ts">
import { computed } from 'vue';
import { AlertTriangle, CircleCheck } from 'lucide-vue-next';
import { mayMissTheProblem, mayStillHappen, type CheckRun, type RunOutcome, type SavedCheck } from '../../utils/dataChecks';

// The counts come from the stored run. The sample rows come from this browser's own run and are kept nowhere else.
const props = defineProps<{ check: SavedCheck; run: CheckRun | null; outcome: RunOutcome | null }>();
const counts = computed(() => props.outcome ? props.outcome.counts : props.run);
const doubtful = computed(() => mayMissTheProblem(props.check, counts.value));
const samples = computed(() => props.outcome?.samples ?? []);
const columns = computed(() => {
  const [first] = samples.value;
  return first ? [...new Set([...Object.keys(first.key), ...Object.keys(first.values)])] : [];
});
const cell = (index: number, name: string) => {
  const { key, values } = samples.value[index];
  return name in values ? values[name] : key[name];
};
const when = (value: string) => new Date(value).toLocaleString();
</script>

<template>
  <div class="dc-result" role="status">
    <p v-if="outcome && outcome.status !== 'ok'" class="sc-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>{{ outcome.detail }}</span></p>
    <template v-if="counts">
      <p class="dc-count" :data-tone="counts.bad_rows ? 'bad' : doubtful ? 'warn' : 'ok'">
        <AlertTriangle v-if="counts.bad_rows || doubtful" aria-hidden="true" /><CircleCheck v-else aria-hidden="true" />
        <span v-if="counts.bad_rows"><b>{{ counts.bad_rows.toLocaleString() }}</b> of {{ counts.rows_checked.toLocaleString() }} rows are bad</span>
        <span v-else-if="counts.rows_checked">No bad rows in {{ counts.rows_checked.toLocaleString() }}</span>
        <span v-else>There were no rows to check</span>
      </p>
      <p v-if="doubtful" class="sc-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>This does not prove that the data is right. AI drafted this check, and a draft that misses the problem often finds no rows. Read again what makes a row bad, or try the check on a row you know is wrong.</span></p>
      <p v-if="run" class="sc-hint sc-m0">
        {{ run.environment }} · {{ run.database }} · {{ run.engine }} {{ run.engine_version }} · {{ when(run.ran_at) }}
        <template v-if="run.older_version"> · <b>ran with an older version of this check</b></template>
      </p>
      <p v-if="outcome?.detail && outcome.status === 'ok'" class="sc-hint sc-m0" data-tone="warn">{{ outcome.detail }}</p>
      <p v-if="run?.bad_rows && run.soft_deleted_parents !== null" class="sc-hint sc-m0">{{ run.missing_parents?.toLocaleString() }} point to a row that is gone, {{ run.soft_deleted_parents.toLocaleString() }} to a row marked as deleted.</p>
      <p v-if="run?.latest" class="sc-hint sc-m0">{{ check.definition.parameters.time_column }} of the bad rows: {{ run.earliest }} to {{ run.latest }}</p>
      <p v-if="run && mayStillHappen(run)" class="sc-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>The latest bad row changed within about a day of this run, so the bug that causes it may still be active. Fix the cause before you repair the data.</span></p>
    </template>
    <template v-if="samples.length">
      <div class="dc-samples" tabindex="0" role="region" aria-label="Sample of bad rows">
        <table>
          <thead><tr><th v-for="name in columns" :key="name" scope="col">{{ name }}</th></tr></thead>
          <tbody><tr v-for="(_, index) in samples" :key="index"><td v-for="name in columns" :key="name"><i v-if="cell(index, name) === null">empty</i><template v-else>{{ cell(index, name) }}</template></td></tr></tbody>
        </table>
      </div>
      <p class="sc-hint sc-m0">{{ samples.length < (counts?.bad_rows ?? 0) ? `The first ${samples.length} bad rows.` : 'All bad rows.' }} They are only in this browser tab and are never sent to Developer Assistant.</p>
    </template>
  </div>
</template>

<style scoped>
.dc-result { display: grid; gap: .5rem; min-width: 0; }
.dc-count { display: flex; align-items: center; gap: .5rem; margin: 0; font-size: .875rem; color: var(--shell-text); }
.dc-count svg { width: 1rem; height: 1rem; flex-shrink: 0; }
.dc-count[data-tone="bad"] svg { color: #fb7185; }
.dc-count[data-tone="warn"] svg { color: #fcd34d; }
.dc-count[data-tone="ok"] svg { color: #34d399; }
.dc-samples { max-height: 20rem; overflow: auto; border: 1px solid var(--shell-line); border-radius: .625rem; }
.dc-samples table { width: 100%; border-collapse: collapse; font-family: var(--font-mono); font-size: .75rem; }
.dc-samples :is(th, td) { padding: .375rem .625rem; border-bottom: 1px solid var(--shell-line); text-align: left; white-space: pre; max-width: 24rem; overflow: hidden; text-overflow: ellipsis; }
.dc-samples th { position: sticky; top: 0; background: var(--sc-solid); color: var(--shell-text-3); font-weight: 600; }
.dc-samples i { color: var(--shell-text-3); }
</style>
