import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { legacyExternalAnalyzersSearch, setupPanelRequested } from '../src/utils/externalAnalyzersLink';
import { filterIssues, severityRank, type SonarIssue } from '../src/components/checkins/sonarFindings';
import { registerCodeQualityRoutes } from '../src/server/codeQualityRoutes';

const source = (path: string) => readFileSync(fileURLToPath(new URL(`../src/${path}`, import.meta.url)), 'utf8');

test('the old External analyzers link opens the SonarQube setup in Check-ins and keeps the other parameters', () => {
  assert.equal(legacyExternalAnalyzersSearch('?tab=code-quality&panel=external&project=shop'),
    '?tab=check-ins&panel=setup&project=shop');
  assert.equal(legacyExternalAnalyzersSearch('?tab=code-quality&panel=rules'), null);
  assert.equal(legacyExternalAnalyzersSearch('?tab=check-ins&panel=setup'), null);
  assert.equal(legacyExternalAnalyzersSearch('?panel=external'), null, 'only the Code quality tab used this panel');
  assert.equal(setupPanelRequested('?tab=check-ins&panel=setup'), true);
  assert.equal(setupPanelRequested('?tab=check-ins'), false);
});

test('Code quality no longer offers External analyzers; Check-ins shows SonarQube beside Sentry', () => {
  const quality = source('components/CodeQualityView.vue');
  assert.equal(/External analyzers|ExternalAnalyzerSetup|'external'/.test(quality), false);
  const checkIns = source('components/CheckInsView.vue');
  assert.ok(checkIns.indexOf('<SentryPanel') !== -1 && checkIns.indexOf('<SonarQubePanel') > checkIns.indexOf('<SentryPanel'));
  assert.ok(checkIns.indexOf('<CheckInCalendar') < checkIns.indexOf("v-else id=\"checkins-setup-panel\""), 'Sentry and SonarQube sit on the Setup tab, not under the calendar');
  assert.ok(checkIns.includes("values: ['check-ins', 'setup']"));
  assert.ok(source('components/checkins/SonarQubePanel.vue').includes("import ExternalAnalyzerSetup from './ExternalAnalyzerSetup.vue'"));
  assert.ok(source('App.vue').includes('openLegacyExternalAnalyzersLink();'), 'old links are rewritten before the tab is read');
});

const issue = (key: string, severity: string, type = 'code_smell'): SonarIssue =>
  ({ key, rule: 'r', severity, type, status: 'open', file: 'a.py', line: 1, message: 'm', tags: [], created_at: null });

test('findings rank by severity and filter by severity and type', () => {
  assert.ok(severityRank('blocker') > severityRank('critical') && severityRank('major') > severityRank('info'));
  assert.equal(severityRank('unknown'), 0);
  const issues = [issue('a', 'major'), issue('b', 'critical', 'bug'), issue('c', 'major', 'bug')];
  assert.equal(filterIssues(issues, { severities: [], types: [] }).length, 3);
  assert.deepEqual(filterIssues(issues, { severities: ['major'], types: ['bug'] }).map((item) => item.key), ['c']);
  assert.deepEqual(filterIssues(issues, { severities: ['critical', 'major'], types: [] }).map((item) => item.key), ['a', 'b', 'c']);
});

function routeHarness() {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
  } as any);
  const response = { statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  return { handlers, response };
}
const ROUTE = 'GET /api/code-quality/projects/:projectId/external-analyzers/sonarqube/issues';

test('the findings route hands the saved token to the API once and never returns it', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const credentialId = '12345678-1234-5678-1234-567812345678';
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, init });
    if (url.endsWith('/code-quality/projects/pizza/external-analyzers')) return new Response(JSON.stringify({
      settings: { sonarqube: { server_url: 'https://sonar.example.test', project_key: 'shop', credential_id: credentialId } } }));
    if (url.endsWith('/code-quality-sonarqube-use')) return new Response(JSON.stringify({ token: 'transient-sonar-token' }));
    if (url.endsWith('/external-analyzers/sonarqube/issues')) return new Response(JSON.stringify({ issues: [], total: 0, truncated: false }));
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    await handlers.get(ROUTE)!({ params: { projectId: 'pizza' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(JSON.stringify(response.body).includes('transient-sonar-token'), false);
    const forwarded = calls.find((call) => call.url.endsWith('/sonarqube/issues'))!;
    assert.deepEqual(JSON.parse(String(forwarded.init?.body)), { sonarqube_token: 'transient-sonar-token' });
    assert.equal((forwarded.init?.headers as Record<string, string>)['X-User-Id'], 'alice');
    const auth = (calls.find((call) => call.url.endsWith('/code-quality-sonarqube-use'))!.init?.headers as Record<string, string>).Authorization;
    const claims = JSON.parse(Buffer.from(auth.split('.')[1], 'base64url').toString());
    assert.equal(claims.operation, 'code-quality-sonarqube-fetch');
    assert.equal(claims.project_id, 'pizza');
  } finally { globalThis.fetch = originalFetch; }
});

test('the findings route asks for setup when SonarQube has no server, key or saved token', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () => new Response(JSON.stringify({ settings: { sonarqube: { server_url: '', project_key: '' } } }))) as typeof fetch;
  try {
    await handlers.get(ROUTE)!({ params: { projectId: 'pizza' } }, response);
    assert.equal(response.statusCode, 409);
    assert.match(response.body.detail, /Set up SonarQube/);
  } finally { globalThis.fetch = originalFetch; }
});

test('Rules opens under the toolbar like Subscribe, above the week view', () => {
  const calendar = source('components/checkins/CheckInCalendar.vue');
  const feed = calendar.indexOf('<div v-if="showFeed"');
  const rules = calendar.indexOf('<CheckInRules v-if="showRules"');
  assert.ok(rules !== -1 && feed !== -1 && rules < feed, 'Rules and Subscribe panels come right after the toolbar');
  assert.ok(rules < calendar.indexOf("view === 'week'", feed), 'Rules is not below the week view');
});
