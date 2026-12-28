<script setup lang="ts">
/** Operators: who belongs to the team, who could take each open Jira issue, and a review step before Jira changes. */
import { useModules } from '../../composables/useModules';
import { AlertTriangle, CheckCircle2, GitMerge, Info, Send, Users, XCircle } from 'lucide-vue-next';
import { computed, onMounted, reactive, ref } from 'vue';
import ConfirmModal from '../ConfirmModal.vue';
import { confirmed, messageOf, plural, when, type Assignments, type Call, type NextTasks, type Overview, type Person } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const modules = useModules();
const team = ref<Person[] | null>(null);
const found = ref<Assignments | null>(null);
const next = ref<NextTasks | null>(null);
const picks = reactive<Record<string, string>>({});
const results = ref<Record<string, { state: string; note: string }>>({});
const reviewing = ref(false);
const busy = ref(false);
const error = ref('');
const chosen = computed(() => (found.value ? confirmed(found.value.rows, picks) : []));
const nameOf = (id: string) => found.value?.people.find((row) => row.person_id === id)?.display ?? '';
const review = computed(() => `DIA assigns ${plural(chosen.value.length, 'issue')} in Jira: ${chosen.value.map((row) => `${row.issue_key} to ${nameOf(row.person_id)}`).join(', ')}. An issue that someone took in the meantime is skipped. Jira shows the change under the shared account.`);
const reasons = (key: string) => found.value?.rows.find((row) => row.issue_key === key)?.options.find((row) => row.person_id === picks[key])?.reasons ?? [];
const TONES: Record<string, string> = { assigned: 'ok', skipped: 'warn', failed: 'bad' };

async function run(work: () => Promise<unknown>) {
  if (busy.value) return;
  busy.value = true; error.value = '';
  try { await work(); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; }
}
async function suggest() {
  found.value = await props.call<Assignments>('/assignments');
  for (const key of Object.keys(picks)) delete picks[key];
  for (const row of found.value.rows) picks[row.issue_key] = row.person_id ?? '';
}
const load = () => run(async () => { team.value = (await props.call<{ team: Person[] }>('/team')).team; await suggest(); next.value = await props.call<NextTasks>('/next-tasks'); });
const change = (id: string, wanted: Partial<Person> & { link?: string }) => run(async () => { team.value = (await props.call<{ team: Person[] }>(`/team/${id}`, 'PATCH', wanted)).team; await suggest(); });
const write = () => run(async () => {
  reviewing.value = false;
  const answer = await props.call<{ results: { issue_key: string; state: string; note: string }[] }>('/assignments', 'POST', { rows: chosen.value });
  results.value = Object.fromEntries(answer.results.map((row) => [row.issue_key, row]));
  await suggest();
});
const other = (id: string, key: string) => run(async () => { next.value = await props.call<NextTasks>(`/next-tasks/${id}`, 'PUT', { issue_key: key }); });
const withdraw = (id: string) => run(async () => { await props.call(`/next-tasks/${id}`, 'DELETE'); next.value = await props.call<NextTasks>('/next-tasks'); });
const author = (id: string, person: string) => run(async () => { if (person) next.value = await props.call<NextTasks>(`/merges/${id}/author`, 'PUT', { person_id: person === 'nobody' ? null : person }); });
onMounted(load);
</script>

