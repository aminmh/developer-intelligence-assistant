import assert from 'node:assert/strict';
import test from 'node:test';
import { buildChatExportHtml, chatExportFileName, exportableMessages } from '../src/utils/chatExport';

const stamp = '10:00';

test('my messages and the AI answers get different classes, in order', () => {
  const html = buildChatExportHtml([
    { role: 'user', content: 'How does login work?', timestamp: stamp },
    { role: 'assistant', content: 'It uses **sessions**.', timestamp: stamp, routeName: 'code_explain', llmUsed: 'gpt' },
  ], { title: 'shop' });
  const user = html.indexOf('class="msg user"');
  const ai = html.indexOf('class="msg assistant"');
  assert.ok(user > -1 && ai > user);
  assert.match(html, /<strong>sessions<\/strong>/);
  assert.match(html, /<b>You<\/b>/);
  assert.match(html, /code_explain · gpt · 10:00/);
  assert.match(html, /<title>Chat · shop<\/title>/);
  assert.match(html, /2 messages/);
});

test('user text is escaped and model HTML stays inert', () => {
  const html = buildChatExportHtml([
    { role: 'user', content: '<script>alert(1)</script>', timestamp: stamp },
    { role: 'assistant', content: '<img src=x onerror=alert(1)> [x](javascript:alert(1))', timestamp: stamp },
  ], { title: '<b>t</b>' });
  assert.ok(!html.includes('<script>alert'));
  assert.ok(!html.includes('<img'));
  assert.ok(!html.includes('href="javascript:'));
  assert.ok(!html.includes('<b>t</b>'));
});

test('progress notes and empty messages are not exported', () => {
  const kept = exportableMessages([
    { role: 'user', content: 'hi', timestamp: stamp },
    { role: 'orchestration', content: 'step', timestamp: stamp },
    { role: 'assistant', content: '  ', timestamp: stamp },
  ]);
  assert.deepEqual(kept.map((m) => m.role), ['user']);
});

test('file names are safe and dated', () => {
  const date = new Date(2026, 11, 9);
  assert.equal(chatExportFileName('My Project/v2!', date), 'chat-my-project-v2-2026-12-09.html');
  assert.equal(chatExportFileName(undefined, date), 'chat-2026-12-09.html');
});
