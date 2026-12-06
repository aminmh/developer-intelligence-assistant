<script setup lang="ts">
// A project's check-in rules: ordered YAML, tried against recent data, saved as a whole (plan T27).
// Contract: .archcore/check-in-calendar/check-in-rules.spec.md — the first enabled rule that matches wins.
import { AlertTriangle, ArrowDown, ArrowUp, FlaskConical, ListOrdered, Plus, Save, Sparkles, Trash2, X } from 'lucide-vue-next';
import { computed, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';

const props = defineProps<{ projectId: string }>();
const emit = defineEmits<{ (event: 'close'): void }>();

type Rule = { id: string; name: string; enabled: boolean; when: { event: string }; yaml: string; version: number; is_default: boolean };
type DryRun = { checked: number; matches: Array<Record<string, any>>; current_revision?: string | null; baseline_revision?: string | null };

const TEMPLATES: Record<string, string> = {
  new_issue: 'id: new-rule\nname: New rule\nenabled: true\nwhen:\n  event: new_issue\n  environments: [production]\nthen:\n  severity: from_count\n  assign: [codeowners, project_owner, sync_owner]\nverify:\n  quiet_hours: 72\n',
  issue_regression: 'id: regression-rule\nname: Regression rule\nenabled: true\nwhen:\n  event: issue_regression\nthen:\n  severity: high\n  assign: [codeowners, project_owner, sync_owner]\nverify:\n  quiet_hours: 72\n',
  route_p95_regression: 'id: slow-routes\nname: Slow routes\nenabled: true\nwhen:\n  event: route_p95_regression\n  min_increase_pct: 15\nthen:\n  severity: medium\n  due_days: 7\n  assign: [project_owner]\nverify:\n  quiet_hours: 72\n',
  ci_failed: 'id: failed-ci\nname: Failed CI run\nenabled: true\nwhen:\n  event: ci_failed\n  branches: [main]\nthen:\n  severity: high\n  due_days: 1\n  assign: [project_owner]\n',
  stale_pull_request: 'id: stale-prs\nname: Stale pull request\nenabled: true\nwhen:\n  event: stale_pull_request\n  min_age_days: 7\nthen:\n  severity: low\n  due_days: 3\n  assign: [project_owner]\n',
  dependabot_alert: 'id: dependabot\nname: Dependabot alert\nenabled: true\nwhen:\n  event: dependabot_alert\nthen:\n  severity: from_count\n  assign: [project_owner]\n',
  custom_event: 'id: custom-events\nname: Custom event\nenabled: true\nwhen:\n  event: custom_event\nthen:\n  severity: from_count\n  assign: [project_owner]\n',
};
/** Events that arrive from GitHub or a sender with an event token; they cannot be tried on past data. */
const SOURCE_EVENTS = new Set(['ci_failed', 'stale_pull_request', 'dependabot_alert', 'custom_event']);
const EVENT_LABELS: Record<string, string> = {
  new_issue: 'New Sentry issue', issue_regression: 'Sentry regression', route_p95_regression: 'Route p95 regression',
  ci_failed: 'Failed CI run', stale_pull_request: 'Stale pull request', dependabot_alert: 'Dependabot alert', custom_event: 'Custom event',
};

const rules = ref<Rule[]>([]);
/**
 * One entry per rule. ``key`` is stable while the rule moves (so the list can animate); ``savedText`` is the YAML the
 * server holds, null for a rule not saved yet. The order the server holds is ``savedOrder``: rules are saved as YAML
 * and re-ordered by two separate actions, so editing a rule never re-orders the list on the server, and the other way.
 */
type Item = { key: number; text: string; savedText: string | null };
const items = ref<Item[]>([]);
const removed = ref<Item[]>([]); // saved rules taken off the list but still on the server
const savedOrder = ref<number[]>([]);
let nextKey = 1;
const drafts = computed(() => items.value.map((item) => item.text));
const selected = ref(0);
const loading = ref(false);
const saving = ref(false);
const savingOrder = ref(false);
const trying = ref(false);
const error = ref('');
const notice = ref('');
const dryRun = ref<DryRun | null>(null);

const base = computed(() => `/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins`);
const usingTemplates = computed(() => rules.value.length > 0 && rules.value.every((rule) => rule.is_default));
/** Rules whose text, existence or removal differs from the server (not their order). */
const dirty = computed(() => removed.value.length > 0 || items.value.some((item) => item.savedText === null || item.text !== item.savedText));
/** The saved rules in the order shown differ from the order the server holds. */
const orderDirty = computed(() => {
  const shown = items.value.filter((item) => item.savedText !== null).map((item) => item.key);
  const held = savedOrder.value.filter((key) => !removed.value.some((item) => item.key === key));
  return JSON.stringify(shown) !== JSON.stringify(held);
});
/** What the list shows for each draft, read from its YAML text without a parser. */
const summaries = computed(() => drafts.value.map((text) => ({
  id: /^id:\s*(.+)$/m.exec(text)?.[1]?.trim() || '(no id)',
  name: /^name:\s*(.+)$/m.exec(text)?.[1]?.trim() || '',
  enabled: !/^enabled:\s*false\s*$/m.test(text),
  event: EVENT_LABELS[/event:\s*([a-z_0-9]+)/.exec(text)?.[1] || ''] || 'Unknown event',
})));

const detailOf = (data: any, fallback: string) => (typeof data?.detail === 'string' ? data.detail : fallback);

/** Show what the server holds: every rule saved, nothing removed, the saved order the one shown. */
const adopt = (list: Rule[]) => {
  items.value = list.map((rule) => ({ key: nextKey++, text: rule.yaml, savedText: rule.yaml }));
  removed.value = [];
  savedOrder.value = items.value.map((item) => item.key);
};

const load = async () => {
  loading.value = true; error.value = ''; notice.value = ''; dryRun.value = null;
  try {
    const response = await makeRequest(`${base.value}/rules`);
    const data = await response.json().catch(() => ({})) as { rules?: Rule[] };
    if (!response.ok) { error.value = detailOf(data, 'Rules are unavailable.'); return; }
    rules.value = data.rules ?? [];
    adopt(rules.value);
    selected.value = 0;
  } catch { error.value = 'Rules are unavailable.'; }
  finally { loading.value = false; }
};

const select = (index: number) => { selected.value = index; dryRun.value = null; };
const move = (index: number, delta: number) => {
  const target = index + delta;
  if (target < 0 || target >= drafts.value.length) return;
  const next = [...items.value];
  [next[index], next[target]] = [next[target], next[index]];
  items.value = next;
  if (selected.value === index) selected.value = target;
  else if (selected.value === target) selected.value = index;
};
const setEnabled = (index: number, enabled: boolean) => {
  const text = items.value[index].text;
  const line = `enabled: ${enabled}`;
  const next = /^enabled:.*$/m.test(text) ? text.replace(/^enabled:.*$/m, line)
    : /^name:.*$/m.test(text) ? text.replace(/^(name:.*)$/m, `$1\n${line}`) : `${line}\n${text}`;
  items.value[index].text = next;
};
const addText = (text: string) => {
  items.value = [...items.value, { key: nextKey++, text, savedText: null }];
  select(items.value.length - 1);
};
const addRule = (event: string) => addText(TEMPLATES[event] ?? TEMPLATES.new_issue);
const removeRule = (index: number) => {
  const [gone] = items.value.splice(index, 1);
  if (gone?.savedText !== null && gone) removed.value = [...removed.value, gone];
  select(Math.max(0, Math.min(selected.value, items.value.length - 1)));
};

const tryRule = async (index: number) => {
  error.value = ''; notice.value = ''; dryRun.value = null;
  if (SOURCE_EVENTS.has(/event:\s*([a-z_0-9]+)/.exec(drafts.value[index] ?? '')?.[1] || '')) {
    notice.value = 'This rule acts on GitHub and custom events as they arrive, so it cannot be tried on past data.';
    return;
  }
  trying.value = true;
  try {
    const response = await makeRequest(`${base.value}/rules/dry-run`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rule: drafts.value[index] }) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detailOf(data, 'The rule could not be tried.'); return; }
    dryRun.value = data as DryRun;
  } catch { error.value = 'The rule could not be tried.'; }
  finally { trying.value = false; }
};

