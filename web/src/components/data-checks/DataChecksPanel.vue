<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import { AlertTriangle, ChevronDown, Database, ListChecks, Plus, RefreshCw, Sparkles } from 'lucide-vue-next';
import { makeRequest } from '../../ui/makeRequest';
import { toast } from '../../composables/useToasts';
import type { ErdTable, NormalizedSchema, RuntimeSchemaSource } from '../../types';
import { belongsTo, compareTables, dataCheckRequest, describeDatabase, draftCheck, formFrom, HelperUnavailable, isAbout, liveTables, namesSchema, newCheck, runCheck, savedTables, tableKey,
  type CheckTable, type DatabaseChoices, type Definition, type EnvironmentSettings, type RunOutcome, type SavedCheck, type Suggestion } from '../../utils/dataChecks';
import ConfirmModal from '../ConfirmModal.vue';
import CheckCard from './CheckCard.vue';
import CheckForm from './CheckForm.vue';
import DraftRequest from './DraftRequest.vue';
import RepairDialog from './RepairDialog.vue';

const props = defineProps<{ projectId: string; schema: NormalizedSchema | null; selectedTable: ErdTable | null }>();

type FoundDatabase = { key: string; source: RuntimeSchemaSource; engine: string; version: string; name: string; configured: boolean };
type LoadedDatabase = FoundDatabase & { schemas: string[]; chosenSchemas: string[]; tables: CheckTable[] };

const open = ref(true);
const settings = ref<EnvironmentSettings | null>(null);
const checks = ref<SavedCheck[]>([]);
const suggestions = ref<Suggestion[]>([]);
const found = ref<FoundDatabase[] | null>(null);
const unreadable = ref<string[]>([]);
const chosen = ref('');
const wantedSchemas = ref<string[]>([]);
const live = shallowRef<LoadedDatabase | null>(null);
// Sample rows live here only. They are dropped with the database they came from.
const outcomes = shallowRef<Record<string, RunOutcome>>({});
const busy = ref('');
const running = ref('');
const problem = ref('');
const helperDown = ref(false);
const table = ref('');
const editing = ref<{ check: SavedCheck | null; suggestion: Suggestion | null; table: CheckTable; initial: Definition | null } | null>(null);
const enabling = ref('');
const drafting = ref(false);
const draft = ref<Suggestion | null>(null);
const draftNote = ref('');
const removing = ref<SavedCheck | null>(null);
const repairing = ref('');
const fileEngine = ref('mysql');

// Every answer belongs to the project it was asked for.
let generation = 0;
const api = <T = any>(path: string, method = 'GET', body?: unknown) => dataCheckRequest<T>(makeRequest, props.projectId, path, method, body);
async function run(label: string, action: (current: () => boolean) => Promise<void>) {
  if (busy.value) return;
  const started = generation;
  const current = () => started === generation;
  busy.value = label; problem.value = '';
  try { await action(current); }
  catch (cause: any) {
    if (!current()) return;
    helperDown.value = cause instanceof HelperUnavailable;
    problem.value = cause?.message || 'Data checks are unavailable.';
  } finally { if (current()) busy.value = ''; }
}

