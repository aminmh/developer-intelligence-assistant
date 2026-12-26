<script setup lang="ts">
/**
 * One side of the release gate: a branch from the list, or a typed branch or commit SHA
 * (@.archcore/release/release-gate-branch-input.spec.md clauses 8 and 11). Opening it always lists every branch,
 * whatever the field already holds; only typing narrows the list. A native datalist cannot do that: it hides every
 * option that does not match the field, so a prefilled commit hid all branches.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import { filterBranchOptions, type BranchOption } from '../../utils/releaseGate';

const props = defineProps<{
  modelValue: string; label: string; options: BranchOption[]; loading?: boolean; placeholder?: string; required?: boolean;
}>();
const emit = defineEmits<{ (e: 'update:modelValue', value: string): void }>();

const listId = `branch-picker-${useId()}`;
const root = ref<HTMLElement | null>(null);
const input = ref<HTMLInputElement | null>(null);
const open = ref(false);
const typed = ref(false);  // the text was typed since the list opened, so it filters
const active = ref(-1);
const shown = computed(() => filterBranchOptions(props.options, typed.value ? props.modelValue : ''));

const scrollToActive = async () => {
  await nextTick();
  document.getElementById(`${listId}-${active.value}`)?.scrollIntoView({ block: 'nearest' });
};
const show = () => {
  if (open.value) return;
  open.value = true;
  typed.value = false;
  active.value = shown.value.findIndex((option) => option.value === props.modelValue);
  void scrollToActive();
};
const hide = () => { open.value = false; typed.value = false; active.value = -1; };
const toggle = () => {
  if (open.value) { hide(); return; }
  input.value?.focus();
  show();
};
const onInput = (event: Event) => {
  open.value = true;
  typed.value = true;
  active.value = -1;
  emit('update:modelValue', (event.target as HTMLInputElement).value);
};
const choose = (option: BranchOption) => {
  emit('update:modelValue', option.value);
  hide();
  input.value?.focus();
};
const onKeydown = (event: KeyboardEvent) => {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    if (!open.value) { show(); return; }
    const count = shown.value.length;
    if (!count) return;
    active.value = event.key === 'ArrowDown' ? (active.value + 1) % count : (active.value <= 0 ? count : active.value) - 1;
    void scrollToActive();
  } else if (event.key === 'Enter' && open.value && shown.value[active.value]) {
    event.preventDefault();  // choose the highlighted branch; without one, Enter submits the form as before
    choose(shown.value[active.value]);
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault();
    hide();
  } else if (event.key === 'Tab' || event.key === 'Enter') hide();
};
const onPointerDown = (event: PointerEvent) => {
  if (open.value && root.value && !root.value.contains(event.target as Node)) hide();
};
onMounted(() => document.addEventListener('pointerdown', onPointerDown));
onBeforeUnmount(() => document.removeEventListener('pointerdown', onPointerDown));
</script>

<template>
  <div ref="root" class="relative min-w-0 text-xs text-slate-400">
    <label :for="`${listId}-input`">{{ label }}</label>
    <div class="relative mt-1.5">
      <input :id="`${listId}-input`" ref="input" :value="modelValue" type="text" role="combobox" aria-autocomplete="list"
             :aria-expanded="open" :aria-controls="listId" :aria-activedescendant="open && active >= 0 ? `${listId}-${active}` : undefined"
             class="min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 pl-3 pr-10 font-mono text-sm"
             spellcheck="false" autocomplete="off" :placeholder="placeholder" :required="required"
             @input="onInput" @click="show" @keydown="onKeydown" />
      <button type="button" tabindex="-1" class="absolute inset-y-0 right-0 w-10 text-slate-400 hover:text-slate-200"
              :aria-label="`Show all branches for ${label}`" @click="toggle">▾</button>
    </div>
    <div v-if="open" class="absolute inset-x-0 top-full z-30 mt-1 rounded-lg border border-slate-700 bg-slate-950 shadow-xl">
      <ul :id="listId" role="listbox" :aria-label="`${label} branches`" class="max-h-72 overflow-y-auto py-1">
        <li v-for="(option, index) in shown" :id="`${listId}-${index}`" :key="option.value" role="option"
            :aria-selected="option.value === modelValue" :title="option.label"
            class="cursor-pointer px-3 py-1.5" :class="index === active ? 'bg-indigo-500/25' : 'hover:bg-slate-800'"
            @pointerdown.prevent @click="choose(option)">
          <span class="block break-all font-mono text-sm" :class="option.value === modelValue ? 'text-indigo-300' : 'text-slate-200'">{{ option.value }}</span>
          <span class="block text-slate-500">{{ option.detail }}</span>
        </li>
      </ul>
      <p v-if="loading" class="px-3 pb-2">Loading branches…</p>
      <p v-else-if="!options.length" class="px-3 pb-2">No branches are listed. Enter a branch name or a full commit SHA.</p>
      <p v-else-if="!shown.length" class="px-3 pb-2">No listed branch matches. The text is used as typed.</p>
      <p v-else class="border-t border-slate-800 px-3 py-1.5 text-slate-500">{{ shown.length }} of {{ options.length }} branches</p>
    </div>
  </div>
</template>
