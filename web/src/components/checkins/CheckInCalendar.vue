<script setup lang="ts">
// A project's check-ins as a week calendar and an agenda list (plan T9).
// Contract: .archcore/check-in-calendar/check-in-lifecycle.spec.md; day arithmetic in ./calendar.ts.
import { AlertTriangle, CalendarDays, CalendarPlus, ChevronLeft, ChevronRight, KanbanSquare, List, ListChecks, RefreshCw, SlidersHorizontal, Trash2 } from 'lucide-vue-next';
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { agenda, groupWeek, isOverdue, type CheckInItem } from './calendar';
import CheckInDetail from './CheckInDetail.vue';
import CheckInPlan from './CheckInPlan.vue';
import CheckInRoadmap from './CheckInRoadmap.vue';
import CheckInRules from './CheckInRules.vue';

const props = defineProps<{ projectId: string; now?: string }>();

type CheckIn = CheckInItem & { owner_sub?: string | null; kind?: string; source?: string; reopen_count?: number };
type StatusFilter = 'active' | 'all' | 'open' | 'in_progress' | 'awaiting_verification' | 'snoozed' | 'resolved' | 'dismissed';

const ACTIVE = new Set(['open', 'in_progress', 'awaiting_verification', 'snoozed']);
const STATUS_LABELS: Record<string, string> = {
  open: 'Open', in_progress: 'In progress', awaiting_verification: 'Awaiting verification',
  resolved: 'Resolved', snoozed: 'Snoozed', dismissed: 'Dismissed',
};
const SEVERITY_TONES: Record<string, string> = { critical: 'bad', high: 'warn' };
const DAY_MS = 86_400_000;

const checkIns = ref<CheckIn[]>([]);
const loading = ref(false);
const error = ref('');
const view = ref<'week' | 'list' | 'plan' | 'roadmap'>('week');
const statusFilter = ref<StatusFilter>('active');
const mineOnly = ref(false);
const weekOffset = ref(0);
const selectedId = ref('');
const showRules = ref(false);

const now = computed(() => (props.now ? new Date(props.now) : new Date()));
const anchor = computed(() => new Date(now.value.getTime() + weekOffset.value * 7 * DAY_MS));
const visible = computed(() => checkIns.value.filter((item) =>
  statusFilter.value === 'all' ? true
    : statusFilter.value === 'active' ? ACTIVE.has(item.status) : item.status === statusFilter.value));
