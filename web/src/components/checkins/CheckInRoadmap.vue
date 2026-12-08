<script setup lang="ts">
// The project roadmap: plan tasks saved as cards that developers move across To do, In progress and Done and whose
// steps they tick off. The evidence never moves a card; it marks a done card verified or still seen in Sentry.
// Contract: .archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md.
import { AlertTriangle, ArrowLeft, ArrowRight, ExternalLink, KanbanSquare, Trash2 } from 'lucide-vue-next';
import { computed, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { compact, otherEvidence, type EvidenceSummary } from './planExport';

const props = defineProps<{ projectId: string }>();
const emit = defineEmits<{ (event: 'plan'): void }>();

type Column = 'todo' | 'in_progress' | 'done';
type Card = {
  card_id: string; title: string; why: string; band: string; effort: string; expected_outcome: string; owner_sub: string | null;
  column: Column; steps: { text: string; done: boolean }[]; evidence_ids: string[]; done_at: string | null;
  verification: 'verified' | 'still_seen' | 'looks_fixed' | 'open'; evidence_summary?: EvidenceSummary;
};
type Progress = { cards: number; todo: number; in_progress: number; done: number; verified: number; steps: number; steps_done: number; percent: number };
type RoadmapResponse = { roadmap: { roadmap_id: string; created_at: string; updated_at: string } | null; cards?: Card[]; progress?: Progress };

const COLUMNS: { key: Column; label: string }[] = [
  { key: 'todo', label: 'To do' }, { key: 'in_progress', label: 'In progress' }, { key: 'done', label: 'Done' }];
const BAND_TONES: Record<string, string> = { P0: 'bad', P1: 'warn' };
const VERIFICATION: Record<string, { label: string; tone?: string; hint: string }> = {
  verified: { label: 'Verified', tone: 'good', hint: 'Every issue this card cites is resolved.' },
  still_seen: { label: 'Still seen', tone: 'bad', hint: 'Marked done, but some of its issues are still happening.' },
  looks_fixed: { label: 'Looks fixed', tone: 'good', hint: 'Its issues are resolved; move it to Done when the work is finished.' },
};

const data = ref<RoadmapResponse | null>(null);
const loading = ref(false);
const error = ref('');
const dragging = ref('');
const confirmRemove = ref('');

const base = computed(() => `/api/runtime/projects/${encodeURIComponent(props.projectId)}/checkins/roadmap`);
const columns = computed(() => COLUMNS.map((column) => ({ ...column, cards: (data.value?.cards ?? []).filter((card) => card.column === column.key) })));
const progress = computed(() => data.value?.progress);
const detail = (body: any, fallback: string) => (typeof body?.detail === 'string' ? body.detail : fallback);
const stepsDone = (card: Card) => card.steps.filter((step) => step.done).length;

async function load() {
  loading.value = true;
  try {
    const response = await makeRequest(base.value);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detail(body, 'The roadmap is unavailable.'); return; }
    data.value = body as RoadmapResponse;
    error.value = '';
  } catch { error.value = 'The roadmap is unavailable.'; }
  finally { loading.value = false; }
}

/** Send one change; the answer is the whole board, so every card and the progress stay in step. */
async function change(card: Card, body: Record<string, unknown>, method: 'PUT' | 'DELETE' = 'PUT') {
  error.value = '';
  try {
    const response = await makeRequest(`${base.value}/cards/${card.card_id}`, method === 'PUT'
      ? { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { method });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = detail(answer, 'The card could not be updated.'); return; }
    data.value = answer as RoadmapResponse;
  } catch { error.value = 'The card could not be updated.'; }
}

const move = (card: Card, column: Column, before: string | null = null) => change(card, { column, before });
const step = (card: Card, index: number, done: boolean) => change(card, { step: index, done });
const remove = async (card: Card) => { confirmRemove.value = ''; await change(card, {}, 'DELETE'); };
const neighbour = (column: Column, offset: number) => COLUMNS[COLUMNS.findIndex((c) => c.key === column) + offset]?.key;

function drop(column: Column, before: string | null) {
  const card = data.value?.cards?.find((row) => row.card_id === dragging.value);
  dragging.value = '';
  if (card && (card.column !== column || before !== card.card_id)) void move(card, column, before);
}

watch(() => props.projectId, () => { data.value = null; void load(); }, { immediate: true });
</script>

