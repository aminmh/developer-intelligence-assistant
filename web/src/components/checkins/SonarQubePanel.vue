<script setup lang="ts">
// SonarQube for the developer, beside the Sentry issues: the project's open findings, and the setup that was under
// Code quality > External analyzers (server, project key, token, analyzer worker). Findings are read-only and upload no source.
import { AlertTriangle, Check, ChevronDown, ExternalLink, RefreshCw, Settings2, ShieldCheck } from 'lucide-vue-next';
import { computed, onMounted, ref, watch } from 'vue';
import { makeRequest } from '../../ui/makeRequest';
import { setupPanelRequested } from '../../utils/externalAnalyzersLink';
import { SEVERITIES, filterIssues, severityRank, type SonarIssue, type SonarIssueFilter } from './sonarFindings';
import ExternalAnalyzerSetup from './ExternalAnalyzerSetup.vue';
import { useModules } from '../../composables/useModules';
import ModulePartOff from '../../components/ModulePartOff.vue';

const modules = useModules();

const props = defineProps<{ projectId: string }>();

type Settings = { server_url?: string; project_key?: string; credential_id?: string };
const requested = setupPanelRequested(window.location.search);
const open = ref(true);
const setupOpen = ref(requested);
const settings = ref<Settings | null>(null);
const issues = ref<SonarIssue[]>([]);
const total = ref(0);
const truncated = ref(false);
const serverVersion = ref('');
const loading = ref(false);
const error = ref('');
const notConfigured = ref(false);
const filter = ref<SonarIssueFilter>({ severities: [], types: [] });
const PAGE = 25;
const shownCount = ref(PAGE);

const base = computed(() => `/api/code-quality/projects/${encodeURIComponent(props.projectId)}/external-analyzers`);
const configured = computed(() => !!settings.value?.server_url && !!settings.value?.project_key);
const visible = computed(() => filterIssues(issues.value, filter.value));
const typeOptions = computed(() => [...new Set(issues.value.map((issue) => issue.type))].sort());
const severityCounts = computed(() => {
  const counts = new Map<string, number>();
  for (const issue of issues.value) counts.set(issue.severity, (counts.get(issue.severity) ?? 0) + 1);
  return counts;
});
const peek = computed(() => !modules.on('code-quality') ? 'Off' : notConfigured.value ? 'Not set up'
  : loading.value ? 'Loading…' : error.value ? 'Unavailable' : `${total.value.toLocaleString()} open findings`);
const label = (value: string) => value.replace(/_/g, ' ');
const sonarLink = (issue: SonarIssue) => settings.value?.server_url
  ? `${settings.value.server_url.replace(/\/+$/, '')}/project/issues?id=${encodeURIComponent(settings.value.project_key || '')}&issues=${encodeURIComponent(issue.key)}&open=${encodeURIComponent(issue.key)}`
  : '';
const toggle = <T,>(list: T[], value: T) => (list.includes(value) ? list.filter((item) => item !== value) : [...list, value]);

const loadSettings = async () => {
  const response = await makeRequest(base.value);
  const data = await response.json().catch(() => ({})) as any;
  if (!response.ok) throw new Error(data.detail || 'SonarQube settings could not be loaded.');
  settings.value = data.settings?.sonarqube ?? null;
};
const loadIssues = async () => {
  error.value = ''; notConfigured.value = false;
  if (!props.projectId || !modules.on('code-quality')) return;
  loading.value = true;
  try {
    await loadSettings();
    if (!configured.value || typeof settings.value?.credential_id !== 'string') {
      notConfigured.value = true; issues.value = []; total.value = 0; truncated.value = false;
      return;
    }
    const response = await makeRequest(`${base.value}/sonarqube/issues`);
    const data = await response.json().catch(() => ({})) as any;
    if (response.status === 409) { notConfigured.value = true; issues.value = []; return; }
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'SonarQube findings could not be read.');
    issues.value = [...(data.issues ?? [])].sort((a: SonarIssue, b: SonarIssue) => severityRank(b.severity) - severityRank(a.severity));
    total.value = data.total ?? issues.value.length;
    truncated.value = data.truncated === true;
    serverVersion.value = data.server_version ?? '';
    shownCount.value = PAGE;
  } catch (cause: any) {
    error.value = cause?.message || 'SonarQube findings could not be read.';
    issues.value = [];
  } finally { loading.value = false; }
};
// Settings saved in the setup change what the findings read from; show the new result.
const onSetupSaved = () => { void loadIssues(); };

