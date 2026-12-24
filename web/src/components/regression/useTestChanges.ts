import { onMounted, ref, watch } from 'vue';
import type { TestChangesSection } from './testChanges';
import { regressionRequest } from './useRevisionChecks';

/** The weakened-test section of one finished check. `source` is the component's props object, which is reactive. */
export function useTestChanges(source: Readonly<{ projectId: string; checkId: string }>) {
  const data = ref<TestChangesSection | null>(null);
  const error = ref('');
  async function load() {
    const { projectId, checkId } = source;
    error.value = ''; data.value = null;
    try {
      const section = await regressionRequest<TestChangesSection>(
        `/api/regression/projects/${encodeURIComponent(projectId)}/checks/${encodeURIComponent(checkId)}/test-changes`);
      if (checkId === source.checkId) data.value = section;
    } catch (cause: any) { if (checkId === source.checkId) error.value = cause.message; }
  }
  onMounted(load);
  watch(() => source.checkId, load);
  return { data, error };
}
