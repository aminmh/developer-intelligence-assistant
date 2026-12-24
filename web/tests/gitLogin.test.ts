import assert from 'node:assert/strict';
import test from 'node:test';
import { addableRepositories, authorizeUrl, canAddFrom, exchangeCode, identify, loginProviders, ownerAllowed, pathOn, repositoryRole, validPath,
  type LoginProvider } from '../src/server/gitLogin';

const env = { GITLAB_LOGIN_URL: 'https://git.example.com', GITLAB_LOGIN_CLIENT_ID: 'gl', GITLAB_LOGIN_CLIENT_SECRET: 'gls',
  GITHUB_LOGIN_CLIENT_ID: 'gh', GITHUB_LOGIN_CLIENT_SECRET: 'ghs', GITHUB_LOGIN_OWNERS: 'Acme' };
const [gitlab, github] = loginProviders(env) as [LoginProvider, LoginProvider];
const user = { sub: 'x', providerId: '7', name: 'Dev' };
type Answer = { status?: number; body?: unknown; headers?: Record<string, string> };
const provider = (answers: Record<string, Answer>, seen: Array<{ url: string; init?: RequestInit }> = []) => (async (input: any, init?: RequestInit) => {
  seen.push({ url: String(input), init });
  const url = new URL(String(input));
  const answer = answers[url.pathname] ?? { status: 404, body: {} };
  return new Response(JSON.stringify(answer.body ?? {}), { status: answer.status ?? 200, headers: answer.headers });
}) as typeof fetch;

test('only complete, safe provider settings are used', () => {
  assert.deepEqual(loginProviders({}), []);
  assert.deepEqual(loginProviders({ GITLAB_LOGIN_CLIENT_ID: 'a' }), []);
  for (const url of ['http://git.example.com', 'https://git.example.com/gitlab', 'https://u:p@git.example.com', 'nonsense']) {
    assert.deepEqual(loginProviders({ GITLAB_LOGIN_URL: url, GITLAB_LOGIN_CLIENT_ID: 'a', GITLAB_LOGIN_CLIENT_SECRET: 'b' }), [], url);
  }
  assert.equal(gitlab.apiBase, 'https://git.example.com/api/v4');
});

test('public hosts need a list of owners before anyone can add projects', () => {
  const [gitlabCom] = loginProviders({ GITLAB_LOGIN_CLIENT_ID: 'a', GITLAB_LOGIN_CLIENT_SECRET: 'b' });
  assert.equal(canAddFrom(gitlabCom), false);
  assert.equal(canAddFrom(gitlab), true);
  assert.equal(canAddFrom({ ...github, owners: [] }), false);
  assert.equal(ownerAllowed(github, 'ACME/shop'), true);
  assert.equal(ownerAllowed(github, 'acme-evil/shop'), false);
});

test('repository paths cannot climb out of the API path, and other hosts are not ours', () => {
  assert.equal(validPath(github, 'acme/shop'), true);
  for (const path of ['acme/..', '../user', 'acme', 'a/b/c', 'acme/shop?x', '', null]) assert.equal(validPath(github, path), false, String(path));
  assert.equal(validPath(gitlab, 'group/sub/shop'), true);
  assert.equal(pathOn(gitlab, 'git.example.com/group/shop'), 'group/shop');
  assert.equal(pathOn(gitlab, 'other.example.com/group/shop'), null);
  assert.equal(pathOn(gitlab, 'acme/shop'), null);
  assert.equal(pathOn(github, 'acme/shop'), 'acme/shop');
  assert.equal(pathOn(github, 'git.example.com/group/shop'), null);
});

test('sign-in uses state and PKCE, and scopes only on GitLab', () => {
  const gl = new URL(authorizeUrl(gitlab, 'https://app/cb', 'st', 'ch'));
  assert.equal(gl.origin + gl.pathname, 'https://git.example.com/oauth/authorize');
  assert.equal(gl.searchParams.get('scope'), 'read_api read_repository');
  assert.equal(gl.searchParams.get('state'), 'st');
  assert.equal(gl.searchParams.get('code_challenge_method'), 'S256');
  assert.equal(new URL(authorizeUrl(github, 'https://app/cb', 'st', 'ch')).searchParams.has('scope'), false);
});

test('a refused code fails even when the provider answers 200', async () => {
  const refuse = provider({ '/login/oauth/access_token': { body: { error: 'bad_verification_code' } } });
  await assert.rejects(exchangeCode(github, 'https://app/cb', 'c', 'v', refuse));
  const seen: Array<{ url: string; init?: RequestInit }> = [];
  const got = await exchangeCode(gitlab, 'https://app/cb', 'c', 'v', provider({ '/oauth/token': { body: { access_token: 't', expires_in: 7200 } } }, seen));
  assert.equal(got.token, 't');
  assert.equal((seen[0].init!.body as URLSearchParams).get('code_verifier'), 'v');
});

