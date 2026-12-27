<script setup lang="ts">
/**
 * Linked repositories of the selected project: the back ends it calls and the front ends that call it, and how many
 * requests of each pair match a route. A link is always stored on the front end, so changing it needs operator access there.
 * Spec: .archcore/linked-repositories/linked-repositories.spec.md
 */
import { computed, ref, watch } from 'vue';
import { ArrowLeftRight, CircleAlert, CircleCheck, Link2, LoaderCircle, Unplug } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import { toastMessage } from '../../composables/useToasts';
import { useProjectScope } from '../../composables/useProjectScope';
import StackCard from './StackCard.vue';
import { linkKey, matchSentence, roleSentence, type LinkMatches, type LinkRole, type LinkedProject } from '../../utils/linkedProjects';

const props = defineProps<{ projectId: string; pairs?: string }>();
const { projects } = useProjectScope();

const linked = ref<LinkedProject[]>([]);
const hidden = ref(0);
const matches = ref<Record<string, LinkMatches | { failed: string }>>({});
const loading = ref(false);
const loadFailed = ref('');
const busy = ref('');
const role = ref<LinkRole>('provider');
const other = ref('');
const message = toastMessage('success');
const error = toastMessage('error');

const choices = computed(() => projects.value.map((row) => row.project_id).filter((id) => id !== props.projectId
  && !linked.value.some((row) => row.project_id === id && row.role === role.value && row.removable)));

/** Every repository whose stack matters here: this one and each linked one, once. */
const repositories = computed(() => linked.value.length ? [...new Set([props.projectId, ...linked.value.map((row) => row.project_id)])] : []);

const request = async (target: string, init?: RequestInit) => {
  const response = await makeRequest(target, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The request failed.');
  return data;
};
const base = (projectId: string) => `/api/projects/${encodeURIComponent(projectId)}`;

let sequence = 0;
const load = async () => {
  const current = ++sequence;
  const projectId = props.projectId;
  loading.value = true;
  loadFailed.value = '';
  try {
    const data = await request(`${base(projectId)}/linked-projects`);
    if (current !== sequence) return;
    linked.value = data.projects || [];
    hidden.value = data.hidden || 0;
    matches.value = {};
    // Reading routes can take a while the first time, so each pair shows its own result when it is ready.
    await Promise.all(linked.value.map(async (row) => {
      let result: LinkMatches | { failed: string };
      try { result = await request(`${base(projectId)}/linked-projects/${encodeURIComponent(row.project_id)}/matches?role=${row.role}`); }
      catch (cause: any) { result = { failed: cause?.message || 'The match could not be checked.' }; }
      if (current === sequence) matches.value = { ...matches.value, [linkKey(row)]: result };
    }));
  } catch (cause: any) {
    if (current === sequence) loadFailed.value = cause?.message || 'Linked repositories are unavailable.';
  } finally {
    if (current === sequence) loading.value = false;
  }
};
watch(() => props.projectId, () => { linked.value = []; hidden.value = 0; matches.value = {}; other.value = ''; message.value = ''; error.value = ''; });
watch(() => [props.projectId, props.pairs], () => { void load(); }, { immediate: true });
watch(role, () => { other.value = ''; });

const result = (row: LinkedProject) => {
  const found = matches.value[linkKey(row)];
  if (!found) return null;
  return 'failed' in found ? { text: `Could not check: ${found.failed}`, tone: 'warn' as const } : matchSentence(found);
};
const change = async (key: string, work: () => Promise<string>) => {
  busy.value = key; message.value = ''; error.value = '';
  try { message.value = await work(); }
  catch (cause: any) { error.value = cause?.message || 'The link could not be changed.'; }
  finally { busy.value = ''; void load(); }
};
const sides = (otherId: string, otherRole: LinkRole) => otherRole === 'provider' ? [props.projectId, otherId] : [otherId, props.projectId];
const add = () => change('add', async () => {
  const [consumer, provider] = sides(other.value, role.value);
  await request(`${base(consumer)}/contracts/links`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider_project_id: provider }) });
  other.value = '';
  return `${consumer} is now linked to ${provider}.`;
});
const remove = (row: LinkedProject) => {
  const [consumer, provider] = sides(row.project_id, row.role);
  if (!window.confirm(`Remove the link between ${consumer} and ${provider}? Both projects stay indexed.`)) return;
  void change(linkKey(row), async () => {
    await request(`${base(consumer)}/contracts/links/${encodeURIComponent(provider)}`, { method: 'DELETE' });
    return `The link between ${consumer} and ${provider} was removed.`;
  });
};
</script>

