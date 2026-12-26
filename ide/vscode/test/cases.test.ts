/** Runs the cases both IDE clients share (ide/shared/cases). To change behavior, change a case first. */
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { anchorRequest, operationLine, pathNeedles } from '../src/anchor';
import { ApiError } from '../src/api';
import { Delivery, type ProjectState } from '../src/delivery';
import { marksOf } from '../src/marks';
import { callSitesNote, clientIsBehind, commandsFor, describe, draftSummary, EventList, originLine, projectOf, shownSeverity, staleMockWarnings,
  statusLines, staysInside, title, withoutCredentials, type ChangeEvent } from '../src/model';
import { nextTaskLink, nextTaskNews, nextTaskText, type NextTask } from '../src/nextTasks';
import { SseParser } from '../src/sse';
import { event as deliveredEvent, FakeApi, FAST, Recorder, until } from './fakeApi';

const FOLDER = join(__dirname, '../../../shared/cases');
type Case = { name: string; [field: string]: any };
type File = { event?: ChangeEvent; task?: NextTask; cases: Case[] };
/** JSON has no `undefined`: leave such fields out before comparing. */
const plain = (value: unknown) => JSON.parse(JSON.stringify(value ?? null));

function anchorCase(row: Case): void {
  const actual = 'needles' in row ? pathNeedles(row.needles)
    : 'find' in row ? anchorRequest(row.text, row.line, row.find) : operationLine(row.text, row.operation);
  assert.deepEqual(actual, row.expect);
}

function sseCase(row: Case): void {
  const parser = new SseParser();
  assert.deepEqual(row.chunks.map((chunk: string) => plain(parser.push(chunk))), row.expect);
}

function eventsCase(row: Case, file: File): void {
  const list = new EventList();
  const lists: Record<string, (threshold: any) => ChangeEvent[]> = { all: () => list.all(), open: (threshold) => list.open(threshold),
    confirmed: (threshold) => list.confirmed(threshold), acknowledged: () => list.all().filter((event) => event.acknowledged) };
  for (const [index, step] of row.steps.entries()) {
    if (step.add) assert.equal(list.add({ ...file.event!, ...step.add }), step.expect, `step ${index + 1}`);
    else if (step.acknowledge) list.acknowledge(step.acknowledge);
    else assert.deepEqual(lists[step.list](step.threshold).map((event) => event.event_id), step.expect, `step ${index + 1}`);
  }
}

const LEVELS: Record<string, string> = { '$(error)': 'breaking', '$(warning)': 'risky', '$(check)': 'ok' };

function textsCase(row: Case, file: File): void {
  const event: ChangeEvent = { ...file.event!, ...row.event };
  const calls: Record<string, () => unknown> = {
    title: () => title(event, row.contract ?? undefined),
    describe: () => describe(event, row.contract ?? undefined),
    originLine: () => originLine(event),
    projectOf: () => projectOf(event),
    shownSeverity: () => shownSeverity(event),
    commands: () => commandsFor(event),
    status: () => {
      const { text, tooltip } = statusLines({ ...row.state, open: row.state.open.map((fields: object) => ({ ...file.event!, ...fields })) });
      const [icon, ...words] = text.split(' ');
      return { level: LEVELS[icon], text: words.join(' '), tooltip };
    },
    callSitesNote: () => callSitesNote(row.from, row.head ?? undefined) ?? null,
    staleMocks: () => staleMockWarnings(row.details.map((detail: any) => ({
      event: { ...file.event!, seq: detail.seq, event_id: `ce_${detail.seq}`, kind: detail.kind, items: [] },
      contract: { source_id: 'cs_1', name: row.contract, project_id: 'api' }, entries: [], notes: [], stale_mocks: detail.mocks }))),
    draftSummary: () => draftSummary(row.preview, row.contract),
    withoutCredentials: () => withoutCredentials(row.remote),
    staysInside: () => staysInside(row.path),
    clientIsBehind: () => clientIsBehind({ source_id: 'cs_1', version_id: row.made, target: 'vue', generated_at: '' }, row.followed),
  };
  assert.ok(calls[row.call], `unknown call ${row.call}`);
  assert.deepEqual(calls[row.call](), row.expect);
}

