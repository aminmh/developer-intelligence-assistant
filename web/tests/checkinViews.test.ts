import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';
import { parse, compileScript } from '@vue/compiler-sfc';
import { transformSync } from 'esbuild';
import { nextTick, reactive } from 'vue';

// Plan T9–T10: .archcore/check-in-calendar/check-in-calendar-mvp.plan.md
// Runs the real compiled <script setup> of each view with makeRequest replaced; Vue refs, computeds and
// watchers stay real. Relative imports resolve from the component's own folder.
type Request = { url: string; init?: RequestInit };
type Reply = (request: Request) => Response | Promise<Response>;
const reply = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status });

function mountSetup(component: string, props: Record<string, unknown>, respond: Reply) {
  const filename = fileURLToPath(new URL(`../src/components/checkins/${component}`, import.meta.url));
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: `${component}-test` }).content;
  const code = transformSync(script, { loader: 'ts', format: 'cjs' }).code;
  const componentRequire = createRequire(filename);
  const requests: Request[] = [];
  const emitted: [string, unknown[]][] = [];
  const module = { exports: {} as any };
  runInNewContext(code, {
    module, exports: module.exports, URLSearchParams, console, Date, Intl, setTimeout, clearTimeout,
    require: (name: string) => {
      if (name.endsWith('/ui/makeRequest')) {
        return { makeRequest: async (url: string, init?: RequestInit) => { requests.push({ url, init }); return respond({ url, init }); } };
      }
      if (name.endsWith('.vue')) return { default: {} };
      return componentRequire(name);
    },
  });
  const reactiveProps = reactive({ ...props });
  const state = module.exports.default.setup(reactiveProps, { expose: () => {}, emit: (event: string, ...args: unknown[]) => emitted.push([event, args]) });
  const settle = async () => { for (let i = 0; i < 10; i++) { await new Promise((resolve) => setImmediate(resolve)); await nextTick(); } };
  return { state, props: reactiveProps, requests, emitted, settle };
}

const NOW = '2026-12-09T10:00:00Z';
const CHECK_INS = [
  { id: 'ci_wed', title: 'TypeError: charge', status: 'open', severity: 'high', due_at: '2026-12-09T23:59:59+00:00', owner_sub: 'alice' },
  { id: 'ci_late', title: 'KeyError: cart', status: 'in_progress', severity: 'medium', due_at: '2026-12-02T23:59:59+00:00', owner_sub: 'bob' },
  { id: 'ci_done', title: 'ValueError: price', status: 'resolved', severity: 'low', due_at: '2026-12-08T23:59:59+00:00', owner_sub: 'alice' },
  { id: 'ci_next', title: 'Timeout: sync', status: 'open', severity: 'low', due_at: '2026-12-16T23:59:59+00:00', owner_sub: null },
];

test('calendar lays the week out by due day', async () => {
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: CHECK_INS }));
  await view.settle();
  const url = new URL(view.requests[0].url, 'http://web');
  assert.equal(url.pathname, '/api/runtime/projects/pizza/checkins');
  assert.equal(url.searchParams.get('limit'), '500');
  const week = view.state.week.value;
  assert.deepEqual(week.days.map((d: any) => d.key)[0], '2026-12-07');
  assert.deepEqual(week.days.find((d: any) => d.key === '2026-12-09').items.map((c: any) => c.id), ['ci_wed']);
  assert.deepEqual(week.overdue.map((c: any) => c.id), ['ci_late']);
  // The default "active" filter hides resolved and dismissed check-ins.
  assert.equal(week.days.some((d: any) => d.items.some((c: any) => c.id === 'ci_done')), false);
  assert.deepEqual(view.state.list.value.map((c: any) => c.id), ['ci_late', 'ci_wed', 'ci_next']);
  assert.equal(view.state.overdueCount.value, 1);
});

test('calendar moves between weeks and filters by status and owner', async () => {
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: CHECK_INS }));
  await view.settle();
  view.state.showWeek(1); await nextTick();
  assert.deepEqual(view.state.week.value.days.find((d: any) => d.key === '2026-12-16').items.map((c: any) => c.id), ['ci_next']);
  view.state.showWeek(0); await nextTick();
  assert.equal(view.state.week.value.days[0].key, '2026-12-07');
  view.state.statusFilter.value = 'all'; await nextTick();
  assert.deepEqual(view.state.list.value.map((c: any) => c.id), ['ci_late', 'ci_done', 'ci_wed', 'ci_next']);
  view.state.statusFilter.value = 'resolved'; await nextTick();
  assert.deepEqual(view.state.list.value.map((c: any) => c.id), ['ci_done']);
  view.state.mineOnly.value = true; await view.settle();
  assert.equal(new URL(view.requests.at(-1)!.url, 'http://web').searchParams.get('owner'), 'mine');
});

