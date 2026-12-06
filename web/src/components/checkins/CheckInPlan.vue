<script setup lang="ts">
// The project's AI improvement plan: prioritized tasks from the evidence of a chosen period, closed by that evidence,
// with the scorecard and per-task outcomes that show whether the work made the project better.
// Contract: .archcore/check-in-calendar/check-in-improvement-plan.spec.md.
import { AlertTriangle, ListChecks, RefreshCw, Sparkles } from 'lucide-vue-next';
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';

const props = defineProps<{ projectId: string }>();
const emit = defineEmits<{ (event: 'select', checkInId: string): void }>();

type Evidence = { evidence_id: string; source: string; title: string; severity: string; score: number; state: string };
type Outcome = { kind?: string; value?: number | null; unit?: string } | null;
type Task = {
  task_id: string; lineage_id: string; band: 'P0' | 'P1' | 'P2'; score: number; title: string; why: string; steps: string[];
  evidence_ids: string[]; suggested_owner: string | null; owner_sub: string | null; effort: string; expected_outcome: string;
  metric: string; origin: string; status: string; auto_closed: boolean; done_at: string | null; observed_until: string | null;
  outcome: string | null; outcome_before: Outcome; outcome_after: Outcome; links: { system: string; external_key: string; url: string | null }[];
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
const MOVES: Record<string, { value: string; label: string }[]> = {
  proposed: [{ value: 'accepted', label: 'Accept' }, { value: 'dropped', label: 'Drop' }],
  accepted: [{ value: 'in_progress', label: 'Start' }, { value: 'dropped', label: 'Drop' }],
  in_progress: [{ value: 'accepted', label: 'Pause' }, { value: 'dropped', label: 'Drop' }],
  dropped: [{ value: 'proposed', label: 'Restore' }],
  done: [],
};
const STATUS_LABELS: Record<string, string> = {
  proposed: 'Proposed', accepted: 'Accepted', in_progress: 'In progress', done: 'Done', dropped: 'Dropped',
};
const OUTCOME_LABELS: Record<string, string> = {
  improved: 'Improved', unchanged: 'No measurable change', regressed: 'Got worse', not_measurable: 'Not measurable',
};
const OUTCOME_TONES: Record<string, string> = { improved: 'good', regressed: 'bad' };
const STATE_TONES: Record<string, string> = { resolved: 'good', accepted: 'good', present: 'warn' };
const SOURCE_LABELS: Record<string, string> = {
  checkins: 'Check-ins', gate: 'Release gate', code_quality: 'Code quality', routes: 'Route latency', sentry: 'Sentry',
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
const evidenceById = computed(() => new Map((data.value?.evidence ?? []).map((row) => [row.evidence_id, row])));
const bands = computed(() => BANDS.map((name) => ({ name, tasks: (data.value?.tasks ?? []).filter((task) => task.band === name) }))
  .filter((group) => group.tasks.length));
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
const chipLabel = (id: string) => evidenceById.value.get(id)?.title ?? id;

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

async function move(task: Task, status: string) {
  error.value = '';
  try {
    const response = await makeRequest(`${base.value}/tasks/${task.task_id}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }) });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detail(body, 'The task could not be updated.'); return; }
    const updated = (body as { task: Task }).task;
    if (data.value?.tasks) data.value.tasks = data.value.tasks.map((row) => (row.task_id === updated.task_id ? { ...row, ...updated } : row));
  } catch { error.value = 'The task could not be updated.'; }
}

function open(id: string) {
  if (id.startsWith('checkin:')) emit('select', id.slice('checkin:'.length));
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
    <p class="rt-hint rt-m0">The plan reads check-ins, Sentry, route latency, the release gate, code quality and API contracts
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
        <Sparkles aria-hidden="true" />{{ plan ? 'Write a new version' : 'Write the plan' }}</button>
      <button v-if="plan" type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="refreshProgress">
        <RefreshCw :class="{ 'rt-spin': busy }" aria-hidden="true" />Recheck progress</button>
    </form>

    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="data?.running" class="rt-note" data-tone="warn" role="status"><span>{{ notice || 'A plan is being written.' }}</span></p>
    <p v-else-if="notice" class="rt-hint rt-m0" role="status">{{ notice }}</p>
    <p v-if="data?.failed && !data.running" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ data.failed.error }}</span></p>
    <p v-if="loading && !data" class="rt-hint">Loading the plan…</p>
    <p v-else-if="data && !plan && !data.running" class="rt-hint">No plan yet. Choose the evidence period and write one.</p>

    <template v-if="plan">
      <p class="rt-hint rt-m0">Version {{ plan.version }} · evidence from {{ day(plan.period.from) }} to {{ day(plan.period.to) }} ·
        written {{ day(plan.created_at) }}{{ plan.trigger === 'weekly' ? ' by the weekly refresh' : '' }} · {{ plan.model }}</p>
      <p v-for="[source, row] in skipped" :key="source" class="rt-hint rt-m0" :data-source="source">
        {{ SOURCE_LABELS[source] || source }}: {{ row.status === 'unavailable' ? 'could not be read, left out' : 'no evidence in this period' }}.</p>
      <p v-if="plan.summary" class="ci-plan-summary">{{ plan.summary }}</p>

      <div v-if="summary" class="ci-plan-progress" aria-label="Progress">
        <p class="rt-m0"><b>Since this plan started:</b> {{ summary.tasks_done }} of {{ summary.tasks }} tasks done,
          {{ summary.improved }} measured improvements<template v-if="summary.pending">, {{ summary.pending }} still being observed</template><template
            v-if="summary.weighted_risk_change_pct !== null">, weighted risk {{ summary.weighted_risk_change_pct > 0 ? '+' : '' }}{{ summary.weighted_risk_change_pct }}%</template>.</p>
        <div class="ci-plan-bar" role="progressbar" :aria-valuenow="resolvedShare" aria-valuemin="0" aria-valuemax="100"
          :aria-label="`${resolvedShare}% of evidence closed`"><span :style="{ width: `${resolvedShare}%` }" /></div>
        <p class="rt-hint rt-m0">{{ summary.evidence_resolved }} of {{ summary.evidence_total }} evidence items resolved
          ({{ summary.evidence_dismissed }} dismissed).</p>
      </div>

      <div class="ci-table-wrap">
        <table class="ci-table ci-scorecard">
          <caption class="rt-hint">Scorecard: the evidence period against the same number of days ending today.</caption>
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

      <section v-for="group in bands" :key="group.name" class="ci-plan-band" :aria-label="`${group.name} tasks`">
        <h4 class="ci-day-title"><span class="rt-tag" :data-tone="BAND_TONES[group.name]">{{ group.name }}</span></h4>
        <article v-for="task in group.tasks" :key="task.task_id" class="ci-plan-task" :data-status="task.status">
          <header class="ci-plan-task-head">
            <b>{{ task.title }}</b>
            <span class="rt-tag">{{ STATUS_LABELS[task.status] || task.status }}</span>
            <span v-if="task.origin === 'computed'" class="rt-tag" data-tone="warn">Added: top priority</span>
            <span class="rt-hint rt-m0">Effort {{ task.effort }} · {{ task.owner_sub || task.suggested_owner || 'Unassigned' }}</span>
          </header>
          <p v-if="task.why" class="rt-m0">{{ task.why }}</p>
          <details v-if="task.steps.length"><summary>Steps</summary><ol><li v-for="step in task.steps" :key="step">{{ step }}</li></ol></details>
          <p v-if="task.expected_outcome" class="rt-hint rt-m0">Expected: {{ task.expected_outcome }}</p>
          <ul class="ci-plan-chips" aria-label="Evidence">
            <li v-for="id in task.evidence_ids" :key="id">
              <button v-if="id.startsWith('checkin:')" type="button" class="ci-chip" :data-tone="STATE_TONES[evidenceById.get(id)?.state || '']"
                @click="open(id)">{{ chipLabel(id) }} · {{ evidenceById.get(id)?.state }}</button>
              <span v-else class="ci-chip" :data-tone="STATE_TONES[evidenceById.get(id)?.state || '']">
                {{ SOURCE_LABELS[evidenceById.get(id)?.source || ''] || '' }}: {{ chipLabel(id) }} · {{ evidenceById.get(id)?.state }}</span>
            </li>
          </ul>
          <p v-if="task.status === 'done' && task.auto_closed && task.done_at" class="rt-hint rt-m0">Closed by evidence on {{ day(task.done_at) }}.</p>
          <p v-if="task.outcome === 'pending' && task.observed_until" class="rt-hint rt-m0" data-outcome="pending">
            Measuring the result until {{ day(task.observed_until) }}.</p>
          <p v-else-if="task.outcome" class="ci-outcome" :data-outcome="task.outcome">
            <span class="rt-tag" :data-tone="OUTCOME_TONES[task.outcome]">{{ OUTCOME_LABELS[task.outcome] || task.outcome }}</span>
            {{ outcomeValue(task.outcome_before) }} → {{ outcomeValue(task.outcome_after) }}</p>
          <p v-for="link in task.links" :key="link.system" class="rt-hint rt-m0">
            <a v-if="link.url" :href="link.url" target="_blank" rel="noopener noreferrer">{{ link.external_key }}</a>
            <span v-else>{{ link.external_key }}</span></p>
          <div v-if="MOVES[task.status]?.length" class="rt-actions">
            <button v-for="next in MOVES[task.status]" :key="next.value" type="button" class="rt-btn rt-btn-sm"
              :data-variant="next.value === 'dropped' ? 'danger' : undefined" @click="move(task, next.value)">{{ next.label }}</button>
          </div>
        </article>
      </section>

      <template v-if="plan.risks.length">
        <h4 class="ci-day-title">Risks</h4>
        <ul class="ci-plan-risks"><li v-for="risk in plan.risks" :key="risk">{{ risk }}</li></ul>
      </template>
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
.ci-plan-progress { display: grid; gap: .35rem; padding: .6rem; border: 1px solid var(--shell-line); border-radius: .6rem; font-size: .82rem; }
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
.ci-plan-task { display: grid; gap: .35rem; padding: .6rem; border: 1px solid var(--shell-line); border-radius: .6rem; font-size: .82rem; }
.ci-plan-task[data-status="dropped"] { opacity: .6; }
.ci-plan-task[data-status="done"] { border-style: dashed; }
.ci-plan-task-head { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.ci-plan-task ol { margin: .3rem 0 0; padding-left: 1.2rem; }
.ci-plan-chips { display: flex; flex-wrap: wrap; gap: .3rem; margin: 0; padding: 0; list-style: none; }
.ci-chip { display: inline-block; max-width: 100%; padding: .15rem .45rem; border: 1px solid var(--shell-line); border-radius: 999px;
  background: transparent; color: inherit; font: inherit; font-size: .74rem; overflow-wrap: anywhere; text-align: left; }
button.ci-chip { cursor: pointer; }
.ci-chip[data-tone="good"] { border-style: dashed; }
.ci-outcome { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; }
.ci-plan-risks { margin: 0; padding-left: 1.2rem; font-size: .82rem; }
.ci-plan svg { width: 1rem; height: 1rem; }
</style>
