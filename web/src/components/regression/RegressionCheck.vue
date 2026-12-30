<script setup lang="ts">
/**
 * Regression check between a base and the selected candidate revision
 * (@.archcore/regression/regression-check.spec.md, laid out per @.archcore/regression/regression-report-triage.spec.md):
 * a verdict header and attention list first, detail in paged tabs. "Before an upgrade" records a baseline of the
 * current version first (@.archcore/regression/upgrade-baseline.spec.md). Shown on the Tests tab (TestsView.vue).
 */
import { computed, ref, watch } from 'vue';
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import CheckPicker from './CheckPicker.vue';
import RegressionAttention from './RegressionAttention.vue';
import RegressionChangedCode from './RegressionChangedCode.vue';
import RegressionDependencies from './RegressionDependencies.vue';
import RegressionHeader from './RegressionHeader.vue';
import RegressionReplayTests from './RegressionReplayTests.vue';
import RegressionRoutes from './RegressionRoutes.vue';
import RegressionStaticRules, { type RuleSummary } from './RegressionStaticRules.vue';
import TestChanges from './TestChanges.vue';
import UpgradeBaseline from './UpgradeBaseline.vue';
import { attentionTarget, shortRevision, type AttentionItem, type FrameworkVersion, type Summary, type Tab, type Verdict } from './regressionView';
import { useRevisionChecks, type CheckHead } from './useRevisionChecks';
import { useModules } from '../../composables/useModules';
import ModulePartOff from '../../components/ModulePartOff.vue';

const modules = useModules();

type Head = { tier: string; coverage: string; notes: string[]; partial: { capability: string; status: string; affects: string; reasons: string[] }[];
  framework_versions?: FrameworkVersion[];
  baseline_checklist: { kind: string; name: string; detail: string; file: string; line: number | null }[];
  contract_changes: { severity: string; code: string; message: string; operation: string | null }[];
  static_rule_changes?: RuleSummary };
type Check = CheckHead & { tier?: string; counts: Record<Verdict, number>; uncovered: number; report?: Head; summary?: Summary };

const props = defineProps<{ projectId: string; candidateRevisionId: string; revisions: ProjectRevision[] }>();
const emit = defineEmits<{ askAgent: [prompt: string] }>();

const { base, bases, busy, current, error, loaded, open, pairChecks, root, running, start } = useRevisionChecks<Check>(props);
const mode = ref<'compare' | 'upgrade'>('compare');
const tab = ref<Tab>('tests');
const reportVersion = ref(0);
const focus = ref<Record<Tab, { query: string; nonce: number; section?: string } | null>>({ tests: null, routes: null, symbols: null, packages: null, rules: null, replay: null });
const done = computed(() => (current.value?.state === 'done' && current.value.report && current.value.summary ? current.value : null));
const checkUrl = computed(() => (done.value ? `${root()}/${encodeURIComponent(done.value.check_id)}` : ''));

const tabs = computed(() => {
  const s = done.value?.summary;
  const head = done.value?.report;
  if (!s || !head) return [];
  return [
    ...(modules.on('test-checks') ? [{ id: 'tests' as const, label: 'Test changes', count: null }] : []),
    { id: 'routes' as const, label: 'Routes', count: s.sections.routes },
    { id: 'symbols' as const, label: 'Changed code', count: s.sections.symbols },
    { id: 'packages' as const, label: 'Dependencies & API', count: s.sections.packages + head.contract_changes.length + (s.sections.dependencies || 0) },
    { id: 'rules' as const, label: 'Static rules', count: s.sections.rules },
    { id: 'replay' as const, label: 'Replay & tests', count: null },
  ];
});
// Without the test checks there is no Test changes section, so the report opens on its routes.
const activeTab = computed<Tab>(() => (tabs.value.some((item) => item.id === tab.value) ? tab.value : 'routes'));

// A finished replay can turn a rewritten expected value into a behavior change, so the test changes are read again.
async function reportChanged(checkId: string) { await open(checkId); reportVersion.value += 1; }
function openItem(item: AttentionItem) {
  const target = attentionTarget(item);
  tab.value = target.tab;
  focus.value = { ...focus.value, [target.tab]: { query: target.query, nonce: Date.now(), section: item.section } };
  document.getElementById(`regression-tab-${target.tab}`)?.focus();
}