const putRules = async (sent: Array<{ key: number; text: string }>) => {
  const response = await makeRequest(`${base.value}/rules`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rules: sent.map((rule) => rule.text) }) });
  const data = await response.json().catch(() => ({})) as { rules?: Rule[] };
  if (!response.ok || !data.rules) { error.value = detailOf(data, 'The rules could not be saved.'); return null; }
  rules.value = data.rules;
  // The server answers in the order it was given, so each answer belongs to the key at its position.
  return sent.map((rule, position) => ({ key: rule.key, yaml: data.rules![position]?.yaml ?? rule.text }));
};

/** Saves the YAML of added, edited and removed rules; the order the server holds stays as it is. */
const save = async () => {
  saving.value = true; error.value = ''; notice.value = '';
  try {
    const byKey = new Map(items.value.map((item) => [item.key, item]));
    const sent = [
      ...savedOrder.value.filter((key) => byKey.has(key)).map((key) => ({ key, text: byKey.get(key)!.text })),
      ...items.value.filter((item) => !savedOrder.value.includes(item.key)).map((item) => ({ key: item.key, text: item.text })),
    ];
    const saved = await putRules(sent);
    if (!saved) return;
    const yamlOf = new Map(saved.map((row) => [row.key, row.yaml]));
    items.value = items.value.map((item) => ({ ...item, text: yamlOf.get(item.key) ?? item.text, savedText: yamlOf.get(item.key) ?? item.text }));
    removed.value = [];
    savedOrder.value = saved.map((row) => row.key);
    notice.value = 'Saved. Rules apply from the next Sentry sync or source event; existing check-ins keep the rule version that opened them.';
  } catch { error.value = 'The rules could not be saved.'; }
  finally { saving.value = false; }
};

