import assert from 'node:assert/strict';
import test from 'node:test';
import { confirmed, velocitySentence, changesSentence, coverageSentences, remap, staleSentence, type Overview, type Recommendation, type Row } from '../src/components/planning/planningView';
import { mountView, renderView, type Request } from './viewHarness';

const row = (id: string, more: Partial<Row> = {}): Row => ({ id, source: 'roadmap', origin: '2027', title: `Task ${id}`, detail: '', owner: '', score: 20,
  parts: [{ part: 'goals', points: 20, reason: 'Serves “Grow” (medium).' }], due_on: null, size: null, jira_key: null, jira_url: null, waits: null, fit: null, merged: [], computed_position: 1,
  decision: null, note: null, ...more });
const list = (more: Partial<Recommendation> = {}): Recommendation => ({ recommendation_id: `prc_${'a'.repeat(32)}`, version: 3, created_at: '2027-01-10T10:00:00Z', created_by: 'olga',
  model: null, model_note: null, summary: '', rows: [row('a'), row('b')], total: 2, capacity_days: null, coverage: { evidence: { status: 'ok' } }, inputs_changed: false,
  suggestions: [], rejected_rows: [], ...more });
const overview = (more: Partial<Overview> = {}): Overview => ({ role: 'operator', jira: null, repositories: [], velocity_enabled: false, model: { consent: false, configured: true }, roadmaps: [], goals: [], requests: [], capacity: [],
  recommendation: list(), running: false, failed: null, ...more });
const call = async () => ({});
/** A plain copy: views run in their own JavaScript context, whose arrays and objects are never strictly equal to ours. */
const plain = (value: unknown) => JSON.parse(JSON.stringify(value));
const show = (more: Partial<Overview>) => renderView('components/planning/PlanRecommendation.vue', { props: { overview: overview(more), call } });

test('the page says when a list may be out of date', () => {
  const now = Date.parse('2027-01-12T10:00:00Z');
  assert.equal(staleSentence(list(), now), '');
  assert.match(staleSentence(list({ inputs_changed: true }), now), /changed after this list was made/);
  assert.match(staleSentence(list(), Date.parse('2027-01-20T10:00:00Z')), /10 days old/);
});

test('what the list could not see is named', () => {
  assert.deepEqual(coverageSentences({ evidence: { status: 'ok', unavailable: ['Regression check is off.'] } }), ['Not read: Regression check is off.']);
  assert.deepEqual(coverageSentences({ evidence: { status: 'unavailable', reason: 'It failed.' } }), ['Problems DIA found are not on the list. It failed.']);
  const base = { unit: 'points' as const, period: 'sprint' as const, periods: 6 };
  assert.equal(velocitySentence({ ...base, enough: true, low: 4, high: 9.5, finished: 12, cycle_days: 2 }), 'You usually finish 4 to 9.5 points a sprint. This rests on 12 finished issues in the last sprints. Half of your issues took 2 days or less from start to finish.');
  assert.match(velocitySentence({ ...base, periods: 1, enough: false }), /not enough data yet: 1 period with/);
  const row = { title: '', jira_url: '', size: null, due_on: null, person_id: null, options: [], note: null };
  assert.deepEqual(confirmed([{ ...row, issue_key: 'S-1' }, { ...row, issue_key: 'S-2' }], { 'S-1': '', 'S-2': 'p' }), [{ issue_key: 'S-2', person_id: 'p' }], 'nobody picked means nothing is written');
  assert.match(coverageSentences({ evidence: { status: 'ok' }, jira: { status: 'unavailable', reason: 'It refused the token.' } })[0], /^Jira was not up to date: It refused the token\.$/);
  assert.equal(changesSentence({ added: [], removed: [], changed: [] }), 'Nothing differs from the stored version.');
});

test('a corrected column takes the field from the column that had it', () => {
  const columns = [{ index: 0, name: 'Wat', field: null, sample: '' }, { index: 1, name: 'Naam', field: 'title', sample: '' }, { index: 2, name: 'Op', field: 'due_on', sample: '' }];
  assert.deepEqual(remap(columns, 0, 'title'), { title: 0, due_on: 2 });
  assert.deepEqual(remap(columns, 1, ''), { due_on: 2 });
});

test('every row shows its score with the reason of each part, and what the AI wrote is marked', async () => {
  const html = await show({ recommendation: list({ summary: 'Do a first.', rows: [row('a', { note: { why: 'It pays.', risks: ['May slip'], missing: [] }, waits: 'It is blocked.' })] }) });
  for (const text of ['Serves “Grow” (medium).', 'Written by AI', 'It pays.', 'May slip', 'Can\'t start yet. It is blocked.', 'DIA computed the order']) {
    assert.ok(html.replaceAll('&#39;', "'").includes(text), text);
  }
});

test('a member reads the list and gets no button to decide', async () => {
  const member = await show({ role: 'viewer' });
  assert.ok(member.includes('Task a') && !member.includes('Accept') && !member.includes('Make a new list'));
  assert.ok((await show({})).includes('Accept Task a'));
});

