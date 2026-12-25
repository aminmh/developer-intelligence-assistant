<script setup lang="ts">
/**
 * IDE tokens for the Developer Assistant extensions (VS Code and JetBrains): personal ones, and ones issued to a teammate
 * who has no account here (for example a front-end developer on another network), and project CI tokens for
 * the release gate (.archcore/release/projects-have-ci-tokens-that-never-accept.adr.md).
 * Spec: .archcore/frontend-assist/contract-change-notifications.spec.md
 */
import { computed, onMounted, ref } from 'vue';
import { Copy, KeyRound, Plus, ShieldCheck, Trash2, Users } from 'lucide-vue-next';
import { toastMessage } from '../../composables/useToasts';

type TokenRow = {
  token_id: string; name: string; created_at: string; expires_at: string; last_used_at: string | null;
  kind?: 'personal' | 'teammate' | 'ci'; projects?: string[]; issued_by?: string;
};

const tokens = ref<TokenRow[]>([]);
const name = ref('My editor');
const teammate = ref('');
const teammateProjects = ref('');
const knownProjects = ref<string[]>([]);
const ciProject = ref('');
const created = ref<{ token: string; teammate: string | null; ci?: string } | null>(null);
const busy = ref(false);
const error = toastMessage('error');
const message = toastMessage('success');

const personal = computed(() => tokens.value.filter((row) => !row.kind || row.kind === 'personal'));
const ciTokens = computed(() => tokens.value.filter((row) => row.kind === 'ci'));
const issued = computed(() => tokens.value.filter((row) => row.kind === 'teammate'));
const date = (value: string | null) => (value ? new Date(value).toLocaleString() : 'never');

async function load() {
  const response = await fetch('/api/ide-tokens');
  const data = await response.json().catch(() => ({}));
  if (!response.ok) { error.value = data.detail || 'IDE tokens could not be loaded.'; return; }
  tokens.value = data.tokens || [];
}

async function loadProjects() {
  const response = await fetch('/api/auth/me');
  const data = await response.json().catch(() => ({}));
  knownProjects.value = (data.projects || []).filter((row: any) => row.project_id !== '*' && row.role === 'admin')
    .map((row: any) => row.project_id);
}

async function post(url: string, body: unknown, teammateName: string | null, ci?: string) {
  busy.value = true;
  try {
    const response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) { error.value = data.detail || 'The token could not be created.'; return; }
    created.value = { token: data.token, teammate: teammateName, ci };
    await load();
  } finally { busy.value = false; }
}

const create = () => post('/api/ide-tokens', { name: name.value }, null);
function issue() {
  const projects = teammateProjects.value.split(/[\s,]+/).map((part) => part.trim()).filter(Boolean);
  void post('/api/ide-tokens/teammates', { teammate: teammate.value, projects }, teammate.value.trim());
}

function issueCi() {
  const project = ciProject.value.trim();
  void post('/api/ide-tokens/ci', { project }, null, project);
}

async function revoke(row: TokenRow) {
  const response = await fetch(`/api/ide-tokens/${row.token_id}`, { method: 'DELETE' });
  if (!response.ok) { error.value = 'The token could not be revoked.'; return; }
  message.value = `Revoked “${row.name}”. Extensions using it stop at their next request.`;
  await load();
}

async function copy() {
  if (!created.value) return;
  await navigator.clipboard.writeText(created.value.token);
  message.value = created.value.ci
    ? 'Token copied. Store it as the DIA_TOKEN secret of the project\'s CI.'
    : created.value.teammate
    ? 'Token copied. Send it to your teammate privately, with the public IDE address.'
    : 'Token copied. In your editor, run “Sign in” of Developer Assistant and paste it there.';
}

onMounted(() => { void load(); void loadProjects(); });
</script>