/** Saves only the order of the saved rules; edits and new rules stay as drafts, and their text is not sent. */
const saveOrder = async () => {
  savingOrder.value = true; error.value = ''; notice.value = '';
  try {
    const sent = [
      ...items.value.filter((item) => item.savedText !== null).map((item) => ({ key: item.key, text: item.savedText as string })),
      ...removed.value.map((item) => ({ key: item.key, text: item.savedText as string })), // still saved until the YAML is saved
    ];
    const saved = await putRules(sent);
    if (!saved) return;
    savedOrder.value = saved.map((row) => row.key);
    notice.value = 'Order saved. A rule that comes first wins when several match.';
  } catch { error.value = 'The order could not be saved.'; }
  finally { savingOrder.value = false; }
};

/** Put the saved rules back in the order the server holds; unsaved new rules stay at the end. */
const revertOrder = () => {
  const byKey = new Map(items.value.map((item) => [item.key, item]));
  const held = savedOrder.value.map((key) => byKey.get(key)).filter((item): item is Item => Boolean(item));
  const fresh = items.value.filter((item) => item.savedText === null);
  const selectedKey = items.value[selected.value]?.key;
  items.value = [...held, ...fresh];
  selected.value = Math.max(0, items.value.findIndex((item) => item.key === selectedKey));
};

// ---- Create by AI: the model drafts YAML from a description; the draft is added unsaved ----
const aiOpen = ref(false);
const aiText = ref('');
const aiBusy = ref(false);
const generate = async () => {
  if (!aiText.value.trim()) return;
  aiBusy.value = true; error.value = ''; notice.value = '';
  try {
    const response = await makeRequest(`${base.value}/rules/draft`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ description: aiText.value.trim() }) });
    const data = await response.json().catch(() => ({})) as { yaml?: string };
    if (!response.ok || !data.yaml) { error.value = detailOf(data, 'The rule could not be drafted.'); return; }
    addText(data.yaml);
    aiText.value = ''; aiOpen.value = false;
    notice.value = 'Drafted by AI. Read it, try it on recent data, then save.';
  } catch { error.value = 'The rule could not be drafted.'; }
  finally { aiBusy.value = false; }
};

