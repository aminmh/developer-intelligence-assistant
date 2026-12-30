/* Service worker: keeps the list of chosen sites, injects the collector only there, and posts batches to the local helper. */
'use strict';

if (typeof importScripts === 'function') importScripts('inspect/match.js', 'inspect/answer.js', 'inspect/problems.js', 'inspect/contract.js', 'inspect/screens.js', 'inspect/service.js');   // Firefox loads them from the manifest

const DEFAULT_HELPER = 'http://127.0.0.1:47831';
const MAX_BODY = 60000;

async function settings() {
  const stored = await chrome.storage.local.get({ hosts: [], helper: DEFAULT_HELPER });
  return { hosts: Array.isArray(stored.hosts) ? stored.hosts : [], helper: /^http:\/\/127\.0\.0\.1(:\d+)?$/.test(stored.helper) ? stored.helper : DEFAULT_HELPER };
}

/** Collector and bridge are registered for the chosen hosts only; with none chosen nothing is injected anywhere. */
async function registerScripts() {
  const { hosts } = await settings();
  try { await chrome.scripting.unregisterContentScripts({ ids: ['indexr-collector', 'indexr-bridge'] }); } catch (error) { /* not registered yet */ }
  if (!hosts.length) return;
  const matches = hosts.map((host) => `*://${host}/*`);
  await chrome.scripting.registerContentScripts([
    { id: 'indexr-collector', js: ['collector.js'], matches, runAt: 'document_start', world: 'MAIN', persistAcrossSessions: true },
    { id: 'indexr-bridge', js: ['bridge.js'], matches, runAt: 'document_start', world: 'ISOLATED', persistAcrossSessions: true },
  ]);
}

async function send(spans, sender) {
  const { hosts, helper } = await settings();
  let host = '';
  try { host = new URL(sender.url).hostname; } catch (error) { return; }
  if (!hosts.includes(host)) return;                                  // only chosen sites, whatever a page claims
  const body = JSON.stringify({ v: 1, source: 'extension', origin: new URL(sender.url).origin, spans });
  if (body.length > MAX_BODY) return;
  let status = 0;
  try { status = (await fetch(`${helper}/live-views`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body })).status; } catch (error) { status = 0; }
  await chrome.storage.local.set({ last: { status, at: Date.now(), host, spans: spans.length } });
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (IndexrInspect.handles(message)) {
    settings().then(({ helper }) => IndexrInspect.handle(message, sender, helper)).then(reply);
    return true;
  }
  if (message?.type === 'batch' && Array.isArray(message.spans) && sender.tab && sender.url) {
    send(message.spans.slice(0, 20), sender);
  } else if (message?.type === 'hosts') {                              // from the popup, after the permission prompt
    chrome.storage.local.set({ hosts: Array.isArray(message.hosts) ? message.hosts.filter((h) => /^[a-z0-9.-]{1,253}$/.test(h)).slice(0, 50) : [] })
      .then(registerScripts).then(() => reply({ ok: true }), () => reply({ ok: false }));
    return true;
  } else if (message?.type === 'ping') {
    settings().then(({ helper }) => fetch(`${helper}/health`, { cache: 'no-store' }))
      .then((response) => reply({ ok: response.ok, status: response.status }), () => reply({ ok: false, status: 0 }));
    return true;
  }
  return false;
});

// A question to the AI streams its answer over a port; closing the port stops it.
chrome.runtime.onConnect.addListener((port) => {
  if (port.name === 'inspect-ask') IndexrInspect.ask(port, settings().then(({ helper }) => helper));
});

// While a developer fixes something, the inspector comes back after the page reloads.
chrome.tabs.onUpdated.addListener((tabId, change) => { if (change.status === 'loading') IndexrInspect.again(tabId); });
chrome.tabs.onRemoved.addListener((tabId) => IndexrInspect.forget(tabId));

// The shortcut grants the current tab, like opening the popup does; a page the browser protects is left alone.
chrome.commands?.onCommand.addListener((command, tab) => {
  if (command === 'inspect' && tab?.id) IndexrInspect.start(tab.id).catch(() => {});
});

chrome.runtime.onInstalled.addListener(registerScripts);
chrome.runtime.onStartup.addListener(registerScripts);
