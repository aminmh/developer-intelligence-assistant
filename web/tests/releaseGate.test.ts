import assert from 'node:assert/strict';
import test from 'node:test';
import { acceptanceBody, gateLinkFrom, gatePath, groupFindings, legacyGateLinkSearch, outcomeView, shouldPoll, type GateFinding, categoryLabel } from '../src/utils/releaseGate';

const SHA = 'b'.repeat(40);

const finding = (id: string, effect: GateFinding['effect'], acceptance: GateFinding['acceptance'] = null): GateFinding => ({
  finding_id: id, category: 'replay', severity: 'high', confidence: 'confirmed', effect, summary: id, evidence: [], acceptance,
});

test('the gate request names exact commits and an environment', () => {
  assert.equal(gatePath('shop', { candidate: SHA, environment: 'production' }),
    `/api/release/projects/shop/gate?candidate=${SHA}&environment=production`);
  assert.equal(gatePath('shop', { candidate: ` ${SHA} `, environment: 'staging', baseline: 'a'.repeat(40) }),
    `/api/release/projects/shop/gate?candidate=${SHA}&environment=staging&baseline=${'a'.repeat(40)}`);
  // Branch names are accepted now (release-gate-branch-input); anything that is neither a SHA nor a branch is refused.
  for (const bad of [{ candidate: '', environment: 'production' }, { candidate: SHA, environment: 'prod env' },
    { candidate: SHA, environment: 'production', baseline: 'a..b' }, { candidate: 'feature x', environment: 'production' }]) {
    assert.throws(() => gatePath('shop', bad), /commit|environment|branch/i);
  }
});

test('every outcome reads as what a release may do, and incomplete names its cause', () => {
  assert.equal(outcomeView({ outcome: 'pass', reason: 'no_blocking_findings' }).tone, 'good');
  assert.equal(outcomeView({ outcome: 'block', reason: 'blocking_findings' }).tone, 'bad');
  assert.equal(outcomeView({ outcome: 'conditional', reason: 'awaiting_acceptance' }).tone, 'warn');
  const incomplete = outcomeView({ outcome: 'incomplete', reason: 'baseline_ambiguous' });
  assert.equal(incomplete.tone, 'unknown');
  assert.match(incomplete.detail, /more than one commit/i);
  assert.match(outcomeView({ outcome: 'incomplete', reason: 'something_new' }).detail, /something_new/);
  assert.notEqual(outcomeView({ outcome: 'incomplete', reason: 'check_failed' }).tone, 'good', 'incomplete is never a pass');
});

test('findings group by what a person can do about them', () => {
  const accepted = { user: 'alice', reason: 'Reviewed.', expires_at: '2026-12-14T00:00:00Z', created_at: '', finding_id: 'r2', check_id: 'rc_1' };
  const groups = groupFindings([finding('b1', 'blocks'), finding('r1', 'needs_acceptance'), finding('r2', 'needs_acceptance', accepted),
    finding('a1', 'advisory')]);
  assert.deepEqual(groups.blocks.map((f) => f.finding_id), ['b1']);
  assert.deepEqual(groups.pending.map((f) => f.finding_id), ['r1']);
  assert.deepEqual(groups.accepted.map((f) => f.finding_id), ['r2']);
  assert.deepEqual(groups.advisory.map((f) => f.finding_id), ['a1']);
});

test('only a running or just-started check is polled', () => {
  assert.equal(shouldPoll({ outcome: 'incomplete', reason: 'check_running' }), true);
  for (const reason of ['check_missing', 'check_failed', 'baseline_unknown', 'check_busy']) {
    assert.equal(shouldPoll({ outcome: 'incomplete', reason }), false);
  }
  assert.equal(shouldPoll({ outcome: 'pass', reason: 'accepted' }), false);
});

