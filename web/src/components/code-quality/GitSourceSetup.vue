<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { GitBranch, LoaderCircle, RefreshCw, Save, ShieldCheck, Unplug, KeyRound, Download, Cpu, CircleAlert, Search, Webhook, Copy } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import { handshakeSummary, offerRegistration, STEP_LABEL, stepTone, type HandshakeView } from '../../utils/gitHandshake';
import { toastMessage } from '../../composables/useToasts';

type Source = { project_id: string; repository: string; remote_url?: string | null; branch: string; status: string; last_commit_sha?: string | null; last_revision_id?: string | null; error_code?: string | null; credential_id: string;
  webhook_secret_set_at?: string | null; webhook_verified_at?: string | null; shared_with?: string[] };
// A token already saved for another of the user's projects on the same Git host (never carries the credential itself).
type SharedToken = { project_id: string; repository: string; projects: string[] };
// A secret generated in this tab, shown once (git-source-handshake clauses 1-4); a reload shows only that one is set.
type WebhookSetup = { secret: string; provider: 'gitlab' | 'github'; set_at: string; webhook_url: string; events: string[] };
type BranchInfo = { name: string; commit: string; is_default: boolean };
type RemoteSummary = { repository: string; host: string; name: string; transport: 'https' | 'ssh'; url: string; default_branch: string | null;
  branch_count: number; tag_count: number; head_commit: string | null; branches: BranchInfo[]; truncated: boolean };
const props = defineProps<{ defaultProjectId?: string }>();
const projectId = ref('');
const repository = ref('');
const branch = ref('main');
const token = ref('');
const source = ref<Source | null>(null);
const credentialSaved = ref(false);
const inspectToken = ref('');
const sharedTokens = ref<SharedToken[]>([]);
const sharedFrom = ref('');
const sharedHost = ref('');
const hostOf = (url: string) => { try { return new URL(url).host; } catch { return url.replace(/^[\w.-]+@/, '').split(/[:/]/)[0]; } };
const summary = ref<RemoteSummary | null>(null);
const inspectedUrl = ref('');
const inspecting = ref(false);
const isSsh = computed(() => /^(ssh:\/\/|[\w.-]+@[\w.-]+:(?!\/\/))/.test(repository.value.trim()));
// A branch can be saved only from the list fetched for the URL that is currently typed.
const inspectionCurrent = computed(() => summary.value !== null && inspectedUrl.value === repository.value.trim());
const selectedCommit = computed(() => summary.value?.branches.find((item) => item.name === branch.value)?.commit || '');
const busy = ref(false);
const webhook = ref<WebhookSetup | null>(null);
// The handshake (git-source-handshake clauses 9-15) and the address providers call (clause 16).
const handshake = ref<HandshakeView | null>(null);
const handshakeBusy = ref(false);
const address = ref<{ url: string; source: 'setting' | 'environment' | 'origin' } | null>(null);
const addressDraft = ref('');
const editingAddress = ref(false);
const ADDRESS_SOURCE = { setting: 'saved by an administrator', environment: 'from GIT_WEBHOOK_PUBLIC_URL', origin: 'the app address' };
const summaryLine = computed(() => (handshake.value ? handshakeSummary(handshake.value) : null));
const message = toastMessage('success');
const error = toastMessage('error');
const emit = defineEmits<{ revisionReady: [projectId: string, revisionId: string] }>();

