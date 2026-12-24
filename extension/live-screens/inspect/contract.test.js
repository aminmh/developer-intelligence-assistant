'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { check, say, readsOf, empties, schemaFor, cleanShape, alike } = require('./contract.js');
const { shapeOf } = require('./watch.js');
const { describeAnswer, addressOf, wire } = require('./problems.js');

const shape = (value) => cleanShape(JSON.parse(JSON.stringify(shapeOf([value], 0, { count: 500 }))));
const SCHEMAS = {
  Faq: { type: 'object', properties: { id: { type: 'integer' }, question: { type: 'string' }, answer: { type: 'string', nullable: true }, price: { type: 'number' }, meta: { type: 'object', properties: { a: { type: 'string' } } } } },
  Page: { type: 'object', required: ['page'], properties: { page: { type: 'integer' }, totalItems: { type: 'integer' } } },
};
const LIST = { type: 'object', properties: { data: { type: 'array', items: { $ref: '#/schemas/Faq' } }, pagination: { $ref: '#/schemas/Page' } } };
const GOOD = { data: [{ id: 1, question: 'q', answer: null, price: 2.5, meta: [] }, { id: 2, question: 'q' }], pagination: { page: 1, totalItems: 2 } };
const read = (path, more) => ({ path, places: [{ file: 'src/faq/faq.component.ts', line: 45 }], components: new Set(['faq']), shared: false, ...more });
const READS = [read('data'), read('data[].question'), read('pagination.totalItems')];
const lines = (value, reads = READS, schema = LIST) => check(shape(value), reads, schema, SCHEMAS).map((item) => `${item.read ? '' : '(rest) '}${say(item)}`);

test('an answer that fits says nothing, and an optional field may be absent', () => {
  assert.deepEqual(lines(GOOD), []);
  assert.deepEqual(lines({ data: [{ id: 1, question: 'q' }], pagination: { page: 1, totalItems: 1 } }), []);
  for (const nothing of [{ data: [], pagination: { page: 1, totalItems: 0 } }, {}, [], null, 'text']) assert.deepEqual(lines(nothing, READS, null), [], JSON.stringify(nothing));
});

test('a renamed field that the code reads is named with its place and its new name', () => {
  assert.deepEqual(lines({ data: GOOD.data, paging: { page: 1, totalItems: 2 } }), [
    '`pagination` is missing. Your code reads `pagination.totalItems` in faq.component.ts:45. The answer has `paging`: it may have been renamed. The contract has it.']);
  assert.deepEqual(lines({ data: GOOD.data, pagination: { page: 1, total_items: 2 } }), [
    '`pagination.totalItems` is missing. Your code reads it in faq.component.ts:45. The answer has `total_items`: it may have been renamed. The contract has it.']);
  assert.deepEqual(lines({ data: [{ id: 1, title: 'q' }], pagination: GOOD.pagination }), ['`data[].question` is missing. Your code reads it in faq.component.ts:45. The contract has it.']);
});

test('it works without a contract, and says when the contract does not have the field either', () => {
  assert.deepEqual(lines({ data: GOOD.data }, READS, null), ['`pagination` is missing. Your code reads `pagination.totalItems` in faq.component.ts:45.']);
  assert.deepEqual(lines(GOOD, [read('data[].uuid')]), ['`data[].uuid` is missing. Your code reads it in faq.component.ts:45. The contract does not have it either.']);
  assert.deepEqual(lines({ data: [{ uuid: 'x' }, { id: 2 }] }, [read('data[].uuid'), read('data.uuid')], null), []);       // one item has it
});

test('code that serves several requests counts only when something else supports it', () => {
  const shared = (path) => [read(path, { shared: true })];
  assert.deepEqual(lines(GOOD, shared('clientLevel')), []);
  assert.deepEqual(lines(GOOD, shared('clientLevel'), null), []);
  assert.equal(lines({ data: GOOD.data }, shared('pagination')).length, 1);                                                     // the contract has it
  assert.equal(lines({ data: [], paging: {} }, shared('pagination'), null).length, 1);                                     // and here is its new name
});

test('wrong types and nulls, in fields the code reads first', () => {
  assert.deepEqual(lines({ data: [{ id: 'a', question: null, price: '2.50' }], pagination: { totalItems: 2 } }), [
    '`data[].question` is null, but the contract says text. Your code reads it in faq.component.ts:45.',
    '(rest) `data[].id` is text, but the contract says a number.', '(rest) `data[].price` is text, but the contract says a number.', '(rest) `pagination.page` is missing. The contract has it.']);
  assert.deepEqual(lines([{ id: 1 }], []), ['(rest) The answer is a list, but the contract says an object.']);
});

