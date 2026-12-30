/** The browser extension's download and its page under Settings. */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import type { AddressInfo } from 'node:net';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import express from 'express';
import { registerBrowserExtensionRoutes } from '../src/server/browserExtensionRoutes';
import { browserOf, extensionPageLink } from '../src/utils/browserExtension';
import { mountView, renderView } from './viewHarness';

const SOURCE = path.join(import.meta.dirname, '../../extension/live-screens');
const MANIFEST = JSON.parse(fs.readFileSync(path.join(SOURCE, 'manifest.json'), 'utf8'));

async function ask(address: string, { directory = SOURCE, user = { sub: 'alice' } as { sub: string } | null, off = false } = {}) {
  const app = express();
  if (off) app.locals.modules = { off: async (name: string) => ({ name, title: 'UI map', detail: 'off' }) };
  registerBrowserExtensionRoutes(app, { directory, webOrigin: 'https://dia.example:8443/', getUser: () => user ?? undefined });
  const web = app.listen(0, '127.0.0.1');
  await new Promise((resolve) => web.once('listening', resolve));
  try {
    const response = await fetch(`http://127.0.0.1:${(web.address() as AddressInfo).port}${address}`);
    return { status: response.status, headers: response.headers, body: Buffer.from(await response.arrayBuffer()) };
  } finally { web.close(); }
}

test('the download holds every file the browser loads, unchanged, and no tests or development tools', async () => {
  const answer = await ask('/api/browser-extension/download');
  assert.equal(answer.status, 200);
  assert.equal(answer.headers.get('content-disposition'), 'attachment; filename="developer-assistant-extension.zip"');
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'extension-'));
  try {
    fs.writeFileSync(path.join(folder, 'x.zip'), answer.body);
    // Python's reader checks each entry's CRC and is on every development machine.
    execFileSync('python3', ['-I', '-c', 'import sys, zipfile; z = zipfile.ZipFile(sys.argv[1]); assert z.testzip() is None; z.extractall(sys.argv[2])', path.join(folder, 'x.zip'), path.join(folder, 'unpacked')]);
    // At the top, so that the unpacked folder itself is the one to load.
    const root = path.join(folder, 'unpacked');
    assert.ok(fs.existsSync(path.join(root, 'manifest.json')));
    const packed = (fs.readdirSync(root, { recursive: true }) as string[]).filter((name) => fs.statSync(path.join(root, name)).isFile());
    // The one file that is made here: where this copy came from, so that nobody types the address.
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(root, 'connection.json'), 'utf8')), { address: 'https://dia.example:8443' });
    for (const name of packed.filter((item) => item !== 'connection.json')) assert.deepEqual(fs.readFileSync(path.join(root, name)), fs.readFileSync(path.join(SOURCE, name)), name);
    assert.deepEqual(packed.filter((name) => /\.test\.js$|^dev\/|\.md$|\.py$/.test(name)), []);
    const html = fs.readFileSync(path.join(SOURCE, 'popup.html'), 'utf8');
    const needed = ['manifest.json', 'collector.js', 'bridge.js', 'inspect/panel.js', MANIFEST.background.service_worker, ...MANIFEST.background.scripts,
      ...Object.values<string>(MANIFEST.icons), MANIFEST.action.default_popup, ...[...html.matchAll(/(?:src|href)="([^"#]+)"/g)].map(([, name]) => name)];
    assert.deepEqual(needed.filter((name) => !packed.includes(name)), []);
  } finally { fs.rmSync(folder, { recursive: true, force: true }); }
});

test('the version comes from the manifest; an install without the files says so', async () => {
  assert.deepEqual(JSON.parse(String((await ask('/api/browser-extension')).body)), { version: MANIFEST.version });
  const directory = path.join(os.tmpdir(), 'no-such-extension');
  assert.deepEqual(JSON.parse(String((await ask('/api/browser-extension', { directory })).body)), { version: null });
  assert.equal((await ask('/api/browser-extension/download', { directory })).status, 404);
});

test('only a signed-in user gets the extension, and only while the UI map runs', async () => {
  for (const address of ['/api/browser-extension', '/api/browser-extension/download']) {
    assert.equal((await ask(address, { user: null })).status, 401);
    assert.equal((await ask(address, { off: true })).status, 404);
  }
});

test('the page offers the download, or names the folder when there is none', async () => {
  const page = (version: string | null) => renderView('components/config/BrowserExtensionCard.vue', { state: { loaded: true, version } });
  assert.match(await page('0.2.0'), /href="\/api\/browser-extension\/download"[\s\S]*Download version 0\.2\.0/);
  const without = await page(null);
  assert.doesNotMatch(without, /\/download"/);
  assert.match(without, /extension\/live-screens/);
});

test('each browser gets its own steps', async () => {
  const page = (browser: string) => renderView('components/config/BrowserExtensionCard.vue', { state: { loaded: true, version: '0.2.0', browser } });
  assert.match(await page('chromium'), /chrome:\/\/extensions[\s\S]*Load unpacked[\s\S]*Manifest file is missing or unreadable/);
  assert.match(await page('firefox'), /about:debugging#\/runtime\/this-firefox[\s\S]*Load Temporary Add-on/);
  assert.deepEqual([browserOf('Mozilla/5.0 Gecko/20100101 Firefox/162.0'), browserOf('Mozilla/5.0 Chrome/140.0 Safari/537.36')], ['firefox', 'chromium']);
});

test('a token is made on the page, and a refusal is shown', async () => {
  const made = mountView('components/config/BrowserExtensionCard.vue', { respond: () => ({ token: 'ide_example', row: {} }) });
  await made.state.createToken();
  assert.equal(made.state.token.value, 'ide_example');
  assert.deepEqual([made.requests[0].url, made.requests[0].init?.body], ['/api/ide-tokens', '{"name":"Browser extension"}']);
  const refused = mountView('components/config/BrowserExtensionCard.vue', { respond: () => Response.json({ detail: 'Too many tokens.' }, { status: 409 }) });
  await refused.state.createToken();
  assert.deepEqual([refused.state.token.value, refused.state.tokenError.value], ['', 'Too many tokens.']);
});

test('a link to the page opens it and keeps the project', () => {
  assert.equal(extensionPageLink('shop'), '/?tab=config&panel=browser-extension&project=shop');
  const settings = mountView('components/RAGConfig.vue', { props: { config: {}, appearance: {} }, address: extensionPageLink('shop') });
  assert.equal(settings.state.activeSection.value, 'browser-extension');
});