const request = async (path: string, init?: RequestInit) => {
  const response = await makeRequest(path, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || 'Git source operation failed.');
  return data;
};
const sourceUrl = () => `/api/code-quality/projects/${encodeURIComponent(projectId.value.trim())}/git-source`;
const loadSource = async () => {
  if (!projectId.value.trim()) return;
  const data = await request(sourceUrl());
  source.value = data.source || null;
  if (source.value) {
    repository.value = source.value.remote_url || source.value.repository;
    branch.value = source.value.branch;
    const credential = await request(`${sourceUrl()}/credential`);
    credentialSaved.value = credential.saved === true;
    if (!credentialSaved.value) void loadShared(source.value.remote_url || source.value.repository);
    else sharedTokens.value = [];
    if (source.value.status === 'ready' && source.value.last_revision_id) emit('revisionReady', source.value.project_id, source.value.last_revision_id);
    void loadAddress();
    void checkHandshake(true);
  } else {
    credentialSaved.value = false;
  }
};
// Follows the project chosen in the header switcher.
watch(() => props.defaultProjectId, async (value) => {
  const next = (value || '').trim();
  if (next === projectId.value) return;
  projectId.value = next;
  source.value = null;
  webhook.value = null;
  handshake.value = null;
  repository.value = '';
  branch.value = 'main';
  token.value = '';
  inspectToken.value = ''; sharedTokens.value = []; sharedFrom.value = ''; sharedHost.value = '';
  summary.value = null;
  inspectedUrl.value = '';
  credentialSaved.value = false;
  message.value = '';
  error.value = '';
  if (next) await loadSource().catch((cause: any) => { error.value = cause?.message || 'Git source operation failed.'; });
}, { immediate: true });
const fetchRepository = async () => {
  const url = repository.value.trim();
  if (!url || !projectId.value.trim()) return;
  inspecting.value = true; error.value = ''; message.value = '';
  try {
    if (!sharedTokens.value.length || hostOf(url) !== sharedHost.value) await loadShared(url);
    sharedHost.value = hostOf(url);
    const reuse = sharedFrom.value && !inspectToken.value && !isSsh.value;
    const data: RemoteSummary = await request(`${sourceUrl()}/inspect`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repository: url, ...(inspectToken.value && !isSsh.value ? { token: inspectToken.value } : {}), ...(reuse ? { use_saved_token_from: sharedFrom.value } : {}) }) });
    summary.value = data; inspectedUrl.value = url;
    const names = new Set(data.branches.map((item) => item.name));
    if (!names.has(branch.value)) branch.value = data.default_branch && names.has(data.default_branch) ? data.default_branch : (data.branches[0]?.name || '');
    if (!data.branches.length) error.value = 'This repository has no branches to fetch.';
  } catch (cause: any) { summary.value = null; inspectedUrl.value = ''; error.value = cause?.message || 'The repository could not be inspected.'; }
  finally { inspecting.value = false; }
};
// Typing another project ID drops the previous project's source and loads the new one's, if it has any.
const loadShared = async (url: string) => {
  sharedTokens.value = []; sharedFrom.value = '';
  if (!url || isSsh.value || !projectId.value.trim()) return;
  try {
    const data = await request(`${sourceUrl()}/shared-credentials?repository=${encodeURIComponent(url)}`);
    sharedTokens.value = data.sources || [];
  } catch { sharedTokens.value = []; }
};
const sharedLabel = (item: SharedToken) => item.projects.join(', ');
const projectChanged = async () => {
  projectId.value = projectId.value.trim();
  source.value = null; webhook.value = null; handshake.value = null; credentialSaved.value = false; message.value = ''; error.value = '';
  if (projectId.value) await loadSource().catch((cause: any) => { error.value = cause?.message || 'Git source operation failed.'; });
};
const saveSource = async () => {
  busy.value = true; error.value = ''; message.value = '';
  try {
    const data = await request(sourceUrl(), { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repository: repository.value.trim(), branch: branch.value.trim(), ...(sharedFrom.value && !isSsh.value ? { reuse_credential_from: sharedFrom.value } : {}) }) });
    source.value = data.source;
    // A token typed to list the branches is the one this repository needs: keep it instead of asking again.
    let kept = false;
    if (inspectToken.value && !isSsh.value && !sharedFrom.value) {
      await request(`${sourceUrl()}/credential`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token: inspectToken.value }) });
      kept = true;
    }
    const status = await request(`${sourceUrl()}/credential`);
    credentialSaved.value = status.saved === true;
    message.value = kept ? 'Repository and branch saved. The token is saved too; other projects on this host can reuse it.' : sharedFrom.value ? 'Repository and branch saved, using the token saved for this host.' : 'Repository and branch saved.';
    inspectToken.value = ''; sharedFrom.value = '';
  } catch (cause: any) { error.value = cause?.message || 'Repository settings could not be saved.'; }
  finally { busy.value = false; }
};
// Attaches the token another project already saved for this host; nothing is typed or copied.
const useSharedToken = async (from: string) => {
  if (!source.value) return;
  busy.value = true; error.value = ''; message.value = '';
  try {
    const data = await request(sourceUrl(), { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ repository: source.value.remote_url || source.value.repository, branch: source.value.branch, reuse_credential_from: from }) });
    source.value = data.source;
    credentialSaved.value = (await request(`${sourceUrl()}/credential`)).saved === true;
    sharedTokens.value = [];
    message.value = 'Using the token saved for this host.';
  } catch (cause: any) { error.value = cause?.message || 'The saved token could not be used.'; }
  finally { busy.value = false; }
};
const saveToken = async () => {
  if (!token.value || !source.value) return;
  busy.value = true; error.value = ''; message.value = '';
  try {
    await request(`${sourceUrl()}/credential`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token: token.value }) });
    token.value = ''; credentialSaved.value = true; message.value = 'Token saved.';
  } catch (cause: any) { error.value = cause?.message || 'GitHub token could not be saved.'; }
  finally { busy.value = false; }
};
const removeToken = async () => {
  if (!source.value) return;
  busy.value = true; error.value = ''; message.value = '';
  try {
    await request(`${sourceUrl()}/credential`, { method: 'DELETE' });
    const unlinked = (source.value.shared_with?.length ?? 0) > 0;
    credentialSaved.value = false; message.value = unlinked ? 'This project no longer uses the shared token. The other projects keep it.' : 'Saved GitHub token removed.';
    if (unlinked) { await loadSource(); }
  } catch (cause: any) { error.value = cause?.message || 'GitHub token could not be removed.'; }
  finally { busy.value = false; }
};
const generateWebhookSecret = async () => {
  if (!source.value) return;
  if (source.value.webhook_secret_set_at && !window.confirm(
    'Replace the webhook secret? The provider\'s webhook stops verifying until you enter the new secret there.')) return;
  busy.value = true; error.value = ''; message.value = '';
  try {
    webhook.value = await request(`${sourceUrl()}/webhook-secret`, { method: 'POST' });
    source.value = { ...source.value, webhook_secret_set_at: webhook.value!.set_at, webhook_verified_at: null };
    message.value = 'Webhook secret set. Copy it now: it is not shown again.';
  } catch (cause: any) { error.value = cause?.message || 'The webhook secret could not be set.'; }
  finally { busy.value = false; }
};
const loadAddress = async () => {
  try { address.value = await request('/api/code-quality/git-webhook-address'); } catch { address.value = null; }
};
const saveAddress = async () => {
  busy.value = true; error.value = ''; message.value = '';
  try {
    address.value = await request('/api/code-quality/git-webhook-address', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: addressDraft.value.trim() || null }) });
    editingAddress.value = false;
    message.value = 'Webhook address saved. Register or update each webhook so providers use it.';
  } catch (cause: any) { error.value = cause?.message || 'The webhook address could not be saved.'; }
  finally { busy.value = false; }
};
// Reading never sends anything; running asks the provider for a test delivery and waits for it (up to 30 s).
const handshakeUrl = () => `${sourceUrl()}/handshake`;
const checkHandshake = async (quiet = false) => {
  if (!source.value) return;
  handshakeBusy.value = true; if (!quiet) { error.value = ''; message.value = ''; }
  try { handshake.value = await request(handshakeUrl()); }
  catch (cause: any) { if (!quiet) error.value = cause?.message || 'The handshake could not run.'; }
  finally { handshakeBusy.value = false; }
};
const runHandshake = async () => {
  handshakeBusy.value = true; error.value = ''; message.value = '';
  try {
    handshake.value = await request(handshakeUrl(), { method: 'POST' });
    await loadSource();
  } catch (cause: any) { error.value = cause?.message || 'The handshake could not run.'; }
  finally { handshakeBusy.value = false; }
};
const registerWebhook = async () => {
  if (!handshake.value || !window.confirm(`Add or update the webhook in ${handshake.value.provider === 'gitlab' ? 'GitLab' : 'GitHub'} `
    + `for ${handshake.value.webhook_url}? This changes the repository's settings and replaces this source's webhook secret.`)) return;
  handshakeBusy.value = true; error.value = ''; message.value = '';
  try {
    handshake.value = await request(`${handshakeUrl()}/register`, { method: 'POST' });
    webhook.value = null;
    message.value = 'Webhook registered with a new secret.';
    await loadSource();
  } catch (cause: any) { error.value = cause?.message || 'The webhook could not be registered.'; }
  finally { handshakeBusy.value = false; }
};
const copy = async (text: string, what: string) => {
  try { await navigator.clipboard.writeText(text); message.value = `${what} copied.`; }
  catch { error.value = `Copy failed; select the ${what.toLowerCase()} and copy it by hand.`; }
};
const synchronize = async () => {
  if (!source.value) return;
  busy.value = true; error.value = ''; message.value = '';
  try {
    const result = await request(`${sourceUrl()}/sync`, { method: 'POST' });
    await loadSource();
    if (result.state === 'ready') emit('revisionReady', result.project_id, result.revision_id);
    message.value = `Fetched ${result.commit_sha.slice(0, 12)} · ${result.state}. Assessments unlock when indexing is ready.`;
  } catch (cause: any) { error.value = cause?.message || 'Git synchronization failed.'; }
  finally { busy.value = false; }
};
</script>

