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
    module, exports: module.exports, URLSearchParams, console, Date, Intl, setTimeout, clearTimeout, URL, Blob,
    get document() { return (globalThis as any).document; },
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
  assert.equal(url.searchParams.get('limit'), '1000');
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
  assert.ok(view.requests.some((r) => new URL(r.url, 'http://web').pathname === '/api/runtime/projects/other/checkins'));
  assert.ok(view.requests.some((r) => new URL(r.url, 'http://web').pathname === '/api/runtime/projects/other/checkins/backlog'));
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
  view.state.items.value[0].text = RULE_A.replace('new_issue', 'nope');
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
  view.state.items.value[1].text = RULE_A;
  await view.state.save(); await view.settle();
  const saved = view.sent.filter((s) => s.method === 'PUT' && s.url.endsWith('/rules')).at(-1)!;
  // Saving the YAML keeps the saved order; the move is saved on its own with "Save order".
  assert.deepEqual(saved.body.rules.map((t: string) => t.split('\n')[0]), ['id: new-sentry-issue', 'id: slow']);
  assert.equal(view.state.error.value, '');
  assert.equal(view.state.dirty.value, false);
  await view.state.saveOrder(); await view.settle();
  const reordered = view.sent.filter((s) => s.method === 'PUT' && s.url.endsWith('/rules')).at(-1)!;
  assert.deepEqual(reordered.body.rules.map((t: string) => t.split('\n')[0]), ['id: slow', 'id: new-sentry-issue']);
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

// Sentry backlog and held check-ins on the week (.archcore/check-in-calendar/check-in-rules.spec.md 23-26).
test('calendar offers to move the untouched backlog to the plan and sends the confirmed count', async () => {
  let backlogCount = 2;
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, ({ url, init }) => {
    if (url.endsWith('/backlog/release')) {
      const expected = JSON.parse(String(init?.body)).expected;
      if (expected !== backlogCount) return reply({ detail: 'The backlog now holds 3 check-ins, not 2.' }, 409);
      backlogCount = 0;
      return reply({ removed: expected, count: 0 });
    }
    if (url.endsWith('/backlog')) return reply({ cutoff: '2026-12-06T09:17:00Z', count: backlogCount, sample: [] });
    return reply({ check_ins: CHECK_INS });
  });
  await view.settle();
  assert.equal(view.state.backlog.value.count, 2);
  backlogCount = 3;  // someone else's sync added one since the page loaded
  await view.state.moveBacklog();
  assert.match(view.state.backlogError.value, /now holds 3/);
  assert.equal(view.state.backlog.value.count, 3);  // reloaded, so the next confirmation names the real count
  await view.state.moveBacklog();
  assert.equal(view.state.backlog.value.count, 0);
  assert.match(view.state.backlogNotice.value, /3 backlog check-ins left the calendar/);
});

test('the week marks the days held check-ins arrived and opens them in the list', async () => {
  const held = [{ id: 'ci_h1', title: 'Held A', status: 'open', severity: 'low', due_at: '2026-12-14T23:59:59+00:00',
    held: true, created_at: '2026-12-08T09:00:00+00:00' },
  { id: 'ci_h2', title: 'Held B', status: 'open', severity: 'low', due_at: '2026-12-15T23:59:59+00:00',
    held: true, created_at: '2026-12-08T10:00:00+00:00' }];
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: [...CHECK_INS, ...held] }));
  await view.settle();
  assert.equal(new URL(view.requests[0].url, 'http://web').searchParams.get('limit'), '1000');
  assert.equal(view.state.heldByDay.value.get('2026-12-08'), 2);
  view.state.showHeld();
  assert.equal(view.state.view.value, 'list');
  assert.deepEqual([...view.state.list.value.map((item: any) => item.id)], ['ci_h1', 'ci_h2']);
});

test('a folded day opens from anywhere on its strip, and an empty day stays shut', async () => {
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: CHECK_INS }));
  await view.settle();
  assert.equal(view.state.openDay.value, '2026-12-09');  // today
  const day = (key: string) => view.state.week.value.days.find((d: any) => d.key === key);
  view.state.pickDay(day('2026-12-12'));  // nothing due
  assert.equal(view.state.openDay.value, '2026-12-09');
  view.state.showWeek(1); await nextTick();
  view.state.pickDay(day('2026-12-16'));
  assert.equal(view.state.openDay.value, '2026-12-16');
});

