<script setup lang="ts">
/** Which pair of revisions to compare: the base, the start button and this revision's earlier checks. */
import type { ProjectRevision } from '../../code-quality/projectRevisions';
import { shortRevision } from './regressionView';
import type { CheckHead } from './useRevisionChecks';

defineProps<{ bases: ProjectRevision[]; checks: CheckHead[]; currentId?: string; disabled: boolean; busy: boolean; action: string }>();
defineEmits<{ start: []; open: [checkId: string] }>();
const base = defineModel<string>('base', { required: true });
const label = (revision: ProjectRevision) => `${revision.commit_sha ? revision.commit_sha.slice(0, 12) : revision.revision_id} · ${revision.updated_at ? new Date(revision.updated_at).toLocaleString() : ''}`;
</script>

<template>
  <div class="mt-4 flex flex-wrap items-end gap-3">
    <label class="min-w-64 flex-1 text-xs text-slate-400">Base revision (before the change)
      <select v-model="base" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm" :disabled="!bases.length">
        <option v-if="!bases.length" value="">No other indexed Git revision of this project</option>
        <option v-for="revision in bases" :key="revision.revision_id!" :value="revision.revision_id!">{{ label(revision) }}</option>
      </select>
    </label>
    <button type="button" class="min-h-10 rounded-lg bg-indigo-500 px-4 text-sm font-medium text-white disabled:opacity-50"
            :disabled="disabled || !base || busy" @click="$emit('start')">
      {{ busy ? 'Starting…' : action }}
    </button>
    <label v-if="checks.length" class="min-w-0 max-w-full text-xs text-slate-400">Earlier checks
      <select class="mt-1.5 min-h-10 max-w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm" :value="currentId" @change="$emit('open', ($event.target as HTMLSelectElement).value)">
        <option v-for="check in checks" :key="check.check_id" :value="check.check_id">{{ new Date(check.created_at).toLocaleString() }} · base {{ shortRevision(check.base_revision_id) }} · {{ check.state }}</option>
      </select>
    </label>
  </div>
</template>
