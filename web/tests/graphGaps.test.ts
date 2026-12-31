/** The Knowledge Base says what a revision's code graph can miss (.archcore/graph-gaps/graph-gaps.spec.md clause 15). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { ref } from 'vue';
import type { ScopeProject } from '../src/composables/useProjectScope';
import { describeGap, describeGaps, describeLead, type GraphGap } from '../src/utils/graphGaps';
import { mountView, renderView } from './viewHarness';

const VIEW = 'components/KnowledgeBaseView.vue';
const few: GraphGap = { language: 'python', code: 'few_cross_file_calls', files_read: 24, cross_file_share: 0.042 };

test('each warning says what was found and what can be missing', () => {
  assert.equal(describeGap(few), 'Python: Only 4% of the calls that were found lead to another file. Impact and chat can miss callers in other files.');
  assert.equal(describeGap({ ...few, cross_file_share: null }), 'Python: no calls were found in 24 files. Impact and chat can miss callers.');
  assert.match(describeGap({ language: 'cpp', code: 'language_not_read', files: 1 }), /^C\+\+: none of its 1 file could be read/);
  assert.match(describeGap({ language: 'typescript', code: 'imports_unresolved', imports: 1200, imports_unresolved: 300 }), /300 of 1,200 imports of project files lead nowhere/);
  assert.match(describeGap({ language: 'php', code: 'routes_assumed', routes_assumed: 1 }), /1 file with routes is loaded.*possible matches/);
  assert.match(describeGap({ language: 'php', code: 'limit_reached', limits: ['max_references', 'new_limit'] }), /\(the number of references, new_limit\)/);
  assert.match(describeGap({ language: 'php', code: 'limit_near', references: 81000, max_references: 100000 }), /81,000 of at most 100,000 references.*Nothing is missing yet/);
});

test('an unknown code and a revision without a report say nothing', () => {
  assert.deepEqual(describeGaps([{ language: 'php', code: 'from_a_newer_api' }]), []);
  assert.deepEqual(describeGaps(undefined), []);
});

const LEAD = { caller: 'A::a', callee: 'B::b', calls: 1200 };

function options(graph_gaps: GraphGap[] | undefined, ok = true) {
  const project = ref<ScopeProject>({ project_id: 'shop', indexed: true, revisions: [
    { revision_id: 'rev_a', source_kind: 'git', commit_sha: 'a'.repeat(40), created_at: null, state: 'ready', indexed: true, stages: [], graph_gaps }] });
  const scope = { projectId: ref('shop'), projects: ref([]), loaded: ref(true), loadError: ref(''), currentProject: project, load: async () => {} };
  return { props: { files: [], uploading: false, uploadProgress: {}, parsingFileId: null, indexingProgress: { total: 0, indexed: 0, status: '' },
    indexedFileIds: new Set(), embeddingProvider: 'ollama', projectId: 'shop', commitSha: '' },
  respond: () => ok ? { runtime_leads: [LEAD] } : new Error('offline'),
  stubs: { '/composables/useProjectScope': { useProjectScope: () => scope }, '/composables/useToasts': { toastMessage: () => ref('') } } };
}

test('the Knowledge Base shows the warnings of a revision, and nothing without them', async () => {
  const html = await renderView(VIEW, options([few]));
  assert.match(html, /What the code graph can miss \(1\)/);
  assert.match(html, /<li>Python: Only 4%/);
  assert.doesNotMatch(await renderView(VIEW, options([])), /What the code graph can miss/);
  assert.doesNotMatch(await renderView(VIEW, options(undefined)), /What the code graph can miss/);
});

test('calls that only Runtime saw are read once, when the warnings are opened', async () => {
  const { state, requests, settle } = mountView(VIEW, options([few]));
  await settle();
  const asked = () => requests.filter(({ url }) => url.endsWith('/revisions/rev_a/graph-gaps')).length;
  const revision = state.projectRevisions.value[0];
  await state.loadLeads(revision, false);
  assert.equal(asked(), 0);
  await state.loadLeads(revision, true);
  await state.loadLeads(revision, true);
  assert.equal(asked(), 1);
  assert.deepEqual(state.leadsByRevision.value.rev_a.map(describeLead), ['A::a → B::b (1,200 times)']);
});
