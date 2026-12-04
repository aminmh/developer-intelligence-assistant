<script setup lang="ts">
/**
 * Module dependencies the change adds or removes, and the project's boundary rules
 * (@.archcore/regression/dependency-and-boundary-diff.spec.md). Rows page through the rows route;
 * rules are read by project readers and replaced by operators.
 */
import { onMounted, ref, toRef, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import RowsPager from './RowsPager.vue';
import VerdictFilter from './VerdictFilter.vue';
import { useRegressionRows } from './useRegressionRows';

type Edge = { from: string; to: string; from_layer?: string; to_layer?: string; count: number; state: 'added' | 'removed';
  violates: string[]; examples?: { source: string; target: string }[] };
type Rule = { rule_id: string; from: string; to: string; kind: 'forbid' | 'allow_only'; severity: 'error' | 'warning';
  message: string; version?: number };

const props = defineProps<{ projectId: string; checkUrl: string; focus: { query: string; nonce: number } | null }>();
const { filters, rows, total, counts, page, pages, pageSize, loading, error, go } =
  useRegressionRows<Edge>(toRef(props, 'checkUrl'), 'dependencies');
watch(() => props.focus, (focus) => { if (focus) { filters.verdict = ''; filters.q = focus.query; } }, { immediate: true });
const STATE_LABEL = { added: 'Added', removed: 'Removed' };

const rules = ref<Rule[]>([]);
const editing = ref(false);
const saving = ref(false);
const rulesError = ref('');
const rulesNotice = ref('');
const rulesUrl = () => `/api/regression/projects/${encodeURIComponent(props.projectId)}/boundary-rules`;

async function loadRules() {
  rulesError.value = '';
  try {
    const response = await makeRequest(rulesUrl());
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Boundary rules are unavailable.');
    rules.value = body.rules || [];
  } catch (cause: any) { rulesError.value = cause.message; }
}
async function saveRules() {
  saving.value = true; rulesError.value = ''; rulesNotice.value = '';
  try {
    const response = await makeRequest(rulesUrl(), { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rules: rules.value.map(({ version: _v, ...rule }) => rule) }) });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'The boundary rules could not be saved.');
    rules.value = body.rules || [];
    editing.value = false;
    rulesNotice.value = 'Saved. The next regression check applies these rules.';
  } catch (cause: any) { rulesError.value = cause.message; } finally { saving.value = false; }
}
const addRule = () => {
  rules.value.push({ rule_id: `rule-${rules.value.length + 1}`, from: 'Controller', to: 'Repository', kind: 'forbid', severity: 'error', message: '' });
  editing.value = true;
};
const removeRule = (index: number) => { rules.value.splice(index, 1); };
watch(() => props.projectId, () => { editing.value = false; void loadRules(); });
onMounted(loadRules);
</script>

