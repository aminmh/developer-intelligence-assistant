<script setup lang="ts">
/** The stored roadmaps with their tasks, and the import. */
import { AlertTriangle, FileUp, Trash2 } from 'lucide-vue-next';
import { computed, ref } from 'vue';
import ConfirmModal from '../ConfirmModal.vue';
import PlanImport from './PlanImport.vue';
import PlanJira from './PlanJira.vue';
import PlanRepositories from './PlanRepositories.vue';
import { PRIORITIES, STATUSES, canOperate, day, messageOf, plural, type Call, type Item, type Overview, type Roadmap } from './planningView';

const props = defineProps<{ overview: Overview; call: Call; readOnly?: boolean }>();
const emit = defineEmits<{ (event: 'reload'): void }>();
const operator = computed(() => !props.readOnly && canOperate(props.overview.role));
/** Jira's state stays readable; its changes feed the roadmap, so they follow it. */
const jiraOverview = computed<Overview>(() => (props.readOnly ? { ...props.overview, role: 'viewer' } : props.overview));
const goals = computed(() => props.overview.goals.filter((row) => row.kind === 'goal'));
/** What is being imported: a new roadmap, a newer version of one, or nothing. */
const importing = ref<'new' | Roadmap | null>(null);
const removing = ref<Roadmap | null>(null);
const error = ref('');
const busy = ref(false);

async function change(item: Item, field: string, target: EventTarget | null) {
  error.value = '';
  try { await props.call(`/items/${item.item_id}`, 'PATCH', { [field]: (target as HTMLInputElement).value || null }); } catch (cause) { error.value = messageOf(cause); }
  emit('reload');
}
async function remove() {
  busy.value = true; error.value = '';
  try { await props.call(`/roadmaps/${removing.value!.roadmap_id}`, 'DELETE'); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; removing.value = null; }
  emit('reload');
}
const saved = () => { importing.value = null; emit('reload'); };
</script>

<template>
  <div class="pl-stack">
    <PlanImport v-if="importing" :key="importing === 'new' ? 'new' : importing.roadmap_id" :call="call" :roadmap="importing === 'new' ? null : importing" @saved="saved" @close="importing = null" />
    <div v-else-if="operator && overview.roadmaps.length" class="rt-bar"><span class="pl-grow rt-hint rt-m0">Upload a newer file to a roadmap to see what changed before you save it.</span>
      <button type="button" class="rt-btn" @click="importing = 'new'"><FileUp aria-hidden="true" />Import another roadmap</button></div>
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <div v-if="!overview.roadmaps.length && !importing" class="rt-empty"><div class="rt-empty-icon"><FileUp aria-hidden="true" /></div><h2>No roadmap yet</h2>
      <p>{{ operator ? 'Import a spreadsheet, document or Markdown file. You check what DIA read before anything is saved.' : readOnly ? 'This install shows roadmaps and does not import them.' : 'An operator of this project can import one.' }}</p>
      <div v-if="operator" class="rt-empty-actions"><button type="button" class="rt-btn" data-variant="primary" @click="importing = 'new'">Import a roadmap</button></div></div>

    <section v-for="roadmap in overview.roadmaps" :key="roadmap.roadmap_id" class="rt-card" :aria-label="roadmap.name">
      <div class="rt-sec-head"><h2 class="rt-sec-title">{{ roadmap.name }}</h2>
        <span class="rt-hint rt-m0">Version {{ roadmap.version }} · {{ plural(roadmap.items.length, 'task') }} · {{ roadmap.filename }} · {{ day(roadmap.imported_at) }} by {{ roadmap.imported_by }}</span>
        <span v-if="operator" class="rt-actions rt-push"><button type="button" class="rt-btn rt-btn-sm" @click="importing = roadmap"><FileUp aria-hidden="true" />New version</button>
          <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :aria-label="`Delete ${roadmap.name}`" @click="removing = roadmap"><Trash2 aria-hidden="true" /></button></span></div>
      <p v-if="operator" class="rt-hint">Changes you make here are replaced when you import a newer version of the file.</p>
      <div class="pl-scroll"><table class="pl-table pl-items"><thead><tr><th scope="col">Task</th><th scope="col">Status</th><th scope="col">Due</th><th scope="col">Size</th><th scope="col">Priority</th><th scope="col">Goal</th><th scope="col">Jira</th></tr></thead>
        <tbody><tr v-for="item in roadmap.items" :key="item.item_id" :data-out="item.status === 'done' || item.status === 'dropped'">
          <td>{{ item.title }}<span v-if="item.section" class="rt-hint rt-block">{{ item.section }}</span></td>
          <template v-if="operator">
            <td><select class="cq-input" :value="item.status" :aria-label="`Status of ${item.title}`" @change="change(item, 'status', $event.target)"><option v-for="(label, value) in STATUSES" :key="value" :value="value">{{ label }}</option></select></td>
            <td><input class="cq-input" type="date" :value="item.due_on ?? ''" :aria-label="`Due date of ${item.title}`" @change="change(item, 'due_on', $event.target)" /></td>
            <td><input class="cq-input pl-tiny" :value="item.size ?? ''" placeholder="M, 3d" :aria-label="`Size of ${item.title}: XS to XL, days such as 3d, or points such as 5p`" @change="change(item, 'size', $event.target)" /></td>
            <td><select class="cq-input" :value="item.priority ?? ''" :aria-label="`Priority of ${item.title}`" @change="change(item, 'priority', $event.target)"><option value="">None</option><option v-for="(label, value) in PRIORITIES" :key="value" :value="value">{{ label }}</option></select></td>
            <td><select class="cq-input" :value="item.goal_id ?? ''" :aria-label="`Goal of ${item.title}`" @change="change(item, 'goal_id', $event.target)"><option value="">None</option><option v-for="goal in goals" :key="goal.goal_id" :value="goal.goal_id">{{ goal.title }}</option></select></td></template>
          <template v-else><td>{{ STATUSES[item.status] }}</td><td>{{ item.due_on }}</td><td>{{ item.size }}</td><td>{{ PRIORITIES[item.priority ?? ''] }}</td><td>{{ item.goal }}</td></template>
          <td>{{ item.jira_key }}</td></tr></tbody></table></div>
    </section>
    <PlanJira :overview="jiraOverview" :call="call" @reload="emit('reload')" />
    <PlanRepositories :overview="overview" :call="call" @reload="emit('reload')" />
    <ConfirmModal :show="!!removing" title="Delete this roadmap?" :message="`${removing?.name} and its ${plural(removing?.items.length ?? 0, 'task')} are removed from Planning. Past decisions stay.`" :busy="busy" @confirm="remove" @cancel="removing = null" />
  </div>
</template>
