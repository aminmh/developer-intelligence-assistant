<script setup lang="ts">
/** The repositories a chat also reads, and which of their versions. Spec: .archcore/linked-repositories/linked-repositories.spec.md */
import { ref, watch } from 'vue';
import { ArrowLeftRight } from 'lucide-vue-next';
import { makeRequest } from '../ui/makeRequest';
import { linkedVersion } from '../utils/linkedProjects';

const props = defineProps<{ projectId: string }>();
const names = ref<string[]>([]);
let sequence = 0;
watch(() => props.projectId, async (projectId) => {
  const current = ++sequence;
  names.value = [];
  if (!projectId) return;
  try {
    const response = await makeRequest(`/api/projects/${encodeURIComponent(projectId)}/linked-projects`);
    const data = response.ok ? await response.json() : {};
    if (current === sequence) names.value = [...new Set<string>((data.projects || []).map((row: any) => String(row.project_id)))];
  } catch { /* the chat works without it; the answer names what it read */ }
}, { immediate: true });
</script>

<template>
  <label v-if="names.length" class="chat-from linked-scope" :title="`Answers can also read ${names.join(', ')}`">
    <ArrowLeftRight aria-hidden="true" /><span>also reads</span><b>{{ names.join(', ') }}</b>
    <select v-model="linkedVersion" aria-label="Version of the linked repositories"><option value="newest">newest code</option><option value="live">live version</option></select>
  </label>
</template>

<style scoped>
.linked-scope { max-width: 28rem; }
.linked-scope span { flex-shrink: 0; }
.linked-scope b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.linked-scope select { width: auto; min-width: max-content; padding: 0 4px; color: inherit; background: transparent; border: 0; border-bottom: 1px dashed currentColor; font: inherit; cursor: pointer; appearance: auto; }
.linked-scope option { color: initial; background: initial; }
</style>
