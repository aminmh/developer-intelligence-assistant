<script setup lang="ts">
// Check-ins and Sentry evidence for the project picked in the header switcher.
import { computed } from 'vue';
import { useProjectScope } from '../composables/useProjectScope';
import CheckInCalendar from './checkins/CheckInCalendar.vue';
import SentryPanel from './runtime/SentryPanel.vue';

const scope = useProjectScope();
const projectId = computed(() => scope.projectId.value || '');
</script>

<template>
  <section class="rt-page" aria-label="Check-ins and Sentry">
    <div class="rt-wrap">
      <template v-if="projectId">
        <CheckInCalendar :project-id="projectId" />
        <SentryPanel :key="projectId" :project-id="projectId" />
      </template>
      <p v-else class="rt-hint">Pick a project in the header to see its check-ins and Sentry issues.</p>
    </div>
  </section>
</template>