const canOperate = computed(() => settings.value?.can_operate ?? false);
const environments = computed(() => {
  const enabled = new Set((settings.value?.environments ?? []).filter(item => item.enabled).map(item => item.environment));
  const rows = (settings.value?.reporting ?? []).map(item => ({ ...item, enabled: enabled.has(item.environment) && !item.production_name, reports: true }));
  return [...rows, ...[...enabled].filter(name => !rows.some(row => row.environment === name)).map(environment => ({ environment, production_name: false, enabled: true, reports: false }))];
});
const anyEnabled = computed(() => environments.value.some(item => item.enabled));
const pageTables = computed(() => savedTables(props.schema));
const tables = computed(() => live.value?.tables ?? pageTables.value);
const engine = computed(() => live.value?.engine ?? '');
const currentTable = computed(() => tables.value.find(item => tableKey(item) === table.value) ?? null);
const label = (item: CheckTable) => item.namespace && (!engine.value || namesSchema(engine.value)) ? `${item.namespace}.${item.name}` : item.name;
const here = (definition: Definition) => !currentTable.value || isAbout(definition, currentTable.value);
const relevant = computed(() => checks.value.filter(check => belongsTo(check, engine.value, live.value?.name ?? '')));
const shownChecks = computed(() => relevant.value.filter(check => here(check.definition)));
const active = computed(() => shownChecks.value.filter(check => check.status !== 'dismissed'));
const dismissed = computed(() => shownChecks.value.filter(check => check.status === 'dismissed'));
const shownSuggestions = computed(() => suggestions.value.filter(item => here(item.definition)));
const elsewhere = computed(() => checks.value.length - relevant.value.length);
const counted = (item: CheckTable) => relevant.value.filter(check => check.status !== 'dismissed' && isAbout(check.definition, item)).length
  + suggestions.value.filter(suggestion => isAbout(suggestion.definition, item)).length;
const differences = computed(() => live.value && pageTables.value.length ? compareTables(pageTables.value, live.value.tables) : []);
const shownDifferences = computed(() => (differences.value ?? []).filter(item => !currentTable.value || item.table.toLowerCase() === currentTable.value.name.toLowerCase()));

async function refresh(current: () => boolean) {
  const [settled, listed] = await Promise.all([api<EnvironmentSettings>('/environments'), api<{ checks: SavedCheck[] }>('/checks')]);
  if (!current()) return;
  settings.value = settled; checks.value = listed.checks;
}
watch(() => props.projectId, projectId => {
  generation++;
  settings.value = null; checks.value = []; found.value = null; unreadable.value = []; busy.value = ''; running.value = ''; problem.value = '';
  helperDown.value = false; table.value = ''; editing.value = null; enabling.value = ''; removing.value = null;
  forgetDatabase();
  if (projectId) void run('Loading data checks…', refresh);
}, { immediate: true });
function forgetDatabase() { live.value = null; repairing.value = ''; suggestions.value = []; outcomes.value = {}; chosen.value = ''; wantedSchemas.value = []; }

// The table chosen in the explorer is chosen here too.
watch(() => props.selectedTable, selected => {
  if (!selected) return;
  const match = tables.value.find(item => item.name === selected.name && (!selected.schema || item.namespace === selected.schema))
    ?? tables.value.find(item => item.name.toLowerCase() === selected.name.toLowerCase());
  if (match) table.value = tableKey(match);
});
watch(table, () => { editing.value = null; dropDraft(); });
watch(tables, (next, previous) => {
  editing.value = null; dropDraft();
  // The same table can be listed under another schema name, or none, by the page and by the database.
  const name = previous.find(item => tableKey(item) === table.value)?.name;
  if (table.value && !currentTable.value) table.value = next.filter(item => item.name === name).map(tableKey)[0] ?? '';
});

