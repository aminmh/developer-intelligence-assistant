<script setup lang="ts">
import './samples.css';
import { computed, onMounted, ref, shallowRef, watch } from 'vue';
import { AlertTriangle, Eye, FileDown, LoaderCircle, Play, Plus, X } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import type { RuntimeSchemaSource } from '../../types';
import { buildRepair, constantType, dataCheckRequest, emptyRepair, explainRepair, hasTimeZone, isMoment, MAX_REPAIR_ROWS, mayBeAWrongRule, previewRepair, REPAIR_LABELS, requestPackage,
  type CheckTable, type Constant, type PackageRecord, type RepairPackage, type RepairPreview, type RepairRule, type SavedCheck } from '../../utils/dataChecks';

// From the bad rows of one check to the files that repair them. Old and new values stay in this component.
const props = defineProps<{ projectId: string; check: SavedCheck; table: CheckTable | null; database: { source: RuntimeSchemaSource; name: string; engine: string }; checking: boolean }>();
const emit = defineEmits<{ close: []; recheck: [] }>();

const rules = ref<RepairRule[] | null>(null);
const history = ref<PackageRecord[]>([]);
const form = ref(emptyRepair(props.check.definition));
const preview = shallowRef<RepairPreview | null>(null);
const files = shallowRef<RepairPackage | null>(null);
const limit = ref('');
const cause = ref<'' | 'fixed' | 'not_fixed' | 'unknown'>('');
const revision = ref('');
const busy = ref('');
const problem = ref('');
const attempted = ref(false);

const { definition } = props.check;
const columns = computed(() => props.table?.columns ?? []);
const typeOf = (name: string) => columns.value.find(column => column.name === name)?.type ?? '';
const allowed = computed<Constant[]>(() => definition.kind === 'allowed_values' ? definition.parameters.values : []);
const built = computed(() => {
  try { return { repair: buildRepair(form.value, definition, props.table), problem: '' }; }
  catch (cause: any) { return { repair: null, problem: cause.message as string }; }
});
const summary = computed(() => preview.value?.result?.summary);
const left = computed(() => summary.value ? summary.value.bad_rows - summary.value.rows_to_change : 0);
const keys = computed(() => summary.value?.key.map((part: { name: string }) => part.name) ?? []);
// The larger of the last run and the preview: the rows can have changed in between.
const broken = computed(() => { const run = props.check.latest_run; return run ? { rows_checked: run.rows_checked, bad_rows: Math.max(run.bad_rows, summary.value?.bad_rows ?? 0) } : null; });
const zoned = computed(() => form.value.rule === 'set_value' && hasTimeZone(typeOf(form.value.column)));
const rows = computed(() => Number(limit.value));
const limitProblem = computed(() => !/^\d+$/.test(limit.value.trim()) || rows.value < 1 ? 'Enter a whole number of rows.'
  : rows.value > MAX_REPAIR_ROWS ? `At most ${MAX_REPAIR_ROWS.toLocaleString()} rows. Change the check and add a filter, so that the work is split.` : '');
const ready = computed(() => !limitProblem.value && cause.value && (cause.value !== 'fixed' || /^[A-Za-z0-9][A-Za-z0-9_./-]{0,127}$/.test(revision.value.trim())));

// Another rule needs another preview, and another answer about the cause needs other files.
let asked = 0;
watch(form, () => { asked++; preview.value = null; files.value = null; busy.value = ''; }, { deep: true });
watch([limit, cause, revision], () => { files.value = null; });

