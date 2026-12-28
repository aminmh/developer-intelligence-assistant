import assert from 'node:assert/strict';
import test from 'node:test';
import MarkdownIt from 'markdown-it';
import { describeToolCall, describeToolError, linkCitations, mergeToolCalls, settleToolCalls } from '../src/utils/agentTools';

const md = new MarkdownIt({ html: false, linkify: true, breaks: true });

test('citation code spans become links with the path and first line', () => {
  const html = linkCitations(md.render('See `routes/auth.php:19` and `app/Models/User.php:6-12`.'));

  assert.match(html, /data-cite-path="routes\/auth\.php" data-cite-line="19"/);
  assert.match(html, /data-cite-path="app\/Models\/User\.php" data-cite-line="6"[^>]*><code>app\/Models\/User\.php:6-12<\/code>/);
});

test('a citation of a linked repository names it, and the chat\'s own project may be named too', () => {
  const html = linkCitations(md.render('`skiplanner-web:src/cart.ts:12-14` calls `routes/api.php:3`.'));
  assert.match(html, /data-cite-project="skiplanner-web" data-cite-path="src\/cart\.ts" data-cite-line="12"[^>]*><code>skiplanner-web:src\/cart\.ts:12-14<\/code>/);
  assert.match(html, /class="code-citation" data-cite-path="routes\/api\.php"/);
  assert.equal(describeToolCall({ name: 'code_read', arguments: { path: 'a.ts', project: 'web' } }), 'Read a.ts in web');
  assert.equal(describeToolCall({ name: 'api_handler', arguments: { method: 'GET', path: '/orders' } }), 'Followed GET /orders');
});

test('ordinary code spans and urls stay untouched', () => {
  for (const source of ['`npm run dev`', '`localhost:8080`', 'http://example.com:80/x', '`a.b`', '`$x->y:3`']) {
    const html = md.render(source);
    assert.equal(linkCitations(html), html, source);
  }
});

test('markup injected through a code span cannot reach an attribute', () => {
  const html = linkCitations(md.render('`"><img src=x onerror=alert(1)>.php:1`'));

  assert.doesNotMatch(html, /data-cite-path/);
  assert.doesNotMatch(html, /<img/);
});

test('streamed tool calls merge with the final summaries', () => {
  const streamed = [{ id: 'c1', name: 'code_read', arguments: { path: 'a.php' }, status: 'running' as const }];

  const merged = mergeToolCalls(streamed, [
    { id: 'c1', name: 'code_read', status: 'success', duration_ms: 12, truncated: true, error: null },
    { id: 'c2', name: 'code_text_search', status: 'error', error: 'invalid_arguments' },
  ]);

  assert.deepEqual(merged.map((c) => [c.id, c.status, c.truncated]), [['c1', 'success', true], ['c2', 'error', false]]);
  assert.deepEqual(merged[0].arguments, { path: 'a.php' });
  assert.equal(merged[0].durationMs, 12);
  assert.equal(merged[1].error, 'invalid_arguments');
  assert.deepEqual(mergeToolCalls(undefined, 'not a list'), []);
});

test('tool calls read as short sentences', () => {
  assert.equal(describeToolCall({ name: 'code_read', arguments: { path: 'routes/auth.php', start_line: 1, end_line: 100 } }),
    'Read routes/auth.php:1-100');
  assert.equal(describeToolCall({ name: 'code_text_search', arguments: { pattern: 'login', path_glob: 'routes/*' } }),
    'Searched “login” in routes/*');
  assert.equal(describeToolCall({ name: 'code_symbol_lookup', arguments: { symbol: 'User', relation: 'callers' } }),
    'Looked up callers of User');
  assert.equal(describeToolCall({ name: 'project_structure', arguments: { depth: 2 } }), 'Listed structure (depth 2)');
  assert.equal(describeToolCall({ name: 'custom_rest_tool' }), 'custom_rest_tool');
});

test('a URL template yields a starting schema with one required string per placeholder', async () => {
  const { schemaFromUrlTemplate } = await import('../src/utils/agentTools');

  assert.deepEqual(schemaFromUrlTemplate('https://api.example.com/{{ org }}/items/{{id}}?q={{id}}'), {
    type: 'object',
    properties: { org: { type: 'string', description: 'Value for {{org}}.' }, id: { type: 'string', description: 'Value for {{id}}.' } },
    required: ['org', 'id'],
    additionalProperties: false,
  });
  assert.deepEqual(schemaFromUrlTemplate('https://example.com').required, []);
});

test('schema text must be empty or a JSON object schema', async () => {
  const { parseSchemaText } = await import('../src/utils/agentTools');

  assert.deepEqual(parseSchemaText('  '), { schema: null, error: null });
  assert.deepEqual(parseSchemaText('{"type":"object"}'), { schema: { type: 'object' }, error: null });
  assert.match(parseSchemaText('{oops').error!, /not valid JSON/);
  assert.match(parseSchemaText('[]').error!, /JSON object/);
  assert.match(parseSchemaText('{"type":"string"}').error!, /"type": "object"/);
});

test('agent trace headlines name the outcome, call count and failures', async () => {
  const { describeAgentRun, describeTraceRevision, traceArguments } = await import('../src/utils/agentTools');
  const call = (status: 'success' | 'error') => ({ id: null, name: 'code_read', arguments: {}, status, error: null,
    duration_ms: 3, truncated: false, source: 'builtin', effect: 'read_only', version: 'builtin' });
  const agent = {
    status: 'truncated' as const, model: 'm',
    revision: { project_id: 'pizza', revision_id: 'rev_1', commit_sha: '1670d9ecc83f95d2', workflow: 'search',
      source: 'revision' as const, archive_sha256: '96721091694a1c8b', project_root: '.' },
    tool_calls: [call('success'), call('error')],
  };

  assert.equal(describeAgentRun(agent), 'Stopped at the tool-call limit · 2 calls · 1 failed');
  assert.equal(describeTraceRevision(agent), 'commit 1670d9e · archive 96721091');
  assert.equal(describeTraceRevision({ ...agent, revision: { ...agent.revision, source: 'workspace', workspace: 'upload_42' } }),
    'uploaded workspace upload_42');
  assert.equal(describeTraceRevision({ ...agent, revision: { project_id: null, revision_id: null, commit_sha: null,
    workflow: 'chat', source: null, source_error: 'no_source' } }), 'no project source');
  assert.deepEqual(traceArguments('{"q": "cut…'), {});
});

test('a finished answer settles calls that never reported back', () => {
  const calls = [
    { id: 'a', name: 'code_read', status: 'success' as const },
    { id: 'b', name: 'code_outline', status: 'running' as const },
  ];
  const settled = settleToolCalls(calls)!;
  assert.equal(settled[0].status, 'success');
  assert.equal(settled[1].status, 'error');
  assert.equal(describeToolError(settled[1].error), 'not run');
  assert.equal(settleToolCalls(undefined), undefined);
  assert.equal(settleToolCalls([calls[0]])![0], calls[0]);
});

test('an unavailable tool is not described as uninstalled', () => {
  assert.equal(describeToolError('unavailable'), 'tool unavailable');
});

test('a repeated failing call is labelled', () => {
  assert.equal(describeToolError('repeated_failure'), 'same call failed before');
});
