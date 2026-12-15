<script setup lang="ts">
// Framework release check (decision: framework-plugins-declare-verified-version-ranges, decision 6).
// Shows which framework versions the analysis is verified against and new releases it has not verified;
// a global administrator runs the check now or schedules it. The check only reports.
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { RefreshCw } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';

type Frequency = 'off' | 'daily' | 'weekly' | 'monthly';
type Row = { framework: string; package: string; newest: string | null; verified: string | null; supported: string | null;
  status: 'verified' | 'newer' | 'outside_range' | 'no_verified_release' | 'not_checked'; reason: string | null };
type Section = { package: string; section: string; mentions: string[]; citation: string };
type Notes = { framework: string; from: string; to: string;
  notes: { sections: Section[]; omitted: number; excerpts_read: number; reasons: string[] } };
type State = {
  settings: { frequency: Frequency; last_run_at: string | null; last_trigger: string | null; last_error: string | null };
  frequencies: Frequency[]; running: boolean; next_run_at: string | null; can_manage?: boolean;
  report: { checked_at: string; trigger?: string; packages: Row[]; frameworks: Notes[] } | null;
};

const state = ref<State | null>(null);
const busy = ref(false);
const message = ref('');
const failed = ref(false);
let poll: number | undefined;

const LABELS: Record<Frequency, string> = { off: 'Off (only when you press Update now)', daily: 'Daily', weekly: 'Weekly', monthly: 'Monthly' };
const STATUS: Record<Row['status'], string> = {
  verified: 'Verified', newer: 'Newer release, not yet verified', outside_range: 'Outside the verified range',
  no_verified_release: 'No version verified yet', not_checked: 'Not checked',
};
const say = (text: string, bad = false) => { message.value = text; failed.value = bad; };
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : 'never');
const attention = computed(() => (state.value?.report?.packages ?? []).filter((row) => row.status !== 'verified').length);