test('what a schema says in ways this does not know gives no finding', () => {
  const answer = { a: 1 };
  for (const schema of [{ not: {} }, { $ref: '#/schemas/Gone' }, {}, { oneOf: [{ type: 'object', properties: { a: { type: 'number' } } }, { type: 'string' }] }, { anyOf: [{ $ref: '#/schemas/Gone' }] },
    { type: ['object', 'null'], properties: { a: { type: ['integer', 'null'] } } }, { allOf: [{ $ref: '#/schemas/Gone' }, { type: 'string' }] }]) assert.deepEqual(lines(answer, [], schema), [], JSON.stringify(schema));
  assert.deepEqual(lines(answer, [], { oneOf: [{ type: 'string' }, { type: 'array' }] }), ['(rest) The answer fits none of the shapes in the contract.']);
  assert.deepEqual(lines({ page: 'x' }, [], { allOf: [{ $ref: '#/schemas/Page' }, { type: 'object', properties: { b: {} } }] }), ['(rest) `page` is text, but the contract says a number.']);
  const loop = { Tree: { type: 'object', properties: { child: { $ref: '#/schemas/Tree' } } } };
  assert.deepEqual(check(shape({ child: { child: { child: null } } }), [], { $ref: '#/schemas/Tree' }, loop).map((item) => item.path), ['child.child.child']);
});

test('no value and no key that can be data is ever named', () => {
  const answer = { 'anna@x.de': 1, '8812': { secret: 'Anna Smith' }, total: 'Anna Smith' };
  const text = JSON.stringify(shapeOf([answer], 0, { count: 500 }));
  assert.ok(!/Smith/.test(text));
  assert.ok(!/anna@|8812/.test(lines(answer, [read('annax'), read('totals')], { type: 'object', required: ['annaxde'], properties: { annaxde: {}, total: { type: 'number' } } }).join()));
});

test('a shape is bounded, and nothing is called missing where not all was looked at', () => {
  const wide = Object.fromEntries(Array.from({ length: 900 }, (_, index) => [`f${index}`, 1]));
  const cut = shapeOf([wide], 0, { count: 500 });
  assert.equal(Object.keys(cut.k).length, 500);
  assert.deepEqual(lines(wide, [read('gone')], null), []);
  let deep = {}; for (let index = 0; index < 40; index += 1) deep = { a: deep };
  assert.ok(JSON.stringify(shapeOf([deep], 0, { count: 500 })).length < 400);
  const polluted = cleanShape(JSON.parse('{"t":["object","evil"],"k":{"__proto__":{"t":["string"]},"a":{"t":"x"}}}'));
  assert.deepEqual([polluted.t, {}.t, polluted.cut], [['object'], undefined, true]);
});

test('names that can be one field after a rename', () => {
  for (const [one, other] of [['totalItems', 'total_items'], ['pagination', 'paging'], ['sku', 'productSku'], ['firstName', 'firstname'], ['adress', 'address']]) assert.ok(alike(one, other), one);
  for (const [one, other] of [['data', 'pagination'], ['id', 'uuid'], ['name', 'type'], ['email', 'phone'], ['createdAt', 'updatedAt']]) assert.ok(!alike(one, other), `${one} ${other}`);
});

test('reads come from the UI map, with where they are and whether other requests share them', () => {
  const at = (call, path, file, line) => ({ call, path, file, line, source: 'code' });
  const map = { http_calls: [{ method: 'GET', url: '{api}/faqs/{id}' }, { method: 'GET', url: '/admins' }], components: [
    { id: 'a', name: 'A', file: 'a.ts', field_reads: [at(0, 'data', 'a.ts', 1), at(0, 'level', 's.ts', 9), at(1, 'level', 's.ts', 9)] }, { id: 'b', name: 'B', file: 'b.ts', field_reads: [at(0, 'data', 'b.ts', 2)] }] };
  const reads = readsOf(map, [map.http_calls[0]]);
  assert.deepEqual(reads.map((item) => [item.path, item.places.length, [...item.components], item.shared]), [['data', 2, ['a', 'b'], false], ['level', 1, ['a'], true]]);
  assert.equal(addressOf(map.http_calls[0], 'http://h/api/v1/faqs/77?x=1'), '/api/v1/faqs/{id}');
  const items = check(shape({ rows: [] }), reads, undefined).filter((item) => item.read);
  const problem = describeAnswer(map, { status: 200, at: 5 }, { calls: [map.http_calls[0]], items, more: 0, contract: null });
  assert.deepEqual([problem.key, problem.component, problem.candidates.map((item) => item.id), problem.place], ['contract|GET|{api}/faqs/{id}', null, ['a', 'b'], { file: 'a.ts', fn: '' }]);
  const sent = wire(problem);
  assert.deepEqual([sent.kind, sent.findings, sent.request], ['contract', ['`data` is missing. Your code reads it in a.ts:1 and 1 more place.'], undefined]);
});

test('empty lists are told by their place, and the schema is the one of the status', () => {
  assert.deepEqual(empties(shape({ data: [], other: { rows: [] }, full: [1], '77': [] })), ['data', 'other.rows']);
  assert.deepEqual(empties(shape([])), ['the answer']);
  const operation = { responses: { 200: { content: { 'application/json': { type: 'array' } } }, 204: { content: {} }, default: { content: { 'text/html': {} } } } };
  assert.deepEqual([200, 204, 201].map((status) => schemaFor(operation, status)), [{ type: 'array' }, undefined, undefined]);
  assert.equal(schemaFor(null, 200), undefined);
});
