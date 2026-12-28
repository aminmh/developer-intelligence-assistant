<script setup lang="ts">
/**
 * What DIA sees in one repository: its applications, who decided that, and a form for an operator to correct it.
 * Spec: .archcore/linked-repositories/linked-repositories.spec.md
 */
import { computed, ref, watch } from 'vue';
import { CircleAlert, LoaderCircle, Pencil, Plus, RotateCcw, Save, Sparkles, Trash2, UserCheck, X } from 'lucide-vue-next';
import LiveVersion from './LiveVersion.vue';
import { makeRequest } from '../../ui/makeRequest';
import { toastMessage } from '../../composables/useToasts';
import { applicationSentence, roleLabel, type ProjectStack, type StackApplication, type StackRole } from '../../utils/linkedProjects';

const props = defineProps<{ projectId: string }>();
const emit = defineEmits<{ changed: [] }>();

const stack = ref<ProjectStack | null>(null);
const loadFailed = ref('');
const busy = ref(false);
const draft = ref<StackApplication[] | null>(null);
const message = toastMessage('success');
const error = toastMessage('error');
const ROLES: StackRole[] = ['frontend', 'backend', 'both'];

const address = computed(() => `/api/projects/${encodeURIComponent(props.projectId)}/stack`);
const request = async (target: string, init?: RequestInit): Promise<ProjectStack> => {
  const response = await makeRequest(target, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The stack is unavailable.');
  return data;
};
let sequence = 0;
const load = async () => {
  const current = ++sequence;
  stack.value = null; loadFailed.value = ''; draft.value = null;
  try {
    const found = await request(`${address.value}?detect=1`);
    if (current === sequence) stack.value = found;
  } catch (cause: any) {
    if (current === sequence) loadFailed.value = cause?.message || 'The stack is unavailable.';
  }
};
watch(() => props.projectId, () => { void load(); }, { immediate: true });

const edit = () => {
  const now = (stack.value?.applications || []).map((item) => ({ ...item }));
  draft.value = now.length ? now : [{ root: '', role: 'backend', routes_reader: null, requests_reader: null }];
};
/** Only what the chosen role uses is sent; the parser of the other role would be refused. */
const chosen = (item: StackApplication) => ({ root: item.root, role: item.role, language: item.language, framework: item.framework,
  routes_reader: item.role === 'frontend' ? null : item.routes_reader || null, requests_reader: item.role === 'backend' ? null : item.requests_reader || null });
const save = async (applications: StackApplication[] | null) => {
  busy.value = true; message.value = ''; error.value = '';
  try {
    stack.value = await request(address.value, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ applications: applications && applications.map(chosen) }) });
    draft.value = null;
    message.value = applications ? `The stack of ${props.projectId} was saved.` : `${props.projectId} uses the detected stack again.`;
    if (!applications && stack.value.status === 'unknown') await load();
    emit('changed');
  } catch (cause: any) { error.value = cause?.message || 'The stack could not be saved.'; }
  finally { busy.value = false; }
};
</script>

<template>
  <li class="kb-status">
    <div class="min-w-0 sc-grow">
      <p class="kb-status-name">{{ projectId }}</p>
      <p v-if="loadFailed" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ loadFailed }}</p>
      <p v-else-if="!stack" class="kb-rev-note"><LoaderCircle class="kb-spin" aria-hidden="true" />Looking at the repository…</p>
      <template v-else>
        <p v-for="item in stack.applications" :key="`${item.root}:${item.role}`" class="kb-project-meta">{{ applicationSentence(item) }}<template v-if="item.reason"><br />{{ item.reason }}</template></p>
        <p v-if="stack.status === 'unknown'" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ stack.reason }}</p>
        <p v-else-if="!stack.applications.length" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />No application was found in this repository.</p>
        <p v-else-if="stack.status === 'unsure'" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />DIA is not sure, so the unsure part is not used. Confirm or correct it.</p>
        <p v-if="stack.note" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ stack.note }}</p>
      </template>
    </div>
    <template v-if="stack && !draft">
      <span v-if="stack.decided_by" class="kb-tag"><UserCheck v-if="stack.decided_by === 'operator'" aria-hidden="true" /><Sparkles v-else aria-hidden="true" />{{ stack.decided_by === 'operator' ? 'Set by an operator' : 'Detected by AI' }}</span>
      <template v-if="stack.can_change">
        <button v-if="stack.status === 'unsure'" type="button" class="kb-btn" :disabled="busy" @click="save(stack.applications)"><UserCheck aria-hidden="true" />Confirm</button>
        <button v-if="stack.folders.length" type="button" class="kb-btn" :disabled="busy" @click="edit"><Pencil aria-hidden="true" />Correct</button>
        <button v-if="stack.decided_by === 'operator'" type="button" class="kb-btn" :disabled="busy" @click="save(null)"><RotateCcw aria-hidden="true" />Use detection</button>
      </template>
    </template>
    <form v-if="stack && draft" class="sc-form" :aria-label="`Correct the stack of ${projectId}`" @submit.prevent="save(draft)">
      <fieldset v-for="(item, index) in draft" :key="index" class="sc-application">
        <legend class="sr-only">Application {{ index + 1 }}</legend>
        <div class="kb-row3">
          <label class="kb-field">Folder<select v-model="item.root" class="kb-input"><option v-for="folder in stack.folders" :key="folder" :value="folder">{{ folder || '(whole repository)' }}</option></select></label>
          <label class="kb-field">Role<select v-model="item.role" class="kb-input"><option v-for="role in ROLES" :key="role" :value="role">{{ roleLabel(role) }}</option></select></label>
          <label class="kb-field">Framework<input v-model="item.framework" maxlength="60" autocomplete="off" class="kb-input" /></label>
          <label v-if="item.role !== 'frontend'" class="kb-field">Parser for its routes<select v-model="item.routes_reader" class="kb-input"><option :value="null">None (AI finds them)</option><option v-for="name in stack.readers.routes" :key="name" :value="name">{{ name }}</option></select></label>
          <label v-if="item.role !== 'backend'" class="kb-field">Parser for its screens<select v-model="item.requests_reader" class="kb-input"><option :value="null">None (AI finds its requests)</option><option v-for="name in stack.readers.requests" :key="name" :value="name">{{ name }}</option></select></label>
        </div>
        <button v-if="draft.length > 1" type="button" class="kb-btn" data-variant="danger" :aria-label="`Remove application ${index + 1}`" @click="draft.splice(index, 1)"><Trash2 aria-hidden="true" /></button>
      </fieldset>
      <div class="kb-btns">
        <button type="submit" class="kb-btn" data-variant="primary" :disabled="busy"><LoaderCircle v-if="busy" class="kb-spin" aria-hidden="true" /><Save v-else aria-hidden="true" />Save</button>
        <button type="button" class="kb-btn" :disabled="busy" @click="draft.push({ root: '', role: 'frontend', routes_reader: null, requests_reader: null })"><Plus aria-hidden="true" />Add application</button>
        <button type="button" class="kb-btn" :disabled="busy" @click="draft = null"><X aria-hidden="true" />Cancel</button>
      </div>
    </form>
    <LiveVersion :project-id="projectId" />
  </li>
</template>

<style scoped>
.sc-grow { flex: 1 1 14rem; }
.sc-form { flex: 1 0 100%; display: flex; flex-direction: column; gap: 0.5rem; }
.sc-application { display: flex; align-items: flex-end; gap: 0.5rem; margin: 0; padding: 0; border: 0; }
.sc-application .kb-row3 { flex: 1; }
</style>
