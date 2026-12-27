<script setup lang="ts">
// The project's AI improvement plan: prioritized tasks from the evidence of a chosen period, closed by that evidence,
// with the scorecard and per-task outcomes that show whether the work made the project better.
// Contract: .archcore/check-in-calendar/check-in-improvement-plan.spec.md.
import { AlertTriangle, Download, ExternalLink, KanbanSquare, ListChecks, RefreshCw, Sparkles } from 'lucide-vue-next';
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { compact, downloadFile, markdownPdf, otherEvidence, type EvidenceSummary } from './planExport';

const props = defineProps<{ projectId: string }>();
const emit = defineEmits<{ (event: 'roadmap'): void }>();

type Evidence = { evidence_id: string; source: string; title: string; severity: string; score: number; state: string };
type Outcome = { kind?: string; value?: number | null; unit?: string } | null;
type Task = {
  task_id: string; lineage_id: string; band: 'P0' | 'P1' | 'P2'; score: number; title: string; why: string; steps: string[];
  evidence_ids: string[]; suggested_owner: string | null; owner_sub: string | null; effort: string; expected_outcome: string;
  metric: string; origin: string; status: string; auto_closed: boolean; done_at: string | null; observed_until: string | null;
  outcome: string | null; outcome_before: Outcome; outcome_after: Outcome; links: { system: string; external_key: string; url: string | null }[];
  evidence_summary?: EvidenceSummary;
};
type ScoreRow = { key: string; label: string; direction: string; baseline: number | null; now: number | null; delta: number | null; better: boolean | null };
type Coverage = Record<string, { status: string; count: number; reason?: string }>;
type Plan = {
  plan_id: string; version: number; period: { from: string; to: string }; created_at: string; model: string; summary: string;
  themes: string[]; risks: string[]; coverage: Coverage; trigger: string;
};
type PlanResponse = {
  plan: Plan | null; tasks?: Task[]; evidence?: Evidence[]; scorecard?: ScoreRow[];
  summary?: { tasks: number; tasks_done: number; improved: number; pending: number; evidence_total: number;
    evidence_resolved: number; evidence_dismissed: number; weighted_risk_change_pct: number | null };
  running: boolean; failed: { error: string } | null; settings?: { weekly_refresh: boolean; auto_regenerate: boolean };
};

const BANDS = ['P0', 'P1', 'P2'] as const;
const BAND_TONES: Record<string, string> = { P0: 'bad', P1: 'warn' };
const BAND_NAMES: Record<string, string> = { P0: 'Do first', P1: 'Next', P2: 'Later' };
const EFFORT_HINTS: Record<string, string> = { S: 'Small: hours', M: 'Medium: a day or two', L: 'Large: several days' };
const OUTCOME_LABELS: Record<string, string> = {
  improved: 'Improved', unchanged: 'No measurable change', regressed: 'Got worse', not_measurable: 'Not measurable',
};
const OUTCOME_TONES: Record<string, string> = { improved: 'good', regressed: 'bad' };
const SOURCE_LABELS: Record<string, string> = {
  checkins: 'Check-ins', gate: 'Regression check', code_quality: 'Code quality', routes: 'Route latency', sentry: 'Sentry',
  contracts: 'API contracts',
};
const PRESETS = ['7', '14', '30', '90'] as const;

const data = ref<PlanResponse | null>(null);
const loading = ref(false);
const busy = ref(false);
const error = ref('');
const notice = ref('');
const preset = ref<string>('30');
const customFrom = ref('');
const customTo = ref('');
let poll: ReturnType<typeof setTimeout> | undefined;

const base = computed(() => `/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins/plan`);
const plan = computed(() => data.value?.plan ?? null);
// Tasks numbered in reading order across the bands; dropped tasks are left out.
const bands = computed(() => {
  let number = 0;
  return BANDS.map((name) => ({ name, tasks: (data.value?.tasks ?? []).filter((task) => task.band === name && task.status !== 'dropped')
    .map((task) => ({ ...task, number: ++number })) })).filter((group) => group.tasks.length);
});
const skipped = computed(() => Object.entries(plan.value?.coverage ?? {}).filter(([, row]) => row.status !== 'ok'));
const summary = computed(() => data.value?.summary);
const resolvedShare = computed(() => {
  const s = summary.value;
  return s && s.evidence_total ? Math.round(((s.evidence_resolved + s.evidence_dismissed) / s.evidence_total) * 100) : 0;
});

