import assert from 'node:assert/strict';
import test from 'node:test';
import { LIVE_SETUP_HELPER_VERSION, applyLocally, helperSupportsLiveSetup, previewLocally } from '../src/utils/liveSetup';

test('the helper is offered only when a recent one is running', () => {
  assert.equal(helperSupportsLiveSetup({ ok: true, api_version: LIVE_SETUP_HELPER_VERSION }), true);
  assert.equal(helperSupportsLiveSetup({ ok: true, api_version: LIVE_SETUP_HELPER_VERSION - 1 }), false);
  assert.equal(helperSupportsLiveSetup(null), false);
});

test('preview then apply on this computer, each with a fresh helper token', async () => {
  const calls: Array<[string, any, string]> = [];
  let tokens = 0;
  const deps = {
    token: async () => `token-${++tokens}`,
    post: async (path: string, body: unknown, token: string) => {
      calls.push([path, body, token]);
      if (path === '/live-setup/plan') return { ok: true, status: 200, body: { plan_id: 'p'.repeat(32), folder: '/work/web', files: ['index.html'], git: true } };
      return { ok: true, status: 200, body: { folder: '/work/web', files: ['index.html'] } };
    },
  };
  const preview = await previewLocally(deps, 'web', 'diff --git a/index.html b/index.html\n');
  assert.deepEqual(preview, { planId: 'p'.repeat(32), folder: '/work/web', files: ['index.html'], git: true });
  const applied = await applyLocally(deps, preview.planId);
  assert.match(applied, /Changed 1 file in \/work\/web/);
  assert.deepEqual(calls.map(([path, , token]) => [path, token]), [['/live-setup/plan', 'token-1'], ['/live-setup/apply', 'token-2']]);
  assert.deepEqual(calls[0][1], { project_id: 'web', diff: 'diff --git a/index.html b/index.html\n' });
  assert.deepEqual(calls[1][1], { plan_id: 'p'.repeat(32) });
});

test("the helper's refusals come back as the reason to show", async () => {
  const refuse = (status: number, detail: string) => ({ token: async () => 't', post: async () => ({ ok: false, status, body: { detail } }) });
  await assert.rejects(previewLocally(refuse(422, 'No folder was chosen; nothing was changed.'), 'web', 'diff'), /No folder was chosen/);
  await assert.rejects(applyLocally(refuse(409, 'Not approved.'), 'p'.repeat(32)), /Not approved/);
  await assert.rejects(applyLocally(refuse(410, 'This preview expired.'), 'p'.repeat(32)), /expired/);
  // Only operators and administrators get a helper token; anyone else is told to download the patch.
  const noToken = { token: async () => { throw new Error('Operator or administrator access is required to set up Runtime.'); }, post: async () => ({ ok: true, status: 200, body: {} }) };
  await assert.rejects(previewLocally(noToken, 'web', 'diff'), /Download the patch instead/);
});
