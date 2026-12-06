<script setup lang="ts">
// One check-in: evidence, why it exists, its activity, and the moves a user may make (plan T10).
// Contract: .archcore/check-in-calendar/check-in-lifecycle.spec.md — callers never resolve; verification does.
import { AlertTriangle, ExternalLink, Sparkles, ThumbsDown, ThumbsUp, X } from 'lucide-vue-next';
import { computed, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';

const props = defineProps<{ projectId: string; checkInId: string; now?: string }>();
const emit = defineEmits<{ (event: 'updated', checkIn: CheckIn): void; (event: 'close'): void }>();

type Evidence = { issue_id?: string; exception_type?: string; count?: number; first_seen?: string | null; last_seen?: string | null;
  permalink?: string | null; symbol_id?: string | null; release?: string | null; environment?: string | null };
type CheckIn = { id: string; project_id: string; title: string; status: string; severity: string; due_at: string | null;
  owner_sub?: string | null; source?: string; reopen_count?: number; done_at?: string | null; snooze_until?: string | null;
  dismiss_reason?: string | null; dismiss_note?: string | null; evidence: Evidence };
type Activity = { actor: string; action: string; from_status: string | null; to_status: string | null; reason: string | null;
  note: string | null; created_at: string };
type Action = { status: string; label: string };
type Analysis = { label: string; root_cause: string; confidence: string; suggested_fix: string; steps: string[];
  evidence_refs: string[]; model: string; provider: string; created_at: string; source_available?: boolean;
  rating: 'helpful' | 'not_helpful' | null; rated_by: string | null };

const ACTIONS: Record<string, Action[]> = {
  open: [{ status: 'in_progress', label: 'Start' }, { status: 'awaiting_verification', label: 'Mark done' }],
  in_progress: [{ status: 'awaiting_verification', label: 'Mark done' }, { status: 'open', label: 'Stop' }],
  awaiting_verification: [{ status: 'in_progress', label: 'Not done yet' }],
  resolved: [{ status: 'open', label: 'Reopen' }],
  snoozed: [{ status: 'open', label: 'Wake up now' }],
  dismissed: [{ status: 'open', label: 'Reopen' }],
};
const DISMISS_REASONS = [
  { value: 'noise', label: 'Noise' }, { value: 'duplicate', label: 'Duplicate' }, { value: 'wont_fix', label: "Won't fix" },
  { value: 'not_mine', label: 'Not mine' }, { value: 'other', label: 'Other' },
];
const STATUS_LABELS: Record<string, string> = {
  open: 'Open', in_progress: 'In progress', awaiting_verification: 'Awaiting verification',
  resolved: 'Resolved', snoozed: 'Snoozed', dismissed: 'Dismissed',
};

const checkIn = ref<CheckIn | null>(null);
const activity = ref<Activity[]>([]);
const loading = ref(false);
const busy = ref(false);
const error = ref('');
const dismissReason = ref('');
const dismissNote = ref('');
const snoozeDate = ref('');

const base = computed(() =>
  `/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins/${encodeURIComponent(props.checkInId)}`);
const now = computed(() => (props.now ? new Date(props.now) : new Date()));
const actions = computed(() => ACTIONS[checkIn.value?.status ?? ''] ?? []);
const canSnooze = computed(() => ['open', 'in_progress'].includes(checkIn.value?.status ?? ''));
const canDismiss = computed(() => ['open', 'in_progress', 'snoozed'].includes(checkIn.value?.status ?? ''));
/** Snoozing returns the check-in on a later UTC day, so the earliest choice is tomorrow. */
const snoozeMin = computed(() => new Date(now.value.getTime() + 86_400_000).toISOString().slice(0, 10));
const permalink = computed(() => {
  const link = checkIn.value?.evidence?.permalink || '';
  return /^https?:\/\//i.test(link) ? link : '';
});

const when = (value?: string | null) => (value ? new Date(value).toLocaleString() : '—');
const detailOf = (data: any, fallback: string) => {
  const detail = data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && typeof detail[0]?.msg === 'string') return detail[0].msg;
  return fallback;
};