onMounted(() => { void loadIssues(); });
watch(() => props.projectId, () => { issues.value = []; filter.value = { severities: [], types: [] }; void loadIssues(); });
watch(setupOpen, (value) => { if (!value) void loadIssues(); });
</script>

<template>
  <section id="checkins-sonarqube" class="rt-card" aria-labelledby="rt-sonarqube-title">
    <div class="rt-sec-head">
      <h2 id="rt-sonarqube-title" class="rt-sec-title">
        <button type="button" class="sq-toggle" :aria-expanded="open" aria-controls="sq-body" @click="open = !open">
          <ChevronDown class="sq-chevron" :data-open="open" aria-hidden="true" /><ShieldCheck aria-hidden="true" />SonarQube
        </button>
      </h2>
      <span v-if="configured" class="rt-tag" data-tone="ok"><Check aria-hidden="true" />{{ settings?.project_key }}</span>
      <span v-if="!open" class="rt-hint rt-m0 sq-peek">{{ peek }}</span>
    </div>
    <div id="sq-body" class="sq-collapse" :data-open="open"><div class="sq-collapse-inner" :inert="!open">
      <ModulePartOff module="code-quality" part="SonarQube findings and setup" />
      <template v-if="modules.on('code-quality')">
      <p class="rt-hint sq-sub">Open code findings SonarQube holds for this project, worst first. Reading them uploads no source.</p>
      <div class="sq-bar">
        <span class="sq-status" aria-live="polite">{{ serverVersion ? `SonarQube ${serverVersion}` : 'SonarQube' }}</span>
        <div class="rt-actions">
          <button type="button" class="rt-btn rt-btn-sm" data-variant="primary" :disabled="loading || notConfigured" @click="loadIssues"><RefreshCw :class="{ 'rt-spin': loading }" aria-hidden="true" />Refresh</button>
          <button type="button" class="rt-btn rt-btn-sm" :aria-expanded="setupOpen" aria-controls="sq-setup" @click="setupOpen = !setupOpen"><Settings2 aria-hidden="true" />{{ setupOpen ? 'Hide setup' : 'Setup' }}</button>
        </div>
      </div>

      <p v-if="error" class="rt-note" data-tone="bad" role="alert"><AlertTriangle aria-hidden="true" /><span>{{ error }}</span></p>
      <p v-else-if="notConfigured" class="rt-hint">SonarQube is not set up for this project. Open Setup to add the server, project key and token.</p>
      <p v-else-if="loading && !issues.length" class="rt-hint">Loading SonarQube findings…</p>
      <p v-else-if="!issues.length" class="rt-hint">SonarQube reports no open findings for this project.</p>
      <template v-else>
        <div class="sq-tools">
          <span class="rt-hint rt-m0">Severity</span>
          <button v-for="severity in SEVERITIES.filter((name) => severityCounts.has(name))" :key="severity" type="button" class="sq-chip"
            :aria-pressed="filter.severities.includes(severity)" @click="filter = { ...filter, severities: toggle(filter.severities, severity) }">{{ severity }} <span>{{ severityCounts.get(severity) }}</span></button>
          <template v-if="typeOptions.length > 1">
            <span class="rt-hint rt-m0">Type</span>
            <button v-for="type in typeOptions" :key="type" type="button" class="sq-chip"
              :aria-pressed="filter.types.includes(type)" @click="filter = { ...filter, types: toggle(filter.types, type) }">{{ label(type) }}</button>
          </template>
          <span class="rt-hint rt-m0 rt-push" aria-live="polite">{{ visible.length }} of {{ total.toLocaleString() }} findings<template v-if="truncated"> (showing the {{ issues.length }} worst)</template></span>
        </div>
        <p v-if="!visible.length" class="rt-hint">No findings match these filters.</p>
        <div v-else class="sq-table-wrap">
          <table class="sq-table">
            <thead><tr><th scope="col">Finding</th><th scope="col" class="sq-col-where">Where</th><th scope="col" class="sq-col-sev">Severity</th><th scope="col" class="sq-col-link"><span class="sr-only">Open in SonarQube</span></th></tr></thead>
            <tbody>
              <tr v-for="issue in visible.slice(0, shownCount)" :key="issue.key">
                <td><span class="rt-tag">{{ label(issue.type) }}</span> <span class="rt-mono sq-rule">{{ issue.rule }}</span><p class="sq-msg">{{ issue.message }}</p></td>
                <td class="rt-mono sq-where">{{ issue.file }}<template v-if="issue.line">:{{ issue.line }}</template></td>
                <td><span class="rt-tag" :data-tone="severityRank(issue.severity) >= 3 ? 'bad' : undefined">{{ issue.severity }}</span></td>
                <td><a v-if="sonarLink(issue)" class="rt-link" :href="sonarLink(issue)" target="_blank" rel="noopener noreferrer" aria-label="Open this finding in SonarQube"><ExternalLink aria-hidden="true" /></a></td>
              </tr>
            </tbody>
          </table>
        </div>
        <button v-if="visible.length > shownCount" type="button" class="rt-btn rt-btn-sm sq-page" @click="shownCount += PAGE">Show {{ Math.min(PAGE, visible.length - shownCount) }} more ({{ visible.length - shownCount }} left)</button>
      </template>

      <div v-if="setupOpen" id="sq-setup" class="cq-legacy sq-setup">
        <ExternalAnalyzerSetup :project-id="projectId" @saved="onSetupSaved" />
      </div>
      </template>
    </div></div>
  </section>
