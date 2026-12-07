<script setup lang="ts">
/**
 * Release gate for the selected candidate commit (@.archcore/release/release-readiness-gate.spec.md).
 * Reads the outcome a CI job enforces, lets an operator accept findings that need acceptance and record
 * the commit an environment runs. The service decides; a block cannot be accepted here.
 * When the project has no contract file or rule pack, findings inferred from code are marked, and the rules the
 * model drafted or the boundary rules the gate suggests can be saved (@.archcore/release/release-gate-gap-handling.spec.md).
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { useProjectScope } from '../../composables/useProjectScope';
import {
  acceptanceBody, branchOption, branchesToFetch, draftedRuleBody, fallbackBaseline, fetchModeFor, gateLinkFrom, gatePath, groupFindings,
  inferredBy, needsGitSource, outcomeView, progressRows, replacementReady, shouldPoll, withSuggestion,
  type BoundaryRule, type BoundarySuggestion, type BranchList, type DraftedRule, type Gate, type GateFinding,
} from '../../utils/releaseGate';

const props = defineProps<{ projectId: string; candidateCommit: string }>();

const environment = ref('production');
const candidate = ref(props.candidateCommit);
const baseline = ref('');
const gate = ref<Gate | null>(null);
const busy = ref(false);
const error = ref('');
const notice = ref('');
const drafts = reactive<Record<string, { reason: string; days: number; open: boolean }>>({});
const recordCommit = ref('');
// Branch choices for both sides (@.archcore/release/release-gate-branch-input.spec.md clauses 8-12).
const branches = ref<BranchList | null>(null);
const branchOptions = computed(() => (branches.value?.branches ?? []).map((row) => branchOption(row, branches.value!.source)));
// Unindexed branches (clauses 13-18): fetched without asking when the picker is on latest; on an older revision the
// panel asks whether to add a new revision or replace the picked one. A replacement removes the picked revision only
// after the new candidate is indexed, through the revision removal route (project administrators).
const scope = useProjectScope();
const fetchMode = computed(() => fetchModeFor(scope.revision.value));
const pickedRevision = computed(() => (scope.revision.value === 'latest' ? null : scope.resolvedRevision.value));
const pendingReplace = ref<{ projectId: string; revisionId: string; label: string } | null>(null);
const askToFetch = computed(() => gate.value?.reason === 'branch_not_indexed' && !pendingReplace.value);
const progress = computed(() => (gate.value ? progressRows(gate.value) : []));
const gitSourceLink = computed(() => `/?tab=files&panel=git-source&project=${encodeURIComponent(props.projectId)}`);
async function loadBranches() {
  branches.value = null;
  if (!props.projectId) return;
  try {
    const response = await makeRequest(`/api/release/projects/${encodeURIComponent(props.projectId)}/branches`);
    if (response.ok) branches.value = await response.json();
  } catch { /* the fields still take a typed branch or commit */ }
}
const saved = reactive<Record<string, boolean>>({});  // drafted rules and suggestions saved since the gate was read
let timer: ReturnType<typeof setTimeout> | null = null;

// The gate the user last read for this project, so coming back to the tab (or reloading) shows it again instead of an empty form.
// Reading is idempotent: it finds the regression check that already exists for the pair.
const rememberKey = () => `releaseGate:${props.projectId}`;
const remember = () => {
  try { sessionStorage.setItem(rememberKey(), JSON.stringify({ candidate: candidate.value, environment: environment.value, baseline: baseline.value })); } catch { /* optional */ }
};
// A commit status or CI link names the gate to open, and optionally one finding to accept (automation spec 11-13).
// It waits for the linked project to be selected, then wins over the remembered gate.
let link = gateLinkFrom(window.location.search);
const focusFinding = ref('');
let linkedProject = '';  // the commit a link opened stays until another project is chosen
const openLink = async () => {
  if (!link || !props.projectId || (link.project && link.project !== props.projectId)) return;
  const { candidate: sha, environment: env, finding } = link;
  link = null;
  linkedProject = props.projectId;
  candidate.value = sha; environment.value = env; baseline.value = '';
  await read();
  const target = gate.value?.findings.find((f) => f.finding_id === finding);
  if (!target) return;
  focusFinding.value = finding;
  if (target.effect === 'needs_acceptance' && !target.acceptance) draftFor(target).open = true;
  await nextTick();
  document.getElementById(`gate-finding-${finding}`)?.scrollIntoView({ block: 'center' });
};
onMounted(() => {
  void loadBranches();
  if (link) { void openLink(); return; }
  try {
    const saved = JSON.parse(sessionStorage.getItem(rememberKey()) || 'null');
    if (!saved || typeof saved.candidate !== 'string' || !saved.candidate) return;
    candidate.value = saved.candidate;
    environment.value = typeof saved.environment === 'string' ? saved.environment : environment.value;
    baseline.value = typeof saved.baseline === 'string' ? saved.baseline : '';
    void read(true);
  } catch { /* nothing remembered */ }
});

