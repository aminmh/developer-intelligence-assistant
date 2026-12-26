<script setup lang="ts">
/** The caller's own page: who they are in Jira and, when a project admin allowed it, what they usually finish. */
import { AlertTriangle, CheckCircle2, Gauge, ListChecks, UserCheck } from 'lucide-vue-next';
import { onMounted, ref } from 'vue';
import { messageOf, velocitySentence, when, type Call, type Mine, type Overview } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const mine = ref<Mine | null>(null);
const pick = ref('');
const error = ref('');
const busy = ref(false);
const done = ref('');
const skipping = ref(false);
const reason = ref('');

async function load() {
  try { mine.value = await props.call<Mine>('/me'); error.value = ''; } catch (cause) { error.value = messageOf(cause); }
}
async function claim() {
  busy.value = true;
  try { await props.call('/me/claim', 'POST', { person_id: pick.value }); await load(); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; }
}
async function answer(path: string, body: unknown, text = '') {
  if (busy.value) return;
  busy.value = true; error.value = ''; done.value = '';
  let failed = '';
  try { const found = await props.call<{ note?: string } | undefined>(`/me/tasks/${mine.value!.next!.next_id}/${path}`, 'POST', body); done.value = found?.note ?? text; skipping.value = false; reason.value = ''; }
  catch (cause) { failed = messageOf(cause); } finally { busy.value = false; }
  await load();
  if (failed) error.value = failed;
}
onMounted(load);
</script>

<template>
  <div class="pl-stack">
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <section v-if="mine && !mine.person" class="rt-card" aria-labelledby="pl-who"><h2 id="pl-who" class="rt-sec-title"><UserCheck aria-hidden="true" />Who you are in Jira</h2>
      <p v-if="!mine.people.length" class="rt-hint">{{ overview.jira ? 'An operator has not chosen the team yet. After that, you can say here who you are.' : 'No Jira is connected to this project, so there is nothing to show here yet.' }}</p>
      <template v-else><p class="rt-hint">DIA could not match your account to someone on this team. Pick your name; an operator confirms it, and only then DIA shows you your own work.</p>
        <form class="pl-form" @submit.prevent="claim"><label class="cq-field pl-grow">Your name in Jira<select v-model="pick" class="cq-input" required><option value="" disabled>Choose…</option><option v-for="row in mine.people" :key="row.person_id" :value="row.person_id">{{ row.display }}</option></select></label>
          <button type="submit" class="rt-btn" :disabled="busy || !pick">This is me</button></form>
        <p v-if="mine.claimed" class="rt-note" role="status">You said you are {{ mine.people.find((row) => row.person_id === mine?.claimed)?.display }}. An operator still has to confirm this.</p></template></section>
    <p v-if="done" class="rt-banner" data-tone="ok" role="status"><CheckCircle2 aria-hidden="true" /><span>{{ done }}</span></p>
    <section v-if="mine?.person" class="rt-card" aria-labelledby="pl-next"><h2 id="pl-next" class="rt-sec-title"><ListChecks aria-hidden="true" />Your next task</h2>
      <p v-if="!mine.next" class="rt-hint">Nothing is suggested right now. After your next merge request is merged, DIA suggests a task here.</p>
      <template v-else><p class="rt-hint">{{ mine.next.merge ? `Suggested because !${mine.next.merge.iid} “${mine.next.merge.title}” was merged. ` : '' }}{{ mine.next.held ? `The first task is kept free for you until ${when(mine.next.held_until)}.` : 'The first task is no longer kept free for you, but you can still take it if nobody else did.' }}</p>
        <ul class="pl-plain"><li v-for="(task, index) in mine.next.options" :key="task.issue_key" class="pl-line"><span class="pl-grow"><b v-if="!index">Next: </b><span v-else>Or: </span><a class="rt-link" :href="task.url" target="_blank" rel="noopener noreferrer">{{ task.issue_key }}</a> {{ task.title }}
            <span class="rt-hint rt-block">{{ [task.size, task.due_on && `due ${task.due_on}`].filter(Boolean).join(' · ') }}</span><span v-for="text in task.reasons" :key="text" class="rt-hint rt-block">{{ text }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" :data-variant="index ? undefined : 'primary'" :disabled="busy" @click="answer('accept', { issue_key: task.issue_key })">Take it</button></li></ul>
        <form v-if="skipping" class="pl-form" @submit.prevent="answer('skip', { reason }, 'Skipped. DIA does not suggest this task to you again for 30 days.')"><label class="cq-field pl-grow">Why? (optional)<input v-model.trim="reason" class="cq-input" maxlength="500" /></label><button type="submit" class="rt-btn" :disabled="busy">Skip</button></form>
        <button v-else type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="skipping = true">Skip these</button>
        <p class="rt-hint">Taking a task assigns it to you in Jira. Skipping is fine and is not counted anywhere.</p></template></section>
    <section v-if="mine?.person" class="rt-card" aria-labelledby="pl-mine"><h2 id="pl-mine" class="rt-sec-title"><Gauge aria-hidden="true" />Your velocity</h2>
      <p v-if="mine.velocity" class="pl-text">{{ velocitySentence(mine.velocity) }}</p>
      <p v-if="mine.velocity" class="rt-hint">In this project you are {{ mine.person.display }} in Jira. You see this, and operators see it while they assign tasks. It counts work finished while it was assigned to you; reviews, design and helping others don't show.</p>
      <p v-else class="rt-hint">Velocity is off in this project, so DIA computes none.</p></section>
  </div>
</template>