// ---- CODEOWNERS owner map (plan T28; check-in-rules spec 12) ----
type OwnerRow = { handle: string; sub: string };
const ownerRows = ref<OwnerRow[]>([]);
const ownersSaved = ref('[]');
const members = ref<string[]>([]);
const ownerError = ref('');
const savingOwners = ref(false);
const ownersDirty = computed(() => JSON.stringify(ownerRows.value) !== ownersSaved.value);

const showOwnerMap = (map: Record<string, string>) => {
  ownerRows.value = Object.entries(map).map(([handle, sub]) => ({ handle, sub }));
  ownersSaved.value = JSON.stringify(ownerRows.value);
};
const loadOwnerMap = async () => {
  ownerError.value = '';
  try {
    const response = await makeRequest(`${base.value}/owner-map`);
    const data = await response.json().catch(() => ({})) as { owner_map?: Record<string, string> };
    if (!response.ok) { ownerError.value = detailOf(data, 'The owner map is unavailable.'); return; }
    showOwnerMap(data.owner_map ?? {});
  } catch { ownerError.value = 'The owner map is unavailable.'; }
};
/** Member ids to pick from; only project admins may list members, everyone else types the id. */
const loadMembers = async () => {
  members.value = [];
  const response = await makeRequest(`/api/auth/projects/${encodeURIComponent(props.projectId)}/members`).catch(() => null);
  if (!response?.ok) return;
  const data = await response.json().catch(() => ({})) as { members?: Array<{ subject: string }> };
  members.value = (data.members ?? []).map((member) => member.subject);
};
const addOwner = () => { ownerRows.value = [...ownerRows.value, { handle: '', sub: '' }]; };
const removeOwner = (index: number) => { ownerRows.value = ownerRows.value.filter((_, position) => position !== index); };
const saveOwnerMap = async () => {
  ownerError.value = '';
  const rows = ownerRows.value.map((row) => ({ handle: row.handle.trim(), sub: row.sub.trim() }));
  if (rows.some((row) => !row.handle || /\s/.test(row.handle) || !row.sub)) {
    ownerError.value = 'Each row needs a CODEOWNERS handle or email (no spaces) and a member.';
    return;
  }
  savingOwners.value = true;
  try {
    const response = await makeRequest(`${base.value}/owner-map`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ owner_map: Object.fromEntries(rows.map((row) => [row.handle, row.sub])) }) });
    const data = await response.json().catch(() => ({})) as { owner_map?: Record<string, string> };
    if (!response.ok || !data.owner_map) { ownerError.value = detailOf(data, 'The owner map could not be saved.'); return; }
    showOwnerMap(data.owner_map);
  } catch { ownerError.value = 'The owner map could not be saved.'; }
  finally { savingOwners.value = false; }
};

// ---- event tokens (plan T39; check-in-event-tokens-and-calendar-feed spec) ----
type EventToken = { token_id: string; name: string; issued_by: string; created_at?: string; last_used_at: string | null };
const eventTokens = ref<EventToken[]>([]);
const canManageTokens = ref(false);
const newTokenName = ref('');
const issuedToken = ref('');
const tokenError = ref('');
const origin = () => (globalThis as { location?: { origin?: string } }).location?.origin ?? '';
const curlExample = computed(() => issuedToken.value
  ? `curl -X POST ${origin()}/api/checkin-events/projects/${encodeURIComponent(props.projectId)} \\\n`
    + `  -H "Authorization: Bearer ${issuedToken.value}" -H "Content-Type: application/json" \\\n`
    + `  -d '{"events":[{"type":"custom_event","key":"backup-db1","state":"active","title":"Nightly backup failed","details":{"name":"backup_failed"}}]}'`
  : '');

