<script setup lang="ts">
/** Guided setup for the UI map's Live tab: steps written for this project and framework, and checks of what arrived. */
import { computed, onMounted, ref } from 'vue';
import { CircleAlert, CircleCheck, CircleDashed, Download, LoaderCircle, MonitorCheck, Wand2 } from 'lucide-vue-next';
import { makeRequest } from '../ui/makeRequest';
import {
  LOCAL_HELPER, applyLocally, backendOptions, changesPath, finishSteps, helperSupportsLiveSetup, helperSupportsLiveViews, patchFileName, patchPath,
  helperSupportsProbe, previewLocally, registerSite, stopTracking, trackedSites, type TrackedSite, setupChecks, setupSteps, testSetup,
  type HelperCalls, type VerifyStep, type ScreenSetup, type SetupChanges,
} from '../utils/liveSetup';
import { extensionPageLink } from '../utils/browserExtension';

const props = defineProps<{
  projectId: string;
  framework: string | null | undefined;
  inertia?: boolean;
  status: ScreenSetup | null;
  /** Only the checks that need attention, for a project whose views already arrive. */
  compact?: boolean;
  /** Projects the user can open: the back ends to choose from when the contracts name none. */
  projects?: string[];
}>();
defineEmits<{ (event: 'refresh'): void }>();

