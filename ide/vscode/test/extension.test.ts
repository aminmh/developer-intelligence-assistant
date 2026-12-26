import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer, type Server, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { join } from 'node:path';
import test from 'node:test';
import { files, settings, shown } from './vscodeStub';                    // before the extension: it replaces `vscode`
import { activate } from '../src/extension';
import type { ChangeEvent } from '../src/model';

function event(seq: number, project: string, overrides: Partial<ChangeEvent> = {}): ChangeEvent {
  return { seq, event_id: `ce_${seq}`, source_id: 'cs_1', provider_project_id: 'api', consumer_project_id: project,
    recipient_project_id: project, recipient_role: 'consumer', kind: 'contract', from_version_id: 'cv_a', to_version_id: 'cv_b',
    from_revision_id: null, to_revision_id: null, max_severity: 'breaking', summary: { breaking: 1, risky: 0, safe: 0 },
    headline: [{ severity: 'breaking', code: 'x', operation: 'GET /pets', pointer: '', message: 'tag was removed.' }],
    created_at: '2026-12-25T10:00:00Z', acknowledged: false, ...overrides };
}

async function until(condition: () => boolean | Promise<boolean>, message: string): Promise<void> {
  for (let waited = 0; waited < 8000; waited += 10) {
    if (await condition()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail(`timed out: ${message}`);
}

interface Scene { server: Server; tasks: object[]; push(row: ChangeEvent): void; answers: Map<string, number>; asked: string[] }

/** The IDE routes the extension needs to start, over real HTTP. `answers` overrides a project's status code. */
function ideServer(listed: Record<string, ChangeEvent[]>): Scene {
  const answers = new Map<string, number>();
  const asked: string[] = [];
  const tasks: object[] = [];
  const pushed = new Map<string, ChangeEvent>();
  let stream: ServerResponse | undefined;
  const server = createServer((request, response) => {
    const url = new URL(request.url!, 'http://localhost');
    asked.push(request.url!);
    const json = (status: number, body: unknown) => {
      response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body));
    };
    if (url.pathname === '/api/ide/me') return json(200, { user: { sub: 'u' }, projects: Object.keys(listed) });
    if (url.pathname === '/api/ide/next-tasks') return json(200, { tasks });
    if (url.pathname === '/api/ide/events/stream') {
      stream = response.writeHead(200, { 'Content-Type': 'text/event-stream' });
      return void response.write('event: connected\ndata: {}\n\n');
    }
    if (url.pathname.endsWith('/ack')) return json(200, { acknowledged: true });
    const read = /\/events\/(ce_\w+)$/.exec(url.pathname)?.[1];
    if (read && pushed.has(read)) {                                 // the detail of a pushed event: one call, on line 1
      const row = pushed.get(read)!;
      return json(200, { event: { ...row, items: row.headline }, consumer_project_id: 'web', attachment_id: null, revision_id: null, notes: [],
        contract: { source_id: 'cs_1', name: 'Pets API', project_id: 'api' },
        entries: row.headline.map((item) => ({ operation: item.operation, change: row.kind, severity: item.severity, items: [item],
          calls: [{ file: 'src/pets.ts', line: 1, symbol: 'load', request: 'GET /pets' }], components: [], routes: [] })) });
    }
    const project = /^\/api\/ide\/projects\/([^/]+)\/events$/.exec(url.pathname)?.[1];
    if (!project) return json(404, { detail: 'not in this test' });
    const status = answers.get(project) ?? 200;
    return json(status, status === 200 ? { events: listed[project].filter((row) => row.seq > Number(url.searchParams.get('after'))) }
      : { detail: 'refused' });
  });
  return { server, answers, asked, tasks, push: (row) => {
    pushed.set(row.event_id, row);
    stream!.write(`event: contract.changed\ndata: ${JSON.stringify(row)}\n\n`);
  } };
}

const remembered = new Map<string, unknown>();
function start(): { stop(): void } {
  const subscriptions: Array<{ dispose(): void }> = [];
  shown.messages.length = 0;
  shown.badge = undefined;
  shown.diagnostics.clear();
  Object.assign(shown.status, { text: '', tooltip: '' });
  activate({ subscriptions, globalState: { get: (key: string, fallback: unknown) => remembered.get(key) ?? fallback,
    update: async (key: string, value: unknown) => { remembered.set(key, value); } }, workspaceState: { get: (_key: string, fallback: unknown) => fallback, update: async () => undefined },
    secrets: { get: async () => 'ide_token', store: async () => undefined, delete: async () => undefined } } as any);
  return { stop: () => { for (const item of subscriptions) item.dispose(); } };
}

