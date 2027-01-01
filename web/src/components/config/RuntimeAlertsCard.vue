<script setup lang="ts">
import { AlertTriangle, Bell, Save, Send } from 'lucide-vue-next';
import { computed, onMounted, ref } from 'vue';
import ToggleCard from '../ToggleCard.vue';
import { useRuntimeAlerts } from '../../composables/useRuntimeAlerts';
import { toast } from '../../composables/useToasts';
import { makeRequest } from '../../ui/makeRequest';

type LimitName = 'request_ms' | 'query_ms' | 'repeated_queries' | 'memory_mb' | 'quiet_minutes';
type AlertSettings = Record<LimitName, number> & {
  enabled: boolean; can_edit: boolean; desktop: boolean;
  ranges: Record<LimitName, { min: number; max: number }>; paused: { reason: string; until: string } | null;
};
const FIELDS: { name: LimitName; label: string }[] = [
  { name: 'request_ms', label: 'Request over (ms)' },
  { name: 'query_ms', label: 'One query over (ms)' },
  { name: 'repeated_queries', label: 'Same query, times' },
  { name: 'memory_mb', label: 'Memory over (MB)' },
  { name: 'quiet_minutes', label: 'Repeat after (minutes)' },
];

const settings = ref<AlertSettings | null>(null);
const limits = ref<Record<LimitName, number>>({ request_ms: 1000, query_ms: 200, repeated_queries: 10, memory_mb: 128, quiet_minutes: 30 });
const busy = ref(false);
const loadError = ref('');
const browser = useRuntimeAlerts();
const locked = computed(() => busy.value || !settings.value?.can_edit);
const browserText = computed(() => ({
  on: 'A click on an alert opens the request',
  off: 'Your browser asks for permission once',
  blocked: 'Blocked. Allow notifications for this site in your browser',
  unsupported: 'Needs localhost or an HTTPS address',
}[browser.state.value]));

const take = (data: AlertSettings) => {
  settings.value = data;
  for (const { name } of FIELDS) limits.value[name] = data[name];
};
const load = async () => {
  loadError.value = '';
  try {
    const response = await makeRequest('/api/runtime/alert-settings');
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail);
    take(data);
  } catch (cause: any) { loadError.value = cause?.message || 'Runtime alert settings are unavailable.'; }
};
const save = async (change: Partial<Record<LimitName, number>> & { enabled?: boolean }, message: string) => {
  busy.value = true;
  try {
    const response = await makeRequest('/api/runtime/alert-settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail);
    take(data);
    toast.success(message);
  } catch (cause: any) { toast.error(cause?.message || 'Runtime alert settings could not be saved.'); } finally { busy.value = false; }
};
const toggle = (enabled: boolean) => save({ enabled }, enabled ? 'Runtime alerts are on.' : 'Runtime alerts are off.');
const testDesktop = async () => {
  busy.value = true;
  try {
    const response = await makeRequest('/api/runtime/alerts/test-desktop', { method: 'POST' });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail);
    toast.info('Sent. If nothing appears on a Mac, allow notifications for Script Editor in System Settings › Notifications.');
  } catch (cause: any) { toast.error(cause?.message || 'The test alert could not be sent.'); } finally { busy.value = false; }
};
onMounted(load);
</script>

<template>
  <section class="rounded-2xl border border-slate-800 bg-slate-900/30 p-5 space-y-4" aria-labelledby="runtime-alerts-title">
    <div>
      <h3 id="runtime-alerts-title" class="flex items-center gap-2 text-sm font-semibold text-white"><Bell class="h-4 w-4 text-cyan-400" aria-hidden="true" /> Performance alerts</h3>
      <p class="mt-1 text-[11px] text-slate-500">Get a system notification soon after a recorded request is slow, runs a slow query, repeats a query or uses much memory.</p>
    </div>
    <p v-if="loadError" class="text-xs text-red-300" role="alert">{{ loadError }} <button type="button" class="underline" @click="load">Retry</button></p>
    <template v-if="settings">
      <p v-if="settings.paused" class="flex items-start gap-2 text-xs text-amber-300" role="status"><AlertTriangle class="h-4 w-4 shrink-0" aria-hidden="true" />Alerts are paused. {{ settings.paused.reason }} Next try at {{ new Date(settings.paused.until).toLocaleTimeString() }}.</p>
      <div class="grid gap-2 sm:grid-cols-2">
        <ToggleCard :model-value="settings.enabled" label="Look for slow requests" :description="settings.can_edit ? 'For every project on this install' : 'An operator or administrator can change this'" :disabled="locked" @update:model-value="toggle" />
        <ToggleCard :model-value="browser.state.value === 'on'" label="Show alerts in this browser" :description="browserText" :disabled="browser.state.value === 'blocked' || browser.state.value === 'unsupported'" @update:model-value="browser.choose" />
      </div>
      <p class="text-[11px] text-slate-500">{{ settings.desktop
        ? 'When no open browser tab shows an alert, the desktop helper on the computer that runs Developer Assistant does.'
        : 'This server has no desktop helper, so alerts need an open browser tab.' }}</p>
      <form class="flex flex-wrap items-end gap-3" @submit.prevent="save({ ...limits }, 'Alert limits saved.')">
        <label v-for="field in FIELDS" :key="field.name" class="grid gap-1 text-[11px] text-slate-400">{{ field.label }}
          <input v-model.number="limits[field.name]" type="number" step="1" required :min="settings.ranges[field.name].min" :max="settings.ranges[field.name].max" :disabled="locked" class="w-32 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-100 disabled:opacity-50" />
        </label>
        <button type="submit" :disabled="locked" class="rounded-lg border border-cyan-500/30 px-3 py-1.5 text-[11px] text-cyan-200 hover:bg-cyan-500/10 disabled:opacity-50"><Save class="mr-1 inline h-3 w-3" aria-hidden="true" />Save limits</button>
      </form>
      <div class="flex flex-wrap gap-2">
        <button type="button" :disabled="browser.state.value !== 'on'" class="rounded-lg border border-slate-700 px-3 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-50" @click="browser.showTest"><Send class="mr-1 inline h-3 w-3" aria-hidden="true" />Test in this browser</button>
        <button v-if="settings.desktop" type="button" :disabled="locked" class="rounded-lg border border-slate-700 px-3 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-50" @click="testDesktop"><Send class="mr-1 inline h-3 w-3" aria-hidden="true" />Test on the desktop</button>
      </div>
    </template>
  </section>
</template>
