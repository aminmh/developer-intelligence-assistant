<script setup lang="ts">
// Project handoff and re-entry: your brief, project context, handoff notes and unassigned work for the project picked
// in the header. Contract: .archcore/project-handoff/project-handoff-and-re-entry.spec.md.
import { AlertTriangle, RefreshCw } from 'lucide-vue-next';
import { computed, reactive, ref, watch } from 'vue';
import { useProjectScope } from '../composables/useProjectScope';
import { makeRequest } from '../ui/makeRequest';
import {
  SECTIONS, KIND_LABELS, baselineSentence, canEdit, coverageSentence, groupItems, noteIsEmpty, reasonText, sourceLabel,
  transferSummary, entryByline, verificationBadge, type Note, type NoteSections, type OpenItem, type TransferCounts,
  type WorkLogEntry,
} from './handoff/handoffView';

const props = defineProps<{ me: string; admin: boolean; source?: string }>();
const emit = defineEmits<{ (event: 'source-handled'): void }>();

type Tab = 'brief' | 'context' | 'notes' | 'work-log' | 'unassigned';
const scope = useProjectScope();
const projectId = computed(() => scope.projectId.value || '');
const tab = ref<Tab>('brief');
const tabs = computed(() => [
  { id: 'brief' as Tab, label: 'What changed' }, { id: 'context' as Tab, label: 'Project context' },
  { id: 'notes' as Tab, label: 'Handoff notes' }, { id: 'work-log' as Tab, label: 'Work log' }, ...(props.admin ? [{ id: 'unassigned' as Tab, label: 'Unassigned' }] : [])]);

const base = computed(() => `/api/handoff/projects/${encodeURIComponent(projectId.value)}`);
const error = ref('');
const busy = ref('');
const detail = (body: any, fallback: string) => (typeof body?.detail === 'string' ? body.detail
  : typeof body?.detail?.message === 'string' ? body.detail.message : typeof body?.error === 'string' ? body.error : fallback);

async function call(path: string, fallback: string, init: RequestInit = {}): Promise<any | null> {
  const response = await makeRequest(`${base.value}${path}`, init.body ? { ...init, headers: { 'Content-Type': 'application/json' } } : init);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) { error.value = detail(body, fallback); return null; }
  error.value = '';
  return body;
}
const post = (path: string, fallback: string, body: unknown = {}) => call(path, fallback, { method: 'POST', body: JSON.stringify(body) });

// --- What changed ----------------------------------------------------------------------------------------------
const brief = ref<any | null>(null);
const withProse = ref(false);
async function loadBrief() {
  busy.value = 'brief';
  brief.value = await call(`/brief${withProse.value ? '?prose=true' : ''}`, 'Your brief is unavailable.');
  busy.value = '';
}
const changeSections = computed(() => brief.value ? [
  { key: 'check_ins', label: 'Check-ins', rows: brief.value.check_ins || [] },
  { key: 'roadmap', label: 'Roadmap', rows: brief.value.roadmap || [] },
  { key: 'contracts', label: 'API contracts', rows: brief.value.contracts || [] },
  { key: 'rule_events', label: 'Business rules', rows: brief.value.rules?.events || [] },
  { key: 'rule_drift', label: 'Rules that need review', rows: brief.value.rules?.drift || [] },
  { key: 'release_gate', label: 'Release baselines', rows: brief.value.release_gate || [] },
  ...(brief.value.agent_activity ? [{ key: 'agent_activity', label: 'Agent activity', rows: brief.value.agent_activity }] : []),
] : []);
const rowTitle = (row: any) => row.title || row.headline || row.subject || row.fqn || row.route || row.environment || row.doc_id || row.kind || '';

// --- Project context -------------------------------------------------------------------------------------------
const context = ref<any | null>(null);
const CONTEXT_LABELS: Record<string, string> = {
  profile: 'Stack', busiest_routes: 'Busiest routes (14 days)', rules: 'Business rules', contracts: 'API contracts',
  plan_tasks: 'Open P0/P1 tasks', release_gate: 'Release gate', owners: 'Owners by area' };