// Held check-ins (past the weekly budget) wait for the digest: counted on the week, kept in the list.
const week = computed(() => groupWeek(visible.value.filter((item) => !item.held), now.value, anchor.value));
const heldCount = computed(() => visible.value.filter((item) => item.held).length);
/** Held check-ins per UTC day they arrived, so the week shows where the budget held work back. */
const heldByDay = computed(() => {
  const counts = new Map<string, number>();
  for (const item of visible.value) {
    if (!item.held || typeof item.created_at !== 'string') continue;
    const key = item.created_at.slice(0, 10);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return counts;
});
const showHeld = () => { view.value = 'list'; heldOnly.value = true; };
const heldOnly = ref(false);
const list = computed(() => agenda(heldOnly.value ? visible.value.filter((item) => item.held) : visible.value, now.value));
const overdueCount = computed(() => visible.value.filter((item) => isOverdue(item, now.value)).length);
const weekLabel = computed(() => {
  const days = week.value.days;
  return `${dayLabel(days[0].key, { month: 'short', day: 'numeric' })} – ${dayLabel(days[6].key, { month: 'short', day: 'numeric', year: 'numeric' })}`;
});

function dayLabel(key: string, options: Intl.DateTimeFormatOptions) {
  return new Intl.DateTimeFormat(undefined, { ...options, timeZone: 'UTC' }).format(new Date(`${key}T00:00:00Z`));
}
function dueLabel(item: CheckIn) {
  return item.due_at ? dayLabel(item.due_at.slice(0, 10), { weekday: 'short', month: 'short', day: 'numeric' }) : 'No due date';
}

const load = async () => {
  loading.value = true; error.value = '';
  try {
    const params = new URLSearchParams({ limit: '1000' });
    if (mineOnly.value) params.set('owner', 'mine');
    const response = await makeRequest(`/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins?${params}`);
    const data = await response.json().catch(() => ({})) as { check_ins?: CheckIn[]; detail?: unknown };
    if (!response.ok) {
      checkIns.value = [];
      error.value = typeof data.detail === 'string' ? data.detail
        : response.status === 404 ? 'The check-ins service was not found. Update and restart the web server and API.' : 'Check-ins are unavailable.';
      return;
    }
    checkIns.value = data.check_ins ?? [];
  } catch { checkIns.value = []; error.value = 'Check-ins are unavailable.'; }
  finally { loading.value = false; }
};

// ---- Sentry backlog (check-in-rules spec 23-26): errors older than the first sync belong to the plan ----
type Backlog = { cutoff: string | null; count: number; sample: { id: string; title: string }[] };
const backlog = ref<Backlog | null>(null);
const backlogConfirm = ref(false);
const backlogError = ref('');
const backlogNotice = ref('');
const backlogBase = () => `/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins/backlog`;
const loadBacklog = async () => {
  const response = await makeRequest(backlogBase()).catch(() => null);
  backlog.value = response?.ok ? ((await response.json().catch(() => null)) as Backlog | null) : null;
};
const moveBacklog = async () => {
  if (!backlog.value?.count) return;
  backlogError.value = '';
  try {
    const response = await makeRequest(`${backlogBase()}/release`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expected: backlog.value.count }) });
    const data = await response.json().catch(() => ({})) as { removed?: number; detail?: unknown };
    if (!response.ok) {
      backlogError.value = typeof data.detail === 'string' ? data.detail : 'The backlog could not be moved.';
      if (response.status === 409) await loadBacklog();
      return;
    }
    backlogConfirm.value = false;
    backlogNotice.value = `${data.removed ?? 0} backlog check-ins left the calendar. The improvement plan ranks those errors now.`;
    await Promise.all([load(), loadBacklog()]);
  } catch { backlogError.value = 'The backlog could not be moved.'; }
};

const showWeek = (offset: number) => { weekOffset.value = offset; };
const select = (id: string) => { selectedId.value = selectedId.value === id ? '' : id; };
/** Called by the detail panel after a move, so the calendar shows the new state. */
const replace = (updated: CheckIn) => {
  checkIns.value = checkIns.value.map((item) => (item.id === updated.id ? { ...item, ...updated } : item));
};

// ---- personal calendar feed (plan T40; check-in-event-tokens-and-calendar-feed spec) ----
const feed = ref<{ created_at: string; last_used_at: string | null } | null>(null);
const feedUrl = ref('');
const feedError = ref('');
const showFeed = ref(false);
const feedDetail = (data: any, fallback: string) => (typeof data?.detail === 'string' ? data.detail : fallback);
const loadFeed = async () => {
  const response = await makeRequest('/api/checkins/feed-token').catch(() => null);
  if (!response?.ok) return;
  feed.value = ((await response.json().catch(() => ({}))) as { feed?: typeof feed.value }).feed ?? null;
};
/** A new address replaces the previous one, which stops working; it is shown only now. */
const createFeed = async () => {
  feedError.value = '';
  try {
    const response = await makeRequest('/api/checkins/feed-token', { method: 'POST' });
    const data = await response.json().catch(() => ({})) as { path?: string; created_at?: string };
    if (!response.ok || !data.path) { feedError.value = feedDetail(data, 'The calendar address could not be created.'); return; }
    const origin = (globalThis as { location?: { origin?: string } }).location?.origin ?? '';
    feedUrl.value = `${origin}${data.path}`;
    feed.value = { created_at: data.created_at || new Date().toISOString(), last_used_at: null };
  } catch { feedError.value = 'The calendar address could not be created.'; }
};
const revokeFeed = async () => {
  feedError.value = '';
  try {
    const response = await makeRequest('/api/checkins/feed-token', { method: 'DELETE' });
    if (!response.ok) { feedError.value = feedDetail(await response.json().catch(() => ({})), 'The calendar address could not be turned off.'); return; }
    feed.value = null;
    feedUrl.value = '';
  } catch { feedError.value = 'The calendar address could not be turned off.'; }
};