test('identity is the numeric id, and only a verified address is kept', async () => {
  const gl = await identify(gitlab, 't', provider({ '/api/v4/user': { body: { id: 7, username: 'dev', email: 'a@b.c' } } }));
  assert.deepEqual(gl, { sub: 'gitlab:git.example.com:7', providerId: '7', name: 'dev' });
  const gh = await identify(github, 't', provider({ '/user': { body: { id: 9, login: 'dev', name: 'Dev', email: 'public@b.c' } },
    '/user/emails': { body: [{ email: 'no@b.c', primary: true, verified: false }] } }));
  assert.deepEqual(gh, { sub: 'github:9', providerId: '9', name: 'Dev' });
  await assert.rejects(identify(github, 't', provider({ '/user': { body: { login: 'dev' } } })));
});

test('every GitLab level maps to its role', async () => {
  const at = (access_level: number, state = 'active') => repositoryRole(gitlab, 't', user, 'g/shop',
    provider({ '/api/v4/projects/g%2Fshop/members/all/7': { body: { access_level, state } } }));
  for (const [level, role] of [[10, null], [15, null], [20, 'viewer'], [25, 'viewer'], [30, 'operator'], [40, 'operator'], [50, 'operator']] as const) {
    assert.equal(await at(level), role, String(level));
  }
  assert.equal(await at(40, 'awaiting'), null);
});

test('a GitLab project everyone can see is not a membership, but a hidden group membership is', async () => {
  const via = (permissions: unknown) => repositoryRole(gitlab, 't', user, 'g/shop', provider({ '/api/v4/projects/g%2Fshop': { body: { permissions } } }));
  assert.equal(await via({ project_access: null, group_access: null }), null);
  assert.equal(await via({ project_access: null, group_access: { access_level: 30 } }), 'operator');
  assert.equal(await repositoryRole(gitlab, 't', user, 'g/shop', provider({})), null);
});

test('every GitHub permission maps to its role', async () => {
  const at = (permissions: unknown, isPrivate = true) => repositoryRole(github, 't', user, 'acme/shop',
    provider({ '/repos/acme/shop': { body: { private: isPrivate, permissions } } }));
  assert.equal(await at({ admin: true, push: true, pull: true }), 'operator');
  assert.equal(await at({ maintain: true, pull: true }), 'operator');
  assert.equal(await at({ push: true, pull: true }), 'operator');
  assert.equal(await at({ triage: true, pull: true }, false), 'viewer');
  assert.equal(await at({ pull: true }), 'viewer');
  assert.equal(await at({ pull: true }, false), null, 'anyone can read a public repository');
});

test('an outage or a rate limit is not an answer', async () => {
  const github403 = (headers: Record<string, string>) => repositoryRole(github, 't', user, 'acme/shop', provider({ '/repos/acme/shop': { status: 403, headers } }));
  assert.equal(await github403({}), null);
  assert.equal(await github403({ 'x-ratelimit-remaining': '0' }), undefined);
  assert.equal(await github403({ 'retry-after': '60' }), undefined);
  assert.equal(await repositoryRole(github, 't', user, 'acme/shop', provider({ '/repos/acme/shop': { status: 502 } })), undefined);
  assert.equal(await repositoryRole(gitlab, 't', user, 'g/shop', provider({ '/api/v4/projects/g%2Fshop/members/all/7': { status: 401 } })), undefined);
  assert.equal(await repositoryRole(gitlab, 't', user, 'g/shop', (async () => { throw new Error('timeout'); }) as typeof fetch), undefined);
});

test('GitHub offers writable repositories of allowed owners where the app is installed', async () => {
  const row = (full_name: string, more = {}) => ({ full_name, default_branch: 'main', private: true, permissions: { push: true }, ...more });
  const found = await addableRepositories(github, 't', '', provider({
    '/user/installations': { body: { installations: [{ id: 1, account: { login: 'Acme' } }, { id: 2, account: { login: 'Other' } }] } },
    '/user/installations/1/repositories': { body: { repositories: [row('Acme/shop'), row('Acme/docs', { permissions: { pull: true } }), row('Acme/old', { archived: true })] } },
    '/user/installations/2/repositories': { body: { repositories: [row('Other/secret')] } } }));
  assert.deepEqual(found, [{ path: 'Acme/shop', default_branch: 'main', private: true }]);
});
