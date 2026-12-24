import assert from 'node:assert/strict';
import test from 'node:test';
import { belongsTo, buildDefinition, compareTables, constantType, describeDatabase, draftCheck, emptyForm, emptyTerm, explainCheck, formFrom, FormError, HelperUnavailable,
  likelyTimeColumn, liveTables, mayMissTheProblem, mayStillHappen, newCheck, runCheck, savedTables, tableKey, type CheckForm, type CheckKind, type CheckTable, type SavedCheck } from '../src/utils/dataChecks';

const table = (name: string, columns: Record<string, string>, namespace: string | null = 'app'): CheckTable => ({ namespace, name, primaryKey: ['id'], enums: {}, foreignKeys: [],
  columns: Object.entries({ id: 'bigint', ...columns }).map(([column, type]) => ({ name: column, type })) });
const orders = table('orders', { customer_id: 'bigint', status: 'varchar(20)', total: 'decimal(10,2)', discount: 'decimal(10,2)', paid_at: 'datetime', starts_at: 'date', ends_at: 'date', open: 'boolean', created_at: 'datetime', updated_at: 'datetime' });
const customers = table('customers', { email: 'varchar(255)', deleted_at: 'datetime' });
const items = table('order_items', { order_id: 'bigint', quantity: 'int unsigned', unit_price: 'decimal(10,2)' });
const tables = [orders, customers, items];
const form = (kind: CheckKind, change: Partial<CheckForm>): CheckForm => ({ ...emptyForm(kind, orders), timeColumn: '', ...change });
const build = (kind: CheckKind, change: Partial<CheckForm>, engine = 'mysql') => buildDefinition(form(kind, change), orders, tables, engine);

const FORMS: Array<[CheckKind, Partial<CheckForm>, string]> = [
  ['orphan', { columns: ['customer_id'], target: tableKey(customers), targetColumns: ['id'], softDelete: 'deleted_at' },
    'A row of orders is bad when customer_id points to a row of customers (id) that does not exist, or that is deleted because deleted_at is filled in.'],
  ['allowed_values', { columns: ['status'], values: 'paid\nopen\n\n' }, 'A row of orders is bad when status is something other than “paid” or “open”.'],
  ['required_when', { columns: ['paid_at'], condition: [{ column: 'status', op: '=', value: 'paid' }, { column: 'total', op: '>', value: '0' }] },
    'A row of orders is bad when paid_at is empty although status is “paid” and total is more than 0.'],
  ['order', { columns: ['starts_at', 'ends_at'], filter: [{ column: 'open', op: '=', value: 'true' }] },
    'A row of orders is bad when starts_at is later or larger than ends_at. Only rows where open is true are checked.'],
  ['range', { columns: ['discount'], minimum: '0', maximum: '99.5' }, 'A row of orders is bad when discount is below 0 or above 99.5.'],
  ['aggregate_match', { columns: ['total'], tolerance: '0.01', terms: [
    { ...emptyTerm(), child: tableKey(items), column: 'quantity', times: 'unit_price', childColumn: 'order_id', parentColumn: 'id' },
    { ...emptyTerm(), sign: '-', source: 'column', column: 'discount' }] },
    'A row of orders is bad when total differs from the sum of quantity × unit_price in its order_items rows (order_id = id) (0 when empty) minus discount (0 when empty) by more than 0.01.'],
  ['duplicate', { columns: ['customer_id', 'status'] }, 'A row of orders is bad when another row has the same customer_id and status.'],
];

test('every kind of check can be written, read in plain words and opened again', () => {
  for (const [kind, change, words] of FORMS) {
    for (const engine of ['mysql', 'mariadb', 'postgresql']) {
      const definition = build(kind, change, engine);
      assert.equal(explainCheck(definition), words);
      const again = formFrom(definition, orders, tables, engine);
      assert.ok(again, `${kind} on ${engine}`);
      assert.deepEqual(buildDefinition(again, orders, tables, engine), definition);
    }
  }
});

test('the words name the time column, because its values are saved for the project', () => {
  const words = (timeColumn: string) => explainCheck(build('range', { columns: ['discount'], minimum: '0', timeColumn }));
  assert.match(words('updated_at'), /The earliest and latest updated_at of the bad rows are saved with the counts\.$/);
  assert.doesNotMatch(words(''), /saved with/);
});

