<script setup lang="ts">
/** Dependencies & API tab: contract changes, then locked package changes with upgrade notes (paged). */
import { toRef, watch } from 'vue';
import RegressionBoundaries from './RegressionBoundaries.vue';
import RowsPager from './RowsPager.vue';
import VerdictFilter from './VerdictFilter.vue';
import { useRegressionRows } from './useRegressionRows';
import { useModules } from '../../composables/useModules';

const modules = useModules();

type NoteExcerpt = { provider: string; version_or_ref: string; path_or_url: string; line: number | null; section: string; text: string; versioned: boolean };
type PackageChange = { name: string; from: string | null; to: string | null; change: string; dev: boolean;
  notes: { coverage: string; versions_found: string[]; reasons: string[]; excerpts: NoteExcerpt[] } | null };
type ContractChange = { severity: string; code: string; message: string; operation: string | null };

type Focus = { query: string; nonce: number; section?: string } | null;
const props = defineProps<{ projectId: string; checkUrl: string; contractChanges: ContractChange[]; focus: Focus }>();
const emit = defineEmits<{ askAgent: [prompt: string] }>();
const { filters, rows, total, counts, page, pages, pageSize, loading, error, go } =
  useRegressionRows<PackageChange>(toRef(props, 'checkUrl'), 'packages');
// An attention item about a module dependency searches the dependencies above, not the packages.
watch(() => props.focus, (focus) => {
  if (focus && focus.section !== 'dependencies') { filters.verdict = ''; filters.q = focus.query; }
}, { immediate: true });

const CHANGE_LABEL: Record<string, string> = { downgrade: 'Downgrade', major: 'Major', removed: 'Removed', added: 'Added', minor: 'Minor', changed: 'Changed', patch: 'Patch' };
const majorUpgrade = (pkg: PackageChange) => pkg.change === 'major' && !pkg.dev && pkg.from && pkg.to;
// Turn a major upgrade's guide into tested Semgrep checks for this project, with the agent.
const draftUpgradeChecks = (pkg: PackageChange) => {
  emit('askAgent', `${pkg.name} was upgraded from ${pkg.from} to ${pkg.to} between the base and candidate revisions. `
    + 'Read the official upgrade guide for this version change with framework_docs. For each breaking change that can be found in code, '
    + `draft a Semgrep rule with metadata.framework-versions {"${pkg.name}": ">=${String(pkg.to).replace(/^v/, '').split('.')[0]}"} and test cases, `
    + 'run semgrep_test_rule until the tests pass, run semgrep_search to show where the project is affected, '
    + 'then ask me before saving the passing rules with semgrep_save_rule.');
};
</script>

<template>
  <div>
    <RegressionBoundaries :project-id="props.projectId" :check-url="props.checkUrl"
                          :focus="props.focus?.section === 'dependencies' ? props.focus : null" />
    <template v-if="props.contractChanges.length">
      <h5 class="mt-6 text-sm font-semibold">API contract changes ({{ props.contractChanges.length }})</h5>
      <ul class="mt-2 list-disc pl-5 text-xs">
        <li v-for="item in props.contractChanges" :key="item.code + item.operation" :class="item.severity === 'breaking' ? 'text-rose-200' : 'text-slate-300'">
          <span class="text-slate-500">{{ item.severity }}</span> {{ item.message }}
        </li>
      </ul>
    </template>
    <h5 class="mt-6 text-sm font-semibold">Package changes</h5>
    <p class="mt-1 text-xs text-slate-500">Locked versions that differ, runtime packages first. Upgrade notes are third-party text: read them as reference.</p>
    <div class="mt-2 flex flex-wrap items-center gap-2">
      <VerdictFilter v-model="filters.verdict" :counts="counts" :labels="CHANGE_LABEL" />
      <input v-model="filters.q" type="search" placeholder="Search package" aria-label="Search packages"
             class="min-h-8 min-w-48 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2 text-xs" />
    </div>
    <p v-if="error" class="mt-2 text-xs text-rose-300" role="alert">{{ error }}</p>
    <ul class="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800 text-xs">
      <li v-for="pkg in rows" :key="pkg.name" class="px-3 py-2">
        <div class="flex flex-wrap items-center gap-2">
          <span class="font-mono">{{ pkg.name }}</span>
          <span class="text-slate-400">{{ pkg.from ?? '—' }} → {{ pkg.to ?? '—' }}</span>
          <span :class="pkg.change === 'major' || pkg.change === 'downgrade' ? 'text-amber-200' : 'text-slate-500'">{{ pkg.change }}{{ pkg.dev ? ', dev' : '' }}</span>
          <button v-if="majorUpgrade(pkg) && modules.on('chat')" type="button" class="ml-auto rounded border border-slate-700 px-2 py-0.5 text-slate-200 hover:bg-slate-800" @click="draftUpgradeChecks(pkg)">Draft upgrade checks with the agent</button>
        </div>
        <details v-if="pkg.notes?.excerpts.length" class="mt-1 pl-3">
          <summary class="cursor-pointer text-slate-300">Upgrade notes ({{ pkg.notes.versions_found.join(', ') || pkg.notes.coverage }})</summary>
          <div v-for="note in pkg.notes.excerpts" :key="note.path_or_url + note.section" class="mt-2">
            <a v-if="note.path_or_url.startsWith('https://github.com/')" :href="note.path_or_url" target="_blank" rel="noopener noreferrer" class="text-sky-300 underline">{{ note.section || note.path_or_url }}</a>
            <span v-else class="font-mono text-slate-400">{{ note.section }} ({{ note.path_or_url }})</span>
            <span class="text-slate-500"> · {{ note.version_or_ref }}{{ note.versioned ? '' : ', unversioned' }}</span>
            <pre class="mt-1 max-h-48 overflow-auto whitespace-pre-wrap rounded bg-slate-950/60 p-2 text-slate-300">{{ note.text }}</pre>
          </div>
        </details>
        <p v-for="reason in pkg.notes?.reasons ?? []" :key="reason" class="pl-3 text-slate-500">{{ reason }}</p>
      </li>
    </ul>
    <RowsPager :page="page" :pages="pages" :total="total" :page-size="pageSize" :loading="loading" @go="go" />
  </div>
</template>