<template>
  <div class="ci-roadmap" aria-labelledby="ci-roadmap-title">
    <div class="ci-roadmap-head">
      <h3 id="ci-roadmap-title" class="ci-day-title"><KanbanSquare aria-hidden="true" />Roadmap</h3>
      <span v-if="progress?.cards" class="rt-hint rt-m0">{{ progress.done }} of {{ progress.cards }} done ({{ progress.percent }}%)
        · {{ progress.verified }} verified by evidence · {{ progress.steps_done }} of {{ progress.steps }} steps ticked</span>
    </div>
    <div v-if="progress?.cards" class="ci-plan-bar" role="progressbar" :aria-valuenow="progress.percent" aria-valuemin="0" aria-valuemax="100"
      :aria-label="`${progress.percent}% of roadmap cards done`"><span :style="{ width: `${progress.percent}%` }" /></div>

    <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
    <p v-if="loading && !data" class="rt-hint">Loading the roadmap…</p>
    <p v-else-if="data && !data.roadmap" class="rt-hint">No roadmap yet. Write a plan, then choose
      <button type="button" class="rt-link ci-link" @click="emit('plan')">Save as roadmap</button> to track its tasks here.</p>

    <div v-if="data?.roadmap" class="ci-board">
      <section v-for="column in columns" :key="column.key" class="ci-column" :data-column="column.key" :aria-labelledby="`ci-col-${column.key}`"
        @dragover.prevent @drop.prevent="drop(column.key, null)">
        <h4 :id="`ci-col-${column.key}`" class="ci-column-title">{{ column.label }} <span class="rt-hint rt-m0">{{ column.cards.length }}</span></h4>
        <p v-if="!column.cards.length" class="rt-hint rt-m0 ci-column-empty">Drop a card here</p>
        <article v-for="card in column.cards" :key="card.card_id" class="ci-card" :data-verification="card.verification" draggable="true"
          :aria-grabbed="dragging === card.card_id" @dragstart="dragging = card.card_id" @dragend="dragging = ''"
          @dragover.prevent @drop.prevent.stop="drop(column.key, card.card_id)">
          <header class="ci-card-head">
            <span class="rt-tag" :data-tone="BAND_TONES[card.band]">{{ card.band }}</span>
            <h5 class="ci-card-title">{{ card.title }}</h5>
          </header>
          <p class="rt-hint rt-m0 ci-card-meta"><span class="ci-effort" :data-effort="card.effort">Effort {{ card.effort }}</span>
            {{ card.owner_sub || 'Unassigned' }}<template v-if="card.steps.length">
            · {{ stepsDone(card) }}/{{ card.steps.length }} steps</template></p>
          <p v-if="VERIFICATION[card.verification]" class="ci-card-verify" :title="VERIFICATION[card.verification].hint">
            <span class="rt-tag" :data-tone="VERIFICATION[card.verification].tone">{{ VERIFICATION[card.verification].label }}</span>
            <span class="rt-hint rt-m0">{{ VERIFICATION[card.verification].hint }}</span></p>
          <details class="ci-card-details">
            <summary>Details and steps</summary>
            <p v-if="card.why" class="rt-m0">{{ card.why }}</p>
            <ul v-if="card.steps.length" class="ci-card-steps" aria-label="Steps">
              <li v-for="(item, index) in card.steps" :key="index">
                <label><input type="checkbox" :checked="item.done" @change="step(card, index, ($event.target as HTMLInputElement).checked)" />
                  <span :data-done="item.done">{{ item.text }}</span></label>
              </li>
            </ul>
            <p v-if="card.expected_outcome" class="rt-hint rt-m0">Done when: {{ card.expected_outcome }}</p>
          </details>
          <p v-if="card.evidence_summary?.total" class="ci-card-evidence">
            <template v-if="card.evidence_summary.sentry">
              <a v-if="card.evidence_summary.sentry.url" :href="card.evidence_summary.sentry.url" target="_blank" rel="noopener noreferrer">
                {{ card.evidence_summary.sentry.issues }} Sentry issue{{ card.evidence_summary.sentry.issues === 1 ? '' : 's' }} ·
                {{ compact(card.evidence_summary.sentry.events) }} events<ExternalLink aria-hidden="true" /></a>
              <span v-else>{{ card.evidence_summary.sentry.issues }} Sentry issues</span>
            </template>
            <span v-if="otherEvidence(card.evidence_summary)">{{ otherEvidence(card.evidence_summary) }}</span>
          </p>
          <div class="ci-card-actions">
            <button v-if="neighbour(card.column, -1)" type="button" class="rt-btn rt-btn-sm"
              :aria-label="`Move to ${COLUMNS.find((c) => c.key === neighbour(card.column, -1))?.label}`"
              @click="move(card, neighbour(card.column, -1)!)"><ArrowLeft aria-hidden="true" /></button>
            <button v-if="neighbour(card.column, 1)" type="button" class="rt-btn rt-btn-sm"
              @click="move(card, neighbour(card.column, 1)!)">{{ COLUMNS.find((c) => c.key === neighbour(card.column, 1))?.label }}<ArrowRight aria-hidden="true" /></button>
            <button v-if="confirmRemove !== card.card_id" type="button" class="rt-btn rt-btn-sm ci-card-remove" aria-label="Remove card"
              @click="confirmRemove = card.card_id"><Trash2 aria-hidden="true" /></button>
            <template v-else>
              <button type="button" class="rt-btn rt-btn-sm" data-variant="danger" @click="remove(card)">Remove</button>
              <button type="button" class="rt-btn rt-btn-sm" @click="confirmRemove = ''">Keep</button>
            </template>
          </div>
        </article>
      </section>
    </div>
  </div>