async function loadContext() {
  busy.value = 'context';
  context.value = await call('/context', 'Project context is unavailable.');
  busy.value = '';
}
const contextRow = (name: string, row: any) => {
  if (name === 'owners') return `${row.area}: ${row.owners.join(', ')}`;
  if (name === 'profile') return row.summary;
  if (name === 'busiest_routes') return `${row.route} · ${row.requests ?? '?'} requests`;
  if (name === 'contracts') return `${row.direction.replace('_', ' ')}: ${row.name || row.project_id}`;
  return rowTitle(row);
};

// --- Handoff notes ---------------------------------------------------------------------------------------------
const notes = ref<Note[]>([]);
const editing = ref<Note | null>(null);
const draft = reactive<{ sections: NoteSections; successor: string }>({ sections: {}, successor: '' });
const activeAuthors = ref<Set<string>>(new Set());
const draftNotice = ref('');
async function loadNotes() {
  busy.value = 'notes';
  const body = await call('/notes', 'Handoff notes are unavailable.');
  notes.value = body?.notes || [];
  if (props.admin) {
    const rows = await call('/assignments', 'Assignments are unavailable.');
    activeAuthors.value = new Set((rows?.assignments || []).filter((row: any) => !row.ended_at).map((row: any) => row.subject));
  }
  busy.value = '';
}
function open(note: Note) {
  editing.value = note;
  draft.sections = { ...note.sections };
  draft.successor = note.successor_sub || '';
  draftNotice.value = note.fallback_reason ? `The model did not draft this: ${reasonText(note.fallback_reason)}.` : '';
}
async function startNote() {
  const note = await post('/notes', 'The handoff could not be started.');
  if (note) { open(note); await loadNotes(); }
}
async function save(): Promise<boolean> {
  if (!editing.value) return false;
  const note = await call(`/notes/${encodeURIComponent(editing.value.note_id)}`, 'The note could not be saved.', {
    method: 'PATCH', body: JSON.stringify({ sections: draft.sections, successor_sub: draft.successor.trim() || null }) });
  if (note) editing.value = note;
  return Boolean(note);
}
async function modelDraft() {
  if (!editing.value || !(await save())) return;
  busy.value = 'draft';
  const note = await post(`/notes/${encodeURIComponent(editing.value.note_id)}/draft`, 'The note could not be drafted.');
  busy.value = '';
  if (note) open(note);
}
async function publish() {
  if (!editing.value || !(await save())) return;
  if (await post(`/notes/${encodeURIComponent(editing.value.note_id)}/publish`, 'The note could not be published.')) {
    editing.value = null; await loadNotes();
  }
}
async function withdraw(note: Note) {
  if (await post(`/notes/${encodeURIComponent(note.note_id)}/withdraw`, 'The note could not be withdrawn.')) {
    if (editing.value?.note_id === note.note_id) editing.value = null;
    await loadNotes();
  }
}

// --- Transfers (opened from Project access with a member) --------------------------------------------------------
const transfer = reactive<{ source: string; target: string; items: OpenItem[]; picked: Set<string>; result: any | null }>({
  source: '', target: '', items: [], picked: new Set(), result: null });
const itemKey = (item: { kind: string; id: string }) => `${item.kind}:${item.id}`;
async function openTransfer(source: string) {
  tab.value = 'notes';
  transfer.source = source;
  transfer.result = null;
  const body = await call(`/transfers/candidates?${new URLSearchParams({ source })}`, 'Open items are unavailable.');
  transfer.items = body?.items || [];
  transfer.picked = new Set(transfer.items.map(itemKey));
}
async function applyTransfer() {
  const items = transfer.items.filter((item) => transfer.picked.has(itemKey(item))).map(({ kind, id }) => ({ kind, id }));
  transfer.result = await post('/transfers', 'The transfer could not be applied.',
    { source_sub: transfer.source, target_sub: transfer.target.trim(), items, note_id: editing.value?.note_id });
}
async function undoTransfer() {
  if (!transfer.result) return;
  const undone = await post(`/transfers/${encodeURIComponent(transfer.result.batch_id)}/undo`, 'The transfer could not be undone.');
  if (undone) transfer.result = { ...undone, undone: true };
}
const togglePick = (item: OpenItem) => {
  const key = itemKey(item);
  if (transfer.picked.has(key)) transfer.picked.delete(key); else transfer.picked.add(key);
};