<template>
  <section aria-label="Module dependencies">
    <h5 class="text-sm font-semibold">Module dependencies</h5>
    <p class="mt-1 text-xs text-slate-500">Dependencies between modules that the change adds or removes, from the stored symbol graph. Test and migration code is left out.</p>
    <div class="mt-2 flex flex-wrap items-center gap-2">
      <VerdictFilter v-model="filters.verdict" :counts="counts" :labels="STATE_LABEL" />
      <input v-model="filters.q" type="search" placeholder="Search module or layer" aria-label="Search module dependencies"
             class="min-h-8 min-w-48 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" />
    </div>
    <p v-if="error" class="mt-2 text-xs text-rose-300" role="alert">{{ error }}</p>
    <ul v-if="rows.length" class="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800 text-xs">
      <li v-for="edge in rows" :key="edge.state + edge.from + edge.to" class="px-3 py-2" :class="edge.violates.length ? 'bg-rose-500/5' : ''">
        <div class="flex flex-wrap items-center gap-2">
          <span :class="edge.state === 'added' ? 'text-amber-200' : 'text-slate-500'">{{ edge.state }}</span>
          <span class="font-mono">{{ edge.from }}</span><span class="text-slate-500">→</span><span class="font-mono">{{ edge.to }}</span>
          <span v-if="edge.from_layer || edge.to_layer" class="text-slate-500">({{ edge.from_layer || '—' }} → {{ edge.to_layer || '—' }})</span>
          <span class="text-slate-500">{{ edge.count }} reference{{ edge.count === 1 ? '' : 's' }}</span>
          <span v-for="rule in edge.violates" :key="rule" class="rounded bg-rose-500/15 px-1.5 py-0.5 text-rose-200">breaks {{ rule }}</span>
        </div>
        <details v-if="edge.examples?.length" class="mt-1 pl-3 text-slate-400">
          <summary class="cursor-pointer">Examples</summary>
          <div v-for="example in edge.examples" :key="example.source + example.target" class="font-mono">{{ example.source }} → {{ example.target }}</div>
        </details>
      </li>
    </ul>
    <RowsPager :page="page" :pages="pages" :total="total" :page-size="pageSize" :loading="loading" @go="go" />

    <div class="mt-4 rounded-lg border border-slate-800 p-3 text-xs">
      <div class="flex flex-wrap items-center gap-2">
        <h6 class="mr-auto text-sm font-semibold">Boundary rules</h6>
        <button v-if="!editing" type="button" class="rounded border border-slate-700 px-2 py-1" @click="editing = true">Edit</button>
        <button type="button" class="rounded border border-slate-700 px-2 py-1" @click="addRule">Add rule</button>
      </div>
      <p class="mt-1 text-slate-500">
        Name modules or layers (patterns such as <span class="font-mono">Controller</span> or <span class="font-mono">src/Billing*</span>).
        A new dependency that breaks an <em>error</em> rule blocks; a <em>warning</em> needs attention; one already in the base is only noted.
      </p>
      <p v-if="rulesError" class="mt-2 text-rose-300" role="alert">{{ rulesError }}</p>
      <p v-if="rulesNotice" class="mt-2 text-emerald-200" role="status">{{ rulesNotice }}</p>
      <p v-if="!rules.length && !editing" class="mt-2 text-slate-500">No rules yet.</p>
      <ul v-if="!editing && rules.length" class="mt-2 space-y-1">
        <li v-for="rule in rules" :key="rule.rule_id">
          <span class="font-mono">{{ rule.rule_id }}</span> <span class="text-slate-500">v{{ rule.version }}</span>:
          <span class="font-mono">{{ rule.from }}</span> {{ rule.kind === 'forbid' ? 'must not depend on' : 'may depend only on' }}
          <span class="font-mono">{{ rule.to }}</span>
          <span :class="rule.severity === 'error' ? 'text-rose-200' : 'text-amber-200'"> ({{ rule.severity }})</span>
          <span v-if="rule.message" class="text-slate-400"> · {{ rule.message }}</span>
        </li>
      </ul>
      <div v-if="editing" class="mt-2 space-y-2">
        <div v-for="(rule, index) in rules" :key="index" class="grid gap-2 sm:grid-cols-6">
          <input v-model="rule.rule_id" aria-label="Rule id" class="rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono" />
          <input v-model="rule.from" aria-label="From module or layer" class="rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono" />
          <select v-model="rule.kind" aria-label="Kind" class="rounded border border-slate-700 bg-slate-950 px-1 py-1">
            <option value="forbid">must not depend on</option><option value="allow_only">may depend only on</option>
          </select>
          <input v-model="rule.to" aria-label="To module or layer" class="rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono" />
          <select v-model="rule.severity" aria-label="Severity" class="rounded border border-slate-700 bg-slate-950 px-1 py-1">
            <option value="error">error</option><option value="warning">warning</option>
          </select>
          <div class="flex gap-1">
            <input v-model="rule.message" aria-label="Message" placeholder="Why (optional)" class="min-w-0 flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1" />
            <button type="button" class="text-rose-300" aria-label="Remove rule" @click="removeRule(index)">×</button>
          </div>
        </div>
        <div class="flex gap-2">
          <button type="button" class="rounded bg-indigo-500 px-3 py-1 font-medium text-white disabled:opacity-50" :disabled="saving" @click="saveRules">{{ saving ? 'Saving…' : 'Save rules' }}</button>
          <button type="button" class="rounded border border-slate-700 px-3 py-1" @click="editing = false; loadRules()">Cancel</button>
        </div>
      </div>
    </div>
  </section>
</template>
