<script setup lang="ts">
import { Plus, X } from 'lucide-vue-next';
import { constantType, emptyCondition, OPERATORS, type CheckTable, type Condition } from '../../utils/dataChecks';

// Conditions on one row, all of which must hold.
const rows = defineModel<Condition[]>({ required: true });
const props = defineProps<{ table: CheckTable; legend: string; addLabel: string; required?: boolean }>();
const placeholder = (name: string) => ({ date: '2026-12-31', datetime: '2026-12-31 18:00', boolean: 'true or false', integer: '0', decimal: '0.00', text: 'value' })[
  constantType(props.table.columns.find(column => column.name === name)?.type ?? '')];
</script>

<template>
  <fieldset class="dc-group">
    <legend>{{ legend }}</legend>
    <div v-for="(row, index) in rows" :key="index" class="dc-line">
      <span v-if="index" class="sc-hint sc-m0">and</span>
      <select v-model="row.column" class="sc-input" aria-label="Column"><option disabled value="">Column</option><option v-for="column in table.columns" :key="column.name" :value="column.name">{{ column.name }}</option></select>
      <select v-model="row.op" class="sc-input" aria-label="Comparison"><option v-for="item in OPERATORS" :key="item.op" :value="item.op">{{ item.label }}</option></select>
      <input v-if="!row.op.startsWith('is_')" v-model="row.value" class="sc-input" aria-label="Value" :placeholder="placeholder(row.column)" />
      <button v-if="!required || rows.length > 1" type="button" class="sc-btn sc-btn-icon" aria-label="Remove condition" @click="rows.splice(index, 1)"><X aria-hidden="true" /></button>
    </div>
    <button type="button" class="sc-btn sc-btn-sm dc-add" @click="rows.push(emptyCondition())"><Plus aria-hidden="true" />{{ addLabel }}</button>
  </fieldset>
</template>