const steps = computed(() => { try { return setupSteps(props.projectId, { framework: props.framework, inertia: props.inertia }); } catch { return []; } });
const checks = computed(() => (props.status?.available ? setupChecks(props.status, props.projectId) : []));
const attention = computed(() => checks.value.filter((check) => check.state !== 'done'));
// Automatic setup: the changes Developer Assistant builds from the indexed code of both projects.
const backend = ref('');
const candidates = ref<string[]>([]);
const changes = ref<SetupChanges | null>(null);
const preparing = ref(false);
const prepareError = ref('');
const choices = computed(() => backendOptions(candidates.value, props.projects || [], props.projectId));
const steps2 = computed(() => (changes.value ? finishSteps(changes.value) : []));
const prepare = async () => {
  preparing.value = true; prepareError.value = ''; changes.value = null;
  try {
    const response = await makeRequest(changesPath(props.projectId, backend.value));
    const body = await response.json().catch(() => ({}));
    if (response.ok) { changes.value = body; return; }
    if (Array.isArray(body.candidates)) candidates.value = body.candidates;
    prepareError.value = response.status === 409 && !backend.value
      ? 'No API contract names the back end that serves this front end. Choose it below and prepare again.'
      : (typeof body.detail === 'string' ? body.detail : 'The changes could not be prepared.');
  } catch {
    prepareError.value = 'The changes could not be prepared.';
  } finally {
    preparing.value = false;
  }
};
const chooseBackend = (value: string) => { backend.value = value; changes.value = null; };
// Apply on this computer: only when a recent desktop helper runs here (a local install started with `just up`). The
// helper opens a folder chooser and its own approval dialog; this page never writes files.
const helperReady = ref(false);
const probeReady = ref(false);
const viewsReady = ref(false);
onMounted(async () => {
  try {
    const health = await fetch(`${LOCAL_HELPER}/health`, { cache: 'no-store', signal: AbortSignal.timeout(1500) });
    const info = await health.json();
    helperReady.value = helperSupportsLiveSetup(info);
    viewsReady.value = helperSupportsLiveViews(info);
    probeReady.value = helperSupportsProbe(info);
    if (viewsReady.value) {
      try {
        siteAddress.value = localStorage.getItem(addressKey.value) || '';
        const open = localStorage.getItem(openKey);
        trackOpen.value = open === null ? null : open === '1';
      } catch { /* storage blocked */ }
      void loadSites();
    }
  } catch { helperReady.value = false; viewsReady.value = false; probeReady.value = false; }
});
const helper: HelperCalls = {
  token: async () => {
    const response = await makeRequest('/api/runtime/setup-authorization', { method: 'POST' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || data.detail || 'The desktop helper is not authorized.');
    return String(data.token);
  },
  post: async (path, body, token) => {
    const response = await fetch(`${LOCAL_HELPER}${path}`, { method: 'POST', cache: 'no-store',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    return { ok: response.ok, status: response.status, body: await response.json().catch(() => ({})) };
  },
};
type Local = { state: 'choosing' | 'preview' | 'applying' | 'done' | 'error'; planId?: string; folder?: string; files?: string[]; git?: boolean; message?: string };
const local = ref<Record<string, Local>>({});
const chooseFolder = async (projectId: string, diff: string) => {
  local.value = { ...local.value, [projectId]: { state: 'choosing' } };
  try {
    const preview = await previewLocally(helper, projectId, diff);
    local.value = { ...local.value, [projectId]: { state: 'preview', ...preview } };
  } catch (cause: any) {
    local.value = { ...local.value, [projectId]: { state: 'error', message: cause?.message } };
  }
};
const applyHere = async (projectId: string) => {
  const current = local.value[projectId];
  if (!current?.planId) return;
  local.value = { ...local.value, [projectId]: { ...current, state: 'applying' } };
  try {
    local.value = { ...local.value, [projectId]: { state: 'done', message: await applyLocally(helper, current.planId) } };
  } catch (cause: any) {
    local.value = { ...local.value, [projectId]: { state: 'error', message: cause?.message } };
  }
};
// Test the setup: the helper asks the back end for its snippet and sends a test view from this computer; the API then
// reports what it stored. Failures stop at the first broken step with one fix.
const backendAddress = ref('');
const testing = ref(false);
const testError = ref('');
const testSteps = ref<VerifyStep[]>([]);
const runTest = async () => {
  testing.value = true; testError.value = ''; testSteps.value = [];
  try {
    testSteps.value = await testSetup(helper, async (trace, control) => {
      const query = new URLSearchParams({ trace_id: trace, ...(control ? { control_trace_id: control } : {}) });
      const response = await makeRequest(`/api/projects/${encodeURIComponent(props.projectId)}/screens-setup/verify?${query}`);
      return response.ok ? await response.json().catch(() => null) : null;
    }, props.projectId, backendAddress.value.trim());
  } catch (cause: any) {
    testError.value = cause?.message || 'The setup could not be tested.';
  } finally {
    testing.value = false;
  }
};
// Track on this computer: no change to the project. The helper learns which project and route templates a host belongs to;
// the Live screens extension then sends that host's views to the helper.
const addressKey = computed(() => `live-track-address:${props.projectId}`);
const openKey = 'live-track-open';
const siteAddress = ref('');
const trackOpen = ref<boolean | null>(null);       // null: follow the default (open until views arrive)
const sites = ref<TrackedSite[]>([]);
const mine = computed(() => sites.value.filter((site) => site.project_id === props.projectId));
const loadSites = async () => { try { sites.value = await trackedSites(helper); } catch { /* the list is a convenience */ } };
const remember = () => { try { localStorage.setItem(addressKey.value, siteAddress.value.trim()); } catch { /* storage blocked */ } };
const toggled = (event: Event) => {
  trackOpen.value = (event.target as HTMLDetailsElement).open;
  try { localStorage.setItem(openKey, trackOpen.value ? '1' : '0'); } catch { /* storage blocked */ }
};
const stop = async (host: string) => {
  try { await stopTracking(helper, host); await loadSites(); } catch (cause: any) { siteMessage.value = { tone: 'warn', text: cause?.message || 'Tracking could not be stopped.' }; }
};
const registering = ref(false);
const siteMessage = ref<{ tone: 'ok' | 'warn'; text: string } | null>(null);
const registerHere = async () => {
  registering.value = true; siteMessage.value = null;
  try {
    const response = await makeRequest(`/api/projects/${encodeURIComponent(props.projectId)}/ui-map`);
    const map = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof map.detail === 'string' ? map.detail : 'The route templates could not be read.');
    const site = await registerSite(helper, props.projectId, siteAddress.value, map);
    remember();
    void loadSites();
    siteMessage.value = { tone: 'ok', text: `${site.host} is registered with ${site.routes} route${site.routes === 1 ? '' : 's'}. Open it, click the extension, and press "Track this site".` };
  } catch (cause: any) {
    siteMessage.value = { tone: 'warn', text: cause?.message || 'The site could not be registered.' };
  } finally {
    registering.value = false;
  }
};
const copied = ref('');
const copy = async (key: string, text: string) => {
  try {
    await navigator.clipboard.writeText(text);
    copied.value = key;
    setTimeout(() => { if (copied.value === key) copied.value = ''; }, 1600);
  } catch { /* clipboard blocked */ }
};
</script>

<template>
  <details v-if="viewsReady" class="ls-auto ls-track" :open="trackOpen ?? !compact" aria-label="Track on this computer" @toggle="toggled">
    <summary><MonitorCheck aria-hidden="true" /> <b>Track on this computer</b> <span class="kb-note">{{ mine.length ? `tracking ${mine.map((site) => site.host).join(', ')}` : 'no change to the project' }}</span></summary>
    <p class="kb-note">Register the address you open the app at, <a class="ls-link" :href="extensionPageLink(projectId)">install the browser extension</a>, and press "Track this site" in it. Views reach this tab through the desktop helper; screens are named from this project's routes.</p>
    <div class="ls-row">
      <label class="ls-label">App address
        <input v-model="siteAddress" class="kb-input" type="url" placeholder="https://shop.example.localhost:4200" aria-label="Address you open the app at" @keydown.enter="registerHere">
      </label>
      <button type="button" class="kb-btn" :disabled="registering || !siteAddress.trim()" @click="registerHere"><LoaderCircle v-if="registering" class="kb-spin" aria-hidden="true" />Register this site</button>
    </div>
    <ul v-if="mine.length" class="ls-files" aria-label="Tracked sites">
      <li v-for="site in mine" :key="site.host">{{ site.host }} · {{ site.routes }} route{{ site.routes === 1 ? '' : 's' }} · {{ site.revision_id.slice(0, 12) }} <button type="button" class="kb-btn" @click="stop(site.host)">Stop tracking</button></li>
    </ul>
    <p v-if="siteMessage" class="kb-rev-note" :data-tone="siteMessage.tone"><CircleCheck v-if="siteMessage.tone === 'ok'" aria-hidden="true" /><CircleAlert v-else aria-hidden="true" />{{ siteMessage.text }}</p>
  </details>
  <section v-if="compact" v-show="attention.length" class="ls-setup" aria-label="Live setup check">
    <p v-for="check in attention" :key="check.text" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ check.text }}</p>
  </section>
  <section v-else class="ls-setup" aria-label="Set up live screen views">
    <h3 class="um-heading">Set up live screen views</h3>
    <section class="ls-auto" aria-label="Set it up automatically">
      <b><Wand2 aria-hidden="true" /> Set it up automatically</b>
      <p class="kb-note">Developer Assistant writes the changes for this front end and the back end that serves it from their indexed code. Download a patch for each repository and apply it; nothing is changed until you do.</p>
      <div class="ls-row">
        <label class="ls-label">Back end
          <select class="kb-input" :value="backend" aria-label="Back end that serves this front end" @change="chooseBackend(($event.target as HTMLSelectElement).value)">
            <option value="">Find it from the API contracts</option>
            <option v-for="id in choices" :key="id" :value="id">{{ id }}</option>
          </select>
        </label>
        <button type="button" class="kb-btn" :disabled="preparing" @click="prepare"><LoaderCircle v-if="preparing" class="kb-spin" aria-hidden="true" />Prepare the changes</button>
      </div>
      <p v-if="prepareError" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ prepareError }}</p>
      <template v-if="changes">
        <ul class="ls-repos">
          <li v-for="project in changes.projects" :key="project.role">
            <span><b>{{ project.role === 'frontend' ? 'Front end' : 'Back end' }}</b> {{ project.project_id }}<template v-if="project.commit_sha"> at {{ project.commit_sha.slice(0, 7) }}</template> · {{ project.files.length }} file{{ project.files.length === 1 ? '' : 's' }}</span>
            <a v-if="project.diff" class="kb-btn" :href="patchPath(projectId, changes.backend.project_id === projectId ? '' : backend || changes.backend.project_id, project.role)" :download="patchFileName(project.project_id)"><Download aria-hidden="true" />Download patch</a>
            <span v-else class="kb-note">Already set up.</span>
            <button v-if="project.diff && helperReady" type="button" class="kb-btn" :disabled="['choosing', 'applying'].includes(local[project.project_id]?.state || '')" @click="chooseFolder(project.project_id, project.diff)"><MonitorCheck aria-hidden="true" />Apply on this computer</button>
            <details v-if="project.files.length"><summary>Files it changes</summary><ul class="ls-files"><li v-for="file in project.files" :key="file">{{ file }}</li></ul></details>
            <div v-if="local[project.project_id]" class="ls-local" role="status">
              <p v-if="local[project.project_id].state === 'choosing'" class="kb-note"><LoaderCircle class="kb-spin" aria-hidden="true" />Choose the {{ project.project_id }} checkout in the folder dialog on your desktop.</p>
              <template v-else-if="local[project.project_id].state === 'preview'">
                <p class="kb-note">The patch applies to <b>{{ local[project.project_id].folder }}</b>{{ local[project.project_id].git ? ' (with git apply --3way)' : '' }}: {{ local[project.project_id].files?.join(', ') }}.</p>
                <button type="button" class="kb-btn" @click="applyHere(project.project_id)">Apply, after approving on your desktop</button>
              </template>
              <p v-else-if="local[project.project_id].state === 'applying'" class="kb-note"><LoaderCircle class="kb-spin" aria-hidden="true" />Approve the changes in the dialog on your desktop.</p>
              <p v-else-if="local[project.project_id].state === 'done'" class="kb-rev-note" data-tone="ok"><CircleCheck aria-hidden="true" />{{ local[project.project_id].message }}</p>
              <p v-else class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ local[project.project_id].message }}</p>
            </div>
          </li>
        </ul>
        <p v-if="changes.backend_hidden" class="kb-note">The back end, {{ changes.backend.project_id }}, is a project you cannot open, so only the front end's changes are shown.</p>
        <template v-if="steps2.length">
          <b>Then, in each repository</b>
          <div v-for="(step, index) in steps2" :key="step.where" class="ls-block">
            <span class="ls-file">{{ step.where }}</span>
            <div class="rt-cmd"><button type="button" class="rt-copy" :aria-label="`Copy the commands for ${step.where}`" @click="copy(`finish:${index}`, step.code)">{{ copied === `finish:${index}` ? 'Copied' : 'Copy' }}</button><pre><code>{{ step.code }}</code></pre></div>
          </div>
        </template>
        <p v-for="step in changes.manual" :key="step" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ step }}</p>
        <p v-for="note in changes.notes" :key="note" class="kb-note">{{ note }}</p>
      </template>
      <p class="kb-note">Or follow the steps below by hand.</p>
    </section>
    <section v-if="probeReady" class="ls-auto" aria-label="Test the setup">
      <b><MonitorCheck aria-hidden="true" /> Test the setup</b>
      <p class="kb-note">Sends one test view through the back end's relay from this computer and reports the first step that fails. Test views never appear in Live.</p>
      <div class="ls-row">
        <label class="ls-label">Back end address
          <input v-model="backendAddress" class="kb-input" type="url" placeholder="https://shop.example.localhost" aria-label="Back end address as your browser reaches it" @keydown.enter="runTest">
        </label>
        <button type="button" class="kb-btn" :disabled="testing || !backendAddress.trim()" @click="runTest"><LoaderCircle v-if="testing" class="kb-spin" aria-hidden="true" />Test the setup</button>
      </div>
      <p v-if="testError" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ testError }}</p>
      <ul v-if="testSteps.length" class="ls-checks" aria-label="Test results">
        <li v-for="step in testSteps.filter((item) => item.state !== 'skipped')" :key="step.id" :data-state="step.state === 'ok' ? 'done' : step.state === 'fail' ? 'warn' : 'todo'">
          <CircleCheck v-if="step.state === 'ok'" aria-hidden="true" />
          <CircleAlert v-else-if="step.state === 'fail'" aria-hidden="true" />
          <CircleDashed v-else aria-hidden="true" />
          <span>{{ step.text }}</span>
        </li>
      </ul>
    </section>
    <ul v-if="checks.length" class="ls-checks" aria-label="Setup checks">
      <li v-for="check in checks" :key="check.text" :data-state="check.state">
        <CircleCheck v-if="check.state === 'done'" aria-hidden="true" />
        <CircleAlert v-else-if="check.state === 'warn'" aria-hidden="true" />
        <CircleDashed v-else aria-hidden="true" />
        <span>{{ check.text }}</span>
      </li>
    </ul>
    <p v-else-if="status && !status.available" class="kb-note">{{ status.reason }}</p>
    <ol class="ls-steps">
      <li v-for="step in steps" :key="step.id">
        <b>{{ step.title }}</b>
        <p class="kb-note">{{ step.text }}</p>
        <div v-for="block in step.blocks" :key="block.id" class="ls-block">
          <span class="ls-file">{{ block.title }}</span>
          <div class="rt-cmd"><button type="button" class="rt-copy" :aria-label="`Copy ${block.title}`" @click="copy(`${step.id}:${block.id}`, block.code)">{{ copied === `${step.id}:${block.id}` ? 'Copied' : 'Copy' }}</button><pre><code>{{ block.code }}</code></pre></div>
        </div>
        <button v-if="step.id === 'check'" type="button" class="kb-btn" @click="$emit('refresh')">Check again</button>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.ls-setup { --rt-code: #080b16; display: grid; gap: 0.5rem; margin-top: 0.5rem; }
.ls-checks { display: grid; gap: 0.375rem; margin: 0; padding: 0; list-style: none; font-size: 0.8125rem; }
.ls-checks li { display: flex; gap: 0.5rem; align-items: flex-start; }
.ls-checks svg { flex: none; width: 1rem; height: 1rem; margin-top: 0.125rem; }
.ls-checks li[data-state='done'] svg { color: var(--tone-ok, #4ade80); }
.ls-checks li[data-state='warn'] svg { color: var(--tone-warn, #fbbf24); }
.ls-checks li[data-state='todo'] svg { color: var(--shell-muted, #94a3b8); }
.ls-setup > *, .ls-steps > li, .ls-block { min-width: 0; }   /* long code lines scroll inside their block */
.ls-steps { display: grid; gap: 0.875rem; margin: 0; padding-left: 1.25rem; font-size: 0.8125rem; }
.ls-steps > li > p { margin: 0.25rem 0 0; }
.ls-block { margin-top: 0.5rem; }
.ls-file { font-family: var(--font-mono); font-size: 0.6875rem; opacity: 0.75; }
.ls-steps .kb-btn { margin-top: 0.5rem; }
.ls-auto { display: grid; gap: 0.5rem; min-width: 0; padding: 0.75rem; border: 1px solid var(--shell-line); border-radius: 0.625rem; font-size: 0.8125rem; }
.ls-auto > b, .ls-auto > p { margin: 0; }
.ls-auto > b svg, .ls-repos .kb-btn svg { width: 0.875rem; height: 0.875rem; vertical-align: -0.125rem; }
.ls-row { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: flex-end; }
.ls-label { display: grid; gap: 0.25rem; font-size: 0.75rem; }
.ls-track { margin-top: 0.5rem; }
.ls-track > summary { cursor: pointer; display: flex; gap: 0.375rem; align-items: center; flex-wrap: wrap; }
.ls-track > summary svg { width: 0.875rem; height: 0.875rem; }
.ls-track > :not(summary) { margin-top: 0.5rem; }
.ls-repos { display: grid; gap: 0.5rem; margin: 0; padding: 0; list-style: none; }
.ls-repos > li { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; justify-content: space-between; min-width: 0; }
.ls-repos details, .ls-local { flex-basis: 100%; }
.ls-local p { margin: 0; }
.ls-local .kb-btn { margin-top: 0.375rem; }
.ls-files { margin: 0.25rem 0 0; padding-left: 1rem; font-family: var(--font-mono); font-size: 0.6875rem; }
.ls-link { color: inherit; text-decoration: underline; text-underline-offset: 0.15em; }
</style>
