<script setup lang="ts">
/** What people add: requests from everyone, goals, constraints and capacity from operators, and the model switch for admins. */
import { AlertTriangle, CalendarRange, Gauge, Lightbulb, Sparkles, Target, Trash2 } from 'lucide-vue-next';
import { computed, reactive, ref } from 'vue';
import ToggleCard from '../ToggleCard.vue';
import { PRIORITIES, canOperate, day, messageOf, plural, type Call, type Overview } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const emit = defineEmits<{ (event: 'reload'): void }>();
const operator = computed(() => canOperate(props.overview.role));
const goals = computed(() => props.overview.goals.filter((row) => row.kind === 'goal'));
const wish = reactive({ title: '', detail: '' });
const goal = reactive({ kind: 'goal', title: '', importance: 'medium' });
const capacity = reactive({ label: '', days: '' as number | '', starts_on: '', ends_on: '' });
const REQUEST_STATUSES = { open: 'Open', done: 'Done', declined: 'Declined' };
const error = ref('');
const busy = ref(false);

async function send(path: string, method: string, body?: unknown, done?: () => void) {
  if (busy.value) return;
  busy.value = true; error.value = '';
  try { await props.call(path, method, body); done?.(); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; }
  emit('reload');
}
const change = (id: string, field: string, target: EventTarget | null) => send(`/requests/${id}`, 'PATCH', { [field]: (target as HTMLInputElement).value || null });
const addWish = () => send('/requests', 'POST', { ...wish }, () => Object.assign(wish, { title: '', detail: '' }));
const addGoal = () => send('/goals', 'POST', { ...goal }, () => { goal.title = ''; });
const addCapacity = () => send('/capacity', 'POST', { ...capacity, days: Number(capacity.days) }, () => Object.assign(capacity, { label: '', days: '' }));
</script>

