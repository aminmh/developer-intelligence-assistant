<script setup lang="ts">
/** The connected Jira: its links and state for operators, the connection itself for project admins. */
import { AlertTriangle, CheckCircle2, Link2, Plug, RefreshCw, Trash2, XCircle } from 'lucide-vue-next';
import { computed, reactive, ref } from 'vue';
import ConfirmModal from '../ConfirmModal.vue';
import { canOperate, messageOf, plural, when, type Call, type Overview } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const emit = defineEmits<{ (event: 'reload'): void }>();
const jira = computed(() => props.overview.jira);
const operator = computed(() => canOperate(props.overview.role));
const admin = computed(() => props.overview.role === 'admin');
const KINDS: Record<string, string> = { board: 'Board', filter: 'Filter', search: 'Search', epic: 'Epic', release: 'Release' };
const url = ref('');
const editing = ref(false);
const removing = ref(false);
const form = reactive({ base_url: '', username: '', token: '', keys: '' });
const steps = ref<{ step: string; state: string; detail: string }[]>([]);
const busy = ref('');
const error = ref('');

async function run(name: string, work: () => Promise<unknown>) {
  if (busy.value) return false;
  busy.value = name; error.value = '';
  try { await work(); return true; } catch (cause) { error.value = messageOf(cause); return false; } finally { busy.value = ''; }
}
function edit() {
  Object.assign(form, { base_url: jira.value?.base_url ?? '', username: jira.value?.username ?? '', token: '', keys: jira.value?.project_keys.join(', ') ?? '' });
  editing.value = !editing.value;
}
const check = () => run('check', async () => { steps.value = (await props.call<{ steps: typeof steps.value }>('/jira/check', 'POST')).steps; });
async function save() {
  const saved = await run('save', () => props.call('/jira', 'PUT', { base_url: form.base_url, username: form.username, token: form.token, project_keys: form.keys.split(/[\s,;]+/).filter(Boolean) }));
  form.token = '';  // it is never kept in the page
  if (!saved) return;
  editing.value = false;
  await check();
  await run('sync', () => props.call('/jira/sync', 'POST'));
  emit('reload');
}
const change = async (name: string, path: string, method: string, body?: unknown) => { const done = await run(name, () => props.call(path, method, body)); emit('reload'); return done; };
const addLink = async () => { if (await change('link', '/jira/links', 'POST', { url: url.value })) url.value = ''; };
const disconnect = async () => { await change('remove', '/jira', 'DELETE'); removing.value = false; steps.value = []; };
</script>

