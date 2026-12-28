/** Callers in the Routes tab, as they are drawn. Spec: .archcore/linked-repositories/linked-repositories.spec.md */
import assert from 'node:assert/strict';
import test from 'node:test';
import { ref } from 'vue';
import { readableCallers } from '../src/utils/routeCallers';
import { renderView } from './viewHarness';

const route = (path: string, verdict: string) => ({ method: 'GET', path, verdict, coverage: [], depends_on: [], handler_path: 'a.php', handler_line: 1 });
const rows = [route('/used', 'suspected_regression'), route('/same', 'unchanged'), route('/free', 'not_covered')];
const caller = (path: string) => ({ route: `GET ${path}`, request: `GET ${path}`, when: 'now', gone_in_newest: false, possible: false, files: [{ file: 'src/a.ts', line: 7 }], components: [], screens: [{ path: '/cart', app: null }] });
const answer = readableCallers({ project_id: 'api', routes: rows.map((row) => `GET ${row.path}`), front_ends: [{ project_id: 'web', checked: true, reason: null, live: { revision_id: 'r' }, callers: [caller('/used'), caller('/same')], callers_total: 2 }] }, () => true);
const draw = (state: Record<string, unknown>) => renderView('components/regression/RegressionRoutes.vue', {
  props: { projectId: 'api', checkUrl: '/check', focus: null }, state,
  stubs: { '/useRegressionRows': { useRegressionRows: () => ({ filters: {}, rows: ref(rows), total: ref(3), counts: ref({}), page: ref(0), pages: ref(1), pageSize: 50, loading: ref(false), error: ref(''), go() {} }) } } });

test('callers stand under their route, and an unchanged route raises no alarm', async () => {
  const html = await draw({ callers: answer });
  assert.equal((html.match(/<th /g) || []).length, 4);                       // no column of its own, which was cut off in a small window
  const cell = (path: string) => html.slice(html.indexOf(`GET ${path}<`)).split('</td>')[0];
  assert.match(cell('/used'), /text-rose-200[^>]*>Front end: Would break users now/);
  assert.match(cell('/used'), /Screen \/cart[\s\S]*src\/a\.ts:7/);
  assert.match(cell('/same'), /text-slate-400[^>]*>Front end: Would break users now/);
  assert.match(cell('/free'), /<span[^>]*>Front end: No caller found/);
});

test('the tab says that callers are still being checked, and nothing when no front end is linked', async () => {
  assert.match(await draw({ checkingCallers: true }), /Checking which linked front ends/);
  assert.doesNotMatch(await draw({ callers: readableCallers({ project_id: 'api', routes: [], front_ends: [] }, () => true) }), /Front end:/);
});
