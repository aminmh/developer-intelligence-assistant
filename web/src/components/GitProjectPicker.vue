<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { GitBranch, LoaderCircle, Lock, RefreshCw, Search, TriangleAlert, X } from 'lucide-vue-next';
import { validateUploadIdentity } from '../services/uploadIdentity';
import { makeRequest } from '../ui/makeRequest';
import { suggestProjectId, type GitProvider } from '../utils/gitSignIn';

type Repository = { path: string; private: boolean; default_branch: string; connected: boolean };

const props = defineProps<{ provider: GitProvider }>();
const emit = defineEmits<{ (e: 'close'): void; (e: 'added', projectId: string): void }>();

const search = ref('');
const repositories = ref<Repository[]>([]);
const canAdd = ref(true);
const loading = ref(false);
const reconnect = ref(false);
const message = ref('');
const chosen = ref<Repository | null>(null);
const projectId = ref('');
const adding = ref(false);
const addError = ref('');
const added = ref<{ project_id: string; private: boolean; synced: boolean; detail?: string } | null>(null);
const dialog = ref<HTMLElement | null>(null);
const searchInput = ref<HTMLInputElement | null>(null);
const opener = document.activeElement as HTMLElement | null;
const loginUrl = computed(() => `/api/auth/git/${props.provider.provider}/login`);
const idError = computed(() => validateUploadIdentity(projectId.value, '').projectError);

let request = 0;
const load = async () => {
  const current = ++request;
  loading.value = true;
  message.value = '';
  try {
    const response = await makeRequest(`/api/git-projects/repositories?search=${encodeURIComponent(search.value.trim())}`);
    const data = await response.json().catch(() => ({}));
    if (current !== request) return;
    reconnect.value = data.code === 'git_reconnect';
    repositories.value = response.ok && Array.isArray(data.repositories) ? data.repositories : [];
    canAdd.value = data.can_add !== false;
    message.value = data.detail || (response.ok ? '' : 'Your repositories could not be loaded. Try again.');
  } catch {
    if (current === request) { repositories.value = []; message.value = 'Your repositories could not be loaded. Try again.'; }
  } finally {
    if (current === request) loading.value = false;
  }
};
let timer: ReturnType<typeof setTimeout> | undefined;
watch(search, () => { clearTimeout(timer); timer = setTimeout(load, 300); });

const choose = (repository: Repository) => {
  chosen.value = repository;
  projectId.value = suggestProjectId(repository.path);
  addError.value = '';
};
watch(projectId, () => { addError.value = ''; });
const add = async () => {
  if (!chosen.value || adding.value || !projectId.value.trim() || idError.value) return;
  adding.value = true;
  addError.value = '';
  try {
    const response = await makeRequest('/api/git-projects', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: chosen.value.path, project_id: projectId.value.trim() }),
    });
    const data = await response.json().catch(() => ({}));
    if (response.ok) { added.value = data; emit('added', data.project_id); }
    else if (data.code === 'git_reconnect') { reconnect.value = true; message.value = data.detail; chosen.value = null; }
    else addError.value = data.detail || data.error || 'The project could not be added.';
  } catch {
    addError.value = 'The server could not be reached. Check the project list before you try again.';
  } finally {
    adding.value = false;
  }
};

const close = () => { if (!adding.value) emit('close'); };
const onKeydown = (event: KeyboardEvent) => {
  if (event.key === 'Escape') { event.preventDefault(); close(); return; }
  if (event.key !== 'Tab' || !dialog.value) return;
  const items = [...dialog.value.querySelectorAll<HTMLElement>('a[href], button:not(:disabled), input:not(:disabled)')];
  const edge = event.shiftKey ? items[0] : items[items.length - 1];
  if (document.activeElement === edge) { event.preventDefault(); (event.shiftKey ? items[items.length - 1] : items[0])?.focus(); }
};
onMounted(async () => { void load(); await nextTick(); searchInput.value?.focus(); });
onBeforeUnmount(() => { clearTimeout(timer); request += 1; opener?.focus?.(); });
</script>

