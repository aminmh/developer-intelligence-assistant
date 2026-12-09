import assert from 'node:assert/strict';
import test from 'node:test';
import { backendOptions, changesPath, finishSteps, patchPath, type SetupChanges } from '../src/utils/liveSetup';

const changes: SetupChanges = {
  frontend: 'skiplanner-web', backend: { project_id: 'skiplanner', how_found: 'named', kind: 'symfony' },
  projects: [
    { role: 'frontend', project_id: 'skiplanner-web', commit_sha: '59639a5066956a0177a700b1b0acd04ceb7cb5dd', files: ['apps/tenant/src/main.ts'], diff: 'diff' },
    { role: 'backend', project_id: 'skiplanner', commit_sha: '07cd1e71a34c280563622b4d69a550c470023bf7', files: ['public/index.php'], diff: 'diff' },
  ],
  commands: ['composer update aminmh/developer-assistant-otel-core'],
  env: { file: '.env.local', lines: ['INDEXER_OTEL_BROWSER=true', 'INDEXER_OTEL_BROWSER_PROJECT_ID=skiplanner-web'] },
  manual: ['Set the /_indexer target'], notes: [],
};

test('setup downloads: paths, a chosen back end, and the steps that finish the setup', () => {
  assert.equal(changesPath('skiplanner-web'), '/api/projects/skiplanner-web/screens-setup/patch');
  assert.equal(changesPath('skiplanner-web', 'skiplanner'), '/api/projects/skiplanner-web/screens-setup/patch?backend=skiplanner');
  assert.equal(patchPath('skiplanner-web', 'skiplanner', 'backend'),
    '/api/projects/skiplanner-web/screens-setup/patch?backend=skiplanner&repo=backend&format=patch');
  assert.equal(patchPath('web', '', 'frontend'), '/api/projects/web/screens-setup/patch?repo=frontend&format=patch');

  const steps = finishSteps(changes);
  assert.deepEqual(steps.map((step) => [step.where, step.code]), [
    ['skiplanner-web at 59639a5', 'git apply --3way skiplanner-web-live-setup.patch'],
    ['skiplanner at 07cd1e7', 'git apply --3way skiplanner-live-setup.patch\ncomposer update aminmh/developer-assistant-otel-core'],
    ['skiplanner: .env.local', 'INDEXER_OTEL_BROWSER=true\nINDEXER_OTEL_BROWSER_PROJECT_ID=skiplanner-web'],
  ]);
  // A project with nothing to change gets no step.
  const none = { ...changes, projects: [{ ...changes.projects[0], files: [], diff: '' }], env: null, commands: [] };
  assert.deepEqual(finishSteps(none), []);

  // The back-end choice: the candidates when there are some, else every other project the user can open.
  assert.deepEqual(backendOptions(['api-2', 'api-1'], ['web', 'api-1', 'api-2', 'docs'], 'web'), ['api-1', 'api-2']);
  assert.deepEqual(backendOptions([], ['web', 'skiplanner', 'pizza'], 'web'), ['pizza', 'skiplanner']);
  assert.throws(() => changesPath('bad id'));
});