const loadEventTokens = async () => {
  tokenError.value = '';
  const response = await makeRequest(`${base.value}/event-tokens`).catch(() => null);
  canManageTokens.value = Boolean(response?.ok);
  if (!response?.ok) { eventTokens.value = []; return; }
  eventTokens.value = ((await response.json().catch(() => ({}))) as { tokens?: EventToken[] }).tokens ?? [];
};
const issueEventToken = async () => {
  tokenError.value = '';
  try {
    const response = await makeRequest(`${base.value}/event-tokens`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: newTokenName.value.trim() }) });
    const data = await response.json().catch(() => ({})) as { token?: string; row?: EventToken };
    if (!response.ok || !data.token || !data.row) { tokenError.value = detailOf(data, 'The token could not be created.'); return; }
    issuedToken.value = data.token;
    eventTokens.value = [...eventTokens.value, data.row];
    newTokenName.value = '';
  } catch { tokenError.value = 'The token could not be created.'; }
};
const dismissIssuedToken = () => { issuedToken.value = ''; };
const revokeEventToken = async (tokenId: string) => {
  tokenError.value = '';
  try {
    const response = await makeRequest(`${base.value}/event-tokens/${encodeURIComponent(tokenId)}`, { method: 'DELETE' });
    if (!response.ok) { tokenError.value = detailOf(await response.json().catch(() => ({})), 'The token could not be revoked.'); return; }
    eventTokens.value = eventTokens.value.filter((token) => token.token_id !== tokenId);
  } catch { tokenError.value = 'The token could not be revoked.'; }
};

// ---- rule stats (plan T46; check-in-digest-and-noise-budget spec 6-7) ----
type RuleStat = { rule_id: string; opened: number; dismissed: number; resolved: number; open: number; dismiss_rate: number;
  median_hours_to_resolve: number | null; needs_tuning: boolean };
const stats = ref<RuleStat[]>([]);
const loadStats = async () => {
  const response = await makeRequest(`${base.value}/rules/stats`).catch(() => null);
  stats.value = response?.ok ? ((await response.json().catch(() => ({}))) as { stats?: RuleStat[] }).stats ?? [] : [];
};
const statsFor = (ruleId: string) => stats.value.find((row) => row.rule_id === ruleId) ?? null;
const statsLabel = (ruleId: string) => {
  const row = statsFor(ruleId);
  if (!row) return '';
  const fix = row.median_hours_to_resolve === null ? '' : ` · median fix ${row.median_hours_to_resolve} h`;
  return `${row.opened} opened · ${Math.round(row.dismiss_rate * 100)}% dismissed${fix}`;
};

watch(() => props.projectId, () => {
  issuedToken.value = '';
  void load(); void loadOwnerMap(); void loadMembers(); void loadEventTokens(); void loadStats();
}, { immediate: true });
</script>