/** `event` in a detail holds the fields that differ from the file's `event`. */
function marksCase(row: Case, file: File): void {
  const details = row.details.map((detail: any) => ({ contract: { source_id: 'cs_1', name: 'Pets API', project_id: 'backend' }, entries: [], notes: [],
    ...detail, event: { ...file.event!, ...detail.event } }));
  assert.deepEqual(marksOf(details), row.expect);
}

function nextTasksCase(row: Case, file: File): void {
  const task: NextTask = { ...file.task!, ...row.task };
  const calls: Record<string, () => unknown> = {
    text: () => nextTaskText(task),
    link: () => nextTaskLink(row.server, task),
    news: () => {
      const { tell, known } = nextTaskNews(row.listed.map((next_id: string) => ({ ...task, next_id })) as NextTask[], row.known);
      return { tell: tell.map((one) => one.next_id), known };
    },
  };
  assert.ok(calls[row.call], `unknown call ${row.call}`);
  assert.deepEqual(calls[row.call](), row.expect);
}

async function deliveryCase(row: Case): Promise<void> {
  const api = new FakeApi();
  api.streamWorks = row.stream;
  const refused = (status: number) => new ApiError(status, `status ${status}`);
  if (row.streamStatus) api.streamError = refused(row.streamStatus);
  for (const { project, seq } of row.stored ?? []) api.push(deliveredEvent(seq, project));
  for (const [project, status] of Object.entries(row.errors ?? {})) api.errors.set(project, refused(status as number));
  const host = new Recorder();
  // A working stream must not be mistaken for a silent one on a slow computer.
  const delivery = new Delivery(api, host, row.projects, row.stream ? { ...FAST, watchdogMs: 2000 } : FAST);
  let marked = 0;
  const facts: Record<string, (expected: any) => unknown> = {
    holding: (projects: string[]) => projects.filter((project) => api.holding(project)),
    shown: () => host.shown.map(({ id, notify }) => [id, notify]),
    live: () => delivery.live,
    mode: () => delivery.mode,
    states: (states: object) => Object.fromEntries(Object.keys(states).map((state) => [state, delivery.inState(state as ProjectState)])),
    lost: () => host.lost,
    rejected: () => host.rejected,
    streams: () => api.streams,
    lastStream: () => api.streams.at(-1),
    quiet: (projects: string[]) => projects.filter((project) => !api.requests.slice(marked).some((request) => request.project === project)),
    asked: ([project, after]: [string, number]) => api.requests.some((request) => request.project === project && request.after === after)
      ? [project, after] : null,
  };
  const actual = (wanted: object) => Object.fromEntries(Object.entries(wanted).map(([name, expected]) => {
    assert.ok(facts[name], `unknown condition ${name}`);
    return [name, facts[name](expected)];
  }));
  const actions: Record<string, (value: any) => unknown> = {
    until: (wanted) => until(() => JSON.stringify(actual(wanted)) === JSON.stringify(wanted), () => `${JSON.stringify(wanted)}, got ${JSON.stringify(actual(wanted))}`),
    check: (wanted) => assert.deepEqual(actual(wanted), wanted),
    push: ({ project, seq }) => api.push(deliveredEvent(seq, project)),
    fail: ({ project, status }) => api.fail(project, refused(status)),
    recover: () => api.errors.clear(),
    allowStream: () => { api.streamError = undefined; },
    endStream: () => api.endStream(),
    mark: () => { marked = api.requests.length; },
    wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  };
  const started = delivery.start();
  try {
    for (const step of row.steps) for (const [action, value] of Object.entries(step)) {
      assert.ok(actions[action], `unknown step ${action}`);
      await actions[action](value);
    }
  } finally { delivery.stop(); await started; }
}

const RUNNERS: Record<string, (row: Case, file: File) => void | Promise<void>> = {
  'anchor.json': anchorCase, 'sse.json': sseCase, 'events.json': eventsCase, 'texts.json': textsCase, 'marks.json': marksCase,
  'delivery.json': deliveryCase, 'next_tasks.json': nextTasksCase,
};

test('every shared case file is known and passes', async (suite) => {
  assert.deepEqual(readdirSync(FOLDER).sort(), Object.keys(RUNNERS).sort());
  for (const [name, run] of Object.entries(RUNNERS)) {
    const file: File = JSON.parse(readFileSync(join(FOLDER, name), 'utf8'));
    assert.ok(file.cases.length, `${name} has no cases`);
    for (const row of file.cases) await suite.test(`${name}: ${row.name}`, () => run(row, file));
  }
});