watch(() => props.candidateCommit, (value) => {
  if (link || linkedProject === props.projectId) return;
  candidate.value = value; gate.value = null;
});
watch(() => props.projectId, () => {
  void loadBranches();
  if (link) { void openLink(); return; }
  if (linkedProject === props.projectId) return;
  linkedProject = ''; gate.value = null; focusFinding.value = '';
});
onBeforeUnmount(() => { if (timer) clearTimeout(timer); });

const view = computed(() => (gate.value ? outcomeView(gate.value) : null));
const groups = computed(() => groupFindings(gate.value?.findings ?? []));
const TONE: Record<string, string> = {
  good: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200', warn: 'border-amber-500/40 bg-amber-500/10 text-amber-200',
  bad: 'border-rose-500/40 bg-rose-500/10 text-rose-200', unknown: 'border-slate-600 bg-slate-800/60 text-slate-200',
};
const STATUS: Record<string, string> = {
  passed: 'text-emerald-300', failed: 'text-rose-300', skipped: 'text-slate-400', unavailable: 'text-amber-300',
};
const SOURCE: Record<string, string> = { request: 'named in this request', recorded: 'recorded by an operator',
  deployment: 'running in the environment', branch: 'the newest indexed commit of the branch' };
const short = (sha?: string | null) => (sha ? sha.slice(0, 12) : '—');
const draftFor = (finding: GateFinding) => (drafts[finding.finding_id] ??= { reason: '', days: 14, open: false });

async function detail(response: Response, fallback: string) {
  const data = await response.json().catch(() => ({}));
  return typeof data.detail === 'string' ? data.detail : typeof data.error === 'string' ? data.error : fallback;
}

async function read(quiet = false) {
  if (timer) { clearTimeout(timer); timer = null; }
  let path: string;
  try {
    path = gatePath(props.projectId, { candidate: candidate.value, environment: environment.value, baseline: baseline.value }, fetchMode.value);
  } catch (exc: any) { error.value = exc.message; return; }
  if (!quiet) { busy.value = true; error.value = ''; notice.value = ''; }
  try {
    const response = await makeRequest(path);
    if (!response.ok) { error.value = await detail(response, 'The release gate is unavailable.'); return; }
    gate.value = await response.json();
    // Clause 12: with nothing deployed or recorded, compare with the default branch instead of stopping.
    const fallback = !baseline.value.trim() && gate.value ? fallbackBaseline(gate.value, branches.value) : null;
    if (fallback) {
      baseline.value = fallback;
      notice.value = `Nothing is deployed or recorded in ${environment.value.trim()}, so the baseline is the default branch ${fallback}.`;
      return await read(true);
    }
    remember();
    if (pendingReplace.value && gate.value && replacementReady(gate.value)) await finishReplace();
    if (gate.value && shouldPoll(gate.value)) timer = setTimeout(() => void read(true), 5000);
  } catch {
    error.value = 'The release gate is unavailable.';
  } finally {
    busy.value = false;
  }
}

