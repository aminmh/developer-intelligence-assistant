import assert from 'node:assert/strict';
import test from 'node:test';
import { pointAtOptions, revisionEnvLine, unindexedReporter, agoText, setupRevisionId, defaultReusedRevision, receivingOption, traceNote, phpRuntimeSetupCommand, reusableRevisions, runsNow, runtimeOptionLabel, runtimeProjectOptions, runtimeSetupReadiness } from '../src/utils/runtimeProjects';
import type { RuntimeProjectRecord } from '../src/types';

const uploaded: RuntimeProjectRecord = {
  project_id: 'pizza', revision_id: 'rev_upload', commit_sha: null, state: 'ready',
  containers: [], running_containers: 0, running_project_containers: 2,
  running_commit_shas: ['abc'], deployment_mismatch: true,
};

test('ZIP revisions remain selectable alongside containers running unindexed code', () => {
  const options = runtimeProjectOptions([uploaded]);
  assert.equal(options.length, 2);
  assert.equal(options[0].key, 'pizza:rev_upload');
  assert.equal(options[0].revision_id, 'rev_upload');
  assert.equal(options[0].commit_sha, null);
  assert.equal(options[1].key, 'pizza:docker-only');
  assert.equal(options[1].revision_id, null);
  assert.equal(options[1].commit_sha, 'abc');
});

test('a matching Git deployment uses its revision without a duplicate Docker option', () => {
  const options = runtimeProjectOptions([{ ...uploaded, revision_id: 'rev_git', commit_sha: 'abc' }]);
  assert.deepEqual(options.map((option) => option.key), ['pizza:rev_git']);
});

test('uploaded revisions remain available without containers or Git commits', () => {
  assert.equal(runtimeProjectOptions([{ ...uploaded, running_commit_shas: [] }])[0].revision_id, 'rev_upload');
  const options = runtimeProjectOptions([{ ...uploaded, revision_id: null }]);
  assert.equal(options.length, 1);
  assert.equal(options[0].key, 'pizza:docker-only');
});

test('runtime setup distinguishes unindexed source, another commit and a ready matching commit', () => {
  assert.equal(runtimeSetupReadiness('pizza', 'abc', []).status, 'missing');
  assert.equal(runtimeSetupReadiness('pizza', 'abc', [{ ...uploaded, state: 'indexing' }]).status, 'missing');
  assert.equal(runtimeSetupReadiness('pizza', 'abc', [uploaded]).status, 'mismatch', 'ZIP identity cannot verify the running Git commit');
  assert.equal(runtimeSetupReadiness('pizza', 'abc', [{ ...uploaded, commit_sha: 'def' }]).status, 'mismatch');
  assert.deepEqual(runtimeSetupReadiness('pizza', 'abc', [{ ...uploaded, commit_sha: 'abc' }]), { status: 'ready', revisionId: 'rev_upload' });
  assert.equal(runtimeSetupReadiness('other', 'abc', [{ ...uploaded, commit_sha: 'abc' }]).status, 'missing', 'project identity must also match');
  assert.equal(runtimeSetupReadiness('pizza', 'abc', [], false).status, 'unknown', 'failed inventory is not evidence of absence');
});

test('PHP setup guidance quotes the real project path for copying into a terminal', () => {
  assert.equal(phpRuntimeSetupCommand('/Projects/Pizza App', 'pizza'), "just php-otel-setup '/Projects/Pizza App' --project-id 'pizza'");
  assert.equal(phpRuntimeSetupCommand("/Projects/Amin's pizza", 'pizza'), "just php-otel-setup '/Projects/Amin'\\''s pizza' --project-id 'pizza'");
});