test('calendar reports an unavailable API and reloads when the project changes', async () => {
  let fail = true;
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW },
    () => fail ? reply({ detail: 'Project access denied.' }, 403) : reply({ check_ins: [] }));
  await view.settle();
  assert.equal(view.state.error.value, 'Project access denied.');
  assert.deepEqual(view.state.list.value, []);
  fail = false;
  view.props.projectId = 'other'; await view.settle();
  assert.equal(view.state.error.value, '');
  assert.equal(new URL(view.requests.at(-1)!.url, 'http://web').pathname, '/api/runtime/projects/other/checkins');
});

const DETAIL = {
  check_in: { ...CHECK_INS[0], project_id: 'pizza', source: 'sentry', kind: 'reactive', reopen_count: 0, done_at: null,
    evidence: { issue_id: '42', exception_type: 'TypeError', count: 17, last_seen: '2026-12-08T09:00:00Z',
      permalink: 'https://sentry.io/organizations/acme/issues/42/', symbol_id: 'App\\PaymentService::charge' } },
  activity: [{ actor: 'sentry', action: 'created', from_status: null, to_status: 'open', reason: null, note: null, created_at: '2026-12-08T09:05:00Z' }],
};

function detailView(transition: (body: any) => Response) {
  const bodies: any[] = [];
  const view = mountSetup('CheckInDetail.vue', { projectId: 'pizza', checkInId: 'ci_wed', now: NOW }, ({ url, init }) => {
    if (url.endsWith('/transition')) { const body = JSON.parse(String(init?.body)); bodies.push(body); return transition(body); }
    return reply(DETAIL);
  });
  return { ...view, bodies };
}

test('detail dismisses with a reason and reports refusals', async () => {
  let refuse = false;
  const view = detailView((body) => refuse
    ? reply({ detail: 'A check-in cannot move from dismissed to in_progress.' }, 409)
    : reply({ check_in: { ...DETAIL.check_in, status: body.status, dismiss_reason: body.reason } }));
  await view.settle();
  assert.equal(new URL(view.requests[0].url, 'http://web').pathname, '/api/runtime/projects/pizza/checkins/ci_wed');
  assert.equal(view.state.checkIn.value.evidence.issue_id, '42');
  assert.deepEqual(Array.from(view.state.actions.value, (a: any) => a.status), ['in_progress', 'awaiting_verification']);
  view.state.dismissReason.value = 'noise';
  view.state.dismissNote.value = 'flaky upstream';
  await view.state.dismiss(); await view.settle();
  assert.deepEqual(view.bodies[0], { status: 'dismissed', reason: 'noise', note: 'flaky upstream' });
  assert.equal(view.state.checkIn.value.status, 'dismissed');
  assert.deepEqual(view.emitted.find(([event]) => event === 'updated')?.[1][0].status, 'dismissed');
  assert.deepEqual(Array.from(view.state.actions.value, (a: any) => a.status), ['open']);
  refuse = true;
  await view.state.move('in_progress'); await view.settle();
  assert.equal(view.state.error.value, 'A check-in cannot move from dismissed to in_progress.');
  assert.equal(view.state.checkIn.value.status, 'dismissed', 'a refused move changes nothing on screen');
});

test('detail marks done, snoozes to a chosen day and never offers resolve', async () => {
  const view = detailView((body) => reply({ check_in: { ...DETAIL.check_in, status: body.status } }));
  await view.settle();
  await view.state.move('awaiting_verification'); await view.settle();
  assert.deepEqual(view.bodies[0], { status: 'awaiting_verification' });
  assert.equal(view.state.actions.value.some((a: any) => a.status === 'resolved'), false);
  view.state.snoozeDate.value = '2026-12-14';
  await view.state.snooze(); await view.settle();
  assert.deepEqual(view.bodies[1], { status: 'snoozed', snooze_until: '2026-12-14T00:00:00Z' });
  assert.equal(view.state.snoozeMin.value, '2026-12-10');
});

