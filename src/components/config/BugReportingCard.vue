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
    <p>Send unexpected Developer Assistant failures to the public GitHub issue tracker for <b>aminmh/developer-intelligence-assistant</b>. This applies to everyone on this installation.</p>
    <p>Example report: “UI: TypeError while rendering.” It includes the release, failure time and product code locations. Reports exclude prompts, project files and raw logs.</p>
    <template v-if="state">
      <label>Reporting <select :value="String(state.active)" :disabled="busy" @change="update(($event.target as HTMLSelectElement).value === 'true'); ($event.target as HTMLSelectElement).value = String(state.active)"><option value="false">Inactive</option><option value="true">Active</option></select></label>
      <p>Switching to Inactive discards pending reports. Issues already published remain on GitHub.</p>
      <p aria-live="polite">Pending: {{ state.pending }}. <span v-if="state.problem">{{ state.problem }}</span>
        <a v-if="state.lastIssue" :href="`https://github.com/aminmh/developer-intelligence-assistant/issues/${state.lastIssue}`" target="_blank" rel="noopener noreferrer">Last issue: #{{ state.lastIssue }}</a>
      </p>
    </template>
    <p v-if="message" role="status">{{ message }}</p>
    <button type="button" class="st-btn" :disabled="busy" @click="update()">{{ busy ? 'Loading…' : 'Refresh status' }}</button>
  </section>
</template>