<template>
  <div class="pl-stack">
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span class="rt-banner-text">{{ error }}</span><button type="button" class="rt-btn rt-btn-sm" @click="load">Try again</button></p>
    <p v-if="!overview.jira" class="rt-hint">Tasks are assigned in Jira. A project admin can connect it under Roadmap.</p>
    <template v-else>
      <section class="rt-card" aria-labelledby="pl-assign"><div class="rt-sec-head"><h2 id="pl-assign" class="rt-sec-title"><Send aria-hidden="true" />Who takes what</h2>
          <button type="button" class="rt-btn rt-push" data-variant="primary" :disabled="busy || !chosen.length" @click="reviewing = true">Review and assign ({{ chosen.length }})</button></div>
        <p class="rt-hint">Open, unassigned Jira issues from the recommendation, in its order. DIA suggests someone who has room and knows the area. You decide, and nothing changes in Jira before you confirm.</p>
        <p v-if="found?.missing" class="rt-note"><Info aria-hidden="true" /><span>{{ found.missing }}</span></p>
        <p v-else-if="found && !found.rows.length" class="rt-hint">Every ready issue on the list has someone already.</p>
        <p v-if="found && !found.velocity" class="rt-note"><Info aria-hidden="true" /><span>Velocity is off, so DIA looks at open issues and availability only. <template v-if="modules.shown('planning/inputs')">A project admin can switch it on under Inputs.</template></span></p>
        <p v-if="found && !found.commits_known" class="rt-note"><Info aria-hidden="true" /><span>No Git history is stored for this project, so past work comes from Jira only.</span></p>
        <ul class="pl-plain" aria-label="Results"><li v-for="(row, key) in results" :key="key" class="rt-note" :data-tone="TONES[row.state]" role="status"><component :is="row.state === 'assigned' ? CheckCircle2 : row.state === 'failed' ? XCircle : Info" aria-hidden="true" /><span><b>{{ key }}</b>: {{ row.note }}</span></li></ul>
        <ul class="pl-plain"><li v-for="row in found?.rows ?? []" :key="row.issue_key" class="pl-line">
          <span class="pl-grow"><a class="rt-link" :href="row.jira_url" target="_blank" rel="noopener noreferrer">{{ row.issue_key }}</a> {{ row.title }}
            <span class="rt-hint rt-block">{{ [row.size, row.due_on && `due ${row.due_on}`].filter(Boolean).join(' · ') }}</span>
            <span v-for="text in reasons(row.issue_key)" :key="text" class="rt-hint rt-block">{{ text }}</span><span v-if="!picks[row.issue_key] && row.note" class="rt-hint rt-block">{{ row.note }}</span></span>
          <select v-model="picks[row.issue_key]" class="cq-input pl-pick" :aria-label="`Person for ${row.issue_key}`"><option value="">Nobody</option>
            <optgroup v-if="row.options.length" label="Best matches"><option v-for="one in row.options" :key="one.person_id" :value="one.person_id">{{ one.display }}{{ one.fits ? '' : ' (no room)' }}</option></optgroup>
            <optgroup v-if="found!.people.length > row.options.length" label="Others"><option v-for="one in found!.people.filter((person) => !row.options.some((option) => option.person_id === person.person_id))" :key="one.person_id" :value="one.person_id">{{ one.display }}</option></optgroup></select></li></ul>
        <p v-if="found && found.total > found.rows.length" class="rt-hint">The first {{ found.rows.length }} of {{ found.total }} are shown.</p></section>

      <section v-if="next && (next.open.length || next.unmatched.length)" class="rt-card" aria-labelledby="pl-merges"><h2 id="pl-merges" class="rt-sec-title"><GitMerge aria-hidden="true" />Suggested after a merge</h2>
        <p class="rt-hint">Each person sees their own suggestion under My work and decides there.</p>
        <ul class="pl-plain"><li v-for="row in next.open" :key="row.next_id" class="pl-line"><span class="pl-grow">{{ row.person }}: <a class="rt-link" :href="row.options[0].url" target="_blank" rel="noopener noreferrer">{{ row.options[0].issue_key }}</a> {{ row.options[0].title }}
            <span class="rt-hint rt-block">{{ row.merge ? `after !${row.merge.iid} “${row.merge.title}”` : '' }}{{ row.held ? `, kept free until ${when(row.held_until)}` : ', no longer kept free' }}</span></span>
          <select class="cq-input pl-pick" :value="row.options[0].issue_key" :disabled="busy" :aria-label="`Task for ${row.person}`" @change="other(row.next_id, ($event.target as HTMLSelectElement).value)"><option :value="row.options[0].issue_key">{{ row.options[0].issue_key }}</option>
            <option v-for="one in found?.rows.filter((task) => task.issue_key !== row.options[0].issue_key) ?? []" :key="one.issue_key" :value="one.issue_key">{{ one.issue_key }} {{ one.title }}</option></select>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="withdraw(row.next_id)">Withdraw</button></li></ul>
        <template v-if="next.unmatched.length"><h3 class="pl-sub">Merges by someone DIA doesn't know</h3>
          <ul class="pl-plain"><li v-for="row in next.unmatched" :key="row.merge_id" class="pl-line"><span class="pl-grow">{{ row.author }} (@{{ row.author_username }})<span class="rt-hint rt-block">!{{ row.iid }} {{ row.title }}</span></span>
            <select class="cq-input pl-pick" :disabled="busy" :aria-label="`Who is ${row.author}?`" @change="author(row.merge_id, ($event.target as HTMLSelectElement).value)"><option value="">Who is this?</option><option v-for="one in next.people" :key="one.person_id" :value="one.person_id">{{ one.display }}</option><option value="nobody">Nobody on this team</option></select></li></ul></template></section>

      <section class="rt-card" aria-labelledby="pl-team"><h2 id="pl-team" class="rt-sec-title"><Users aria-hidden="true" />Team</h2>
        <p class="rt-hint">Everyone Jira assigns work to in the linked issues. Choose who belongs to this team. Leave the area empty to let DIA read it from the components of past issues.</p>
        <p v-if="team && !team.length" class="rt-hint">Nobody yet. Add a Jira link under Roadmap, and assignees appear after the sync.</p>
        <ul class="pl-plain"><li v-for="row in team ?? []" :key="row.person_id" class="pl-line" :data-out="row.status === 'left_out'">
          <span class="pl-grow">{{ row.display }}<span class="rt-hint rt-block">{{ row.linked ? 'Linked to a DIA account' : row.claim_label ? `${row.claim_label} says this is them` : row.has_email ? 'Linked when they sign in with a verified address' : 'Not linked: Jira shares no e-mail address' }}</span></span>
          <template v-if="!row.linked && row.claim_label"><button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="change(row.person_id, { link: 'confirm' })">Confirm</button><button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="change(row.person_id, { link: 'remove' })">Refuse</button></template>
          <button v-else-if="row.linked" type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="change(row.person_id, { link: 'remove' })">Unlink</button>
          <template v-if="row.status === 'member'"><input class="cq-input pl-pick" :value="row.area" maxlength="200" placeholder="Area, such as web" :aria-label="`Area of ${row.display}`" @change="change(row.person_id, { area: ($event.target as HTMLInputElement).value })" />
            <label class="rt-hint rt-m0">Available <input class="cq-input pl-tiny" type="number" min="0" max="100" step="10" :value="row.availability" :aria-label="`Availability of ${row.display} in percent`" @change="change(row.person_id, { availability: Number(($event.target as HTMLInputElement).value) })" /> %</label></template>
          <button v-if="row.status !== 'member'" type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="change(row.person_id, { status: 'member' })">Add to team</button>
          <button v-if="row.status !== 'left_out'" type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="change(row.person_id, { status: 'left_out' })">Leave out</button></li></ul></section>

      <section v-if="found?.log.length" class="rt-card" aria-labelledby="pl-log"><h2 id="pl-log" class="rt-sec-title">Latest changes from DIA</h2>
        <ul class="pl-plain"><li v-for="row in found.log" :key="row.assignment_id" class="pl-line"><span class="rt-tag">{{ row.issue_key }}</span><span class="pl-grow">{{ row.note }}</span><span class="rt-hint rt-m0">{{ row.actor }} · {{ when(row.at) }}</span></li></ul></section>
    </template>
    <ConfirmModal :show="reviewing" title="Assign in Jira?" :message="review" confirm-label="Assign" :busy="busy" @confirm="write" @cancel="reviewing = false" />
  </div>
</template>
