<script setup lang="ts">
/** The GitLab repositories whose merges lead to a next task. Project admins link them; operators see their state. */
import { AlertTriangle, GitMerge, Trash2 } from 'lucide-vue-next';
import { computed, reactive, ref } from 'vue';
import { canOperate, messageOf, when, type Call, type Overview } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const emit = defineEmits<{ (event: 'reload'): void }>();
const admin = computed(() => props.overview.role === 'admin');
const form = reactive({ from: 'project', source_project_id: '', url: '', token: '' });
const busy = ref(false);
const error = ref('');

async function run(work: () => Promise<unknown>) {
  if (busy.value) return;
  busy.value = true; error.value = '';
  try { await work(); } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; form.token = ''; }
  emit('reload');
}
const add = () => run(async () => {
  await props.call('/repositories', 'POST', form.from === 'project' ? { source_project_id: form.source_project_id } : { url: form.url, token: form.token });
  Object.assign(form, { source_project_id: '', url: '' });
});
</script>

<template>
  <section v-if="canOperate(overview.role)" class="rt-card" aria-labelledby="pl-repositories"><h2 id="pl-repositories" class="rt-sec-title"><GitMerge aria-hidden="true" />Merge requests</h2>
    <p class="rt-hint">When a merge request in one of these GitLab repositories is merged, DIA suggests its author the next task. Link the front-end and the back-end repository to the same plan. DIA reads merge requests only, not code.</p>
    <p v-if="error" class="rt-banner rt-banner-sm" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <ul class="pl-plain"><li v-for="row in overview.repositories" :key="row.repository_id" class="pl-line">
      <span class="pl-grow">{{ row.repository }}<span v-if="row.last_error" class="rt-note" data-tone="bad">{{ row.last_error }}</span></span>
      <span class="rt-hint rt-m0">last checked {{ when(row.last_checked_at) }}</span>
      <button v-if="admin" type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Remove ${row.repository}`" @click="run(() => call(`/repositories/${row.repository_id}`, 'DELETE'))"><Trash2 aria-hidden="true" /></button></li></ul>
    <p v-if="!overview.repositories.length" class="rt-hint">{{ admin ? 'None yet.' : 'None yet. A project admin can link them.' }}</p>
    <form v-if="admin" class="pl-form" @submit.prevent="add">
      <label class="cq-field">Repository of<select v-model="form.from" class="cq-input"><option value="project">A project in DIA</option><option value="url">Another address</option></select></label>
      <label v-if="form.from === 'project'" class="cq-field pl-grow">Project ID<input v-model.trim="form.source_project_id" class="cq-input" maxlength="128" required /></label>
      <template v-else><label class="cq-field pl-grow">Address<input v-model.trim="form.url" class="cq-input" type="url" placeholder="https://gitlab.example.com/group/name" required /></label>
        <label class="cq-field pl-grow">Token with the read_api scope<input v-model="form.token" class="cq-input" type="password" autocomplete="off" required /></label></template>
      <button type="submit" class="rt-btn" :disabled="busy">{{ busy ? 'Checking…' : 'Link repository' }}</button>
      <p class="rt-hint pl-wide">{{ form.from === 'project' ? 'You have to be an admin of that project too. DIA uses the token of its Git source, so merges arrive at once through its webhook.' : 'DIA checks this repository every 10 minutes, and keeps the token encrypted.' }}</p></form>
  </section>
</template>