// Plan, exports and roadmap (.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md).
const SUMMARY = { total: 14, closed: 3, sentry: { issues: 12, events: 140_250, closed: 2, url: 'https://acme.sentry.io/issues/?query=issue.id%3A%5B1%2C2%5D' },
  others: [{ source: 'code_quality', label: 'code-quality finding', count: 2, closed: 1 }] };
const PLAN_TASK = (overrides: Record<string, unknown> = {}) => ({
  task_id: `ipt_${'a'.repeat(32)}`, lineage_id: 'ipl_1', band: 'P0', score: 70, title: 'Fix the Doctrine errors', why: 'Biggest share.',
  steps: ['Reproduce', 'Fix'], evidence_ids: ['checkin:ci_1'], suggested_owner: 'alice', owner_sub: null, effort: 'M',
  expected_outcome: 'Errors stop', metric: 'active_checkins', origin: 'model', status: 'proposed', auto_closed: false, done_at: null,
  observed_until: null, outcome: null, outcome_before: null, outcome_after: null, links: [], evidence_summary: SUMMARY, ...overrides,
});
const PLAN = {
  plan: { plan_id: 'ipn_1', version: 2, period: { from: '2026-12-01T00:00:00Z', to: '2026-12-07T00:00:00Z' }, created_at: '2026-12-07T07:00:00Z',
    model: 'm', summary: 'Flooded with Doctrine errors.', themes: ['Doctrine'], risks: [], coverage: {}, trigger: 'manual' },
  tasks: [PLAN_TASK(), PLAN_TASK({ task_id: `ipt_${'b'.repeat(32)}`, band: 'P2', title: 'Translations' }),
    PLAN_TASK({ task_id: `ipt_${'c'.repeat(32)}`, band: 'P1', title: 'Dropped one', status: 'dropped' })],
  evidence: [], scorecard: [], summary: { tasks: 2, tasks_done: 0, improved: 0, pending: 0, evidence_total: 14, evidence_resolved: 3,
    evidence_dismissed: 0, weighted_risk_change_pct: null }, running: false, failed: null,
};

test('plan numbers its tasks in reading order and leaves dropped ones out', async () => {
  const view = mountSetup('CheckInPlan.vue', { projectId: 'pizza' }, () => reply(PLAN));
  await view.settle();
  assert.deepEqual(JSON.parse(JSON.stringify(view.state.bands.value.map((group: any) => [group.name, group.tasks.map((t: any) => [t.number, t.title])]))),
    [['P0', [[1, 'Fix the Doctrine errors']]], ['P2', [[2, 'Translations']]]]);
  assert.equal(view.state.compact(140_250), '140k');
  assert.equal(view.state.otherEvidence(SUMMARY), '2 code-quality findings');
});

test('plan exports Markdown and text from the API and saves to the roadmap', async () => {
  const saved: string[] = [];
  (globalThis as any).document = { body: { appendChild: () => {} }, createElement: () => ({ click() { saved.push(this.download); }, remove() {} }) };
  const createObjectURL = URL.createObjectURL;
  URL.createObjectURL = () => 'blob:x';
  const view = mountSetup('CheckInPlan.vue', { projectId: 'pizza' }, ({ url, init }) => {
    if (url.includes('/plan/export')) return reply({ filename: `improvement-plan-pizza-v2.${url.endsWith('txt') ? 'txt' : 'md'}`, content: '# Plan\n' });
    if (url.endsWith('/roadmap') && init?.method === 'POST') return reply({ saved: { added: 2, kept: 1 } });
    return reply(PLAN);
  });
  await view.settle();
  await view.state.exportAs('md');
  await view.state.exportAs('txt');
  assert.deepEqual(saved, ['improvement-plan-pizza-v2.md', 'improvement-plan-pizza-v2.txt']);
  await view.state.saveRoadmap();
  assert.equal(view.state.notice.value, 'Saved to the roadmap: 2 new cards, 1 already there kept their progress.');
  assert.deepEqual([...view.emitted.map(([event]) => event)], ['roadmap']);
  delete (globalThis as any).document;
  URL.createObjectURL = createObjectURL;
});

