<script setup lang="ts">
/**
 * The Tests tab: where to test first on this revision, and the regression check of a change, whose report holds the
 * tests the change weakened and the reports that show whether the tests hold
 * (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md,
 * @.archcore/regression/regression-check.spec.md). The two parts belong to two modules, so each can show without the other.
 */
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import { useModules } from '../../composables/useModules';
import ModulePartOff from '../../components/ModulePartOff.vue';
import RegressionCheck from './RegressionCheck.vue';
import TestPriorities from './TestPriorities.vue';

const modules = useModules();
defineProps<{ projectId: string; candidateRevisionId: string; revisions: ProjectRevision[] }>();
const emit = defineEmits<{ askAgent: [prompt: string] }>();
const askAgent = (prompt: string) => emit('askAgent', prompt);
</script>

<template>
  <div class="space-y-5">
    <section class="rounded-2xl border border-slate-800 bg-slate-900/65 p-5 sm:p-6" aria-label="Tests">
      <h3 class="text-lg font-semibold">Tests</h3>
      <p class="mt-1 text-xs text-slate-500">
        What to test first, what a change may break, whether it weakened its tests, and what your own test, coverage and
        mutation testing reports show. The app reads
        code and reports only; it never runs your tests.
      </p>
      <ModulePartOff module="test-checks" part="Where to test first" />
      <TestPriorities v-if="modules.on('test-checks')" :project-id="projectId" :revision-id="candidateRevisionId" @ask-agent="askAgent" />
    </section>
    <RegressionCheck :project-id="projectId" :candidate-revision-id="candidateRevisionId" :revisions="revisions" @ask-agent="askAgent" />
  </div>
</template>
