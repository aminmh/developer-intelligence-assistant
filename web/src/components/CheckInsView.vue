<script setup lang="ts">
// Check-ins, and the Setup tab for the Sentry and SonarQube connections, for the project picked in the header switcher.
import { CalendarDays, Settings2 } from 'lucide-vue-next';
import { computed } from 'vue';
import { useProjectScope } from '../composables/useProjectScope';
import { useUrlTab } from '../composables/useUrlTab';
import CheckInCalendar from './checkins/CheckInCalendar.vue';
import SonarQubePanel from './checkins/SonarQubePanel.vue';
import SentryPanel from './runtime/SentryPanel.vue';

type CheckInsTab = 'check-ins' | 'setup';
const tabs = [
  { id: 'check-ins' as const, label: 'Check-ins', icon: CalendarDays, domId: 'checkins-tab', panel: 'checkins-panel' },
  { id: 'setup' as const, label: 'Setup', icon: Settings2, domId: 'checkins-setup-tab', panel: 'checkins-setup-panel' },
];
const activeTab = useUrlTab<CheckInsTab>({ values: ['check-ins', 'setup'], fallback: 'check-ins' });
const scope = useProjectScope();
const projectId = computed(() => scope.projectId.value || '');
</script>

<template>
  <section class="rt-page" aria-label="Check-ins, Sentry and SonarQube">
    <div class="rt-wrap">
      <template v-if="projectId">
        <nav class="cq-tabs" role="tablist" aria-label="Check-ins sections">
          <button v-for="tab in tabs" :id="tab.domId" :key="tab.id" type="button" role="tab"
            :aria-selected="activeTab === tab.id" :aria-controls="tab.panel" @click="activeTab = tab.id"
          ><component :is="tab.icon" aria-hidden="true" />{{ tab.label }}</button>
        </nav>
        <div v-if="activeTab === 'check-ins'" id="checkins-panel" role="tabpanel" aria-labelledby="checkins-tab">
          <CheckInCalendar :project-id="projectId" />
        </div>
        <div v-else id="checkins-setup-panel" role="tabpanel" aria-labelledby="checkins-setup-tab" class="ci-setup">
          <SentryPanel :key="projectId" :project-id="projectId" />
          <SonarQubePanel :key="projectId" :project-id="projectId" />
        </div>
      </template>
      <p v-else class="rt-hint">Pick a project in the header to see its check-ins, Sentry issues and SonarQube findings.</p>
    </div>
  </section>
</template>

<style scoped>
.ci-setup { display: grid; gap: 1rem; margin-top: 1rem; }
.cq-tabs + [role="tabpanel"] { margin-top: 1rem; }
</style>
