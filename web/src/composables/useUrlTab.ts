import { onMounted, onUnmounted, ref, watch } from 'vue';

/** Keeps one view's selected tab in the shared query string and browser history. */
export function useUrlTab<T extends string>(options: { values: readonly T[]; fallback: T | (() => T); queryKey?: string;
  /** Tabs that were merged into another one, so their old links still open the right place. */
  moved?: Record<string, T> }) {
  const queryKey = options.queryKey || 'panel';
  // A function when the first tab depends on which modules run.
  const fallback = () => (typeof options.fallback === 'function' ? options.fallback() : options.fallback);
  const read = (): T => {
    const value = new URLSearchParams(window.location.search).get(queryKey);
    if (options.values.includes(value as T)) return value as T;
    return (value && options.moved?.[value]) || fallback();
  };
  const active = ref<T>(read());
  let syncingFromHistory = false;

  watch(active, (value) => {
    if (syncingFromHistory) return;
    const url = new URL(window.location.href);
    if (value === fallback()) url.searchParams.delete(queryKey);
    else url.searchParams.set(queryKey, value);
    window.history.pushState(window.history.state, '', url);
  }, { flush: 'sync' });

  const syncFromHistory = () => {
    syncingFromHistory = true;
    active.value = read();
    syncingFromHistory = false;
  };
  onMounted(() => window.addEventListener('popstate', syncFromHistory));
  onUnmounted(() => window.removeEventListener('popstate', syncFromHistory));
  return active;
}