watch(() => props.projectId, () => {
  selectedId.value = ''; showRules.value = false; weekOffset.value = 0; heldOnly.value = false; backlogConfirm.value = false;
  void load(); void loadBacklog();
}, { immediate: true });
void loadFeed();  // after the project's check-ins: the feed covers all projects, so it loads once

// ---- daily digest and weekly budget (plan T46; check-in-digest-and-noise-budget spec) ----
type Digest = { email: string; hour_utc: number; last_sent_at: string | null };
const digest = ref<Digest | null>(null);
const digestEmail = ref('');
const digestHour = ref(7);
const weeklyBudget = ref(10);
const smtpConfigured = ref(true);
const digestError = ref('');
const digestPreview = ref<{ subject: string; text: string; count: number } | null>(null);
const showDigest = (data: { subscription?: Digest | null; weekly_budget?: number; smtp_configured?: boolean }) => {
  digest.value = data.subscription ?? null;
  if (digest.value) { digestEmail.value = digest.value.email; digestHour.value = digest.value.hour_utc; }
  if (typeof data.weekly_budget === 'number') weeklyBudget.value = data.weekly_budget;
  if (typeof data.smtp_configured === 'boolean') smtpConfigured.value = data.smtp_configured;
};
const loadDigest = async () => {
  const response = await makeRequest('/api/checkins/digest').catch(() => null);
  if (response?.ok) showDigest(await response.json().catch(() => ({})));
};
const saveDigest = async () => {
  digestError.value = '';
  try {
    const response = await makeRequest('/api/checkins/digest', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: digestEmail.value.trim(), hour_utc: Number(digestHour.value), weekly_budget: Number(weeklyBudget.value) }) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) { digestError.value = feedDetail(data, 'The digest settings could not be saved.'); return; }
    showDigest(data);
  } catch { digestError.value = 'The digest settings could not be saved.'; }
};
const removeDigest = async () => {
  digestError.value = '';
  const response = await makeRequest('/api/checkins/digest', { method: 'DELETE' }).catch(() => null);
  if (!response?.ok) { digestError.value = 'The digest could not be turned off.'; return; }
  digest.value = null;
  digestPreview.value = null;
};
const previewDigest = async () => {
  digestError.value = '';
  const response = await makeRequest('/api/checkins/digest/preview').catch(() => null);
  if (!response?.ok) { digestError.value = 'The digest preview is unavailable.'; return; }
  digestPreview.value = await response.json().catch(() => null);
};
void loadDigest();
watch(mineOnly, () => void load());

// A day or the overdue strip shows a few check-ins; the rest open on request so the week stays one screen.
const DAY_LIMIT = 5; // the open day lists one check-in per row
const OVERDUE_LIMIT = 3;
const openDays = ref<Set<string>>(new Set());
const toggleDay = (key: string) => {
  const next = new Set(openDays.value);
  if (next.has(key)) next.delete(key); else next.add(key);
  openDays.value = next;
};
const shown = <T,>(key: string, items: T[], limit = DAY_LIMIT) => openDays.value.has(key) ? items : items.slice(0, limit);

// One day is open and wide (two cards across); the others fold into narrow strips. Choosing a strip opens it and
// folds the day that was open. Until a day is chosen, today is open, else the first day with check-ins.
const pickedDay = ref('');
const openDay = computed(() => {
  const days = week.value.days;
  return days.find((day) => day.key === pickedDay.value)?.key
    ?? (days.find((day) => day.today) ?? days.find((day) => day.items.length) ?? days[0])?.key ?? '';
});
// Below 56rem the days stack and all stay open (see the CSS), so nothing is inert there.
const folds = ref(true);
let foldQuery: MediaQueryList | null = null;
const syncFolds = () => { folds.value = foldQuery?.matches !== false; };
onMounted(() => { foldQuery = window.matchMedia('(min-width: 56rem)'); syncFolds(); foldQuery.addEventListener('change', syncFolds); });
onUnmounted(() => foldQuery?.removeEventListener('change', syncFolds));
/** Open a day from anywhere on its folded strip, not only its header; a day with nothing due stays shut. */
const pickDay = (day: { key: string; items: unknown[] }) => { if (day.items.length) pickedDay.value = day.key; };
const weekColumns = computed(() => week.value.days.map((day) => (day.key === openDay.value ? '5fr' : '1fr')).join(' '));
const oneLine = (text: string) => text.replace(/\s+/g, ' ').trim();
</script>

