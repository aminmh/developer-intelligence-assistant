import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { anchorRequest, pathNeedles } from '../src/anchor';
import { describe, EventList, statusLines, underReview, type ChangeEvent } from '../src/model';
import { SseParser } from '../src/sse';

test('SSE messages are parsed across chunk boundaries and comments are skipped', () => {
  const parser = new SseParser();
  assert.deepEqual(parser.push('event: connected\ndata: {}\n\n: keep-alive\n\nid: 7\nevent: contract.chan'), [
    { id: undefined, event: 'connected', data: '{}' }]);
  assert.deepEqual(parser.push('ged\r\ndata: {"a":1}\r\n\r\n'), [{ id: '7', event: 'contract.changed', data: '{"a":1}' }]);
  assert.deepEqual(parser.push('data: one\ndata: two\n\n'), [{ id: undefined, event: 'message', data: 'one\ntwo' }]);
});

test('request paths become literal needles, longest first', () => {
  assert.deepEqual(pathNeedles('GET /api/pets/${id}/photos'), ['/api/pets/', '/photos']);
  assert.deepEqual(pathNeedles('POST https://shop.example/api/orders'), ['/api/orders']);
  assert.deepEqual(pathNeedles('GET ${base}'), []);
});

test('a call is re-found after local edits move it', () => {
  const original = ['import x', '', 'export const getPet = (id) => http.get(`/api/pets/${id}`);'].join('\n');
  assert.deepEqual(anchorRequest(original, 3, 'GET /api/pets/${id}'), { line: 2, startColumn: 40, endColumn: 50, exact: true });
  const edited = ['import x', 'import y', '// comment', '', 'export const getPet = (id) => http.get(`/api/pets/${id}`);'].join('\n');
  const moved = anchorRequest(edited, 3, 'GET /api/pets/${id}');
  assert.equal(moved?.line, 4);
  assert.equal(moved?.exact, false);
  assert.equal(anchorRequest('nothing here', 1, 'GET /api/pets/${id}'), null);
  assert.equal(anchorRequest(original, 999, 'GET /api/pets/${id}')?.line, 2, 'an out-of-range line is clamped');
});

function event(seq: number, overrides: Partial<ChangeEvent> = {}): ChangeEvent {
  return { seq, event_id: `ce_${seq}`, source_id: 'cs_1', provider_project_id: 'api', consumer_project_id: 'web', kind: 'contract',
    from_version_id: 'cv_a', to_version_id: 'cv_b', from_revision_id: null, to_revision_id: null, max_severity: 'breaking',
    summary: { breaking: 2, risky: 1, safe: 0 }, created_at: '2026-11-21T10:00:00Z',
    headline: [{ severity: 'breaking', code: 'response_property_removed', operation: 'GET /pets', pointer: 'responses.200[].tag',
      message: 'Response property responses.200[].tag was removed.' }], ...overrides };
}

test('the event list keeps one copy per event and tracks what is open', () => {
  const list = new EventList();
  assert.equal(list.add(event(1)), 'new');
  assert.equal(list.add(event(1)), 'same', 'a repeated push is not new');
  list.add(event(3, { max_severity: 'safe', summary: { breaking: 0, risky: 0, safe: 1 } }));
  list.add(event(2, { max_severity: 'risky', consumer_project_id: 'admin' }));
  assert.deepEqual(list.all().map((row) => row.seq), [3, 2, 1]);
  assert.deepEqual(list.open('risky').map((row) => row.seq), [2, 1]);
  assert.deepEqual(list.open('breaking').map((row) => row.seq), [1]);
  list.acknowledge('ce_1');
  assert.deepEqual(list.open('risky').map((row) => row.seq), [2]);
  list.add(event(1)); // a backfill without acknowledgement data keeps the local acknowledgement
  assert.equal(list.get('ce_1')?.acknowledged, true);
});

test('a change under AI review is shown but not counted, then replaced or withdrawn', () => {
  const list = new EventList();
  const pending = { ...event(1, { kind: 'code', max_severity: 'risky', review: 'pending' }) };
  assert.equal(list.add(pending), 'new');
  assert.match(title(pending), /AI review running/);
  assert.deepEqual([list.open('risky').length, list.confirmed('risky').length], [1, 0]);
  assert.equal(underReview({ review: 'pending', max_severity: 'breaking' }), false, 'a breaking change does not wait for the review');
  list.acknowledge('ce_1');

  const done = { ...pending, seq: 7, review: 'done' as const, acknowledged: false };
  assert.equal(list.add(done), 'updated');
  assert.deepEqual(list.confirmed('risky').map((row) => row.seq), [7], 'an effect brings back a change that was marked as seen');
  assert.equal(list.add(pending), 'same', 'an older copy that arrives late changes nothing');
  assert.equal(list.get('ce_1')?.review, 'done');

  list.add({ ...pending, event_id: 'ce_2', seq: 8 });
  assert.equal(list.add({ ...pending, event_id: 'ce_2', seq: 9, review: 'cleared', max_severity: null }), 'removed');
  assert.equal(list.add({ ...pending, event_id: 'ce_2', seq: 8 }), 'same');
  assert.equal(list.get('ce_2'), undefined);
  assert.equal(list.add({ ...pending, event_id: 'ce_3', seq: 10, review: 'cleared' }), 'same', 'never shown, nothing to remove');
});

