/** What a developer-only install leaves out (.archcore/modules/optional-modules.spec.md clause 33). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { ref } from 'vue';
import { moduleViews, type ModuleInfo } from '../src/utils/modules';

const core = (hidden: string[]): ModuleInfo => ({ name: 'core', title: 'Core', purpose: '', audience: 'both', requires: [],
  views: ['config'], status: 'enabled', reason: null, detail: null, settings: [], hidden_views: hidden });

test('a view the install leaves out is not shown', () => {
  const views = moduleViews(ref([core(['config/modules', 'planning/inputs'])]));
  assert.equal(views.shown('config/modules'), false);
  assert.equal(views.shown('planning/inputs'), false);
  assert.equal(views.shown('config/appearance'), true);
});

test('an install that leaves nothing out shows them', () => {
  assert.equal(moduleViews(ref([core([])])).shown('config/modules'), true);
});