test('a check leaves the database open on MySQL and MariaDB and names the schema on PostgreSQL', () => {
  const change = FORMS[0][1];
  const named = build('orphan', change, 'postgresql');
  assert.deepEqual([named.namespace, named.parameters.target_namespace], ['app', 'app']);
  for (const engine of ['mysql', 'mariadb']) {
    const open = build('orphan', change, engine);
    assert.deepEqual([open.namespace, open.parameters.target_namespace], [null, null]);
    // A check that still names a database opens in the form and becomes portable when it is saved.
    assert.ok(formFrom(named, orders, tables, engine));
  }
  assert.equal(buildDefinition(form('duplicate', { columns: ['status'] }), { ...orders, namespace: null }, tables, 'postgresql').namespace, 'public');
});

test('a check the form cannot show completely is not opened in it', () => {
  const definition = build('range', { columns: ['discount'], minimum: '0' });
  const column = { op: 'column', name: 'status' }, value = { op: 'constant', type: 'text', value: 'x' };
  for (const filter of [{ op: 'or', args: [{ op: '=', args: [column, value] }, { op: 'is_null', args: [column] }] }, { op: '=', args: [value, column] }, { op: 'not', args: [{ op: 'is_null', args: [column] }] }]) {
    assert.equal(formFrom({ ...definition, filter }, orders, tables, 'mysql'), null);
  }
  const lines = build('allowed_values', { columns: ['status'], values: 'a' });
  assert.equal(formFrom({ ...lines, parameters: { ...lines.parameters, values: [{ type: 'text', value: 'a\nb' }] } }, orders, tables, 'mysql'), null);
  assert.equal(formFrom(build('orphan', FORMS[0][1]), orders, [orders], 'mysql'), null);
  const total = build('aggregate_match', FORMS[5][1]);
  total.parameters.children[0].filter = { op: 'is_null', args: [column] };
  assert.equal(formFrom(total, orders, tables, 'mysql'), null);
});

test('a draft opens in the form whatever it calls its child rows and its numbers', () => {
  const draft = structuredClone(build('aggregate_match', { ...FORMS[5][1], tolerance: '0' }));
  draft.parameters.children[0].name = 'items';
  draft.parameters.expression.args[0].args[0].child = 'items';
  draft.parameters.tolerance = { type: 'decimal', value: '0' };
  draft.parameters.expression.args[1].args[1].type = 'integer';
  assert.ok(formFrom(draft, orders, tables, 'mysql'));
  draft.parameters.expression.args[1].args[1].value = '1';
  assert.equal(formFrom(draft, orders, tables, 'mysql'), null);
});

test('an incomplete form says what is missing', () => {
  const problem = (kind: CheckKind, change: Partial<CheckForm>) => { try { build(kind, change); return ''; } catch (error) { assert.ok(error instanceof FormError); return error.message; } };
  assert.match(problem('duplicate', {}), /Choose a column/);
  assert.match(problem('order', { columns: ['starts_at', 'starts_at'] }), /different columns/);
  assert.match(problem('range', { columns: ['total'] }), /minimum, a maximum/);
  assert.match(problem('range', { columns: ['total'], minimum: '1e5' }), /plain number/);
  assert.match(problem('allowed_values', { columns: ['status'], values: ' \n' }), /at least one/);
  assert.match(problem('order', { columns: ['starts_at', 'ends_at'], filter: [{ column: 'starts_at', op: '>', value: 'soon' }] }), /2026-12-31/);
  assert.match(problem('aggregate_match', { columns: ['total'], terms: [{ ...emptyTerm(), source: 'column', column: 'discount' }] }), /other table/);
});

test('constants take the type of their column and keep their digits', () => {
  assert.deepEqual(build('allowed_values', { columns: ['total'], values: '1\n12345678901234567.89' }).parameters.values,
    [{ type: 'decimal', value: '1' }, { type: 'decimal', value: '12345678901234567.89' }]);
  const kinds = { 'int(11) unsigned': 'integer', bigserial: 'integer', int4: 'integer', 'numeric(10,2)': 'decimal', 'double precision': 'decimal', bool: 'boolean',
    'timestamp with time zone': 'datetime', date: 'date', 'integer[]': 'text', interval: 'text', "enum('a')": 'text', point: 'text' };
  for (const [type, expected] of Object.entries(kinds)) assert.equal(constantType(type), expected, type);
  assert.equal(likelyTimeColumn(orders), 'updated_at');
  assert.equal(likelyTimeColumn(items), '');
});

const source = { project_id: 'shop', environment: 'staging', host_id: 'h', container_id: 'c', image_id: 'i', service: 'db', state: 'running', updated_at: '' };
const saved = { check_id: `dc_${'1'.repeat(32)}`, version: 2, definition: build('duplicate', { columns: ['status'] }) } as SavedCheck;
const reply = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });
const SECRET_VALUE = 'row-value-that-must-stay-here';

