/**
 * What the web app shows of each module (.archcore/modules/optional-modules.spec.md clauses 7-9, 18, 29-31, F5 and F7).
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { ref } from 'vue';
import { APP_TABS, CONFIG_PANELS, KNOWLEDGE_PANELS, PLANNING_PANELS, QUALITY_PANELS, moduleViews, type ModuleInfo } from '../src/utils/modules';
import { mayOperate } from '../src/utils/releaseGate';
import { mountView, renderView } from './viewHarness';

// The rows come from the real manifest, so a view that is renamed in only one place fails here.
const manifest = readFileSync(fileURLToPath(new URL('../../api/Python-Service/app/config/modules.yml', import.meta.url)), 'utf8').split('\nmodules:\n')[1];
const ROWS: ModuleInfo[] = manifest.split(/^  (?=[\w-]+:$)/m).slice(1).map((block) => {
  const list = (key: string) => (new RegExp(`^    ${key}: \\[(.*)\\]`, 'm').exec(block)?.[1] ?? '').split(',').map((item) => item.trim()).filter(Boolean);
  return { name: block.split(':')[0], title: /^    title: (.*)$/m.exec(block)![1], purpose: /^    purpose: (.*)$/m.exec(block)![1],
    audience: /^    audience: (.*)$/m.exec(block)![1] as ModuleInfo['audience'], settings: [],
    requires: list('requires'), views: list('views'), status: 'enabled', reason: null, detail: null };
});
const TITLES = Object.fromEntries(ROWS.map((row) => [row.name, row.title]));
const only = (...on: string[]): ModuleInfo[] => ROWS.map((row) => (row.name === 'core' || on.includes(row.name) ? row
  : { ...row, status: 'disabled', reason: 'not_selected', detail: `The module ${row.title} is switched off. DIA_MODULES does not select it.` }));
const without = (...off: string[]) => only(...ROWS.map((row) => row.name).filter((name) => !off.includes(name)));
const changed = (name: string, change: Partial<ModuleInfo>) => ROWS.map((row) => (row.name === name ? { ...row, ...change } : row));
const viewsOf = (rows: ModuleInfo[] | null) => moduleViews(ref(rows));
const tabs = (rows: ModuleInfo[] | null) => APP_TABS.filter((tab) => viewsOf(rows).shown(tab));

test('navigation follows the modules of the API', () => {
  assert.deepEqual(tabs(ROWS), [...APP_TABS]);
  assert.deepEqual(tabs(null), [...APP_TABS], 'without a list every view shows');
  assert.deepEqual(tabs(only()), ['files', 'data', 'logs', 'config']);
  // The gate needs the regression check; Code quality stays for both of them.
  assert.deepEqual(tabs(only('release-gate', 'regression')), ['files', 'code-quality', 'data', 'logs', 'config']);
  const quality = viewsOf(only('release-gate', 'regression'));
  assert.deepEqual(QUALITY_PANELS.filter((panel) => quality.shown(`code-quality/${panel}`)), ['regression', 'release-gate']);
  assert.equal(quality.first(QUALITY_PANELS, 'code-quality'), 'regression');
  assert.equal(quality.first(APP_TABS), 'files', 'the address names no view and Chat is off');
  assert.equal(viewsOf(ROWS).first(APP_TABS), 'chat');
  // Two modules share the page: it goes when both are off.
  assert.equal(viewsOf(without('data-checks')).shown('schema'), true);
  assert.equal(viewsOf(without('data-checks', 'schema')).shown('schema'), false);
  assert.deepEqual(KNOWLEDGE_PANELS.filter((panel) => viewsOf(only()).shown(`files/${panel}`)), ['files', 'git-source']);
  assert.deepEqual(CONFIG_PANELS.filter((panel) => !viewsOf(only()).shown(`config/${panel}`)), ['prompt', 'runtime']);
});

test('every view of the manifest is a tab or panel of the app, and every tab belongs to a module', () => {
  const panels: Record<string, readonly string[]> = { 'code-quality': QUALITY_PANELS, files: KNOWLEDGE_PANELS, planning: PLANNING_PANELS, config: CONFIG_PANELS };
  assert.equal(ROWS.length, 15);
  for (const view of ROWS.flatMap((row) => row.views)) {
    const [tab, panel] = view.split('/');
    assert.ok((APP_TABS as readonly string[]).includes(tab) && (!panel || panels[tab]?.includes(panel)), view);
  }
  assert.deepEqual(APP_TABS.filter((tab) => !ROWS.some((row) => row.views.some((view) => view.split('/')[0] === tab))), []);
  assert.deepEqual(QUALITY_PANELS.filter((panel) => !ROWS.some((row) => row.views.includes(`code-quality/${panel}`))), []);
});

test('a module that failed to load keeps its place in navigation and says why it shows nothing', () => {
  const views = viewsOf(changed('chat', { status: 'degraded', reason: 'failed_to_load', detail: 'The module Chat could not be loaded. The API log has the error.' }));
  assert.equal(views.shown('chat'), true);
  assert.equal(views.on('chat'), false);
  assert.deepEqual(views.stopped('chat').map((module) => module.name), ['chat']);
  const limited = viewsOf(changed('chat', { status: 'degraded', reason: 'setting_missing', detail: 'No external chat model is set.' }));
  assert.deepEqual([limited.on('chat'), limited.stopped('chat').length, limited.limited('chat')[0].detail], [true, 0, 'No external chat model is set.']);
});

test('the page of a view that is off names the module, the reason and who can switch it on', () => {
  const page = mountView('components/ModuleOff.vue', { modules: only('regression'), props: { view: 'code-quality/release-gate' } });
  assert.deepEqual([page.state.names.value, page.state.selection.value], [TITLES['release-gate'], ['release-gate']]);
  page.props.view = 'code-quality';
  assert.equal(page.state.stopped.value.length, 0, 'the regression check still shows there');
  page.list.value = only();
  assert.match(page.state.names.value, / and /);
  assert.equal(page.state.stopped.value.length, 4);
  const template = readFileSync(fileURLToPath(new URL('../src/components/ModuleOff.vue', import.meta.url)), 'utf8');
  assert.match(template, /switched off/); assert.match(template, /Whoever runs this install/); assert.match(template, /DIA_MODULES/);
});

test('Code quality, Knowledge base and Settings offer only the panels of modules that are on', async () => {
  const modules = only('release-gate', 'regression');
  const quality = mountView('components/CodeQualityView.vue', { modules, props: { files: [] }, address: '/?tab=code-quality' });
  assert.deepEqual([...quality.state.visibleTabs.value].map((tab: any) => tab.id), ['regression', 'release-gate']);
  assert.equal(quality.state.activeTab.value, 'regression', 'Assessment is off, so the first tab that is on opens');
  assert.equal(quality.state.panelOff.value, false);
  quality.state.activeTab.value = 'release-gate';
  assert.equal(quality.page.searchParams.get('panel'), 'release-gate');
  quality.state.activeTab.value = 'regression';
  assert.equal(quality.page.searchParams.get('panel'), null);
  const linked = mountView('components/CodeQualityView.vue', { modules, props: { files: [] }, address: '/?tab=code-quality&panel=rules' });
  assert.deepEqual([linked.state.activeTab.value, linked.state.panelOff.value], ['rules', true], 'a link is not redirected');
  const settings = mountView('components/RAGConfig.vue', { modules, props: { config: {}, appearance: {} } });
  assert.equal(settings.state.visibleSections.value.some((section: any) => ['prompt', 'runtime'].includes(section.value)), false);
});

const CHECK = { check_id: 'rc_1', state: 'done', base_revision_id: 'rev_a', candidate_revision_id: 'rev_b', created_at: '2026-12-01T00:00:00Z',
  summary: { sections: { routes: 0, symbols: 0, packages: 0, rules: 0 }, attention: [], attention_total: 0 }, report: { contract_changes: [], partial: [], notes: [] } };
const checks = { useRevisionChecks: () => ({ base: ref(''), bases: ref([]), busy: ref(false), current: ref(CHECK), error: ref(''), loaded: ref(true), open() {},
  pairChecks: ref([CHECK]), root: () => '/api/regression/projects/shop/checks', running: ref(false), start() {} }) };
const upgrade = { useRegressionRows: () => ({ filters: { q: '', verdict: '' }, total: ref(1), counts: ref({}), page: ref(1), pages: ref(1), pageSize: 50, loading: ref(false),
  error: ref(''), go() {}, rows: ref([{ name: 'laravel', from: '10.0', to: '11.0', change: 'major', dev: false, notes: null }]) }) };
const partOff = (html: string, module: string) => new RegExp(`<stub[^>]* module="${module}"[^>]*>`).test(html);

test('parts of a module that is off say so', async () => {
  const part = await renderView('components/ModulePartOff.vue', { modules: only(), props: { module: 'runtime', part: 'Live screens' } });
  assert.match(part.replace(/<[^>]+>/g, ''), /Live screens: off\. This install runs without the module Runtime\b/);
  assert.equal((await renderView('components/ModulePartOff.vue', { modules: ROWS, props: { module: 'runtime', part: 'Live screens' } })).includes('Live screens'), false);
  const broken = changed('runtime', { status: 'degraded', reason: 'failed_to_load' });
  assert.match((await renderView('components/ModulePartOff.vue', { modules: broken, props: { module: 'runtime', part: 'Live screens' } })).replace(/<[^>]+>/g, ''), /could not be loaded/);

  // The regression report without the test checks, and its upgrade notes without the chat.
  const report = { props: { projectId: 'shop', candidateRevisionId: 'rev_b', revisions: [] }, stubs: { useRevisionChecks: checks } };
  const alone = await renderView('components/regression/RegressionCheck.vue', { ...report, modules: only('regression') });
  assert.ok(partOff(alone, 'test-checks') && !alone.includes('name="TestChangesSummary"'));
  assert.ok((await renderView('components/regression/RegressionCheck.vue', { ...report, modules: ROWS })).includes('name="TestChangesSummary"'));
  const packages = { props: { projectId: 'shop', checkUrl: '/x', contractChanges: [], focus: null }, stubs: { useRegressionRows: upgrade } };
  assert.match(await renderView('components/regression/RegressionDependencies.vue', { ...packages, modules: ROWS }), /with the agent/);
  assert.equal((await renderView('components/regression/RegressionDependencies.vue', { ...packages, modules: without('chat') })).includes('with the agent'), false);

  // Database schema belongs to two modules, and shows figures of a third.
  const schema = await renderView('components/DatabaseSchemaView.vue', { modules: only('data-checks') });
  assert.ok(partOff(schema, 'schema') && partOff(schema, 'runtime') && schema.includes('name="DataChecksPanel"') && !schema.includes('name="SchemaDraftPanel"'));
  const drafts = await renderView('components/DatabaseSchemaView.vue', { modules: only('schema') });
  assert.ok(partOff(drafts, 'data-checks') && drafts.includes('name="SchemaDraftPanel"') && !drafts.includes('name="DataChecksPanel"'));

  assert.ok(partOff(await renderView('components/checkins/SonarQubePanel.vue', { modules: only('check-ins'), props: { projectId: 'shop' } }), 'code-quality'));
  assert.ok(partOff(await renderView('components/code-quality/RuleLinksPanel.vue', { modules: only('runtime'), props: { projectId: 'shop', file: 'a.php', symbolIds: [] } }), 'business-rules'));
});

test('a page makes no call to a module that is off', async () => {
  const asked = async (path: string, options: Parameters<typeof mountView>[1], act?: (view: ReturnType<typeof mountView>) => unknown) => {
    const view = mountView(path, options);
    await act?.(view); await view.settle();
    return view.requests.map((request) => request.url);
  };
  const files = [{ id: 'f', name: 'shop.zip', project_id: 'shop', revision_id: `rev_${'a'.repeat(32)}`, state: 'ready' }];
  const open = (view: ReturnType<typeof mountView>) => view.state.loadProjectsAndPreferences().then(view.settle);
  const respond = ({ url }: { url: string }) => (url.endsWith('/api/code-quality/projects') ? { projects: files } : {});
  assert.deepEqual([...new Set(await asked('components/CodeQualityView.vue', { modules: only('release-gate', 'regression'), props: { files: [] }, respond }, open))],
    ['/api/code-quality/projects'], 'the revision list is core; everything else on opening belongs to the assessment');
  assert.ok((await asked('components/CodeQualityView.vue', { modules: ROWS, props: { files: [] }, respond }, open)).some((url) => url.endsWith('/reports')));

  const badges = async (modules: ModuleInfo[]) => asked('components/KnowledgeBaseView.vue', { modules, props: { files: [], projectId: 'shop', commitSha: '' } },
    (view) => view.state.loadStatus('shop'));
  assert.deepEqual(await badges(only()), ['/api/code-quality/projects/shop/git-source']);
  assert.equal((await badges(ROWS)).length, 3);

  const sonar = (view: ReturnType<typeof mountView>) => view.state.loadIssues();
  assert.deepEqual(await asked('components/checkins/SonarQubePanel.vue', { modules: only('check-ins'), props: { projectId: 'shop' } }, sonar), []);
  assert.deepEqual(await asked('components/code-quality/RuleLinksPanel.vue', { modules: only('runtime'), props: { projectId: 'shop', file: 'a.php', symbolIds: [] } }), []);
  assert.deepEqual(await asked('components/DatabaseSchemaView.vue', { modules: only('schema') }, (view) => view.state.loadRuntime()), []);
  assert.equal((await asked('components/UiMapView.vue', { modules: only('frontend') }, (view) => view.state.openLive())).some((url) => /screens/.test(url)), false);
  assert.equal((await asked('components/UiMapView.vue', { modules: ROWS }, (view) => view.state.openLive())).some((url) => /screens/.test(url)), true);
});

test('only operators are offered gate actions', async () => {
  const roles = (role: string, project_id = 'shop') => [{ project_id: 'other', role: 'admin' }, { project_id, role }];
  assert.deepEqual([roles('viewer'), roles('operator'), roles('admin'), roles('admin', '*'), []].map((projects) => mayOperate(projects, 'shop')),
    [false, true, true, true, false], 'an administrator of every project has the project *');
  assert.equal(mayOperate([{ project_id: 'shop', role: 'viewer' }, { project_id: '*', role: 'admin' }], 'shop'), true);

  const held = { outcome: 'conditional', reason: 'needs_acceptance', check_id: 'rc_1', baseline: null, checks: [], acceptances: [], findings: [
    { finding_id: 'f1', category: 'contract', severity: 'high', confidence: 'probable', effect: 'needs_acceptance', summary: 'A field became optional', evidence: [], acceptance: null }] };
  const page = async (canOperate: boolean) => (await renderView('components/release/ReleaseGate.vue', {
    modules: ROWS, props: { projectId: 'shop', candidateCommit: 'a'.repeat(40), canOperate }, state: { gate: held } })).replace(/<!--.*?-->/g, '');
  const viewer = await page(false);
  assert.match(viewer, /A field became optional/, 'a viewer still reads the gate');
  assert.equal(/Accept…|Record baseline/.test(viewer), false);
  const operator = await page(true);
  assert.match(operator, /Accept…/); assert.match(operator, /Record baseline/);
  assert.match(readFileSync(fileURLToPath(new URL('../src/components/CodeQualityView.vue', import.meta.url)), 'utf8'), /<ReleaseGate[^>]*:can-operate="mayOperate\(roles, /);
  assert.match(readFileSync(fileURLToPath(new URL('../src/App.vue', import.meta.url)), 'utf8'), /<CodeQualityView[^>]*:roles="authProjects"/);
});

test('Modules lists every module with its status and reason', async () => {
  const setting = { name: 'live-scanner', title: 'Live scanner', required: false, features: ['Live checks'], configured: false, reason: 'LIVE_EGRESS_CONTROL_TOKEN is not set.' };
  const modules = only('chat', 'code-quality').map((row) => (row.name === 'chat' ? { ...row, status: 'degraded' as const, reason: 'setting_missing', detail: 'No external chat model is set.' }
    : row.name === 'code-quality' ? { ...row, settings: [setting, { ...setting, title: 'SonarQube worker', configured: null, reason: 'Set for each project.' }] } : row));
  const html = await renderView('components/config/ModulesCard.vue', { modules });
  const rows = Object.fromEntries([...html.matchAll(/<tr data-module="([\w-]+)">(.*?)<\/tr>/g)].map(([, name, row]) => [name, row.replace(/<[^>]+>/g, ' ').replace(/&#39;/g, "'").replace(/\s+/g, ' ')]));
  assert.deepEqual(Object.keys(rows), ROWS.map((row) => row.name));
  for (const row of ROWS) assert.ok(rows[row.name].includes(row.title) && rows[row.name].includes(row.purpose), row.name);
  assert.match(rows.chat, /Developers Needs attention No external chat model is set\./);
  assert.match(rows['release-gate'], /Also starts: Regression check Teams Off The module Release gate is switched off\. DIA_MODULES does not select it\./);
  assert.match(rows['code-quality'], /Teams On Live scanner: LIVE_EGRESS_CONTROL_TOKEN is not set\. Not available: Live checks\./);
  assert.equal(rows['code-quality'].includes('SonarQube worker'), false, 'a setting of each project is not missing here');
  assert.match(await renderView('components/config/ModulesCard.vue', { modules: null }), /could not be read/);
  assert.equal(viewsOf(only()).shown('config/modules'), true, 'every install and every user can open it');
});
