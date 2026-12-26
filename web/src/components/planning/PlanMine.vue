<script setup lang="ts">
/** The caller's own page: who they are in Jira and, when a project admin allowed it, what they usually finish. */
import { AlertTriangle, Gauge, UserCheck } from 'lucide-vue-next';
import { onMounted, ref } from 'vue';
import { messageOf, velocitySentence, type Call, type Mine, type Overview } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const mine = ref<Mine | null>(null);
const pick = ref('');
const error = ref('');
const busy = ref(false);

async function load() {
  try { mine.value = await props.call<Mine>('/me'); error.value = ''; } catch (cause) { error.value = messageOf(cause); }
}
async function claim() {
  busy.value = true;
  try { await props.call('/me/claim', 'POST', { person_id: pick.value }); await load(); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; }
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
    <section v-if="mine?.person" class="rt-card" aria-labelledby="pl-mine"><h2 id="pl-mine" class="rt-sec-title"><Gauge aria-hidden="true" />Your velocity</h2>
      <p v-if="mine.velocity" class="pl-text">{{ velocitySentence(mine.velocity) }}</p>
      <p v-if="mine.velocity" class="rt-hint">In this project you are {{ mine.person.display }} in Jira. You see this, and operators see it while they assign tasks. It counts work finished while it was assigned to you; reviews, design and helping others don't show.</p>
      <p v-else class="rt-hint">Velocity is off in this project, so DIA computes none.</p></section>
  </div>
</template>