async function run(label: string, action: (current: () => boolean) => Promise<void>) {
  if (busy.value) return;
  const started = ++asked;
  const current = () => started === asked;
  busy.value = label; problem.value = '';
  try { await action(current); }
  catch (cause: any) { if (current()) problem.value = cause?.message || 'The repair could not be prepared.'; }
  finally { if (current()) busy.value = ''; }
}
onMounted(() => run('Loading…', async current => {
  const answer = await dataCheckRequest<{ repair_rules: RepairRule[]; repairs: PackageRecord[] }>(makeRequest, props.projectId, `/checks/${props.check.check_id}`);
  if (!current()) return;
  rules.value = answer.repair_rules; history.value = answer.repairs;
}));
function show() {
  attempted.value = true;
  const { repair } = built.value;
  if (!repair) return;
  void run('Calculating the new values…', async current => {
    const answer = await previewRepair(makeRequest, props.projectId, props.check, repair, props.database.source, props.database.name);
    if (!current()) return;
    preview.value = answer; files.value = null;
    limit.value = String(Math.max(1, answer.result?.summary.rows_to_change ?? 1));
  });
}
function build() {
  const { repair } = built.value, signed = preview.value?.result;
  if (!repair || !signed || !ready.value) return;
  void run('Writing the files…', async current => {
    const answer = await requestPackage(makeRequest, props.projectId, props.check, repair, signed, rows.value, cause.value as 'fixed', revision.value.trim());
    if (!current()) return;
    files.value = answer; history.value = [answer.repair, ...history.value];
    save(answer);
  });
}
function save({ archive }: RepairPackage) {
  const bytes = Uint8Array.from(atob(archive.base64), char => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }));
  Object.assign(document.createElement('a'), { href: url, download: archive.name }).click();
  URL.revokeObjectURL(url);
}
</script>