test('setup reuses an existing ready revision instead of adding a Docker-only one', () => {
  const sha = (char: string) => char.repeat(40);
  const records = [
    { ...uploaded, revision_id: 'rev_old', commit_sha: sha('a'), updated_at: '2026-11-01 10:00:00' },
    { ...uploaded, revision_id: 'rev_new', commit_sha: sha('b'), updated_at: '2026-11-20 10:00:00' },
    { ...uploaded, revision_id: 'rev_new', commit_sha: sha('b'), updated_at: '2026-11-20 10:00:00' },
    { ...uploaded, revision_id: 'rev_zip', commit_sha: null },
    { ...uploaded, revision_id: 'rev_building', commit_sha: sha('c'), state: 'indexing' },
    { ...uploaded, project_id: 'other', revision_id: 'rev_other', commit_sha: sha('d') },
  ];
  const revisions = reusableRevisions('pizza', records);
  assert.deepEqual(revisions.map((row) => row.revisionId), ['rev_new', 'rev_old'], 'ready Git revisions of the project, newest first, once each');
  assert.equal(defaultReusedRevision(revisions, sha('a')), 'rev_old', 'the revision matching the detected commit wins');
  assert.equal(defaultReusedRevision(revisions, sha('f')), 'rev_new', 'otherwise the newest is reused');
  assert.equal(defaultReusedRevision([], sha('f')), '', 'a project with no revision keeps the detected commit');
  // Containers labeled with the reused revision's commit add no Docker-only option.
  const options = runtimeProjectOptions([{ ...records[1], running_commit_shas: [sha('b')] }]);
  assert.deepEqual(options.map((option) => option.key), ['pizza:rev_new']);
});

const skiplanner = (revision: string, commit: string): RuntimeProjectRecord => ({
  project_id: 'skiplanner', revision_id: `rev_${revision}`, commit_sha: commit, state: 'ready',
  containers: [], running_containers: 2, running_project_containers: 2,
  running_commit_shas: ['0'.repeat(40), 'b'.repeat(40)], deployment_mismatch: false,
});

test('only the revision whose commit the running containers report is marked running now', () => {
  const labels = runtimeProjectOptions([
    skiplanner('3d98b9e3aaaa', 'b'.repeat(40)), skiplanner('72b67763bbbb', 'a'.repeat(40)), skiplanner('b1178db6cccc', 'c'.repeat(40)),
  ]).map(runtimeOptionLabel);
  assert.deepEqual(labels, [
    'skiplanner · Revision 3d98b9e3 · bbbbbbb · ● running now',
    'skiplanner · Revision 72b67763 · aaaaaaa',
    'skiplanner · Revision b1178db6 · ccccccc',
  ]);
});

test('the all-zero commit that databases report never marks a revision, and stopped projects mark nothing', () => {
  assert.equal(runsNow({ commit_sha: '0'.repeat(40), running_commit_shas: ['0'.repeat(40)] }), false);
  assert.equal(runsNow({ commit_sha: null, running_commit_shas: ['abc'] }), false);
  assert.equal(runsNow({ commit_sha: 'abc', running_commit_shas: [] }), false);
  assert.equal(runtimeOptionLabel(runtimeProjectOptions([{ ...skiplanner('72b67763bbbb', 'a'.repeat(40)), running_commit_shas: [], running_project_containers: 0 }])[0]), 'skiplanner · Revision 72b67763 · aaaaaaa');
});

test('containers running code that has no indexed revision are marked on the Docker-only option', () => {
  const labels = runtimeProjectOptions([{ ...uploaded, revision_id: null }]).map(runtimeOptionLabel);
  assert.deepEqual(labels, ['pizza · Docker only · no indexed revision · ● running now']);
});

test('a running commit that an indexed revision covers, or the databases\' placeholder, adds no Docker-only option', () => {
  const options = runtimeProjectOptions([skiplanner('3d98b9e3aaaa', 'b'.repeat(40)), skiplanner('72b67763bbbb', 'a'.repeat(40))]);
  assert.deepEqual(options.map((option) => option.key), ['skiplanner:rev_3d98b9e3aaaa', 'skiplanner:rev_72b67763bbbb']);
});

