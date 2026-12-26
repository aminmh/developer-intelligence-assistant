<script setup lang="ts">
/** The place of something another module provides, while that module is off (spec clause 30). Empty while it runs. */
import { computed } from 'vue';
import { PowerOff } from 'lucide-vue-next';
import { useModules } from '../composables/useModules';

/** `part` names what is missing here, such as "Live screens". */
const props = defineProps<{ module: string; part: string }>();
const modules = useModules();
const failed = computed(() => modules.failed(props.module));
</script>

<template>
  <p v-if="!modules.on(module)" class="module-part-off">
    <PowerOff aria-hidden="true" />
    <span>{{ part }}: {{ failed ? 'not available. The module' : 'off. This install runs without the module' }} <b>{{ modules.title(module) }}</b>{{ failed ? ' could not be loaded.' : '.' }}</span>
  </p>
</template>

<style scoped>
.module-part-off { display: flex; align-items: flex-start; gap: 0.5rem; margin: 0.5rem 0; font-size: 0.8125rem; line-height: 1.5; color: var(--shell-text-3); }
.module-part-off svg { flex: none; width: 0.9375rem; height: 0.9375rem; margin-top: 0.125rem; }
.module-part-off b { font-weight: 600; color: var(--shell-text-2); }
</style>