<template>
  <section class="dc-form" aria-label="Repair the bad rows">
    <div class="sc-row dc-wide"><b>Repair</b><button type="button" class="sc-btn sc-btn-sm sc-btn-icon sc-push" aria-label="Close the repair" @click="emit('close')"><X aria-hidden="true" /></button></div>
    <p class="sc-hint sc-m0">Developer Assistant writes SQL files for you to review and run. It never changes the database itself.</p>

    <p v-if="broken && mayBeAWrongRule(broken)" class="sc-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><span><b>Is the rule right?</b> {{ broken.bad_rows.toLocaleString() }} of {{ broken.rows_checked.toLocaleString() }} rows break it. That many can also mean that the rule is wrong and the data is not. Look at some of these rows, and ask someone who knows the rule, before you repair them.</span></p>

    <template v-if="rules && !rules.length">
      <p class="dc-words">Which of the repeated rows is the right one cannot be calculated, so there is no repair for this check.</p>
      <p class="sc-hint sc-m0">Use “Download query” to list these rows, and look for the right one in a backup, an audit table, the logs or another system.</p>
    </template>

    <template v-else-if="rules">
      <div class="dc-line">
        <label class="dc-field">What should happen?
          <select v-model="form.rule" class="sc-input"><option disabled value="">Choose a repair</option><option v-for="rule in rules" :key="rule" :value="rule">{{ REPAIR_LABELS[rule] }}</option></select>
        </label>
        <label v-if="definition.columns.length > 1" class="dc-field">Column to change
          <select v-model="form.column" class="sc-input"><option disabled value="">Choose a column</option><option v-for="name in definition.columns" :key="name" :value="name">{{ name }}</option></select>
        </label>
        <label v-if="form.rule === 'set_value'" class="dc-field">New value{{ definition.kind === 'orphan' ? ` (an existing ${definition.parameters.target_columns[0]} of ${definition.parameters.target_table})` : '' }}
          <input v-model="form.value" class="sc-input" :placeholder="isMoment(typeOf(form.column)) ? '2026-12-31' : ''" />
        </label>
        <label v-if="form.rule === 'set_column'" class="dc-field">Take the value from
          <select v-model="form.source" class="sc-input"><option disabled value="">Choose a column</option><option v-for="item in columns.filter(column => column.name !== form.column)" :key="item.name" :value="item.name">{{ item.name }} · {{ item.type }}</option></select>
        </label>
      </div>
      <fieldset v-if="form.rule === 'map_values'" class="dc-group">
        <legend>Type each wrong value and choose the right one. Other wrong values stay as they are.</legend>
        <div v-for="(pair, index) in form.mapping" :key="index" class="dc-line">
          <input v-model="pair.from" class="sc-input" aria-label="Wrong value" placeholder="wrong value" />
          <span class="sc-hint sc-m0">becomes</span>
          <select v-model="pair.to" class="sc-input" aria-label="Right value"><option disabled value="">right value</option><option v-for="(value, position) in allowed" :key="position" :value="String(position)">{{ value.value }}</option></select>
          <button v-if="form.mapping.length > 1" type="button" class="sc-btn sc-btn-icon" aria-label="Remove this value" @click="form.mapping.splice(index, 1)"><X aria-hidden="true" /></button>
        </div>
        <button type="button" class="sc-btn sc-btn-sm dc-add" @click="form.mapping.push({ from: '', to: '' })"><Plus aria-hidden="true" />Value</button>
      </fieldset>
      <p v-if="zoned && constantType(typeOf(form.column)) !== 'text'" class="sc-hint sc-m0">The date is read in the time zone of the database session. The preview shows the result.</p>
      <p class="dc-words" aria-live="polite" :data-problem="attempted && !!built.problem">{{ built.repair ? explainRepair(built.repair, definition) : built.problem }}</p>
      <button type="button" class="sc-btn" :data-variant="preview ? undefined : 'primary'" :disabled="!!busy" @click="show"><LoaderCircle v-if="busy" class="sc-spin" aria-hidden="true" /><Eye v-else aria-hidden="true" />Preview new values</button>
    </template>

    <p v-if="busy" role="status" class="sc-hint sc-m0">{{ busy }}</p>
    <div v-if="problem" role="alert" class="sc-banner" data-tone="bad"><AlertTriangle aria-hidden="true" /><span>{{ problem }}</span></div>
    <div v-if="preview && preview.status !== 'ok'" class="sc-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>{{ preview.detail }}</span></div>

    <template v-if="preview && summary">
      <p class="dc-words"><b>{{ summary.rows_to_change.toLocaleString() }}</b> of {{ summary.bad_rows.toLocaleString() }} bad rows would change in {{ database.name }} ({{ database.source.environment }}).</p>
      <p v-if="left" class="sc-hint sc-m0" data-tone="warn">{{ left.toLocaleString() }} bad {{ left === 1 ? 'row stays as it is' : 'rows stay as they are' }}: this repair has no value there, or its value would be wrong too or not fit the column. Look for the right values in a backup, an audit table, the logs or another system. “Download query” lists the bad rows.</p>
      <template v-if="preview.samples.length">
        <div class="dc-samples" tabindex="0" role="region" aria-label="Old and new values">
          <table>
            <thead><tr><th v-for="name in keys" :key="name" scope="col">{{ name }}</th><th scope="col">{{ summary.column.name }} now</th><th scope="col">after the repair</th></tr></thead>
            <tbody><tr v-for="(row, index) in preview.samples" :key="index"><td v-for="name in keys" :key="name">{{ row.key[name] }}</td><td><i v-if="row.old === null">empty</i><template v-else>{{ row.old }}</template></td><td><i v-if="row.new === null">empty</i><b v-else>{{ row.new }}</b></td></tr></tbody>
          </table>
        </div>
        <p class="sc-hint sc-m0">{{ preview.samples.length < summary.rows_to_change ? `The first ${preview.samples.length} rows.` : 'All rows that change.' }} They are only in this browser tab and are never sent to Developer Assistant.</p>
      </template>

      <template v-if="summary.rows_to_change">
        <div class="sc-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><div class="dc-warnings">
          <p>The update skips the application: model hooks, caches and search indexes do not notice it.</p>
          <p v-if="preview.update.triggers.length">It fires {{ preview.update.triggers.length === 1 ? 'this trigger' : 'these triggers' }}: <b>{{ preview.update.triggers.join(', ') }}</b>. An undo fires {{ preview.update.triggers.length === 1 ? 'it' : 'them' }} again and does not take back what {{ preview.update.triggers.length === 1 ? 'it' : 'they' }} did.</p>
          <p v-else-if="!preview.update.triggers_known">The database account cannot see triggers, so check yourself whether this table has any.</p>
          <p v-if="summary.on_update.length">The files keep <b>{{ summary.on_update.join(', ') }}</b> as it is, so a program that looks for changed rows by time does not notice the repair.</p>
          <p v-if="!summary.references_known">The database account cannot see whether tables of other databases refer to this column. A foreign key with ON UPDATE would change those tables too, and an undo might not restore them. Ask someone with full access first.</p>
          <p v-if="summary.time_zone">The result depends on the time zone {{ summary.time_zone }}. The files say how to set it.</p>
        </div></div>

        <div class="dc-line">
          <label class="dc-field">Change at most this many rows<input v-model="limit" class="sc-input" :disabled="!!busy" inputmode="numeric" aria-describedby="dc-limit-hint" /></label>
          <label class="dc-field">Is the cause fixed?
            <select v-model="cause" class="sc-input" :disabled="!!busy"><option disabled value="">Choose an answer</option><option value="fixed">Yes, it is fixed</option><option value="not_fixed">No, not yet</option><option value="unknown">I do not know</option></select>
          </label>
          <label v-if="cause === 'fixed'" class="dc-field">In which commit or release?<input v-model="revision" class="sc-input" :disabled="!!busy" placeholder="4f2a9c1 or v1.9.0" /></label>
        </div>
        <p v-if="limitProblem" class="sc-hint sc-m0" data-tone="bad">{{ limitProblem }}</p>
        <p id="dc-limit-hint" class="sc-hint sc-m0">If there are more rows, the files change nothing. For another environment, such as production, run the file of this check’s “Download query” there first, and enter a number that fits its count.</p>
        <p v-if="cause === 'not_fixed' || cause === 'unknown'" class="sc-hint sc-m0" data-tone="warn">New bad rows can appear after the repair. The guide in the package will say so too.</p>
        <button type="button" class="sc-btn" data-variant="primary" :disabled="!!busy || !ready" @click="build"><FileDown aria-hidden="true" />Download repair files</button>
      </template>
    </template>

    <template v-if="files">
      <p class="dc-words" role="status">Downloaded {{ files.archive.name }}. Start with <code>00_README.md</code>.</p>
      <details v-for="file in files.files" :key="file.name" class="dc-file"><summary>{{ file.name }}</summary><pre tabindex="0">{{ file.content }}</pre></details>
      <div class="sc-row">
        <button type="button" class="sc-btn sc-btn-sm" @click="save(files)"><FileDown aria-hidden="true" />Download again</button>
        <button type="button" class="sc-btn sc-btn-sm" :disabled="checking" @click="emit('recheck')"><Play aria-hidden="true" />I applied it here: run the check again</button>
      </div>
    </template>
    <details v-if="history.length" class="dc-file"><summary>{{ history.length }} earlier {{ history.length === 1 ? 'download' : 'downloads' }}</summary>
      <p v-for="item in history" :key="item.repair_id" class="sc-hint">{{ new Date(item.downloaded_at).toLocaleString() }} · {{ item.downloaded_by }} · {{ REPAIR_LABELS[item.rule] }} · {{ item.column_name }} · at most {{ item.row_limit.toLocaleString() }} rows · {{ item.repair_table }}</p>
    </details>
  </section>
</template>

<style scoped>
.dc-warnings { display: grid; gap: .25rem; }
.dc-warnings p { margin: 0; }
.dc-file { width: 100%; min-width: 0; font-size: .8rem; }
.dc-file summary { cursor: pointer; font-family: var(--font-mono); color: var(--shell-text-2); }
.dc-file pre { max-height: 20rem; overflow: auto; margin: .375rem 0 0; padding: .625rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: var(--sc-code); font-size: .75rem; white-space: pre-wrap; overflow-wrap: anywhere; }
code { font-family: var(--font-mono); }
</style>