test('the status bar names running reviews without counting them', () => {
  const { text, tooltip } = statusLines({ open: [], reviewing: 2, projects: ['web'], live: true, mode: 'stream', unreachable: [], forbidden: [] });
  assert.equal(text, '$(check) API OK');
  assert.match(tooltip, /AI review running for 2 more changes/);
});

test('notifications read as one line', () => {
  assert.equal(describe(event(1), 'Pets API'), 'Pets API changed: Response property responses.200[].tag was removed. (+2 more)');
  assert.equal(describe(event(1, { kind: 'code', summary: { breaking: 1, risky: 0, safe: 0 } })),
    'Back-end code changed: Response property responses.200[].tag was removed.');
});

// ── round 2: origin, usage events, drafts ───────────────────────────────────

import { operationLine } from '../src/anchor';
import { callSitesNote, canProposeContractPatch, clientIsBehind, draftSummary, originLine, projectOf, shownSeverity, title, type DraftPreview } from '../src/model';

const base: ChangeEvent = {
  seq: 1, event_id: 'ce_1', source_id: 'cs_1', provider_project_id: 'backend', consumer_project_id: 'web', kind: 'contract',
  from_version_id: null, to_version_id: 'cv_1', from_revision_id: null, to_revision_id: null, max_severity: 'breaking',
  summary: { breaking: 1, risky: 0, safe: 0 }, created_at: '2026-11-29T11:00:00Z',
  headline: [{ severity: 'breaking', code: 'response_property_removed', operation: 'GET /pets', pointer: '', message: 'tag was removed.' }],
};

test('origin says who, where and when, and toasts name the author', () => {
  const event: ChangeEvent = { ...base, origin: { author: 'Amin', branch: 'release.5.6.0', commit_sha: 'a81f12c9e0', committed_at: '2026-11-29T11:15:00Z' } };
  const line = originLine(event, 'en-GB');
  assert.match(line, /^by Amin · release\.5\.6\.0 · a81f12c · /);
  assert.equal(originLine({ ...base, origin: { author: 'Amin', pushed_by: 'Sara' } }), 'by Amin (pushed by Sara)');
  assert.equal(originLine(base), '');
  assert.equal(describe(event, 'Pets API'), 'Pets API changed (by Amin on release.5.6.0): tag was removed.');
});

test('usage events belong to the provider that receives them; drafts never show as breaking', () => {
  const usage: ChangeEvent = { ...base, kind: 'usage', recipient_project_id: 'backend', max_severity: 'risky' };
  assert.equal(projectOf(usage), 'backend');
  assert.equal(projectOf(base), 'web');
  assert.equal(title(usage, 'Pets API'), 'web changed how it uses Pets API');
  const draft: ChangeEvent = { ...base, kind: 'draft', origin: { author: 'Amin', draft: true } };
  assert.equal(title(draft, 'Pets API'), 'Draft: Pets API (not committed)');
  assert.equal(shownSeverity(draft), 'risky');
  assert.equal(shownSeverity(base), 'breaking');
  const list = new EventList();
  list.add(usage);
  list.add({ ...base, seq: 5, event_id: 'ce_5' });
  list.add({ ...draft, seq: 6, event_id: 'ce_6' });
  assert.deepEqual(list.open('breaking').map((event) => event.event_id), ['ce_5']);
});

test('an operation is found in YAML and JSON contract text', () => {
  const yaml = ['openapi: 3.0.3', 'paths:', '  /pets:', '    get:', '      summary: list', '    post:', '      summary: add',
    '  /pets/{id}:', '    delete:', '      summary: remove'].join('\n');
  assert.equal(operationLine(yaml, 'POST /pets'), 5);
  assert.equal(operationLine(yaml, 'DELETE /pets/{id}'), 8);
  assert.equal(operationLine(yaml, 'GET /pets/{id}'), 7);          // method missing: the path line
  assert.equal(operationLine(yaml, 'GET /owners'), null);
  const json = JSON.stringify({ paths: { '/pets': { get: {}, post: {} } } }, null, 2);
  assert.equal(json.split('\n')[operationLine(json, 'POST /pets')!].trim().startsWith('"post"'), true);
});