test('detail links only http(s) Sentry permalinks', async () => {
  const view = detailView(() => reply({}));
  await view.settle();
  assert.equal(view.state.permalink.value, 'https://sentry.io/organizations/acme/issues/42/');
  view.state.checkIn.value = { ...view.state.checkIn.value, evidence: { permalink: 'javascript:alert(1)' } };
  assert.equal(view.state.permalink.value, '');
});

test('calendar takes a moved check-in from the detail panel', async () => {
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: CHECK_INS }));
  await view.settle();
  view.state.replace({ ...CHECK_INS[0], status: 'dismissed' });
  await nextTick();
  assert.equal(view.state.list.value.some((c: any) => c.id === 'ci_wed'), false, 'dismissed items leave the active view');
});

test('calendar selects a check-in for the detail panel', async () => {
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: CHECK_INS }));
  await view.settle();
  view.state.select('ci_wed');
  assert.equal(view.state.selectedId.value, 'ci_wed');
  view.state.select('ci_wed');
  assert.equal(view.state.selectedId.value, '', 'selecting the open item again closes the panel');
});

const HYPOTHESIS = { label: 'hypothesis', root_cause: 'The gateway returns null for declined cards.', confidence: 'medium',
  suggested_fix: 'Check the gateway result.', steps: ['Reproduce with a declined card'], evidence_refs: ['issue', 'frame:0'],
  model: 'gpt-6.1-terra', provider: 'remote', created_at: '2026-12-09T09:00:00Z', rating: null, rated_by: null };

test('detail asks for an analysis and rates it', async () => {
  let consent = false;
  const sent: { method: string; url: string; body?: any }[] = [];
  const view = mountSetup('CheckInDetail.vue', { projectId: 'pizza', checkInId: 'ci_wed', now: NOW }, ({ url, init }) => {
    const method = init?.method || 'GET';
    sent.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.endsWith('/analysis/rating')) return reply({ analysis: { ...HYPOTHESIS, rating: 'helpful', rated_by: 'alice' } });
    if (url.endsWith('/analysis') && method === 'POST') {
      return consent ? reply({ analysis: HYPOTHESIS })
        : reply({ detail: 'Remote source access is off for this project.' }, 409);
    }
    if (url.endsWith('/analysis')) return reply({ analysis: null });
    return reply(DETAIL);
  });
  await view.settle();
  assert.equal(view.state.analysis.value, null);
  assert.equal(view.state.canAnalyze.value, true);
  await view.state.runAnalysis(); await view.settle();
  assert.equal(view.state.analysisError.value, 'Remote source access is off for this project.');
  assert.equal(view.state.analysis.value, null);
  consent = true;
  await view.state.runAnalysis(); await view.settle();
  assert.equal(view.state.analysisError.value, '');
  assert.equal(view.state.analysis.value.root_cause, HYPOTHESIS.root_cause);
  assert.deepEqual(Array.from(view.state.evidenceLabels.value), ['Sentry issue summary', 'Frame 1']);
  await view.state.rate('helpful'); await view.settle();
  assert.equal(view.state.analysis.value.rating, 'helpful');
  assert.deepEqual(sent.find((s) => s.url.endsWith('/rating'))!.body, { rating: 'helpful' });
  assert.equal(sent.filter((s) => s.method === 'POST' && s.url.endsWith('/analysis')).length, 2);
});

test('detail offers analysis only for Sentry check-ins', async () => {
  const view = mountSetup('CheckInDetail.vue', { projectId: 'pizza', checkInId: 'ci_wed', now: NOW },
    ({ url }) => url.endsWith('/analysis') ? reply({ analysis: null })
      : reply({ ...DETAIL, check_in: { ...DETAIL.check_in, source: 'manual' } }));
  await view.settle();
  assert.equal(view.state.canAnalyze.value, false);
  assert.equal(view.state.activityText({ actor: 'alice', action: 'analyzed', to_status: null }), 'alice asked for an AI analysis');
});

// ---- Rules panel (plan T27-T28; .archcore/check-in-calendar/check-in-rules.spec.md) ----------------------------------
const RULE_A = 'id: new-sentry-issue\nname: New Sentry issue\nenabled: true\nwhen:\n  event: new_issue\n';
const RULE_B = 'id: slow\nname: Slow routes\nwhen: {event: route_p95_regression, min_increase_pct: 15}\n';
const RULES = [
  { id: 'new-sentry-issue', name: 'New Sentry issue', enabled: true, when: { event: 'new_issue' }, yaml: RULE_A, version: 0, is_default: true },
  { id: 'slow', name: 'Slow routes', enabled: true, when: { event: 'route_p95_regression' }, yaml: RULE_B, version: 2, is_default: false },
];