test('an acceptance needs a reason and an expiry the service accepts', () => {
  assert.deepEqual(acceptanceBody('rc_1', 'fnd_1', '  Rounding is intended. ', 14),
    { check_id: 'rc_1', finding_id: 'fnd_1', reason: 'Rounding is intended.', days: 14 });
  assert.throws(() => acceptanceBody('rc_1', 'fnd_1', '   ', 14), /reason/i);
  assert.throws(() => acceptanceBody('rc_1', 'fnd_1', 'x'.repeat(501), 14), /reason/i);
  assert.throws(() => acceptanceBody('rc_1', 'fnd_1', 'ok', 0), /days/i);
  assert.throws(() => acceptanceBody('rc_1', 'fnd_1', 'ok', 91), /days/i);
  assert.throws(() => acceptanceBody('rc_1', 'fnd_1', 'ok', 1.5), /days/i);
});

test('a status or CI link opens one gate, and a malformed link opens only the panel', () => {
  const finding = 'fnd_0123abcd';
  assert.deepEqual(gateLinkFrom(`?tab=code-quality&panel=release-gate&project=shop&gate_candidate=${SHA}&gate_env=staging&finding=${finding}`),
    { project: 'shop', candidate: SHA, environment: 'staging', finding });
  assert.deepEqual(gateLinkFrom(`?gate_candidate=${SHA}`), { project: '', candidate: SHA, environment: 'production', finding: '' });
  assert.equal(gateLinkFrom('?tab=code-quality&panel=regression'), null);
  assert.equal(gateLinkFrom(`?gate_candidate=${SHA}&gate_env=prod%20env`), null);
  assert.equal(gateLinkFrom(`?gate_candidate=${SHA}&finding=<script>`)?.finding, '');
});

test('gate links posted for the old Regression tab open the release gate tab', () => {
  assert.equal(legacyGateLinkSearch(`?tab=code-quality&panel=regression&project=shop&gate_candidate=${SHA}&gate_env=staging`),
    `?tab=code-quality&panel=release-gate&project=shop&gate_candidate=${SHA}&gate_env=staging`);
  assert.equal(legacyGateLinkSearch('?tab=code-quality&panel=regression'), null, 'the Regression tab itself stays');
  assert.equal(legacyGateLinkSearch(`?tab=code-quality&panel=release-gate&gate_candidate=${SHA}`), null);
});

test('inferred findings are marked, drafted rules save as project packs, suggestions join the current rules', async () => {
  const { draftedRuleBody, inferredBy, isInferred, withSuggestion } = await import('../src/utils/releaseGate');
  const routes = { ...finding('f1', 'needs_acceptance'), origin: 'inferred' as const, evidence: [{ inferred_by: 'route_analysis' }] };
  const drafted = { ...finding('f2', 'needs_acceptance'), origin: 'inferred' as const, evidence: [{ inferred_by: 'model' }] };
  assert.equal(inferredBy(routes), 'inferred from routes');
  assert.equal(inferredBy(drafted), 'drafted by the model');
  assert.equal(inferredBy({ ...finding('f3', 'blocks'), origin: 'confirmed_source' }), null);
  assert.equal(isInferred(finding('f4', 'advisory')), false, 'a gate from an older policy has no origin');

  assert.deepEqual(draftedRuleBody('shop', { pack_id: 'drafted-0', title: null, request: 'Find SQL from input.', yaml: 'rules: []' }),
    { title: 'Find SQL from input.', yaml: 'rules: []', tests: {}, scope: 'project', project_id: 'shop' });

  const suggestion = { rule_id: 'keep-ctl', from: 'Service', to: 'Controller', kind: 'forbid' as const, severity: 'warning' as const,
    message: 'm', basis: { direction_kept: 'Controller → Service', base_edges: 4 } };
  const current = [{ rule_id: 'no-repo', from: 'Controller', to: 'Repository', kind: 'forbid' as const, severity: 'error' as const,
    message: 'x', version: 3 }];
  const next = withSuggestion(current, suggestion);
  assert.deepEqual(next.map((rule) => rule.rule_id), ['no-repo', 'keep-ctl']);
  assert.ok(next.every((rule) => !('basis' in rule) && !('version' in rule)), 'only the documented rule fields travel');
  assert.equal(withSuggestion(next, suggestion).length, 2, 'saving twice adds nothing');
});