test('the draft summary counts the consumer calls it affects', () => {
  const preview: DraftPreview = { source_id: 'cs_1', base_version_id: 'cv_1', draft_hash: 'h', unchanged: false,
    max_severity: 'breaking', summary: { breaking: 2, risky: 1, safe: 0 }, items: [],
    consumers: [{ project_id: 'web', call_count: 3, calls: [] }, { project_id: 'admin', call_count: 0, calls: [] }] };
  assert.equal(draftSummary(preview, 'Pets API'), 'Your uncommitted change to Pets API affects 3 calls in web.');
  assert.match(draftSummary({ ...preview, consumers: [] }, 'Pets API'), /has 3 breaking or risky changes \(no project follows/);
});


test('changes on another branch are marked not merged and never shown as breaking', () => {
  const branch: ChangeEvent = { ...base, lane: 'feature/vets' };
  assert.equal(title(branch, 'Pets API'), 'Pets API changed on branch feature/vets (not merged)');
  assert.equal(shownSeverity(branch), 'risky');
  const list = new EventList();
  list.add(branch);
  assert.deepEqual(list.open('breaking'), []);
});


test('the back end sees its own code change as a contract to update', () => {
  const provider: ChangeEvent = { ...base, kind: 'code', recipient_role: 'provider', recipient_project_id: 'backend' };
  assert.equal(title(provider, 'Pets API'), 'Your code changed; Pets API was not updated');
  assert.equal(canProposeContractPatch(provider), true);
  assert.equal(title({ ...provider, recipient_role: 'consumer' }), 'Back-end code changed');
  assert.equal(canProposeContractPatch({ ...provider, recipient_role: 'consumer' }), false);
  assert.equal(canProposeContractPatch({ ...base }), false);
});


test('call sites from another commit than the checkout are flagged', () => {
  const from = { revision_id: 'rev_1', commit_sha: 'd'.repeat(40), branch: 'develop', indexed_at: '2026-11-30 08:00:00' };
  assert.equal(callSitesNote(from, 'd'.repeat(40)), undefined);
  assert.equal(callSitesNote(from, undefined), undefined);
  assert.equal(callSitesNote(null, 'e'.repeat(40)), undefined);
  assert.equal(callSitesNote(from, 'e'.repeat(40)),
    'Call sites come from commit ddddddd on develop, indexed 2026-11-30 08:00; your checkout is at eeeeeee. '
    + 'Lines are re-found in your files, but calls added since then are not checked.');
});

test('a generated client is behind when its project follows another version', () => {
  const manifest = { source_id: 'cs_1', version_id: 'cv_1', target: 'angular', generated_at: '' };
  assert.equal(clientIsBehind(manifest, 'cv_2'), true);
  assert.equal(clientIsBehind(manifest, 'cv_1'), false);
  assert.equal(clientIsBehind(undefined, 'cv_2'), false);
  assert.equal(clientIsBehind(manifest, null), false);
});

import { staleMockWarnings, type EventDetail } from '../src/model';

test('stale MSW handlers get a warning on their line, newest event first', () => {
  const detail = (seq: number, kind: string, problem: string): EventDetail => ({
    event: { event_id: `ce_${seq}`, seq, kind, consumer_project_id: 'web', items: [] } as any,
    consumer_project_id: 'web', attachment_id: 'ca_1', contract: { source_id: 'cs_1', name: 'Orders API', project_id: 'api' },
    revision_id: 'rev_1', entries: [], notes: [],
    stale_mocks: [{ file: 'src/mocks/handlers.ts', test: 'orders > lists', line: 12, operation: 'GET /orders',
      fields: ['total'], problem }],
  });
  const warnings = staleMockWarnings([detail(1, 'contract', 'old'), detail(2, 'contract', 'total is string, the contract says number'),
    detail(3, 'draft', 'draft')]);
  assert.equal(warnings.length, 1);
  assert.deepEqual([warnings[0].file, warnings[0].line, warnings[0].eventId], ['src/mocks/handlers.ts', 12, 'ce_2']);
  assert.match(warnings[0].message, /GET \/orders no longer matches Orders API \(total\): total is string/);
});

test('a project cannot change the server that gets the token', () => {
  const manifest = JSON.parse(readFileSync(join(__dirname, '..', '..', 'package.json'), 'utf8'));
  // Only `application` is read from user settings alone: not from a project, a dev container or a remote machine.
  assert.equal(manifest.contributes.configuration.properties['developerAssistant.serverUrl'].scope, 'application');
  assert.notEqual(manifest.capabilities?.untrustedWorkspaces?.supported, true, 'stays off in projects the user does not trust');
});