function rulesView(respond: (method: string, url: string, body: any) => Response) {
  const sent: { method: string; url: string; body?: any }[] = [];
  const view = mountSetup('CheckInRules.vue', { projectId: 'pizza' }, ({ url, init }) => {
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    sent.push({ method, url, body });
    return respond(method, url, body);
  });
  return { ...view, sent };
}

test('rules panel dry-runs and saves the edited list', async () => {
  let refuse = true;
  const view = rulesView((method, url, body) => {
    if (url.endsWith('/rules/dry-run')) return reply({ checked: 3, matches: [{ issue_id: '42', action: 'create' }], rule: { id: 'x' } });
    if (url.endsWith('/rules') && method === 'PUT') {
      return refuse ? reply({ detail: 'when.event must be one of new_issue, issue_regression, route_p95_regression; got \'nope\'.' }, 400)
        : reply({ rules: body.rules.map((yaml: string, index: number) => ({ ...RULES[index % 2], yaml })) });
    }
    if (url.endsWith('/rules')) return reply({ rules: RULES });
    if (url.endsWith('/owner-map')) return reply({ owner_map: {} });
    return reply({ members: [] });
  });
  await view.settle();
  assert.deepEqual(Array.from(view.state.drafts.value), [RULE_A, RULE_B]);
  assert.equal(view.state.usingTemplates.value, false, 'one saved rule means the project has its own list');
  view.state.selected.value = 0;
  view.state.drafts.value[0] = RULE_A.replace('new_issue', 'nope');
  assert.equal(view.state.dirty.value, true);
  await view.state.tryRule(0); await view.settle();
  assert.deepEqual(view.sent.find((s) => s.url.endsWith('/dry-run'))!.body, { rule: RULE_A.replace('new_issue', 'nope') });
  assert.equal(view.state.dryRun.value.matches.length, 1);
  view.state.move(1, -1);
  assert.deepEqual(Array.from(view.state.drafts.value).map((t: string) => t.split('\n')[0]), ['id: slow', 'id: new-sentry-issue']);
  view.state.setEnabled(0, false);
  assert.match(view.state.drafts.value[0], /^enabled: false$/m);
  view.state.setEnabled(1, false);
  assert.match(view.state.drafts.value[1], /^enabled: false$/m);
  assert.doesNotMatch(view.state.drafts.value[1], /enabled: true/);
  await view.state.save(); await view.settle();
  assert.match(view.state.error.value, /nope/);
  assert.equal(view.state.dirty.value, true, 'a refused save keeps the edits');
  refuse = false;
  view.state.drafts.value[1] = RULE_A;
  await view.state.save(); await view.settle();
  const saved = view.sent.filter((s) => s.method === 'PUT' && s.url.endsWith('/rules')).at(-1)!;
  assert.deepEqual(saved.body.rules.map((t: string) => t.split('\n')[0]), ['id: slow', 'id: new-sentry-issue']);
  assert.equal(view.state.error.value, '');
  assert.equal(view.state.dirty.value, false);
});

test('rules panel adds from a template and removes rules', async () => {
  const view = rulesView((_method, url) => url.endsWith('/rules') ? reply({ rules: RULES.map((r) => ({ ...r, is_default: true })) })
    : url.endsWith('/owner-map') ? reply({ owner_map: {} }) : reply({ members: [] }));
  await view.settle();
  assert.equal(view.state.usingTemplates.value, true);
  view.state.addRule('issue_regression');
  assert.equal(view.state.drafts.value.length, 3);
  assert.match(view.state.drafts.value[2], /event: issue_regression/);
  assert.equal(view.state.selected.value, 2);
  view.state.removeRule(0);
  assert.equal(view.state.drafts.value.length, 2);
  assert.equal(view.state.selected.value, 1);
});

