<script setup lang="ts">
/** Project admins: how each developer's work on the plan turned out. No score, and every figure opens what is behind it. */
import { AlertTriangle, Bug as BugIcon, Eye, Info, RefreshCw, Scale, Settings2, UserSearch, X } from 'lucide-vue-next';
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue';
import ToggleCard from '../ToggleCard.vue';
import { cells, suggested, type Behind, type Measures, type Settings } from './measuresView';
import { messageOf, plural, when, type Call } from './planningView';

const props = defineProps<{ call: Call }>();
const found = ref<Measures | null>(null);
const behind = ref<Behind | null>(null);
const views = ref<{ view_id: number; actor: string; what: string; at: string }[] | null>(null);
const days = ref(90);
const setup = reactive<Settings>({ enabled: false, review: [], rejected: [], bug_types: [], updated_at: null });
const leaving = ref<{ kind: string; ref: string; name: string } | null>(null);
const reason = ref('');
const picks = reactive<Record<string, string>>({});
const busy = ref(false);
const error = ref('');
const openBugs = computed(() => found.value?.bugs?.filter((row) => !row.decision) ?? []);
const decided = computed(() => found.value?.bugs?.filter((row) => row.decision) ?? []);
const unmatched = computed(() => found.value?.authors?.filter((row) => row.state === 'unmatched') ?? []);
const name = (id: string | null) => (id && found.value?.names?.[id]) || 'someone outside the team, or before the history DIA has';
const short = (sha: string | null) => (sha ?? '').slice(0, 8);
let timer: ReturnType<typeof setTimeout> | undefined;

async function read() {
  clearTimeout(timer);
  const first = !found.value;
  found.value = await props.call<Measures>(`?days=${days.value}`);
  if (first) Object.assign(setup, suggested(found.value));
  if (found.value.running) timer = setTimeout(() => void run(read), 5_000);
}
async function run(work: () => Promise<unknown>) {
  if (busy.value) return;
  busy.value = true; error.value = '';
  try { await work(); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; }
}
const open = async (id: string) => { behind.value = await props.call<Behind>(`/people/${id}?days=${days.value}`); leaving.value = null; };
const period = () => run(async () => { await read(); if (behind.value) await open(behind.value.person_id); });
const save = (enabled: boolean) => run(async () => { await props.call('/settings', 'PUT', { enabled, review: setup.review, rejected: setup.rejected, bug_types: setup.bug_types }); behind.value = null; await read(); setup.enabled = enabled; });
const erase = () => run(async () => { await props.call('/facts', 'DELETE'); await read(); });
const collect = () => run(async () => { await props.call('/rounds', 'POST', {}); await read(); });
const exclude = () => run(async () => {
  await props.call('/exclusions', 'POST', { person_id: behind.value!.person_id, kind: leaving.value!.kind, ref: leaving.value!.ref, reason: reason.value });
  reason.value = ''; await open(behind.value!.person_id); await read();
});
const include = (id: string) => run(async () => { await props.call(`/exclusions/${id}`, 'DELETE'); await open(behind.value!.person_id); await read(); });
const decide = (key: string, decision: 'confirm' | 'reject' | 'undo') => run(async () => {
  const [repository, sha] = decision === 'confirm' ? picks[key].split('\n') : ['', ''];
  await props.call(`/bugs/${key}`, 'PUT', { decision, repository, sha }); await read(); if (behind.value) await open(behind.value.person_id);
});
const author = (email: string, person: string) => run(async () => { if (person) { await props.call('/authors', 'PUT', { email, person_id: person === 'nobody' ? null : person }); await read(); } });
const look = () => run(async () => { views.value = views.value ? null : (await props.call<{ views: NonNullable<typeof views.value> }>('/views')).views; });
onMounted(() => run(read));
onUnmounted(() => clearTimeout(timer));
</script>