</template>

<style scoped>
.sq-toggle { display: inline-flex; align-items: center; gap: .5rem; padding: 0; background: none; border: 0; color: inherit; font: inherit; cursor: pointer; }
.sq-toggle:focus-visible { outline: 2px solid currentColor; outline-offset: 3px; border-radius: .3rem; }
.sq-chevron { width: 1rem; height: 1rem; transform: rotate(-90deg); transition: transform 260ms cubic-bezier(.2, .8, .2, 1); }
.sq-chevron[data-open="true"] { transform: rotate(0); }
.sq-peek { margin-left: auto; }
.sq-collapse { display: grid; grid-template-rows: 0fr; opacity: 0; transition: grid-template-rows 320ms cubic-bezier(.2, .8, .2, 1), opacity 200ms ease; }
.sq-collapse[data-open="true"] { grid-template-rows: 1fr; opacity: 1; }
.sq-collapse-inner { min-height: 0; overflow: hidden; }
.sq-sub { margin: .15rem 0 0; }
.sq-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .5rem 1rem; margin-top: .75rem; padding: .5rem .75rem; border: 1px solid var(--shell-line); border-radius: .75rem; }
.sq-status { font-size: .82rem; }
.sq-tools { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem .6rem; margin-top: .75rem; }
.sq-chip { display: inline-flex; gap: .35rem; padding: .2rem .6rem; border: 1px solid var(--shell-line); border-radius: 999px; background: transparent; color: inherit; font: inherit; font-size: .78rem; text-transform: capitalize; cursor: pointer; }
.sq-chip[aria-pressed="true"] { border-color: currentColor; font-weight: 600; }
.sq-table-wrap { margin-top: .75rem; overflow-x: auto; }
.sq-table { width: 100%; min-width: 46rem; table-layout: fixed; border-collapse: collapse; font-size: .82rem; }
.sq-table th { text-align: left; font-weight: 600; padding: .4rem .5rem; border-bottom: 1px solid var(--shell-line); }
.sq-table td { vertical-align: top; padding: .5rem; border-bottom: 1px solid var(--shell-line); overflow-wrap: anywhere; }
.sq-col-where { width: 30%; }
.sq-col-sev { width: 7rem; }
.sq-col-link { width: 2.5rem; }
.sq-rule { margin-left: .35rem; font-size: .75rem; }
.sq-msg { margin: .3rem 0 0; }
.sq-where { font-size: .78rem; }
.sq-page { margin-top: .75rem; }
.sq-setup { margin-top: 1rem; }
</style>