test('rules panel labels, adds and explains source-event rules', async () => {
  const view = rulesView((_method, url) => url.endsWith('/rules') ? reply({ rules: RULES })
    : url.endsWith('/owner-map') ? reply({ owner_map: {} }) : reply({ members: [] }));
  await view.settle();
  for (const [event, label] of [['ci_failed', 'Failed CI run'], ['stale_pull_request', 'Stale pull request'],
    ['dependabot_alert', 'Dependabot alert'], ['custom_event', 'Custom event']]) {
    view.state.addRule(event);
    const last = view.state.drafts.value.length - 1;
    assert.match(view.state.drafts.value[last], new RegExp(`event: ${event}`), `${event} has its own template`);
    assert.equal(view.state.summaries.value[last].event, label);
  }
  const before = view.sent.length;
  await view.state.tryRule(view.state.drafts.value.length - 1); await view.settle();
  assert.equal(view.sent.length, before, 'a source-event rule is not dry-run against Sentry issues');
  assert.match(view.state.notice.value, /as they arrive/);
});

test('owner map editor saves handles for members', async () => {
  let membersAllowed = true;
  const view = rulesView((method, url, body) => {
    if (url.endsWith('/owner-map') && method === 'PUT') {
      return reply({ owner_map: Object.fromEntries(Object.entries(body.owner_map).map(([k, v]) => [k.toLowerCase(), v])) });
    }
    if (url.endsWith('/owner-map')) return reply({ owner_map: { '@payments': 'sub-pay' } });
    if (url.endsWith('/members')) return membersAllowed ? reply({ members: [{ subject: 'sub-pay', role: 'member' }, { subject: 'sub-lead', role: 'admin' }] })
      : reply({ error: 'Project admin access required.' }, 403);
    return reply({ rules: RULES });
  });
  await view.settle();
  assert.equal(new URL(view.sent.find((s) => s.url.endsWith('/members'))!.url, 'http://web').pathname, '/api/auth/projects/pizza/members');
  assert.deepEqual(Array.from(view.state.members.value), ['sub-pay', 'sub-lead']);
  assert.deepEqual(Array.from(view.state.ownerRows.value, (r: any) => [r.handle, r.sub]), [['@payments', 'sub-pay']]);
  assert.equal(view.state.ownersDirty.value, false);
  view.state.addOwner();
  view.state.ownerRows.value[1].handle = '@Web-Team';
  await view.state.saveOwnerMap(); await view.settle();
  assert.match(view.state.ownerError.value, /member/, 'a row without a member is refused before saving');
  view.state.ownerRows.value[1].sub = 'sub-lead';
  await view.state.saveOwnerMap(); await view.settle();
  const put = view.sent.filter((s) => s.method === 'PUT' && s.url.endsWith('/owner-map')).at(-1)!;
  assert.deepEqual(put.body, { owner_map: { '@payments': 'sub-pay', '@Web-Team': 'sub-lead' } });
  assert.deepEqual(Array.from(view.state.ownerRows.value, (r: any) => r.handle), ['@payments', '@web-team']);
  assert.equal(view.state.ownersDirty.value, false);
  view.state.removeOwner(0);
  assert.equal(view.state.ownersDirty.value, true);
  membersAllowed = false;
  view.props.projectId = 'other'; await view.settle();
  assert.deepEqual(Array.from(view.state.members.value), [], 'without admin access members are typed, not listed');
});

// ---- event tokens and the calendar feed (plan T39-T40) ---------------------------------------------------------------
test('rules panel issues an event token once and revokes it', async () => {
  let tokens = [{ token_id: 'a'.repeat(24), name: 'Old script', issued_by: 'Alice', last_used_at: null }];
  const view = rulesView((method, url, body) => {
    if (url.endsWith('/event-tokens') && method === 'POST') {
      const row = { token_id: 'b'.repeat(24), name: body.name, issued_by: 'Alice', last_used_at: null };
      tokens = [...tokens, row];
      return reply({ token: `evt_${'b'.repeat(24)}.${'c'.repeat(43)}`, row }, 201);
    }
    if (url.includes('/event-tokens/') && method === 'DELETE') {
      tokens = tokens.filter((t) => !url.endsWith(t.token_id));
      return reply({ revoked: true });
    }
    if (url.endsWith('/event-tokens')) return reply({ tokens });
    if (url.endsWith('/rules')) return reply({ rules: RULES });
    if (url.endsWith('/owner-map')) return reply({ owner_map: {} });
    return reply({ members: [] });
  });
  await view.settle();
  assert.equal(view.state.canManageTokens.value, true);
  assert.deepEqual(Array.from(view.state.eventTokens.value, (t: any) => t.name), ['Old script']);
  view.state.newTokenName.value = 'Backup job';
  await view.state.issueEventToken(); await view.settle();
  assert.equal(view.state.issuedToken.value, `evt_${'b'.repeat(24)}.${'c'.repeat(43)}`);
  assert.match(view.state.curlExample.value, /Authorization: Bearer evt_b+\.c+/);
  assert.match(view.state.curlExample.value, /\/api\/checkin-events\/projects\/pizza/);
  assert.deepEqual(Array.from(view.state.eventTokens.value, (t: any) => t.name), ['Old script', 'Backup job']);
  view.state.dismissIssuedToken();
  assert.equal(view.state.issuedToken.value, '', 'the token text is gone once dismissed');
  await view.state.revokeEventToken('a'.repeat(24)); await view.settle();
  assert.deepEqual(Array.from(view.state.eventTokens.value, (t: any) => t.name), ['Backup job']);
});