<template>
  <section class="rt-card" aria-labelledby="ci-title">
    <div class="rt-sec-head">
      <h2 id="ci-title" class="rt-sec-title"><CalendarDays aria-hidden="true" />Check-ins</h2>
      <span v-if="overdueCount" class="rt-tag" data-tone="bad">{{ overdueCount }} overdue</span>
      <span class="rt-hint rt-m0 rt-push">Problems Sentry reported, each with an owner and a due date. Done items close after Sentry stays quiet.</span>
    </div>

    <div class="ci-toolbar">
      <div class="ci-seg" role="group" aria-label="View">
        <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="view === 'week'" @click="view = 'week'"><CalendarDays aria-hidden="true" />Week</button>
        <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="view === 'list'" @click="view = 'list'"><List aria-hidden="true" />List</button>
        <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="view === 'plan'" @click="view = 'plan'"><ListChecks aria-hidden="true" />Plan</button>
        <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="view === 'roadmap'" @click="view = 'roadmap'"><KanbanSquare aria-hidden="true" />Roadmap</button>
      </div>
      <div v-if="view === 'week'" class="ci-seg" role="group" aria-label="Week">
        <button type="button" class="rt-btn rt-btn-sm" aria-label="Previous week" @click="showWeek(weekOffset - 1)"><ChevronLeft aria-hidden="true" /></button>
        <button type="button" class="rt-btn rt-btn-sm" :disabled="weekOffset === 0" @click="showWeek(0)">This week</button>
        <button type="button" class="rt-btn rt-btn-sm" aria-label="Next week" @click="showWeek(weekOffset + 1)"><ChevronRight aria-hidden="true" /></button>
        <span class="ci-range" aria-live="polite">{{ weekLabel }}</span>
      </div>
      <label v-if="view === 'week' || view === 'list'" class="ci-field">Status
        <select v-model="statusFilter">
          <option value="active">Active</option>
          <option value="all">All</option>
          <option v-for="(label, value) in STATUS_LABELS" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <label v-if="view === 'week' || view === 'list'" class="ci-check"><input v-model="mineOnly" type="checkbox" />Mine only</label>
      <button type="button" class="rt-btn rt-btn-sm rt-push" :aria-pressed="showFeed" @click="showFeed = !showFeed"><CalendarPlus aria-hidden="true" />Subscribe</button>
      <button type="button" class="rt-btn rt-btn-sm" :aria-pressed="showRules" @click="showRules = !showRules"><SlidersHorizontal aria-hidden="true" />Rules</button>
      <button type="button" class="rt-btn rt-btn-sm" :disabled="loading" @click="load"><RefreshCw :class="{ 'rt-spin': loading }" aria-hidden="true" />Refresh</button>
    </div>

    <div v-if="showFeed" class="ci-feed" aria-labelledby="ci-feed-title">
      <h3 id="ci-feed-title" class="ci-day-title">Your check-ins in a calendar app</h3>
      <p class="rt-hint rt-m0">A private address with every check-in assigned to you, across your projects, on its due date. Anyone with the address can read those titles, so keep it to yourself.</p>
      <p v-if="feedError" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ feedError }}</span></p>
      <template v-if="feedUrl">
        <p class="rt-note" data-tone="warn"><span>Copy this address now and add it to your calendar app as a subscription; it is not shown again.</span></p>
        <code class="ci-feed-url">{{ feedUrl }}</code>
      </template>
      <p v-else-if="feed" class="rt-hint rt-m0">You have a calendar address from {{ new Date(feed.created_at).toLocaleDateString() }}{{ feed.last_used_at ? `, last read ${new Date(feed.last_used_at).toLocaleString()}` : ', not read yet' }}.</p>
      <div class="rt-actions">
        <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" @click="createFeed"><CalendarPlus aria-hidden="true" />{{ feed ? 'Create a new address (the old one stops working)' : 'Create calendar address' }}</button>
        <button v-if="feed" type="button" class="rt-btn rt-btn-sm" data-variant="danger" @click="revokeFeed"><Trash2 aria-hidden="true" />Turn off</button>
      </div>

      <h3 class="ci-day-title">Daily digest and weekly budget</h3>
      <p class="rt-hint rt-m0">Once a day: what is overdue, due today, new, and held because you already got {{ weeklyBudget }} check-ins this week. Critical ones are never held.</p>
      <p v-if="!smtpConfigured" class="rt-note" data-tone="warn"><span>E-mail is not configured on this server yet (CHECKIN_SMTP_HOST), so digests are not sent; the preview still works.</span></p>
      <p v-if="digestError" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ digestError }}</span></p>
      <form class="ci-digest" @submit.prevent="saveDigest">
        <label>E-mail<input v-model="digestEmail" type="email" required autocomplete="email" /></label>
        <label>Hour (UTC)<input v-model.number="digestHour" type="number" min="0" max="23" required /></label>
        <label>Weekly budget<input v-model.number="weeklyBudget" type="number" min="1" max="100" required /></label>
        <div class="rt-actions">
          <button type="submit" class="rt-btn rt-btn-sm" data-variant="primary">{{ digest ? 'Save digest' : 'Send me a daily digest' }}</button>
          <button type="button" class="rt-btn rt-btn-sm" @click="previewDigest">Preview</button>
          <button v-if="digest" type="button" class="rt-btn rt-btn-sm" data-variant="danger" @click="removeDigest">Stop the digest</button>
        </div>
      </form>
      <p v-if="digest?.last_sent_at" class="rt-hint rt-m0">Last sent {{ new Date(digest.last_sent_at).toLocaleString() }}.</p>
      <pre v-if="digestPreview" class="ci-digest-preview"><b>{{ digestPreview.subject }}</b>
{{ digestPreview.text }}</pre>
    </div>

    <div v-if="backlog?.count || backlogNotice" class="ci-backlog" aria-labelledby="ci-backlog-title">
      <template v-if="backlog?.count">
        <h3 id="ci-backlog-title" class="ci-day-title">{{ backlog.count }} check-ins are old backlog</h3>
        <p class="rt-hint rt-m0">They are for errors Sentry already had before this project was connected{{ backlog.cutoff ? ` (${new Date(backlog.cutoff).toLocaleDateString()})` : '' }},
          and nobody has worked on them. They crowd the calendar with due dates nobody planned. The improvement plan can rank
          them instead and group them into a few tasks; new errors keep arriving here.</p>
        <p v-if="backlogError" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ backlogError }}</span></p>
        <div v-if="!backlogConfirm" class="rt-actions">
          <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" @click="backlogConfirm = true">Move them to the plan</button>
        </div>
        <div v-else class="rt-actions" role="group" aria-label="Confirm moving the backlog">
          <span class="rt-hint rt-m0">Remove {{ backlog.count }} untouched check-ins from the calendar? Their Sentry issues stay and
            appear in the improvement plan; one that regresses opens a check-in again.</span>
          <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" @click="moveBacklog">Move {{ backlog.count }}</button>
          <button type="button" class="rt-btn rt-btn-sm" @click="backlogConfirm = false">Cancel</button>
        </div>
      </template>
      <p v-if="backlogNotice" class="rt-hint rt-m0" role="status">{{ backlogNotice }}
        <button type="button" class="rt-link ci-link" @click="view = 'plan'">Open the plan</button></p>
    </div>

    <CheckInPlan v-if="view === 'plan'" :project-id="projectId" @roadmap="view = 'roadmap'" />
    <CheckInRoadmap v-else-if="view === 'roadmap'" :project-id="projectId" @plan="view = 'plan'" />
    <p v-else-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-else-if="loading && !checkIns.length" class="rt-hint">Loading check-ins…</p>
    <p v-else-if="!visible.length" class="rt-hint">No check-ins match. New ones appear after the next Sentry sync.</p>

    <template v-else-if="view === 'week'">
      <div v-if="week.overdue.length" class="ci-overdue" aria-label="Overdue">
        <h3 class="ci-day-title">Overdue · {{ week.overdue.length }}</h3>
        <div class="ci-overdue-list">
          <button v-for="item in shown('overdue', week.overdue, OVERDUE_LIMIT)" :key="item.id" type="button" class="ci-item" data-overdue="true"
            :title="oneLine(item.title)" :aria-pressed="selectedId === item.id" @click="select(item.id)">
            <span class="ci-item-meta"><span class="rt-tag" :data-tone="SEVERITY_TONES[item.severity]">{{ item.severity }}</span>
              <span class="rt-hint rt-m0">{{ dueLabel(item) }}</span></span>
            <span class="ci-item-title">{{ oneLine(item.title) }}</span>
          </button>
        </div>
        <button v-if="week.overdue.length > OVERDUE_LIMIT" type="button" class="rt-link ci-more" :aria-expanded="openDays.has('overdue')" @click="toggleDay('overdue')">
          {{ openDays.has('overdue') ? 'Show fewer' : `Show all ${week.overdue.length} overdue` }}</button>
      </div>
      <ol class="ci-week" :style="{ '--ci-cols': weekColumns }">
        <li v-for="day in week.days" :key="day.key" class="ci-day" :data-today="day.today" :data-open="day.key === openDay" :data-empty="!day.items.length"
          @click="day.key !== openDay && pickDay(day)">
          <button type="button" class="ci-day-head" :disabled="!day.items.length" :aria-expanded="day.key === openDay" :aria-controls="`ci-day-${day.key}`"
            :aria-label="`${dayLabel(day.key, { weekday: 'long', day: 'numeric', month: 'long' })}, ${day.items.length} check-ins`" @click.stop="pickDay(day)">
            <span class="ci-day-title">{{ dayLabel(day.key, { weekday: 'short', day: 'numeric' }) }}<span v-if="day.today" class="rt-hint rt-m0 ci-today"> · today</span></span>
            <span class="ci-count" :data-empty="!day.items.length">{{ day.items.length || '—' }}</span>
          </button>
          <div :id="`ci-day-${day.key}`" class="ci-day-body" :inert="folds && day.key !== openDay">
          <p v-if="!day.items.length" class="ci-empty">Nothing due</p>
          <button v-if="heldByDay.get(day.key)" type="button" class="rt-link ci-held" @click="showHeld">
            {{ heldByDay.get(day.key) }} arrived and were held for the digest</button>
          <div class="ci-day-items">
          <button v-for="item in shown(day.key, day.items)" :key="item.id" type="button" class="ci-item" :data-status="item.status"
            :title="oneLine(item.title)" :aria-pressed="selectedId === item.id" @click="select(item.id)">
            <span class="ci-item-meta"><span class="rt-tag" :data-tone="SEVERITY_TONES[item.severity]">{{ item.severity }}</span>
              <span v-if="item.status !== 'open'" class="rt-hint rt-m0">{{ STATUS_LABELS[item.status] || item.status }}</span></span>
            <span class="ci-item-title">{{ oneLine(item.title) }}</span>
          </button>
          </div>
          <button v-if="day.items.length > DAY_LIMIT" type="button" class="rt-link ci-more" :aria-expanded="openDays.has(day.key)" @click="toggleDay(day.key)">
            {{ openDays.has(day.key) ? 'Show fewer' : `+${day.items.length - DAY_LIMIT} more` }}</button>
          </div>
        </li>
      </ol>
      <p v-if="heldCount" class="rt-note" data-tone="warn"><span>{{ heldCount }} check-ins are held for your digest because the weekly
        budget was reached; they are not on the week.</span>
        <button type="button" class="rt-link ci-link" @click="showHeld">Show the held ones</button></p>
      <p v-if="week.undated.length" class="rt-hint">{{ week.undated.length }} without a due date — see the list.</p>
    </template>

    <div v-else class="ci-table-wrap">
      <table class="ci-table">
        <thead><tr><th scope="col">Check-in</th><th scope="col">Severity</th><th scope="col">Status</th><th scope="col">Owner</th><th scope="col">Due</th></tr></thead>
        <tbody>
          <tr v-if="heldOnly"><td colspan="5"><span class="rt-hint rt-m0">Showing held check-ins only.</span>
            <button type="button" class="rt-link ci-link" @click="heldOnly = false">Show all</button></td></tr>
          <tr v-for="item in list" :key="item.id" :data-overdue="isOverdue(item, now)" :aria-selected="selectedId === item.id">
            <td><button type="button" class="rt-link ci-link" :title="oneLine(item.title)" @click="select(item.id)">{{ oneLine(item.title) }}</button></td>
            <td><span class="rt-tag" :data-tone="SEVERITY_TONES[item.severity]">{{ item.severity }}</span></td>
            <td>{{ STATUS_LABELS[item.status] || item.status }}<span v-if="item.held" class="rt-hint rt-m0"> · held</span></td>
            <td>{{ item.owner_sub || 'Unassigned' }}</td>
            <td>{{ dueLabel(item) }}<span v-if="isOverdue(item, now)" class="ci-late"> · overdue</span></td>
          </tr>
        </tbody>
      </table>
    </div>

    <CheckInRules v-if="showRules" :project-id="projectId" @close="showRules = false" />

    <CheckInDetail v-if="selectedId" :key="selectedId" :project-id="projectId" :check-in-id="selectedId" :now="$props.now"
      @updated="replace" @close="selectedId = ''" />
  </section>