<template>
  <section class="cr-panel" aria-labelledby="cr-title">
    <div class="cr-head">
      <h3 id="cr-title" class="cr-title">Check-in rules</h3>
      <span v-if="usingTemplates" class="rt-tag">default templates</span>
      <span class="rt-hint rt-m0 rt-push">The first enabled rule that matches decides; order matters.</span>
      <button type="button" class="rt-btn rt-btn-sm" aria-label="Close rules" @click="emit('close')"><X aria-hidden="true" /></button>
    </div>
    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="notice" class="rt-note" data-tone="ok" role="status"><span>{{ notice }}</span></p>
    <p v-if="loading" class="rt-hint">Loading rules…</p>

    <div v-else class="cr-body">
      <TransitionGroup name="cr-flip" tag="ol" class="cr-list" aria-label="Rules in order">
        <li v-for="(rule, index) in summaries" :key="items[index].key" :aria-current="selected === index ? 'true' : undefined">
          <button type="button" class="cr-pick" @click="select(index)">
            <span class="cr-name">{{ rule.name || rule.id }}</span>
            <span class="rt-hint rt-m0">{{ rule.event }}<span v-if="!rule.enabled"> · off</span><span v-if="statsLabel(rule.id)"> · {{ statsLabel(rule.id) }}</span></span>
            <span v-if="statsFor(rule.id)?.needs_tuning" class="rt-tag" data-tone="warn" title="Half or more of this rule's check-ins were dismissed">needs tuning</span>
          </button>
          <span class="cr-tools">
            <label class="cr-switch"><input type="checkbox" :checked="rule.enabled" :aria-label="`Enable ${rule.name || rule.id}`"
              @change="setEnabled(index, ($event.target as HTMLInputElement).checked)" />On</label>
            <button type="button" class="rt-btn rt-btn-sm" :disabled="index === 0" :aria-label="`Move ${rule.id} up`" @click="move(index, -1)"><ArrowUp aria-hidden="true" /></button>
            <button type="button" class="rt-btn rt-btn-sm" :disabled="index === summaries.length - 1" :aria-label="`Move ${rule.id} down`" @click="move(index, 1)"><ArrowDown aria-hidden="true" /></button>
            <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :aria-label="`Remove ${rule.id}`" @click="removeRule(index)"><Trash2 aria-hidden="true" /></button>
          </span>
        </li>
      </TransitionGroup>
      <div v-if="orderDirty" class="cr-order-bar" role="status">
        <ListOrdered aria-hidden="true" />
        <span>The order changed. Order is saved on its own, apart from the rule YAML.</span>
        <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="savingOrder" @click="saveOrder">{{ savingOrder ? 'Saving…' : 'Save order' }}</button>
        <button type="button" class="rt-btn rt-btn-sm" :disabled="savingOrder" @click="revertOrder">Undo</button>
      </div>
      <div class="rt-actions">
        <span class="rt-hint rt-m0">Add:</span>
        <button v-for="(label, event) in EVENT_LABELS" :key="event" type="button" class="rt-btn rt-btn-sm" @click="addRule(event)"><Plus aria-hidden="true" />{{ label }}</button>
        <button type="button" class="rt-btn rt-btn-sm cr-ai-btn" :aria-expanded="aiOpen" @click="aiOpen = !aiOpen"><Sparkles aria-hidden="true" />Create by AI</button>
      </div>
      <form v-if="aiOpen" class="cr-ai" @submit.prevent="generate">
        <label>Describe the rule you need
          <textarea v-model="aiText" rows="3" maxlength="1500" :disabled="aiBusy" autocomplete="off"
            placeholder="e.g. Open a high-severity check-in when a production issue has more than 100 events, assigned to the code owner"></textarea>
        </label>
        <div class="rt-actions">
          <button type="submit" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="aiBusy || !aiText.trim()"><Sparkles aria-hidden="true" />{{ aiBusy ? 'Drafting…' : 'Generate rule' }}</button>
          <span class="rt-hint rt-m0">The description goes to the remote model. The draft is added unsaved; nothing changes until you save.</span>
        </div>
      </form>

      <template v-if="drafts.length">
        <label class="cr-editor">YAML of “{{ summaries[selected]?.name || summaries[selected]?.id }}”
          <textarea v-model="items[selected].text" rows="14" spellcheck="false" autocomplete="off"></textarea>
        </label>
        <div class="rt-actions">
          <button type="button" class="rt-btn rt-btn-sm" :disabled="trying" @click="tryRule(selected)"><FlaskConical aria-hidden="true" />{{ trying ? 'Trying…' : 'Try on recent data' }}</button>
          <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="saving || !dirty" @click="save"><Save aria-hidden="true" />Save rule YAML</button>
          <span v-if="dirty" class="rt-hint rt-m0">Unsaved YAML changes</span>
        </div>
        <div v-if="dryRun" class="cr-dry" aria-live="polite">
          <p class="rt-hint rt-m0">
            {{ dryRun.matches.length }} of {{ dryRun.checked }} {{ dryRun.current_revision !== undefined ? 'routes' : 'issues seen in the last 7 days' }} would open or reopen a check-in. Nothing was created.
          </p>
          <ul v-if="dryRun.matches.length" class="cr-matches">
            <li v-for="(match, index) in dryRun.matches.slice(0, 20)" :key="index">
              <b>{{ match.action }}</b>
              <span v-if="match.route_id"> {{ match.method }} {{ match.route }} — p95 {{ match.baseline_p95_ms }} → {{ match.current_p95_ms }} ms (+{{ match.increase_pct }}%)</span>
              <span v-else> {{ match.exception_type }} (issue {{ match.issue_id }}, {{ match.count }} events, {{ match.environment || 'no environment' }})</span>
            </li>
          </ul>
        </div>
      </template>
      <p v-else class="rt-hint">No rules: Sentry issues, route changes and source events open no check-ins for this project.</p>
    </div>

    <h4 class="cr-sub">CODEOWNERS owners</h4>
    <p class="rt-hint rt-m0">Rules that assign by <code>codeowners</code> use this map. An owner from CODEOWNERS without a row here is never assigned; the next source in the rule is tried.</p>
    <p v-if="ownerError" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ ownerError }}</span></p>
    <datalist id="cr-members"><option v-for="member in members" :key="member" :value="member" /></datalist>
    <ul class="cr-owners">
      <li v-for="(row, index) in ownerRows" :key="index">
        <label>CODEOWNERS handle or email<input v-model="row.handle" placeholder="@team or name@example.com" autocomplete="off" /></label>
        <label>Member<input v-model="row.sub" list="cr-members" :placeholder="members.length ? 'Pick a member' : 'Member id'" autocomplete="off" /></label>
        <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :aria-label="`Remove ${row.handle || 'row'}`" @click="removeOwner(index)"><Trash2 aria-hidden="true" /></button>
      </li>
    </ul>
    <div class="rt-actions">
      <button type="button" class="rt-btn rt-btn-sm" @click="addOwner"><Plus aria-hidden="true" />Add owner</button>
      <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="savingOwners || !ownersDirty" @click="saveOwnerMap"><Save aria-hidden="true" />Save owners</button>
    </div>

    <template v-if="canManageTokens">
      <h4 class="cr-sub">Event tokens</h4>
      <p class="rt-hint rt-m0">Scripts and tools post <code>custom_event</code> events for this project with an event token; rules with <code>event: custom_event</code> turn them into check-ins. A token works only for this project, only while its creator can manage it, and for one year.</p>
      <p v-if="tokenError" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ tokenError }}</span></p>
      <div v-if="issuedToken" class="cr-issued" role="status">
        <p class="rt-note" data-tone="warn"><span>Copy this token now; it is not shown again.</span></p>
        <code class="cr-secret">{{ issuedToken }}</code>
        <pre class="cr-curl">{{ curlExample }}</pre>
        <button type="button" class="rt-btn rt-btn-sm" @click="dismissIssuedToken">I saved it</button>
      </div>
      <ul v-if="eventTokens.length" class="cr-tokens">
        <li v-for="token in eventTokens" :key="token.token_id">
          <span><b>{{ token.name }}</b> <span class="rt-hint rt-m0">by {{ token.issued_by }} · {{ token.last_used_at ? `last used ${new Date(token.last_used_at).toLocaleString()}` : 'never used' }}</span></span>
          <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" :aria-label="`Revoke ${token.name}`" @click="revokeEventToken(token.token_id)"><Trash2 aria-hidden="true" />Revoke</button>
        </li>
      </ul>
      <form class="cr-new-token" @submit.prevent="issueEventToken">
        <label>Name<input v-model="newTokenName" maxlength="80" placeholder="e.g. Nightly backup job" /></label>
        <button type="submit" class="rt-btn rt-btn-sm"><Plus aria-hidden="true" />Create token</button>
      </form>
    </template>
  </section>
