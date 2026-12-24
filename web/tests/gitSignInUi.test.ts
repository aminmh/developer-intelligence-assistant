import assert from 'node:assert/strict';
import test from 'node:test';
import { gitMemberNote, providerOf, signInMessage, suggestProjectId } from '../src/utils/gitSignIn';

test('a project ID suggestion is always a valid start', () => {
  assert.equal(suggestProjectId('team/sub/shop'), 'shop');
  assert.equal(suggestProjectId('team/.github'), 'github');
  assert.equal(suggestProjectId('team/my shop'), 'my-shop');
});
test('only a Git account has a provider', () => {
  const list = [{ provider: 'gitlab' as const, label: 'GitLab', host: 'git.example.com' }];
  assert.equal(providerOf('gitlab:git.example.com:7', list)?.label, 'GitLab');
  assert.equal(providerOf('3f0c-sso', list), null);
  assert.equal(providerOf(undefined, list), null);
});
test('unknown sign-in outcomes show nothing', () => {
  assert.match(signInMessage('no_projects'), /none of your repositories/);
  assert.equal(signInMessage('<b>x</b>'), '');
  assert.equal(signInMessage(null), '');
});
test('a member note says where access comes from and when it was checked', () => {
  const now = Date.parse('2026-12-20T12:00:00Z');
  assert.equal(gitMemberNote({ provider: 'gitlab', checked_at: '2026-12-18T12:00:00Z', active: true }, now), 'from GitLab, checked 2 days ago');
  assert.match(gitMemberNote({ provider: 'github', checked_at: '2026-12-01T12:00:00Z', active: false }, now), /paused until they sign in again/);
});