test('the revision that receives traces is marked, named by branch, and found from another one', () => {
  const now = Date.parse('2026-12-17T10:10:00Z');
  const sk = (id: string, char: string, extra: Partial<RuntimeProjectRecord> = {}) => ({ ...skiplanner(id, char.repeat(40)), ...extra });
  const options = runtimeProjectOptions([
    sk('3d98b9e3aaaa', 'b'),
    sk('72b67763bbbb', 'a', { commit: { branch: 'feature/x' }, telemetry: { last_span_at: '2026-12-17T10:07:00Z', server_spans: 40 } }),
    sk('b1178db6cccc', 'c', { telemetry: { last_span_at: '2026-12-16T10:07:00Z', server_spans: 3 } }),
  ]);
  assert.equal(runtimeOptionLabel(options[1], now), 'skiplanner · Revision 72b67763 · feature/x aaaaaaa · ◉ traces 3 min ago');
  assert.equal(receivingOption(options, 'skiplanner')?.revision_id, options[1].revision_id, 'the newest span wins');
  assert.equal(receivingOption(options, 'other'), null);
  assert.deepEqual(traceNote(options[1], options), { kind: 'receiving' });
  const elsewhere = traceNote(options[0], options);
  assert.equal(elsewhere.kind, 'elsewhere');
  assert.equal(elsewhere.target?.revision_id, options[1].revision_id);
  assert.deepEqual(traceNote(options[0], options.slice(0, 1)), { kind: 'none' });
  assert.deepEqual(traceNote(null, options), { kind: 'none' });
});

test('relative times read as short phrases and bad times as nothing', () => {
  const now = Date.parse('2026-12-17T10:00:00Z');
  assert.deepEqual(['2026-12-17T09:59:40Z', '2026-12-17T09:57:00Z', '2026-12-17T07:00:00Z', '2026-12-10T10:00:00Z', 'nope', undefined].map((value) => agoText(value, now)),
    ['just now', '3 min ago', '3 h ago', '7 days ago', '', '']);
});

test('the revision a setup used is read from the setup record, or found from its commit', () => {
  const rows = [skiplanner('72b67763bbbb', 'a'.repeat(40)), skiplanner('3d98b9e3aaaa', 'b'.repeat(40))];
  assert.equal(setupRevisionId({ project_id: 'skiplanner', revision_id: 'rev_recorded', commit: 'a'.repeat(40) }, rows), 'rev_recorded');
  assert.equal(setupRevisionId({ project_id: 'skiplanner', commit: 'b'.repeat(40) }, rows), 'rev_3d98b9e3aaaa');
  assert.equal(setupRevisionId({ project_id: 'other', commit: 'b'.repeat(40) }, rows), null);
  assert.equal(setupRevisionId({ project_id: 'skiplanner', commit: 'f'.repeat(40) }, rows), null);
  assert.equal(setupRevisionId({ project_id: 'skiplanner' }, rows), null);
});

test('an app that reports under a revision that is not indexed is found, with the indexed revisions to point it at', () => {
  const sk = (id: string, char: string, extra: Partial<RuntimeProjectRecord> = {}) => ({ ...skiplanner(id, char.repeat(40)), ...extra });
  const options = runtimeProjectOptions([
    sk('72b67763bbbb', 'a', { updated_at: '2026-12-13 14:00:00' }),
    sk('3d98b9e3aaaa', 'b', { updated_at: '2026-12-18 06:46:35', commit: { branch: 'release.5.6' } }),
    sk('b1178db6cccc', 'c', { state: 'indexing', updated_at: '2026-12-18 07:00:00' }),
  ]);
  const gone = { project_id: 'skiplanner', revision_id: 'rev_ae2ddb01', last_span_at: '2026-12-18T07:30:21Z', server_spans: 38 };
  assert.deepEqual(pointAtOptions(options, 'skiplanner').map((item) => item.revision_id), ['rev_3d98b9e3aaaa', 'rev_72b67763bbbb'], 'only ready revisions, newest first');
  assert.equal(unindexedReporter([gone], options, 'skiplanner')?.revision_id, 'rev_ae2ddb01');
  assert.equal(unindexedReporter([gone], options, 'other'), null);
  const newer = runtimeProjectOptions([sk('72b67763bbbb', 'a', { telemetry: { last_span_at: '2026-12-18T08:00:00Z', server_spans: 1 } })]);
  assert.equal(unindexedReporter([gone], newer, 'skiplanner'), null, 'an indexed revision that sent something newer wins');
  assert.equal(revisionEnvLine('rev_3d98b9e3aaaa'), 'INDEXER_REVISION_ID=rev_3d98b9e3aaaa');
});
