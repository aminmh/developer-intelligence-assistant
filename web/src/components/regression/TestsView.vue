<script setup lang="ts">
/**
 * The Tests tab: where to test first on this revision, the tests a change weakened, and the reports that show whether
 * the tests hold. The comparison itself is part of the regression check, which the release gate reads too
 * (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md).
 */
import { computed } from 'vue';
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import CheckPicker from './CheckPicker.vue';
import TestChanges from './TestChanges.vue';
import TestPriorities from './TestPriorities.vue';
import VerificationPanel from './VerificationPanel.vue';
import { shortRevision } from './regressionView';
import { useRevisionChecks, type CheckHead } from './useRevisionChecks';

const props = defineProps<{ projectId: string; candidateRevisionId: string; revisions: ProjectRevision[]; preferredCheckId?: string }>();
const emit = defineEmits<{ askAgent: [prompt: string] }>();
const { base, bases, busy, current, error, loaded, open, pairChecks, running, start } = useRevisionChecks<CheckHead>(props);
const done = computed(() => (current.value?.state === 'done' ? current.value : null));
</script>

<template>
  <section class="rounded-2xl border border-slate-800 bg-slate-900/65 p-5 sm:p-6" aria-label="Tests">
    <h3 class="text-lg font-semibold">Tests</h3>
    <p class="mt-1 text-xs text-slate-500">
      What to test first, whether a change weakened its tests, and what your own test runs show. The app reads code and reports only;
      it never runs your tests.
    </p>

    <TestPriorities :project-id="projectId" :revision-id="candidateRevisionId" @ask-agent="(prompt: string) => emit('askAgent', prompt)" />

    <h4 class="mt-6 text-base font-semibold">Tests in a change</h4>
    <p class="mt-1 text-xs text-slate-500">
      Compares the tests of the selected revision with a base revision. This is part of the regression check, so starting it here
      also fills the Regression check tab.
    </p>
    <CheckPicker v-model:base="base" :bases="bases" :checks="pairChecks" :current-id="current?.check_id" :busy="busy"
                 :disabled="!candidateRevisionId || running" action="Start a regression check" @start="start" @open="open" />
    <p v-if="error" class="mt-3 text-sm text-rose-300" role="alert">{{ error }}</p>

    <p v-if="running" class="mt-4 text-sm text-slate-300" role="status">Comparing revisions and their tests…</p>
    <p v-else-if="current?.state === 'failed'" class="mt-4 text-sm text-rose-300" role="alert">The check failed: {{ current.error }}</p>
    <p v-else-if="loaded && !pairChecks.length && !error" class="mt-4 text-sm text-slate-400">
      No regression check compares this revision with a base yet. Choose a base and start one to see weakened tests and upload test reports.
    </p>

    <template v-if="done">
      <p class="mt-4 font-mono text-xs text-slate-500">base {{ shortRevision(done.base_revision_id) }} → candidate {{ shortRevision(done.candidate_revision_id) }} · {{ new Date(done.created_at).toLocaleString() }}</p>
      <TestChanges :project-id="projectId" :check-id="done.check_id" />
      <VerificationPanel :project-id="projectId" :check-id="done.check_id" />
    </template>
  </section>
</template>