const load = async () => {
  loading.value = true; error.value = '';
  try {
    const response = await makeRequest(base.value);
    const data = await response.json().catch(() => ({})) as { check_in?: CheckIn; activity?: Activity[] };
    if (!response.ok || !data.check_in) { error.value = detailOf(data, 'The check-in is unavailable.'); checkIn.value = null; return; }
    checkIn.value = data.check_in;
    activity.value = data.activity ?? [];
  } catch { error.value = 'The check-in is unavailable.'; }
  finally { loading.value = false; }
};

const move = async (status: string, extra: Record<string, string> = {}) => {
  busy.value = true; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/transition`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status, ...extra }) });
    const data = await response.json().catch(() => ({})) as { check_in?: CheckIn };
    if (!response.ok || !data.check_in) { error.value = detailOf(data, 'The check-in could not be updated.'); return; }
    checkIn.value = data.check_in;
    emit('updated', data.check_in);
    void loadActivity();
  } catch { error.value = 'The check-in could not be updated.'; }
  finally { busy.value = false; }
};
const loadActivity = async () => {
  const response = await makeRequest(base.value).catch(() => null);
  const data = response?.ok ? await response.json().catch(() => ({})) as { activity?: Activity[] } : {};
  if (data.activity) activity.value = data.activity;
};

const dismiss = async () => {
  if (!dismissReason.value) { error.value = 'Choose why you dismiss this check-in.'; return; }
  await move('dismissed', { reason: dismissReason.value, ...(dismissNote.value.trim() ? { note: dismissNote.value.trim() } : {}) });
  if (!error.value) { dismissReason.value = ''; dismissNote.value = ''; }
};
const snooze = async () => {
  if (!snoozeDate.value) { error.value = 'Choose the day the check-in should return.'; return; }
  await move('snoozed', { snooze_until: `${snoozeDate.value}T00:00:00Z` });
  if (!error.value) snoozeDate.value = '';
};

// ---- AI root cause (.archcore/check-in-calendar/check-in-root-cause.spec.md) ----
const analysis = ref<Analysis | null>(null);
const analyzing = ref(false);
const analysisError = ref('');
const canAnalyze = computed(() => checkIn.value?.source === 'sentry');
const evidenceLabels = computed(() => (analysis.value?.evidence_refs ?? []).map((ref) =>
  ref === 'issue' ? 'Sentry issue summary' : ref.startsWith('frame:') ? `Frame ${Number(ref.slice(6)) + 1}` : ref));

const loadAnalysis = async () => {
  const response = await makeRequest(`${base.value}/analysis`).catch(() => null);
  const data = response?.ok ? await response.json().catch(() => ({})) as { analysis?: Analysis | null } : {};
  analysis.value = data.analysis ?? null;
};
const runAnalysis = async () => {
  analyzing.value = true; analysisError.value = '';
  try {
    const response = await makeRequest(`${base.value}/analysis`, { method: 'POST' });
    const data = await response.json().catch(() => ({})) as { analysis?: Analysis };
    if (!response.ok || !data.analysis) { analysisError.value = detailOf(data, 'The analysis could not be made.'); return; }
    analysis.value = data.analysis;
    void loadActivity();
  } catch { analysisError.value = 'The analysis could not be made.'; }
  finally { analyzing.value = false; }
};
const rate = async (rating: 'helpful' | 'not_helpful') => {
  analysisError.value = '';
  try {
    const response = await makeRequest(`${base.value}/analysis/rating`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rating }) });
    const data = await response.json().catch(() => ({})) as { analysis?: Analysis };
    if (!response.ok || !data.analysis) { analysisError.value = detailOf(data, 'The rating could not be saved.'); return; }
    analysis.value = data.analysis;
  } catch { analysisError.value = 'The rating could not be saved.'; }
};

const activityText = (entry: Pick<Activity, 'actor' | 'action' | 'to_status'> & { note?: string | null }) => {
  if (entry.action === 'created') return `${entry.actor} opened it`;
  if (entry.action === 'assigned') return `${entry.actor} assigned ${entry.note || 'nobody'}`;
  if (entry.action === 'analyzed') return `${entry.actor} asked for an AI analysis`;
  return `${entry.actor} moved it to ${STATUS_LABELS[entry.to_status || ''] || entry.to_status}`;
};

watch(() => props.checkInId, () => { analysis.value = null; analysisError.value = ''; void load(); void loadAnalysis(); },
  { immediate: true });
</script>

<template>
  <aside class="cd-panel" aria-labelledby="cd-title">
    <div class="cd-head">
      <h3 id="cd-title" class="cd-title">{{ checkIn?.title || 'Check-in' }}</h3>
      <button type="button" class="rt-btn rt-btn-sm" aria-label="Close check-in" @click="emit('close')"><X aria-hidden="true" /></button>
    </div>
    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="loading && !checkIn" class="rt-hint">Loading…</p>

    <template v-if="checkIn">
      <dl class="cd-facts">
        <div><dt>Status</dt><dd>{{ STATUS_LABELS[checkIn.status] || checkIn.status }}<span v-if="checkIn.reopen_count"> · reopened {{ checkIn.reopen_count }}×</span></dd></div>
        <div><dt>Severity</dt><dd>{{ checkIn.severity }}</dd></div>
        <div><dt>Owner</dt><dd>{{ checkIn.owner_sub || 'Unassigned' }}</dd></div>
        <div><dt>Due</dt><dd>{{ when(checkIn.due_at) }}</dd></div>
        <div v-if="checkIn.status === 'snoozed'"><dt>Returns</dt><dd>{{ when(checkIn.snooze_until) }}</dd></div>
        <div v-if="checkIn.status === 'dismissed'"><dt>Dismissed as</dt><dd>{{ checkIn.dismiss_reason }}<span v-if="checkIn.dismiss_note"> — {{ checkIn.dismiss_note }}</span></dd></div>
      </dl>

      <p v-if="checkIn.status === 'awaiting_verification'" class="rt-note" data-tone="warn"><span>Marked done {{ when(checkIn.done_at) }}. It resolves after Sentry reports no new events for 72 hours, and reopens if one arrives.</span></p>

      <div class="rt-actions">
        <button v-for="action in actions" :key="action.status" type="button" class="rt-btn rt-btn-sm"
          :data-variant="action.status === 'awaiting_verification' ? 'primary' : undefined" :disabled="busy" @click="move(action.status)">{{ action.label }}</button>
      </div>

      <form v-if="canSnooze" class="cd-form" @submit.prevent="snooze">
        <label>Snooze until<input v-model="snoozeDate" type="date" :min="snoozeMin" required /></label>
        <button type="submit" class="rt-btn rt-btn-sm" :disabled="busy">Snooze</button>
      </form>
      <form v-if="canDismiss" class="cd-form" @submit.prevent="dismiss">
        <label>Dismiss as
          <select v-model="dismissReason" required>
            <option value="" disabled>Choose a reason</option>
            <option v-for="reason in DISMISS_REASONS" :key="reason.value" :value="reason.value">{{ reason.label }}</option>
          </select>
        </label>
        <label>Note (optional)<input v-model="dismissNote" maxlength="2000" /></label>
        <button type="submit" class="rt-btn rt-btn-sm" data-variant="danger" :disabled="busy">Dismiss</button>
      </form>

      <h4 class="cd-sub">Evidence</h4>
      <dl class="cd-facts">
        <div v-if="checkIn.evidence.exception_type"><dt>Error</dt><dd class="rt-mono">{{ checkIn.evidence.exception_type }}</dd></div>
        <div v-if="checkIn.evidence.symbol_id"><dt>Thrown at</dt><dd class="rt-mono cd-wrap">{{ checkIn.evidence.symbol_id }}</dd></div>
        <div v-if="checkIn.evidence.count != null"><dt>Events</dt><dd>{{ checkIn.evidence.count }}</dd></div>
        <div><dt>Last seen</dt><dd>{{ when(checkIn.evidence.last_seen) }}</dd></div>
        <div v-if="checkIn.evidence.release"><dt>Release</dt><dd class="rt-mono cd-wrap">{{ checkIn.evidence.release }}</dd></div>
        <div v-if="checkIn.evidence.environment"><dt>Environment</dt><dd>{{ checkIn.evidence.environment }}</dd></div>
      </dl>
      <a v-if="permalink" class="rt-link" :href="permalink" target="_blank" rel="noopener noreferrer"><ExternalLink aria-hidden="true" />Open in Sentry</a>

      <template v-if="canAnalyze">
        <h4 class="cd-sub">AI root cause</h4>
        <p v-if="analysisError" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ analysisError }}</span></p>
        <div v-if="analysis" class="cd-analysis" aria-live="polite">
          <p class="cd-row">
            <span class="rt-tag" data-tone="warn">Hypothesis</span>
            <span class="rt-tag">{{ analysis.confidence }} confidence</span>
            <span class="rt-hint rt-m0">{{ analysis.model }} · {{ when(analysis.created_at) }}</span>
          </p>
          <p class="cd-text"><b>Probable cause:</b> {{ analysis.root_cause }}</p>
          <p v-if="analysis.suggested_fix" class="cd-text"><b>Suggested fix:</b> {{ analysis.suggested_fix }}</p>
          <ol v-if="analysis.steps.length" class="cd-steps"><li v-for="(step, index) in analysis.steps" :key="index">{{ step }}</li></ol>
          <p class="rt-hint">Based on: {{ evidenceLabels.join(', ') || 'no cited evidence' }}<span v-if="analysis.source_available === false"> · source was unavailable, so this used the Sentry summary only</span>. Check it before acting on it.</p>
          <div class="rt-actions" role="group" aria-label="Was this analysis helpful?">
            <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="analysis.rating === 'helpful'" @click="rate('helpful')"><ThumbsUp aria-hidden="true" />Helpful</button>
            <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="analysis.rating === 'not_helpful'" @click="rate('not_helpful')"><ThumbsDown aria-hidden="true" />Not helpful</button>
          </div>
        </div>
        <div class="rt-actions">
          <button type="button" class="rt-btn rt-btn-sm" :disabled="analyzing" @click="runAnalysis"><Sparkles :class="{ 'rt-spin': analyzing }" aria-hidden="true" />{{ analyzing ? 'Analyzing…' : analysis ? 'Analyze again' : 'Analyze with AI' }}</button>
          <span v-if="!analysis" class="rt-hint rt-m0">Sends the Sentry summary and the source of its frames to the project's remote model.</span>
        </div>
      </template>

      <h4 class="cd-sub">Why am I seeing this?</h4>
      <p class="rt-hint">A Sentry sync found issue {{ checkIn.evidence.issue_id || '' }} in this project and opened this check-in. Its severity follows the event count; it closes only when Sentry stays quiet after you mark it done.</p>

      <h4 class="cd-sub">Activity</h4>
      <ol class="cd-log">
        <li v-for="(entry, index) in activity" :key="index">
          <span class="rt-hint rt-m0">{{ when(entry.created_at) }}</span>
          <span>{{ activityText(entry) }}<span v-if="entry.reason"> ({{ entry.reason }})</span></span>
        </li>
      </ol>
    </template>
  </aside>
</template>

<style scoped>
.cd-panel { margin-top: .75rem; padding: .75rem; border: 1px solid var(--shell-line); border-radius: .6rem; display: grid; gap: .6rem; }
.cd-head { display: flex; align-items: flex-start; justify-content: space-between; gap: .5rem; }
.cd-title { margin: 0; font-size: .95rem; overflow-wrap: anywhere; }
.cd-sub { margin: .25rem 0 0; font-size: .8rem; }
.cd-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(10rem, 100%), 1fr)); gap: .4rem .75rem; margin: 0; font-size: .8rem; }
.cd-facts dt { font-weight: 600; }
.cd-facts dd { margin: 0; }
.cd-wrap { overflow-wrap: anywhere; }
.cd-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .5rem; font-size: .8rem; }
.cd-form label { display: grid; gap: .25rem; font-weight: 600; }
.cd-form input, .cd-form select { min-width: 0; padding: .35rem .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.cd-log { margin: 0; padding-left: 1rem; display: grid; gap: .3rem; font-size: .8rem; }
.cd-log li { display: grid; gap: .1rem; }
.cd-analysis { display: grid; gap: .4rem; padding: .6rem; border: 1px dashed var(--shell-line); border-radius: .5rem; }
.cd-row { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; margin: 0; }
.cd-text { margin: 0; font-size: .82rem; overflow-wrap: anywhere; }
.cd-steps { margin: 0; padding-left: 1.1rem; font-size: .8rem; }
.cd-analysis [aria-pressed="true"] { border-color: currentColor; font-weight: 600; }
.cd-panel svg { width: 1rem; height: 1rem; }
</style>