<template>
  <section class="kb-two git-source-grid" aria-labelledby="git-source-heading">
    <div class="kb-panel">
      <h2 id="git-source-heading" class="kb-panel-title"><GitBranch aria-hidden="true" />Git source</h2>
      <p class="kb-lead">Enter an HTTPS or SSH repository URL, fetch its branches, then choose the one to clone into an immutable source revision. A token is kept in this computer's credential store or, on a shared server, encrypted by DIA. It is never shown again.</p>
      <label class="kb-field">Project ID<input v-model="projectId" autocomplete="off" spellcheck="false" class="kb-input" placeholder="Project ID, or choose a project in the header" title="Defaults to the project chosen in the header; you can type another ID" @change="projectChanged" /></label>
      <label class="kb-field">Repository URL
        <span class="kb-inline">
          <input v-model="repository" autocomplete="off" spellcheck="false" class="kb-input git-url" placeholder="https://github.com/owner/repo.git or git@github.com:owner/repo.git" @keydown.enter.prevent="fetchRepository" />
          <button type="button" :disabled="inspecting || busy || !projectId.trim() || !repository.trim()" class="kb-btn" data-variant="primary" @click="fetchRepository"><LoaderCircle v-if="inspecting" class="kb-spin" aria-hidden="true" /><Search v-else aria-hidden="true" />Fetch</button>
        </span>
      </label>
      <label v-if="!isSsh" class="kb-field">Access token <em>(private HTTPS repositories, optional)</em><input v-model="inspectToken" type="password" autocomplete="new-password" class="kb-input" placeholder="Used to list branches and kept when you save" /></label>
      <div v-if="!isSsh && sharedTokens.length && !inspectToken" class="kb-rev-note git-shared" data-tone="ok" role="group" aria-label="Token saved for this host">
        <KeyRound aria-hidden="true" />
        <span class="min-w-0">A token is already saved for {{ hostOf(repository.trim()) }} (used by {{ sharedLabel(sharedTokens[0]) }}).</span>
        <label v-for="item in sharedTokens.slice(0, 1)" :key="item.project_id" class="git-shared-use"><input type="checkbox" :checked="sharedFrom === item.project_id" @change="sharedFrom = ($event.target as HTMLInputElement).checked ? item.project_id : ''" />Use it for this project</label>
      </div>
      <p v-else-if="isSsh" class="kb-hint"><KeyRound aria-hidden="true" />SSH uses the key loaded in your forwarded ssh-agent. Nothing is stored.</p>

      <div v-if="summary && inspectionCurrent" class="kb-status" aria-live="polite">
        <span class="kb-project-icon"><GitBranch aria-hidden="true" /></span>
        <div class="min-w-0">
          <p class="kb-status-name">{{ summary.name }} · {{ summary.host }}</p>
          <p class="kb-project-meta">{{ summary.transport.toUpperCase() }} · {{ summary.branch_count }} {{ summary.branch_count === 1 ? 'branch' : 'branches' }} · {{ summary.tag_count }} {{ summary.tag_count === 1 ? 'tag' : 'tags' }}<template v-if="summary.default_branch"> · default {{ summary.default_branch }}</template><template v-if="summary.head_commit"> · HEAD {{ summary.head_commit.slice(0, 12) }}</template></p>
        </div>
      </div>
      <label v-if="summary && inspectionCurrent && summary.branches.length" class="kb-field git-branch">Branch to clone
        <select v-model="branch" class="kb-input">
          <option v-for="item in summary.branches" :key="item.name" :value="item.name">{{ item.name }}{{ item.is_default ? ' (default)' : '' }} · {{ item.commit.slice(0, 7) }}</option>
        </select>
      </label>
      <p v-if="summary?.truncated && inspectionCurrent" class="kb-note">Showing the first {{ summary.branches.length }} of {{ summary.branch_count }} branches.</p>
      <p v-else-if="summary && !inspectionCurrent" class="kb-note">The URL changed. Fetch again to list its branches.</p>
      <div class="kb-btns git-actions">
        <button type="button" :disabled="busy || inspecting || !projectId.trim() || !inspectionCurrent || !branch" class="kb-btn" data-variant="primary" @click="saveSource"><LoaderCircle v-if="busy" class="kb-spin" aria-hidden="true" /><Save v-else aria-hidden="true" />Save repository<template v-if="inspectionCurrent && branch"> · {{ branch }}<template v-if="selectedCommit"> @ {{ selectedCommit.slice(0, 7) }}</template></template></button>
        <button type="button" :disabled="busy || !projectId.trim()" class="kb-btn" @click="loadSource"><RefreshCw aria-hidden="true" />Load settings</button>
      </div>
    </div>

    <div class="kb-panel">
      <template v-if="source">
        <div class="kb-status">
          <span class="kb-project-icon"><GitBranch aria-hidden="true" /></span>
          <div class="min-w-0">
            <p class="kb-status-name">{{ source.repository }} · {{ source.branch }}</p>
            <p class="kb-project-meta">Sync status: {{ source.status }}<template v-if="source.last_commit_sha"> · {{ source.last_commit_sha.slice(0, 12) }}</template></p>
          </div>
          <span v-if="!source.remote_url?.startsWith('ssh://')" class="kb-tag" :data-tone="credentialSaved ? 'ok' : 'warn'"><KeyRound aria-hidden="true" />{{ credentialSaved ? 'Token saved' : 'Token required' }}</span>
        </div>
        <p v-if="source.error_code" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />The last sync needs attention ({{ source.error_code }}).</p>
        <p v-if="!credentialSaved && sharedTokens.length && !source.remote_url?.startsWith('ssh://')" class="kb-rev-note git-shared" data-tone="ok">
          <KeyRound aria-hidden="true" />A token is already saved for {{ hostOf(source.remote_url || source.repository) }} (used by {{ sharedLabel(sharedTokens[0]) }}).
          <button type="button" :disabled="busy" class="kb-btn" data-variant="primary" @click="useSharedToken(sharedTokens[0].project_id)"><ShieldCheck aria-hidden="true" />Use it for this project</button>
        </p>
        <p v-if="credentialSaved && source.shared_with?.length" class="kb-note">This token is shared with {{ source.shared_with.join(', ') }}. Replacing it here changes it for them too.</p>
        <label v-if="source.remote_url?.startsWith('ssh://')" class="kb-field kb-field-spaced">Authentication<span class="kb-note">SSH · forwarded ssh-agent</span></label>
        <label v-else class="kb-field kb-field-spaced">Access token (fine-grained, read-only Contents)
          <span class="kb-inline">
            <input v-model="token" type="password" autocomplete="new-password" class="kb-input" placeholder="Read-only Contents access" />
            <button type="button" :disabled="busy || !token" class="kb-btn" @click="saveToken"><ShieldCheck aria-hidden="true" />Save token</button>
            <button v-if="credentialSaved" type="button" :disabled="busy" class="kb-btn" data-variant="danger" @click="removeToken"><Unplug aria-hidden="true" />{{ source.shared_with?.length ? 'Stop using shared token' : 'Remove' }}</button>
          </span>
        </label>
        <button type="button" :disabled="busy" class="kb-btn kb-btn-wide" data-variant="primary" @click="synchronize"><LoaderCircle v-if="busy" class="kb-spin" aria-hidden="true" /><RefreshCw v-else aria-hidden="true" />Fetch branch head and reconcile</button>
      </template>
      <template v-else>
        <h3 class="kb-panel-title kb-panel-title-sm">How syncing works</h3>
        <p class="kb-lead">Fetch a repository URL, pick a branch and save it to start. You can then fetch its latest commit whenever you like.</p>
      </template>

      <div v-if="source" class="git-webhook" aria-labelledby="git-webhook-heading">
        <h3 id="git-webhook-heading" class="kb-panel-title kb-panel-title-sm"><Webhook aria-hidden="true" />Webhook</h3>
        <p class="kb-project-meta">
          <template v-if="source.webhook_secret_set_at">Secret set {{ source.webhook_secret_set_at }}</template>
          <template v-else>No secret for this source yet; the server-wide secret applies, if one is configured.</template>
          <template v-if="source.webhook_verified_at"> · last verified delivery {{ source.webhook_verified_at }}</template>
        </p>
        <template v-if="webhook">
          <p class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />Copy the secret now. It is not shown again.</p>
          <label class="kb-field">URL
            <span class="kb-inline"><input :value="webhook.webhook_url" readonly class="kb-input" /><button type="button" class="kb-btn" @click="copy(webhook.webhook_url, 'URL')"><Copy aria-hidden="true" />Copy</button></span>
          </label>
          <label class="kb-field">Secret token
            <span class="kb-inline"><input :value="webhook.secret" readonly class="kb-input git-secret" spellcheck="false" /><button type="button" class="kb-btn" @click="copy(webhook.secret, 'Secret')"><Copy aria-hidden="true" />Copy</button></span>
          </label>
          <p class="kb-note">Turn on: {{ webhook.events.join(', ') }}<template v-if="webhook.provider === 'github'">, with content type <code>application/json</code></template>.</p>
        </template>
        <button type="button" :disabled="busy" class="kb-btn kb-btn-wide" @click="generateWebhookSecret"><KeyRound aria-hidden="true" />{{ source.webhook_secret_set_at ? 'Regenerate secret' : 'Generate secret' }}</button>

        <h4 class="git-subtitle">Handshake</h4>
        <p v-if="address" class="kb-project-meta">Providers call <code>{{ address.url }}</code> ({{ ADDRESS_SOURCE[address.source] }}).
          <button v-if="!editingAddress" type="button" class="git-link" @click="editingAddress = true; addressDraft = address.source === 'setting' ? address.url : ''">Change</button></p>
        <form v-if="editingAddress" class="kb-inline git-address" @submit.prevent="saveAddress">
          <input v-model="addressDraft" class="kb-input" placeholder="https://dia.example.com (empty restores the default)" spellcheck="false" />
          <button type="submit" :disabled="busy" class="kb-btn"><Save aria-hidden="true" />Save</button>
          <button type="button" class="kb-btn" @click="editingAddress = false">Cancel</button>
        </form>
        <p v-if="summaryLine" class="kb-rev-note" :data-tone="summaryLine.done ? 'ok' : 'warn'"><ShieldCheck v-if="summaryLine.done" aria-hidden="true" /><CircleAlert v-else aria-hidden="true" />{{ summaryLine.text }}</p>
        <ol v-if="handshake" class="git-steps">
          <li v-for="item in handshake.steps" :key="item.name">
            <span class="kb-tag" :data-tone="stepTone(item.state)">{{ item.state }}</span>
            <span class="min-w-0"><b>{{ STEP_LABEL[item.name] }}</b><template v-if="item.reason"> · {{ item.reason }}</template>
              <span v-if="item.fix" class="git-fix">Fix: {{ item.fix }}</span></span>
          </li>
        </ol>
        <p v-if="handshake?.manual" class="kb-note">Add it by hand: URL <code>{{ handshake.manual.webhook_url }}</code>, events {{ handshake.manual.events.join(', ') }}, and the secret from Generate secret.</p>
        <div class="kb-btns">
          <button type="button" :disabled="handshakeBusy" class="kb-btn" @click="checkHandshake()"><RefreshCw aria-hidden="true" />Check</button>
          <button type="button" :disabled="handshakeBusy" class="kb-btn" @click="runHandshake"><LoaderCircle v-if="handshakeBusy" class="kb-spin" aria-hidden="true" /><Webhook v-else aria-hidden="true" />Send test delivery</button>
          <button v-if="handshake && offerRegistration(handshake)" type="button" :disabled="handshakeBusy" class="kb-btn" data-variant="primary" @click="registerWebhook"><Webhook aria-hidden="true" />Register webhook</button>
        </div>
      </div>

      <div class="kb-steps">
        <div class="kb-step"><b><Download aria-hidden="true" />1 · Fetch</b>The branch head becomes a new revision.</div>
        <div class="kb-step"><b><Cpu aria-hidden="true" />2 · Index</b>It's queued for indexing automatically.</div>
        <div class="kb-step"><b><ShieldCheck aria-hidden="true" />3 · Assess</b>Code quality can use it once indexing is ready.</div>
      </div>
      <p class="kb-note">Public HTTPS repositories work without a token. Private ones need an access token with read access, or use an SSH URL with a key in your ssh-agent. Push webhooks are optional notifications (set a webhook secret on the web server); sync always fetches the branch itself.</p>
    </div>
  </section>