/** Records what the browser sends to the API and to the helper. */
function network(answer: any, storeStatus = 201) {
  const api: Array<{ url: string; body: any }> = [], helper: Array<{ url: string; body: any; token: string }> = [];
  return { api, helper,
    request: async (url: string, init?: RequestInit) => {
      api.push({ url, body: JSON.parse(init!.body as string) });
      return url.endsWith('/authorization') ? reply({ token: 'one-use' }) : reply(storeStatus < 300 ? { run: { run_id: 'r' } } : { detail: 'This result has expired.' }, storeStatus);
    },
    local: async (url: string, init?: RequestInit) => {
      helper.push({ url, body: JSON.parse(init!.body as string), token: (init!.headers as any).Authorization });
      return reply(answer);
    } };
}
const ok = { status: 'ok', samples: [{ key: { id: '1' }, values: { status: SECRET_VALUE } }],
  result: { operation: 'check', summary: { kind: 'summary', rows_checked: 9, bad_rows: 1 }, provenance: {}, sub: 'a', origin: 'o', expires_at: 1, receipt: 'x', samples: [SECRET_VALUE], note: SECRET_VALUE } };

test('a run is authorized for the saved version, and no sample value goes back to the API', async () => {
  const net = network(ok);
  const outcome = await runCheck(net.request, 'shop', saved, source, 'app', net.local);
  assert.deepEqual(net.api[0], { url: '/api/runtime/projects/shop/data-checks/authorization', body: { operation: 'check', source, database: 'app', check_id: saved.check_id, version: 2 } });
  assert.deepEqual(net.helper, [{ url: 'http://127.0.0.1:47831/runtime-data-checks/check', body: { source, database: 'app', check: saved.definition }, token: 'Bearer one-use' }]);
  assert.equal(outcome.samples[0].values.status, SECRET_VALUE);
  assert.equal(net.api.length, 2);
  assert.deepEqual(Object.keys(net.api[1].body).sort(), ['expires_at', 'operation', 'origin', 'provenance', 'receipt', 'sub', 'summary']);
  assert.equal(JSON.stringify(net.api).includes(SECRET_VALUE), false);
});

test('a run that counted nothing is not stored, and counts that could not be stored are still shown', async () => {
  const stopped = network({ status: 'timed_out', detail: 'Add a filter.' });
  assert.deepEqual(await runCheck(stopped.request, 'shop', saved, source, 'app', stopped.local), { status: 'timed_out', detail: 'Add a filter.', samples: [], counts: null, run: null });
  assert.equal(stopped.api.length, 1);
  const refused = network(ok, 403);
  const outcome = await runCheck(refused.request, 'shop', saved, source, 'app', refused.local);
  assert.deepEqual([outcome.counts, outcome.run, outcome.samples.length], [{ rows_checked: 9, bad_rows: 1 }, null, 1]);
  assert.match(outcome.detail, /not saved: This result has expired/);
});

test('a helper that does not answer is told apart from a refusal, which never reaches it', async () => {
  const net = network(ok);
  await assert.rejects(describeDatabase(net.request, 'shop', source, '', [], async () => { throw new TypeError('refused'); }), HelperUnavailable);
  let asked = 0;
  await assert.rejects(describeDatabase(async () => reply({ detail: 'Not enabled.' }, 403), 'shop', source, '', [], async () => { asked++; return reply({}); }),
    (error: Error) => !(error instanceof HelperUnavailable) && error.message === 'Not enabled.');
  assert.equal(asked, 0);
});

test('only base tables of the live database are offered', () => {
  const live = (name: string, extra = {}) => ({ table: { namespace: 'public', name, columns: [{ id: `${name}1`, name: 'id', type: 'integer' }], keys: [{ kind: 'unique', column_ids: [`${name}1`] }, { kind: 'primary', column_ids: [`${name}1`] }] },
    fact: { namespace: 'public', table: name, base_table: true, partition: false, enums: {}, foreign_keys: [{ name: 'fk', validated: true, columns: ['a'], target_namespace: 'public', target_table: 'b', target_columns: ['id'] }], ...extra } });
  const all = [live('orders'), live('a_view', { base_table: false }), live('orders_2026', { partition: true })];
  assert.deepEqual(liveTables({ schema: { tables: all.map(item => item.table) }, facts: all.map(item => item.fact) }),
    [{ namespace: 'public', name: 'orders', columns: [{ name: 'id', type: 'integer' }], primaryKey: ['id'], enums: {}, foreignKeys: [{ columns: ['a'], target_namespace: 'public', target_table: 'b', target_columns: ['id'] }] }]);
});