test('rules panel hides event tokens from people who cannot manage them', async () => {
  const view = rulesView((_method, url) => url.endsWith('/event-tokens') ? reply({ detail: 'Operator access is required.' }, 403)
    : url.endsWith('/rules') ? reply({ rules: RULES }) : url.endsWith('/owner-map') ? reply({ owner_map: {} }) : reply({ members: [] }));
  await view.settle();
  assert.equal(view.state.canManageTokens.value, false);
});

test('calendar card creates and revokes the feed address', async () => {
  let feed: any = { created_at: '2026-12-01T09:00:00Z', last_used_at: null };
  const sent: string[] = [];
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, ({ url, init }) => {
    const method = init?.method || 'GET';
    sent.push(`${method} ${url}`);
    if (url === '/api/checkins/feed-token' && method === 'POST') {
      feed = { created_at: '2026-12-05T09:00:00Z', last_used_at: null };
      return reply({ token: `cal_${'c'.repeat(24)}.${'d'.repeat(43)}`, created_at: feed.created_at,
        path: `/api/checkin-feed/cal_${'c'.repeat(24)}.${'d'.repeat(43)}.ics` }, 201);
    }
    if (url === '/api/checkins/feed-token' && method === 'DELETE') { feed = null; return reply({ revoked: true }); }
    if (url === '/api/checkins/feed-token') return reply({ feed });
    return reply({ check_ins: CHECK_INS });
  });
  await view.settle();
  assert.equal(view.state.feed.value.created_at, '2026-12-01T09:00:00Z');
  assert.equal(view.state.feedUrl.value, '', 'an existing address is never shown again');
  await view.state.createFeed(); await view.settle();
  assert.match(view.state.feedUrl.value, /\/api\/checkin-feed\/cal_c+\.d+\.ics$/);
  assert.equal(view.state.feed.value.created_at, '2026-12-05T09:00:00Z');
  await view.state.revokeFeed(); await view.settle();
  assert.equal(view.state.feed.value, null);
  assert.equal(view.state.feedUrl.value, '');
  assert.deepEqual(sent.filter((s) => s.includes('feed-token')), [
    'GET /api/checkins/feed-token', 'POST /api/checkins/feed-token', 'DELETE /api/checkins/feed-token']);
});

