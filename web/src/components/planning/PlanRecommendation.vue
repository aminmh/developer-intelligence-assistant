<script setup lang="ts">
/** The ranked list: each score with its parts, the model's reasons, and the team's decisions. */
import { useModules } from '../../composables/useModules';
import { AlertTriangle, ArrowUp, Check, Info, ListOrdered, RefreshCw, RotateCcw, Undo2, X } from 'lucide-vue-next';
import { computed, reactive, ref } from 'vue';
import ModulePartOff from '../ModulePartOff.vue';
import { ACTIONS, PARTS, SOURCES, canOperate, coverageSentences, day, fitSentence, messageOf, plural, staleSentence, type Call, type Overview, type Row } from './planningView';

const props = defineProps<{ overview: Overview; call: Call }>();
const modules = useModules();
const emit = defineEmits<{ (event: 'reload'): void; (event: 'open', tab: string): void }>();

const found = computed(() => props.overview.recommendation);
const operator = computed(() => canOperate(props.overview.role));
const stale = computed(() => (found.value ? staleSentence(found.value) : ''));
/** Rejected on this list they still show in their row. */
const earlier = computed(() => (found.value?.rejected_rows ?? []).filter((row) => !found.value!.rows.some((other) => other.id === row.id)));
/** A source that is off is named by ModulePartOff. */
const notes = computed(() => (found.value ? coverageSentences(found.value.coverage.evidence.status === 'off' ? { ...found.value.coverage, evidence: { status: 'ok' } } : found.value.coverage) : []));
const busy = ref(false);
const error = ref('');
/** The row being rejected or moved: both need a reason. */
const asking = reactive({ id: '', action: '' as '' | 'reject' | 'move', reason: '', before: '' });

async function run(work: () => Promise<unknown>) {
  if (busy.value) return;
  busy.value = true; error.value = '';
  try { await work(); asking.id = ''; } catch (cause) { error.value = messageOf(cause); } finally { busy.value = false; }
  emit('reload');
}
const generate = () => run(() => props.call('/recommendations', 'POST'));
const decide = (id: string, action: string, more: Record<string, unknown> = {}) =>
  run(() => props.call(`/recommendations/${found.value!.recommendation_id}/decisions`, 'POST', { candidate_id: id, action, ...more }));
const answer = (id: string, status: 'confirmed' | 'rejected') => run(() => props.call(`/suggestions/${id}`, 'PUT', { status }));
function ask(row: Row, action: 'reject' | 'move') {
  Object.assign(asking, asking.id === row.id && asking.action === action ? { id: '' } : { id: row.id, action, reason: '', before: found.value!.rows.find((other) => other.id !== row.id)?.id ?? '' });
}
const submit = (row: Row) => decide(row.id, asking.action, { reason: asking.reason, ...(asking.action === 'move' ? { before_id: asking.before || null } : {}) });
</script>

