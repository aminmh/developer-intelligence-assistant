<script setup lang="ts">
// Planning: what the project picked in the header should do next. Contract: .archcore/planning/planning.spec.md.
import { AlertTriangle, ClipboardList, History, Info, ListOrdered, Map as MapIcon, Scale, UserCheck, Users } from 'lucide-vue-next';
import { computed, onUnmounted, ref, watch } from 'vue';
import { useModules } from '../composables/useModules';
import { useProjectScope } from '../composables/useProjectScope';
import { useUrlTab } from '../composables/useUrlTab';
import PlanAssign from './planning/PlanAssign.vue';
import PlanDecisions from './planning/PlanDecisions.vue';
import PlanInputs from './planning/PlanInputs.vue';
import PlanMeasures from './planning/PlanMeasures.vue';
import PlanMine from './planning/PlanMine.vue';
import PlanRecommendation from './planning/PlanRecommendation.vue';
import PlanRoadmap from './planning/PlanRoadmap.vue';
import { planningCall } from './planning/planningCall';
import { canOperate, messageOf, type Overview } from './planning/planningView';

const TABS = ['recommendation', 'mine', 'assign', 'roadmap', 'inputs', 'decisions', 'measures'] as const;
type Tab = (typeof TABS)[number];
const tabs = [{ id: 'recommendation' as Tab, label: 'Recommendation', icon: ListOrdered }, { id: 'mine' as Tab, label: 'My work', icon: UserCheck },
  { id: 'assign' as Tab, label: 'Assign', icon: Users }, { id: 'roadmap' as Tab, label: 'Roadmap', icon: MapIcon },
  { id: 'inputs' as Tab, label: 'Inputs', icon: ClipboardList }, { id: 'decisions' as Tab, label: 'Decisions', icon: History },
  { id: 'measures' as Tab, label: 'Measures', icon: Scale }];
const POLL_MS = 3_000;

const active = useUrlTab<Tab>({ values: TABS, fallback: 'recommendation' });
const scope = useProjectScope();
const projectId = computed(() => scope.projectId.value || '');
const call = computed(() => planningCall(projectId.value));
const overview = ref<Overview | null>(null);
const modules = useModules();
const measures = computed(() => planningCall(projectId.value, 'developer-measures'));
const measurable = computed(() => overview.value?.role === 'admin' && modules.on('developer-measures'));
const shown = computed(() => tabs.filter((tab) => (tab.id === 'assign' ? overview.value && canOperate(overview.value.role) : tab.id !== 'measures' || measurable.value) && modules.shown(`planning/${tab.id}`)));
watch(() => modules.shown(`planning/${active.value}`), (ok) => { if (!ok) active.value = 'recommendation'; }, { immediate: true });
/** What every member is told while people are measured. */
const notice = ref<string[]>([]);
async function readNotice() {
  const project = projectId.value;
  notice.value = [];
  if (!project || !modules.on('developer-measures')) return;
  try { const found = await measures.value<{ measures: string[] }>('/notice'); if (project === projectId.value) notice.value = found.measures ?? []; } catch { /* the page works without it */ }
}
watch([projectId, () => modules.on('developer-measures')], () => void readNotice(), { immediate: true });
const error = ref('');
let timer: ReturnType<typeof setTimeout> | undefined;
let latest = 0;

async function load() {
  clearTimeout(timer);
  if (!projectId.value) return;
  const mine = ++latest;
  try {
    const found = await call.value<Overview>('');
    if (mine !== latest) return;  // the project changed, or a newer answer is on its way
    overview.value = found; error.value = '';
  } catch (cause) { if (mine === latest) error.value = messageOf(cause); }
  if (mine === latest && (overview.value?.running || overview.value?.jira?.syncing)) timer = setTimeout(load, POLL_MS);
}
watch(projectId, () => { overview.value = null; error.value = ''; void load(); }, { immediate: true });
onUnmounted(() => { latest += 1; clearTimeout(timer); });
</script>

<template>
  <section class="rt-page" aria-label="Planning"><div class="rt-wrap">
    <p v-if="!projectId" class="rt-hint">Pick a project in the header to plan its next work.</p>
    <template v-else>
      <nav class="cq-tabs pl-tabs" role="tablist" aria-label="Planning sections"><button v-for="tab in shown" :id="`planning-${tab.id}-tab`" :key="tab.id" type="button" role="tab"
        :aria-selected="active === tab.id" aria-controls="planning-panel" @click="active = tab.id"><component :is="tab.icon" aria-hidden="true" />{{ tab.label }}</button></nav>
      <details v-if="notice.length" class="rt-note pl-notice"><summary><Info aria-hidden="true" />This project measures how each developer's work turns out. What is measured?</summary>
        <ul class="pl-list"><li v-for="text in notice" :key="text">{{ text }}</li></ul><p class="pl-text">Only admins of this project can see the figures, and DIA logs every look. They don't influence which tasks are suggested to you. Ask a project admin about your figures, or to correct a wrong one.</p></details>
      <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span class="rt-banner-text">{{ error }}</span><button type="button" class="rt-btn rt-btn-sm" @click="load">Try again</button></p>
      <p v-if="!overview && !error" class="rt-hint" role="status">Loading the plan…</p>
      <div v-if="overview" id="planning-panel" :key="projectId" role="tabpanel" :aria-labelledby="`planning-${active}-tab`">
        <PlanRecommendation v-if="active === 'recommendation'" :overview="overview" :call="call" @reload="load" @open="active = $event as Tab" />
        <PlanMine v-else-if="active === 'mine'" :overview="overview" :call="call" />
        <PlanAssign v-else-if="active === 'assign' && canOperate(overview.role)" :overview="overview" :call="call" />
        <PlanRoadmap v-else-if="active === 'roadmap'" :overview="overview" :call="call" :read-only="!modules.shown('planning/roadmap-changes')" @reload="load" />
        <PlanInputs v-else-if="active === 'inputs'" :overview="overview" :call="call" @reload="load" />
        <PlanDecisions v-else-if="active === 'decisions'" :call="call" />
        <PlanMeasures v-else-if="active === 'measures' && measurable" :call="measures" />
        <p v-else-if="active === 'measures'" class="rt-hint">There is nothing to show here.</p>
        <p v-else class="rt-hint">Only operators of this project can assign tasks.</p>
      </div>
    </template>
  </div></section>