// ---- digest settings, held check-ins and rule stats (plan T46) -------------------------------------------------------
test('digest settings save the address, hour and weekly budget', async () => {
  const sent: { method: string; url: string; body?: any }[] = [];
  let subscription: any = null;
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, ({ url, init }) => {
    const method = init?.method || 'GET';
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    sent.push({ method, url, body });
    if (url === '/api/checkins/digest' && method === 'PUT') {
      if (!String(body.email).includes('@')) return reply({ detail: 'Give one e-mail address for the digest.' }, 400);
      subscription = { email: body.email, hour_utc: body.hour_utc, last_sent_at: null };
      return reply({ subscription, weekly_budget: body.weekly_budget, smtp_configured: false });
    }
    if (url === '/api/checkins/digest' && method === 'DELETE') { subscription = null; return reply({ unsubscribed: true }); }
    if (url === '/api/checkins/digest') return reply({ subscription, weekly_budget: 10, smtp_configured: false });
    if (url === '/api/checkins/digest/preview') return reply({ subject: 'Check-ins: 1 overdue', text: 'Overdue (1)', count: 1 });
    if (url === '/api/checkins/feed-token') return reply({ feed: null });
    return reply({ check_ins: [...CHECK_INS, { id: 'ci_held', title: 'Held one', status: 'open', severity: 'low',
      due_at: '2026-12-10T23:59:59+00:00', held: true }] });
  });
  await view.settle();
  assert.deepEqual([view.state.digest.value, view.state.weeklyBudget.value, view.state.smtpConfigured.value], [null, 10, false]);
  assert.equal(view.state.heldCount.value, 1);
  assert.equal(view.state.week.value.days.some((d: any) => d.items.some((c: any) => c.id === 'ci_held')), false, 'held ones leave the week');
  assert.equal(view.state.list.value.some((c: any) => c.id === 'ci_held'), true, 'and stay in the list');
  view.state.digestEmail.value = 'nope';
  await view.state.saveDigest(); await view.settle();
  assert.match(view.state.digestError.value, /e-mail/);
  view.state.digestEmail.value = 'amin@example.com';
  view.state.digestHour.value = 6;
  view.state.weeklyBudget.value = 5;
  await view.state.saveDigest(); await view.settle();
  assert.deepEqual(sent.filter((s) => s.method === 'PUT').at(-1)!.body, { email: 'amin@example.com', hour_utc: 6, weekly_budget: 5 });
  assert.equal(view.state.digest.value.email, 'amin@example.com');
  assert.equal(view.state.digestError.value, '');
  await view.state.previewDigest(); await view.settle();
  assert.equal(view.state.digestPreview.value.text, 'Overdue (1)');
  await view.state.removeDigest(); await view.settle();
  assert.equal(view.state.digest.value, null);
});

test('rules panel shows each rule\'s stats and flags noisy rules', async () => {
  const view = rulesView((_method, url) => url.endsWith('/rules/stats')
    ? reply({ stats: [{ rule_id: 'slow', opened: 8, dismissed: 5, resolved: 1, open: 2, dismiss_rate: 0.62, median_hours_to_resolve: 30, needs_tuning: true }] })
    : url.endsWith('/rules') ? reply({ rules: RULES }) : url.endsWith('/owner-map') ? reply({ owner_map: {} })
      : url.endsWith('/event-tokens') ? reply({ tokens: [] }) : reply({ members: [] }));
  await view.settle();
  assert.equal(view.state.statsFor('slow').needs_tuning, true);
  assert.equal(view.state.statsFor('new-sentry-issue'), null);
  assert.equal(view.state.statsLabel('slow'), '8 opened · 62% dismissed · median fix 30 h');
});

// Improvement plan (.archcore/check-in-calendar/check-in-improvement-plan.spec.md).
const TASK = (overrides: Record<string, unknown> = {}) => ({
  task_id: `ipt_${'a'.repeat(32)}`, lineage_id: 'ipl_1', band: 'P0', score: 70, title: 'Stop the charge crash', why: 'It hits checkout.',
  steps: ['Reproduce'], evidence_ids: ['checkin:ci_wed', 'gate:acc_1'], suggested_owner: 'alice', owner_sub: null, effort: 'M',
  expected_outcome: 'Fewer errors', metric: 'active_checkins', origin: 'model', status: 'proposed', auto_closed: false,
  done_at: null, observed_until: null, outcome: null, outcome_before: null, outcome_after: null, links: [], ...overrides,
});
const PLAN_BODY = {
  plan: { plan_id: 'ipn_1', version: 2, period: { from: '2026-11-01T00:00:00+00:00', to: '2026-11-30T23:59:59+00:00' },
    created_at: '2026-12-01T09:00:00+00:00', model: 'm', summary: 'Errors at checkout.', themes: [], risks: ['Release freeze'],
    coverage: { checkins: { status: 'ok', count: 3 }, gate: { status: 'ok', count: 1 }, routes: { status: 'unavailable', count: 0 },
      sentry: { status: 'empty', count: 0 } }, trigger: 'manual' },
  tasks: [TASK(), TASK({ task_id: `ipt_${'b'.repeat(32)}`, band: 'P2', title: 'Tidy rules', evidence_ids: ['cq:1'], status: 'done',
    auto_closed: true, done_at: '2026-12-02T00:00:00+00:00', outcome: 'improved', outcome_before: { value: 4, unit: 'findings' },
    outcome_after: { value: 0, unit: 'findings' } })],
  evidence: [{ evidence_id: 'checkin:ci_wed', source: 'checkins', title: 'TypeError: charge', severity: 'high', score: 50, state: 'present' },
    { evidence_id: 'gate:acc_1', source: 'gate', title: 'Route differs', severity: 'high', score: 30, state: 'resolved' },
    { evidence_id: 'cq:1', source: 'code_quality', title: 'no-eval', severity: 'medium', score: 8, state: 'resolved' }],
  scorecard: [{ key: 'active_checkins', label: 'Active check-ins', direction: 'lower', baseline: 6, now: 2, delta: -4, better: true },
    { key: 'slow_routes', label: 'Slow routes', direction: 'lower', baseline: null, now: 1, delta: null, better: null },
    { key: 'reopen_rate', label: 'Reopen rate', direction: 'lower', baseline: 0.25, now: 0.5, delta: 0.25, better: false }],
  summary: { tasks: 2, tasks_done: 1, improved: 1, pending: 0, evidence_total: 3, evidence_resolved: 2, evidence_dismissed: 0,
    weighted_risk_change_pct: -38 },
  running: false, failed: null, settings: { weekly_refresh: true, auto_regenerate: false },
};