<template>
  <div class="pl-stack">
    <div class="rt-bar">
      <div class="pl-grow">
        <template v-if="found"><b>Version {{ found.version }}</b>
          <span class="rt-hint rt-m0"> · {{ day(found.created_at) }} by {{ found.created_by }} · {{ plural(found.total, 'task') }}<template v-if="found.capacity_days !== null">
            · {{ plural(found.capacity_days, 'day') }} available in the next two weeks</template></span></template>
        <span v-else class="rt-hint rt-m0">No recommendation yet.</span>
      </div>
      <button v-if="operator" type="button" class="rt-btn" data-variant="primary" :disabled="busy || overview.running" @click="generate">
        <RefreshCw :class="{ 'rt-spin': overview.running }" aria-hidden="true" />{{ overview.running ? 'Making the list…' : found ? 'Make a new list' : 'Recommend what to do next' }}</button>
    </div>
    <p v-if="overview.running" class="rt-banner" data-tone="run" role="status"><Info aria-hidden="true" /><span>DIA is ranking the work. With written reasons this takes a minute or two. You can leave this page.</span></p>
    <p v-if="error || overview.failed" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error || overview.failed }}</span></p>

    <div v-if="!found && !overview.running" class="rt-empty">
      <div class="rt-empty-icon"><ListOrdered aria-hidden="true" /></div>
      <h2>What should this project do next?</h2>
      <p>DIA ranks your roadmap, the team's requests and the problems it found, and shows how each score was made.</p>
      <div class="rt-empty-actions">
        <button v-if="operator && !overview.roadmaps.length && modules.shown('planning/roadmap-changes')" type="button" class="rt-btn" @click="emit('open', 'roadmap')">Import a roadmap</button>
        <button v-if="modules.shown('planning/inputs')" type="button" class="rt-btn" @click="emit('open', 'inputs')">Add a request</button>
      </div>
    </div>

    <template v-if="found">
      <p v-if="stale" class="rt-banner" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>{{ stale }}</span></p>
      <ModulePartOff module="check-ins" part="Problems DIA found" />
      <p v-for="line in notes" :key="line" class="rt-note rt-m0"><Info aria-hidden="true" /><span>{{ line }}</span></p>
      <section v-if="found.summary" class="rt-card" aria-label="Summary">
        <p class="rt-m0"><span class="rt-kind" data-kind="ai">Written by AI</span> {{ found.summary }}</p>
        <p class="rt-hint">{{ found.model }} explained this list. DIA computed the order.</p>
      </section>
      <p v-else-if="found.model_note" class="rt-note rt-m0"><Info aria-hidden="true" /><span>{{ found.model_note }}</span></p>

      <section v-if="found.suggestions.length" class="rt-card" aria-labelledby="pl-suggestions">
        <h2 id="pl-suggestions" class="rt-sec-title">Please check</h2>
        <p class="rt-hint">The model proposed these. They count from the next list, once someone confirms them.</p>
        <ul class="pl-plain">
          <li v-for="row in found.suggestions" :key="row.suggestion_id" class="pl-line">
            <span class="pl-grow"><template v-if="row.kind === 'goal'">“{{ row.title }}” serves the goal “{{ row.target_title }}”.</template>
              <template v-else>“{{ row.title }}” and “{{ row.target_title }}” are the same work.</template> <span class="rt-hint">{{ row.why }}</span></span>
            <span v-if="operator" class="rt-actions">
              <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="answer(row.suggestion_id, 'confirmed')"><Check aria-hidden="true" />Confirm</button>
              <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="answer(row.suggestion_id, 'rejected')"><X aria-hidden="true" />No</button></span>
          </li>
        </ul>
      </section>

      <ol class="pl-plain pl-stack" aria-label="What to do next, in order">
        <li v-for="(row, index) in found.rows" :key="row.id" class="rt-card pl-row" :data-out="row.decision?.action === 'reject'">
          <span class="pl-place" aria-hidden="true">{{ index + 1 }}</span>
          <div class="pl-grow">
            <h3 class="pl-title">{{ row.title }}</h3>
            <p class="pl-tags">
              <span class="rt-tag">{{ SOURCES[row.source] }}<template v-if="row.source !== 'request' && row.origin">: {{ row.origin }}</template></span>
              <a v-if="row.jira_url" class="rt-tag" :href="row.jira_url" target="_blank" rel="noopener noreferrer">{{ row.jira_key }}</a>
              <span v-else-if="row.jira_key" class="rt-tag">{{ row.jira_key }}</span>
              <span v-if="row.decision" class="rt-tag" :data-tone="row.decision.action === 'accept' ? 'ok' : 'warn'">{{ ACTIONS[row.decision.action] }} by {{ row.decision.actor }}</span>
              <span v-if="row.moved" class="rt-tag" data-tone="warn">Moved, was {{ row.computed_position }}</span>
              <span v-if="fitSentence(row, found.capacity_days)" class="rt-tag" :data-tone="row.fit === 'fits' ? 'ok' : undefined">{{ fitSentence(row, found.capacity_days) }}</span>
            </p>
            <p v-if="row.waits" class="rt-note rt-m0" data-tone="warn"><Info aria-hidden="true" /><span>Can't start yet. {{ row.waits }}</span></p>
            <p v-if="row.note?.why" class="pl-text"><span class="rt-kind" data-kind="ai">AI</span> {{ row.note.why }}</p>
            <p v-if="row.decision?.reason" class="pl-text">Reason: {{ row.decision.reason }}</p>
            <details>
              <summary>Score and details</summary>
              <table class="pl-table"><caption class="sr-only">How the score of {{ row.title }} was made</caption>
                <tbody><tr v-for="part in row.parts" :key="part.part"><th scope="row">{{ PARTS[part.part] }}</th><td class="pl-num">{{ part.points }}</td><td>{{ part.reason }}</td></tr></tbody></table>
              <p v-if="row.detail" class="pl-text pl-prose">{{ row.detail }}</p>
              <p v-if="row.owner" class="rt-hint">Owner in the roadmap: {{ row.owner }}</p>
              <p v-if="row.merged.length" class="rt-hint">Counted together with: {{ row.merged.map((other) => `${other.title} (${SOURCES[other.source]})`).join(', ') }}</p>
              <template v-for="[label, lines] in [['Risks', row.note?.risks], ['Find out first', row.note?.missing]] as const" :key="label">
                <div v-if="lines?.length"><h4 class="pl-sub">{{ label }} <span class="rt-kind" data-kind="ai">AI</span></h4><ul class="pl-list"><li v-for="line in lines" :key="line">{{ line }}</li></ul></div></template>
            </details>
            <form v-if="asking.id === row.id" class="pl-form" @submit.prevent="submit(row)">
              <label v-if="asking.action === 'move'" class="cq-field">Place it before
                <select v-model="asking.before" class="cq-input"><option v-for="other in found.rows.filter((one) => one.id !== row.id)" :key="other.id" :value="other.id">{{ other.title }}</option>
                  <option value="">At the end of the list</option></select></label>
              <label class="cq-field pl-grow">Why?<input v-model.trim="asking.reason" class="cq-input" maxlength="1000" required /></label>
              <button type="submit" class="rt-btn rt-btn-sm" :disabled="busy || !asking.reason">{{ asking.action === 'move' ? 'Move' : 'Reject' }}</button>
              <p v-if="asking.action === 'move'" class="rt-hint pl-wide">This changes this list only. A new list starts from the computed order.</p>
            </form>
          </div>
          <div class="pl-side">
            <span class="pl-score" :title="'Sum of the five parts'">{{ row.score }}<span class="sr-only"> points</span></span>
            <span v-if="operator" class="rt-actions">
              <template v-if="!row.decision">
                <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Accept ${row.title}`" @click="decide(row.id, 'accept')"><Check aria-hidden="true" />Accept</button>
                <button type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Reject ${row.title}`" @click="ask(row, 'reject')"><X aria-hidden="true" />Reject</button></template>
              <button v-else type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Undo the decision on ${row.title}`" @click="decide(row.id, 'reopen')"><Undo2 aria-hidden="true" />Undo</button>
              <button v-if="found.rows.length > 1" type="button" class="rt-btn rt-btn-sm" :disabled="busy" :aria-label="`Move ${row.title}`" @click="ask(row, 'move')"><ArrowUp aria-hidden="true" />Move</button>
            </span>
          </div>
        </li>
      </ol>
      <p v-if="found.total > found.rows.length" class="rt-hint">The first {{ found.rows.length }} of {{ found.total }} tasks are shown.</p>

      <details v-if="earlier.length" class="rt-card"><summary>{{ plural(earlier.length, 'task') }} rejected before</summary>
        <ul class="pl-plain"><li v-for="row in earlier" :key="row.id" class="pl-line">
          <span class="pl-grow">{{ row.title }} <span class="rt-hint">{{ row.reason }} ({{ row.actor }}, {{ day(row.at) }})</span></span>
          <button v-if="operator" type="button" class="rt-btn rt-btn-sm" :disabled="busy" @click="decide(row.id, 'reopen')"><RotateCcw aria-hidden="true" />Reopen</button></li></ul></details>
    </template>
  </div>
</template>
