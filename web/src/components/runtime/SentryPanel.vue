<script setup lang="ts">
// Sentry as a runtime evidence source for one project: connection, sync status and imported issues.
// Contract: .archcore/runtime-telemetry/sentry-runtime-evidence.spec.md
import { AlertTriangle, Bug, Check, ExternalLink, RefreshCw, Trash2 } from 'lucide-vue-next';
import { computed, onUnmounted, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';

const props = defineProps<{ projectId: string }>();

type Connection = { base_url: string; organization: string; sentry_project: string; credential_id: string;
  traces_sample_rate?: number | null; updated_at?: string };
type Frame = { path: string; function?: string | null; line?: number | null; symbol_id?: string | null; unresolved?: boolean };
type Issue = {
  issue_id: string; exception_type: string; normalized_message: string; frames: Frame[]; symbol_id: string | null;
  count: number; last_seen: string | null; permalink: string | null; release: string | null; release_unmatched: boolean;
  environment: string | null;
};
type Run = { id: string; status: string; detail?: string | null; error?: string | null; error_code?: string | null;
  created_at: string; finished_at?: string | null; trigger: string };

const connection = ref<Connection | null>(null);
const tokenSaved = ref(false);
const tokenDetail = ref('');
const issues = ref<Issue[]>([]);
const lastRun = ref<Run | null>(null);
const loading = ref(false);
const saving = ref(false);
const editing = ref(false);
const error = ref('');
const form = ref({ base_url: 'https://sentry.io', organization: '', sentry_project: '', token: '', sample_rate: '' });
let pollTimer: number | undefined;

const base = computed(() => `/api/runtime/projects/${encodeURIComponent(props.projectId)}`);
const syncing = computed(() => lastRun.value?.status === 'running' || lastRun.value?.status === 'queued');
const detailOf = async (response: Response, fallback: string) => {
  const data = await response.json().catch(() => ({})) as any;
  const detail = data?.detail;
  return typeof detail === 'string' ? detail : detail?.message || fallback;
};

const loadRuns = async () => {
  const response = await makeRequest(`${base.value}/runs?type=sentry_sync&limit=1`);
  if (!response.ok) return;
  const { runs = [] } = await response.json().catch(() => ({})) as { runs?: Run[] };
  lastRun.value = runs[0] ?? null;
};
const loadIssues = async () => {
  const response = await makeRequest(`${base.value}/sentry/issues?limit=50`);
  if (!response.ok) { error.value = await detailOf(response, 'Sentry issues are unavailable.'); return; }
  issues.value = ((await response.json().catch(() => ({}))) as { issues?: Issue[] }).issues ?? [];
};
const load = async () => {
  loading.value = true; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/sentry`);
    if (!response.ok) { error.value = await detailOf(response, 'Sentry settings are unavailable.'); return; }
    const data = await response.json() as { connection: Connection | null; credential?: { saved?: boolean; detail?: string } };
    connection.value = data.connection;
    tokenSaved.value = Boolean(data.credential?.saved);
    tokenDetail.value = data.credential?.detail || '';
    editing.value = !data.connection;
    if (data.connection) {
      form.value = { base_url: data.connection.base_url, organization: data.connection.organization,
        sentry_project: data.connection.sentry_project, token: '',
        sample_rate: data.connection.traces_sample_rate == null ? '' : String(data.connection.traces_sample_rate) };
      await Promise.all([loadIssues(), loadRuns()]);
      if (syncing.value) poll();
    } else {
      form.value = { base_url: 'https://sentry.io', organization: '', sentry_project: '', token: '', sample_rate: '' };
      issues.value = []; lastRun.value = null;
    }
  } catch { error.value = 'Sentry settings are unavailable.'; }
  finally { loading.value = false; }
};

const save = async () => {
  saving.value = true; error.value = '';
  try {
    const { sample_rate: sampleRate, ...fields } = form.value;
    const response = await makeRequest(`${base.value}/sentry`, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      // A number input's v-model yields a number once filled, and '' when cleared.
      body: JSON.stringify({ ...fields, traces_sample_rate: String(sampleRate ?? '').trim() ? Number(sampleRate) : null }) });
    if (!response.ok) { error.value = await detailOf(response, 'Sentry settings could not be saved.'); return; }
    form.value.token = '';
    await load();
  } finally { saving.value = false; }
};
const remove = async () => {
  saving.value = true; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/sentry`, { method: 'DELETE' });
    if (!response.ok) { error.value = await detailOf(response, 'The Sentry connection could not be removed.'); return; }
    await load();
  } finally { saving.value = false; }
};
const poll = () => {
  window.clearTimeout(pollTimer);
  pollTimer = window.setTimeout(async () => {
    await loadRuns();
    if (syncing.value) poll(); else await loadIssues();
  }, 3000);
};
const syncNow = async () => {
  error.value = '';
  const response = await makeRequest(`${base.value}/sentry/sync`, { method: 'POST' });
  if (!response.ok && response.status !== 409) { error.value = await detailOf(response, 'The Sentry sync could not start.'); return; }
  await loadRuns();
  poll();
};

