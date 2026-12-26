<script setup lang="ts">
/**
 * Where to test first on one revision (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md, clauses 1-6):
 * routes, pages and files ranked by change frequency, complexity, Sentry errors and missing tests. Loaded on open,
 * because it reads the revision's source and history.
 */
import { ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { useModules } from '../../composables/useModules';

const modules = useModules();

type Row = { rank: number; kind: 'route' | 'page'; method: string; path: string; file: string; priority: number; risk: number;
  reasons: string[]; tested_by: string[] };
type FileRow = { file: string; risk: number; complexity: number; most_complex: string | null; commits: number; events: number };
type Priorities = { routes: Row[]; pages: Row[]; files: FileRow[]; notes: string[]; factors: Record<string, boolean>;
  counts: { routes: number; untested_routes: number; pages: number } };

const props = defineProps<{ projectId: string; revisionId: string }>();
const emit = defineEmits<{ askAgent: [prompt: string] }>();
const data = ref<Priorities | null>(null);
const loading = ref(false);
const error = ref('');
const opened = ref(false);
const limit = ref(15);

async function load() {
  if (!props.projectId || !props.revisionId) return;
  loading.value = true; error.value = '';
  try {
    const response = await makeRequest(`/api/regression/projects/${encodeURIComponent(props.projectId)}/test-priorities?revision_id=${encodeURIComponent(props.revisionId)}`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Test priorities are unavailable.');
    data.value = body as Priorities;
  } catch (cause: any) { error.value = cause.message; } finally { loading.value = false; }
}
function toggle(event: Event) {
  opened.value = (event.target as HTMLDetailsElement).open;
  if (opened.value && !data.value && !loading.value) void load();
}
const characterize = (row: Row) => emit('askAgent',
  `Help me put a characterization test around ${row.method} ${row.path} (handler in ${row.file}) before I change it. `
  + `It ranks high because: ${row.reasons.join('; ')}. Start a regression check or propose probes for this route, `
  + 'and tell me which data the base version needs.');
watch(() => [props.projectId, props.revisionId], () => { data.value = null; if (opened.value) void load(); });
</script>

<template>
  <details class="mt-4 rounded-xl border border-slate-800 p-4" aria-label="Where to test first" @toggle="toggle">
    <summary class="cursor-pointer text-sm font-semibold">Where to test first on this revision</summary>
    <p class="mt-2 text-xs text-slate-500">
      Routes and pages ranked by how often their code changed, how complex it is, Sentry errors, and whether any test reaches them.
      Untested code ranks first; each row says why.
    </p>
    <p v-if="loading" class="mt-3 text-xs text-slate-400">Reading the revision…</p>
    <p v-if="error" class="mt-3 text-xs text-rose-300">{{ error }}</p>
    <template v-if="data">
      <ul v-if="data.notes.length" class="mt-3 list-disc pl-5 text-xs text-amber-200">
        <li v-for="note in data.notes" :key="note">{{ note }}</li>
      </ul>
      <p class="mt-3 text-xs text-slate-400">
        {{ data.counts.untested_routes }} of {{ data.counts.routes }} routes have no test that reaches them<span v-if="data.counts.pages">; {{ data.counts.pages }} pages</span>.
      </p>
      <div v-if="data.routes.length || data.pages.length" class="mt-3 overflow-x-auto">
        <table class="w-full min-w-[36rem] text-left text-xs">
          <thead class="text-slate-500"><tr><th class="py-1 pr-2">#</th><th class="pr-2">Route or page</th><th class="pr-2">Priority</th><th>Why</th><th></th></tr></thead>
          <tbody>
            <tr v-for="row in [...data.routes, ...data.pages].sort((a, b) => b.priority - a.priority).slice(0, limit)" :key="row.method + row.path" class="border-t border-slate-800 align-top">
              <td class="py-1 pr-2 text-slate-500">{{ row.rank }}</td>
              <td class="pr-2"><span class="font-mono">{{ row.method }} {{ row.path }}</span><div class="text-slate-500">{{ row.file }}</div></td>
              <td class="pr-2">{{ row.priority }}</td>
              <td class="text-slate-300">{{ row.reasons.join('; ') }}</td>
              <td><button v-if="row.kind === 'route' && modules.on('chat')" type="button" class="rounded border border-slate-700 px-2 py-1" @click="characterize(row)">Ask agent</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <button v-if="data.routes.length + data.pages.length > limit" type="button" class="mt-2 text-xs text-sky-300" @click="limit += 25">Show more</button>
      <template v-if="data.files.length">
        <h5 class="mt-4 text-xs font-semibold">Risky code no route reaches</h5>
        <p class="text-xs text-slate-500">Jobs, commands and services: characterize them with symbol tests.</p>
        <ul class="mt-1 space-y-1 text-xs">
          <li v-for="row in data.files.slice(0, 10)" :key="row.file"><span class="font-mono">{{ row.file }}</span> — risk {{ row.risk }}, complexity {{ row.complexity }}<span v-if="row.most_complex"> (max in {{ row.most_complex }})</span>, {{ row.commits }} commits<span v-if="row.events">, {{ row.events }} Sentry events</span></li>
        </ul>
      </template>
    </template>
  </details>
</template>