const CARD = (id: string, column: string, overrides: Record<string, unknown> = {}) => ({
  card_id: `irc_${id.repeat(32)}`, title: `Card ${id}`, why: '', band: 'P0', effort: 'M', expected_outcome: '', owner_sub: null, column,
  steps: [{ text: 'Reproduce', done: false }], evidence_ids: [], done_at: null, verification: 'open', evidence_summary: SUMMARY, ...overrides,
});

test('roadmap groups cards by column, moves them and ticks steps through the API', async () => {
  const board = { roadmap: { roadmap_id: 'irm_1', created_at: '', updated_at: '' }, cards: [CARD('a', 'todo'), CARD('b', 'done', { verification: 'still_seen' })],
    progress: { cards: 2, todo: 1, in_progress: 0, done: 1, verified: 0, steps: 2, steps_done: 0, percent: 50 } };
  const view = mountSetup('CheckInRoadmap.vue', { projectId: 'pizza' }, () => reply(board));
  await view.settle();
  assert.deepEqual(JSON.parse(JSON.stringify(view.state.columns.value.map((column: any) => [column.key, column.cards.length]))), [['todo', 1], ['in_progress', 0], ['done', 1]]);
  assert.equal(view.state.neighbour('todo', 1), 'in_progress');
  assert.equal(view.state.neighbour('done', 1), undefined);
  await view.state.move(board.cards[0], 'in_progress');
  await view.state.step(board.cards[0], 0, true);
  const [moved, ticked] = view.requests.slice(-2);
  assert.equal(new URL(moved.url, 'http://web').pathname, `/api/runtime/projects/pizza/checkins/roadmap/cards/irc_${'a'.repeat(32)}`);
  assert.deepEqual(JSON.parse(String(moved.init?.body)), { column: 'in_progress', before: null });
  assert.deepEqual(JSON.parse(String(ticked.init?.body)), { step: 0, done: true });
  view.state.dragging.value = board.cards[1].card_id;
  view.state.drop('todo', board.cards[0].card_id);
  assert.deepEqual(JSON.parse(String(view.requests.at(-1)!.init?.body)), { column: 'todo', before: board.cards[0].card_id });
});

test('roadmap without a board points back to the plan', async () => {
  const view = mountSetup('CheckInRoadmap.vue', { projectId: 'pizza' }, () => reply({ roadmap: null }));
  await view.settle();
  assert.equal(view.state.data.value.roadmap, null);
});

test('plan rows, effort colours and markdown-style lists are in the template', () => {
  const source = readFileSync(fileURLToPath(new URL('../src/components/checkins/CheckInPlan.vue', import.meta.url)), 'utf8');
  for (const row of ['why', 'steps', 'done', 'evidence']) assert.match(source, new RegExp(`class="ci-task-row" data-row="${row}"`));
  for (const effort of ['S', 'M', 'L']) assert.match(source, new RegExp(`\\.ci-effort\\[data-effort="${effort}"\\] \\{ color: #`));
  assert.match(source, /<h4 class="ci-plan-subtitle">Issue types<\/h4>\s*<ul class="ci-md-list"/);
  assert.match(source, /Risks<\/h4>\s*<ul class="ci-md-list"/);
  assert.match(source, /\.ci-md-list \{[^}]*list-style: disc/);
  assert.match(source, /\.ci-task-steps \{[^}]*list-style: decimal/);
  // :global(.a) .b compiles to a rule on .a alone, which would recolour the whole app in the light theme.
  for (const file of ['CheckInPlan.vue', 'CheckInRoadmap.vue']) {
    const css = readFileSync(fileURLToPath(new URL(`../src/components/checkins/${file}`, import.meta.url)), 'utf8');
    assert.doesNotMatch(css, /:global\([^)]*\)\s+\./, `${file} scopes a :global() rule to its first part only`);
  }
});