</template>

<style scoped>
.ci-roadmap { margin-top: .75rem; display: grid; gap: .6rem; }
.ci-roadmap-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: .4rem .8rem; }
.ci-day-title { margin: 0; font-size: .8rem; font-weight: 600; display: flex; align-items: center; gap: .35rem; }
.ci-plan-bar { height: .4rem; border-radius: 999px; background: var(--shell-line); overflow: hidden; }
.ci-plan-bar span { display: block; height: 100%; background: currentColor; }
.ci-link { background: none; border: 0; padding: 0; font: inherit; cursor: pointer; }
.ci-board { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .6rem; align-items: start; }
.ci-column { display: grid; gap: .5rem; align-content: start; min-height: 10rem; padding: .5rem; border: 1px solid var(--shell-line);
  border-radius: .6rem; background: rgb(255 255 255 / .02); }
.ci-column-title { margin: 0; font-size: .82rem; font-weight: 600; display: flex; gap: .4rem; align-items: baseline; }
.ci-column-empty { padding: 1rem 0; text-align: center; }
.ci-card { display: grid; gap: .35rem; padding: .6rem; border: 1px solid var(--shell-line); border-radius: .5rem; font-size: .8rem; cursor: grab;
  background: var(--shell-surface, transparent); }
.ci-card[aria-grabbed="true"] { opacity: .5; }
.ci-card[data-verification="still_seen"] { border-left: 3px solid currentColor; }
.ci-card-head { display: flex; gap: .4rem; align-items: flex-start; }
.ci-card-title { margin: 0; font-size: .82rem; font-weight: 600; line-height: 1.35; overflow-wrap: anywhere; }
.ci-card-verify { margin: 0; display: flex; flex-wrap: wrap; align-items: center; gap: .3rem; }
.ci-card-details summary { cursor: pointer; font-size: .76rem; }
.ci-card-details[open] { display: grid; gap: .35rem; }
.ci-card-steps { margin: .3rem 0 0; padding: 0; list-style: none; display: grid; gap: .25rem; }
.ci-card-steps label { display: flex; gap: .4rem; align-items: flex-start; cursor: pointer; }
.ci-card-steps [data-done="true"] { text-decoration: line-through; opacity: .65; }
.ci-card-evidence { margin: 0; display: flex; flex-wrap: wrap; gap: .2rem .6rem; }
.ci-card-evidence a { display: inline-flex; align-items: center; gap: .25rem; }
.ci-card-actions { display: flex; flex-wrap: wrap; gap: .3rem; }
.ci-card-meta { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; }
.ci-card-steps input { accent-color: currentColor; }
.ci-effort { display: inline-flex; align-items: center; min-height: 1.3rem; padding: 0 .45rem; border: 1px solid; border-radius: .4375rem;
  font-family: var(--font-mono); font-size: .7rem; white-space: nowrap; }
.ci-effort[data-effort="S"] { color: #34d399; border-color: rgb(52 211 153 / .35); background: rgb(52 211 153 / .08); }
.ci-effort[data-effort="M"] { color: #fcd34d; border-color: rgb(251 191 36 / .35); background: rgb(251 191 36 / .08); }
.ci-effort[data-effort="L"] { color: #fb7185; border-color: rgb(251 113 133 / .35); background: rgb(251 113 133 / .08); }
:global(.app-shell[data-theme="light"] .ci-effort[data-effort="S"]) { color: #047857; }
:global(.app-shell[data-theme="light"] .ci-effort[data-effort="M"]) { color: #b45309; }
:global(.app-shell[data-theme="light"] .ci-effort[data-effort="L"]) { color: #be123c; }
.ci-card-remove { margin-left: auto; }
.ci-roadmap svg { width: 1rem; height: 1rem; }
@media (max-width: 48rem) { .ci-board { grid-template-columns: minmax(0, 1fr); } }
</style>