test('text from people and the model is shown as text', async () => {
  assert.ok(!(await show({ recommendation: list({ summary: '<img src=x onerror=alert(1)>', rows: [row('a', { title: '<script>x</script>' })] }) })).match(/<img|<script>/));
});

test('rejecting needs a reason and sends it; a refusal is shown', async () => {
  const sent: unknown[][] = [];
  let refuse = false;
  const view = mountView('components/planning/PlanRecommendation.vue', { props: { overview: overview(), call: async (...args: unknown[]) => { sent.push(args); if (refuse) throw new Error('Reload the page.'); } } });
  view.state.ask(row('a'), 'reject');
  view.state.asking.reason = 'No budget';
  await view.state.submit(row('a'));
  assert.deepEqual(plain(sent[0]), [`/recommendations/prc_${'a'.repeat(32)}/decisions`, 'POST', { candidate_id: 'a', action: 'reject', reason: 'No budget' }]);
  assert.equal(view.state.asking.id, '');
  view.state.ask(row('a'), 'move');
  assert.equal(view.state.asking.before, 'b');
  view.state.asking.reason = 'Sooner'; view.state.asking.before = ''; refuse = true;
  await view.state.submit(row('a'));
  assert.deepEqual((sent[1][2] as any).before_id, null);
  assert.equal(view.state.error.value, 'Reload the page.');
  assert.deepEqual(plain(view.emitted.map(([event]) => event)), ['reload', 'reload']);
});

test('an import saves only the ticked tasks, against the version it was compared with', async () => {
  const items = ['One', 'Two'].map((title) => ({ title, status: 'todo', from_model: true }));
  const preview = { filename: 'v2.csv', items, warnings: [], sheets: [], sheet: '', columns: [{ index: 0, name: 'Wie', field: 'owner', sample: 'Ann' }], has_text: false, model_blocked: null, version: 4, changes: null, new_goals: [] };
  const sent: any[][] = [];
  const view = mountView('components/planning/PlanImport.vue', { props: { roadmap: { roadmap_id: 'prm_1', name: '2027' }, call: async (...args: any[]) => { sent.push(args); return preview; } } });
  await view.state.choose({ name: 'Plan ü.csv', size: 10 });
  assert.equal(decodeURIComponent(sent[0][3]['X-File-Name']), 'Plan ü.csv');
  assert.deepEqual(plain(JSON.parse(decodeURIComponent(sent[0][3]['X-Import-Options']))), { roadmap_id: 'prm_1' });
  view.state.toggle(0);
  await view.state.save();
  assert.deepEqual(plain(sent[1]), ['/imports/apply', 'POST', { roadmap_id: 'prm_1', version: 4, name: '2027', filename: 'v2.csv', items: [{ title: 'Two', status: 'todo' }], sheet: '', columns: [{ name: 'Wie', field: 'owner' }] }]);
  assert.deepEqual(plain(view.emitted), [['saved', []]]);
  await view.state.choose({ name: 'big.csv', size: 21 * 1024 * 1024 });
  assert.equal(sent.length, 2);
  assert.match(view.state.error.value, /larger than 20 MB/);
});

test('the page loads the picked project and shows the reason when that fails', async () => {
  const view = mountView('components/PlanningView.vue', { respond: (_request: Request) => overview() });
  await view.settle();
  assert.deepEqual(view.requests.map((request) => request.url).sort(), ['/api/developer-measures/projects/shop/notice', '/api/planning/projects/shop']);
  assert.equal(view.state.overview.value.recommendation.version, 3);
  const refused = mountView('components/PlanningView.vue', { respond: () => Response.json({ detail: 'Planning is unavailable.' }, { status: 502 }) });
  await refused.settle();
  assert.equal(refused.state.error.value, 'Planning is unavailable.');
});

test('every member is told that people are measured, and only an admin gets the tab with the figures', async () => {
  const open = async (role: Overview['role'], options: object = {}) => {
    const view = mountView('components/PlanningView.vue', { respond: (request: Request) => (request.url.includes('/notice') ? { on: true, measures: ['Tasks you finished'] } : overview({ role })), ...options });
    await view.settle();
    return { notice: [...view.state.notice.value], tabs: view.state.shown.value.map((tab: { id: string }) => tab.id), asked: view.requests.map((request) => request.url) };
  };
  for (const role of ['viewer', 'operator'] as const) {
    const seen = await open(role);
    assert.deepEqual([seen.notice, seen.tabs.includes('measures')], [['Tasks you finished'], false], role);
  }
  assert.ok((await open('admin')).tabs.includes('measures'));
  const off = await open('admin', { modules: [{ name: 'developer-measures', title: 'Developer measures', views: ['planning/measures'], status: 'disabled', reason: 'not_selected' }] });
  assert.deepEqual([off.notice, off.tabs.includes('measures'), off.asked], [[], false, ['/api/planning/projects/shop']]);
});

test('only an admin can switch the external model on', async () => {
  const draw = (role: Overview['role']) => renderView('components/planning/PlanInputs.vue', { props: { overview: overview({ role }), call } });
  assert.ok((await draw('admin')).includes('ToggleCard'));
  assert.ok((await draw('operator')).includes('A project admin can change this.'));
});