<template>
  <div class="pl-stack">
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <section class="rt-card" aria-labelledby="pl-requests"><h2 id="pl-requests" class="rt-sec-title"><Lightbulb aria-hidden="true" />Requests and ideas</h2>
      <form class="pl-form" @submit.prevent="addWish"><label class="cq-field pl-grow">What should the project do?<input v-model.trim="wish.title" class="cq-input" maxlength="200" required /></label>
        <label class="cq-field pl-grow">Details (optional)<input v-model.trim="wish.detail" class="cq-input" maxlength="2000" /></label>
        <button type="submit" class="rt-btn" :disabled="busy || !wish.title">Add request</button></form>
      <p v-if="!overview.requests.length" class="rt-hint">No requests yet. Everyone in this project can add one.</p>
      <ul v-else class="pl-plain"><li v-for="row in overview.requests" :key="row.request_id" class="pl-line" :data-out="row.status !== 'open'">
        <span class="pl-grow">{{ row.title }}<span v-if="row.detail" class="rt-hint rt-block">{{ row.detail }}</span><span class="rt-hint rt-block">{{ row.created_by }} · {{ day(row.created_at) }}<template v-if="row.jira_key"> · {{ row.jira_key }}</template></span></span>
        <template v-if="operator">
          <select class="cq-input pl-pick" :value="row.goal_id ?? ''" :aria-label="`Goal of ${row.title}`" @change="change(row.request_id, 'goal_id', $event.target)"><option value="">No goal</option><option v-for="one in goals" :key="one.goal_id" :value="one.goal_id">{{ one.title }}</option></select>
          <select class="cq-input pl-pick" :value="row.priority ?? ''" :aria-label="`Priority of ${row.title}`" @change="change(row.request_id, 'priority', $event.target)"><option value="">No priority</option><option v-for="(label, value) in PRIORITIES" :key="value" :value="value">{{ label }}</option></select>
          <input class="cq-input pl-pick" type="date" :value="row.due_on ?? ''" :aria-label="`Due date of ${row.title}`" @change="change(row.request_id, 'due_on', $event.target)" />
          <input class="cq-input pl-tiny" :value="row.size ?? ''" placeholder="M, 3d" :aria-label="`Size of ${row.title}: XS to XL, days such as 3d, or points such as 5p`" @change="change(row.request_id, 'size', $event.target)" />
          <select class="cq-input pl-pick" :value="row.status" :aria-label="`Status of ${row.title}`" @change="change(row.request_id, 'status', $event.target)"><option v-for="(label, value) in REQUEST_STATUSES" :key="value" :value="value">{{ label }}</option></select>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Delete ${row.title}`" @click="send(`/requests/${row.request_id}`, 'DELETE')"><Trash2 aria-hidden="true" /></button></template>
        <span v-else class="rt-tag">{{ REQUEST_STATUSES[row.status as keyof typeof REQUEST_STATUSES] }}</span></li></ul></section>

    <section class="rt-card" aria-labelledby="pl-goals"><h2 id="pl-goals" class="rt-sec-title"><Target aria-hidden="true" />Goals and constraints</h2>
      <p class="rt-hint">Goals give the tasks that serve them points. Constraints, such as a freeze or a budget, don't change the order: the written reasons name a task that breaks one.</p>
      <form v-if="operator" class="pl-form" @submit.prevent="addGoal"><label class="cq-field">Kind<select v-model="goal.kind" class="cq-input"><option value="goal">Goal</option><option value="constraint">Constraint</option></select></label>
        <label class="cq-field pl-grow">Text<input v-model.trim="goal.title" class="cq-input" maxlength="200" required /></label>
        <label v-if="goal.kind === 'goal'" class="cq-field">Importance<select v-model="goal.importance" class="cq-input"><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select></label>
        <button type="submit" class="rt-btn" :disabled="busy || !goal.title">Add</button></form>
      <ul class="pl-plain"><li v-for="row in overview.goals" :key="row.goal_id" class="pl-line"><span class="rt-tag">{{ row.kind === 'goal' ? 'Goal' : 'Constraint' }}</span><span class="pl-grow">{{ row.title }}</span>
        <template v-if="row.kind === 'goal'"><select v-if="operator" class="cq-input pl-pick" :value="row.importance" :aria-label="`Importance of ${row.title}`"
          @change="send(`/goals/${row.goal_id}`, 'PUT', { kind: row.kind, title: row.title, detail: row.detail, importance: ($event.target as HTMLSelectElement).value })"><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select>
          <span v-else class="rt-tag">{{ PRIORITIES[row.importance] }}</span></template>
        <button v-if="operator" type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Delete ${row.title}`" @click="send(`/goals/${row.goal_id}`, 'DELETE')"><Trash2 aria-hidden="true" /></button></li></ul></section>

    <section class="rt-card" aria-labelledby="pl-capacity"><h2 id="pl-capacity" class="rt-sec-title"><CalendarRange aria-hidden="true" />Team capacity</h2>
      <p class="rt-hint">Working days available, for the team or per person. DIA uses the next two weeks to mark what fits. Everyone in this project sees these entries.</p>
      <form v-if="operator" class="pl-form" @submit.prevent="addCapacity"><label class="cq-field pl-grow">Who<input v-model.trim="capacity.label" class="cq-input" maxlength="120" placeholder="Team" required /></label>
        <label class="cq-field">Working days<input v-model="capacity.days" class="cq-input pl-tiny" type="number" min="0.5" max="1000" step="0.5" required /></label>
        <label class="cq-field">From<input v-model="capacity.starts_on" class="cq-input" type="date" required /></label><label class="cq-field">Until<input v-model="capacity.ends_on" class="cq-input" type="date" required /></label>
        <button type="submit" class="rt-btn" :disabled="busy">Add</button></form>
      <ul class="pl-plain"><li v-for="row in overview.capacity" :key="row.capacity_id" class="pl-line"><span class="pl-grow">{{ row.label }}</span><span class="rt-hint rt-m0">{{ plural(row.days, 'day') }}, {{ row.starts_on }} to {{ row.ends_on }}</span>
        <button v-if="operator" type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Delete the capacity of ${row.label}`" @click="send(`/capacity/${row.capacity_id}`, 'DELETE')"><Trash2 aria-hidden="true" /></button></li></ul></section>

    <section class="rt-card" aria-labelledby="pl-velocity"><h2 id="pl-velocity" class="rt-sec-title"><Gauge aria-hidden="true" />Velocity</h2>
      <p class="rt-hint">When this is on, DIA works out from Jira how much each person on the team usually finishes, as a range. Operators see it while they assign tasks, and each person sees their own under My work. It is computed when needed, never stored, and never sent to the external model.
        Check first whether your team has to agree to this or be told about it.</p>
      <ToggleCard v-if="overview.role === 'admin'" :model-value="overview.velocity_enabled" label="Use each person's velocity" :disabled="busy" @update:model-value="send('/settings', 'PUT', { velocity_enabled: $event })" />
      <p v-else class="rt-note">{{ overview.velocity_enabled ? 'On' : 'Off' }}. A project admin can change this.</p></section>

    <section class="rt-card" aria-labelledby="pl-model"><h2 id="pl-model" class="rt-sec-title"><Sparkles aria-hidden="true" />External model</h2>
      <p class="rt-hint">When this is on, task titles and descriptions, goals, constraints and the total number of available days go to the external model, which writes the reasons. For Jira issues at the top of the list, DIA reads the description for that one request and doesn't keep it. The text of a file goes only when an operator asks for it during an import.
        DIA removes secrets, e-mail addresses, and names it knows from the owner and capacity fields. Other names in free text can still be sent. Without this, the ranking works the same, without written reasons.</p>
      <ToggleCard v-if="overview.role === 'admin'" :model-value="overview.model.consent" label="Send planning data to the external model" :disabled="busy" @update:model-value="send('/settings', 'PUT', { model_consent: $event })" />
      <p v-else class="rt-note">{{ overview.model.consent ? 'On' : 'Off' }}. A project admin can change this.</p>
      <p v-if="overview.model.consent && !overview.model.configured" class="rt-note" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>No external model is set in Settings yet.</span></p></section>
  </div>
</template>
