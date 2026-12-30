/** A revision is usable while its embeddings are made (.archcore/knowledge-base/staged-indexing.spec.md clause 19). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { ref } from 'vue';
import type { ScopeProject } from '../src/composables/useProjectScope';
import { canAddEmbeddings, describeStage, readyNote, stagePercent, stagesMayChange, unfinishedStage, wasStopped, type IndexStage } from '../src/utils/indexStages';
import { mountView, renderView } from './viewHarness';

// The view polls while a stage runs; its timer must not keep the test process alive.
const startInterval = globalThis.setInterval;
globalThis.setInterval = ((run: () => void, ms: number) => startInterval(run, ms).unref()) as typeof setInterval;

const VIEW = 'components/KnowledgeBaseView.vue';
const stage = (state: IndexStage['state'], done = 120, error: string | null = null): IndexStage =>
  ({ stage: 'embeddings', state, done, total: 13383, error });
const props = { files: [], uploading: false, uploadProgress: {}, parsingFileId: null, indexingProgress: { total: 0, indexed: 0, status: '' },
  indexedFileIds: new Set(), embeddingProvider: 'ollama', projectId: 'shop', commitSha: '' };

function options(stages: IndexStage[], respond: (url: string) => unknown = () => ({ state: 'ready', stages }), onLoad = () => {}) {
  const project = ref<ScopeProject>({ project_id: 'shop', indexed: true, revisions: [
    { revision_id: 'rev_a', source_kind: 'git', commit_sha: 'a'.repeat(40), created_at: null, state: 'ready', indexed: true, stages }] });
  let loads = 0;
  const messages: string[] = [];
  const toastMessage = () => ({ get value() { return ''; }, set value(text: string) { messages.push(text); } });
  const scope = { projectId: ref('shop'), projects: ref([]), loaded: ref(true), loadError: ref(''), currentProject: project, load: async () => { loads += 1; onLoad(); } };
  return { project, messages, loads: () => loads, view: { props, respond: ({ url }: { url: string }) => respond(url),
    stubs: { '/composables/useProjectScope': { useProjectScope: () => scope }, '/composables/useToasts': { toastMessage } } } };
}

test('a stage is described by its count, and by why it stands still', () => {
  assert.equal(describeStage(stage('running')), 'Embeddings: 120 of 13,383');
  assert.equal(describeStage(stage('failed', 0, 'model stopped')), 'Embeddings: 0 of 13,383 · failed, will be tried again (model stopped)');
  assert.equal(describeStage(stage('partial', 120, 'cancelled')), 'Embeddings: 120 of 13,383 · stopped');
  assert.equal(describeStage(stage('partial', 13380, 'refused_by_model')), 'Embeddings: 13,380 of 13,383 · the model refused the rest, keywords still find it');
  assert.equal(describeStage(stage('complete', 13383)), '');
  const references = (state: IndexStage['state'], done = 0, total = 0, error: string | null = null): IndexStage =>
    ({ stage: 'references', state, done, total, error });
  assert.equal(describeStage(references('pending')), 'References: waiting');
  assert.equal(describeStage(references('running')), 'References: starting');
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
  assert.match(html, /Ready to use/);
  assert.match(html, /Indexing is done: you can use search and chat now/);
  assert.match(html, /Embeddings: 120 of 13,383/);
  assert.match(html, /<\/svg>Stop<\/button>/);

  const finished = await renderView(VIEW, options([stage('complete', 13383)]).view);
  assert.match(finished, /<\/svg>Indexed<\/span>/);
  assert.doesNotMatch(finished, /Embeddings|Ready to use|Indexing is done/);
});

test('the note names what is incomplete during each background step', () => {
  assert.match(readyNote([stage('running')]), /search by meaning is incomplete/);
  assert.match(readyNote([{ ...stage('running'), stage: 'references' }]), /callers and references can be missing/);
  assert.equal(readyNote([stage('complete', 13383)]), '');
  assert.equal(readyNote([stage('failed')]), '');
  assert.match(readyNote([{ ...stage('partial', 2804), stage: 'references' }]), /nothing is running/);
  assert.equal(readyNote([stage('partial', 120, 'cancelled')]), '');
});

test('references are shown before the embeddings that wait for them', async () => {
  const references: IndexStage = { stage: 'references', state: 'running', done: 2019, total: 17256, error: null };
  const html = await renderView(VIEW, options([references, stage('pending', 0)]).view);
  assert.match(html, /aria-valuenow="11"[^>]*aria-label="References: 2,019 of 17,256"/);
  assert.match(html, /References: 2,019 of 17,256 · Embeddings: 0 of 13,383/);
});

test('stopping keeps the revision usable, and the list is loaded again', async () => {
  const { view, loads, messages } = options([stage('running')], (url) => url.endsWith('/cancel-index') ? { cancelled: true } : { state: 'ready', stages: [stage('running', 200)] });
  const { state, requests, settle } = mountView(VIEW, view);
  await settle();
  const revision = state.projectRevisions.value[0];
  assert.equal(state.stageNote(revision), 'Embeddings: 200 of 13,383');   // newer than the list
  await state.cancelIndex('shop', 'rev_a');
  assert.ok(requests.some(({ url }) => url.endsWith('/revisions/rev_a/cancel-index')));
  assert.equal(loads(), 1);
  assert.match(messages.at(-1) ?? '', /stays usable, but callers can be missing/);
  assert.equal(state.stageNote(revision), 'Embeddings: 120 of 13,383');   // what the list says counts again
  state.stopProgressPolling();
});

test('only a stopped revision can be continued, and its progress is followed again', async () => {
  assert.equal(wasStopped([stage('partial', 120, 'cancelled')]) && wasStopped([stage('skipped', 0, 'cancelled')]), true);
  assert.equal(wasStopped([stage('partial', 120)]) || wasStopped([stage('skipped', 0, 'superseded')]) || wasStopped(undefined), false);
  assert.doesNotMatch(await renderView(VIEW, options([stage('running')]).view), />Continue</);
  assert.doesNotMatch(await renderView(VIEW, options([stage('partial')]).view), />Continue</);

  const { project, view, loads, messages } = options([stage('partial', 120, 'cancelled')],
    (url) => url.endsWith('/continue-index') ? { continued: true } : { state: 'ready', stages: [stage('running', 200)] },
    () => { project.value.revisions[0].stages = [stage('pending')]; });
  const html = await renderView(VIEW, view);
  assert.match(html, />Continue</);
  assert.doesNotMatch(html, />Stop</);
  const { state, requests, settle } = mountView(VIEW, view);
  await settle();
  assert.equal(requests.some(({ url }) => url.endsWith('/index-progress')), false, 'nothing changes while it is stopped');
  await state.continueIndex(state.projectRevisions.value[0]);
  await settle();
  assert.ok(requests.some(({ url }) => url.endsWith('/revisions/rev_a/continue-index')));
  assert.deepEqual([loads(), messages.at(-1)], [1, 'Background indexing goes on where it stopped.']);
  assert.equal(state.stageNote(state.projectRevisions.value[0]), 'Embeddings: 200 of 13,383');
  state.stopProgressPolling();
});

test('a revision indexed without a model says so, and gets embeddings when there is one', async () => {
  const none = stage('skipped', 0, 'no_embedding_model');
  assert.equal(describeStage(none), 'Embeddings: none, code is found by keywords');
  assert.equal(describeStage(stage('partial', 120, 'no_embedding_model')), 'Embeddings: 120 of 13,383 · no embedding model');
  assert.deepEqual(['none', 'cohere', 'ollama'].map((provider) => canAddEmbeddings([none], provider)), [false, false, true]);
  assert.equal(canAddEmbeddings([stage('pending')], 'ollama') || canAddEmbeddings([stage('complete')], 'ollama'), false);

  const { view, messages } = options([none], () => ({ continued: true }));
  const without = await renderView(VIEW, { ...view, props: { ...props, embeddingProvider: 'none' } });
  assert.match(without, /Embeddings: none, code is found by keywords/);
  assert.doesNotMatch(without, />Add embeddings<|>Continue<|>Stop</);
  assert.match(await renderView(VIEW, view), />Add embeddings</);
  const references: IndexStage = { stage: 'references', state: 'running', done: 5, total: 90, error: null };
  const both = await renderView(VIEW, options([references, none], () => ({})).view);
  assert.match(both, />Add embeddings</, 'references can take an hour; the user does not have to wait for them');
  assert.match(both, />Stop</);
  const { state, requests, settle } = mountView(VIEW, view);
  await settle();
  await state.continueIndex(state.projectRevisions.value[0]);
  assert.ok(requests.some(({ url }) => url.endsWith('/revisions/rev_a/continue-index')));
  assert.equal(messages.at(-1), 'Embeddings are being made in the background.');
  state.stopProgressPolling();
});

test('the list is loaded again once the embeddings are made', async () => {
  const { view, loads } = options([stage('running')], () => ({ state: 'ready', stages: [stage('complete', 13383)] }));
  const { state, settle } = mountView(VIEW, view);
  await settle();
  assert.equal(loads(), 1);
  state.stopProgressPolling();
});