test('the page says where its schema differs from the database, unless they are unrelated', () => {
  const page = savedTables({ tables: [
    { id: '1', name: 'Orders', fields: [{ id: 'a', name: 'ID', type: 'int', nullable: false, primaryKey: true }, { id: 'b', name: 'coupon', type: 'text', nullable: true, primaryKey: false }] },
    { id: '2', name: 'old', fields: [] }], refs: [{ id: 'r', sourceTable: '1', sourceColumn: 'coupon', targetTable: '2', targetColumn: 'id' }], warnings: [], source: {} } as any);
  assert.deepEqual(page[0].primaryKey, ['ID']);
  assert.deepEqual(page.map(item => item.foreignKeys.length), [1, 0]);
  const live = [table('orders', { status: 'text' }), table('extra', {})];
  assert.deepEqual(compareTables(page, live), [{ table: 'Orders', missing: false, onlySaved: ['coupon'], onlyLive: ['status'] }, { table: 'old', missing: true, onlySaved: [], onlyLive: [] }]);
  assert.equal(compareTables(page, [table('other', {})]), null);
  assert.deepEqual(compareTables(live, live), []);
});

test('a check is listed for the databases it can run in', () => {
  const at = (namespace: string | null) => ({ definition: { ...saved.definition, namespace } });
  assert.deepEqual([null, 'shop', 'other'].map(name => belongsTo(at(name), 'mysql', 'shop')), [true, true, false]);
  assert.deepEqual([null, 'public'].map(name => belongsTo(at(name), 'postgresql', 'shop')), [false, true]);
  assert.deepEqual([null, 'shop'].map(name => belongsTo(at(name), '', '')), [true, true]);
});

test('bad rows that changed shortly before the run raise the warning', () => {
  const run = (latest: string | null, bad_rows = 1) => mayStillHappen({ latest, bad_rows, ran_at: '2026-12-24T12:00:00.123456+00:00' });
  for (const latest of ['2026-12-24 11:00:00+00', '2026-12-23 16:00:00+03:30', '2026-12-24 15:29:00.5', '2026-12-23 12:30:00.123456', '2026-12-23']) assert.equal(run(latest), true, latest);
  for (const latest of ['2026-12-23 11:00:00+00', '2026-12-23 15:00:00+03:30', '2026-12-22 12:00:00', '2026-12-21', null]) assert.equal(run(latest), false, String(latest));
  assert.equal(run('2026-12-24 11:00:00+00', 0), false);
});

test('a draft is asked for with the structure of the tables, and its evidence is saved with it', async () => {
  const calls: any[] = [];
  await draftCheck(async (url, init) => { calls.push([url, JSON.parse(init!.body as string)]); return reply({ status: 'none', reason: '', gaps: [] }); }, 'shop', 'totals are wrong', items, tables, 'mysql');
  const [[url, body]] = calls;
  assert.equal(url, '/api/runtime/projects/shop/data-checks/draft');
  assert.deepEqual([body.description, body.engine, body.tables[body.table].name], ['totals are wrong', 'mysql', 'order_items']);
  assert.deepEqual(Object.keys(body.tables[0]).sort(), ['columns', 'enums', 'foreign_keys', 'name', 'namespace', 'primary_key']);
  const draft = { definition: saved.definition, digest: 'd', origin: 'drafted_by_ai' as const, reason: 'r', gaps: ['g'], revision_id: 'rev', source_references: [{ file: 'a', line: 3 }], rule_document_id: 'doc', rule_title: 't' };
  assert.deepEqual(newCheck(draft), { definition: saved.definition, origin: 'drafted_by_ai', source_references: [{ file: 'a', line: 3 }], revision_id: 'rev', rule_document_id: 'doc' });
  assert.deepEqual(newCheck({ definition: saved.definition, digest: 'd', origin: 'database', guessed_from: 'names', reason: 'r' }), { definition: saved.definition, origin: 'database' });
});

test('no bad rows raise a doubt only for a check that AI drafted', () => {
  assert.equal(mayMissTheProblem({ origin: 'drafted_by_ai' }, { bad_rows: 0 }), true);
  assert.equal(mayMissTheProblem({ origin: 'drafted_by_ai' }, { bad_rows: 1 }), false);
  assert.equal(mayMissTheProblem({ origin: 'drafted_by_ai' }, null), false);
  for (const origin of ['manual', 'database', 'data_library']) assert.equal(mayMissTheProblem({ origin }, { bad_rows: 0 }), false);
});