</template>

<style scoped>
.ci-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .75rem; margin-top: .75rem; }
.ci-seg { display: flex; flex-wrap: wrap; align-items: center; gap: .25rem; }
.ci-seg [aria-pressed="true"] { border-color: currentColor; font-weight: 600; }
.ci-range { font-size: .8rem; font-weight: 600; margin-left: .25rem; }
.ci-field, .ci-check { display: flex; align-items: center; gap: .35rem; font-size: .8rem; }
.ci-field select { padding: .3rem .45rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; }
.ci-week { display: grid; grid-template-columns: var(--ci-cols, repeat(7, minmax(0, 1fr))); gap: .5rem; margin: .75rem 0 0; padding: 0; list-style: none;
  transition: grid-template-columns 380ms cubic-bezier(.2, .8, .2, 1); }
.ci-day { position: relative; min-width: 0; min-height: 18rem; padding: .5rem; border: 1px solid var(--shell-line); border-radius: .6rem; display: flex; flex-direction: column; gap: .35rem; overflow: hidden;
  transition: border-color 260ms ease, background-color 260ms ease; }
.ci-day[data-today="true"] { border-color: currentColor; }
.ci-day[data-open="false"] { cursor: pointer; background: rgb(255 255 255 / .02); }
.ci-day[data-open="false"]:not([data-empty="true"]):hover { border-color: var(--shell-line-strong); background: rgb(255 255 255 / .05); }
/* A day with no check-ins cannot be opened. */
.ci-day[data-empty="true"] { cursor: default; opacity: .55; }
.ci-day[data-empty="true"] .ci-day-head { cursor: default; }
.ci-backlog { margin-top: .75rem; padding: .6rem; border: 1px dashed var(--shell-line); border-radius: .6rem; display: grid; gap: .45rem; }
.ci-held { font-size: .74rem; text-align: left; }
.ci-day-head { display: flex; flex-direction: column; align-items: flex-start; gap: .35rem; width: 100%; padding: 0; background: none; border: 0; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.ci-day[data-open="true"] .ci-day-head { cursor: default; flex-direction: row; align-items: center; justify-content: space-between; }
.ci-day-head:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; border-radius: .3rem; }
.ci-day-title { margin: 0; font-size: .75rem; font-weight: 600; white-space: nowrap; }
.ci-today { display: none; }
.ci-day[data-open="true"] .ci-today { display: inline; }
.ci-count { min-width: 1.5rem; padding: .05rem .4rem; border: 1px solid var(--shell-line-strong); border-radius: 999px; font-size: .72rem; font-variant-numeric: tabular-nums; text-align: center; }
.ci-count[data-empty="true"] { opacity: .45; }
/* The body keeps the open day's width while it folds, so its cards fade instead of re-wrapping. */
.ci-day-body { display: flex; flex-direction: column; gap: .35rem; min-width: 0; opacity: 1; transition: opacity 260ms ease 120ms; }
.ci-day[data-open="false"] .ci-day-body { opacity: 0; visibility: hidden; position: absolute; width: 1px; height: 1px; overflow: hidden; transition: opacity 120ms ease, visibility 0s 120ms; }
.ci-overdue { margin-top: .75rem; padding: .5rem; border: 1px solid var(--shell-line); border-left-width: 3px; border-radius: .6rem; display: grid; gap: .35rem; }
.ci-day-items { display: grid; grid-template-columns: minmax(0, 1fr); gap: .35rem; align-content: start; max-height: 26rem; overflow-y: auto; }
.ci-empty { margin: 0; font-size: .78rem; opacity: .5; }
.ci-more { align-self: start; padding: 0; background: none; border: 0; font: inherit; font-size: .75rem; cursor: pointer; }
.ci-overdue-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(14rem, 1fr)); gap: .35rem; }
.ci-day-items .ci-item { grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: .2rem .6rem; min-height: 3.5rem; padding: .7rem .6rem;
  border-color: color-mix(in srgb, currentColor 38%, transparent); transition: border-color 160ms ease, background-color 160ms ease; }