const rows = async (): Promise<string[]> => (await shown.tree.getChildren()).map((node: any) =>
  `${shown.tree.getTreeItem(node).label}${node.kind === 'seen' ? ` ${node.events.length}` : ''}`);

test('the extension starts before its server, then shows new and seen changes apart', async () => {
  const seen = event(1, 'web', { acknowledged: true });
  const scene = ideServer({ web: [seen, event(2, 'web')], admin: [] });
  scene.answers.set('admin', 502);
  await new Promise<void>((resolve) => scene.server.listen(0, '127.0.0.1', resolve));
  const { port } = scene.server.address() as AddressInfo;
  await new Promise((resolve) => scene.server.close(resolve));
  settings.set('serverUrl', `http://127.0.0.1:${port}`);
  const extension = start();
  try {
    await until(() => shown.context.get('developerAssistant.state') === 'unreachable', 'the server is reported unreachable');
    await new Promise<void>((resolve) => scene.server.listen(port, '127.0.0.1', resolve));
    await until(() => shown.context.get('developerAssistant.state') === 'ready', 'it connects without a command');
    await until(async () => (await rows()).length === 3, 'the panel is filled');
    assert.deepEqual(await rows(), ["admin can't be reached", 'An API contract changed', 'Seen 1']);
    assert.equal(shown.badge?.value, 1, 'the icon counts new changes only');
    assert.match(shown.status.text, /1 change · admin unreachable/);
    await until(() => /web: Live/.test(shown.status.tooltip), 'web is connected');
    assert.doesNotMatch(shown.status.tooltip, /web[^\n]*(?:reached|Reconnecting)/);
    assert.deepEqual(shown.messages, [], 'what existed before the start is not announced');

    scene.push(event(3, 'web'));
    await until(() => shown.badge?.value === 2, 'a pushed change is counted');
    assert.equal(shown.messages.length, 1);
    await shown.commands.get('developerAssistant.acknowledge')!('ce_3');
    assert.equal(shown.badge?.value, 1);
    assert.equal((await rows()).at(-1), 'Seen 2');
  } finally { extension.stop(); scene.server.closeAllConnections(); scene.server.close(); }
});

test('losing access to one project keeps the other, and says which', async () => {
  const scene = ideServer({ web: [event(2, 'web')], admin: [] });
  scene.answers.set('admin', 403);
  await new Promise<void>((resolve) => scene.server.listen(0, '127.0.0.1', resolve));
  settings.set('serverUrl', `http://127.0.0.1:${(scene.server.address() as AddressInfo).port}`);
  const extension = start();
  try {
    await until(() => shown.messages.length > 0, 'the lost project is named');
    assert.deepEqual(shown.messages, ['Developer Assistant: you no longer have access to project admin.']);
    await until(async () => (await rows()).includes('An API contract changed'), "web's change");
    assert.match(shown.status.tooltip, /admin: you no longer have access/);
  } finally { extension.stop(); scene.server.closeAllConnections(); scene.server.close(); }
});

