<script setup lang="ts">
/**
 * Regression check between a base and the selected candidate revision
 * (@.archcore/regression/regression-check.spec.md, laid out per @.archcore/regression/regression-report-triage.spec.md):
 * a verdict header and attention list first, detail in paged tabs. "Before an upgrade" records a baseline of the
 * current version first (@.archcore/regression/upgrade-baseline.spec.md).
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import RegressionAttention from './RegressionAttention.vue';
import RegressionChangedCode from './RegressionChangedCode.vue';
import RegressionDependencies from './RegressionDependencies.vue';
import RegressionHeader from './RegressionHeader.vue';
import RegressionReplayTests from './RegressionReplayTests.vue';
import RegressionRoutes from './RegressionRoutes.vue';
import RegressionStaticRules, { type RuleSummary } from './RegressionStaticRules.vue';
import TestPriorities from './TestPriorities.vue';
import UpgradeBaseline from './UpgradeBaseline.vue';
import VerificationPanel from './VerificationPanel.vue';
import TestChanges from './TestChanges.vue';
import { attentionTarget, preselectBase, type AttentionItem, type FrameworkVersion, type Summary, type Tab, type Verdict } from './regressionView';

type Head = { tier: string; coverage: string; notes: string[]; partial: { capability: string; status: string; affects: string; reasons: string[] }[];
  framework_versions?: FrameworkVersion[];
  baseline_checklist: { kind: string; name: string; detail: string; file: string; line: number | null }[];
  contract_changes: { severity: string; code: string; message: string; operation: string | null }[];
  static_rule_changes?: RuleSummary };
type Check = { check_id: string; base_revision_id: string; candidate_revision_id: string; state: string; error: string | null;
  created_at: string; tier?: string; counts: Record<Verdict, number>; uncovered: number; report?: Head; summary?: Summary };

const props = defineProps<{ projectId: string; candidateRevisionId: string; revisions: ProjectRevision[] }>();
const emit = defineEmits<{ askAgent: [prompt: string] }>();

const mode = ref<'compare' | 'upgrade'>('compare');
const checks = ref<Check[]>([]);
const current = ref<Check | null>(null);
const base = ref('');
const busy = ref(false);
const error = ref('');
const tab = ref<Tab>('routes');
const focus = ref<Record<Tab, { query: string; nonce: number; section?: string } | null>>({ routes: null, symbols: null, packages: null, rules: null, replay: null });
let timer: ReturnType<typeof setTimeout> | null = null;

const label = (revision: ProjectRevision) => `${revision.commit_sha ? revision.commit_sha.slice(0, 12) : revision.revision_id} · ${revision.updated_at ? new Date(revision.updated_at).toLocaleString() : ''}`;
const bases = computed(() => props.revisions.filter((r) => r.revision_id && r.revision_id !== props.candidateRevisionId
  && r.state === 'ready' && r.commit_sha));
const pairChecks = computed(() => checks.value.filter((c) => c.candidate_revision_id === props.candidateRevisionId));
const running = computed(() => current.value && ['pending', 'running'].includes(current.value.state));
const done = computed(() => (current.value?.state === 'done' && current.value.report && current.value.summary ? current.value : null));
const root = () => `/api/regression/projects/${encodeURIComponent(props.projectId)}/checks`;
const checkUrl = computed(() => (done.value ? `${root()}/${encodeURIComponent(done.value.check_id)}` : ''));
const shortId = (value: string) => value.replace(/^rev_/, '').slice(0, 8);

const tabs = computed(() => {
  const s = done.value?.summary;
  const head = done.value?.report;
  if (!s || !head) return [];
  return [
    { id: 'routes' as const, label: 'Routes', count: s.sections.routes },
    { id: 'symbols' as const, label: 'Changed code', count: s.sections.symbols },
    { id: 'packages' as const, label: 'Dependencies & API', count: s.sections.packages + head.contract_changes.length + (s.sections.dependencies || 0) },
    { id: 'rules' as const, label: 'Static rules', count: s.sections.rules },
    { id: 'replay' as const, label: 'Replay & tests', count: null },
  ];
});

async function request<T>(path: string, init?: RequestInit & { json?: unknown }): Promise<T> {
  const { json, ...rest } = init || {};
  const response = await makeRequest(path, json === undefined ? rest : { ...rest, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(json) });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(typeof body.detail === 'string' ? body.detail : 'The regression check request failed.'), { body });
  return body as T;
}

async function loadList() {
  if (!props.projectId) { checks.value = []; return; }
  try { checks.value = (await request<{ checks: Check[] }>(root())).checks; } catch (cause: any) { error.value = cause.message; }
}
async function open(checkId: string) {
  if (timer) { clearTimeout(timer); timer = null; }
  try {
    current.value = await request<Check>(`${root()}/${encodeURIComponent(checkId)}`);
    if (running.value) timer = setTimeout(() => void open(checkId), 3000);
    else void loadList();
  } catch (cause: any) { error.value = cause.message; }
}
async function start() {
  error.value = '';
  if (!base.value) return;
  busy.value = true;
  try {
    const check = await request<Check>(root(), { method: 'POST', json: { base_revision_id: base.value, candidate_revision_id: props.candidateRevisionId } });
    await loadList();
    await open(check.check_id);
  } catch (cause: any) {
    error.value = cause.message;
    if (cause.body?.active_check_id) void open(cause.body.active_check_id);
  } finally { busy.value = false; }
}
function openItem(item: AttentionItem) {
  const target = attentionTarget(item);
  tab.value = target.tab;
  focus.value = { ...focus.value, [target.tab]: { query: target.query, nonce: Date.now(), section: item.section } };
  document.getElementById(`regression-tab-${target.tab}`)?.focus();
}

watch(() => [props.projectId, props.candidateRevisionId] as const, async () => {
  current.value = null;
  tab.value = 'routes';
  base.value = preselectBase(props.revisions, props.candidateRevisionId);
  await loadList();
  const latest = pairChecks.value[0];
  if (latest) void open(latest.check_id);
}, { immediate: true });
watch(bases, (list) => { if (!list.some((r) => r.revision_id === base.value)) base.value = preselectBase(props.revisions, props.candidateRevisionId); });
onBeforeUnmount(() => { if (timer) clearTimeout(timer); });
</script>

<template>
  <section class="rounded-2xl border border-slate-800 bg-slate-900/65 p-5 sm:p-6" aria-label="Regression check">
    <div class="flex flex-wrap items-center gap-3">
      <h3 class="mr-auto text-lg font-semibold">Regression check</h3>
      <div class="inline-flex rounded-lg border border-slate-700 p-0.5 text-sm" role="group" aria-label="Regression mode">
        <button type="button" class="min-h-9 rounded-md px-3" :class="mode === 'compare' ? 'bg-slate-700 text-white' : 'text-slate-400'"
                :aria-pressed="mode === 'compare'" @click="mode = 'compare'">Compare revisions</button>
        <button type="button" class="min-h-9 rounded-md px-3" :class="mode === 'upgrade' ? 'bg-slate-700 text-white' : 'text-slate-400'"
                :aria-pressed="mode === 'upgrade'" @click="mode = 'upgrade'">Before an upgrade</button>
      </div>
    </div>
    <div v-if="mode === 'upgrade'" class="mt-4">
      <UpgradeBaseline :project-id="projectId" :revision-id="candidateRevisionId" :revisions="revisions" />
    </div>
    <template v-else>
    <TestPriorities :project-id="projectId" :revision-id="candidateRevisionId" @ask-agent="(prompt: string) => emit('askAgent', prompt)" />
    <p class="mt-1 text-xs text-slate-500">
      Compares the selected revision with a base revision: what changed, which routes depend on it, and what no test or runtime data
      covers. The app reads code only; it never runs your project.
    </p>

    <div class="mt-4 flex flex-wrap items-end gap-3">
      <label class="min-w-64 flex-1 text-xs text-slate-400">Base revision (before the change)
        <select v-model="base" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm" :disabled="!bases.length">
          <option v-if="!bases.length" value="">No other indexed Git revision of this project</option>
          <option v-for="revision in bases" :key="revision.revision_id!" :value="revision.revision_id!">{{ label(revision) }}</option>
        </select>
      </label>
      <button type="button" class="min-h-10 rounded-lg bg-indigo-500 px-4 text-sm font-medium text-white disabled:opacity-50"
              :disabled="!base || !candidateRevisionId || busy || !!running" @click="start">
        {{ busy ? 'Starting…' : 'Check for regressions' }}
      </button>
      <label v-if="pairChecks.length" class="text-xs text-slate-400">Earlier checks
        <select class="mt-1.5 min-h-10 rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm" :value="current?.check_id" @change="open(($event.target as HTMLSelectElement).value)">
          <option v-for="check in pairChecks" :key="check.check_id" :value="check.check_id">{{ new Date(check.created_at).toLocaleString() }} · base {{ shortId(check.base_revision_id) }} · {{ check.state }}</option>
        </select>
      </label>
    </div>
    <p v-if="error" class="mt-3 text-sm text-rose-300" role="alert">{{ error }}</p>

    <p v-if="running" class="mt-4 text-sm text-slate-300" role="status">Comparing revisions and reviewing changed code…</p>
    <p v-else-if="current?.state === 'failed'" class="mt-4 text-sm text-rose-300" role="alert">The check failed: {{ current.error }}</p>

    <template v-if="done && done.report && done.summary">
      <p class="mt-4 font-mono text-xs text-slate-500">base {{ shortId(done.base_revision_id) }} → candidate {{ shortId(done.candidate_revision_id) }} · {{ new Date(done.created_at).toLocaleString() }}</p>
      <RegressionHeader :summary="done.summary" :tier="done.report.tier" :partial="done.report.partial" :notes="done.report.notes" :framework-versions="done.report.framework_versions ?? []" />
      <RegressionAttention :items="done.summary.attention" :total="done.summary.attention_total" @open="openItem" />

      <nav class="mt-6 flex flex-wrap gap-1 border-b border-slate-800" role="tablist" aria-label="Regression report sections">
        <button v-for="item in tabs" :id="`regression-tab-${item.id}`" :key="item.id" type="button" role="tab"
                :aria-selected="tab === item.id" :aria-controls="`regression-panel-${item.id}`"
                :aria-label="item.count === null ? item.label : `${item.label}, ${item.count.toLocaleString('en-US')}`"
                class="-mb-px min-h-10 rounded-t-lg border-b-2 px-3 text-sm"
                :class="tab === item.id ? 'border-indigo-400 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'"
                @click="tab = item.id">
          {{ item.label }}<span v-if="item.count !== null" class="ml-1.5 rounded-full bg-slate-800 px-1.5 text-xs text-slate-300">{{ item.count.toLocaleString('en-US') }}</span>
        </button>
      </nav>
      <div :id="`regression-panel-${tab}`" role="tabpanel" :aria-labelledby="`regression-tab-${tab}`" class="pt-4">
        <KeepAlive>
          <RegressionRoutes v-if="tab === 'routes'" :key="`routes-${checkUrl}`" :check-url="checkUrl" :focus="focus.routes" />
          <RegressionChangedCode v-else-if="tab === 'symbols'" :key="`symbols-${checkUrl}`" :check-url="checkUrl" :focus="focus.symbols" />
          <RegressionDependencies v-else-if="tab === 'packages'" :key="`packages-${checkUrl}`" :project-id="projectId" :check-url="checkUrl"
                                  :contract-changes="done.report.contract_changes" :focus="focus.packages" @ask-agent="(prompt: string) => emit('askAgent', prompt)" />
          <RegressionStaticRules v-else-if="tab === 'rules'" :key="`rules-${checkUrl}`" :check-url="checkUrl" :rules="done.report.static_rule_changes" :focus="focus.rules" />
          <RegressionReplayTests v-else :key="`replay-${checkUrl}`" :project-id="projectId" :check-id="done.check_id" :check-url="checkUrl"
                                 :checklist="done.report.baseline_checklist" @report-changed="open(done.check_id)" />
        </KeepAlive>
      </div>

      <TestChanges :project-id="projectId" :check-id="done.check_id" />
      <VerificationPanel :project-id="projectId" :check-id="done.check_id" />
    </template>
    </template>
  </section>
</template>