watch(() => [props.projectId, props.candidateRevisionId], () => { tab.value = 'tests'; });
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
    <p class="mt-1 text-xs text-slate-500">
      Compares the selected revision with a base revision: what changed, which routes depend on it, and what no test or runtime data
      covers. The app reads code only; it never runs your project.
    </p>

    <CheckPicker v-model:base="base" :bases="bases" :checks="pairChecks" :current-id="current?.check_id" :busy="busy"
                 :disabled="!candidateRevisionId || running" action="Check for regressions" @start="start" @open="open" />
    <p v-if="error" class="mt-3 text-sm text-rose-300" role="alert">{{ error }}</p>

    <p v-if="running" class="mt-4 text-sm text-slate-300" role="status">Comparing revisions and reviewing changed code…</p>
    <p v-else-if="current?.state === 'failed'" class="mt-4 text-sm text-rose-300" role="alert">The check failed: {{ current.error }}</p>
    <p v-else-if="loaded && !pairChecks.length && !error" class="mt-4 text-sm text-slate-400">
      No check compares this revision with a base yet. Choose a base and start one to see what the change may break and whether it weakened tests.
    </p>

    <template v-if="done && done.report && done.summary">
      <p class="mt-4 font-mono text-xs text-slate-500">base {{ shortRevision(done.base_revision_id) }} → candidate {{ shortRevision(done.candidate_revision_id) }} · {{ new Date(done.created_at).toLocaleString() }}</p>
      <RegressionHeader :summary="done.summary" :tier="done.report.tier" :partial="done.report.partial" :notes="done.report.notes" :framework-versions="done.report.framework_versions ?? []" />
      <RegressionAttention :items="done.summary.attention" :total="done.summary.attention_total" @open="openItem" />
      <ModulePartOff module="test-checks" part="Tests in this change" />

      <nav class="mt-6 flex flex-wrap gap-1 border-b border-slate-800" role="tablist" aria-label="Regression report sections">
        <button v-for="item in tabs" :id="`regression-tab-${item.id}`" :key="item.id" type="button" role="tab"
                :aria-selected="activeTab === item.id" :aria-controls="`regression-panel-${item.id}`"
                :aria-label="item.count === null ? item.label : `${item.label}, ${item.count.toLocaleString('en-US')}`"
                class="-mb-px min-h-10 rounded-t-lg border-b-2 px-3 text-sm"
                :class="activeTab === item.id ? 'border-indigo-400 text-white' : 'border-transparent text-slate-400 hover:text-slate-200'"
                @click="tab = item.id">
          {{ item.label }}<span v-if="item.count !== null" class="ml-1.5 rounded-full bg-slate-800 px-1.5 text-xs text-slate-300">{{ item.count.toLocaleString('en-US') }}</span>
        </button>
      </nav>
      <div :id="`regression-panel-${activeTab}`" role="tabpanel" :aria-labelledby="`regression-tab-${activeTab}`" class="pt-4">
        <KeepAlive>
          <TestChanges v-if="activeTab === 'tests'" :key="`tests-${checkUrl}-${reportVersion}`" :project-id="projectId" :check-id="done.check_id" />
          <RegressionRoutes v-else-if="activeTab === 'routes'" :key="`routes-${checkUrl}`" :project-id="projectId" :check-url="checkUrl" :focus="focus.routes" />
          <RegressionChangedCode v-else-if="activeTab === 'symbols'" :key="`symbols-${checkUrl}`" :check-url="checkUrl" :focus="focus.symbols" />
          <RegressionDependencies v-else-if="activeTab === 'packages'" :key="`packages-${checkUrl}`" :project-id="projectId" :check-url="checkUrl"
                                  :contract-changes="done.report.contract_changes" :focus="focus.packages" @ask-agent="(prompt: string) => emit('askAgent', prompt)" />
          <RegressionStaticRules v-else-if="activeTab === 'rules'" :key="`rules-${checkUrl}`" :check-url="checkUrl" :rules="done.report.static_rule_changes" :focus="focus.rules" />
          <RegressionReplayTests v-else :key="`replay-${checkUrl}`" :project-id="projectId" :check-id="done.check_id" :check-url="checkUrl"
                                 :checklist="done.report.baseline_checklist" @report-changed="reportChanged(done.check_id)" />
        </KeepAlive>
      </div>

    </template>
    </template>
  </section>
</template>