// --- Work log ----------------------------------------------------------------------------------------------------
const entries = ref<WorkLogEntry[]>([]);
const editingEntry = ref<{ id: string; goal: string; done: string } | null>(null);
async function loadWorkLog() {
  busy.value = 'work-log';
  const body = await call('/work-log', 'The work log is unavailable.');
  entries.value = body?.entries || [];
  busy.value = '';
}
async function saveEntry() {
  if (!editingEntry.value) return;
  const { id, goal, done } = editingEntry.value;
  if (await call(`/work-log/${encodeURIComponent(id)}`, 'The entry could not be saved.', { method: 'PATCH', body: JSON.stringify({ goal, done }) })) {
    editingEntry.value = null; await loadWorkLog();
  }
}
async function deleteEntry(entry: WorkLogEntry) {
  if (await call(`/work-log/${encodeURIComponent(entry.entry_id)}`, 'The entry could not be deleted.', { method: 'DELETE' })) await loadWorkLog();
}

// --- Unassigned (admins) ---------------------------------------------------------------------------------------
const unassigned = ref<OpenItem[]>([]);
async function loadUnassigned() {
  const body = await call('/unassigned', 'Unassigned items are unavailable.');
  unassigned.value = body?.items || [];
}

function load() {
  error.value = '';
  if (!projectId.value) return;
  if (tab.value === 'brief') return loadBrief();
  if (tab.value === 'context') return loadContext();
  if (tab.value === 'notes') return loadNotes();
  if (tab.value === 'work-log') return loadWorkLog();
  if (tab.value === 'unassigned') return loadUnassigned();
}
watch([projectId, tab], () => { brief.value = null; context.value = null; load(); }, { immediate: true });
watch(() => props.source, (source) => { if (source && projectId.value) { openTransfer(source); emit('source-handled'); } },
  { immediate: true });
</script>