test('branch dropdowns choose each side', async () => {
  const { branchOption, fallbackBaseline, gatePath: path, outcomeView: view } = await import('../src/utils/releaseGate');
  // A full SHA stays a commit; anything else that is a valid branch name is sent as a branch.
  assert.equal(path('shop', { candidate: 'feature/x', environment: 'production', baseline: 'main' }),
    '/api/release/projects/shop/gate?candidate_branch=feature%2Fx&environment=production&baseline_branch=main');
  assert.equal(path('shop', { candidate: SHA, environment: 'production', baseline: 'main' }),
    `/api/release/projects/shop/gate?candidate=${SHA}&environment=production&baseline_branch=main`);
  assert.throws(() => path('shop', { candidate: 'a..b', environment: 'production' }), /branch/i);

  const indexed = { name: 'main', commit: 'a'.repeat(40), indexed_commit: 'a'.repeat(40), indexed: true, is_default: true };
  const pending = { name: 'feature/x', commit: 'e'.repeat(40), indexed_commit: 'b'.repeat(40), indexed: false, is_default: false };
  const gone = { name: 'old', commit: null, indexed_commit: 'c'.repeat(40), indexed: true, is_default: false };
  assert.deepEqual(branchOption(indexed), { value: 'main', label: 'main · aaaaaaaaaaaa · default · indexed', detail: 'aaaaaaaaaaaa · default · indexed' });
  assert.deepEqual(branchOption(pending), { value: 'feature/x', label: 'feature/x · eeeeeeeeeeee · will be indexed', detail: 'eeeeeeeeeeee · will be indexed' });
  assert.deepEqual(branchOption(gone), { value: 'old', label: 'old · cccccccccccc · indexed (not on the remote)', detail: 'cccccccccccc · indexed (not on the remote)' });

  // With nothing deployed or recorded, the default branch becomes the baseline.
  const list = { source: 'remote' as const, truncated: false, reason: '', branches: [pending, indexed] };
  assert.equal(fallbackBaseline({ outcome: 'incomplete', reason: 'baseline_unknown' }, list), 'main');
  assert.equal(fallbackBaseline({ outcome: 'incomplete', reason: 'baseline_ambiguous' }, list), null);
  assert.equal(fallbackBaseline({ outcome: 'incomplete', reason: 'baseline_unknown' }, { ...list, branches: [pending] }), null);

  assert.match(view({ outcome: 'incomplete', reason: 'branch_indexing' }).detail, /indexing/i);
  assert.match(view({ outcome: 'incomplete', reason: 'branch_unknown' }).detail, /branch/i);
});

test('a branch from an indexed-only list reads as indexed, not as missing from the remote', async () => {
  const { branchOption } = await import('../src/utils/releaseGate');
  const row = { name: 'develop', commit: null, indexed_commit: 'd'.repeat(40), indexed: true, is_default: false };
  // Without a Git source (or token, or reachable remote) there is no remote to compare with.
  assert.equal(branchOption(row, 'indexed_only').label, 'develop · dddddddddddd · indexed');
  // With the remote listed, a branch only the index knows is gone from the remote.
  assert.equal(branchOption(row, 'remote').label, 'develop · dddddddddddd · indexed (not on the remote)');
  assert.equal(branchOption(row).label, 'develop · dddddddddddd · indexed (not on the remote)');
});