<template>
  <div class="gp-layer" @keydown="onKeydown">
    <div class="gp-backdrop" @click="close" />
    <section ref="dialog" class="gp" role="dialog" aria-modal="true" aria-labelledby="git-picker-title">
      <header class="gp-head">
        <div>
          <h2 id="git-picker-title">Add from {{ provider.label }}</h2>
          <p>{{ provider.host }}</p>
        </div>
        <button type="button" class="app-icon-btn" aria-label="Close" title="Close" :disabled="adding" @click="close"><X aria-hidden="true" /></button>
      </header>

      <div v-if="added" class="gp-body gp-stack" role="status">
        <p class="gp-title">{{ added.project_id }} was added.</p>
        <p v-if="added.synced">The code is synced. Indexing continues in the background.</p>
        <p v-else class="gp-warn"><TriangleAlert aria-hidden="true" />{{ added.detail || 'The first sync did not finish. Start it again under Git source in Knowledge base.' }}</p>
        <p v-if="added.private">This repository is private. To keep it updated after you sign out, save an access token under Git source in Knowledge base.</p>
        <div class="gp-actions"><button type="button" class="app-btn-primary" @click="close">Done</button></div>
      </div>

      <form v-else-if="chosen" class="gp-body gp-stack" @submit.prevent="add">
        <p class="gp-title">{{ chosen.path }}</p>
        <p>Branch <code>{{ chosen.default_branch }}</code> is synced. Other members of the repository get access when they sign in.</p>
        <label class="gp-label" for="git-project-id">Project ID</label>
        <div class="app-field-group"><input id="git-project-id" v-model="projectId" class="w-full" maxlength="128" autocomplete="off" spellcheck="false" :disabled="adding" :aria-invalid="!!idError" aria-describedby="git-project-error" /></div>
        <p v-if="idError || addError" id="git-project-error" class="gp-warn" role="alert"><TriangleAlert aria-hidden="true" />{{ addError || idError }}</p>
        <div class="gp-actions">
          <button type="button" class="ps-access" :disabled="adding" @click="chosen = null">Back</button>
          <button type="submit" class="app-btn-primary" :disabled="adding || !projectId.trim() || !!idError">
            <LoaderCircle v-if="adding" class="ps-spin h-3.5 w-3.5" aria-hidden="true" />{{ adding ? 'Adding…' : 'Add project' }}
          </button>
        </div>
      </form>

      <template v-else>
        <div v-if="!reconnect && canAdd" class="ps-search">
          <Search aria-hidden="true" />
          <input ref="searchInput" v-model="search" type="text" autocomplete="off" spellcheck="false" placeholder="Find a repository…" aria-label="Find a repository" />
        </div>
        <div class="gp-body" :aria-busy="loading">
          <p v-if="message" class="gp-warn gp-note" role="status"><TriangleAlert aria-hidden="true" />{{ message }}</p>
          <a v-if="reconnect" :href="loginUrl" class="app-btn-primary gp-note">Connect to {{ provider.label }}</a>
          <p v-else-if="loading && !repositories.length" class="ps-empty"><LoaderCircle class="ps-spin" aria-hidden="true" />Loading repositories…</p>
          <p v-else-if="!message && !repositories.length" class="ps-empty">No repositories you can write to were found.</p>
          <button v-for="repository in repositories" :key="repository.path" type="button" class="ps-proj" :disabled="repository.connected"
            :title="repository.connected ? 'Already a project. Refresh your access to open it.' : repository.path" @click="choose(repository)">
            <Lock v-if="repository.private" class="gp-icon" aria-label="Private" /><GitBranch v-else class="gp-icon" aria-hidden="true" />
            <span>{{ repository.path }}</span>
            <small v-if="repository.connected">already added</small>
          </button>
        </div>
        <footer v-if="!reconnect" class="ps-foot">
          <span>Were you just added to a repository?</span>
          <a :href="loginUrl" class="ps-access"><RefreshCw aria-hidden="true" />Refresh access</a>
        </footer>
      </template>
    </section>
  </div>
</template>
