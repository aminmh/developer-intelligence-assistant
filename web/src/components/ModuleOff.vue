<script setup lang="ts">
/** Why a view shows nothing (its module is off), or what is missing in one that works (spec clause 8). Empty otherwise. */
import { computed } from 'vue';
import { PowerOff, TriangleAlert } from 'lucide-vue-next';
import { useModules } from '../composables/useModules';

const props = defineProps<{ view: string }>();
const modules = useModules();
const stopped = computed(() => modules.stopped(props.view));
const limited = computed(() => modules.limited(props.view));
const names = computed(() => {
  const titles = stopped.value.map((module) => module.title);
  return titles.length < 2 ? titles.join('') : `${titles.slice(0, -1).join(', ')} and ${titles.at(-1)}`;
});
const failed = computed(() => stopped.value.filter((module) => module.status !== 'disabled'));
const selection = computed(() => stopped.value.filter((module) => module.status === 'disabled').map((module) => module.name));
</script>

<template>
  <section v-if="stopped.length" class="module-off" aria-labelledby="module-off-title">
    <PowerOff aria-hidden="true" />
    <h2 id="module-off-title">{{ names }} {{ stopped.length > 1 ? 'are' : 'is' }} {{ failed.length ? 'not running' : 'switched off' }}</h2>
    <p v-for="module in failed" :key="module.name">{{ module.detail }}</p>
    <template v-if="selection.length">
      <p>This install runs without {{ selection.length > 1 ? 'these modules' : 'this module' }}. Data saved earlier is kept.</p>
      <p>Whoever runs this install can switch {{ selection.length > 1 ? 'one of them' : 'it' }} on: add
        <template v-for="(name, index) in selection" :key="name"><template v-if="index"> or </template><code>{{ name }}</code></template>
        to <code>DIA_MODULES</code> and recreate the API container.</p>
    </template>
  </section>
  <p v-else-if="limited.length" role="status" class="module-limited">
    <TriangleAlert aria-hidden="true" /><span><template v-for="module in limited" :key="module.name"><b>{{ module.title }}:</b> {{ module.detail }} </template></span>
  </p>
</template>

<style scoped>
.module-off { margin: auto; max-width: 34rem; padding: 3rem 1.25rem; text-align: center; color: var(--shell-text-2); font-size: 0.875rem; line-height: 1.6; }
.module-off svg { width: 1.75rem; height: 1.75rem; margin: 0 auto 0.875rem; color: var(--shell-text-3); }
.module-off h2 { margin: 0 0 0.5rem; font-size: 1.0625rem; font-weight: 600; color: var(--shell-text); }
.module-off p { margin: 0.375rem 0 0; }
.module-off code { font-family: var(--font-mono); font-size: 0.8125rem; color: var(--shell-text); }
.module-limited { display: flex; align-items: flex-start; gap: 0.625rem; margin: 0 0 0.75rem; padding: 0.625rem 0.875rem; border: 1px solid rgb(251 191 36 / 0.35); border-radius: 0.75rem; font-size: 0.8125rem; line-height: 1.5; color: var(--shell-text-2); }
.module-limited svg { flex: none; width: 1rem; height: 1rem; margin-top: 0.125rem; color: #fbbf24; }
</style>