const detail = (body: any, fallback: string) => (typeof body?.detail === 'string' ? body.detail : fallback);
const day = (value: string) => new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
  .format(new Date(value));
function number(key: string, value: number | null | undefined) {
  if (value === null || value === undefined) return 'n/a';
  if (key.endsWith('_rate') || key === 'evidence_resolved') return `${Math.round(value * 100)}%`;
  return Number.isInteger(value) ? String(value) : value.toFixed(value < 1 ? 2 : 1);
}
function delta(row: ScoreRow) {
  if (row.delta === null) return 'n/a';
  if (row.delta === 0) return 'no change';
  return `${row.delta > 0 ? '+' : ''}${number(row.key, row.delta)}`;
}
const outcomeValue = (outcome: Outcome) => (outcome?.value === null || outcome?.value === undefined ? 'n/a'
  : `${outcome.value}${outcome.unit ? ` ${outcome.unit}` : ''}`);

function schedule() {
  clearTimeout(poll);
  if (data.value?.running) poll = setTimeout(() => void load(), 4000);
}

async function load() {
  loading.value = true;
  try {
    const response = await makeRequest(base.value);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detail(body, 'The plan is unavailable.'); return; }
    data.value = body as PlanResponse;
    error.value = '';
  } catch { error.value = 'The plan is unavailable.'; }
  finally { loading.value = false; schedule(); }
}

function period(): { period_from?: string; period_to?: string } | null {
  if (preset.value !== 'custom') {
    const to = new Date();
    const from = new Date(to.getTime() - (Number(preset.value) - 1) * 86_400_000);
    return { period_from: from.toISOString().slice(0, 10), period_to: to.toISOString().slice(0, 10) };
  }
  if (!customFrom.value || !customTo.value) { error.value = 'Choose the first and last day of the evidence period.'; return null; }
  return { period_from: customFrom.value, period_to: customTo.value };
}

async function generate() {
  const body = period(); if (!body) return;
  busy.value = true; error.value = ''; notice.value = '';
  try {
    const response = await makeRequest(base.value, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detail(answer, 'The plan could not be started.'); return; }
    notice.value = 'Writing the plan from the evidence of this period. This takes a minute or two.';
    data.value = { ...(data.value ?? { plan: null, failed: null }), running: true, failed: null };
    schedule();
  } catch { error.value = 'The plan could not be started.'; }
  finally { busy.value = false; }
}

async function refreshProgress() {
  busy.value = true; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/refresh`, { method: 'POST' });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detail(body, 'The plan could not be refreshed.'); return; }
    data.value = body as PlanResponse;
    const counts = (body as { refreshed?: { closed: number; reopened: number; judged: number } }).refreshed;
    notice.value = counts ? `Rechecked: ${counts.closed} closed by evidence, ${counts.reopened} reopened, ${counts.judged} outcomes measured.` : '';
  } catch { error.value = 'The plan could not be refreshed.'; }
  finally { busy.value = false; }
}

const exporting = ref('');
/** Download the plan: Markdown and text come from the API; the PDF is drawn here from the same Markdown. */
async function exportAs(format: 'md' | 'txt' | 'pdf') {
  exporting.value = format; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/export?format=${format === 'txt' ? 'txt' : 'md'}`);
    const body = await response.json().catch(() => ({})) as { filename?: string; content?: string; detail?: unknown };
    if (!response.ok || typeof body.content !== 'string' || !body.filename) { error.value = detail(body, 'The plan could not be exported.'); return; }
    if (format === 'pdf') downloadFile(body.filename.replace(/\.md$/, '.pdf'), await markdownPdf(body.content), 'application/pdf');
    else downloadFile(body.filename, body.content, format === 'md' ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8');
  } catch { error.value = 'The plan could not be exported.'; }
  finally { exporting.value = ''; }
}

