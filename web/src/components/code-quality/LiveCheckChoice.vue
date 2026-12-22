<script setup lang="ts">
// The live part of an assessment: which saved target to test and at which level
// (@.archcore/code-quality/live-target-evidence.spec.md clauses 1-6). Targets are the project's Performance targets;
// only operators may choose one, and the server checks that again.
import { computed, ref, watch } from 'vue';
import { LoaderCircle } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import LiveAuthFields from './LiveAuthFields.vue';
import { authFilled, authPayload, newAuthDraft } from './liveAuth';
import { ownershipRecorded, perfRequest, projectPath, type Target } from './performance/performance';

export type LiveLevel = 0 | 1 | 2;
export type LiveChoice = { target_id: string; level: LiveLevel; auth?: Record<string, string> };

const props = defineProps<{ projectId?: string | null; disabled?: boolean }>();
const choice = defineModel<LiveChoice | null>({ default: null });

const targets = ref<Target[]>([]);
const loading = ref(false);
const error = ref('');
const canOperate = ref(false);
const targetId = ref('');
const level = ref<LiveLevel>(1);
const auth = ref(newAuthDraft('bearer'));
let request = 0;

const LEVELS: { value: LiveLevel; label: string; detail: string }[] = [
  { value: 0, label: 'Passive', detail: 'A few ordinary page requests; reads headers, cookies and error pages.' },
  { value: 1, label: 'Safe probes', detail: 'GET, HEAD and OPTIONS only: unprotected routes, exposed tools and files, CORS, the benchmark and browser audits.' },
  { value: 2, label: 'Active', detail: 'Also writes, login attempt limits, ZAP and Schemathesis. Disposable targets only.' },
];

const selected = computed(() => targets.value.find((item) => item.target_id === targetId.value) || null);
const owned = computed(() => (selected.value ? ownershipRecorded(selected.value) : false));
const problem = computed(() => {
  if (!selected.value) return '';
  if (!owned.value) return 'Record that you own or may test this target in Performance → target settings first.';
  if (level.value === 2 && !selected.value.disposable) return 'Level 2 needs a target marked disposable.';
  return '';
});

watch([targetId, level, problem, auth], () => {
  choice.value = selected.value && !problem.value ? {
    target_id: selected.value.target_id, level: level.value,
    ...(level.value === 2 && authFilled(auth.value) ? { auth: authPayload(auth.value) } : {}),
  } : null;
}, { deep: true });
// A secret typed for one target is never sent to another: each target starts with an empty form.
watch(targetId, () => {
  const target = selected.value;
  auth.value = newAuthDraft(target?.auth_mode === 'http_login' ? 'login' : 'bearer', target?.login || {});
});
watch(selected, (target) => { if (target && !target.disposable && level.value === 2) level.value = 1; });

const load = async (projectId?: string | null) => {
  const id = ++request;
  targets.value = []; targetId.value = ''; error.value = ''; choice.value = null;
  if (!projectId) return;
  loading.value = true;
  try {
    const me = await makeRequest('/api/auth/me').then((response) => response.json()).catch(() => ({}));
    const role = (me.projects || []).find((item: { project_id: string }) => item.project_id === projectId || item.project_id === '*')?.role;
    canOperate.value = role === 'operator' || role === 'admin';
    if (!canOperate.value) return;
    const data = await perfRequest<{ targets: Target[] }>(projectPath(projectId, '/targets'));
    if (id === request) targets.value = (data.targets || []).filter((item) => !item.unassigned);
  } catch (cause: any) {
    if (id === request) error.value = cause?.message || 'Targets could not be loaded.';
  } finally {
    if (id === request) loading.value = false;
  }
};
watch(() => props.projectId, (projectId) => load(projectId), { immediate: true });
</script>

<template>
  <div>
    <h3 class="cq-h4">Live checks</h3>
    <p class="cq-hint">
      Optional. Start the app yourself first. The assessment checks it is ready, then sends requests to it and records what it answers: findings
      it confirms or does not reproduce, and new ones only a running app shows. Requests carry the
      <code>X-DevAssistant-Benchmark</code> header, at most 5 per second.
    </p>
    <div v-if="loading" class="cq-hint cq-inline"><LoaderCircle class="cq-spin" aria-hidden="true" />Loading targets…</div>
    <p v-else-if="!canOperate" class="cq-hint">Only project operators can run live checks.</p>
    <p v-else-if="!targets.length && !error" class="cq-hint">No target yet. Add one in Performance → target settings.</p>
    <template v-else>
      <label class="cq-hint" for="quality-live-target">Target</label>
      <select id="quality-live-target" v-model="targetId" class="cq-input" :disabled="disabled">
        <option value="">No live checks</option>
        <option v-for="item in targets" :key="item.target_id" :value="item.target_id">{{ item.name }} · {{ item.origin }}{{ item.disposable ? ' · disposable' : '' }}</option>
      </select>
      <fieldset v-if="selected" class="cq-live-levels" :disabled="disabled">
        <legend class="cq-hint">Level</legend>
        <label v-for="item in LEVELS" :key="item.value" class="cq-live-level">
          <input v-model="level" type="radio" :value="item.value" :disabled="item.value === 2 && !selected.disposable" />
          <span><b>{{ item.value }} · {{ item.label }}</b><span class="cq-hint">{{ item.detail }}</span></span>
        </label>
      </fieldset>
      <fieldset v-if="selected && level === 2" class="cq-live-auth" :disabled="disabled">
        <legend class="cq-hint">Authentication</legend>
        <p class="cq-hint">The run tries this before its authenticated checks. It is used for this run only and never saved. Leave it empty to use the saved Bearer token.</p>
        <LiveAuthFields v-model="auth" :disabled="disabled" />
      </fieldset>
      <p v-if="selected && !selected.revision_check" class="cq-hint" data-tone="warn" role="status">This target does not report the commit it runs, so live evidence will not be checked against the assessed revision. Set how it reports it in Performance → target settings.</p>
      <p v-if="selected && level > 0" class="cq-hint">If authentication is needed and nothing here works, the run pauses and asks you for a Bearer token or a login.</p>
    </template>
    <p v-if="problem" class="cq-hint" data-tone="warn" role="status">{{ problem }}</p>
    <p v-if="error" class="cq-hint" data-tone="bad" role="alert">{{ error }}</p>
  </div>
</template>

<style scoped>
.cq-live-auth { display: grid; gap: 0.5rem; margin-top: 0.6rem; border: 0; padding: 0; min-width: 0; }
.cq-live-levels { display: grid; gap: 0.4rem; margin-top: 0.6rem; border: 0; padding: 0; }
.cq-live-level { display: flex; align-items: flex-start; gap: 0.5rem; }
.cq-live-level input { margin-top: 0.25rem; }
.cq-live-level > span { display: grid; gap: 0.1rem; }
</style>