<template>
  <section v-if="jira || operator" class="rt-card" aria-labelledby="pl-jira">
    <div class="rt-sec-head"><h2 id="pl-jira" class="rt-sec-title"><Plug aria-hidden="true" />Jira</h2>
      <span v-if="jira" class="rt-hint rt-m0">{{ jira.base_url }} · {{ jira.project_keys.join(', ') }} · {{ plural(jira.issues, 'issue') }} · {{ jira.syncing ? 'reading now…' : `last read ${when(jira.last_sync_at)}` }}</span>
      <span class="rt-actions rt-push">
        <button v-if="jira && operator" type="button" class="rt-btn rt-btn-sm" :disabled="!!busy || jira.syncing" @click="change('sync', '/jira/sync', 'POST')"><RefreshCw :class="{ 'rt-spin': jira.syncing }" aria-hidden="true" />Read now</button>
        <button v-if="admin" type="button" class="rt-btn rt-btn-sm" :aria-expanded="editing" @click="edit">{{ jira ? 'Change connection' : 'Connect Jira' }}</button></span></div>
    <p v-if="!jira && !editing" class="rt-hint">{{ admin ? 'Connect Jira to rank its issues together with the roadmap and to see what is done or blocked.' : 'No Jira is connected. A project admin can connect one.' }}</p>
    <p v-if="error" class="rt-banner rt-banner-sm" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="jira?.last_error" class="rt-banner rt-banner-sm" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>{{ jira.last_error }} The issues from the last successful sync are still used.</span></p>
    <p v-if="jira?.left_out" class="rt-note"><span>{{ plural(jira.left_out, 'issue') }} with a Jira security level left out.</span></p>

    <form v-if="editing && admin" class="pl-stack" @submit.prevent="save">
      <p class="rt-hint">Every member of this project sees the issues that the shared account can read in the Jira projects you name, except issues with a security level. Name only the projects this team may see.</p>
      <div class="pl-form"><label class="cq-field pl-grow">Address of Jira<input v-model.trim="form.base_url" class="cq-input" type="url" placeholder="https://jira.example.com" required /></label>
        <label class="cq-field pl-grow">Jira projects, by key<input v-model.trim="form.keys" class="cq-input" placeholder="SHOP, WEB" required /></label></div>
      <div class="pl-form"><label class="cq-field pl-grow">Token of the shared account<input v-model="form.token" class="cq-input" type="password" autocomplete="off" :placeholder="jira ? 'Saved. Leave empty to keep it.' : ''" /></label>
        <label class="cq-field pl-grow">User name, only for Jira before 8.14<input v-model.trim="form.username" class="cq-input" autocomplete="off" /></label>
        <button type="submit" class="rt-btn" data-variant="primary" :disabled="!!busy">{{ busy === 'save' || busy === 'check' ? 'Checking…' : 'Save and check' }}</button></div>
      <p class="rt-hint">DIA keeps the token encrypted and never shows it again. Reading issues is enough; to assign them from DIA the account also needs the "Assign Issues" permission.</p>
      <div v-if="jira" class="rt-actions"><button type="button" class="rt-btn rt-btn-sm" :disabled="!!busy" @click="check">Check again</button><button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :disabled="!!busy" @click="removing = true">Disconnect</button></div>
    </form>
    <ul v-if="steps.length && admin" class="pl-plain" aria-label="Connection check"><li v-for="row in steps" :key="row.step" class="rt-note" :data-tone="row.state === 'passed' ? 'ok' : 'bad'"><component :is="row.state === 'passed' ? CheckCircle2 : XCircle" aria-hidden="true" /><span><b>{{ row.step }}</b>: {{ row.detail }}</span></li></ul>

    <template v-if="jira"><form v-if="operator" class="pl-form" @submit.prevent="addLink"><label class="cq-field pl-grow">Link to a board, filter, search, epic or release<input v-model.trim="url" class="cq-input" type="url" required /></label>
        <button type="submit" class="rt-btn" :disabled="!!busy || !url"><Link2 aria-hidden="true" />{{ busy === 'link' ? 'Adding…' : 'Add link' }}</button></form>
      <ul class="pl-plain"><li v-for="row in jira.links" :key="row.link_id" class="pl-line"><span class="rt-tag">{{ KINDS[row.kind] }}</span>
        <span class="pl-grow"><a class="rt-link" :href="row.url" target="_blank" rel="noopener noreferrer">{{ row.label }}</a><span v-if="row.error" class="rt-note" data-tone="bad">{{ row.error }}</span></span>
        <span class="rt-hint rt-m0">{{ plural(row.issues, 'issue') }}</span>
        <button v-if="operator" type="button" class="rt-btn rt-btn-sm" :disabled="!!busy" :aria-label="`Remove ${row.label}`" @click="change('unlink', `/jira/links/${row.link_id}`, 'DELETE')"><Trash2 aria-hidden="true" /></button></li></ul>
      <p v-if="!jira.links.length" class="rt-hint">No links yet. Issues that the roadmap or a request names by key are read anyway.</p></template>
    <ConfirmModal :show="removing" title="Disconnect Jira?" message="The saved token, the links and the issues read from Jira are removed from DIA. Nothing changes in Jira." confirm-label="Disconnect" :busy="!!busy" @confirm="disconnect" @cancel="removing = false" />
  </section>
</template>