/** Put the plan's tasks on the project roadmap; cards already there keep their progress. */
async function saveRoadmap() {
  busy.value = true; error.value = ''; notice.value = '';
  try {
    const response = await makeRequest(`/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins/roadmap`, { method: 'POST' });
    const body = await response.json().catch(() => ({})) as { saved?: { added: number; kept: number }; detail?: unknown };
    if (!response.ok || !body.saved) { error.value = detail(body, 'The plan could not be saved to the roadmap.'); return; }
    const { added, kept } = body.saved;
    notice.value = `Saved to the roadmap: ${added} new card${added === 1 ? '' : 's'}${kept ? `, ${kept} already there kept their progress` : ''}.`;
    emit('roadmap');
  } catch { error.value = 'The plan could not be saved to the roadmap.'; }
  finally { busy.value = false; }
}

watch(() => props.projectId, () => { data.value = null; notice.value = ''; void load(); }, { immediate: true });
onBeforeUnmount(() => clearTimeout(poll));
</script>

<template>
  <div class="ci-plan" aria-labelledby="ci-plan-title">
    <div class="ci-plan-head">
      <h3 id="ci-plan-title" class="ci-day-title"><ListChecks aria-hidden="true" />Improvement plan</h3>
      <span class="rt-tag" data-tone="warn">AI plan — a hypothesis, review before acting</span>
    </div>
    <p class="rt-hint rt-m0">The plan reads check-ins, Sentry, route latency, the regression check, code quality and API contracts
      from the period you choose, and ranks the work by computed priority. A task closes only when its evidence is gone; then its
      metric is compared before and after.</p>

    <form class="ci-plan-form" @submit.prevent="generate">
      <label class="ci-field">Evidence from
        <select v-model="preset" aria-label="Evidence period">
          <option v-for="days in PRESETS" :key="days" :value="days">Last {{ days }} days</option>
          <option value="custom">Custom dates</option>
        </select>
      </label>
      <template v-if="preset === 'custom'">
        <label class="ci-field">From<input v-model="customFrom" type="date" required /></label>
        <label class="ci-field">To<input v-model="customTo" type="date" required /></label>
      </template>
      <button type="submit" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="busy || data?.running">
        <RefreshCw v-if="busy || data?.running" class="rt-spin" aria-hidden="true" /><Sparkles v-else aria-hidden="true" />{{ busy || data?.running ? 'Writing the plan…' : plan ? 'Write a new version' : 'Write the plan' }}</button>
      <button v-if="plan" type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="refreshProgress">
        <RefreshCw :class="{ 'rt-spin': busy }" aria-hidden="true" />Recheck progress</button>
    </form>
    <div v-if="plan" class="ci-plan-actions" role="group" aria-label="Plan actions">
      <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="busy" @click="saveRoadmap">
        <KanbanSquare aria-hidden="true" />Save as roadmap</button>
      <span class="ci-plan-export" role="group" aria-label="Export">
        <Download aria-hidden="true" /><span class="rt-hint rt-m0">Export</span>
        <button v-for="format in (['pdf', 'md', 'txt'] as const)" :key="format" type="button" class="rt-btn rt-btn-sm"
          :disabled="!!exporting" @click="exportAs(format)">{{ format === 'md' ? 'Markdown' : format.toUpperCase() }}</button>
      </span>
    </div>

    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="data?.running" class="rt-note" data-tone="warn" role="status" aria-live="polite">
      <RefreshCw class="rt-spin" aria-hidden="true" /><span>{{ notice || 'A plan is being written. This takes a minute or two.' }}</span></p>
    <p v-else-if="notice" class="rt-hint rt-m0" role="status">{{ notice }}</p>
    <p v-if="data?.failed && !data.running" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ data.failed.error }}</span></p>
    <p v-if="loading && !data" class="rt-hint">Loading the plan…</p>
    <p v-else-if="data && !plan && !data.running" class="rt-hint">No plan yet. Choose the evidence period and write one.</p>

    <template v-if="plan">
      <p class="rt-hint rt-m0">Version {{ plan.version }} · evidence from {{ day(plan.period.from) }} to {{ day(plan.period.to) }} ·
        written {{ day(plan.created_at) }}{{ plan.trigger === 'weekly' ? ' by the weekly refresh' : '' }} · {{ plan.model }}</p>
      <p v-for="[source, row] in skipped" :key="source" class="rt-hint rt-m0" :data-source="source">
        {{ SOURCE_LABELS[source] || source }}: {{ row.status === 'unavailable' ? 'could not be read, left out' : 'no evidence in this period' }}.</p>
      <section class="ci-plan-overview" aria-label="Summary">
        <p v-if="plan.summary" class="ci-plan-summary">{{ plan.summary }}</p>
        <template v-if="plan.themes.length">
          <h4 class="ci-plan-subtitle">Issue types</h4>
          <ul class="ci-md-list" aria-label="Issue types"><li v-for="theme in plan.themes" :key="theme">{{ theme }}</li></ul>
        </template>
        <p v-if="summary" class="rt-hint rt-m0">{{ summary.tasks_done }} of {{ summary.tasks }} tasks closed by evidence ·
          {{ summary.evidence_resolved }} of {{ summary.evidence_total }} evidence items resolved<template v-if="summary.evidence_dismissed">
          ({{ summary.evidence_dismissed }} dismissed)</template><template v-if="summary.improved"> · {{ summary.improved }} measured improvements</template></p>
        <div v-if="summary" class="ci-plan-bar" role="progressbar" :aria-valuenow="resolvedShare" aria-valuemin="0" aria-valuemax="100"
          :aria-label="`${resolvedShare}% of evidence closed`"><span :style="{ width: `${resolvedShare}%` }" /></div>
      </section>

      <section v-for="group in bands" :key="group.name" class="ci-plan-band" :aria-labelledby="`ci-band-${group.name}`">
        <h4 :id="`ci-band-${group.name}`" class="ci-band-title"><span class="rt-tag" :data-tone="BAND_TONES[group.name]">{{ group.name }}</span>
          {{ BAND_NAMES[group.name] }}<span class="rt-hint rt-m0"> · {{ group.tasks.length }} task{{ group.tasks.length === 1 ? '' : 's' }}</span></h4>
        <article v-for="task in group.tasks" :key="task.task_id" class="ci-plan-task" :data-status="task.status">
          <header class="ci-plan-task-head">
            <h5 class="ci-task-title"><span class="ci-task-number">{{ task.number }}.</span> {{ task.title }}</h5>
            <span class="ci-effort" :data-effort="task.effort" :title="EFFORT_HINTS[task.effort]">Effort {{ task.effort }}</span>
            <span class="rt-hint rt-m0">{{ task.owner_sub || task.suggested_owner || 'Unassigned' }}</span>
            <span v-if="task.origin === 'computed'" class="rt-tag" data-tone="warn">Added: top priority</span>
            <span v-if="task.status === 'done'" class="rt-tag" data-tone="good">Closed by evidence</span>
          </header>
          <dl class="ci-task-body">
            <div v-if="task.why" class="ci-task-row" data-row="why"><dt>Why</dt><dd>{{ task.why }}</dd></div>
            <div v-if="task.steps.length" class="ci-task-row" data-row="steps"><dt>Steps</dt><dd><ol class="ci-task-steps"><li v-for="step in task.steps" :key="step">{{ step }}</li></ol></dd></div>
            <div v-if="task.expected_outcome" class="ci-task-row" data-row="done"><dt>Done when</dt><dd>{{ task.expected_outcome }}</dd></div>
            <div v-if="task.evidence_summary?.total" class="ci-task-row" data-row="evidence"><dt>Evidence</dt><dd class="ci-task-evidence">
              <template v-if="task.evidence_summary.sentry">
                <a v-if="task.evidence_summary.sentry.url" :href="task.evidence_summary.sentry.url" target="_blank" rel="noopener noreferrer">
                  {{ task.evidence_summary.sentry.issues }} Sentry issue{{ task.evidence_summary.sentry.issues === 1 ? '' : 's' }} ·
                  {{ compact(task.evidence_summary.sentry.events) }} events<ExternalLink aria-hidden="true" /></a>
                <span v-else>{{ task.evidence_summary.sentry.issues }} Sentry issue{{ task.evidence_summary.sentry.issues === 1 ? '' : 's' }} ·
                  {{ compact(task.evidence_summary.sentry.events) }} events</span>
              </template>
              <span v-if="otherEvidence(task.evidence_summary)">{{ otherEvidence(task.evidence_summary) }}</span>
              <span class="rt-hint rt-m0">{{ task.evidence_summary.closed }} of {{ task.evidence_summary.total }} resolved</span>
            </dd></div>
          </dl>
          <p v-if="task.outcome === 'pending' && task.observed_until" class="rt-hint rt-m0" data-outcome="pending">
            Measuring the result until {{ day(task.observed_until) }}.</p>
          <p v-else-if="task.outcome" class="ci-outcome" :data-outcome="task.outcome">
            <span class="rt-tag" :data-tone="OUTCOME_TONES[task.outcome]">{{ OUTCOME_LABELS[task.outcome] || task.outcome }}</span>
            {{ outcomeValue(task.outcome_before) }} → {{ outcomeValue(task.outcome_after) }}</p>
        </article>
      </section>

      <details class="ci-plan-scorecard">
        <summary>Scorecard: the evidence period against the same number of days ending today</summary>
        <div class="ci-table-wrap">
          <table class="ci-table">
            <thead><tr><th scope="col">Metric</th><th scope="col">Baseline</th><th scope="col">Now</th><th scope="col">Change</th></tr></thead>
            <tbody>
              <tr v-for="row in data?.scorecard ?? []" :key="row.key" :data-key="row.key">
                <th scope="row">{{ row.label }}</th>
                <td>{{ number(row.key, row.baseline) }}</td>
                <td>{{ number(row.key, row.now) }}</td>
                <td><span class="ci-delta" :data-tone="row.better === null ? undefined : row.better ? 'good' : 'bad'">{{ delta(row) }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>

      <section v-if="plan.risks.length" class="ci-plan-risks" aria-labelledby="ci-plan-risks-title">
        <h4 id="ci-plan-risks-title" class="ci-plan-subtitle">Risks</h4>
        <ul class="ci-md-list"><li v-for="risk in plan.risks" :key="risk">{{ risk }}</li></ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.ci-plan { margin-top: .75rem; display: grid; gap: .6rem; }
.ci-plan-head { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
.ci-day-title { margin: 0; font-size: .8rem; font-weight: 600; display: flex; align-items: center; gap: .35rem; }
.ci-plan-form { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .75rem; }
.ci-field { display: flex; align-items: center; gap: .35rem; font-size: .8rem; }
.ci-field select, .ci-field input { padding: .3rem .45rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; }
.ci-plan-summary { margin: 0; font-size: .85rem; }
.ci-plan-bar { height: .4rem; border-radius: 999px; background: var(--shell-line); overflow: hidden; }
.ci-plan-bar span { display: block; height: 100%; background: currentColor; }
.ci-table-wrap { overflow-x: auto; }
.ci-table { width: 100%; border-collapse: collapse; font-size: .82rem; }
.ci-table caption { text-align: left; padding-bottom: .3rem; }
.ci-table th, .ci-table td { text-align: left; padding: .4rem .5rem; border-bottom: 1px solid var(--shell-line); }
.ci-table tbody th { font-weight: 400; }
.ci-delta[data-tone="good"] { font-weight: 600; }
.ci-delta[data-tone="bad"] { font-weight: 600; text-decoration: underline dotted; }
.ci-plan-band { display: grid; gap: .5rem; }
.ci-plan-task { display: grid; gap: .45rem; padding: .8rem; border: 1px solid var(--shell-line); border-radius: .6rem; font-size: .82rem; }
.ci-plan-task[data-status="dropped"] { opacity: .6; }
.ci-plan-task[data-status="done"] { border-style: dashed; }
.ci-plan-task-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: .3rem .6rem; }
.ci-plan-actions { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .75rem; }
.ci-plan-export { display: inline-flex; flex-wrap: wrap; align-items: center; gap: .35rem; }
.ci-plan-overview { display: grid; gap: .45rem; padding: .7rem; border: 1px solid var(--shell-line); border-radius: .6rem; }
.ci-plan-subtitle { margin: .2rem 0 0; font-size: .8rem; font-weight: 600; }
/* The app resets list styles; plan lists show their bullets and numbers like Markdown. */
.ci-md-list { margin: 0; padding-left: 1.3rem; list-style: disc; display: grid; gap: .2rem; font-size: .84rem; line-height: 1.5; }
.ci-md-list li::marker { color: var(--shell-text-3, currentColor); }
.ci-band-title { margin: .4rem 0 0; display: flex; align-items: center; gap: .45rem; font-size: .9rem; font-weight: 600; }
.ci-task-title { margin: 0; flex: 1 1 18rem; font-size: .9rem; font-weight: 600; line-height: 1.35; }
.ci-task-number { color: var(--shell-muted, inherit); opacity: .7; }
.ci-task-body { display: grid; gap: .4rem; margin: .2rem 0 0; line-height: 1.5; }
/* Each part of a task is its own panel, so Why, Steps, Done when and Evidence read as separate sections. */
.ci-task-row { display: grid; grid-template-columns: 6.5rem minmax(0, 1fr); gap: .25rem .75rem; padding: .55rem .7rem;
  border: 1px solid var(--shell-line); border-left-width: 3px; border-radius: .45rem; background: rgb(255 255 255 / .02); }
.ci-task-row[data-row="why"] { border-left-color: #60a5fa; }
.ci-task-row[data-row="steps"] { border-left-color: #a78bfa; }
.ci-task-row[data-row="done"] { border-left-color: #34d399; }
.ci-task-row[data-row="evidence"] { border-left-color: #fbbf24; }
.ci-task-row dt { font-weight: 600; opacity: .8; }
.ci-task-row dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.ci-task-steps { margin: 0; padding-left: 1.3rem; list-style: decimal; display: grid; gap: .15rem; }
.ci-task-steps li::marker { font-weight: 600; }
/* Effort: one colour per level. */
.ci-effort { display: inline-flex; align-items: center; min-height: 1.4rem; padding: 0 .5rem; border: 1px solid; border-radius: .4375rem;
  font-family: var(--font-mono); font-size: .72rem; white-space: nowrap; }
.ci-effort[data-effort="S"] { color: #34d399; border-color: rgb(52 211 153 / .35); background: rgb(52 211 153 / .08); }
.ci-effort[data-effort="M"] { color: #fcd34d; border-color: rgb(251 191 36 / .35); background: rgb(251 191 36 / .08); }
.ci-effort[data-effort="L"] { color: #fb7185; border-color: rgb(251 113 133 / .35); background: rgb(251 113 133 / .08); }
:global(.app-shell[data-theme="light"] .ci-effort[data-effort="S"]) { color: #047857; }
:global(.app-shell[data-theme="light"] .ci-effort[data-effort="M"]) { color: #b45309; }
:global(.app-shell[data-theme="light"] .ci-effort[data-effort="L"]) { color: #be123c; }
.ci-task-evidence { display: flex; flex-wrap: wrap; align-items: center; gap: .25rem .75rem; }
.ci-task-evidence a { display: inline-flex; align-items: center; gap: .25rem; }
.ci-plan-scorecard summary { cursor: pointer; font-size: .82rem; font-weight: 600; }
@media (max-width: 36rem) { .ci-task-row { grid-template-columns: minmax(0, 1fr); } }
.ci-outcome { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.ci-plan-risks { display: grid; gap: .35rem; padding: .7rem; border: 1px solid var(--shell-line); border-radius: .6rem; }
.ci-plan svg { width: 1rem; height: 1rem; }
</style>
