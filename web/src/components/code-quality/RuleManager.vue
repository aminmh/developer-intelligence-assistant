<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { Download, FlaskConical, LoaderCircle, Play, Plus, Save, Sparkles, Trash2, X } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import { toastMessage } from '../../composables/useToasts';

type Scope = 'user' | 'project';
type TestFile = { name: string; content: string };
type TestOutcome = {
  passed: boolean; missing_tests?: boolean; missing_fixtests?: boolean; message?: string;
  rules: Record<string, { passed: boolean; errors: string[]; files: Array<{ file: string; missed_lines: number[]; unexpected_lines: number[] }> }>;
  fixtests?: Array<{ file: string; passed: boolean }>;
};
type RuleSet = {
  rule_id: string; title: string; yaml: string; enabled: boolean; updated_at: string; content_hash: string;
  scope: Scope; project_id: string | null; owned: boolean; tests: Record<string, string>; test_result: TestOutcome | null;
};
type PreviewFinding = { rule: string; category: string; severity: string; file: string; line: number; message: string; fix_diff?: string };
type Preview = { revision_id: string; commit_sha?: string; scanned_files: number; truncated?: boolean; reason?: string; suppressed?: number; sarif?: string; findings: PreviewFinding[] };
type Draft = { title: string; yaml: string; tests: Record<string, string>; explanation: string; passed: boolean;
  problem: string | null; test_result: TestOutcome | null; attempts: number; model: string };
const props = defineProps<{ projectId: string; revisionId: string }>();
const CATEGORY_OPTIONS = ['security', 'clean_code', 'maintainability', 'reliability', 'performance'];
const LANGUAGE_OPTIONS = ['php', 'python', 'javascript', 'typescript', 'java', 'kotlin', 'go', 'ruby', 'csharp', 'rust',
  'swift', 'scala', 'c', 'cpp', 'vue', 'html', 'sql', 'bash', 'dockerfile', 'yaml', 'json', 'terraform', 'generic'];

const STARTER_RULE = `rules:
  - id: my-rule
    message: Explain what this rule detects.
    severity: WARNING
    languages: [python]
    pattern: "..."
    metadata:
      category: reliability
`;
const STARTER_TEST: TestFile = { name: 'cases.py', content: '# ruleid: my-rule\n...\n\n# ok: my-rule\n...\n' };

const rules = ref<RuleSet[]>([]);
const selectedId = ref('');
const title = ref('');
const scope = ref<Scope>('user');
const ruleYaml = ref(STARTER_RULE);
const testFiles = ref<TestFile[]>([{ ...STARTER_TEST }]);
const loading = ref(false);
const saving = ref(false);
const previewing = ref(false);
const testing = ref(false);
const error = toastMessage('error');
const message = toastMessage('success');
const previewResult = ref<Preview | null>(null);
const testResult = ref<TestOutcome | null>(null);
const aiOpen = ref(false);
const aiPrompt = ref('');
const aiLanguage = ref('');
const aiCategory = ref('');
const aiExample = ref('');
const aiRefine = ref(false);
const generating = ref(false);
const draft = ref<Draft | null>(null);
const personalRules = computed(() => rules.value.filter((item) => item.scope === 'user'));
const projectRules = computed(() => rules.value.filter((item) => item.scope === 'project'));
const busy = computed(() => saving.value || previewing.value || testing.value || generating.value);