<template>
  <section class="rt-page" aria-label="Project handoff">
    <div class="rt-wrap">
      <p v-if="!projectId" class="rt-hint">Pick a project in the header to see what changed and its handoff notes.</p>
      <template v-else>
        <nav role="tablist" class="hv-tabs" aria-label="Handoff sections">
          <button v-for="item in tabs" :key="item.id" type="button" role="tab" class="rt-btn rt-btn-sm"
            :aria-selected="tab === item.id" :data-active="tab === item.id || undefined" @click="tab = item.id">{{ item.label }}</button>
          <button type="button" class="rt-btn rt-btn-sm hv-refresh" :disabled="Boolean(busy)" @click="load()">
            <RefreshCw aria-hidden="true" /> Refresh</button>
        </nav>
        <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>

        <!-- What changed -->
        <div v-if="tab === 'brief'" role="tabpanel" class="hv-panel">
          <p v-if="busy === 'brief' && !brief" class="rt-hint">Composing your brief…</p>
          <template v-if="brief">
            <p class="rt-m0"><strong>{{ baselineSentence(brief.baseline) }}</strong></p>
            <ul class="rt-hint hv-coverage">
              <li>{{ coverageSentence('Commits', brief.coverage?.commits) }}</li>
              <li>{{ coverageSentence('Changed code', brief.coverage?.impact) }}</li>
              <li v-for="(status, name) in brief.coverage?.sections || {}" v-show="status !== 'complete'" :key="name">
                {{ name }}: unavailable.</li>
            </ul>
            <label class="rt-hint"><input v-model="withProse" type="checkbox" @change="loadBrief()" /> Add a written summary (external model)</label>
            <div v-if="brief.summary" class="hv-block">
              <p v-if="brief.summary.status === 'complete'" class="hv-prose">{{ brief.summary.text }}</p>
              <p v-else class="rt-hint">No summary: {{ reasonText(brief.summary.reason) }}.</p>
            </div>
            <div v-if="brief.notes?.length" class="hv-block">
              <h3>Handoff notes</h3>
              <article v-for="note in brief.notes" :key="note.note_id" class="hv-note">
                <p class="rt-hint rt-m0">From {{ note.author_sub }}<span v-if="note.successor_sub === me"> · addressed to you</span>
                  · {{ note.published_at?.slice(0, 10) }}<span v-if="!note.reviewed_by_author"> · published by an admin</span></p>
                <template v-for="section in SECTIONS" :key="section.key">
                  <p v-if="note.sections?.[section.key]" class="rt-m0"><strong>{{ section.label }}:</strong> {{ note.sections[section.key] }}</p>
                </template>
              </article>
            </div>
            <div class="hv-block">
              <h3>Waiting for you ({{ brief.your_open_items?.length || 0 }})</h3>
              <ul><li v-for="item in brief.your_open_items" :key="item.kind + item.id">{{ KIND_LABELS[item.kind] }}: {{ item.title }}</li></ul>
            </div>
            <div class="hv-block">
              <h3>Commits ({{ brief.commits.length }})</h3>
              <ul class="hv-list"><li v-for="commit in brief.commits.slice(0, 100)" :key="commit.sha">
                <code>{{ commit.sha.slice(0, 8) }}</code> {{ commit.subject }} <span class="rt-hint">— {{ commit.author_name || commit.author_email }}</span></li></ul>
            </div>
            <div class="hv-block">
              <h3>Changed code ({{ brief.impact.symbols.length }} symbols, {{ brief.impact.routes.length }} routes)</h3>
              <ul class="hv-list"><li v-for="symbol in brief.impact.symbols.slice(0, 100)" :key="symbol.fqn + symbol.change">
                {{ symbol.fqn }} <span class="rt-tag">{{ symbol.change }}</span></li></ul>
            </div>
            <div v-for="section in changeSections" :key="section.key" class="hv-block">
              <h3>{{ section.label }} ({{ section.rows.length }})</h3>
              <ul class="hv-list"><li v-for="(row, index) in section.rows" :key="index">{{ rowTitle(row) }}
                <span class="rt-hint">{{ sourceLabel(row.source) }}</span></li></ul>
            </div>
          </template>
        </div>

        <!-- Project context -->
        <div v-else-if="tab === 'context'" role="tabpanel" class="hv-panel">
          <p v-if="busy === 'context' && !context" class="rt-hint">Assembling project context…</p>
          <div v-for="(section, name) in context?.sections || {}" :key="name" class="hv-block">
            <h3>{{ CONTEXT_LABELS[name] || name }}</h3>
            <p v-if="section.status !== 'complete'" class="rt-hint">Unavailable: {{ reasonText(section.reason) }}.</p>
            <p v-else-if="!section.items.length" class="rt-hint">Nothing recorded.</p>
            <ul class="hv-list"><li v-for="(row, index) in section.items" :key="index">{{ contextRow(String(name), row) }}
              <a v-if="row.link" :href="row.link" class="rt-link">open</a>
              <span v-else class="rt-hint">{{ sourceLabel(row.source || row.sources?.[0]) }}</span></li></ul>
          </div>
        </div>

        <!-- Handoff notes and transfers -->
        <div v-else-if="tab === 'notes'" role="tabpanel" class="hv-panel">
          <div class="hv-row"><button type="button" class="rt-btn" @click="startNote">Write a handoff note</button></div>
          <div v-if="transfer.source" class="hv-block" aria-label="Hand off open work">
            <h3>Hand off {{ transfer.source }}’s open work</h3>
            <p v-if="!transfer.items.length" class="rt-hint">{{ transfer.source }} owns no open items.</p>
            <fieldset v-for="group in groupItems(transfer.items)" :key="group.kind" class="hv-group">
              <legend>{{ group.label }}</legend>
              <label v-for="item in group.items" :key="item.id" class="hv-pick">
                <input type="checkbox" :checked="transfer.picked.has(itemKey(item))" @change="togglePick(item)" /> {{ item.title }}</label>
            </fieldset>
            <div class="hv-row">
              <input v-model="transfer.target" aria-label="New owner (member subject)" placeholder="New owner (member subject)" />
              <button type="button" class="rt-btn" :disabled="!transfer.target.trim() || !transfer.picked.size" @click="applyTransfer">Move selected</button>
            </div>
            <p v-if="transfer.result" class="rt-note" role="status">{{ transferSummary(transfer.result.counts as TransferCounts) }}
              <button v-if="!transfer.result.undone && transfer.result.counts.moved" type="button" class="rt-link" @click="undoTransfer">Undo</button>
              <span v-else-if="transfer.result.undone"> Undone.</span></p>
          </div>
          <div v-if="editing" class="hv-block" aria-label="Edit handoff note">
            <h3>{{ editing.status === 'draft' ? 'Draft note' : 'Note' }}</h3>
            <p v-if="draftNotice" class="rt-note" data-tone="warn">{{ draftNotice }}</p>
            <template v-if="canEdit(editing, me, admin, activeAuthors.has(editing.author_sub))">
              <label class="hv-field">Successor (optional)<input v-model="draft.successor" placeholder="member subject" /></label>
              <label v-for="section in SECTIONS" :key="section.key" class="hv-field">{{ section.label }}
                <textarea v-model="draft.sections[section.key]" rows="3" maxlength="4000" /></label>
              <p class="rt-hint">{{ editing.refs.length }} linked items: {{ editing.refs.slice(0, 8).map((ref) => ref.title || ref.id).join(', ') }}</p>
              <div class="hv-row">
                <button type="button" class="rt-btn" @click="save">Save draft</button>
                <button type="button" class="rt-btn" :disabled="busy === 'draft'" @click="modelDraft">Draft with the model</button>
                <button type="button" class="rt-btn" :disabled="noteIsEmpty(draft.sections)" @click="publish">Publish</button>
                <button type="button" class="rt-btn" @click="editing = null">Close</button>
              </div>
            </template>
            <p v-else class="rt-hint">Only its author can change this draft while they are on the project.</p>
          </div>
          <p v-if="busy === 'notes' && !notes.length" class="rt-hint">Loading notes…</p>
          <p v-else-if="!notes.length" class="rt-hint">No handoff notes yet.</p>
          <article v-for="note in notes" :key="note.note_id" class="hv-note">
            <p class="rt-m0"><span class="rt-tag" :data-tone="note.status === 'draft' ? 'warn' : undefined">{{ note.pending ? 'pending' : note.status }}</span>
              {{ note.author_sub }}<span v-if="note.successor_sub"> → {{ note.successor_sub }}</span>
              <span class="rt-hint"> {{ note.published_at?.slice(0, 10) }}</span></p>
            <div class="hv-row">
              <button v-if="note.status === 'draft'" type="button" class="rt-link" @click="open(note)">Open</button>
              <button v-if="note.status === 'published' && (note.author_sub === me || admin)" type="button" class="rt-link"
                @click="withdraw(note)">Withdraw</button>
            </div>
          </article>
        </div>

        <!-- Work log: claims coding agents (or people) recorded when they finished a task -->
        <div v-else-if="tab === 'work-log'" role="tabpanel" class="hv-panel">
          <p class="rt-hint">What coding agents recorded when they finished a task. An entry is a claim: the verdicts shown
            next to it are DIA's own, read now.</p>
          <p v-if="busy === 'work-log' && !entries.length" class="rt-hint">Loading the work log…</p>
          <p v-else-if="!entries.length" class="rt-hint">No entries yet. Agents add them with the record_work_log tool.</p>
          <article v-for="entry in entries" :key="entry.entry_id" class="hv-note">
            <p class="rt-hint rt-m0">{{ entryByline(entry) }}</p>
            <template v-if="editingEntry?.id === entry.entry_id">
              <label class="hv-field">Goal<input v-model="editingEntry.goal" maxlength="300" /></label>
              <label class="hv-field">Done<textarea v-model="editingEntry.done" rows="3" maxlength="2000" /></label>
              <div class="hv-row"><button type="button" class="rt-btn" @click="saveEntry">Save</button>
                <button type="button" class="rt-btn" @click="editingEntry = null">Cancel</button></div>
            </template>
            <template v-else>
              <p class="rt-m0"><strong>{{ entry.goal }}</strong></p>
              <p class="rt-m0 hv-prose">{{ entry.done }}</p>
              <p v-for="field in (['decisions', 'dropped', 'open'] as const)" v-show="entry[field].length" :key="field" class="rt-m0">
                <strong>{{ { decisions: 'Decisions', dropped: 'Tried and dropped', open: 'Still open' }[field] }}:</strong> {{ entry[field].join('; ') }}</p>
              <p v-if="entry.verifications?.length" class="rt-m0 hv-row">
                <span v-for="row in entry.verifications" :key="row.verification_id" class="rt-tag" :data-tone="verificationBadge(row).tone"
                  :title="row.verification_id">{{ verificationBadge(row).label }}</span></p>
              <p v-if="entry.commits.length" class="rt-hint rt-m0">Commits: <code v-for="sha in entry.commits" :key="sha">{{ sha.slice(0, 8) }} </code></p>
              <div class="hv-row">
                <button v-if="entry.author_sub === me" type="button" class="rt-link"
                  @click="editingEntry = { id: entry.entry_id, goal: entry.goal || '', done: entry.done || '' }">Edit</button>
                <button v-if="entry.author_sub === me || admin" type="button" class="rt-link" @click="deleteEntry(entry)">Delete</button>
              </div>
            </template>
          </article>
        </div>

        <!-- Unassigned (admins) -->
        <div v-else-if="tab === 'unassigned'" role="tabpanel" class="hv-panel">
          <p class="rt-hint">Open items whose owner is no longer a member of the project.</p>
          <p v-if="!unassigned.length" class="rt-hint">Nothing is left without an owner.</p>
          <ul class="hv-list"><li v-for="item in unassigned" :key="item.kind + item.id">{{ KIND_LABELS[item.kind] }}: {{ item.title }}
            <span class="rt-hint">was {{ item.owner_sub }}</span>
            <button type="button" class="rt-link" @click="openTransfer(item.owner_sub || '')">Reassign</button></li></ul>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.hv-tabs { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-bottom: 0.75rem; }
.hv-tabs [data-active] { outline: 2px solid var(--app-accent, currentColor); }
.hv-refresh { margin-left: auto; }
.hv-panel { display: grid; gap: 0.9rem; }
.hv-block { display: grid; gap: 0.35rem; }
.hv-block h3 { margin: 0; font-size: 0.95rem; }
.hv-list { margin: 0; padding-left: 1.1rem; max-height: 18rem; overflow-y: auto; }
.hv-coverage { margin: 0; padding-left: 1.1rem; }
.hv-note { padding: 0.5rem 0.75rem; border: 1px solid var(--app-border, #8884); border-radius: 0.5rem; display: grid; gap: 0.25rem; }
.hv-row { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; }
.hv-field { display: grid; gap: 0.2rem; }
.hv-field textarea, .hv-field input { width: 100%; }
.hv-group { border: 0; padding: 0; margin: 0; display: grid; gap: 0.2rem; }
.hv-prose { white-space: pre-wrap; margin: 0; }
</style>
