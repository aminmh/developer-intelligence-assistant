/**
 * Pages and filters one regression report section through the rows route
 * (@.archcore/regression/regression-report-triage.spec.md clause 14). A newer request always wins.
 */
import { computed, reactive, ref, watch, onBeforeUnmount, type Ref } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { rowsQuery, type RowsPage, type Section } from './regressionView';

export type RowFilters = { verdict: string; role: string; coverage: string; q: string; sort: 'severity' | 'path' };

export function useRegressionRows<T>(checkUrl: Ref<string>, section: Section,
  options: { pageSize?: number; initial?: Partial<RowFilters> } = {}) {
  const pageSize = options.pageSize ?? 50;
  const filters = reactive<RowFilters>({ verdict: '', role: '', coverage: '', q: '', sort: 'severity', ...options.initial });
  const rows = ref<T[]>([]) as Ref<T[]>;
  const total = ref(0);
  const counts = ref<Record<string, number>>({});
  const roles = ref<Record<string, number>>({});
  const page = ref(0);
  const loading = ref(false);
  const error = ref('');
  let sequence = 0;
  let debounce: ReturnType<typeof setTimeout> | null = null;

  async function load() {
    if (!checkUrl.value) return;
    const mine = ++sequence;
    loading.value = true; error.value = '';
    const query = rowsQuery({ section, ...filters, offset: page.value * pageSize, limit: pageSize });
    try {
      const response = await makeRequest(`${checkUrl.value}/rows?${query}`);
      const body = await response.json().catch(() => ({}));
      if (mine !== sequence) return;
      if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'The rows could not be loaded.');
      const result = body as RowsPage<T>;
      rows.value = result.rows; total.value = result.total; counts.value = result.counts || {}; roles.value = result.roles || {};
    } catch (cause: any) {
      if (mine === sequence) error.value = cause.message;
    } finally {
      if (mine === sequence) loading.value = false;
    }
  }

  const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
  const go = (next: number) => { page.value = Math.min(Math.max(0, next), pages.value - 1); void load(); };
  watch(() => [filters.verdict, filters.role, filters.coverage, filters.sort], () => { page.value = 0; void load(); });
  watch(() => filters.q, () => {
    if (debounce) clearTimeout(debounce);
    debounce = setTimeout(() => { page.value = 0; void load(); }, 250);
  });
  watch(checkUrl, () => { page.value = 0; void load(); }, { immediate: true });
  onBeforeUnmount(() => { if (debounce) clearTimeout(debounce); sequence++; });

  return { filters, rows, total, counts, roles, page, pages, pageSize, loading, error, load, go };
}
