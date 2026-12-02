<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { consentChanged } from '../../bugReporting';
type State = {active:boolean; pending:number; lastIssue:number|null; problem:string|null};
const state = ref<State|null>(null), busy = ref(false), message = ref('');
async function update(active?: boolean) {
  busy.value = true;
  message.value = '';
  try {
    const response = await fetch('/api/bug-reporting', active === undefined ? {cache:'no-store'} : {
      method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({active}) });
    if (!response.ok) { message.value = response.status === 403 ? 'Only a global administrator can manage automatic bug reporting.' : 'Reporting settings are unavailable. Try again.'; return; }
    state.value = await response.json();
    if (active !== undefined) {
      window.dispatchEvent(new Event(consentChanged));
      try { localStorage.setItem(consentChanged, String(Date.now())); } catch { /* Focus also refreshes consent. */ }
    }
  } catch { message.value = 'Could not reach reporting settings. Try again.'; }
  finally { busy.value = false; }
}
onMounted(() => update());
</script>
<template>
  <section class="st-section" aria-label="Report delivery">
    <div class="st-card br-card">
      <p>Send unexpected Developer Assistant failures to the public GitHub issue tracker for <b>aminmh/developer-intelligence-assistant</b>. This applies to everyone on this installation.</p>
      <p>Example report: “UI: TypeError while rendering.” It includes the release, failure time and product code locations. Reports exclude prompts, project files and raw logs.</p>
    </div>
    <div v-if="state" class="st-card br-card">
      <div class="br-row">
        <div class="br-text">
          <strong id="br-label">Automatic reporting</strong>
          <span class="br-status" :data-on="state.active">{{ state.active ? 'Active' : 'Inactive' }}</span>
        </div>
        <button type="button" role="switch" class="br-switch" aria-labelledby="br-label" :aria-checked="state.active" :disabled="busy" @click="update(!state.active)"><i></i></button>
      </div>
      <p class="br-hint">Switching to Inactive discards pending reports. Issues already published remain on GitHub.</p>
      <p class="br-meta" aria-live="polite">Pending reports: <b>{{ state.pending }}</b>
        <span v-if="state.problem"> · {{ state.problem }}</span>
        <a v-if="state.lastIssue" :href="`https://github.com/aminmh/developer-intelligence-assistant/issues/${state.lastIssue}`" target="_blank" rel="noopener noreferrer"> · Last issue: #{{ state.lastIssue }}</a>
      </p>
    </div>
    <p v-if="message" role="status">{{ message }}</p>
    <div><button type="button" class="st-btn" :disabled="busy" @click="update()">{{ busy ? 'Loading…' : 'Refresh status' }}</button></div>
  </section>
</template>
