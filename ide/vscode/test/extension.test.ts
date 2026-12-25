import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer, type Server, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';
import { join } from 'node:path';
import test from 'node:test';
import { settings, shown } from './vscodeStub';                    // before the extension: it replaces `vscode`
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

interface Scene { server: Server; push(row: ChangeEvent): void; answers: Map<string, number> }

/** The IDE routes the extension needs to start, over real HTTP. `answers` overrides a project's status code. */
function ideServer(listed: Record<string, ChangeEvent[]>): Scene {
  const answers = new Map<string, number>();
  let stream: ServerResponse | undefined;
  const server = createServer((request, response) => {
    const url = new URL(request.url!, 'http://localhost');
    const json = (status: number, body: unknown) => {
      response.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body));
    };
    if (url.pathname === '/api/ide/me') return json(200, { user: { sub: 'u' }, projects: Object.keys(listed) });
    if (url.pathname === '/api/ide/events/stream') {
      stream = response.writeHead(200, { 'Content-Type': 'text/event-stream' });
      return void response.write('event: connected\ndata: {}\n\n');
    }
    if (url.pathname.endsWith('/ack')) return json(200, { acknowledged: true });
    const project = /^\/api\/ide\/projects\/([^/]+)\/events$/.exec(url.pathname)?.[1];
    if (!project) return json(404, { detail: 'not in this test' });
    const status = answers.get(project) ?? 200;
    return json(status, status === 200 ? { events: listed[project].filter((row) => row.seq > Number(url.searchParams.get('after'))) }
      : { detail: 'refused' });
  });
  return { server, answers, push: (row) => stream!.write(`event: contract.changed\ndata: ${JSON.stringify(row)}\n\n`) };
}

function start(): { stop(): void } {
  const subscriptions: Array<{ dispose(): void }> = [];
  shown.messages.length = 0;
  shown.badge = undefined;
  activate({ subscriptions, workspaceState: { get: (_key: string, fallback: unknown) => fallback, update: async () => undefined },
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