const apply = (next: State) => {
  state.value = next;
  window.clearTimeout(poll);
  if (next.running) poll = window.setTimeout(load, 3000);   // a check runs in the background; follow it
};
async function load() {
  try {
    const res = await makeRequest('/api/framework-updates', { cache: 'no-store' });
    if (!res.ok) throw new Error();
    const wasRunning = state.value?.running;
    apply(await res.json());
    if (wasRunning && !state.value?.running) {
      say(state.value?.settings.last_error ? `The check failed: ${state.value.settings.last_error}` : 'Check finished.',
        Boolean(state.value?.settings.last_error));
    }
  } catch { say('The framework release check could not be loaded.', true); }
}
async function send(path: string, init: RequestInit, done: string) {
  busy.value = true;
  say('');
  try {
    const res = await makeRequest(path, { ...init, headers: { 'Content-Type': 'application/json' } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      say(res.status === 403 ? 'Only a global administrator can change the framework release check.'
        : res.status === 409 ? 'A check is already running.' : (data.detail || 'The request failed.'), true);
      if (res.status === 409) await load();
      return;
    }
    apply(data);
    say(done);
  } catch { say('Could not reach the framework release check. Try again.', true); }
  finally { busy.value = false; }
}
const setFrequency = (event: Event) => send('/api/framework-updates/settings',
  { method: 'PUT', body: JSON.stringify({ frequency: (event.target as HTMLSelectElement).value }) }, 'Schedule saved.');
const updateNow = () => send('/api/framework-updates/check', { method: 'POST' }, 'Checking for new releases…');

onMounted(load);
onUnmounted(() => window.clearTimeout(poll));
</script>

<template>
  <section class="st-section" aria-label="Framework support">
    <div class="st-card br-card">
      <p>Code Quality, regression checks and the knowledge layer read Laravel, Symfony, Vue, React and Angular projects through framework plugins. Each plugin is verified against the framework versions its test fixtures cover; on other versions its findings are kept but marked unverified, and its errors become warnings.</p>
      <p>The release check looks up new releases on Packagist and npm and lists upgrade notes that mention what the plugins rely on. It contacts Packagist, npm and GitHub only when it runs, and it never changes what is verified: a developer adds a fixture for a new release (<code>just framework-watch</code>).</p>
    </div>

    <div v-if="state" class="st-card br-card">
      <div class="br-row fu-controls">
        <label class="fu-field">
          <strong>Check for new releases</strong>
          <select class="fu-select" :value="state.settings.frequency" :disabled="busy || !state.can_manage" @change="setFrequency">
            <option v-for="frequency in state.frequencies" :key="frequency" :value="frequency">{{ LABELS[frequency] }}</option>
          </select>
        </label>
        <button type="button" class="st-btn" data-variant="primary" :disabled="busy || state.running || !state.can_manage" @click="updateNow">
          <RefreshCw :class="{ 'fu-spin': state.running }" aria-hidden="true" />{{ state.running ? 'Checking…' : 'Update now' }}
        </button>
      </div>
      <p class="br-meta" aria-live="polite">
        Last checked: <b>{{ when(state.settings.last_run_at) }}</b><span v-if="state.settings.last_trigger"> ({{ state.settings.last_trigger }})</span>
        <span v-if="state.next_run_at"> · Next scheduled check: {{ when(state.next_run_at) }}</span>
        <span v-if="state.settings.last_error" class="fu-bad"> · {{ state.settings.last_error }}</span>
      </p>
      <p v-if="!state.can_manage" class="br-hint">Only a global administrator can change the schedule or run the check.</p>
    </div>

    <div v-if="state?.report" class="st-card br-card">
      <h3>Releases <span class="br-status" :data-on="attention === 0">{{ attention === 0 ? 'All verified' : `${attention} need attention` }}</span></h3>
      <div class="fu-table-wrap">
        <table class="fu-table">
          <thead><tr><th scope="col">Framework</th><th scope="col">Package</th><th scope="col">Newest release</th><th scope="col">Verified release</th><th scope="col">Verified range</th><th scope="col">Status</th></tr></thead>
          <tbody>
            <tr v-for="row in state.report.packages" :key="row.package" :data-status="row.status">
              <td>{{ row.framework }}</td><td><code>{{ row.package }}</code></td>
              <td>{{ row.newest ?? '—' }}</td><td>{{ row.verified ?? '—' }}</td><td>{{ row.supported ?? 'none' }}</td>
              <td><span class="fu-status" :data-status="row.status">{{ STATUS[row.status] }}</span><small v-if="row.reason"> {{ row.reason }}</small></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="br-meta">Checked {{ when(state.report.checked_at) }}.</p>
    </div>

    <div v-for="item in state?.report?.frameworks ?? []" :key="item.framework" class="st-card br-card">
      <h3>{{ item.framework }} {{ item.from }} → {{ item.to }}: upgrade notes</h3>
      <ul v-if="item.notes.sections.length" class="fu-notes">
        <li v-for="section in item.notes.sections" :key="section.citation">
          <a :href="section.citation" target="_blank" rel="noopener noreferrer">{{ section.package }} · {{ section.section || 'Untitled section' }}</a>
          mentions <code v-for="name in section.mentions" :key="name">{{ name }}</code>
        </li>
        <li v-if="item.notes.omitted">and {{ item.notes.omitted }} more</li>
      </ul>
      <p v-else-if="item.notes.excerpts_read">No upgrade note mentions what the plugin relies on ({{ item.notes.excerpts_read }} sections read).</p>
      <p v-else>No upgrade notes could be read for this release.</p>
      <details v-if="item.notes.reasons.length" class="fu-reasons"><summary>What could not be read</summary>
        <ul><li v-for="reason in item.notes.reasons" :key="reason">{{ reason }}</li></ul>
      </details>
    </div>

    <p v-if="message" role="status" :class="{ 'fu-bad': failed }">{{ message }}</p>
  </section>
</template>