<template>
  <div class="pl-stack">
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span class="rt-banner-text">{{ error }}</span><button type="button" class="rt-btn rt-btn-sm" @click="run(read)">Try again</button></p>
    <p v-if="!found && !error" class="rt-hint" role="status">Loading…</p>
    <template v-if="found">
      <section v-if="found.settings.enabled" class="rt-card" aria-labelledby="pm-table"><div class="rt-sec-head"><h2 id="pm-table" class="rt-sec-title"><Scale aria-hidden="true" />How the work turned out</h2>
          <label class="rt-push rt-hint">Period <select v-model="days" class="cq-input pl-pick" :disabled="busy" @change="period"><option v-for="one in found.periods" :key="one" :value="one">{{ one }} days</option></select></label></div>
        <p class="rt-note" data-tone="warn"><Info aria-hidden="true" /><span>These figures are hints, not a verdict. They don't show reviews of design, help for others or how hard a task was. A bug's last commit is often not its cause, and large merge requests get more comments. Open a person to see what is behind each figure before you draw a conclusion.</span></p>
        <p v-if="!found.people?.length" class="rt-hint">Nobody is on the team list yet. Choose the team under Assign.</p>
        <ul class="pl-plain"><li v-for="row in found.people" :key="row.person_id" class="pm-row">
          <button type="button" class="rt-btn rt-btn-sm pm-name" :disabled="busy" :aria-expanded="behind?.person_id === row.person_id" @click="run(() => open(row.person_id))">{{ row.display }}</button>
          <p v-if="!row.figures" class="rt-hint rt-m0">Too little data: {{ plural(row.tasks, 'task result') }}, and 5 are needed.</p>
          <dl v-else class="pm-cells"><div v-for="cell in cells(row.figures)" :key="cell.label"><dt>{{ cell.label }}</dt><dd>{{ cell.main }}<span v-if="cell.more" class="rt-hint rt-block">{{ cell.more }}</span></dd></div></dl></li></ul></section>

      <section v-if="behind" class="rt-card" aria-labelledby="pm-behind"><div class="rt-sec-head"><h2 id="pm-behind" class="rt-sec-title"><Eye aria-hidden="true" />Behind the figures of {{ behind.display }}</h2>
          <button type="button" class="rt-btn rt-btn-sm rt-push" aria-label="Close" @click="behind = null"><X aria-hidden="true" /></button></div>
        <p class="rt-hint">An item you leave out stays listed, with your reason, and no longer counts.</p>
        <form v-if="leaving" class="pl-form" @submit.prevent="exclude"><label class="cq-field pl-grow">Why should {{ leaving.name }} not count?<input v-model.trim="reason" class="cq-input" minlength="3" maxlength="500" required /></label>
          <button type="submit" class="rt-btn" :disabled="busy">Leave out</button><button type="button" class="rt-btn" @click="leaving = null">Cancel</button></form>
        <details open><summary>Tasks ({{ behind.tasks.length }})</summary><ul class="pl-plain"><li v-for="row in behind.tasks" :key="row.ref" class="pl-line" :data-out="Boolean(row.excluded)"><span class="rt-tag">{{ row.result === 'failed' ? row.reason : row.result }}</span>
          <span class="pl-grow">{{ row.key }} {{ row.title }}<span class="rt-hint rt-block">{{ when(row.at) }}{{ row.result === 'failed' && row.finished_later ? ', finished later' : '' }}{{ row.points ? `, ${plural(row.points, 'point')}` : '' }}{{ row.excluded ? `. Left out: ${row.excluded.reason}` : '' }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="row.excluded ? include(row.excluded.exclusion_id) : (leaving = { kind: row.kind, ref: row.ref, name: row.key })">{{ row.excluded ? 'Count again' : 'Leave out' }}</button></li></ul></details>
        <details><summary>Commits ({{ behind.commits.length }})</summary><ul class="pl-plain"><li v-for="row in behind.commits" :key="row.ref" class="pl-line" :data-out="Boolean(row.excluded)">
          <span class="pl-grow">{{ row.subject }}<span class="rt-hint rt-block">{{ short(row.sha) }}, {{ when(row.at) }}. {{ row.bulk ? 'Too large to count.' : `${plural(row.added, 'line')} added, ${row.rewritten} changed again within 30 days.` }}{{ row.agent ? ' Made with a coding agent.' : '' }}{{ row.excluded ? ` Left out: ${row.excluded.reason}` : '' }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="row.excluded ? include(row.excluded.exclusion_id) : (leaving = { kind: row.kind, ref: row.ref, name: `commit ${short(row.sha)}` })">{{ row.excluded ? 'Count again' : 'Leave out' }}</button></li></ul></details>
        <details><summary>Merge requests ({{ behind.merges.length }})</summary><ul class="pl-plain"><li v-for="row in behind.merges" :key="row.ref" class="pl-line" :data-out="Boolean(row.excluded)">
          <span class="pl-grow"><a class="rt-link" :href="row.url" target="_blank" rel="noopener noreferrer">!{{ row.iid }}</a> {{ row.title }}<span class="rt-hint rt-block">{{ when(row.merged_at) }}. {{ plural(row.comments, 'comment') }} in {{ plural(row.threads, 'thread') }}, {{ plural(row.lines, 'changed line') }}.{{ row.excluded ? ` Left out: ${row.excluded.reason}` : '' }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="row.excluded ? include(row.excluded.exclusion_id) : (leaving = { kind: row.kind, ref: row.ref, name: `!${row.iid}` })">{{ row.excluded ? 'Count again' : 'Leave out' }}</button></li></ul></details>
        <details><summary>Confirmed bugs ({{ behind.bugs.length }})</summary><ul class="pl-plain"><li v-for="row in behind.bugs" :key="row.issue_key" class="pl-line"><span class="pl-grow">{{ row.issue_key }} {{ row.title }}<span class="rt-hint rt-block">Traced to commit {{ short(row.decision!.sha) }} by {{ row.decision!.decided_by }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="decide(row.issue_key, 'undo')">Undo</button></li></ul></details></section>

      <section v-if="found.settings.enabled" class="rt-card" aria-labelledby="pm-bugs"><h2 id="pm-bugs" class="rt-sec-title"><BugIcon aria-hidden="true" />Where fixed bugs came from</h2>
        <p class="rt-hint">DIA lists the commits that wrote the lines a fix changed. Look at the commit and the bug first: the cause can be elsewhere. Nothing counts before you confirm it.</p>
        <p v-if="!openBugs.length" class="rt-hint">No fixed bug waits for a decision.</p>
        <ul class="pl-plain"><li v-for="row in openBugs" :key="row.issue_key" class="pl-line"><span class="pl-grow">{{ row.issue_key }} {{ row.title }}
            <span class="rt-hint rt-block">{{ row.fixes.length ? `Fixed by ${row.fixes.map((fix) => `${short(fix.sha)} “${fix.subject}”`).join(', ')}` : 'No commit names this bug, so DIA has no suggestion.' }}</span></span>
          <select v-if="row.candidates.length" v-model="picks[row.issue_key]" class="cq-input pm-source" :disabled="busy" :aria-label="`Source of ${row.issue_key}`"><option :value="undefined">Choose the source…</option>
            <option v-for="one in row.candidates" :key="one.sha" :value="`${one.repository}\n${one.sha}`" :disabled="!one.person_id">{{ short(one.sha) }} {{ one.subject ?? '' }} ({{ plural(one.lines, 'line') }}, {{ name(one.person_id) }})</option></select>
          <button v-if="row.candidates.length" type="button" class="rt-btn rt-btn-sm" :disabled="busy || !picks[row.issue_key]" @click="decide(row.issue_key, 'confirm')">Confirm</button>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="decide(row.issue_key, 'reject')">No commit of the team</button></li></ul>
        <details v-if="decided.length"><summary>Decided ({{ decided.length }})</summary><ul class="pl-plain"><li v-for="row in decided" :key="row.issue_key" class="pl-line"><span class="pl-grow">{{ row.issue_key }} {{ row.title }}
            <span class="rt-hint rt-block">{{ row.decision!.state === 'confirmed' ? `Commit ${short(row.decision!.sha)}, ${name(row.decision!.person_id)}` : 'No commit of the team' }}, decided by {{ row.decision!.decided_by }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="decide(row.issue_key, 'undo')">Undo</button></li></ul></details></section>

      <section v-if="found.settings.enabled" class="rt-card" aria-labelledby="pm-read"><div class="rt-sec-head"><h2 id="pm-read" class="rt-sec-title"><UserSearch aria-hidden="true" />What DIA has read</h2>
          <button type="button" class="rt-btn rt-btn-sm rt-push" :disabled="busy || found.running" @click="collect"><RefreshCw aria-hidden="true" />{{ found.running ? 'Reading…' : 'Read now' }}</button></div>
        <ul class="pl-plain"><li v-for="row in found.sources" :key="row.source" class="pl-line"><span class="pl-grow">{{ row.source.startsWith('git:') ? 'Commits of' : 'Merge requests of' }} {{ row.label }}<span v-if="row.last_error" class="rt-note" data-tone="bad">{{ row.last_error }}</span></span>
          <span class="rt-hint rt-m0">{{ row.since ? `since ${when(row.since)}, ` : '' }}read {{ when(row.last_done_at) }}</span></li></ul>
        <p v-if="found.without_code?.length" class="rt-note"><Info aria-hidden="true" /><span>DIA has no code history of {{ found.without_code.join(', ') }}, so rework and bug sources leave it out. Add it as a DIA project with a Git source, and link that project under Roadmap.</span></p>
        <template v-if="unmatched.length"><h3 class="pl-sub">Commit authors DIA doesn't know</h3>
          <ul class="pl-plain"><li v-for="row in unmatched" :key="row.email" class="pl-line"><span class="pl-grow">{{ row.name }} ({{ row.email }})<span class="rt-hint rt-block">{{ plural(row.commits, 'commit') }}</span></span>
            <select class="cq-input pl-pick" :disabled="busy" :aria-label="`Who is ${row.name}?`" @change="author(row.email, ($event.target as HTMLSelectElement).value)"><option value="">Who is this?</option><option v-for="one in found.people" :key="one.person_id" :value="one.person_id">{{ one.display }}</option><option value="nobody">Nobody on this team</option></select></li></ul></template>
        <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-expanded="Boolean(views)" @click="look">{{ views ? 'Hide who looked' : 'Who looked at this page' }}</button>
        <ul v-if="views" class="pl-list"><li v-for="row in views" :key="row.view_id">{{ row.actor }} opened {{ row.what }}, {{ when(row.at) }}</li></ul></section>

      <section class="rt-card" aria-labelledby="pm-setup"><h2 id="pm-setup" class="rt-sec-title"><Settings2 aria-hidden="true" />Setup</h2>
        <p class="rt-note" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>Many countries require that you tell people before you measure them, and some that staff or their representatives agree. DIA can't check this for you. While this is on, every member of the project sees in Planning what is measured, without figures. Only project admins see the figures, and every look is logged.</span></p>
        <p v-if="!found.jira" class="rt-hint">Connect Jira under Roadmap first.</p>
        <template v-else>
          <p class="rt-hint">A task failed when it was rejected, reopened after it was done, or sent back from review or test. Its result goes to the person it was assigned to at that moment. Say which statuses mean what in your Jira.</p>
          <fieldset class="pm-set"><legend>Review or test</legend><label v-for="row in found.statuses.filter((one) => one.category !== 'done')" :key="row.id"><input v-model="setup.review" type="checkbox" :value="row.id" /> {{ row.name }}</label></fieldset>
          <fieldset class="pm-set"><legend>Rejected</legend><label v-for="row in found.statuses.filter((one) => !setup.review.includes(one.id))" :key="row.id"><input v-model="setup.rejected" type="checkbox" :value="row.id" /> {{ row.name }}</label></fieldset>
          <fieldset class="pm-set"><legend>Issue types that are bugs</legend><label v-for="one in found.types" :key="one"><input v-model="setup.bug_types" type="checkbox" :value="one" /> {{ one }}</label></fieldset>
          <button v-if="found.settings.enabled" type="button" class="rt-btn pm-save" :disabled="busy" @click="save(true)">Save</button>
          <ToggleCard :model-value="found.settings.enabled" label="Measure how each developer's work turns out" :disabled="busy" @update:model-value="save($event)" />
          <template v-if="!found.settings.enabled && found.settings.updated_at"><p class="rt-hint">Nothing is collected while this is off. What was collected before stays for up to 180 days.</p><button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="erase">Delete what was collected</button></template></template></section>
    </template>
  </div>
</template>

<style scoped>
summary { margin-top: 0.625rem; font-size: 0.8125rem; font-weight: 600; cursor: pointer; }
.pm-save { margin-bottom: 0.75rem; }
.pm-row { display: grid; gap: 0.5rem; padding: 0.75rem 0; border-top: 1px solid var(--shell-line); }
.pm-row:first-child { border-top: 0; }
.pm-name { justify-self: start; font-weight: 600; }
.pm-cells { display: grid; grid-template-columns: repeat(auto-fit, minmax(10.5rem, 1fr)); gap: 0.5rem 1rem; margin: 0; font-size: 0.8125rem; }
.pm-cells dt { font-size: 0.75rem; color: var(--shell-text-3); }
.pm-cells dd { margin: 0; overflow-wrap: anywhere; }
.pm-source { width: auto; max-width: min(24rem, 100%); }
.pm-set { display: flex; flex-wrap: wrap; gap: 0.375rem 1rem; margin: 0.625rem 0; padding: 0; border: 0; font-size: 0.8125rem; }
.pm-set legend { margin-bottom: 0.25rem; font-weight: 600; }
.pm-set label { display: inline-flex; align-items: center; gap: 0.375rem; }
</style>
