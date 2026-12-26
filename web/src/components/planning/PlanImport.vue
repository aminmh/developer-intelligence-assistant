<script setup lang="ts">
/** One import: choose a file, check what DIA read, correct the columns, then save. Nothing is stored before "Save". */
import { AlertTriangle, FileUp, Info, Sparkles, X } from 'lucide-vue-next';
import { computed, ref } from 'vue';
import { FIELDS, FILE_TYPES, MAX_FILE_BYTES, PRIORITIES, STATUSES, changesSentence, messageOf, plural, remap, type Call, type Item, type Preview, type Roadmap } from './planningView';

/** ``roadmap`` is the one a newer version replaces; without it the file becomes a new roadmap. */
const props = defineProps<{ call: Call; roadmap?: Roadmap | null }>();
const emit = defineEmits<{ (event: 'saved'): void; (event: 'close'): void }>();

const file = ref<File | null>(null);
const found = ref<Preview | null>(null);
const left = ref<Set<number>>(new Set());
const name = ref(props.roadmap?.name ?? '');
const busy = ref('');
const error = ref('');
const SHOWN = 200;
const kept = computed(() => (found.value?.items ?? []).filter((_item, index) => !left.value.has(index)));

async function read(options: Record<string, unknown> = {}) {
  if (!file.value || busy.value) return;
  busy.value = options.suggest ? 'suggest' : 'read'; error.value = '';
  try {
    found.value = await props.call<Preview>('/imports/preview', 'POST', file.value, { 'Content-Type': 'application/octet-stream',
      'X-File-Name': encodeURIComponent(file.value.name), 'X-Import-Options': encodeURIComponent(JSON.stringify({ roadmap_id: props.roadmap?.roadmap_id, ...options })) });
    left.value = new Set();
  } catch (cause) { error.value = messageOf(cause); } finally { busy.value = ''; }
}
function choose(picked: File | null | undefined) {
  if (!picked) return;
  if (picked.size > MAX_FILE_BYTES) { error.value = 'The file is larger than 20 MB. Remove images and unused sheets, then choose it again.'; return; }
  file.value = picked; found.value = null;
  if (!props.roadmap) name.value = picked.name.replace(/\.[^.]+$/, '').slice(0, 120);
  return read();
}
const pick = (event: Event) => { const input = event.target as HTMLInputElement; const picked = input.files?.[0]; input.value = ''; return choose(picked); };
function toggle(index: number) { const next = new Set(left.value); if (!next.delete(index)) next.add(index); left.value = next; }
async function save() {
  if (!found.value || busy.value) return;
  busy.value = 'save'; error.value = '';
  try {
    const items = kept.value.map(({ from_model: _model, ...item }: Item) => item);
    await props.call('/imports/apply', 'POST', { roadmap_id: props.roadmap?.roadmap_id ?? null, version: found.value.version, name: name.value, filename: found.value.filename, items,
      sheet: found.value.sheet, columns: found.value.columns.map(({ name: column, field }) => ({ name: column, field })) });
    emit('saved');
  } catch (cause) { error.value = messageOf(cause); } finally { busy.value = ''; }
}
</script>

