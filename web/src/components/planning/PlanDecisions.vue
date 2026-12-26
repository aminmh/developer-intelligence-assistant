<script setup lang="ts">
/** Who decided what, why, and on which list. */
import { AlertTriangle } from 'lucide-vue-next';
import { onMounted, ref } from 'vue';
import { ACTIONS, messageOf, type Call, type Decision } from './planningView';

const props = defineProps<{ call: Call }>();
const rows = ref<Decision[] | null>(null);
const error = ref('');
onMounted(async () => { try { rows.value = (await props.call<{ decisions: Decision[] }>('/decisions')).decisions; } catch (cause) { error.value = messageOf(cause); } });
</script>

<template>
  <section class="rt-card" aria-labelledby="pl-decisions"><h2 id="pl-decisions" class="rt-sec-title">Decisions</h2>
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-else-if="!rows" class="rt-hint" role="status">Loading…</p>
    <p v-else-if="!rows.length" class="rt-hint">No decisions yet. Accepting, rejecting or moving a task on the list is recorded here.</p>
    <div v-else class="pl-scroll"><table class="pl-table pl-items"><thead><tr><th scope="col">When</th><th scope="col">Who</th><th scope="col">Decision</th><th scope="col">Task</th><th scope="col">Why</th><th scope="col">List</th></tr></thead>
      <tbody><tr v-for="row in rows" :key="row.decision_id"><td>{{ row.at.slice(0, 16).replace('T', ' ') }}</td><td>{{ row.actor }}</td><td>{{ ACTIONS[row.action] }}</td><td>{{ row.title }}</td><td>{{ row.reason }}</td>
        <td :title="`Inputs ${row.inputs_hash}`">{{ row.version ? `Version ${row.version}` : '' }}</td></tr></tbody></table></div>
    <p v-if="rows && rows.length >= 200" class="rt-hint">The newest 200 decisions are shown.</p></section>
</template>