<template>
  <div class="kb-panel">
    <h2 class="kb-panel-title"><ArrowLeftRight aria-hidden="true" />Linked repositories</h2>
    <p class="kb-lead">Link a front end to the back end it calls when they are separate projects. Both stay separate projects, and nothing is indexed again.</p>
    <div class="kb-row3">
      <label class="kb-field">Relation
        <select v-model="role" class="kb-input"><option value="provider">This project calls…</option><option value="consumer">This project is called by…</option></select>
      </label>
      <label class="kb-field">Project
        <select v-model="other" class="kb-input">
          <option value="" disabled>{{ choices.length ? 'Choose a project' : 'No other project available' }}</option>
          <option v-for="id in choices" :key="id" :value="id">{{ id }}</option>
        </select>
      </label>
    </div>
    <div class="kb-btns">
      <button type="button" class="kb-btn" :disabled="!!busy || !other" @click="add"><LoaderCircle v-if="busy === 'add'" class="kb-spin" aria-hidden="true" /><Link2 v-else aria-hidden="true" />Link</button>
    </div>

    <p v-if="loadFailed" class="kb-rev-note" data-tone="warn" role="alert"><CircleAlert aria-hidden="true" />{{ loadFailed }}</p>
    <ul v-else-if="linked.length" class="lp-list" aria-label="Linked repositories">
      <li v-for="row in linked" :key="linkKey(row)" class="kb-status">
        <div class="min-w-0 lp-grow">
          <p class="kb-status-name">{{ row.project_id }}</p>
          <p class="kb-project-meta">{{ roleSentence(row) }}</p>
          <p v-if="result(row)" class="kb-rev-note" :data-tone="result(row)!.tone"><CircleCheck v-if="result(row)!.tone === 'ok'" aria-hidden="true" /><CircleAlert v-else aria-hidden="true" />{{ result(row)!.text }}</p>
          <p v-else class="kb-rev-note"><LoaderCircle class="kb-spin" aria-hidden="true" />Matching requests with routes…</p>
        </div>
        <button v-if="row.removable" type="button" class="kb-btn" data-variant="danger" :disabled="!!busy" @click="remove(row)"><Unplug aria-hidden="true" />Unlink</button>
      </li>
    </ul>
    <p v-else-if="loading" class="kb-note"><LoaderCircle class="kb-spin" aria-hidden="true" /> Loading linked repositories…</p>
    <p v-else-if="!hidden" class="kb-note">Nothing linked yet.</p>
    <template v-if="repositories.length && !loading">
      <h3 class="lp-heading">How DIA reads these repositories</h3>
      <p class="kb-note">AI looks at the folders and manifests of a repository and decides what it holds. Correct it here if it is wrong. Name the live branch too, so an impact check can tell what breaks users now from what breaks at the next release.</p>
      <ul class="lp-list" aria-label="Detected stacks">
        <StackCard v-for="id in repositories" :key="id" :project-id="id" @changed="load" />
      </ul>
    </template>
    <p v-if="hidden" class="kb-note">{{ hidden }} linked {{ hidden === 1 ? 'project is' : 'projects are' }} not shown because you cannot open {{ hidden === 1 ? 'it' : 'them' }}.</p>
  </div>
</template>

<style scoped>
.lp-list { display: flex; flex-direction: column; gap: 0.625rem; margin: 0.875rem 0 0; padding: 0; list-style: none; }
.lp-heading { margin: 1.25rem 0 0; font-size: 0.875rem; font-weight: 600; }
.lp-grow { flex: 1 1 12rem; }
</style>