.ci-day-items .ci-item:hover { border-color: color-mix(in srgb, currentColor 65%, transparent); background: rgb(255 255 255 / .04); }
.ci-item-meta { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; }
.ci-clamp, .ci-item-title, .ci-link { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.ci-item { display: grid; gap: .2rem; justify-items: start; width: 100%; padding: .4rem; border: 1px solid var(--shell-line); border-radius: .45rem; background: transparent; color: inherit; font: inherit; font-size: .78rem; text-align: left; cursor: pointer; }
.ci-item[aria-pressed="true"] { border-color: currentColor; }
.ci-item[data-status="awaiting_verification"], .ci-item[data-status="snoozed"] { opacity: .75; }
.ci-item-title { overflow-wrap: anywhere; line-height: 1.35; }
.ci-table-wrap { margin-top: .75rem; overflow-x: auto; }
.ci-table { width: 100%; border-collapse: collapse; font-size: .82rem; }
.ci-table th { text-align: left; font-weight: 600; padding: .4rem .5rem; border-bottom: 1px solid var(--shell-line); }
.ci-table td { vertical-align: top; padding: .5rem; border-bottom: 1px solid var(--shell-line); }
.ci-table tr[aria-selected="true"] td { font-weight: 600; }
.ci-link { background: none; border: 0; padding: 0; font: inherit; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
.ci-late { font-weight: 600; }
.ci-feed { margin-top: .75rem; padding: .6rem; border: 1px dashed var(--shell-line); border-radius: .6rem; display: grid; gap: .45rem; }
.ci-feed-url { overflow-wrap: anywhere; font-size: .78rem; }
.ci-digest { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .5rem; }
.ci-digest label { display: grid; gap: .2rem; flex: 1 1 9rem; min-width: 0; font-size: .78rem; font-weight: 600; }
.ci-digest input { min-width: 0; padding: .35rem .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.ci-digest-preview { margin: 0; padding: .5rem; overflow-x: auto; border: 1px solid var(--shell-line); border-radius: .4rem; font-size: .75rem; white-space: pre-wrap; }
.ci-feed svg { width: 1rem; height: 1rem; }
.ci-toolbar svg, .ci-item svg { width: 1rem; height: 1rem; }
/* Narrow screens stack the days, all open, as before. */
@media (max-width: 56rem) {
  .ci-week { grid-template-columns: minmax(0, 1fr); }
  .ci-day, .ci-day[data-open="false"] { min-height: 0; background: none; cursor: default; }
  .ci-day-head, .ci-day[data-open="true"] .ci-day-head { flex-direction: row; align-items: center; justify-content: space-between; cursor: default; pointer-events: none; }
  .ci-today { display: inline; }
  .ci-day[data-open="false"] .ci-day-body { opacity: 1; visibility: visible; position: static; width: auto; height: auto; overflow: visible; }
}
@media (prefers-reduced-motion: reduce) {
  .ci-week, .ci-day, .ci-day-body { transition: none; }
}
</style>
