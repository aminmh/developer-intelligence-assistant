<script setup lang="ts">
/** Guided setup for the UI map's Live tab: steps written for this project and framework, and checks of what arrived. */
import { computed, ref } from 'vue';
import { CircleAlert, CircleCheck, CircleDashed } from 'lucide-vue-next';
import { setupChecks, setupSteps, type ScreenSetup } from '../utils/liveSetup';

const props = defineProps<{
  projectId: string;
  framework: string | null | undefined;
  inertia?: boolean;
  status: ScreenSetup | null;
  /** Only the checks that need attention, for a project whose views already arrive. */
  compact?: boolean;
}>();
defineEmits<{ (event: 'refresh'): void }>();

const steps = computed(() => { try { return setupSteps(props.projectId, { framework: props.framework, inertia: props.inertia }); } catch { return []; } });
const checks = computed(() => (props.status?.available ? setupChecks(props.status, props.projectId) : []));
const attention = computed(() => checks.value.filter((check) => check.state !== 'done'));
const copied = ref('');
const copy = async (key: string, text: string) => {
  try {
    await navigator.clipboard.writeText(text);
    copied.value = key;
    setTimeout(() => { if (copied.value === key) copied.value = ''; }, 1600);
  } catch { /* clipboard blocked */ }
};
</script>

<template>
  <section v-if="compact" v-show="attention.length" class="ls-setup" aria-label="Live setup check">
    <p v-for="check in attention" :key="check.text" class="kb-rev-note" data-tone="warn"><CircleAlert aria-hidden="true" />{{ check.text }}</p>
  </section>
  <section v-else class="ls-setup" aria-label="Set up live screen views">
    <h3 class="um-heading">Set up live screen views</h3>
    <ul v-if="checks.length" class="ls-checks" aria-label="Setup checks">
      <li v-for="check in checks" :key="check.text" :data-state="check.state">
        <CircleCheck v-if="check.state === 'done'" aria-hidden="true" />
        <CircleAlert v-else-if="check.state === 'warn'" aria-hidden="true" />
        <CircleDashed v-else aria-hidden="true" />
        <span>{{ check.text }}</span>
      </li>
    </ul>
    <p v-else-if="status && !status.available" class="kb-note">{{ status.reason }}</p>
    <ol class="ls-steps">
      <li v-for="step in steps" :key="step.id">
        <b>{{ step.title }}</b>
        <p class="kb-note">{{ step.text }}</p>
        <div v-for="block in step.blocks" :key="block.id" class="ls-block">
          <span class="ls-file">{{ block.title }}</span>
          <div class="rt-cmd"><button type="button" class="rt-copy" :aria-label="`Copy ${block.title}`" @click="copy(`${step.id}:${block.id}`, block.code)">{{ copied === `${step.id}:${block.id}` ? 'Copied' : 'Copy' }}</button><pre><code>{{ block.code }}</code></pre></div>
        </div>
        <button v-if="step.id === 'check'" type="button" class="kb-btn" @click="$emit('refresh')">Check again</button>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.ls-setup { --rt-code: #080b16; display: grid; gap: 0.5rem; margin-top: 0.5rem; }
.ls-checks { display: grid; gap: 0.375rem; margin: 0; padding: 0; list-style: none; font-size: 0.8125rem; }
.ls-checks li { display: flex; gap: 0.5rem; align-items: flex-start; }
.ls-checks svg { flex: none; width: 1rem; height: 1rem; margin-top: 0.125rem; }
.ls-checks li[data-state='done'] svg { color: var(--tone-ok, #4ade80); }
.ls-checks li[data-state='warn'] svg { color: var(--tone-warn, #fbbf24); }
.ls-checks li[data-state='todo'] svg { color: var(--shell-muted, #94a3b8); }
.ls-setup > *, .ls-steps > li, .ls-block { min-width: 0; }   /* long code lines scroll inside their block */
.ls-steps { display: grid; gap: 0.875rem; margin: 0; padding-left: 1.25rem; font-size: 0.8125rem; }
.ls-steps > li > p { margin: 0.25rem 0 0; }
.ls-block { margin-top: 0.5rem; }
.ls-file { font-family: var(--font-mono); font-size: 0.6875rem; opacity: 0.75; }
.ls-steps .kb-btn { margin-top: 0.5rem; }
</style>
