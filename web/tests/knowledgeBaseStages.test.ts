/** A revision is usable while its embeddings are made (.archcore/knowledge-base/staged-indexing.spec.md clause 19). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { ref } from 'vue';
import type { ScopeProject } from '../src/composables/useProjectScope';
import { describeStage, stagePercent, stagesMayChange, unfinishedStage, type IndexStage } from '../src/utils/indexStages';
import { mountView, renderView } from './viewHarness';

// The view polls while a stage runs; its timer must not keep the test process alive.
const startInterval = globalThis.setInterval;
globalThis.setInterval = ((run: () => void, ms: number) => startInterval(run, ms).unref()) as typeof setInterval;

const VIEW = 'components/KnowledgeBaseView.vue';
const stage = (state: IndexStage['state'], done = 120, error: string | null = null): IndexStage =>
  ({ stage: 'embeddings', state, done, total: 13383, error });
const props = { files: [], uploading: false, uploadProgress: {}, parsingFileId: null, indexingProgress: { total: 0, indexed: 0, status: '' },
  indexedFileIds: new Set(), embeddingProvider: 'ollama', projectId: 'shop', commitSha: '' };

function options(stages: IndexStage[], respond: (url: string) => unknown = () => ({ state: 'ready', stages })) {
  const project = ref<ScopeProject>({ project_id: 'shop', indexed: true, revisions: [
    { revision_id: 'rev_a', source_kind: 'git', commit_sha: 'a'.repeat(40), created_at: null, state: 'ready', indexed: true, stages }] });
  let loads = 0;
  const scope = { projectId: ref('shop'), projects: ref([]), loaded: ref(true), loadError: ref(''), currentProject: project, load: async () => { loads += 1; } };
  return { project, loads: () => loads, view: { props, respond: ({ url }: { url: string }) => respond(url),
    stubs: { '/composables/useProjectScope': { useProjectScope: () => scope } } } };
}

test('a stage is described by its count, and by why it stands still', () => {
  assert.equal(describeStage(stage('running')), 'Embeddings: 120 of 13,383');
  assert.equal(describeStage(stage('failed', 0, 'model stopped')), 'Embeddings: 0 of 13,383 · failed, will be tried again (model stopped)');
  assert.equal(describeStage(stage('partial', 120, 'cancelled')), 'Embeddings: 120 of 13,383 · stopped');
  assert.equal(describeStage(stage('complete', 13383)), '');
  const references = (state: IndexStage['state'], done = 0, total = 0, error: string | null = null): IndexStage =>
    ({ stage: 'references', state, done, total, error });
  assert.equal(describeStage(references('pending')), 'References');
  assert.equal(describeStage(references('running', 2019, 17256)), 'References: 2,019 of 17,256');
  assert.equal(describeStage(references('partial', 2019, 17256)), 'References: 2,019 of 17,256 · the rest follows with the next revisions');
  assert.equal(describeStage(references('skipped')), '');   // working trees never look for them
  assert.equal(stagePercent(stage('running', 13382)), 99);
  assert.equal(unfinishedStage([stage('failed')]), null);
  assert.equal(stagesMayChange([stage('failed')]), true);
  assert.equal(stagesMayChange([stage('partial')]) || stagesMayChange(undefined), false);
});

test('a revision without its embeddings shows as usable, with progress and a way to stop', async () => {
  const html = await renderView(VIEW, options([stage('running')]).view);
  assert.match(html, /Usable, improving/);
  assert.match(html, /Embeddings: 120 of 13,383/);
  assert.match(html, /<\/svg>Stop<\/button>/);

  const finished = await renderView(VIEW, options([stage('complete', 13383)]).view);
  assert.match(finished, /<\/svg>Indexed<\/span>/);
  assert.doesNotMatch(finished, /Embeddings|Usable, improving/);
});

test('references are shown before the embeddings that wait for them', async () => {
  const references: IndexStage = { stage: 'references', state: 'running', done: 2019, total: 17256, error: null };
  const html = await renderView(VIEW, options([references, stage('pending', 0)]).view);
  assert.match(html, /aria-valuenow="11"[^>]*aria-label="References: 2,019 of 17,256"/);
  assert.match(html, /References: 2,019 of 17,256 · Embeddings: 0 of 13,383/);
});

test('stopping keeps the revision usable, and the list is loaded again', async () => {
  const { view, loads } = options([stage('running')], (url) => url.endsWith('/cancel-index') ? { cancelled: true } : { state: 'ready', stages: [stage('running', 200)] });
  const { state, requests, settle } = mountView(VIEW, view);
  await settle();
  const revision = state.projectRevisions.value[0];
  assert.equal(state.stageNote(revision), 'Embeddings: 200 of 13,383');   // newer than the list
  await state.cancelIndex('shop', 'rev_a');
  assert.ok(requests.some(({ url }) => url.endsWith('/revisions/rev_a/cancel-index')));
  assert.equal(loads(), 1);
  assert.equal(state.stageNote(revision), 'Embeddings: 120 of 13,383');   // what the list says counts again
  state.stopProgressPolling();
});

test('the list is loaded again once the embeddings are made', async () => {
  const { view, loads } = options([stage('running')], () => ({ state: 'ready', stages: [stage('complete', 13383)] }));
  const { state, settle } = mountView(VIEW, view);
  await settle();
  assert.equal(loads(), 1);
  state.stopProgressPolling();
});
