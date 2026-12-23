import assert from 'node:assert/strict';
import test from 'node:test';
import { helperSupportsLiveViews, registerSite, stopTracking, trackedSites, setupChecks, setupSteps, siteHost, testSetup, verifySteps, type ProbeResult, type ScreenSetup } from '../src/utils/liveSetup';

const empty: ScreenSetup = { available: true, reason: null, window_hours: 24, views: 0, named: 0, with_fcp: 0, last_seen: null, untagged: [] };

test('setup steps are written for the project and its framework', () => {
  const angular = setupSteps('skiplanner-web', { framework: 'angular' });
  assert.deepEqual(angular.map((step) => step.id), ['backend', 'snippet', 'routes', 'check']);
  const env = angular[0].blocks.find((block) => block.id === 'env')!.code;
  assert.match(env, /INDEXER_OTEL_BROWSER=true/);
  assert.match(env, /INDEXER_OTEL_BROWSER_PROJECT_ID=skiplanner-web/);
  assert.match(env, /INDEXER_OTEL_BROWSER_SAMPLE_RATE=1/);
  assert.match(angular[1].blocks.map((block) => block.title).join(' '), /src\/index\.html/);
  assert.match(angular[1].blocks.map((block) => block.code).join('\n'), /proxy\.conf\.json|"\/_indexer"/);
  assert.match(angular[2].blocks[0].code, /NavigationEnd/);
  assert.match(angular[2].blocks[0].code, /routeConfig\?\.path/);

  assert.match(setupSteps('web', { framework: 'vue' })[2].blocks[0].code, /router\.afterEach/);
  assert.match(setupSteps('web', { framework: 'react' })[2].blocks[0].code, /router\.subscribe/);
  assert.match(setupSteps('web', { framework: 'svelte' })[2].blocks[0].code, /afterNavigate/);
  assert.match(setupSteps('web', { framework: 'vue' })[1].blocks.map((block) => block.code).join('\n'), /server: \{ proxy/);
  // Inertia names screens by their page component: no route code to add.
  const inertia = setupSteps('shop', { framework: 'vue', inertia: true });
  assert.equal(inertia[2].blocks.length, 0);
  assert.match(inertia[2].text, /Inertia/);
  // Code is never built from anything but the validated project ID.
  assert.throws(() => setupSteps('bad id; rm -rf', { framework: 'vue' }));
});

test('setup checks say which step is missing', () => {
  assert.deepEqual(setupChecks(empty, 'skiplanner-web').map((check) => [check.id, check.state]), [['arriving', 'todo']]);

  const untagged = setupChecks({ ...empty, untagged: [{ backend_project_id: 'skiplanner', views: 12, last_seen: 't' }] }, 'skiplanner-web');
  const tag = untagged.find((check) => check.id === 'tagged')!;
  assert.equal(tag.state, 'warn');
  assert.match(tag.text, /skiplanner sent 12 views/);
  assert.match(tag.text, /INDEXER_OTEL_BROWSER_PROJECT_ID=skiplanner-web/);
  assert.match(tag.text, /INDEXER_OTEL_BROWSER_REVISION_ID/);
  assert.match(setupChecks(empty, 'skiplanner-web')[0].text, /_indexer\/browser\/script.*404/);

  const arriving = setupChecks({ ...empty, views: 10, named: 0, with_fcp: 0, last_seen: '2026-12-09 10:00:00' }, 'web');
  assert.deepEqual(arriving.map((check) => [check.id, check.state]), [['arriving', 'done'], ['named', 'warn'], ['vitals', 'warn']]);
  assert.match(arriving[1].text, /setRoute/);
  assert.match(arriving[2].text, /v0\.1\.4/);

  const healthy = setupChecks({ ...empty, views: 10, named: 10, with_fcp: 10, last_seen: 't' }, 'web');
  assert.ok(healthy.every((check) => check.state === 'done'));
  const partly = setupChecks({ ...empty, views: 10, named: 7, with_fcp: 10, last_seen: 't' }, 'web');
  assert.match(partly.find((check) => check.id === 'named')!.text, /3 of 10/);
});

const probeOk: ProbeResult = { script: { state: 'ok', reason: '' }, relay: { state: 'ok', reason: '' }, frontend: null, trace_id: 'a'.repeat(32), control_trace_id: 'b'.repeat(32), session_cookie: 'jwt' };

test('verifying stops at the first failing step with one fix', () => {
  const gateway = verifySteps('web', { ...probeOk, script: { state: 'fail', reason: 'A plain 404 page not found comes from a gateway.', kind: 'gateway' }, relay: { state: 'skipped', reason: '' } }, null);
  assert.deepEqual(gateway.map((step) => step.state), ['fail', 'skipped', 'skipped', 'skipped', 'skipped']);
  assert.match(gateway[0].text, /gateway/);

  const lost = verifySteps('web', probeOk, { available: true, stored: false });
  assert.equal(lost[2].state, 'fail');
  assert.match(lost[2].text, /collector/);

  const untagged = verifySteps('web', probeOk, { available: true, stored: true, backend_project_id: 'api', frontend_project_id: null });
  assert.equal(untagged[3].state, 'fail');
  assert.match(untagged[3].text, /INDEXER_OTEL_BROWSER_PROJECT_ID=web.*INDEXER_OTEL_BROWSER_REVISION_ID/);
  assert.match(verifySteps('web', probeOk, { available: true, stored: true, frontend_project_id: 'other' })[3].text, /names other as its front end, not web/);

  const good = verifySteps('web', probeOk, { available: true, stored: true, backend_project_id: 'api', frontend_project_id: 'web', control_stored: false });
  assert.deepEqual(good.map((step) => step.state), ['ok', 'ok', 'ok', 'ok', 'info']);
  assert.match(good[4].text, /jwt cookie/);
});

test('testing the setup probes from the helper, then waits for the stored view', async () => {
  const sent: any[] = [];
  const calls = { token: async () => 't', post: async (path: string, body: unknown) => { sent.push([path, body]); return { ok: true, status: 200, body: probeOk }; } };
  let reads = 0;
  const steps = await testSetup(calls, async () => (++reads < 3 ? { available: true, stored: false } : { available: true, stored: true, frontend_project_id: 'web', control_stored: true }),
    'web', 'https://shop.example.localhost', 'jwt', async () => {});
  assert.deepEqual(sent, [['/live-setup/probe', { backend: 'https://shop.example.localhost', session_cookie: 'jwt' }]]);
  assert.equal(reads, 3);
  assert.deepEqual(steps.map((step) => step.state), ['ok', 'ok', 'ok', 'ok', 'ok']);
  const refused = { token: async () => 't', post: async () => ({ ok: false, status: 422, body: { detail: 'Enter the back end address.' } }) };
  await assert.rejects(testSetup(refused, async () => null, 'web', 'x'), /Enter the back end address/);
});

test('a site is registered with its host and the map routes', async () => {
  assert.equal(siteHost('https://Shop.Example.localhost:4200/tenant/'), 'shop.example.localhost:4200');
  assert.equal(siteHost('localhost:3000'), 'localhost:3000');
  assert.equal(siteHost('https://shop.test:443/'), 'shop.test');
  assert.throws(() => siteHost('not a host'), /Enter the address/);
  assert.throws(() => siteHost(''), /Enter the address/);
  assert.equal(helperSupportsLiveViews({ ok: true, api_version: 48 }), true);
  assert.equal(helperSupportsLiveViews({ ok: true, api_version: 47 }), false);

  const sent: any[] = [];
  const calls = { token: async () => 't', post: async (path: string, body: unknown) => { sent.push([path, body]); return { ok: true, status: 200, body: { routes: 2 } }; } };
  const result = await registerSite(calls, 'web', 'https://shop.example.localhost:4200', { revision_id: 'rev_1', routes: [{ path: '/' }, { path: '/orders/:id' }, { path: '/' }, { path: 'x' }, {}] });
  assert.deepEqual(result, { host: 'shop.example.localhost:4200', routes: 2 });
  assert.deepEqual(sent, [['/live-views/site', { host: 'shop.example.localhost:4200', project_id: 'web', revision_id: 'rev_1', templates: ['/', '/orders/:id'] }]]);
  await assert.rejects(registerSite(calls, 'web', 'shop.test', { routes: [] }), /no indexed revision/);
});

test('tracked sites are listed and removed through the helper', async () => {
  const sent: any[] = [];
  const calls = { token: async () => 't', post: async (path: string, body: unknown) => { sent.push([path, body]); return { ok: true, status: 200, body: path.endsWith('/sites') ? { sites: [{ host: 'a.test', project_id: 'web', revision_id: 'rev_1', routes: 3 }] } : { removed: true } }; } };
  assert.deepEqual(await trackedSites(calls), [{ host: 'a.test', project_id: 'web', revision_id: 'rev_1', routes: 3 }]);
  await stopTracking(calls, 'a.test');
  assert.deepEqual(sent.map((entry) => entry[0]), ['/live-views/sites', '/live-views/site/remove']);
  const broken = { token: async () => 't', post: async () => ({ ok: false, status: 403, body: {} }) };
  await assert.rejects(trackedSites(broken), /could not list/);
});
