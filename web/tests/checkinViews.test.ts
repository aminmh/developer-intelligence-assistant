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
    module, exports: module.exports, URLSearchParams, console, Date, Intl,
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

test('calendar selects a check-in for the detail panel', async () => {
  const view = mountSetup('CheckInCalendar.vue', { projectId: 'pizza', now: NOW }, () => reply({ check_ins: CHECK_INS }));
  await view.settle();
  view.state.select('ci_wed');
  assert.equal(view.state.selectedId.value, 'ci_wed');
  view.state.select('ci_wed');
  assert.equal(view.state.selectedId.value, '', 'selecting the open item again closes the panel');
});
