<script setup lang="ts">
import { Check, FileDown, LoaderCircle, Pencil, Play, Trash2, Wrench, X } from 'lucide-vue-next';
import CheckResult from './CheckResult.vue';
import { explainCheck, KIND_LABELS, ORIGIN_LABELS, type RunOutcome, type SavedCheck, type Suggestion } from '../../utils/dataChecks';

// A saved check, or a suggestion that is not saved yet.
defineProps<{
  check?: SavedCheck; suggestion?: Suggestion; outcome?: RunOutcome | null; canOperate: boolean; canRun: boolean; canEdit: boolean;
  canDownload: boolean; busy: boolean; running?: boolean; canRepair?: boolean; repairing?: boolean;
}>();
const emit = defineEmits<{ confirm: []; dismiss: []; edit: []; run: []; download: []; remove: []; repair: [] }>();
</script>

<template>
  <li class="dc-card" :data-status="check?.status ?? 'suggested'">
    <div class="sc-row">
      <b class="dc-table">{{ (check ?? suggestion)!.definition.table }}</b>
      <span class="sc-tag">{{ KIND_LABELS[(check ?? suggestion)!.definition.kind] }}</span>
      <span class="sc-tag" :data-tone="(check ?? suggestion)!.origin === 'manual' ? undefined : 'warn'">{{ suggestion?.guessed_from ? `guessed from ${suggestion.guessed_from}` : ORIGIN_LABELS[(check ?? suggestion)!.origin] ?? (check ?? suggestion)!.origin }}</span>
      <span v-if="check?.status === 'draft'" class="sc-tag" data-tone="warn">not confirmed</span>
      <span v-if="check?.status === 'dismissed'" class="sc-tag">dismissed</span>
    </div>
    <p class="dc-words">{{ explainCheck((check ?? suggestion)!.definition) }}</p>
    <p v-if="suggestion" class="sc-hint sc-m0">Why: {{ suggestion.reason }}</p>
    <p v-for="reference in (check ?? suggestion)!.source_references ?? []" :key="reference.file + reference.line" class="sc-hint sc-m0">Source: {{ reference.file }}:{{ reference.line }}</p>
    <p v-if="suggestion?.rule_title" class="sc-hint sc-m0">Business rule: {{ suggestion.rule_title }}</p>
    <p v-for="gap in suggestion?.gaps ?? []" :key="gap" class="sc-hint sc-m0" data-tone="warn">{{ gap }}</p>
    <CheckResult v-if="check && (outcome || check.latest_run)" :check="check" :run="outcome ? outcome.run : check.latest_run ?? null" :outcome="outcome ?? null" />
    <div v-if="canOperate || canDownload" class="sc-row">
      <template v-if="canOperate">
        <button v-if="check?.status === 'confirmed'" type="button" class="sc-btn sc-btn-sm" data-variant="primary" :disabled="busy || !canRun" :title="canRun ? undefined : 'Load a database first'" @click="emit('run')"><LoaderCircle v-if="running" class="sc-spin" aria-hidden="true" /><Play v-else aria-hidden="true" />{{ running ? 'Checking…' : 'Run check' }}</button>
        <button v-else type="button" class="sc-btn sc-btn-sm" data-variant="primary" :disabled="busy" @click="emit('confirm')"><Check aria-hidden="true" />{{ check?.status === 'dismissed' ? 'Use it after all' : 'This is right' }}</button>
        <button v-if="canRepair" type="button" class="sc-btn sc-btn-sm" :disabled="busy" :aria-expanded="repairing" @click="emit('repair')"><Wrench aria-hidden="true" />Repair</button>
        <button v-if="canEdit" type="button" class="sc-btn sc-btn-sm" :disabled="busy" @click="emit('edit')"><Pencil aria-hidden="true" />Change</button>
        <button v-if="check?.status !== 'dismissed' && check?.origin !== 'manual'" type="button" class="sc-btn sc-btn-sm" :disabled="busy" @click="emit('dismiss')"><X aria-hidden="true" />Dismiss</button>
      </template>
      <button v-if="check?.status === 'confirmed' && canDownload" type="button" class="sc-btn sc-btn-sm" :disabled="busy" @click="emit('download')"><FileDown aria-hidden="true" />Download query</button>
      <button v-if="check && canOperate" type="button" class="sc-btn sc-btn-sm sc-btn-icon sc-push" data-variant="danger" :disabled="busy" :aria-label="`Delete this check of ${check.table}`" title="Delete check" @click="emit('remove')"><Trash2 aria-hidden="true" /></button>
    </div>
    <slot />
  </li>
</template>

<style scoped>
.dc-card { display: grid; gap: .5rem; min-width: 0; padding: .75rem .875rem; border: 1px solid var(--shell-line); border-radius: .75rem; background: var(--sc-sunken); }
.dc-card[data-status="suggested"] { border-style: dashed; border-color: var(--shell-line-strong); }
.dc-card[data-status="dismissed"] { opacity: .75; }
.dc-table { font-family: var(--font-mono); font-size: .8125rem; overflow-wrap: anywhere; }
</style>