const request = async (path: string, init?: RequestInit) => {
  const response = await makeRequest(path, init);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || 'Custom rule request failed.');
  return body;
};
const jsonInit = (method: string, body: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const testsPayload = () => Object.fromEntries(testFiles.value.filter((file) => file.name.trim()).map((file) => [file.name.trim(), file.content]));

const loadRules = async () => {
  loading.value = true; error.value = '';
  try {
    const query = props.projectId ? `?project_id=${encodeURIComponent(props.projectId)}` : '';
    const data = await request(`/api/code-quality/rules${query}`);
    rules.value = Array.isArray(data.rules) ? data.rules : [];
    if (selectedId.value && !rules.value.some((item) => item.rule_id === selectedId.value)) newRule();
  } catch (cause: any) { error.value = cause?.message || 'Custom rules could not be loaded. Retry.'; }
  finally { loading.value = false; }
};
const newRule = () => {
  draft.value = null;
  selectedId.value = ''; title.value = ''; scope.value = 'user'; previewResult.value = null; testResult.value = null; message.value = '';
  ruleYaml.value = STARTER_RULE; testFiles.value = [{ ...STARTER_TEST }];
};
const selectRule = (item: RuleSet) => {
  selectedId.value = item.rule_id; title.value = item.title; ruleYaml.value = item.yaml; scope.value = item.scope;
  testFiles.value = Object.entries(item.tests || {}).map(([name, content]) => ({ name, content }));
  testResult.value = item.test_result; previewResult.value = null; message.value = ''; error.value = '';
};
const saveRule = async () => {
  saving.value = true; error.value = ''; message.value = ''; previewResult.value = null;
  try {
    const path = selectedId.value ? `/api/code-quality/rules/${encodeURIComponent(selectedId.value)}` : '/api/code-quality/rules';
    const result = await request(path, jsonInit(selectedId.value ? 'PUT' : 'POST', {
      title: title.value, yaml: ruleYaml.value, scope: scope.value,
      project_id: scope.value === 'project' ? props.projectId : null, tests: testsPayload(),
    }));
    await loadRules();
    if (result.rule) selectRule(result.rule);
    message.value = scope.value === 'project'
      ? 'Rule set saved for this project. Everyone\'s assessments of the project will include it while it is enabled.'
      : 'Rule set saved. Your future assessments will include it while it is enabled.';
    if (Object.keys(testsPayload()).length) await runTests();
  } catch (cause: any) { error.value = cause?.message || 'Rule set could not be saved. Your edits are still here.'; }
  finally { saving.value = false; }
};
const runTests = async () => {
  testing.value = true; error.value = '';
  try {
    const data = await request('/api/code-quality/rules/test', jsonInit('POST', { yaml: ruleYaml.value, tests: testsPayload() }));
    testResult.value = data.result;
  } catch (cause: any) { error.value = cause?.message || 'Rule tests could not run.'; }
  finally { testing.value = false; }
};
// The model drafts rules and tests; the API validates and runs the tests, repairing failures before returning.
const generateRule = async () => {
  generating.value = true; error.value = ''; message.value = ''; draft.value = null;
  try {
    const data = await request('/api/code-quality/rules/generate', jsonInit('POST', {
      prompt: aiPrompt.value, languages: aiLanguage.value ? [aiLanguage.value] : null, category: aiCategory.value || null,
      example: aiExample.value.trim() || null, current_yaml: aiRefine.value ? ruleYaml.value : null,
    }));
    const result: Draft = data.draft;
    draft.value = result;
    if (!result.yaml) { error.value = result.problem || 'The model did not return a usable rule. Rephrase the request and retry.'; return; }
    if (!selectedId.value || !title.value.trim()) title.value = result.title;
    ruleYaml.value = result.yaml;
    testFiles.value = Object.entries(result.tests).map(([name, content]) => ({ name, content }));
    testResult.value = result.test_result; previewResult.value = null;
    message.value = result.passed
      ? 'Draft generated and its tests pass. Review the rule, preview it on the revision, then save.'
      : 'Draft generated, but its tests still fail. Review the problem below and edit the rule or retry.';
  } catch (cause: any) { error.value = cause?.message || 'The rule could not be generated. Retry.'; }
  finally { generating.value = false; }
};
const toggleRule = async (item: RuleSet) => {
  error.value = ''; message.value = '';
  try {
    await request(`/api/code-quality/rules/${encodeURIComponent(item.rule_id)}/enabled`, jsonInit('PATCH', { enabled: !item.enabled }));
    await loadRules();
    message.value = `${item.title} ${item.enabled ? 'disabled' : 'enabled'}.`;
  } catch (cause: any) { error.value = cause?.message || 'Rule state could not be changed.'; }
};
const deleteRule = async () => {
  if (!selectedId.value) return;
  const shared = scope.value === 'project' ? ' It is shared with everyone on this project.' : '';
  if (!window.confirm(`Delete “${title.value}”?${shared} Saved assessments keep their immutable rule snapshots.`)) return;
  saving.value = true; error.value = ''; message.value = '';
  try {
    await request(`/api/code-quality/rules/${encodeURIComponent(selectedId.value)}`, { method: 'DELETE' });
    newRule(); await loadRules(); message.value = 'Rule set deleted. Existing reports retain their saved rule snapshot.';
  } catch (cause: any) { error.value = cause?.message || 'Rule set could not be deleted.'; }
  finally { saving.value = false; }
};
const previewRule = async (sarif = false) => {
  if (!props.projectId || !props.revisionId) return;
  previewing.value = true; error.value = ''; message.value = ''; previewResult.value = null;
  try {
    previewResult.value = await request(`/api/code-quality/projects/${encodeURIComponent(props.projectId)}/revisions/${encodeURIComponent(props.revisionId)}/rules/preview`,
      jsonInit('POST', { yaml: ruleYaml.value, sarif }));
    if (sarif && previewResult.value?.sarif) downloadSarif(previewResult.value.sarif);
    message.value = 'Preview finished without saving an assessment report.';
  } catch (cause: any) { error.value = cause?.message || 'Rule preview could not complete. Check the rule and selected revision.'; }
  finally { previewing.value = false; }
};
const downloadSarif = (sarif: string) => {
  const url = URL.createObjectURL(new Blob([sarif], { type: 'application/sarif+json' }));
  const link = document.createElement('a');
  link.href = url; link.download = `${(title.value || 'rules').replace(/[^\w.-]+/g, '-')}.sarif`;
  link.click(); URL.revokeObjectURL(url);
};
const addTestFile = () => { testFiles.value.push({ name: `cases${testFiles.value.length + 1}.py`, content: '' }); };
const removeTestFile = (index: number) => { testFiles.value.splice(index, 1); };
const failingLines = (outcome: TestOutcome) => Object.entries(outcome.rules).filter(([, rule]) => !rule.passed);

onMounted(loadRules);
watch(() => props.projectId, () => { loadRules(); });
watch(() => [props.projectId, props.revisionId], () => { previewResult.value = null; });
</script>

<template>
  <section class="space-y-5" aria-label="Custom analyzer rules">
    <div class="rounded-2xl border border-slate-800 bg-slate-900/65 p-5 sm:p-6">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 class="text-xl font-semibold">Checks</h2>
          <p class="mt-1 max-w-3xl text-sm leading-relaxed text-slate-400">Write offline Semgrep rules for any supported language, with test cases that prove they match what you expect. Enabled rule sets run in assessments, regression checks and the chat agent's searches. Previews scan the selected revision and do not create a report.</p>
        </div>
        <span class="rounded-full border border-indigo-400/20 bg-indigo-400/5 px-3 py-1 text-xs text-indigo-200">Built-in rules are read-only</span>
      </div>
      <div class="mt-5 grid gap-5 xl:grid-cols-[minmax(15rem,0.8fr)_minmax(0,1.5fr)]">
        <aside class="space-y-3">
          <div class="flex items-center justify-between gap-2"><h3 class="font-semibold">Rule sets</h3><button type="button" class="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm hover:bg-slate-800" @click="newRule"><Plus :size="15" />New</button></div>
          <div v-if="loading" class="flex items-center gap-2 text-sm text-slate-400"><LoaderCircle class="motion-safe:animate-spin" :size="16" />Loading rules…</div>
          <template v-else>
            <div v-for="group in [{ label: 'This project', items: projectRules }, { label: 'Personal', items: personalRules }]" :key="group.label" class="space-y-2">
              <h4 v-if="group.items.length" class="text-xs font-semibold uppercase tracking-wide text-slate-500">{{ group.label }}</h4>
              <article v-for="item in group.items" :key="item.rule_id" class="rounded-xl border p-3" :class="selectedId === item.rule_id ? 'border-indigo-400/50 bg-indigo-500/5' : 'border-slate-800 bg-slate-950/40'">
                <button type="button" class="w-full text-left" @click="selectRule(item)">
                  <span class="block text-sm font-medium text-slate-100">{{ item.title }}</span>
                  <span class="mt-1 block text-[11px] text-slate-500">Updated {{ new Date(item.updated_at).toLocaleString() }}</span>
                </button>
                <div class="mt-2 flex flex-wrap items-center gap-2">
                  <button type="button" class="min-h-8 rounded-md border px-2.5 text-xs" :class="item.enabled ? 'border-emerald-500/30 text-emerald-200' : 'border-slate-700 text-slate-400'" :aria-label="`${item.enabled ? 'Disable' : 'Enable'} ${item.title}`" @click="toggleRule(item)">{{ item.enabled ? 'Enabled' : 'Disabled' }}</button>
                  <span v-if="item.test_result" class="text-[11px]" :class="item.test_result.passed ? 'text-emerald-300' : 'text-amber-300'">{{ item.test_result.passed ? 'Tests pass' : 'Tests fail' }}</span>
                  <span v-else-if="!Object.keys(item.tests || {}).length" class="text-[11px] text-slate-500">No tests</span>
                </div>
              </article>
            </div>
            <p v-if="!rules.length" class="rounded-xl border border-dashed border-slate-700 p-4 text-sm text-slate-400">No custom rule sets yet. Add a rule to tailor static checks to your codebase.</p>
          </template>
          <p class="text-xs leading-relaxed text-slate-500">Supported: search patterns (pattern, patterns, pattern-either, pattern-regex, pattern-inside/-not, metavariable-regex/-pattern/-comparison/-analysis/-type, focus-metavariable), taint mode (pattern-sources, -sinks, -sanitizers, -propagators), extract mode, fix and fix-regex, paths and common options. Taint analysis follows data within one function. 16 KB per set, 20 rules per set.</p>
        </aside>
        <div class="space-y-4">
          <section class="rounded-xl border border-indigo-400/25 bg-indigo-500/5 p-4" aria-label="Generate a rule with AI">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div><h3 class="flex items-center gap-1.5 font-semibold"><Sparkles :size="15" class="text-indigo-300" />Generate with AI</h3><p class="mt-0.5 text-xs text-slate-400">Describe what to detect. The AI writes the rule and test cases, and the app runs the tests before showing you the draft.</p></div>
              <button type="button" class="min-h-9 rounded-lg border border-slate-700 px-3 text-sm hover:bg-slate-800" :aria-expanded="aiOpen" @click="aiOpen = !aiOpen">{{ aiOpen ? 'Hide' : 'Describe a rule' }}</button>
            </div>
            <div v-if="aiOpen" class="mt-3 space-y-3">
              <label class="block text-sm font-medium text-slate-300">What should the rule find?<textarea v-model="aiPrompt" rows="3" maxlength="4000" class="mt-1.5 w-full resize-y rounded-lg border border-slate-700 bg-slate-950 p-3 text-sm text-slate-100" placeholder="Find Laravel controllers that pass request input into DB::raw or DB::select without bindings." /></label>
              <div class="grid gap-3 sm:grid-cols-2">
                <label class="block text-sm font-medium text-slate-300">Language<select v-model="aiLanguage" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100"><option value="">Let the AI choose</option><option v-for="item in LANGUAGE_OPTIONS" :key="item" :value="item">{{ item }}</option></select></label>
                <label class="block text-sm font-medium text-slate-300">Category<select v-model="aiCategory" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100"><option value="">Let the AI choose</option><option v-for="item in CATEGORY_OPTIONS" :key="item" :value="item">{{ item.replace('_', ' ') }}</option></select></label>
              </div>
              <label class="block text-sm font-medium text-slate-300">Example code to detect <span class="font-normal text-slate-500">(optional)</span><textarea v-model="aiExample" rows="4" maxlength="8000" spellcheck="false" class="mt-1.5 w-full resize-y rounded-lg border border-slate-700 bg-slate-950 p-3 font-mono text-xs text-slate-100" /></label>
              <label class="flex items-center gap-2 text-sm text-slate-300"><input v-model="aiRefine" type="checkbox" class="rounded border-slate-600" />Refine the rule currently in the editor instead of starting over</label>
              <p class="text-xs text-slate-500">Only what you type here is sent to the configured model; no project source is included.</p>
              <button type="button" :disabled="busy || !aiPrompt.trim()" class="inline-flex min-h-10 items-center gap-2 rounded-lg bg-indigo-500 px-4 text-sm font-semibold text-white hover:bg-indigo-400 disabled:cursor-not-allowed disabled:opacity-50" @click="generateRule"><LoaderCircle v-if="generating" class="motion-safe:animate-spin" :size="15" /><Sparkles v-else :size="15" />{{ generating ? 'Generating and testing…' : 'Generate rule' }}</button>
              <div v-if="draft" class="rounded-lg border px-3 py-2.5 text-sm" :class="draft.passed ? 'border-emerald-500/30' : 'border-amber-500/30'" role="status">
                <p :class="draft.passed ? 'text-emerald-200' : 'text-amber-200'">{{ draft.passed ? `Tests pass (attempt ${draft.attempts}).` : `Tests still fail after ${draft.attempts} attempts.` }}</p>
                <p v-if="draft.explanation" class="mt-1 text-slate-300">{{ draft.explanation }}</p>
                <p v-if="draft.problem" class="mt-1 text-xs text-amber-200">{{ draft.problem }}</p>
                <p class="mt-1 text-[11px] text-slate-500">Generated by {{ draft.model || 'the configured model' }}. Review before saving.</p>
              </div>
            </div>
          </section>
          <div class="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
            <label class="block text-sm font-medium text-slate-300">Rule set name<input v-model="title" maxlength="100" class="mt-1.5 min-h-10 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100" placeholder="Database query checks" /></label>
            <fieldset class="text-sm font-medium text-slate-300">
              <legend>Applies to</legend>
              <div class="mt-1.5 flex min-h-10 overflow-hidden rounded-lg border border-slate-700">
                <label class="flex cursor-pointer items-center px-3 text-xs" :class="scope === 'user' ? 'bg-indigo-500/20 text-indigo-100' : 'text-slate-400'"><input v-model="scope" type="radio" value="user" class="sr-only" />Only me</label>
                <label class="flex items-center px-3 text-xs" :class="[scope === 'project' ? 'bg-indigo-500/20 text-indigo-100' : 'text-slate-400', projectId ? 'cursor-pointer' : 'cursor-not-allowed opacity-50']"><input v-model="scope" type="radio" value="project" class="sr-only" :disabled="!projectId" />This project</label>
              </div>
            </fieldset>
          </div>
          <label class="block text-sm font-medium text-slate-300">Semgrep rule YAML<textarea v-model="ruleYaml" spellcheck="false" rows="16" class="mt-1.5 w-full resize-y rounded-lg border border-slate-700 bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100" aria-describedby="rule-yaml-help" /></label>
          <p id="rule-yaml-help" class="text-xs leading-relaxed text-slate-500">Add a top-level <code>rules</code> list. Each finding rule needs <code>metadata.category</code> set to security, clean_code, maintainability, reliability, or performance. Rules from the Semgrep Registry, remote configs and commands are not allowed. Add <code># nosemgrep: rule-id</code> in source to suppress one match.</p>

          <section class="rounded-xl border border-slate-800 bg-slate-950/40 p-4" aria-label="Rule tests">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div><h3 class="font-semibold">Test cases</h3><p class="mt-0.5 text-xs text-slate-500">Mark lines that must match with <code># ruleid: rule-id</code> and lines that must not with <code># ok: rule-id</code> (use your language's comment). Name a file <code>cases.fixed.py</code> to check an autofix result.</p></div>
              <div class="flex gap-2">
                <button type="button" class="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm hover:bg-slate-800" @click="addTestFile"><Plus :size="14" />File</button>
                <button type="button" :disabled="busy || !testFiles.length" class="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm hover:bg-slate-800 disabled:opacity-50" @click="runTests"><LoaderCircle v-if="testing" class="motion-safe:animate-spin" :size="14" /><FlaskConical v-else :size="14" />{{ testing ? 'Testing…' : 'Run tests' }}</button>
              </div>
            </div>
            <div v-for="(file, index) in testFiles" :key="index" class="mt-3 space-y-1.5">
              <div class="flex items-center gap-2">
                <input v-model="file.name" :aria-label="`Test file ${index + 1} name`" class="min-h-8 w-56 rounded-md border border-slate-700 bg-slate-950 px-2 font-mono text-xs text-slate-100" />
                <button type="button" class="rounded-md p-1.5 text-slate-500 hover:bg-slate-800 hover:text-slate-200" :aria-label="`Remove ${file.name}`" @click="removeTestFile(index)"><X :size="14" /></button>
              </div>
              <textarea v-model="file.content" spellcheck="false" rows="7" :aria-label="`Contents of ${file.name}`" class="w-full resize-y rounded-lg border border-slate-700 bg-slate-950 p-3 font-mono text-xs leading-relaxed text-slate-100" />
            </div>
            <div v-if="testResult" class="mt-3 rounded-lg border px-3 py-2.5 text-sm" :class="testResult.passed ? 'border-emerald-500/30 text-emerald-200' : 'border-amber-500/30 text-amber-200'" role="status">
              <p class="font-medium">{{ testResult.passed ? 'All rule tests pass.' : testResult.message || 'Some rule tests fail.' }}</p>
              <ul v-if="!testResult.passed" class="mt-1.5 space-y-1 text-xs">
                <li v-for="[ruleId, outcome] in failingLines(testResult)" :key="ruleId">
                  <span class="font-mono">{{ ruleId }}</span>:
                  <template v-for="file in outcome.files" :key="file.file">
                    <span v-if="file.missed_lines.length"> missed line {{ file.missed_lines.join(', ') }} in {{ file.file }}.</span>
                    <span v-if="file.unexpected_lines.length"> unexpected match on line {{ file.unexpected_lines.join(', ') }} in {{ file.file }}.</span>
                  </template>
                  <span v-for="item in outcome.errors" :key="item"> {{ item }}</span>
                </li>
                <li v-for="fix in (testResult.fixtests || []).filter((item) => !item.passed)" :key="fix.file">Autofix output does not match {{ fix.file }}.</li>
              </ul>
            </div>
          </section>

          <div class="flex flex-wrap gap-2">
            <button type="button" :disabled="busy || !title.trim()" class="inline-flex min-h-10 items-center gap-2 rounded-lg bg-indigo-500 px-4 text-sm font-semibold text-white hover:bg-indigo-400 disabled:cursor-not-allowed disabled:opacity-50" @click="saveRule"><Save :size="15" />{{ saving ? 'Saving…' : 'Save rule set' }}</button>
            <button type="button" :disabled="busy || !projectId || !revisionId" class="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-700 px-4 text-sm text-slate-200 disabled:cursor-not-allowed disabled:opacity-50" @click="previewRule(false)"><LoaderCircle v-if="previewing" class="motion-safe:animate-spin" :size="15" /><Play v-else :size="15" />{{ previewing ? 'Previewing…' : 'Preview on selected revision' }}</button>
            <button type="button" :disabled="busy || !projectId || !revisionId" class="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-700 px-3 text-sm text-slate-200 disabled:cursor-not-allowed disabled:opacity-50" @click="previewRule(true)"><Download :size="15" />SARIF</button>
            <button v-if="selectedId" type="button" :disabled="busy" class="inline-flex min-h-10 items-center gap-2 rounded-lg border border-rose-500/30 px-3 text-sm text-rose-200 disabled:opacity-50" @click="deleteRule"><Trash2 :size="14" />Delete rule set</button>
          </div>
          <section v-if="previewResult" class="rounded-xl border border-slate-800 bg-slate-950/40 p-4" aria-label="Rule preview results">
            <div class="flex flex-wrap items-center justify-between gap-2"><h3 class="font-semibold">Preview results</h3><span class="text-xs text-slate-500">{{ previewResult.scanned_files }} files scanned · {{ previewResult.findings.length }} findings<template v-if="previewResult.suppressed"> · {{ previewResult.suppressed }} suppressed by nosemgrep</template></span></div>
            <p v-if="previewResult.reason" class="mt-3 text-sm text-slate-400">{{ previewResult.reason }}</p>
            <div v-else-if="previewResult.findings.length" class="mt-3 max-h-96 space-y-2 overflow-y-auto pr-1">
              <article v-for="(finding, index) in previewResult.findings" :key="`${finding.file}:${finding.line}:${index}`" class="rounded-lg border border-slate-800 px-3 py-2.5">
                <p class="text-sm text-slate-200">{{ finding.message }}</p>
                <p class="mt-1 font-mono text-xs text-slate-500">{{ finding.file }}:{{ finding.line }} · {{ finding.category }} · {{ finding.severity }}</p>
                <details v-if="finding.fix_diff" class="mt-2"><summary class="cursor-pointer text-xs text-indigo-300">Suggested fix</summary><pre class="mt-1.5 overflow-x-auto rounded-md bg-slate-950 p-2 font-mono text-[11px] leading-relaxed text-slate-300">{{ finding.fix_diff }}</pre></details>
              </article>
            </div>
            <p v-else class="mt-3 text-sm text-slate-400">No matches in this revision. A preview with zero findings does not prove the rule detects every issue.</p>
            <p v-if="previewResult.truncated" class="mt-2 text-xs text-amber-300">Showing the first 100 findings.</p>
          </section>
        </div>
      </div>
    </div>
  </section>
</template>