</template>

<!-- Shared by the panels in components/planning. -->
<style>
.pl-tabs { align-self: flex-start; }
.pl-notice { display: block; }
.pl-notice summary { cursor: pointer; }
.pl-notice summary svg { display: inline; width: 0.875rem; height: 0.875rem; margin-right: 0.375rem; vertical-align: -0.125em; }
.pl-stack { display: flex; flex-direction: column; gap: 0.75rem; }
.pl-grow { flex: 1 1 12rem; min-width: 0; overflow-wrap: anywhere; }
.pl-plain { margin: 0; padding: 0; list-style: none; }
.pl-list { margin: 0.25rem 0 0; padding-left: 1.1rem; list-style: disc; font-size: 0.8125rem; line-height: 1.55; }
.pl-line { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; padding: 0.625rem 0; border-top: 1px solid var(--shell-line); font-size: 0.8125rem; }
.pl-line:first-child { border-top: 0; }
.pl-row { display: grid; grid-template-columns: 1.75rem minmax(0, 1fr) auto; gap: 0.75rem; }
.pl-stack .rt-note > span { flex: 1 1 0; min-width: 0; }
@media (max-width: 760px) { .pl-row .pl-side { grid-column: 2; flex-direction: row; flex-wrap: wrap; justify-content: space-between; align-items: center; } }
.pl-place { font-family: var(--font-mono); font-size: 1.125rem; color: var(--shell-text-3); text-align: right; }
.pl-side { display: flex; flex-direction: column; align-items: flex-end; gap: 0.5rem; }
.pl-score { font-family: var(--font-mono); font-size: 1.125rem; font-weight: 600; }
.pl-title { margin: 0; font-size: 0.90625rem; font-weight: 600; }
.pl-sub { margin: 0.625rem 0 0; font-size: 0.78125rem; font-weight: 600; }
.pl-tags { display: flex; flex-wrap: wrap; gap: 0.375rem; margin: 0.375rem 0; }
.pl-tags .rt-tag { height: auto; white-space: normal; overflow-wrap: anywhere; }
.pl-text { margin: 0.375rem 0 0; font-size: 0.8125rem; line-height: 1.55; color: var(--shell-text-2); }
.pl-prose { white-space: pre-line; }
.pl-row details summary, .pl-stack > details > summary, .pl-items summary { margin-top: 0.375rem; font-size: 0.75rem; color: rgb(var(--shell-grad-a-rgb)); cursor: pointer; }
.app-shell[data-theme="light"] :is(.pl-row, .pl-stack, .pl-items) summary { color: #0e7490; }
.pl-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.625rem; margin: 0.75rem 0; }
.pl-form > .rt-btn { height: 2.25rem; }
.pl-wide { flex-basis: 100%; margin: 0; }
.pl-short { max-width: 20rem; }
.pl-pick { width: auto; max-width: 11rem; }
.cq-input.pl-tiny { width: 5.5rem; }
.pl-scroll { max-height: 34rem; overflow: auto; margin-top: 0.625rem; }
.pl-table { border-collapse: collapse; margin-top: 0.5rem; font-size: 0.8125rem; }
.pl-table th, .pl-table td { padding: 0.375rem 0.625rem 0.375rem 0; text-align: left; vertical-align: top; }
.pl-table th { font-weight: 500; color: var(--shell-text-3); white-space: nowrap; }
.pl-table .pl-num { font-family: var(--font-mono); text-align: right; }
.pl-items { width: 100%; margin-top: 0; }
.pl-items td { min-width: 5rem; border-top: 1px solid var(--shell-line); overflow-wrap: anywhere; }
.pl-items td:first-child:has(input[type="checkbox"]) { min-width: 0; }
[data-out="true"] { opacity: 0.6; }
.pl-columns { display: grid; grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr)); gap: 0.625rem; margin-top: 0.5rem; }
.pl-drop { display: grid; gap: 0.25rem; padding: 1.25rem; border: 1.5px dashed var(--shell-line-strong); border-radius: 0.875rem; font-size: 0.8125rem; text-align: center; cursor: pointer; }
.pl-drop:hover, .pl-drop:focus-within { border-color: rgb(var(--shell-grad-a-rgb) / 0.6); }
</style>