<template>
  <section class="rt-card pl-stack" aria-labelledby="pl-import">
    <div class="rt-sec-head"><h2 id="pl-import" class="rt-sec-title"><FileUp aria-hidden="true" />{{ roadmap ? `New version of ${roadmap.name}` : 'Import a roadmap' }}</h2>
      <button type="button" class="rt-btn rt-btn-sm rt-push" @click="emit('close')"><X aria-hidden="true" />Cancel</button></div>
    <label class="pl-drop" @dragover.prevent @drop.prevent="choose($event.dataTransfer?.files[0])">
      <b>{{ file ? file.name : 'Choose a file or drop it here' }}</b>
      <span class="rt-hint rt-m0">Excel (.xlsx), CSV, Word (.docx), Markdown, text, or a PDF with selectable text. Up to 20 MB. DIA keeps the tasks, not the file.</span>
      <input type="file" class="sr-only" :accept="FILE_TYPES" :disabled="!!busy" @change="pick" /></label>
    <p v-if="busy === 'read'" class="rt-hint" role="status">Reading the file…</p>
    <p v-if="error" class="rt-banner" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>

    <template v-if="found">
      <p v-for="warning in found.warnings" :key="warning" class="rt-note rt-m0" data-tone="warn"><AlertTriangle aria-hidden="true" /><span>{{ warning }}</span></p>
      <label v-if="found.sheets.length > 1" class="cq-field pl-short">Sheet
        <select class="cq-input" :value="found.sheet" :disabled="!!busy" @change="read({ sheet: ($event.target as HTMLSelectElement).value })"><option v-for="sheet in found.sheets" :key="sheet">{{ sheet }}</option></select></label>
      <details v-if="found.columns.length" :open="!found.items.length"><summary>Columns</summary>
        <p class="rt-hint">Change a column when DIA read it as the wrong thing.</p>
        <div class="pl-columns"><label v-for="column in found.columns" :key="column.index" class="cq-field"><span><b>{{ column.name || `Column ${column.index + 1}` }}</b> <span class="rt-hint">{{ column.sample }}</span></span>
          <select class="cq-input" :value="column.field ?? ''" :disabled="!!busy" @change="read({ sheet: found!.sheet || undefined, mapping: remap(found!.columns, column.index, ($event.target as HTMLSelectElement).value) })">
            <option value="">Not used</option><option v-for="(label, field) in FIELDS" :key="field" :value="field">{{ label }}</option></select></label></div></details>

      <div v-if="found.has_text" class="rt-note rt-m0">
        <template v-if="found.model_blocked"><Info aria-hidden="true" /><span>AI can also find tasks in running text. {{ found.model_blocked }}</span></template>
        <template v-else><button type="button" class="rt-btn rt-btn-sm" data-variant="ai" :disabled="!!busy" @click="read({ suggest: true })"><Sparkles aria-hidden="true" />{{ busy === 'suggest' ? 'Reading the text…' : 'Find tasks in the text with AI' }}</button>
          <span>This sends the text to the external model and replaces the list below.</span></template></div>

      <template v-if="found.items.length">
        <div v-if="found.changes" class="rt-banner" data-tone="run"><Info aria-hidden="true" /><div class="rt-banner-text"><b>{{ changesSentence(found.changes) }}</b>
          <p v-if="found.changes.added.length" class="rt-hint">Added: {{ found.changes.added.join(', ') }}</p>
          <p v-if="found.changes.removed.length" class="rt-hint">Removed: {{ found.changes.removed.join(', ') }}</p>
          <ul v-if="found.changes.changed.length" class="pl-list"><li v-for="row in found.changes.changed" :key="row.title">{{ row.title }}:
            <template v-for="([before, after], field, index) in row.fields" :key="field">{{ index ? '; ' : '' }}{{ FIELDS[field] ?? field }} {{ before || 'empty' }} → {{ after || 'empty' }}</template></li></ul></div></div>
        <p v-if="found.new_goals.length" class="rt-hint">New goals from this file, added with medium importance: {{ found.new_goals.join(', ') }}.</p>
        <div class="pl-scroll"><table class="pl-table pl-items"><thead><tr><th scope="col">Use</th><th scope="col">Task</th><th scope="col">Status</th><th scope="col">Due</th><th scope="col">Size</th><th scope="col">Priority</th><th scope="col">Goal</th><th scope="col">Jira</th></tr></thead>
          <tbody><tr v-for="(item, index) in found.items.slice(0, SHOWN)" :key="index" :data-out="left.has(index)">
            <td><input type="checkbox" :checked="!left.has(index)" :aria-label="`Use ${item.title}`" @change="toggle(index)" /></td>
            <td>{{ item.title }}<details v-if="item.from_model"><summary>Where it says this</summary><p class="pl-text">{{ item.detail }}</p></details></td>
            <td>{{ STATUSES[item.status] }}</td><td>{{ item.due_on }}</td><td>{{ item.size }}</td><td>{{ PRIORITIES[item.priority ?? ''] }}</td><td>{{ item.goal }}</td><td>{{ item.jira_key }}</td></tr></tbody></table></div>
        <p v-if="found.items.length > SHOWN" class="rt-hint">The first {{ SHOWN }} of {{ found.items.length }} tasks are shown. All of them are saved.</p>
        <form class="pl-form" @submit.prevent="save"><label class="cq-field pl-grow">Name of the roadmap<input v-model.trim="name" class="cq-input" maxlength="120" required /></label>
          <button type="submit" class="rt-btn" data-variant="primary" :disabled="!!busy || !name || !kept.length">{{ busy === 'save' ? 'Saving…' : `Save ${plural(kept.length, 'task')}` }}</button></form>
      </template>
      <p v-else-if="!found.columns.length" class="rt-hint">DIA found no list, table or headings with tasks in this file.</p>
    </template>
  </section>
</template>