test('a change under AI review is shown quietly, then announced once or removed', async () => {
  const scene = ideServer({ web: [] });
  await new Promise<void>((resolve) => scene.server.listen(0, '127.0.0.1', resolve));
  settings.set('serverUrl', `http://127.0.0.1:${(scene.server.address() as AddressInfo).port}`);
  files.set('/nowhere/workspace/src/pets.ts', "http.get('/pets');\n");
  const extension = start();
  const finding = (message: string) => [{ severity: 'risky', code: 'x', operation: 'GET /pets', pointer: '', message }] as ChangeEvent['headline'];
  const code = (seq: number, id: string, overrides: Partial<ChangeEvent>) => event(seq, 'web', { event_id: id, kind: 'code',
    max_severity: 'risky', summary: { breaking: 0, risky: 1, safe: 0 }, acknowledged: undefined, ...overrides });
  const lines = () => (shown.diagnostics.get('/nowhere/workspace/src/pets.ts') ?? []).map((row) => `${row.severity} ${row.message}`);
  try {
    await until(() => /web: Live/.test(shown.status.tooltip), 'web is connected');
    assert.ok(scene.asked.filter((url) => /events(\?|\/stream)/.test(url)).every((url) => url.includes('updates=1')));

    scene.push(code(1, 'ce_a', { review: 'pending', headline: finding('AI review is running.') }));
    await until(() => lines().length === 1, 'the affected line is marked');
    assert.match(lines()[0], /^2 .*AI review running.*AI review is running/, 'as information, not as a warning');
    assert.deepEqual(await rows(), ['Back-end code changed (AI review running)']);
    assert.deepEqual([shown.messages.length, shown.badge], [0, undefined]);
    assert.match(shown.status.text, /API OK/);

    scene.push(code(2, 'ce_a', { review: 'done', headline: finding('AI review (response): id is gone.') }));
    await until(() => /id is gone/.test(lines()[0] ?? ''), 'the line says what the review found');
    assert.match(lines()[0], /^1 /, 'now a warning');
    assert.deepEqual([shown.messages.length, shown.badge?.value], [1, 1]);

    scene.push(code(3, 'ce_b', { review: 'pending', max_severity: 'breaking' }));
    await until(() => shown.messages.length === 2, 'a breaking change is announced at once');
    scene.push(code(4, 'ce_b', { review: 'done', max_severity: 'breaking' }));
    scene.push(code(5, 'ce_c', { review: 'pending', headline: finding('AI review is running.') }));
    await until(async () => (await rows()).length === 3, 'a third change');
    await until(() => lines().length === 1, 'one warning per call');
    assert.doesNotMatch(lines()[0], /AI review running/, 'a running review does not hide a certain change');

    scene.push(code(6, 'ce_c', { review: 'cleared', max_severity: null, headline: [] }));
    await until(async () => (await rows()).length === 2, 'the withdrawn change is gone');
    assert.deepEqual([shown.messages.length, shown.badge?.value], [2, 2], 'the breaking change was announced once');
  } finally { files.clear(); extension.stop(); scene.server.closeAllConnections(); scene.server.close(); }
});

/** The panel's context menu, as package.json declares it, for one event. */
async function menu(row: ChangeEvent): Promise<string[]> {
  const manifest = JSON.parse(readFileSync(join(__dirname, '../../package.json'), 'utf8'));
  const { contextValue } = shown.tree.getTreeItem({ kind: 'event', event: row });
  return manifest.contributes.menus['view/item/context'].filter((entry: any) => {
    const wanted = /viewItem =~ \/(.+?)\//.exec(entry.when);
    return wanted && new RegExp(wanted[1]).test(contextValue);
  }).map((entry: any) => entry.command.replace('developerAssistant.', '')).sort();
}

test('each kind of change offers only commands that work for it', async () => {
  const always = ['acknowledge', 'showChange'];
  assert.deepEqual(await menu(event(1, 'web')), ['acknowledge', 'regenerateClient', 'showChange']);
  assert.deepEqual(await menu(event(1, 'web', { kind: 'code' })), ['acknowledge', 'regenerateClient', 'showChange']);
  assert.deepEqual(await menu(event(1, 'web', { kind: 'code', to_version_id: null })), always);
  assert.deepEqual(await menu(event(1, 'web', { kind: 'draft' })), always);
  assert.deepEqual(await menu(event(1, 'api', { kind: 'usage' })), always);
  assert.deepEqual(await menu(event(1, 'api', { kind: 'code', recipient_role: 'provider', to_version_id: null })),
    ['acknowledge', 'proposeContractPatch', 'showChange']);
  assert.deepEqual(await menu(event(1, 'web', { acknowledged: true })), ['regenerateClient', 'showChange']);
});

test('a suggested next task is told once, and its button opens the page where it is taken', async () => {
  const scene = ideServer({ web: [] });
  scene.tasks.push({ project_id: 'web', next_id: 'nxt_1', issue_key: 'SHOP-12', title: 'Add the cart page', reason: '', merge: null, created_at: '' });
  await new Promise<void>((resolve) => scene.server.listen(0, '127.0.0.1', resolve));
  const address = `http://127.0.0.1:${(scene.server.address() as AddressInfo).port}`;
  settings.set('serverUrl', address);
  shown.answer = 'Open in DIA';
  try {
    const first = start();
    await until(() => shown.opened.length > 0, 'the page is opened');
    first.stop();
    assert.deepEqual(shown.messages, ['Developer Assistant: Your next task could be SHOP-12: Add the cart page.']);
    assert.deepEqual(shown.opened, [`${address}/?tab=planning&panel=mine&project=web`]);
    const again = start();
    const before = scene.asked.length;
    await until(() => scene.asked.slice(before).includes('/api/ide/next-tasks'), 'a new start asks again');
    await until(() => /web: Live/.test(shown.status.tooltip), 'web is connected');
    again.stop();
    assert.deepEqual(shown.messages, [], 'it was told before');
  } finally { shown.answer = undefined; scene.server.closeAllConnections(); scene.server.close(); }
});