test('plan groups tasks by band, shows skipped sources, the scorecard and progress', async () => {
  const view = mountSetup('CheckInPlan.vue', { projectId: 'pizza' }, () => reply(PLAN_BODY));
  await view.settle();
  assert.equal(new URL(view.requests[0].url, 'http://web').pathname, '/api/runtime/projects/pizza/checkins/plan');
  assert.deepEqual([...view.state.bands.value.map((group: any) => group.name)], ['P0', 'P2']);
  assert.deepEqual([...view.state.skipped.value.map(([source]: [string]) => source)], ['routes', 'sentry']);
  assert.equal(view.state.resolvedShare.value, 67);
  const [active, slow, reopen] = PLAN_BODY.scorecard;
  assert.equal(view.state.delta(active), '-4');
  assert.equal(view.state.delta(slow), 'n/a');  // never a made-up change when one side is unknown
  assert.equal(view.state.number(reopen.key, reopen.now), '50%');
  assert.equal(view.state.outcomeValue(PLAN_BODY.tasks[1].outcome_before), '4 findings');
});

test('plan chips open check-ins, and done is never a move people can make', async () => {
  const view = mountSetup('CheckInPlan.vue', { projectId: 'pizza' }, () => reply(PLAN_BODY));
  await view.settle();
  view.state.open('checkin:ci_wed');
  view.state.open('gate:acc_1');
  assert.deepEqual(view.emitted.map(([event, args]) => [event, [...args]]), [['select', ['ci_wed']]]);
  for (const moves of Object.values(view.state.MOVES) as { value: string }[][]) {
    assert.equal(moves.some((move) => move.value === 'done'), false);
  }
});

test('writing a plan sends the chosen period and shows why it was refused', async () => {
  const replies = [reply({ plan: null, running: false, failed: null }),
    reply({ detail: 'This project does not allow sending its source code to the external model.' }, 409)];
  const view = mountSetup('CheckInPlan.vue', { projectId: 'pizza' }, () => replies.shift() ?? reply({}, 500));
  await view.settle();
  view.state.preset.value = 'custom';
  view.state.customFrom.value = '2026-11-01';
  view.state.customTo.value = '2026-11-30';
  await view.state.generate();
  const sent = view.requests.at(-1)!;
  assert.equal(sent.init?.method, 'POST');
  assert.deepEqual(JSON.parse(String(sent.init?.body)), { period_from: '2026-11-01', period_to: '2026-11-30' });
  assert.match(view.state.error.value, /does not allow sending its source code/);
  view.state.customTo.value = '';
  await view.state.generate();
  assert.equal(view.state.error.value, 'Choose the first and last day of the evidence period.');
});

test('moving a plan task updates it in place', async () => {
  const moved = TASK({ status: 'accepted' });
  const view = mountSetup('CheckInPlan.vue', { projectId: 'pizza' }, ({ init }) => reply(init?.method === 'PUT' ? { task: moved } : PLAN_BODY));
  await view.settle();
  await view.state.move(view.state.data.value.tasks[0], 'accepted');
  const sent = view.requests.at(-1)!;
  assert.equal(new URL(sent.url, 'http://web').pathname, `/api/runtime/projects/pizza/checkins/plan/tasks/ipt_${'a'.repeat(32)}`);
  assert.equal(view.state.data.value.tasks[0].status, 'accepted');
});
