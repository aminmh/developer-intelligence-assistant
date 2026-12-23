'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { events, shown, blocks } = require('./answer.js');

test('events are read whole, however the stream is cut', () => {
  const stream = 'data: {"type":"job","job_id":"x"}\n\n: ping\n\ndata: {"type":"delta","text":"a\\n\\nb"}\n\ndata: {broken\n\ndata: {"type":"done","answer":"a"}\r\n\r\n';
  for (const size of [1, 7, 1000]) {
    const seen = [];
    const feed = events((event) => seen.push(event.type));
    for (let at = 0; at < stream.length; at += size) feed(stream.slice(at, at + size));
    assert.deepEqual(seen, ['job', 'delta', 'done']);
  }
});

test('the panel is told only what it shows', () => {
  assert.deepEqual(shown({ type: 'delta', text: 'x' }), { type: 'text', text: 'x' });
  assert.deepEqual(shown({ type: 'tool_started', name: 'code_read', arguments: { path: 'x' } }), { type: 'step', name: 'code_read' });
  assert.deepEqual(shown({ type: 'done', answer: 'x', matches: [1] }), { type: 'done', answer: 'x', cut: false, refused: false });
  assert.equal(shown({ type: 'validation' }), null);
  assert.match(shown({ type: 'done', paused: true, answer: '' }).error, /approval/);
});

test('an answer becomes blocks of plain text', () => {
  const found = blocks('## Fix\nUse `@if` in\n**one** place.\n\n1. First\n   more\n2. [Docs](https://x.dev)\n\n```html\n<b>- no list</b>\n\n# no title\n```\n| a | b |\n| - | - |\nend');
  assert.deepEqual(found.map((block) => block.type), ['title', 'text', 'list', 'code', 'table', 'text']);
  assert.deepEqual(found[1].parts, [{ text: 'Use ' }, { text: '@if', code: true }, { text: ' in ' }, { text: 'one', bold: true }, { text: ' place.' }]);
  assert.deepEqual(found[2].items.map((item) => [item.mark, item.parts.map((part) => part.text).join('')]), [['1.', 'First more'], ['2.', 'Docs (https://x.dev)']]);
  assert.equal(found[3].text, '<b>- no list</b>\n\n# no title');
  assert.deepEqual(blocks('```ts\nhalf').map((block) => [block.type, block.text]), [['code', 'half']]);   // still being written
  assert.deepEqual(blocks(''), []);
});
