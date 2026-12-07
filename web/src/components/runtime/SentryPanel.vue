<script setup lang="ts">
// Sentry as a runtime evidence source for one project: connection, sync status and imported issues.
// Contract: .archcore/runtime-telemetry/sentry-runtime-evidence.spec.md
import { AlertTriangle, Bug, Check, ChevronDown, ExternalLink, ListFilter, RefreshCw, Trash2, X } from 'lucide-vue-next';
import { computed, onUnmounted, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { CATEGORIES, categoryLabel, categoryOf, formatDuration, type CategoryId } from './sentryCategories';

const props = defineProps<{ projectId: string }>();

type Connection = { base_url: string; organization: string; sentry_project: string; credential_id: string;
  traces_sample_rate?: number | null; updated_at?: string };
type Frame = { path: string; function?: string | null; line?: number | null; symbol_id?: string | null; unresolved?: boolean };
type Issue = {
  issue_id: string; exception_type: string; normalized_message: string; frames: Frame[]; symbol_id: string | null;
  count: number; last_seen: string | null; permalink: string | null; release: string | null; release_unmatched: boolean;
  environment: string | null; issue_type?: string | null; duration_ms?: number | null;
  request_name?: string | null; handler_symbol_id?: string | null;
};
type Source = { symbol_id: string; file: string; line: number; source: string };
type Run = { id: string; status: string; detail?: string | null; error?: string | null; error_code?: string | null;
  created_at: string; finished_at?: string | null; trigger: string };

const connection = ref<Connection | null>(null);
const tokenSaved = ref(false);
const tokenDetail = ref('');
const issues = ref<Issue[]>([]);
const lastRun = ref<Run | null>(null);
const loading = ref(false);
const saving = ref(false);
const editing = ref(false);
const error = ref('');
const form = ref({ base_url: 'https://sentry.io', organization: '', sentry_project: '', token: '', sample_rate: '' });
let pollTimer: number | undefined;

const base = computed(() => `/api/runtime/projects/${encodeURIComponent(props.projectId)}`);
const syncing = computed(() => lastRun.value?.status === 'running' || lastRun.value?.status === 'queued');
const detailOf = async (response: Response, fallback: string) => {
  const data = await response.json().catch(() => ({})) as any;
  const detail = data?.detail;
  return typeof detail === 'string' ? detail : detail?.message || fallback;
};

// The check-in rules of the project and which rule opened a check-in for each issue; every rule, including one
// added later, is a filter option. A project whose rules cannot be read just has no rule filter.
type RuleRef = { id: string; name: string };
const ruleList = ref<RuleRef[]>([]);
const ruleOfIssue = ref<Record<string, string>>({});
const loadRuleLinks = async () => {
  const [rules, checkIns] = await Promise.all([
    makeRequest(`${base.value}/checkins/rules`).catch(() => null),
    makeRequest(`${base.value}/checkins?limit=1000`).catch(() => null),
  ]);
  const parsed = async (response: Response | null) => (response?.ok ? await response.json().catch(() => ({})) : {}) as any;
  ruleList.value = ((await parsed(rules)).rules ?? []).map((rule: { yaml: string; id: string }) => ({
    id: rule.id, name: /^name:\s*(.+)$/m.exec(rule.yaml)?.[1]?.trim() || rule.id }));
  const links: Record<string, string> = {};
  for (const item of (await parsed(checkIns)).check_ins ?? []) {
    if (item.source === 'sentry' && item.rule_id && item.evidence?.issue_id) links[String(item.evidence.issue_id)] = item.rule_id;
  }
  ruleOfIssue.value = links;
};

const loadRuns = async () => {
  const response = await makeRequest(`${base.value}/runs?type=sentry_sync&limit=1`);
  if (!response.ok) return;
  const { runs = [] } = await response.json().catch(() => ({})) as { runs?: Run[] };
  lastRun.value = runs[0] ?? null;
};
const loadIssues = async () => {
  const [response] = await Promise.all([makeRequest(`${base.value}/sentry/issues?limit=1000`), loadRuleLinks()]);
  if (!response.ok) { error.value = await detailOf(response, 'Sentry issues are unavailable.'); return; }
  issues.value = ((await response.json().catch(() => ({}))) as { issues?: Issue[] }).issues ?? [];
};
const load = async () => {
  loading.value = true; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/sentry`);
    if (!response.ok) { error.value = await detailOf(response, 'Sentry settings are unavailable.'); return; }
    const data = await response.json() as { connection: Connection | null; credential?: { saved?: boolean; detail?: string } };
    connection.value = data.connection;
    tokenSaved.value = Boolean(data.credential?.saved);
    tokenDetail.value = data.credential?.detail || '';
    editing.value = !data.connection;
    if (data.connection) {
      form.value = { base_url: data.connection.base_url, organization: data.connection.organization,
        sentry_project: data.connection.sentry_project, token: '',
        sample_rate: data.connection.traces_sample_rate == null ? '' : String(data.connection.traces_sample_rate) };
      await Promise.all([loadIssues(), loadRuns()]);
      if (syncing.value) poll();
    } else {
      form.value = { base_url: 'https://sentry.io', organization: '', sentry_project: '', token: '', sample_rate: '' };
      issues.value = []; lastRun.value = null;
    }
  } catch { error.value = 'Sentry settings are unavailable.'; }
  finally { loading.value = false; }
};

const save = async () => {
  saving.value = true; error.value = '';
  try {
    const { sample_rate: sampleRate, ...fields } = form.value;
    const response = await makeRequest(`${base.value}/sentry`, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      // A number input's v-model yields a number once filled, and '' when cleared.
      body: JSON.stringify({ ...fields, traces_sample_rate: String(sampleRate ?? '').trim() ? Number(sampleRate) : null }) });
    if (!response.ok) { error.value = await detailOf(response, 'Sentry settings could not be saved.'); return; }
    form.value.token = '';
    await load();
  } finally { saving.value = false; }
};
const remove = async () => {
  saving.value = true; error.value = '';
  try {
    const response = await makeRequest(`${base.value}/sentry`, { method: 'DELETE' });
    if (!response.ok) { error.value = await detailOf(response, 'The Sentry connection could not be removed.'); return; }
    await load();
  } finally { saving.value = false; }
};
const poll = () => {
  window.clearTimeout(pollTimer);
  pollTimer = window.setTimeout(async () => {
    await loadRuns();
    if (syncing.value) poll(); else await loadIssues();
  }, 3000);
};
const syncNow = async () => {
  error.value = '';
  const response = await makeRequest(`${base.value}/sentry/sync`, { method: 'POST' });
  if (!response.ok && response.status !== 409) { error.value = await detailOf(response, 'The Sentry sync could not start.'); return; }
  await loadRuns();
  poll();
};

// ---- filters and sorting (applied in the browser to the imported issues) ----
const NO_RULE = '__none__';
type SortKey = 'recent' | 'events' | 'slowest';
const sortKey = ref<SortKey>('recent');
const filterOpen = ref(false);
const pickedCategories = ref<Set<CategoryId>>(new Set());
const pickedRules = ref<Set<string>>(new Set());
const PAGE = 50;
// The section starts folded; its header still says whether Sentry is connected and when it last synced.
const open = ref(false);
const shownCount = ref(PAGE);

const categoryCounts = computed(() => {
  const counts = new Map<CategoryId, number>();
  for (const issue of issues.value) counts.set(categoryOf(issue), (counts.get(categoryOf(issue)) ?? 0) + 1);
  return counts;
});
/** Slow queries and N+1 queries are performance issues: they have their own category filters, and the rule filters,
 * which cover errors, never include them. */
const isPerformance = (issue: Issue) => ['slow-query', 'n-plus-one'].includes(categoryOf(issue));
const ruleOf = (issue: Issue) => (isPerformance(issue) ? null : ruleOfIssue.value[issue.issue_id] ?? NO_RULE);
const ruleCounts = computed(() => {
  const counts = new Map<string, number>();
  for (const issue of issues.value) {
    const key = ruleOf(issue);
    if (key) counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return counts;
});
/** Every rule of the project, then "No rule" when some issues have none: a new rule appears here by itself. */
const ruleOptions = computed<RuleRef[]>(() => [...ruleList.value, ...(ruleCounts.value.has(NO_RULE) ? [{ id: NO_RULE, name: 'No rule' }] : [])]);
const hasDurations = computed(() => issues.value.some((issue) => issue.duration_ms != null));
const activeFilters = computed(() => pickedCategories.value.size + pickedRules.value.size);

const visibleIssues = computed(() => {
  // Every chosen filter adds its issues: an issue shows when it matches any of them. No filter shows all.
  const picked = pickedCategories.value.size + pickedRules.value.size;
  const list = issues.value.filter((issue) => {
    if (!picked) return true;
    const rule = ruleOf(issue);
    return pickedCategories.value.has(categoryOf(issue)) || (rule !== null && pickedRules.value.has(rule));
  });
  const time = (issue: Issue) => (issue.last_seen ? Date.parse(issue.last_seen) : 0);
  // The slowest first; issues with no recorded duration follow, newest first.
  if (sortKey.value === 'slowest') return list.sort((a, b) => (b.duration_ms ?? -1) - (a.duration_ms ?? -1) || time(b) - time(a));
  if (sortKey.value === 'events') return list.sort((a, b) => b.count - a.count || time(b) - time(a));
  return list.sort((a, b) => time(b) - time(a));
});
const pageIssues = computed(() => visibleIssues.value.slice(0, shownCount.value));
const flip = (set: Set<any>, value: any) => { const next = new Set(set); if (next.has(value)) next.delete(value); else next.add(value); return next; };
const toggleCategory = (id: CategoryId) => { pickedCategories.value = flip(pickedCategories.value, id); shownCount.value = PAGE; };
const toggleRule = (id: string) => { pickedRules.value = flip(pickedRules.value, id); shownCount.value = PAGE; };
const clearFilters = () => { pickedCategories.value = new Set(); pickedRules.value = new Set(); shownCount.value = PAGE; };
watch(sortKey, () => { shownCount.value = PAGE; });

// Long messages (SQL, stack text) show as a short summary; "Show more" opens one row at a time.
const SUMMARY_CHARS = 140;
const expanded = ref<Set<string>>(new Set());
const flat = (text: string) => text.replace(/\s+/g, ' ').trim();
const isLong = (issue: Issue) => flat(issue.normalized_message).length > SUMMARY_CHARS || issue.normalized_message.includes('\n');
const toggle = (id: string) => {
  const next = new Set(expanded.value);
  if (next.has(id)) next.delete(id); else next.add(id);
  expanded.value = next;
};

// A slow query has no stack frames; its code is the handler of the request it ran in.
const handlerOf = (issue: Issue) => (issue.symbol_id ? null : issue.handler_symbol_id ?? null);
const sources = ref<Record<string, { loading?: boolean; error?: string; data?: Source }>>({});
const showCode = async (issue: Issue) => {
  const id = issue.issue_id;
  if (sources.value[id]?.data) { const { [id]: _drop, ...rest } = sources.value; sources.value = rest; return; }
  sources.value = { ...sources.value, [id]: { loading: true } };
  const response = await makeRequest(`${base.value}/sentry/issues/${encodeURIComponent(id)}/source`).catch(() => null);
  sources.value = { ...sources.value, [id]: response?.ok
    ? { data: await response.json() as Source }
    : { error: response ? await detailOf(response, 'The source is unavailable.') : 'The source is unavailable.' } };
};
const thrownAt = (issue: Issue) => issue.symbol_id
  || (issue.frames[0] ? `${issue.frames[0].path}:${issue.frames[0].line ?? '?'} (unresolved)` : 'no in-app frame');
const when = (value?: string | null) => value ? new Date(value).toLocaleString() : '—';
const runLabel = computed(() => {
  const run = lastRun.value;
  if (!run) return 'Not synced yet';
  if (run.status === 'running' || run.status === 'queued') return 'Syncing…';
  if (run.status === 'succeeded') return `${run.error_code === 'sentry_rate_limited' ? 'Paused at the rate limit' : 'Synced'} ${when(run.finished_at)}${run.detail ? ` · ${run.detail}` : ''}`;
  return `Last sync failed ${when(run.finished_at)}`;
});

watch(() => props.projectId, () => { window.clearTimeout(pollTimer); void load(); }, { immediate: true });
onUnmounted(() => window.clearTimeout(pollTimer));
</script>

<template>
  <section class="rt-card" aria-labelledby="rt-sentry-title">
    <div class="rt-sec-head">
      <h2 id="rt-sentry-title" class="rt-sec-title">
        <button type="button" class="sn-toggle" :aria-expanded="open" aria-controls="sn-body" @click="open = !open">
          <ChevronDown class="sn-chevron" :data-open="open" aria-hidden="true" /><Bug aria-hidden="true" />Sentry
        </button>
      </h2>
      <span v-if="connection" class="rt-tag" :data-tone="tokenSaved ? 'ok' : 'warn'">
        <Check v-if="tokenSaved" aria-hidden="true" /><AlertTriangle v-else aria-hidden="true" />
        {{ connection.organization }}/{{ connection.sentry_project }}
      </span>
      <span v-if="!open" class="rt-hint rt-m0 sn-peek">{{ connection ? `${issues.length.toLocaleString()} issues · ${runLabel}` : 'Not connected' }}</span>
    </div>
    <div id="sn-body" class="sn-collapse" :data-open="open"><div class="sn-collapse-inner" :inert="!open">
    <p class="rt-hint sn-sub">Errors this project reports to Sentry, linked to code. Syncs every 10 minutes.</p>

    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="connection && !tokenSaved" class="rt-note" data-tone="warn"><AlertTriangle aria-hidden="true" />
      <span>{{ tokenDetail || 'No Sentry token is saved on this computer. Enter one below and save.' }}</span></p>

    <form v-if="editing || !connection" class="sn-form" @submit.prevent="save">
      <label>Sentry URL<input v-model.trim="form.base_url" type="url" required placeholder="https://sentry.io" autocomplete="off" /></label>
      <label>Organization slug<input v-model.trim="form.organization" required pattern="[a-z0-9][a-z0-9_-]*" autocomplete="off" /></label>
      <label>Project slug<input v-model.trim="form.sentry_project" required pattern="[a-z0-9][a-z0-9_-]*" autocomplete="off" /></label>
      <label>Auth token
        <input v-model="form.token" type="password" autocomplete="new-password"
          :placeholder="connection ? 'Leave empty to keep the saved token' : 'Organization or internal-integration token'" :required="!connection" />
      </label>
      <label>Traces sample rate (optional)
        <input v-model.trim="form.sample_rate" type="number" min="0.0001" max="1" step="any" placeholder="e.g. 0.2, as in the SDK's traces_sample_rate" />
      </label>
      <p class="rt-hint sn-wide">The token is kept in this computer's credential store. It needs the <code>event:read</code>, <code>project:read</code> and <code>org:read</code> scopes. Only summaries are imported: exception type, a message with values removed, in-app frames and counts, plus request traces with their routes, methods and table names but no SQL or request data. Set the sample rate your SDK uses so Runtime can estimate real request volume.</p>
      <div class="rt-actions sn-wide">
        <button type="submit" class="rt-btn" data-variant="primary" :disabled="saving">Save connection</button>
        <button v-if="connection" type="button" class="rt-btn" :disabled="saving" @click="editing = false">Cancel</button>
      </div>
    </form>

    <template v-else>
      <div class="sn-bar">
        <span class="sn-status" aria-live="polite">{{ runLabel }}</span>
        <div class="rt-actions sn-actions">
          <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="syncing || !tokenSaved" @click="syncNow"><RefreshCw :class="{ 'rt-spin': syncing }" aria-hidden="true" />{{ syncing ? 'Syncing…' : 'Sync now' }}</button>
          <button type="button" class="rt-btn rt-btn-sm" @click="editing = true">Change connection</button>
          <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :disabled="saving" @click="remove"><Trash2 aria-hidden="true" />Disconnect</button>
        </div>
      </div>
      <p v-if="lastRun?.status === 'failed' && lastRun.error" class="rt-note" data-tone="bad"><AlertTriangle aria-hidden="true" /><span>{{ lastRun.error }}</span></p>

      <p v-if="loading" class="rt-hint">Loading Sentry issues…</p>
      <p v-else-if="!issues.length" class="rt-hint">No unresolved Sentry issues imported yet.</p>
      <template v-else>
      <div class="sn-tools">
        <button type="button" class="rt-btn rt-btn-sm" :aria-expanded="filterOpen" aria-controls="sn-filters" @click="filterOpen = !filterOpen">
          <ListFilter aria-hidden="true" />Filter<span v-if="activeFilters" class="sn-badge">{{ activeFilters }}</span>
        </button>
        <label class="sn-sort">Sort by
          <select v-model="sortKey">
            <option value="recent">Last seen (newest)</option>
            <option value="events">Most events</option>
            <option value="slowest">Slowest first (duration)</option>
          </select>
        </label>
        <span class="rt-hint rt-m0 rt-push" aria-live="polite">{{ visibleIssues.length }} of {{ issues.length }} issues</span>
      </div>
      <div v-if="filterOpen" id="sn-filters" class="sn-filters">
        <fieldset>
          <legend>Category</legend>
          <button v-for="category in CATEGORIES.filter((c) => categoryCounts.has(c.id))" :key="category.id" type="button" class="sn-chip"
            :aria-pressed="pickedCategories.has(category.id)" @click="toggleCategory(category.id)">{{ category.label }} <span>{{ categoryCounts.get(category.id) }}</span></button>
        </fieldset>
        <fieldset v-if="ruleOptions.length">
          <legend>Check-in rule (errors)</legend>
          <button v-for="rule in ruleOptions" :key="rule.id" type="button" class="sn-chip"
            :aria-pressed="pickedRules.has(rule.id)" @click="toggleRule(rule.id)">{{ rule.name }} <span>{{ ruleCounts.get(rule.id) ?? 0 }}</span></button>
        </fieldset>
        <button v-if="activeFilters" type="button" class="rt-link sn-clear" @click="clearFilters"><X aria-hidden="true" />Clear filters</button>
      </div>
      <p v-if="!visibleIssues.length" class="rt-hint">No issues match these filters.</p>
      <div v-else class="sn-table-wrap">
        <table class="sn-table">
          <thead><tr><th scope="col" class="sn-error">Error</th><th scope="col" class="sn-mid sn-col-sym">Thrown at</th><th v-if="hasDurations" scope="col" class="sn-mid sn-num sn-col-dur">Duration</th><th scope="col" class="sn-mid sn-num sn-col-ev">Events</th><th scope="col" class="sn-mid sn-col-seen">Last seen</th><th scope="col" class="sn-mid sn-col-link"><span class="sr-only">Sentry link</span></th></tr></thead>
          <tbody>
            <template v-for="issue in pageIssues" :key="issue.issue_id">
            <tr :data-code-open="!!sources[issue.issue_id]?.data">
              <td class="sn-error">
                <span class="rt-tag sn-cat">{{ categoryLabel(categoryOf(issue)) }}</span>
                <b class="rt-mono">{{ issue.exception_type }}</b>
                <p class="sn-msg" :data-open="expanded.has(issue.issue_id)">{{ expanded.has(issue.issue_id) ? issue.normalized_message : flat(issue.normalized_message) }}</p>
                <div class="sn-row-actions">
                  <button v-if="isLong(issue)" type="button" class="rt-link sn-more" :aria-expanded="expanded.has(issue.issue_id)" @click="toggle(issue.issue_id)">{{ expanded.has(issue.issue_id) ? 'Show less' : 'Show more' }}</button>
                  <button v-if="issue.symbol_id || issue.handler_symbol_id" type="button" class="rt-link sn-more" :aria-expanded="!!sources[issue.issue_id]?.data" :disabled="sources[issue.issue_id]?.loading" @click="showCode(issue)">{{ sources[issue.issue_id]?.loading ? 'Loading code…' : sources[issue.issue_id]?.data ? 'Hide code' : 'Show code' }}</button>
                </div>
              </td>
              <td class="rt-mono sn-sym sn-mid" :data-unresolved="!issue.symbol_id && !handlerOf(issue)">
                <template v-if="handlerOf(issue)"><span class="sn-handler">Runs in {{ handlerOf(issue) }}</span></template>
                <template v-else>{{ thrownAt(issue) }}</template>
              </td>
              <td v-if="hasDurations" class="sn-mid sn-num">{{ issue.duration_ms != null ? formatDuration(issue.duration_ms) : '—' }}</td>
              <td class="sn-mid sn-num">{{ issue.count.toLocaleString() }}</td>
              <td class="sn-mid sn-when">{{ when(issue.last_seen) }}</td>
              <td class="sn-mid"><a v-if="issue.permalink" class="rt-link" :href="issue.permalink" target="_blank" rel="noopener noreferrer" :aria-label="`Open ${issue.exception_type} in Sentry`"><ExternalLink aria-hidden="true" /></a></td>
            </tr>
            <tr v-if="sources[issue.issue_id]?.data || sources[issue.issue_id]?.error" class="sn-code-row">
              <td :colspan="hasDurations ? 6 : 5">
                <p v-if="sources[issue.issue_id]?.error" class="rt-hint" role="alert">{{ sources[issue.issue_id]?.error }}</p>
                <div v-if="sources[issue.issue_id]?.data" class="sn-code">
                  <p class="rt-mono sn-code-file">{{ sources[issue.issue_id]!.data!.file }}:{{ sources[issue.issue_id]!.data!.line }}<template v-if="handlerOf(issue)"> · request handler</template></p>
                  <pre class="rt-mono">{{ sources[issue.issue_id]!.data!.source }}</pre>
                </div>
              </td>
            </tr>
            </template>
          </tbody>
        </table>
      </div>
      <button v-if="visibleIssues.length > shownCount" type="button" class="rt-btn rt-btn-sm sn-page" @click="shownCount += PAGE">Show {{ Math.min(PAGE, visibleIssues.length - shownCount) }} more ({{ visibleIssues.length - shownCount }} left)</button>
      </template>
    </template>
    </div></div>
  </section>
</template>

<style scoped>
.sn-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(14rem, 100%), 1fr)); gap: .75rem; margin-top: .75rem; }
.sn-form label { display: grid; gap: .3rem; font-size: .8rem; font-weight: 600; }
.sn-form input { min-width: 0; padding: .45rem .6rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.sn-wide { grid-column: 1 / -1; }
.sn-table-wrap { margin-top: .75rem; overflow-x: auto; }
.sn-table { width: 100%; min-width: 58rem; table-layout: fixed; border-collapse: collapse; font-size: .82rem; }
.sn-table th { text-align: left; font-weight: 600; padding: .4rem .5rem; border-bottom: 1px solid var(--shell-line); }
.sn-table td { vertical-align: top; padding: .5rem; border-bottom: 1px solid var(--shell-line); }
.sn-tools { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .75rem; margin-top: .75rem; }
.sn-sort { display: flex; align-items: center; gap: .4rem; font-size: .8rem; }
.sn-sort select { padding: .3rem .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; }
.sn-badge { margin-left: .35rem; min-width: 1.1rem; padding: 0 .3rem; border-radius: 999px; background: var(--shell-grad); color: #0b0f1e; font-size: .7rem; font-weight: 700; text-align: center; }
.sn-filters { display: grid; gap: .6rem; margin-top: .5rem; padding: .6rem .75rem; border: 1px solid var(--shell-line); border-radius: .75rem; animation: chat-rise 200ms var(--app-motion-ease) both; }
.sn-filters fieldset { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; margin: 0; padding: 0; border: 0; }
.sn-filters legend { float: left; margin-right: .4rem; padding: 0; font-size: .75rem; font-weight: 600; opacity: .75; }
.sn-chip { display: inline-flex; align-items: center; gap: .35rem; padding: .2rem .6rem; border: 1px solid var(--shell-line-strong); border-radius: 999px; background: none; color: inherit; font: inherit; font-size: .78rem; cursor: pointer; }
.sn-chip span { opacity: .65; font-variant-numeric: tabular-nums; }
.sn-chip[aria-pressed="true"] { border-color: transparent; background: var(--shell-grad); color: #0b0f1e; font-weight: 600; }
.sn-chip[aria-pressed="true"] span { opacity: .8; }
.sn-clear { justify-self: start; display: inline-flex; align-items: center; gap: .25rem; padding: 0; background: none; border: 0; font: inherit; font-size: .78rem; cursor: pointer; }
.sn-cat { display: block; width: fit-content; margin: 0 0 .35rem; }
.sn-page { margin-top: .6rem; }
.sn-toggle { display: inline-flex; align-items: center; gap: .5rem; padding: 0; background: none; border: 0; color: inherit; font: inherit; cursor: pointer; }
.sn-toggle:focus-visible { outline: 2px solid currentColor; outline-offset: 3px; border-radius: .3rem; }
.sn-chevron { width: 1rem; height: 1rem; transform: rotate(-90deg); transition: transform 260ms cubic-bezier(.2, .8, .2, 1); }
.sn-chevron[data-open="true"] { transform: rotate(0); }
.sn-peek { margin-left: auto; }
/* Folded by default: the body's row grows from 0 to its content height. */
.sn-collapse { display: grid; grid-template-rows: 0fr; opacity: 0; transition: grid-template-rows 320ms cubic-bezier(.2, .8, .2, 1), opacity 200ms ease; }
.sn-collapse[data-open="true"] { grid-template-rows: 1fr; opacity: 1; }
.sn-collapse-inner { min-height: 0; overflow: hidden; }
@media (prefers-reduced-motion: reduce) { .sn-collapse, .sn-chevron { transition: none; } }
.sn-sub { margin: .15rem 0 0; }
.sn-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .5rem 1rem; margin-top: .75rem; padding: .5rem .75rem; border: 1px solid var(--shell-line); border-radius: .75rem; }
.sn-status { font-size: .8rem; opacity: .85; }
.sn-actions { margin: 0; }
.sn-table .sn-error { text-align: left; }
.sn-table .sn-col-sym { width: 17rem; }
.sn-table .sn-col-dur { width: 5.5rem; }
.sn-table .sn-col-ev { width: 5rem; }
.sn-table .sn-col-seen { width: 11.5rem; }
.sn-table .sn-col-link { width: 3rem; }
.sn-table .sn-mid { text-align: center; }
.sn-table td { vertical-align: top; }
.sn-msg { margin: .2rem 0; overflow-wrap: anywhere; line-height: 1.4; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.sn-msg[data-open="true"] { display: block; white-space: pre-wrap; max-height: 24rem; overflow: auto; }
.sn-row-actions { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
.sn-more { padding: 0; background: none; border: 0; font: inherit; font-size: .78rem; cursor: pointer; }
.sn-when { white-space: nowrap; }
.sn-sym { overflow-wrap: anywhere; font-size: .76rem; text-align: left; }
.sn-sym[data-unresolved="true"] { opacity: .7; }
.sn-handler { opacity: .85; }
.sn-table tr[data-code-open="true"] td { border-bottom: 0; }
.sn-table .sn-code-row td { padding-top: 0; }
.sn-code { min-width: 0; }
.sn-code-file { font-size: .74rem; opacity: .8; margin: 0 0 .25rem; }
.sn-code pre { margin: 0; padding: .6rem .75rem; max-height: 30rem; overflow: auto; font-size: .74rem; line-height: 1.5;
  border: 1px solid color-mix(in srgb, currentColor 22%, transparent); border-radius: .5rem; }
.sn-num { font-variant-numeric: tabular-nums; }
.sn-table svg { width: 1rem; height: 1rem; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