// ---- Database ----------------------------------------------------------------
const NOT_A_DATABASE = /not a verified PostgreSQL|No supported database engine/i;
const findDatabases = () => run('Looking for databases…', async current => {
  const { sources } = await api<{ sources: RuntimeSchemaSource[] }>('/sources');
  const failures: string[] = [];
  let answered = !sources.length, unreachable: unknown;
  const results = await Promise.all(sources.map(async (source): Promise<FoundDatabase[]> => {
    try {
      const choices: DatabaseChoices = await describeDatabase(makeRequest, props.projectId, source);
      answered = true;
      return choices.databases.map(name => ({ key: JSON.stringify([source.host_id, source.container_id, name]), source, engine: choices.engine, version: choices.version, name, configured: name === choices.configured_database }));
    } catch (cause: any) {
      if (cause instanceof HelperUnavailable) unreachable = cause;
      else { answered = true; if (!NOT_A_DATABASE.test(cause.message)) failures.push(`${source.service} (${source.environment}): ${cause.message}`); }
      return [];
    }
  }));
  if (!current()) return;
  if (!answered && unreachable) throw unreachable;
  helperDown.value = false; forgetDatabase();
  found.value = results.flat(); unreadable.value = failures;
  const configured = found.value.filter(item => item.configured);
  const only = found.value.length === 1 ? found.value[0] : configured.length === 1 ? configured[0] : null;
  if (only) await load(only, [], current);
});
async function load(item: FoundDatabase, schemas: string[], current: () => boolean) {
  const name = currentTable.value?.name;
  forgetDatabase(); chosen.value = item.key;
  busy.value = `Reading the tables of ${item.name}…`;
  const answer = await describeDatabase(makeRequest, props.projectId, item.source, item.name, schemas);
  if (!current() || !answer.result) return;
  const chosenSchemas = [...new Set<string>(answer.result.summary.facts.map((fact: any) => fact.namespace))];
  live.value = { ...item, schemas: answer.schemas, chosenSchemas, tables: liveTables(answer.result.summary) };
  wantedSchemas.value = schemas.length ? schemas : chosenSchemas;
  table.value = live.value.tables.filter(entry => entry.name === name).map(tableKey)[0] ?? '';
  helperDown.value = false;
  // The tables are usable without suggestions, so a failure here does not take them away.
  try {
    const { suggestions: items } = await api<{ suggestions: Suggestion[] }>('/suggestions', 'POST', answer.result);
    if (current()) suggestions.value = items;
  } catch (cause: any) { if (current()) problem.value = `The tables are loaded, but there are no suggestions: ${cause.message}`; }
}
const choose = (key: string, schemas: string[] = []) => {
  const item = found.value?.find(entry => entry.key === key);
  if (item) void run('Reading tables…', current => load(item, schemas, current));
};

// ---- Environments ------------------------------------------------------------
const setEnvironment = (environment: string, enabled: boolean) => run('Saving…', async current => {
  await api(`/environments/${encodeURIComponent(environment)}`, 'PUT', enabled ? { enabled, not_production: true } : { enabled });
  enabling.value = '';
  if (!current()) return;
  found.value = null; forgetDatabase();
  await refresh(current);
});

