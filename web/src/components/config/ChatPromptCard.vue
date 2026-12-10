<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { makeRequest } from '../../ui/makeRequest';

interface PromptState { instructions: string; default: string; customized: boolean; guardrails: string; max_chars: number; can_manage?: boolean }

const state = ref<PromptState | null>(null);
const draft = ref('');
const busy = ref(false);
const message = ref('');
const failed = ref(false);

const say = (text: string, bad = false) => { message.value = text; failed.value = bad; };
const apply = (next: PromptState) => { state.value = next; draft.value = next.instructions; };

const load = async () => {
  try {
    const res = await makeRequest('/api/chat/system-prompt');
    if (!res.ok) throw new Error();
    apply(await res.json());
  } catch { say('The chat instructions could not be loaded.', true); }
};
const save = async (text: string, done: string) => {
  busy.value = true;
  say('');
  try {
    const res = await makeRequest('/api/chat/system-prompt', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ instructions: text }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) { say(data.detail || 'The instructions could not be saved.', true); return; }
    apply({ ...data, can_manage: state.value?.can_manage });
    say(done);
  } catch { say('The instructions could not be saved.', true); }
  finally { busy.value = false; }
};
const dirty = computed(() => !!state.value && draft.value.trim() !== state.value.instructions.trim());
const tooLong = computed(() => !!state.value && draft.value.length > state.value.max_chars);
onMounted(load);
</script>

<template>
  <section class="st-section" aria-label="Chat instructions">
    <div v-if="state" class="st-card cp-card">
      <label for="cp-text"><strong>Instructions</strong>
        <span class="cp-status">{{ state.customized ? 'Customized' : 'Default' }}</span></label>
      <textarea id="cp-text" v-model="draft" class="cp-text" rows="16" spellcheck="false" :readonly="!state.can_manage"
        :aria-invalid="tooLong" />
      <p class="cp-meta" :data-over="tooLong">{{ draft.length }} / {{ state.max_chars }} characters</p>
      <p v-if="!state.can_manage" class="cp-hint">Only a global administrator can change these instructions. They apply to everyone on this installation.</p>
      <div v-else class="cp-actions">
        <button type="button" class="st-btn" data-variant="primary" :disabled="busy || !dirty || tooLong" @click="save(draft, 'Saved. New chat answers use these instructions.')">Save</button>
        <button type="button" class="st-btn" :disabled="busy || draft.trim() === state.default.trim()" @click="draft = state.default">Load default text</button>
        <button type="button" class="st-btn" :disabled="busy || !state.customized" @click="save('', 'Restored the default instructions.')">Restore default</button>
      </div>
      <p v-if="message" role="status" :class="{ 'cp-error': failed }">{{ message }}</p>
    </div>
    <div v-if="state" class="st-card cp-card">
      <strong>Always added after the instructions</strong>
      <p class="cp-hint">These security rules protect against instructions hidden in code and keep secret markers readable. They cannot be removed.</p>
      <pre class="cp-guard">{{ state.guardrails }}</pre>
    </div>
    <p v-else-if="message" role="status" class="cp-error">{{ message }}</p>
  </section>
</template>

<style scoped>
.cp-card { display: flex; flex-direction: column; gap: 0.5rem; }
.cp-status { margin-left: 0.5rem; font-size: 0.75rem; color: var(--shell-text-3); }
.cp-text { width: 100%; min-height: 14rem; padding: 0.625rem; border: 1px solid var(--shell-line-strong); border-radius: 0.5rem; background: var(--shell-field); color: var(--shell-text); font: 0.8125rem/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; resize: vertical; }
.cp-meta { margin: 0; font-size: 0.75rem; color: var(--shell-text-3); }
.cp-meta[data-over="true"], .cp-error { color: #ef4444; }
.cp-hint { margin: 0; font-size: 0.8125rem; color: var(--shell-text-2); }
.cp-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.cp-guard { margin: 0; padding: 0.625rem; overflow-x: auto; border-radius: 0.5rem; background: var(--shell-field); font-size: 0.75rem; white-space: pre-wrap; }
</style>