/** Clause 16: index the named branches' heads; every existing revision stays unless a replacement removes one. */
async function fetchNamedBranches(): Promise<boolean> {
  const names = branchesToFetch({ candidate: candidate.value, baseline: baseline.value });
  if (!names.length) return false;
  const response = await makeRequest(`/api/release/projects/${encodeURIComponent(props.projectId)}/branches/fetch`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ branches: names }),
  });
  if (!response.ok) { error.value = await detail(response, 'The branches could not be fetched.'); return false; }
  return true;
}

async function chooseNewRevision() {
  busy.value = true; error.value = ''; notice.value = '';
  try {
    if (!await fetchNamedBranches()) return;
    notice.value = 'Fetching the branch as a new revision. The gate refreshes when it is indexed.';
  } finally { busy.value = false; }
  await read(true);
}

async function chooseReplace() {
  const picked = pickedRevision.value;
  if (!picked?.revision_id) return;
  const label = (picked.commit_sha || picked.revision_id).slice(0, 12);
  if (!window.confirm(`Replace revision ${label}? The branch is fetched as a new revision; once it is indexed, revision ${label} `
    + 'is removed with its index data, regression checks and acceptances. This cannot be undone.')) return;
  busy.value = true; error.value = ''; notice.value = '';
  try {
    if (!await fetchNamedBranches()) return;
    pendingReplace.value = { projectId: props.projectId, revisionId: picked.revision_id, label };
    notice.value = `Fetching the branch. Revision ${label} is removed once the new revision is indexed.`;
  } finally { busy.value = false; }
  await read(true);
}

/** Clause 17 and F5: remove the picked revision now that its replacement is indexed, then follow latest. */
async function finishReplace() {
  const target = pendingReplace.value;
  if (!target) return;
  pendingReplace.value = null;
  const response = await makeRequest(`/api/code-quality/projects/${encodeURIComponent(target.projectId)}/revisions/${encodeURIComponent(target.revisionId)}`,
    { method: 'DELETE' });
  if (!response.ok) {
    error.value = `The new revision is ready, but revision ${target.label} was not removed: ${await detail(response, 'removal failed.')}`;
    return;
  }
  scope.select(target.projectId, 'latest');
  await scope.load();
  notice.value = `Revision ${target.label} was replaced by the new revision of the branch.`;
}

async function accept(finding: GateFinding) {
  if (!gate.value?.check_id) return;
  const draft = draftFor(finding);
  let body;
  try { body = acceptanceBody(gate.value.check_id, finding.finding_id, draft.reason, Number(draft.days)); }
  catch (exc: any) { error.value = exc.message; return; }
  busy.value = true; error.value = '';
  try {
    const response = await makeRequest(`/api/release/projects/${encodeURIComponent(props.projectId)}/acceptances`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    if (!response.ok) { error.value = await detail(response, 'The finding could not be accepted.'); return; }
    delete drafts[finding.finding_id];
    notice.value = 'Accepted. The gate below is read again.';
  } finally {
    busy.value = false;
  }
  await read(true);
}

async function saveDraftedRule(rule: DraftedRule) {
  busy.value = true; error.value = ''; notice.value = '';
  try {
    const response = await makeRequest('/api/code-quality/rules', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(draftedRuleBody(props.projectId, rule)),
    });
    if (!response.ok) { error.value = await detail(response, 'The rule set could not be saved.'); return; }
    saved[`rule:${rule.pack_id}`] = true;
    notice.value = 'Saved as a project rule pack. Later checks run it as a confirmed rule, so an ERROR match will block; '
      + 'the model no longer drafts rules for this project while a pack is enabled.';
  } finally {
    busy.value = false;
  }
}

async function saveSuggestion(suggestion: BoundarySuggestion) {
  const path = `/api/regression/projects/${encodeURIComponent(props.projectId)}/boundary-rules`;
  busy.value = true; error.value = ''; notice.value = '';
  try {
    const current = await makeRequest(path);
    if (!current.ok) { error.value = await detail(current, 'Boundary rules are unavailable.'); return; }
    const rules: BoundaryRule[] = (await current.json()).rules ?? [];
    const response = await makeRequest(path, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rules: withSuggestion(rules, suggestion) }),
    });
    if (!response.ok) { error.value = await detail(response, 'The boundary rule could not be saved.'); return; }
    saved[`boundary:${suggestion.rule_id}`] = true;
    notice.value = `Saved boundary rule ${suggestion.rule_id} (severity ${suggestion.severity}). Later checks evaluate it.`;
  } finally {
    busy.value = false;
  }
}