// ---- Checks ------------------------------------------------------------------
const put = (check: SavedCheck) => {
  const known = checks.value.find(item => item.check_id === check.check_id);
  // A changed check keeps its last run, which then belongs to an older version.
  const latest_run = known?.latest_run ? { ...known.latest_run, older_version: known.latest_run.check_version !== check.version } : null;
  const next = { ...check, latest_run };
  checks.value = known ? checks.value.map(item => item.check_id === check.check_id ? next : item) : [next, ...checks.value];
  if (known && known.version !== check.version) { const { [check.check_id]: _, ...rest } = outcomes.value; outcomes.value = rest; }
};
const setStatus = async (check: SavedCheck, status: SavedCheck['status'], current: () => boolean) => {
  const answer = await api<{ check: SavedCheck }>(`/checks/${check.check_id}/status`, 'PUT', { status, version: check.version });
  if (current()) put(answer.check);
};
const decide = (check: SavedCheck, status: SavedCheck['status']) => run('Saving…', current => setStatus(check, status, current));
const accept = (suggestion: Suggestion, status: 'confirmed' | 'dismissed', definition = suggestion.definition) => run('Saving…', async current => {
  const { check } = await api<{ check: SavedCheck }>('/checks', 'POST', newCheck(suggestion, definition));
  if (!current()) return;
  put(check); editing.value = null;
  if (suggestion === draft.value) dropDraft();
  suggestions.value = suggestions.value.filter(item => item !== suggestion);
  await setStatus(check, status, current);
});
function dropDraft() { drafting.value = false; draft.value = null; draftNote.value = ''; }
const askForDraft = (description: string) => {
  const target = currentTable.value, asked = tables.value;
  if (!target) return;
  draft.value = null; draftNote.value = '';
  void run('Reading the source and drafting a check. This can take a minute or two…', async current => {
    const answer = await draftCheck(makeRequest, props.projectId, description, target, asked, formEngine.value);
    if (!current() || currentTable.value !== target) return;
    if (answer.status === 'draft') draft.value = answer;
    else draftNote.value = [`No check was drafted: ${answer.reason}`, ...answer.gaps].join(' ');
  });
};
const saveForm = (definition: Definition) => {
  const target = editing.value;
  if (!target) return;
  if (target.suggestion) { void accept(target.suggestion, 'confirmed', definition); return; }
  void run('Saving…', async current => {
    const { check } = target.check
      ? await api<{ check: SavedCheck }>(`/checks/${target.check.check_id}`, 'PUT', { definition, version: target.check.version })
      : await api<{ check: SavedCheck }>('/checks', 'POST', { definition, origin: 'manual' });
    if (!current()) return;
    put(check); editing.value = null;
    if (check.status !== 'confirmed') await setStatus(check, 'confirmed', current);
  });
};
const tableOf = (definition: Definition) => tables.value.find(item => isAbout(definition, item));
const formEngine = computed(() => engine.value || fileEngine.value);
const canEdit = (definition: Definition) => {
  const own = tableOf(definition);
  return !!own && formFrom(definition, own, tables.value, formEngine.value) !== null;
};
const edit = (definition: Definition, check: SavedCheck | null, suggestion: Suggestion | null) => {
  const own = tableOf(definition);
  if (own) editing.value = { check, suggestion, table: own, initial: definition };
};
// A repair starts from bad rows in the database that is loaded, not from a count of another one.
const badRowsHere = (check: SavedCheck) => {
  const run = outcomes.value[check.check_id]?.run ?? check.latest_run, database = live.value;
  return !!run && !!database && run.bad_rows > 0 && !run.older_version && run.database === database.name && run.container_id === database.source.container_id;
};
const startCheck = (check: SavedCheck) => {
  const database = live.value;
  if (!database) return;
  running.value = check.check_id;
  void run('Running the check…', async current => {
    const outcome = await runCheck(makeRequest, props.projectId, check, database.source, database.name);
    if (!current() || live.value !== database) return;
    outcomes.value = { ...outcomes.value, [check.check_id]: outcome };
    if (outcome.run) checks.value = checks.value.map(item => item.check_id === check.check_id ? { ...item, latest_run: outcome.run } : item);
  }).finally(() => { if (running.value === check.check_id) running.value = ''; });
};
const download = (check: SavedCheck) => run('Preparing the query…', async () => {
  const query = new URLSearchParams([['engine', engine.value || check.latest_run?.engine || fileEngine.value], ...(tableOf(check.definition)?.primaryKey ?? []).map(name => ['key', name])]);
  const file = await api<{ filename: string; sql: string }>(`/checks/${check.check_id}/query?${query}`);
  const url = URL.createObjectURL(new Blob([file.sql], { type: 'application/sql' }));
  Object.assign(document.createElement('a'), { href: url, download: file.filename }).click();
  URL.revokeObjectURL(url);
});
const remove = () => {
  const check = removing.value;
  if (!check) return;
  void run('Deleting…', async current => {
    await api(`/checks/${check.check_id}`, 'DELETE');
    if (!current()) return;
    checks.value = checks.value.filter(item => item.check_id !== check.check_id);
    toast.success('The check and its stored counts were deleted.');
  }).finally(() => { removing.value = null; });
};
</script>

