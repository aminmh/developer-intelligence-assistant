<script setup lang="ts">
import { ref, computed, onMounted } from 'vue';
import { Server, RefreshCw, Gauge, Zap } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';

// --- LLM provider status ----------------------------------------------------

const llmHealth = ref<any>(null);
const loadingHealth = ref(false);

const fetchHealth = async () => {
  loadingHealth.value = true;
  try {
    const res = await makeRequest('/api/health/llm');
    const data = await res.json();
    llmHealth.value = res.ok ? data : null;
  } catch {
    llmHealth.value = null;
  } finally {
    loadingHealth.value = false;
  }
};

// Backend may return health nested ({ ollama, remote }) or flat — normalize both.
const ollamaHealth = computed(() => {
  const h = llmHealth.value;
  if (!h) return null;
  return h.ollama ?? h.local ?? h;
});
const ollamaOnline = computed(() => {
  const h = ollamaHealth.value;
  if (!h) return false;
  return Boolean(h.online ?? h.reachable ?? h.connected ?? h.ollama_online);
});
const ollamaModelCount = computed(() => {
  const h = ollamaHealth.value;
  if (!h) return 0;
  if (Array.isArray(h.models)) return h.models.length;
  const n = Number(h.models ?? h.modelCount ?? h.count ?? h.ollama_models ?? 0);
  return Number.isFinite(n) ? n : 0;
});
const remoteHealth = computed(() => {
  const h = llmHealth.value;
  if (!h) return null;
  return h.remote ?? h.gpu ?? null;
});
const remoteConfigured = computed(() => {
  const h = remoteHealth.value;
  if (!h) return false;
  return Boolean(
    h.configured ?? h.online != null ?? h.reachable != null ?? Boolean(h.model ?? h.serving_model ?? h.baseUrl ?? h.llmRemoteBaseUrl),
  );
});
const remoteOnline = computed(() => {
  const h = remoteHealth.value;
  if (!h) return false;
  return Boolean(h.online ?? h.reachable ?? h.remote_online);
});
const remoteServingModel = computed(() => {
  const h = remoteHealth.value;
  if (!h) return '';
  return String(h.model ?? h.serving_model ?? h.remote_model ?? '');
});

onMounted(fetchHealth);
</script>

<template>
  <!-- ============ LLM Providers ============ -->
  <div class="space-y-3">
    <div class="flex items-center gap-2">
      <span class="w-1 h-3.5 bg-indigo-500 rounded-full"></span>
      <h4 class="text-[11px] font-bold text-slate-400 uppercase tracking-widest">LLM Providers</h4>
    </div>
    <!-- LLM Provider Status -->
    <div class="bg-slate-900/30 border border-slate-800 rounded-2xl p-6 space-y-4">
      <h4 class="text-xs font-bold text-slate-200 uppercase tracking-wider flex items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <span class="flex items-center gap-2">
          <Gauge class="w-4 h-4 text-indigo-400" />
          LLM Provider Status
        </span>
        <button
          type="button"
          @click="fetchHealth"
          class="text-[10px] text-slate-400 hover:text-indigo-300 flex items-center gap-1 font-mono"
          :disabled="loadingHealth"
        >
          <RefreshCw class="w-3 h-3" :class="loadingHealth ? 'animate-spin' : ''" />
          refresh
        </button>
      </h4>

      <div v-if="loadingHealth" class="flex items-center gap-2 text-[10px] text-slate-400 font-mono">
        <RefreshCw class="w-3.5 h-3.5 animate-spin" />
        checking…
      </div>
      <div v-else-if="!llmHealth" class="text-[10px] text-slate-500 font-mono">
        Health endpoint unavailable.
      </div>
      <div v-else class="space-y-3">
        <div class="flex items-center justify-between gap-3">
          <span class="text-xs text-slate-400 font-mono flex items-center gap-1.5">
            <Server class="w-3.5 h-3.5 text-indigo-400" />
            Local Ollama
          </span>
          <span
            class="px-2 py-0.5 rounded-full border text-[10px] font-mono"
            :class="ollamaOnline
              ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30'
              : 'bg-rose-500/10 text-rose-400 border-rose-500/30'"
          >
            {{ ollamaOnline ? `connected (${ollamaModelCount} models)` : 'offline' }}
          </span>
        </div>
        <div class="flex items-center justify-between gap-3">
          <span class="text-xs text-slate-400 font-mono flex items-center gap-1.5">
            <Zap class="w-3.5 h-3.5 text-indigo-400" />
            External OpenAI-Compatible
          </span>
          <span
            v-if="!remoteConfigured"
            class="px-2 py-0.5 rounded-full border text-[10px] font-mono bg-slate-800/40 text-slate-400 border-slate-700"
          >
            not configured
          </span>
          <span
            v-else-if="remoteOnline"
            class="px-2 py-0.5 rounded-full border text-[10px] font-mono bg-emerald-500/10 text-emerald-400 border-emerald-500/30"
          >
            connected — serving {{ remoteServingModel || 'remote model' }}
          </span>
          <span
            v-else
            class="px-2 py-0.5 rounded-full border text-[10px] font-mono bg-amber-500/10 text-amber-400 border-amber-500/30"
          >
            configured but unreachable — check URL, key and model
          </span>
        </div>
      </div>
    </div>
  </div>
</template>