async function recordBaseline() {
  const commit = recordCommit.value.trim();
  busy.value = true; error.value = ''; notice.value = '';
  try {
    const response = await makeRequest(
      `/api/release/projects/${encodeURIComponent(props.projectId)}/baselines/${encodeURIComponent(environment.value.trim())}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ commit_sha: commit }),
      });
    if (!response.ok) { error.value = await detail(response, 'The baseline could not be recorded.'); return; }
    notice.value = `Recorded ${short(commit)} as the commit running in ${environment.value.trim()}.`;
    recordCommit.value = '';
  } finally {
    busy.value = false;
  }
  if (gate.value) await read(true);
}
</script>

<template>
  <section class="rounded-2xl border border-slate-800 bg-slate-900/65 p-5 sm:p-6" aria-label="Release gate">
    <h3 class="text-lg font-semibold">Release gate</h3>
    <p class="mt-1 text-xs text-slate-500">
      May this commit replace what runs in an environment? The answer is built from the regression check between the deployed
      commit and this one. A CI job reads the same answer; only confirmed contract breaks, new Semgrep findings of blocking
      severity and broken boundary rules block a release. When the project has no contract file or rule pack, findings
      inferred from code need acceptance instead: they never block.
    </p>

    <form class="mt-4 grid gap-3 sm:grid-cols-[10rem_1fr_1fr_auto] sm:items-end" @submit.prevent="read()">
      <label class="text-xs text-slate-400">Environment
        <input v-model="environment" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm" maxlength="64" required />
      </label>
      <label class="min-w-0 text-xs text-slate-400">Candidate
        <input v-model="candidate" list="gate-candidate-branches" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 font-mono text-sm"
               spellcheck="false" autocomplete="off" placeholder="Choose a branch or enter a full commit SHA" required />
        <datalist id="gate-candidate-branches"><option v-for="option in branchOptions" :key="option.value" :value="option.value" :label="option.label" /></datalist>
      </label>
      <label class="min-w-0 text-xs text-slate-400">Baseline (optional)
        <input v-model="baseline" list="gate-baseline-branches" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 font-mono text-sm"
               spellcheck="false" autocomplete="off" placeholder="Empty: the deployed commit. Or a branch or SHA" />
        <datalist id="gate-baseline-branches"><option v-for="option in branchOptions" :key="option.value" :value="option.value" :label="option.label" /></datalist>
      </label>
      <button type="submit" class="min-h-10 rounded-lg bg-indigo-500 px-4 text-sm font-medium text-white disabled:opacity-50"
              :disabled="busy || !projectId">{{ busy ? 'Reading…' : 'Read gate' }}</button>
    </form>
    <p v-if="branches?.source === 'indexed_only'" class="mt-2 text-xs text-amber-300">{{ branches.reason }}</p>
    <p v-else-if="branches?.truncated" class="mt-2 text-xs text-slate-500">The list shows the repository's first 500 branches; type any other name.</p>
    <p v-if="error" class="mt-3 text-sm text-rose-300" role="alert">{{ error }}</p>
    <p v-if="notice" class="mt-3 text-sm text-emerald-300" role="status">{{ notice }}</p>

    <template v-if="gate && view">
      <div class="mt-5 rounded-xl border p-4" :class="TONE[view.tone]" role="status">
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span class="text-base font-semibold">{{ view.label }}</span>
          <span class="font-mono text-xs opacity-80">{{ gate.outcome }} · {{ gate.reason }}</span>
        </div>
        <p class="mt-1 text-sm">{{ view.detail }}</p>
        <p v-if="gate.message && gate.outcome === 'incomplete'" class="mt-1 text-xs opacity-80">{{ gate.message }}</p>
        <ul v-if="progress.length" class="mt-3 space-y-2" aria-label="Progress">
          <li v-for="row in progress" :key="row.key" class="text-xs">
            <div class="flex flex-wrap justify-between gap-x-3 opacity-90">
              <span class="font-medium">{{ row.label }}</span>
              <span>{{ row.stage }}<template v-if="!row.indeterminate"> · {{ row.percent }}%</template></span>
            </div>
            <div class="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-800" role="progressbar" aria-valuemin="0" aria-valuemax="100"
                 :aria-valuenow="row.indeterminate ? undefined : row.percent" :aria-label="`${row.label}: ${row.stage}`">
              <div v-if="row.indeterminate" class="gate-progress-moving h-full w-1/3 rounded-full bg-indigo-400"></div>
              <div v-else class="h-full rounded-full bg-indigo-400 transition-[width] duration-700" :style="{ width: `${row.percent}%` }"></div>
            </div>
          </li>
          <li class="text-[11px] opacity-70">Refreshes every few seconds. Indexing a revision can take several minutes.</li>
        </ul>
        <div v-if="askToFetch" class="mt-3 rounded-lg border border-amber-400/40 bg-slate-950/40 p-3 text-sm text-slate-200" role="group" aria-label="Fetch the branch">
          <p>Do you need a new revision or replace it with the updated version from the Git source?</p>
          <p v-if="pickedRevision" class="mt-1 text-xs text-slate-400">The picker is on revision {{ (pickedRevision.commit_sha || pickedRevision.revision_id).slice(0, 12) }}, not the latest.</p>
          <div class="mt-2 flex flex-wrap gap-2">
            <button type="button" class="min-h-9 rounded-lg bg-indigo-500 px-3 text-xs font-medium text-white disabled:opacity-50" :disabled="busy" @click="chooseNewRevision">New revision</button>
            <button v-if="pickedRevision?.revision_id" type="button" class="min-h-9 rounded-lg border border-rose-400/50 px-3 text-xs text-rose-200 disabled:opacity-50" :disabled="busy" @click="chooseReplace">Replace this revision</button>
            <button type="button" class="min-h-9 rounded-lg border border-slate-700 px-3 text-xs" :disabled="busy" @click="gate = null">Cancel</button>
          </div>
        </div>
        <p v-if="needsGitSource(gate)" class="mt-2 text-sm">
          <a :href="gitSourceLink" class="font-medium underline">Connect a Git source</a> to fetch this branch, then read the gate again.
        </p>
        <p v-if="pendingReplace" class="mt-1 text-xs opacity-80">Revision {{ pendingReplace.label }} is removed once the new revision is indexed.</p>
        <p v-if="gate.remote_note" class="mt-1 text-xs opacity-80">The repository could not be read, so the newest indexed commit was used: {{ gate.remote_note }}</p>
        <p v-if="gate.deployed_commits?.length" class="mt-1 font-mono text-xs opacity-80">Running: {{ gate.deployed_commits.map(short).join(', ') }}</p>
      </div>

      <dl class="mt-3 grid gap-x-6 gap-y-1 text-xs text-slate-400 sm:grid-cols-2">
        <div><dt class="inline">Baseline: </dt><dd class="inline font-mono text-slate-200">{{ short(gate.baseline?.commit_sha) }}<template v-if="gate.baseline?.branch"> ({{ gate.baseline.branch }})</template></dd>
          <span v-if="gate.baseline"> ({{ SOURCE[gate.baseline.source] }}<template v-if="gate.baseline.recorded_by"> by {{ gate.baseline.recorded_by }}</template>)</span></div>
        <div><dt class="inline">Candidate: </dt><dd class="inline font-mono text-slate-200">{{ short(gate.candidate?.commit_sha) }}<template v-if="gate.candidate?.branch"> ({{ gate.candidate.branch }})</template></dd></div>
        <div v-if="gate.check_id" class="min-w-0"><dt class="inline">Regression check: </dt><dd class="inline break-all font-mono text-slate-200">{{ gate.check_id }}</dd></div>
        <div v-if="gate.policy_version"><dt class="inline">Policy: </dt><dd class="inline text-slate-200">v{{ gate.policy_version }}</dd></div>
      </dl>

      <h4 class="mt-6 text-sm font-semibold">Checks</h4>
      <ul class="mt-2 divide-y divide-slate-800 rounded-lg border border-slate-800 text-xs">
        <li v-for="check in gate.checks" :key="check.name" class="flex flex-wrap gap-x-3 gap-y-1 px-3 py-2">
          <span class="w-24 font-mono text-slate-300">{{ check.name }}</span>
          <span class="w-20 font-medium" :class="STATUS[check.status]">{{ check.status }}</span>
          <span class="min-w-0 flex-1 text-slate-400">{{ check.reason }}</span>
        </li>
      </ul>

      <template v-for="section in ([
        ['Blocks this release', groups.blocks, 'Fix these; a blocking finding cannot be accepted.'],
        ['Needs acceptance', groups.pending, 'An operator may accept each with a reason. The acceptance holds for this check only and expires.'],
        ['Accepted', groups.accepted, ''],
        ['Advisory', groups.advisory, 'Model judgments, Sentry history and uncovered code: they inform, never decide.'],
      ] as const)" :key="section[0]">
        <template v-if="section[1].length">
          <h4 class="mt-6 text-sm font-semibold">{{ section[0] }} ({{ section[1].length }})</h4>
          <p v-if="section[2]" class="mt-1 text-xs text-slate-500">{{ section[2] }}</p>
          <ul class="mt-2 space-y-2">
            <li v-for="finding in section[1]" :id="`gate-finding-${finding.finding_id}`" :key="finding.finding_id"
                class="rounded-lg border p-3 text-xs" :class="finding.finding_id === focusFinding ? 'border-amber-400/70' : 'border-slate-800'">
              <div class="flex flex-wrap items-center gap-2">
                <span class="rounded-full bg-slate-800 px-2 py-0.5 text-slate-300">{{ finding.category.replace(/_/g, ' ') }}</span>
                <span class="text-slate-400">{{ finding.severity }} · {{ finding.confidence }}</span>
                <span v-if="inferredBy(finding)" class="rounded-full border border-amber-500/40 px-2 py-0.5 text-amber-200"
                      title="No contract file or rule pack covers this; it was derived from code and never blocks.">{{ inferredBy(finding) }}</span>
              </div>
              <p class="mt-1.5 break-words text-sm text-slate-200">{{ finding.summary }}</p>
              <details v-if="finding.evidence.length" class="mt-1">
                <summary class="cursor-pointer text-slate-400">Evidence</summary>
                <pre class="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-950/70 p-2 font-mono text-[11px] text-slate-300">{{ JSON.stringify(finding.evidence, null, 2) }}</pre>
              </details>
              <p v-if="finding.acceptance" class="mt-1.5 text-emerald-300">
                Accepted by {{ finding.acceptance.user }} until {{ new Date(finding.acceptance.expires_at).toLocaleDateString() }}: {{ finding.acceptance.reason }}
              </p>
              <template v-else-if="finding.effect === 'needs_acceptance'">
                <button v-if="!draftFor(finding).open" type="button" class="mt-2 min-h-9 rounded-lg border border-slate-700 px-3 text-xs"
                        @click="draftFor(finding).open = true">Accept…</button>
                <form v-else class="mt-2 grid gap-2 sm:grid-cols-[1fr_6rem_auto] sm:items-end" @submit.prevent="accept(finding)">
                  <label class="text-slate-400">Reason
                    <input v-model="draftFor(finding).reason" maxlength="500" required class="mt-1 min-h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm" />
                  </label>
                  <label class="text-slate-400">Days
                    <input v-model.number="draftFor(finding).days" type="number" min="1" max="90" required class="mt-1 min-h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 text-sm" />
                  </label>
                  <button type="submit" class="min-h-9 rounded-lg bg-amber-500/90 px-3 text-xs font-medium text-slate-950 disabled:opacity-50" :disabled="busy">Accept finding</button>
                </form>
              </template>
            </li>
          </ul>
        </template>
      </template>
      <template v-if="gate.drafted_rules?.length">
        <h4 class="mt-6 text-sm font-semibold">Rules drafted for this change ({{ gate.drafted_rules.length }})</h4>
        <p class="mt-1 text-xs text-slate-500">
          The project enables no rule pack, so the model drafted these rules and Semgrep ran them on both commits. Save one as
          a project rule pack to keep it: later checks run it as a confirmed rule.
        </p>
        <ul class="mt-2 space-y-2">
          <li v-for="rule in gate.drafted_rules" :key="rule.pack_id" class="rounded-lg border border-slate-800 p-3 text-xs">
            <p class="text-sm text-slate-200">{{ rule.title || rule.request }}</p>
            <p class="mt-1 text-slate-400">{{ rule.request }}<template v-if="rule.symbol"> · from {{ rule.symbol }}</template></p>
            <p v-if="rule.explanation" class="mt-1 text-slate-500">{{ rule.explanation }}</p>
            <details class="mt-1">
              <summary class="cursor-pointer text-slate-400">Rule YAML</summary>
              <pre class="mt-1 max-h-64 overflow-auto whitespace-pre rounded bg-slate-950/70 p-2 font-mono text-[11px] text-slate-300">{{ rule.yaml }}</pre>
            </details>
            <p v-if="saved[`rule:${rule.pack_id}`]" class="mt-2 text-emerald-300">Saved as a project rule pack.</p>
            <button v-else type="button" class="mt-2 min-h-9 rounded-lg border border-slate-700 px-3 disabled:opacity-50"
                    :disabled="busy || !projectId" @click="saveDraftedRule(rule)">Save as project rule pack</button>
          </li>
        </ul>
      </template>

      <template v-if="gate.suggestions?.length">
        <h4 class="mt-6 text-sm font-semibold">Suggested boundary rules ({{ gate.suggestions.length }})</h4>
        <p class="mt-1 text-xs text-slate-500">
          The project has no boundary rules. These keep the dependency direction the deployed commit already has. They are
          not checked until you save them.
        </p>
        <ul class="mt-2 space-y-2">
          <li v-for="suggestion in gate.suggestions" :key="suggestion.rule_id" class="rounded-lg border border-slate-800 p-3 text-xs">
            <p class="font-mono text-sm text-slate-200">{{ suggestion.kind }} {{ suggestion.from }} → {{ suggestion.to }}</p>
            <p class="mt-1 text-slate-400">{{ suggestion.message }}<template v-if="suggestion.basis"> ({{ suggestion.basis.base_edges }} dependencies today)</template></p>
            <p v-if="saved[`boundary:${suggestion.rule_id}`]" class="mt-2 text-emerald-300">Saved with severity {{ suggestion.severity }}.</p>
            <button v-else type="button" class="mt-2 min-h-9 rounded-lg border border-slate-700 px-3 disabled:opacity-50"
                    :disabled="busy || !projectId" @click="saveSuggestion(suggestion)">Save rule</button>
          </li>
        </ul>
      </template>
    </template>

    <details class="mt-6 rounded-lg border border-slate-800 p-3 text-xs">
      <summary class="cursor-pointer text-sm font-semibold text-slate-200">Record the commit running in {{ environment || 'an environment' }}</summary>
      <p class="mt-2 text-slate-500">
        Operators record which commit runs in an environment when the runtime monitor cannot tell, or reports more than one.
        A recorded commit is used as the baseline until a newer one is recorded.
      </p>
      <form class="mt-3 flex flex-wrap items-end gap-2" @submit.prevent="recordBaseline">
        <label class="min-w-0 flex-1 text-slate-400">Deployed commit
          <input v-model="recordCommit" spellcheck="false" required class="mt-1 min-h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-2 font-mono text-sm" />
        </label>
        <button type="submit" class="min-h-9 rounded-lg border border-slate-700 px-3 disabled:opacity-50" :disabled="busy || !projectId">Record baseline</button>
      </form>
    </details>
  </section>
</template>

<style scoped>
@keyframes gate-progress-move { from { transform: translateX(-100%); } to { transform: translateX(300%); } }
.gate-progress-moving { animation: gate-progress-move 1.4s ease-in-out infinite; }
@media (prefers-reduced-motion: reduce) { .gate-progress-moving { animation: none; width: 100%; opacity: 0.5; } }
</style>