const thrownAt = (issue: Issue) => issue.symbol_id
  || (issue.frames[0] ? `${issue.frames[0].path}:${issue.frames[0].line ?? '?'} (unresolved)` : 'no in-app frame');
const when = (value?: string | null) => value ? new Date(value).toLocaleString() : '—';
const runLabel = computed(() => {
  const run = lastRun.value;
  if (!run) return 'Not synced yet';
  if (run.status === 'running' || run.status === 'queued') return 'Syncing…';
  if (run.status === 'succeeded') return `${run.error_code === 'sentry_rate_limited' ? 'Paused at the rate limit' : 'Synced'} ${when(run.finished_at)}${run.detail ? ` · ${run.detail}` : ''}`;
  return `Last sync failed ${when(run.finished_at)}`;
});

watch(() => props.projectId, () => { window.clearTimeout(pollTimer); void load(); }, { immediate: true });
onUnmounted(() => window.clearTimeout(pollTimer));
</script>

<template>
  <section class="rt-card" aria-labelledby="rt-sentry-title">
    <div class="rt-sec-head">
      <h2 id="rt-sentry-title" class="rt-sec-title"><Bug aria-hidden="true" />Sentry</h2>
      <span v-if="connection" class="rt-tag" :data-tone="tokenSaved ? 'ok' : 'warn'">
        <Check v-if="tokenSaved" aria-hidden="true" /><AlertTriangle v-else aria-hidden="true" />
        {{ connection.organization }}/{{ connection.sentry_project }}
      </span>
      <span class="rt-hint rt-m0 rt-push">Errors this project reports to Sentry, linked to code. Syncs every 10 minutes.</span>
    </div>

    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="connection && !tokenSaved" class="rt-note" data-tone="warn"><AlertTriangle aria-hidden="true" />
      <span>{{ tokenDetail || 'No Sentry token is saved on this computer. Enter one below and save.' }}</span></p>

    <form v-if="editing || !connection" class="sn-form" @submit.prevent="save">
      <label>Sentry URL<input v-model.trim="form.base_url" type="url" required placeholder="https://sentry.io" autocomplete="off" /></label>
      <label>Organization slug<input v-model.trim="form.organization" required pattern="[a-z0-9][a-z0-9_-]*" autocomplete="off" /></label>
      <label>Project slug<input v-model.trim="form.sentry_project" required pattern="[a-z0-9][a-z0-9_-]*" autocomplete="off" /></label>
      <label>Auth token
        <input v-model="form.token" type="password" autocomplete="new-password"
          :placeholder="connection ? 'Leave empty to keep the saved token' : 'Organization or internal-integration token'" :required="!connection" />
      </label>
      <label>Traces sample rate (optional)
        <input v-model.trim="form.sample_rate" type="number" min="0.0001" max="1" step="any" placeholder="e.g. 0.2, as in the SDK's traces_sample_rate" />
      </label>
      <p class="rt-hint sn-wide">The token is kept in this computer's credential store. It needs the <code>event:read</code>, <code>project:read</code> and <code>org:read</code> scopes. Only summaries are imported: exception type, a message with values removed, in-app frames and counts, plus request traces with their routes, methods and table names but no SQL or request data. Set the sample rate your SDK uses so Runtime can estimate real request volume.</p>
      <div class="rt-actions sn-wide">
        <button type="submit" class="rt-btn" data-variant="primary" :disabled="saving">Save connection</button>
        <button v-if="connection" type="button" class="rt-btn" :disabled="saving" @click="editing = false">Cancel</button>
      </div>
    </form>

    <template v-else>
      <div class="rt-actions">
        <button type="button" class="rt-btn rt-btn-sm" :disabled="syncing || !tokenSaved" @click="syncNow"><RefreshCw :class="{ 'rt-spin': syncing }" aria-hidden="true" />Sync now</button>
        <button type="button" class="rt-btn rt-btn-sm" @click="editing = true">Change connection</button>
        <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :disabled="saving" @click="remove"><Trash2 aria-hidden="true" />Disconnect</button>
        <span class="rt-hint rt-m0" aria-live="polite">{{ runLabel }}</span>
      </div>
      <p v-if="lastRun?.status === 'failed' && lastRun.error" class="rt-note" data-tone="bad"><AlertTriangle aria-hidden="true" /><span>{{ lastRun.error }}</span></p>

      <p v-if="loading" class="rt-hint">Loading Sentry issues…</p>
      <p v-else-if="!issues.length" class="rt-hint">No unresolved Sentry issues imported yet.</p>
      <div v-else class="sn-table-wrap">
        <table class="sn-table">
          <thead><tr><th scope="col">Error</th><th scope="col">Thrown at</th><th scope="col" class="sn-num">Events</th><th scope="col">Last seen</th><th scope="col"><span class="sr-only">Sentry link</span></th></tr></thead>
          <tbody>
            <tr v-for="issue in issues" :key="issue.issue_id">
              <td>
                <b class="rt-mono">{{ issue.exception_type }}</b>
                <p class="sn-msg">{{ issue.normalized_message }}</p>
                <span v-if="issue.release_unmatched" class="rt-tag" data-tone="warn" title="The release names no indexed revision; frames were matched against the latest one.">release not indexed</span>
              </td>
              <td class="rt-mono sn-sym" :data-unresolved="!issue.symbol_id">{{ thrownAt(issue) }}</td>
              <td class="sn-num">{{ issue.count }}</td>
              <td>{{ when(issue.last_seen) }}</td>
              <td><a v-if="issue.permalink" class="rt-link" :href="issue.permalink" target="_blank" rel="noopener noreferrer" :aria-label="`Open ${issue.exception_type} in Sentry`"><ExternalLink aria-hidden="true" /></a></td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<style scoped>
.sn-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(14rem, 100%), 1fr)); gap: .75rem; margin-top: .75rem; }
.sn-form label { display: grid; gap: .3rem; font-size: .8rem; font-weight: 600; }
.sn-form input { min-width: 0; padding: .45rem .6rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.sn-wide { grid-column: 1 / -1; }
.sn-table-wrap { margin-top: .75rem; overflow-x: auto; }
.sn-table { width: 100%; border-collapse: collapse; font-size: .82rem; }
.sn-table th { text-align: left; font-weight: 600; padding: .4rem .5rem; border-bottom: 1px solid var(--shell-line); }
.sn-table td { vertical-align: top; padding: .5rem; border-bottom: 1px solid var(--shell-line); }
.sn-msg { margin: .2rem 0; overflow-wrap: anywhere; }
.sn-sym { overflow-wrap: anywhere; max-width: 22rem; }
.sn-sym[data-unresolved="true"] { opacity: .7; }
.sn-num { text-align: right; font-variant-numeric: tabular-nums; }
.sn-table svg { width: 1rem; height: 1rem; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
