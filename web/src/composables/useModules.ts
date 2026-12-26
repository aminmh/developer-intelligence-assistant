import { ref } from 'vue';
import { makeRequest } from '../ui/makeRequest';
import { moduleViews, type ModuleInfo } from '../utils/modules';

// One list for the whole app. Null until it is read, and when it cannot be read: then every view shows.
const modules = ref<ModuleInfo[] | null>(null);
const views = moduleViews(modules);
let readAt = 0;

/** Reads the list again, unless it was read in the last minute. A failed read keeps the last list. */
async function load(): Promise<void> {
  if (Date.now() - readAt < 60_000) return;
  readAt = Date.now();
  try {
    const response = await makeRequest('/api/modules');
    const body = response.ok ? await response.json() : {};
    if (Array.isArray(body.modules)) modules.value = body.modules;
    else readAt = 0;
  } catch { readAt = 0; }
}

export const useModules = () => ({ modules, load, ...views });