<template>
  <section class="rounded-2xl border border-slate-800 bg-slate-900/40 p-5 space-y-4">
    <div>
      <h3 class="text-lg font-bold text-white flex items-center gap-2"><KeyRound class="w-5 h-5 text-cyan-400" /> IDE tokens</h3>
      <p class="text-xs text-slate-400 mt-1">
        The extensions for VS Code and JetBrains IDEs use a token to warn, inside the editor, when a back-end change to an API contract
        affects a front-end project. A token only reads contract changes. It expires after 90 days.
      </p>
    </div>

    <h4 class="text-sm font-semibold text-slate-200">Your tokens</h4>
    <form class="flex items-end gap-3" @submit.prevent="create">
      <label class="text-xs text-slate-400 flex-1">Token name
        <input v-model="name" maxlength="80" class="field" placeholder="PhpStorm on my laptop" />
      </label>
      <button type="submit" :disabled="busy" class="px-3 py-2 rounded-lg bg-indigo-600 text-white text-xs font-semibold disabled:opacity-50">
        <Plus class="w-3.5 h-3.5 inline mr-1" />Create token
      </button>
    </form>

    <div v-if="created" class="rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 space-y-2" role="status">
      <p class="text-xs text-amber-200 font-semibold">
        Copy this token now. It is not shown again.<template v-if="created.teammate"> Send it to {{ created.teammate }} privately.</template>
        <template v-if="created.ci"> Store it as the <code>DIA_TOKEN</code> secret of {{ created.ci }}'s CI.</template>
      </p>
      <div class="flex items-center gap-2">
        <code class="flex-1 truncate rounded-lg bg-slate-950/70 px-3 py-2 text-xs text-slate-100 font-mono">{{ created.token }}</code>
        <button type="button" class="px-3 py-2 rounded-lg border border-slate-700 text-xs text-slate-200" @click="copy">
          <Copy class="w-3.5 h-3.5 inline mr-1" />Copy
        </button>
      </div>
      <p v-if="created.teammate" class="text-xs text-slate-300">
        Your teammate enters your public IDE address and this token under “Sign in” of the extension. In VS Code the
        address is the setting <code>developerAssistant.serverUrl</code>. Their projects are picked automatically.
      </p>
    </div>

    <table v-if="personal.length" class="w-full text-xs text-slate-300">
      <thead class="text-left text-slate-500">
        <tr><th class="py-1.5 font-medium">Name</th><th class="font-medium">Created</th><th class="font-medium">Last used</th><th class="font-medium">Expires</th><th></th></tr>
      </thead>
      <tbody>
        <tr v-for="row in personal" :key="row.token_id" class="border-t border-slate-800">
          <td class="py-2">{{ row.name }}</td>
          <td>{{ date(row.created_at) }}</td>
          <td>{{ date(row.last_used_at) }}</td>
          <td>{{ date(row.expires_at) }}</td>
          <td class="text-right">
            <button type="button" class="text-rose-300 hover:text-rose-200" :aria-label="`Revoke ${row.name}`" @click="revoke(row)">
              <Trash2 class="w-3.5 h-3.5 inline" /> Revoke
            </button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else class="text-xs text-slate-500">You have no personal IDE tokens.</p>

    <div class="border-t border-slate-800 pt-4 space-y-3">
      <h4 class="text-sm font-semibold text-slate-200 flex items-center gap-2"><Users class="w-4 h-4 text-cyan-400" /> Tokens for teammates</h4>
      <p class="text-xs text-slate-400">
        For a front-end developer who has no account here. The token reads contract changes for the projects you list,
        and stops working if you revoke it or lose administrator access to them.
      </p>
      <form class="grid grid-cols-[1fr_1fr_auto] items-end gap-3" @submit.prevent="issue">
        <label class="text-xs text-slate-400">Teammate
          <input v-model="teammate" maxlength="80" class="field" placeholder="Sara (front end)" required />
        </label>
        <label class="text-xs text-slate-400">Front-end projects
          <input v-model="teammateProjects" list="ide-token-projects" class="field font-mono" placeholder="skiplanner-web" required />
          <datalist id="ide-token-projects"><option v-for="project in knownProjects" :key="project" :value="project" /></datalist>
        </label>
        <button type="submit" :disabled="busy" class="px-3 py-2 rounded-lg bg-indigo-600 text-white text-xs font-semibold disabled:opacity-50">
          <Plus class="w-3.5 h-3.5 inline mr-1" />Issue token
        </button>
      </form>
      <table v-if="issued.length" class="w-full text-xs text-slate-300">
        <thead class="text-left text-slate-500">
          <tr><th class="py-1.5 font-medium">Teammate</th><th class="font-medium">Projects</th><th class="font-medium">Last used</th><th class="font-medium">Expires</th><th></th></tr>
        </thead>
        <tbody>
          <tr v-for="row in issued" :key="row.token_id" class="border-t border-slate-800">
            <td class="py-2">{{ row.name }}</td>
            <td class="font-mono">{{ (row.projects || []).join(', ') }}</td>
            <td>{{ date(row.last_used_at) }}</td>
            <td>{{ date(row.expires_at) }}</td>
            <td class="text-right">
              <button type="button" class="text-rose-300 hover:text-rose-200" :aria-label="`Revoke ${row.name}`" @click="revoke(row)">
                <Trash2 class="w-3.5 h-3.5 inline" /> Revoke
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="border-t border-slate-800 pt-4 space-y-3">
      <h4 class="text-sm font-semibold text-slate-200 flex items-center gap-2"><ShieldCheck class="w-4 h-4 text-cyan-400" /> Tokens for CI</h4>
      <p class="text-xs text-slate-400">
        For the release gate step in a project's pipeline. The token reads that project's release gate, may start a
        regression check and records the commit a deploy put in an environment. It never accepts findings, and stops
        working if it is revoked or you lose access to the project. Every administrator of the project can revoke it.
      </p>
      <form class="grid grid-cols-[1fr_auto] items-end gap-3" @submit.prevent="issueCi">
        <label class="text-xs text-slate-400">Project
          <input v-model="ciProject" list="ide-token-projects" class="field font-mono" placeholder="shop-api" required />
        </label>
        <button type="submit" :disabled="busy" class="px-3 py-2 rounded-lg bg-indigo-600 text-white text-xs font-semibold disabled:opacity-50">
          <Plus class="w-3.5 h-3.5 inline mr-1" />Create CI token
        </button>
      </form>
      <table v-if="ciTokens.length" class="w-full text-xs text-slate-300">
        <thead class="text-left text-slate-500">
          <tr><th class="py-1.5 font-medium">Project</th><th class="font-medium">Created by</th><th class="font-medium">Last used</th><th class="font-medium">Expires</th><th></th></tr>
        </thead>
        <tbody>
          <tr v-for="row in ciTokens" :key="row.token_id" class="border-t border-slate-800">
            <td class="py-2 font-mono">{{ (row.projects || []).join(', ') }}</td>
            <td>{{ row.issued_by || '—' }}</td>
            <td>{{ date(row.last_used_at) }}</td>
            <td>{{ date(row.expires_at) }}</td>
            <td class="text-right">
              <button type="button" class="text-rose-300 hover:text-rose-200" :aria-label="`Revoke ${row.name}`" @click="revoke(row)">
                <Trash2 class="w-3.5 h-3.5 inline" /> Revoke
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>.field{display:block;width:100%;margin-top:.35rem;border-radius:.6rem;border:1px solid rgb(51 65 85);background:#0f172a;color:#e2e8f0;padding:.55rem .7rem;font-size:.75rem}.field:focus{outline:2px solid rgb(99 102 241 / .45)}</style>
