<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Plus, X } from 'lucide-vue-next';
import CheckConditions from './CheckConditions.vue';
import { buildDefinition, emptyForm, emptyTerm, explainCheck, formFrom, isMoment, isNumber, KIND_LABELS, tableKey,
  type CheckKind, type CheckTable, type Definition, type Term } from '../../utils/dataChecks';

const props = defineProps<{ table: CheckTable; tables: CheckTable[]; engine: string; initial: Definition | null; busy: boolean }>();
const emit = defineEmits<{ save: [definition: Definition]; cancel: [] }>();

const form = ref((props.initial && formFrom(props.initial, props.table, props.tables, props.engine)) || emptyForm('orphan', props.table));
const kind = computed({ get: () => form.value.kind, set: (value: CheckKind) => {
  form.value = { ...emptyForm(value, props.table), timeColumn: form.value.timeColumn, filter: form.value.filter };
} });
const built = computed(() => {
  try { return { definition: buildDefinition(form.value, props.table, props.tables, props.engine), problem: '' }; }
  catch (cause: any) { return { definition: null, problem: cause.message as string }; }
});
const attempted = ref(false);
const numeric = computed(() => props.table.columns.filter(column => isNumber(column.type)));
// Column types of an imported schema can be anything, so an empty list falls back to every column.
const columnChoices = computed(() => ['range', 'aggregate_match'].includes(kind.value) && numeric.value.length ? numeric.value : props.table.columns);
const moments = computed(() => props.table.columns.filter(column => isMoment(column.type)));
const byKey = (key: string) => props.tables.find(table => tableKey(table) === key);
const label = (table: CheckTable) => props.engine === 'postgresql' && table.namespace ? `${table.namespace}.${table.name}` : table.name;
const target = computed(() => byKey(form.value.target));
const enumValues = computed(() => props.table.enums[form.value.columns[0]] ?? []);
const COLUMN_LABELS: Record<CheckKind, string[]> = { orphan: ['Column'], allowed_values: ['Column'], required_when: ['Column that must be filled in'],
  order: ['Must come first', 'Must come after it'], range: ['Column'], aggregate_match: ['Column with the stored total'], duplicate: ['Column that must not repeat'] };
const columnLabel = (index: number) => COLUMN_LABELS[kind.value][index] ?? 'together with';
const several = computed(() => kind.value === 'duplicate' || kind.value === 'orphan');

function addColumn() { form.value.columns.push(''); if (kind.value === 'orphan') form.value.targetColumns.push(''); }
function removeColumn(index: number) { form.value.columns.splice(index, 1); form.value.targetColumns.splice(index, 1); }
watch(() => form.value.target, () => {
  form.value.softDelete = '';
  form.value.targetColumns = form.value.columns.map((_, index) => target.value?.primaryKey[index] ?? '');
});
function chooseChild(term: Term) {
  Object.assign(term, { column: '', times: '', childColumn: '' });
}
function save() {
  attempted.value = true;
  if (built.value.definition) emit('save', built.value.definition);
}
</script>