test('asks or fetches by picker state', async () => {
  const { fetchModeFor, gatePath: path, branchesToFetch, needsGitSource, replacementReady, outcomeView: view } = await import('../src/utils/releaseGate');
  // Clause 13: on the latest revision the read fetches; on an older one it asks first.
  assert.equal(fetchModeFor('latest'), 'auto');
  assert.equal(fetchModeFor('rev_' + '1'.repeat(32)), 'ask');
  assert.equal(path('shop', { candidate: 'release/5.6.1', environment: 'production', baseline: 'main' }, 'ask'),
    '/api/release/projects/shop/gate?candidate_branch=release%2F5.6.1&environment=production&baseline_branch=main&fetch_branches=ask');
  assert.ok(!path('shop', { candidate: 'release/5.6.1', environment: 'production' }, 'auto').includes('fetch_branches'));

  // Clause 16: the branches to fetch are the sides named by branch, never by commit.
  assert.deepEqual(branchesToFetch({ candidate: 'release/5.6.1', baseline: 'main' }), ['release/5.6.1', 'main']);
  assert.deepEqual(branchesToFetch({ candidate: SHA, baseline: 'main' }), ['main']);
  assert.deepEqual(branchesToFetch({ candidate: 'main', baseline: '' }), ['main']);

  // Clause 18: an unknown branch with no Git source offers to connect one.
  assert.equal(needsGitSource({ outcome: 'incomplete', reason: 'branch_unknown', git_source: false }), true);
  assert.equal(needsGitSource({ outcome: 'incomplete', reason: 'branch_unknown' }), false);

  // Clause 17: the picked revision is removed only once the new candidate is indexed and compared.
  const ready = { outcome: 'conditional', reason: 'awaiting_acceptance', candidate: { commit_sha: SHA, revision_id: 'rev_new' } } as any;
  assert.equal(replacementReady(ready), true);
  assert.equal(replacementReady({ ...ready, outcome: 'incomplete', reason: 'branch_indexing' }), false);
  assert.equal(replacementReady({ ...ready, outcome: 'incomplete', reason: 'check_running' }), true, 'indexed is enough; the check may run');
  assert.equal(replacementReady({ ...ready, candidate: { commit_sha: SHA, revision_id: null } }), false);

  assert.match(view({ outcome: 'incomplete', reason: 'branch_not_indexed' }).detail, /not indexed/i);
  assert.doesNotMatch(view({ outcome: 'incomplete', reason: 'branch_unknown' }).detail, /repository does not have/);
});

test('front-end findings and checks read as "front end"', () => {
  assert.equal(categoryLabel('frontend'), 'front end');
  assert.equal(categoryLabel('static_rules'), 'static rules');
});

test('opening a branch picker lists every branch, whatever the field holds', async () => {
  const { mountView } = await import('./viewHarness');
  const options = ['main', 'feature/a', 'feature/b'].map((value) => ({ value, label: `${value} · ${'c'.repeat(12)} · indexed`, detail: '' }));
  const names = (view: any) => view.state.shown.value.map((option: any) => option.value);
  // The candidate is prefilled with a commit and the baseline with a branch; neither may hide the others.
  for (const modelValue of [SHA, 'main', '']) {
    const view = mountView('components/release/BranchPicker.vue', { props: { modelValue, label: 'Candidate', options } });
    view.state.show();
    assert.deepEqual(names(view), ['main', 'feature/a', 'feature/b']);
  }
  // Typing narrows the list, choosing sends the branch, and reopening lists everything again.
  const view = mountView('components/release/BranchPicker.vue', { props: { modelValue: 'main', label: 'Baseline', options } });
  view.state.show();
  view.state.onInput({ target: { value: 'FEATURE' } });
  view.props.modelValue = 'FEATURE';
  assert.deepEqual(names(view), ['feature/a', 'feature/b']);
  view.state.choose(view.state.shown.value[1]);
  assert.deepEqual(view.emitted.at(-1), ['update:modelValue', ['feature/b']]);
  view.props.modelValue = 'feature/b';
  assert.equal(view.state.open.value, false);
  view.state.show();
  assert.equal(names(view).length, 3);
  assert.equal(view.state.active.value, 2);
});