<template>
  <section class="sc-card" aria-labelledby="dc-title">
    <div class="sc-sec-head">
      <h2 id="dc-title" class="sc-sec-title"><button type="button" class="sc-collapse" :aria-expanded="open" aria-controls="dc-body" @click="open = !open"><ChevronDown class="sc-collapse-chev" aria-hidden="true" /><ListChecks aria-hidden="true" /><span>Data checks</span></button></h2>
      <span v-if="relevant.length" class="sc-tag">{{ relevant.length }} saved</span>
      <span v-if="live" class="sc-tag" data-tone="run"><Database aria-hidden="true" />{{ live.name }} · {{ live.source.environment }}</span>
      <button v-if="projectId && canOperate && anyEnabled" type="button" class="sc-btn sc-btn-sm sc-push" :data-variant="found ? undefined : 'primary'" :disabled="!!busy" @click="findDatabases"><RefreshCw :class="{ 'sc-spin': !!busy }" aria-hidden="true" />{{ found ? 'Find databases again' : 'Load tables from the database' }}</button>
    </div>
    <div v-show="open" id="dc-body" class="dc-body">
      <p class="sc-hint sc-m0">Find rows that break a rule your code relies on. A check only reads: it runs on this computer and never changes the database.</p>
      <p v-if="!projectId" class="sc-hint sc-m0">Choose a project in the header to see its data checks.</p>
      <p v-if="busy" role="status" class="sc-hint sc-m0">{{ busy }}</p>
      <div v-if="problem" role="alert" class="sc-banner" data-tone="bad"><AlertTriangle aria-hidden="true" /><span>{{ problem }}</span></div>

      <template v-if="projectId && settings">
        <p v-if="!canOperate" class="sc-hint sc-m0">You can read the checks of this project. Running or changing one needs the operator role.</p>
        <details v-else class="dc-environments" :open="!anyEnabled">
          <summary>Environments</summary>
          <p v-if="!anyEnabled" class="sc-hint">Checks run only where a project administrator allows it, never in production.</p>
          <p v-if="settings.reporting === null" class="sc-hint" data-tone="warn">The reporting environments could not be read. Check that Runtime telemetry is running.</p>
          <p v-else-if="!environments.length" class="sc-hint">No environment of this project reports to Runtime. Set up Runtime and include the database container. Until then you can write checks and download their queries.</p>
          <ul class="dc-list">
            <li v-for="item in environments" :key="item.environment" class="sc-row">
              <b>{{ item.environment }}</b>
              <span v-if="item.production_name" class="sc-hint sc-m0">has a production name, so checks cannot run there. Download the query instead.</span>
              <template v-else>
                <span class="sc-tag" :data-tone="item.enabled ? 'run' : undefined">{{ item.enabled ? 'allowed' : 'not allowed' }}</span>
                <span v-if="!item.reports && settings.reporting" class="sc-hint sc-m0">not reporting now</span>
                <button v-if="settings.can_administer" type="button" class="sc-btn sc-btn-sm" :disabled="!!busy" @click="item.enabled ? setEnvironment(item.environment, false) : enabling = item.environment">{{ item.enabled ? 'Stop allowing' : 'Allow checks' }}</button>
                <span v-else-if="!item.enabled" class="sc-hint sc-m0">A project administrator can allow it.</span>
              </template>
            </li>
          </ul>
        </details>

        <div v-if="found" class="dc-line">
          <label v-if="found.length" class="dc-field">Database
            <select class="sc-input" :value="chosen" :disabled="!!busy" @change="choose(($event.target as HTMLSelectElement).value)"><option disabled value="">Choose a database</option><option v-for="item in found" :key="item.key" :value="item.key">{{ item.name }} · {{ item.engine }} {{ item.version }} · {{ item.source.service }} ({{ item.source.environment }})</option></select>
          </label>
          <p v-else class="sc-hint sc-m0">No PostgreSQL, MySQL or MariaDB database was found in the allowed environments. The database container must report to Runtime.</p>
          <fieldset v-if="live && namesSchema(live.engine) && live.schemas.length > 1" class="dc-group" :disabled="!!busy">
            <legend>Schemas</legend>
            <div class="sc-row"><label v-for="name in live.schemas" :key="name" class="dc-schema"><input v-model="wantedSchemas" type="checkbox" :value="name" />{{ name }}</label><button type="button" class="sc-btn sc-btn-sm" :disabled="!wantedSchemas.length" @click="choose(chosen, [...wantedSchemas])">Load these</button></div>
          </fieldset>
        </div>
        <details v-if="unreadable.length" class="dc-environments"><summary>{{ unreadable.length }} {{ unreadable.length === 1 ? 'container' : 'containers' }} could not be read</summary><p v-for="text in unreadable" :key="text" class="sc-hint">{{ text }}</p><p class="sc-hint">A database on another machine first needs its host connected under “Load database schema from Runtime” above.</p></details>

        <template v-if="tables.length || checks.length">
          <div class="dc-line">
            <label class="dc-field">Table
              <select v-model="table" class="sc-input"><option value="">All tables</option><option v-for="item in tables" :key="tableKey(item)" :value="tableKey(item)">{{ label(item) }}{{ counted(item) ? ` (${counted(item)})` : '' }}</option></select>
            </label>
            <label v-if="!live" class="dc-field">Database engine
              <select v-model="fileEngine" class="sc-input"><option value="mysql">MySQL</option><option value="mariadb">MariaDB</option><option value="postgresql">PostgreSQL</option></select>
            </label>
            <button v-if="canOperate && !editing" type="button" class="sc-btn" :disabled="!currentTable || !!busy" :title="currentTable ? undefined : 'Choose a table first'" @click="editing = { check: null, suggestion: null, table: currentTable!, initial: null }"><Plus aria-hidden="true" />New check</button>
            <button v-if="canOperate && !editing" type="button" class="sc-btn" :aria-expanded="drafting" :disabled="!currentTable || !!busy" :title="currentTable ? undefined : 'Choose a table first'" @click="drafting = !drafting"><Sparkles aria-hidden="true" />Describe a problem</button>
          </div>
          <p v-if="!live && tables.length" class="sc-hint sc-m0">These tables come from the schema on this page, not from the database. You can write a check and download its query to run it yourself.</p>
          <p v-if="helperDown && !tables.length" class="sc-hint sc-m0">To write a new check without the helper, load a saved analysis or import a schema on this page.</p>
        </template>
        <p v-else-if="!busy && found?.length" class="sc-hint sc-m0">Choose the database to check.</p>
        <p v-else-if="!busy" class="sc-hint sc-m0">Load the tables from the database{{ anyEnabled ? '' : ' once an environment is allowed' }}, or choose a saved analysis or import a schema on this page.</p>

        <DraftRequest v-if="drafting && currentTable && !editing" :table="currentTable.name" :busy="!!busy" :note="draftNote" @draft="askForDraft" />
        <template v-if="draft && !editing">
          <h3 class="dc-sub">Draft</h3>
          <p class="sc-hint sc-m0">Written by the model and not saved. Check the words and the source before you accept it.</p>
          <ul class="dc-list" aria-label="Drafted check"><CheckCard :suggestion="draft" :can-operate="canOperate" :can-run="false" :can-edit="canEdit(draft.definition)" :can-download="false" :busy="!!busy" @confirm="accept(draft, 'confirmed')" @dismiss="draft = null" @edit="edit(draft.definition, null, draft)" /></ul>
        </template>

        <CheckForm v-if="editing" :key="(editing.check?.check_id ?? editing.suggestion?.digest ?? 'new') + tableKey(editing.table)" :table="editing.table" :tables="tables" :engine="formEngine" :initial="editing.initial" :busy="!!busy" @save="saveForm" @cancel="editing = null" />

        <details v-if="shownDifferences.length" class="dc-environments">
          <summary>The schema on this page differs from the database in {{ shownDifferences.length }} {{ shownDifferences.length === 1 ? 'table' : 'tables' }}</summary>
          <p class="sc-hint">Checks use the database.</p>
          <p v-for="item in shownDifferences" :key="item.table" class="sc-hint"><b>{{ item.table }}</b>: <template v-if="item.missing">not in the database</template><template v-else><template v-if="item.onlySaved.length">only on this page: {{ item.onlySaved.join(', ') }}</template><template v-if="item.onlySaved.length && item.onlyLive.length"> · </template><template v-if="item.onlyLive.length">only in the database: {{ item.onlyLive.join(', ') }}</template></template></p>
        </details>
        <p v-else-if="differences === null" class="sc-hint sc-m0">The schema on this page has no table in common with this database.</p>

        <ul v-if="active.length" class="dc-list" aria-label="Saved checks">
          <CheckCard v-for="check in active" :key="check.check_id" :check="check" :outcome="outcomes[check.check_id]" :can-operate="canOperate" :can-run="!!live" :can-edit="canEdit(check.definition)" can-download :busy="!!busy" :running="running === check.check_id" :can-repair="check.status === 'confirmed' && badRowsHere(check)" :repairing="repairing === check.check_id"
            @repair="repairing = repairing === check.check_id ? '' : check.check_id" @confirm="decide(check, 'confirmed')" @dismiss="decide(check, 'dismissed')" @edit="edit(check.definition, check, null)" @run="startCheck(check)" @download="download(check)" @remove="removing = check">
            <RepairDialog v-if="live && repairing === check.check_id && check.status === 'confirmed'" :key="check.check_id + check.version" :project-id="projectId" :check="check" :table="tableOf(check.definition) ?? null" :database="live" :checking="!!busy" @close="repairing = ''" @recheck="startCheck(check)" />
          </CheckCard>
        </ul>
        <template v-if="shownSuggestions.length">
          <h3 class="dc-sub">Suggestions</h3>
          <p class="sc-hint sc-m0">Guesses from the structure and the names in this database. Read each one before you accept it.</p>
          <ul class="dc-list" aria-label="Suggested checks">
            <CheckCard v-for="item in shownSuggestions" :key="item.digest" :suggestion="item" :can-operate="canOperate" :can-run="false" :can-edit="canEdit(item.definition)" :can-download="false" :busy="!!busy"
              @confirm="accept(item, 'confirmed')" @dismiss="accept(item, 'dismissed')" @edit="edit(item.definition, null, item)" />
          </ul>
        </template>
        <p v-if="live" class="sc-hint sc-m0">Suggestions come from the database only: the code of this project is not read for them yet.{{ active.length || shownSuggestions.length ? '' : ' An empty list does not mean that the data is right. Add a check for a rule you know.' }}</p>
        <details v-if="dismissed.length" class="dc-environments"><summary>{{ dismissed.length }} dismissed</summary>
          <ul class="dc-list"><CheckCard v-for="check in dismissed" :key="check.check_id" :check="check" :can-operate="canOperate" :can-run="false" :can-edit="false" :can-download="false" :busy="!!busy" @confirm="decide(check, 'confirmed')" @remove="removing = check" /></ul>
        </details>
        <p v-if="elsewhere" class="sc-hint sc-m0">{{ elsewhere }} more {{ elsewhere === 1 ? 'check is' : 'checks are' }} for another database.</p>
      </template>
    </div>
    <ConfirmModal :show="!!enabling" title="Is this environment really not production?" :message="`Operators of this project will be able to read rows in the databases of “${enabling}”. Allow it only when that is not production data.`" confirm-label="Not production, allow" :busy="!!busy" :error="problem" @confirm="setEnvironment(enabling, true)" @cancel="enabling = ''" />
    <ConfirmModal :show="!!removing" title="Delete this check?" message="The check and its stored counts are removed for everyone in this project. The database is not touched." confirm-label="Delete check" :busy="!!busy" @confirm="remove" @cancel="removing = null" />
  </section>
</template>

<style scoped>
.dc-body { display: grid; gap: .75rem; margin-top: .75rem; min-width: 0; }
.dc-list { display: grid; gap: .5rem; min-width: 0; margin: 0; padding: 0; list-style: none; }
.dc-sub { margin: .25rem 0 0; font-size: .8125rem; font-weight: 600; color: var(--shell-text); }
.dc-environments summary { cursor: pointer; font-size: .8rem; color: var(--shell-text-2); }
.dc-environments .dc-list { margin-top: .5rem; font-size: .8rem; }
.dc-schema { display: inline-flex; align-items: center; gap: .375rem; font-size: .8rem; }
</style>
