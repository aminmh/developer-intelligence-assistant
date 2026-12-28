<script setup lang="ts">
/**
 * What is live in one project. DIA never guesses it: an operator names a branch, a monitored environment, or both.
 * Spec: .archcore/linked-repositories/linked-repositories.spec.md
 */
import { computed, ref, watch } from 'vue';
import { CircleAlert, LoaderCircle, Radio } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import { toastMessage } from '../../composables/useToasts';
import { liveSentence, type LiveOptions } from '../../utils/linkedProjects';

const props = defineProps<{ projectId: string }>();
const options = ref<LiveOptions | null>(null);
const failed = ref('');
const branch = ref('');
const environment = ref('');
const busy = ref(false);
const message = toastMessage('success');
const error = toastMessage('error');

const address = computed(() => `/api/projects/${encodeURIComponent(props.projectId)}/live-version`);
const request = async (init?: RequestInit): Promise<LiveOptions> => {
  const response = await makeRequest(address.value, init);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The live version is unavailable.');
  return data;
};
const show = (found: LiveOptions) => { options.value = found; branch.value = found.choice.branch || ''; environment.value = found.choice.environment || ''; };
let sequence = 0;
watch(() => props.projectId, async () => {
  const current = ++sequence;
  options.value = null; failed.value = '';
  try { const found = await request(); if (current === sequence) show(found); }
  catch (cause: any) { if (current === sequence) failed.value = cause?.message || 'The live version is unavailable.'; }
}, { immediate: true });

/** A chosen name stays in the list when it is not indexed or not running now. */
const withChosen = (names: string[], chosen: string | null) => chosen && !names.includes(chosen) ? [chosen, ...names] : names;
const branches = computed(() => withChosen(options.value?.branches || [], options.value?.choice.branch || null));
const environments = computed(() => withChosen(options.value?.environments || [], options.value?.choice.environment || null));
const changed = computed(() => branch.value !== (options.value?.choice.branch || '') || environment.value !== (options.value?.choice.environment || ''));
const save = async () => {
  busy.value = true; message.value = ''; error.value = '';
  try {
    show(await request({ method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ branch: branch.value || null, environment: environment.value || null }) }));
    message.value = `The live version of ${props.projectId} was saved.`;
  } catch (cause: any) { error.value = cause?.message || 'The live version could not be saved.'; }
  finally { busy.value = false; }
};
</script>

<template>
  <div class="lv">
    <p v-if="failed" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ failed }}</p>
    <p v-else-if="options" class="kb-rev-note" :data-tone="options.live ? 'ok' : 'warn'"><Radio v-if="options.live" aria-hidden="true" /><CircleAlert v-else aria-hidden="true" />{{ liveSentence(options) }}</p>
    <form v-if="options?.can_change" class="lv-form" :aria-label="`Choose what is live in ${projectId}`" @submit.prevent="save">
      <label class="kb-field">Live branch<select v-model="branch" class="kb-input"><option value="">Not chosen</option><option v-for="name in branches" :key="name" :value="name">{{ name }}</option></select></label>
      <label v-if="environments.length" class="kb-field">Live environment<select v-model="environment" class="kb-input"><option value="">Not chosen</option><option v-for="name in environments" :key="name" :value="name">{{ name }}</option></select></label>
      <button type="submit" class="kb-btn" :disabled="busy || !changed"><LoaderCircle v-if="busy" class="kb-spin" aria-hidden="true" />Save</button>
    </form>
  </div>
</template>

<style scoped>
.lv { flex: 1 0 100%; }
.lv-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.5rem; margin-top: 0.375rem; }
.lv-form .kb-field { flex: 0 1 14rem; }
</style>