</template>

<style scoped>
.cr-panel { margin-top: .75rem; padding: .75rem; border: 1px solid var(--shell-line); border-radius: .6rem; display: grid; gap: .6rem; }
.cr-head { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
.cr-title { margin: 0; font-size: .95rem; }
.cr-body { display: grid; gap: .6rem; }
.cr-list { margin: 0; padding: 0; list-style: none; display: grid; gap: .35rem; }
.cr-list li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .4rem; padding: .35rem .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; }
.cr-list li[aria-current="true"] { border-color: currentColor; }
.cr-flip-move { transition: transform 320ms cubic-bezier(.2, .8, .2, 1); }
.cr-flip-enter-active, .cr-flip-leave-active { transition: opacity 220ms ease, transform 220ms ease; }
.cr-flip-enter-from, .cr-flip-leave-to { opacity: 0; transform: translateY(-.4rem); }
.cr-flip-leave-active { position: absolute; left: 0; right: 0; }
.cr-list { position: relative; }
.cr-order-bar { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding: .4rem .6rem; border: 1px dashed currentColor; border-radius: .5rem; font-size: .8rem; animation: chat-rise 220ms var(--app-motion-ease) both; }
.cr-order-bar span { flex: 1 1 14rem; }
.cr-ai { display: grid; gap: .4rem; padding: .6rem; border: 1px solid var(--shell-line); border-radius: .5rem; }
.cr-ai label { display: grid; gap: .3rem; font-size: .8rem; font-weight: 600; }
.cr-ai textarea { width: 100%; min-width: 0; box-sizing: border-box; padding: .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.cr-pick { display: grid; gap: .1rem; background: none; border: 0; padding: 0; color: inherit; font: inherit; text-align: left; cursor: pointer; min-width: 0; }
.cr-name { font-size: .82rem; font-weight: 600; overflow-wrap: anywhere; }
.cr-tools { display: flex; align-items: center; gap: .25rem; }
.cr-switch { display: flex; align-items: center; gap: .25rem; font-size: .78rem; }
.cr-editor { display: grid; gap: .3rem; font-size: .8rem; font-weight: 600; }
.cr-editor textarea { width: 100%; min-width: 0; box-sizing: border-box; padding: .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .8rem; font-weight: 400; }
.cr-dry { padding: .5rem; border: 1px dashed var(--shell-line); border-radius: .5rem; }
.cr-matches { margin: .3rem 0 0; padding-left: 1rem; font-size: .8rem; display: grid; gap: .2rem; }
.cr-sub { margin: .25rem 0 0; font-size: .85rem; }
.cr-owners { margin: 0; padding: 0; list-style: none; display: grid; gap: .4rem; }
.cr-owners li { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .5rem; }
.cr-owners label { display: grid; gap: .2rem; flex: 1 1 12rem; min-width: 0; font-size: .78rem; font-weight: 600; }
.cr-owners input { min-width: 0; padding: .35rem .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.cr-issued { display: grid; gap: .4rem; padding: .5rem; border: 1px dashed var(--shell-line); border-radius: .5rem; }
.cr-secret { overflow-wrap: anywhere; font-size: .78rem; }
.cr-curl { margin: 0; padding: .5rem; overflow-x: auto; border: 1px solid var(--shell-line); border-radius: .4rem; font-size: .72rem; white-space: pre; }
.cr-tokens { margin: 0; padding: 0; list-style: none; display: grid; gap: .35rem; }
.cr-tokens li { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .4rem; font-size: .8rem; }
.cr-new-token { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .5rem; }
.cr-new-token label { display: grid; gap: .2rem; flex: 1 1 14rem; min-width: 0; font-size: .78rem; font-weight: 600; }
.cr-new-token input { min-width: 0; padding: .35rem .5rem; border: 1px solid var(--shell-line); border-radius: .5rem; background: transparent; color: inherit; font: inherit; font-weight: 400; }
.cr-panel svg { width: 1rem; height: 1rem; }
</style>
