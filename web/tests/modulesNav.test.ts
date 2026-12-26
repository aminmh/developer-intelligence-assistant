/**
 * What the web app shows of each module (.archcore/modules/optional-modules.spec.md clauses 7-9, 18, 29-31, F5 and F7).
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { ref } from 'vue';
import { APP_TABS, CONFIG_PANELS, KNOWLEDGE_PANELS, QUALITY_PANELS, moduleViews, type ModuleInfo } from '../src/utils/modules';
import { mountView } from './viewHarness';

// The rows come from the real manifest, so a view that is renamed in only one place fails here.
const manifest = readFileSync(fileURLToPath(new URL('../../api/Python-Service/app/config/modules.yml', import.meta.url)), 'utf8').split('\nmodules:\n')[1];
const ROWS: ModuleInfo[] = manifest.split(/^  (?=[\w-]+:$)/m).slice(1).map((block) => {
  const list = (key: string) => (new RegExp(`^    ${key}: \\[(.*)\\]`, 'm').exec(block)?.[1] ?? '').split(',').map((item) => item.trim()).filter(Boolean);
  return { name: block.split(':')[0], title: /^    title: (.*)$/m.exec(block)![1], audience: /^    audience: (.*)$/m.exec(block)![1],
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
  const panels: Record<string, readonly string[]> = { 'code-quality': QUALITY_PANELS, files: KNOWLEDGE_PANELS, config: CONFIG_PANELS };
  assert.equal(ROWS.length, 13);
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