</template>

<style scoped>
.git-source-grid { grid-template-columns: repeat(auto-fit, minmax(min(30rem, 100%), 1fr)); }
.git-url { min-width: 14rem; }
.kb-hint { display: flex; align-items: center; gap: 0.5rem; margin: 0 0 0.75rem; font-size: 0.75rem; line-height: 1.5; color: var(--shell-text-3); }
.kb-hint svg { width: 0.875rem; height: 0.875rem; flex: none; }
.kb-status { margin: 0.25rem 0 1rem; }
.git-branch { margin-bottom: 1rem; }
.git-webhook { margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid var(--shell-line); }
.git-subtitle { margin: 1.25rem 0 0.5rem; font-size: 0.8125rem; font-weight: 600; color: var(--shell-text-1); }
.git-link { margin-left: 0.25rem; color: var(--accent-primary); text-decoration: underline; }
.git-address { margin-bottom: 0.75rem; }
.git-steps { display: grid; gap: 0.5rem; margin: 0.5rem 0 0.75rem; padding: 0; list-style: none; font-size: 0.75rem; color: var(--shell-text-2); }
.git-steps li { display: flex; align-items: flex-start; gap: 0.5rem; }
.git-fix { display: block; color: var(--shell-text-3); }
.git-secret { font-family: var(--font-mono, ui-monospace, monospace); }
.git-shared { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin-bottom: 0.75rem; }
.git-shared-use { display: inline-flex; align-items: center; gap: 0.375rem; font-size: 0.75rem; }
.git-actions { margin-top: 0.25rem; padding-top: 1rem; border-top: 1px solid var(--shell-line); }
</style>