<template>
  <form class="dc-form" :aria-label="initial ? 'Change check' : 'New check'" @submit.prevent="save">
    <label class="dc-field">What is wrong with a bad row?
      <select v-model="kind" class="sc-input"><option v-for="(text, id) in KIND_LABELS" :key="id" :value="id">{{ text }}</option></select>
    </label>

    <div v-for="(_, index) in form.columns" :key="index" class="dc-line">
      <label class="dc-field">{{ columnLabel(index) }}
        <select v-model="form.columns[index]" class="sc-input"><option disabled value="">Choose a column</option><option v-for="column in columnChoices" :key="column.name" :value="column.name">{{ column.name }} · {{ column.type }}</option></select>
      </label>
      <button v-if="several && index" type="button" class="sc-btn sc-btn-icon" aria-label="Remove column" @click="removeColumn(index)"><X aria-hidden="true" /></button>
    </div>
    <button v-if="several" type="button" class="sc-btn sc-btn-sm dc-add" @click="addColumn"><Plus aria-hidden="true" />Column</button>

    <template v-if="kind === 'orphan'">
      <div class="dc-line">
        <label class="dc-field">Points to table
          <select v-model="form.target" class="sc-input"><option disabled value="">Choose a table</option><option v-for="item in tables" :key="tableKey(item)" :value="tableKey(item)">{{ label(item) }}</option></select>
        </label>
        <template v-if="target">
          <label v-for="(_, index) in form.targetColumns" :key="index" class="dc-field">Matches {{ form.columns[index] || 'column' }}
            <select v-model="form.targetColumns[index]" class="sc-input"><option disabled value="">Choose a column</option><option v-for="column in target.columns" :key="column.name" :value="column.name">{{ column.name }}</option></select>
          </label>
          <label class="dc-field">Deleted when filled in (optional)
            <select v-model="form.softDelete" class="sc-input"><option value="">Rows are really deleted</option><option v-for="column in target.columns" :key="column.name" :value="column.name">{{ column.name }}</option></select>
          </label>
        </template>
      </div>
    </template>

    <label v-else-if="kind === 'allowed_values'" class="dc-field dc-wide">Allowed values, one per line
      <textarea v-model="form.values" class="sc-input dc-values" rows="4" spellcheck="false"></textarea>
      <button v-if="enumValues.length" type="button" class="sc-btn sc-btn-sm dc-add" @click="form.values = enumValues.join('\n')">Use the values of the column's type</button>
    </label>

    <CheckConditions v-else-if="kind === 'required_when'" v-model="form.condition" :table="table" legend="It must be filled in when" add-label="Condition" required />

    <div v-else-if="kind === 'range'" class="dc-line">
      <label class="dc-field">Smallest allowed<input v-model="form.minimum" class="sc-input" inputmode="decimal" placeholder="none" /></label>
      <label class="dc-field">Largest allowed<input v-model="form.maximum" class="sc-input" inputmode="decimal" placeholder="none" /></label>
    </div>

    <template v-else-if="kind === 'aggregate_match'">
      <fieldset class="dc-group">
        <legend>It should be equal to</legend>
        <div v-for="(term, index) in form.terms" :key="index" class="dc-line dc-term">
          <select v-model="term.sign" class="sc-input" aria-label="Add or subtract"><option value="+">+</option><option value="-">−</option></select>
          <select v-model="term.source" class="sc-input" aria-label="Calculation" @change="term.column = ''"><option value="sum">sum of</option><option value="count">number of</option><option value="min">smallest</option><option value="max">largest</option><option value="column">column of this table</option></select>
          <select v-if="term.source === 'column'" v-model="term.column" class="sc-input" aria-label="Column of this table"><option disabled value="">Column</option><option v-for="column in columnChoices" :key="column.name" :value="column.name">{{ column.name }}</option></select>
          <template v-else>
            <select v-model="term.child" class="sc-input" aria-label="Table to calculate over" @change="chooseChild(term)"><option disabled value="">Rows of table</option><option v-for="item in tables" :key="tableKey(item)" :value="tableKey(item)">{{ label(item) }}</option></select>
            <template v-if="byKey(term.child)">
              <template v-if="term.source !== 'count'">
                <select v-model="term.column" class="sc-input" aria-label="Column to calculate with"><option disabled value="">Column</option><option v-for="column in byKey(term.child)!.columns" :key="column.name" :value="column.name">{{ column.name }}</option></select>
                <select v-model="term.times" class="sc-input" aria-label="Multiply by"><option value="">not multiplied</option><option v-for="column in byKey(term.child)!.columns" :key="column.name" :value="column.name">× {{ column.name }}</option></select>
              </template>
              <span class="sc-hint sc-m0">where</span>
              <select v-model="term.childColumn" class="sc-input" :aria-label="`Column of ${byKey(term.child)!.name} that points to this table`"><option disabled value="">{{ byKey(term.child)!.name }} column</option><option v-for="column in byKey(term.child)!.columns" :key="column.name" :value="column.name">{{ column.name }}</option></select>
              <span class="sc-hint sc-m0">=</span>
              <select v-model="term.parentColumn" class="sc-input" :aria-label="`Matching column of ${table.name}`"><option disabled value="">{{ table.name }} column</option><option v-for="column in table.columns" :key="column.name" :value="column.name">{{ column.name }}</option></select>
            </template>
          </template>
          <button v-if="form.terms.length > 1" type="button" class="sc-btn sc-btn-icon" aria-label="Remove part" @click="form.terms.splice(index, 1)"><X aria-hidden="true" /></button>
        </div>
        <button type="button" class="sc-btn sc-btn-sm dc-add" @click="form.terms.push({ ...emptyTerm(), parentColumn: table.primaryKey[0] ?? '' })"><Plus aria-hidden="true" />Part</button>
      </fieldset>
      <label class="dc-field">Ignore differences up to<input v-model="form.tolerance" class="sc-input" inputmode="decimal" /></label>
    </template>

    <CheckConditions v-model="form.filter" :table="table" legend="Check only some rows (optional)" add-label="Filter" />
    <label class="dc-field">Column that says when a row was created or changed (optional)
      <select v-model="form.timeColumn" class="sc-input"><option value="">None</option><option v-for="column in moments" :key="column.name" :value="column.name">{{ column.name }}</option></select>
    </label>

    <p class="dc-words" aria-live="polite" :data-problem="attempted && !!built.problem"><template v-if="built.definition">{{ explainCheck(built.definition) }}</template><template v-else>{{ built.problem }}</template></p>
    <div class="sc-row">
      <button type="submit" class="sc-btn" data-variant="primary" :disabled="busy">Save and confirm</button>
      <button type="button" class="sc-btn" :disabled="busy" @click="emit('cancel')">Cancel</button>
    </div>
  </form>
</template>

<style>
/* Shared with the condition rows, which are their own component. */
.dc-form { display: grid; gap: .875rem; justify-items: start; padding: .875rem; border: 1px solid var(--shell-line-strong); border-radius: .75rem; background: var(--sc-sunken); }
.dc-field { display: grid; gap: .35rem; min-width: 0; max-width: 100%; font-size: .8rem; color: var(--shell-text-2); }
.dc-wide { width: 100%; }
.dc-line { display: flex; flex-wrap: wrap; align-items: end; gap: .5rem; max-width: 100%; }
.dc-line > .sc-hint { align-self: center; }
.dc-line :is(select, input).sc-input, .dc-field > .sc-input { max-width: 100%; }
.dc-group { display: grid; gap: .5rem; justify-items: start; min-width: 0; max-width: 100%; margin: 0; padding: 0; border: 0; }
.dc-group > legend { margin-bottom: .35rem; padding: 0; font-size: .8rem; color: var(--shell-text-2); }
.dc-add { justify-self: start; }
textarea.dc-values { width: 100%; height: auto; padding: .5rem .625rem; resize: vertical; }
.dc-term { padding-bottom: .5rem; border-bottom: 1px dashed var(--shell-line); }
.dc-words { margin: 0; font-size: .8125rem; line-height: 1.55; color: var(--shell-text); }
.dc-words[data-problem="true"] { color: #fb7185; }
</style>
