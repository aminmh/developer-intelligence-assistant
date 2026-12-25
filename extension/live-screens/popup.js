'use strict';
const $ = (id) => document.getElementById(id);
let host = '';
let site = '';                                                          // with the port: two apps on localhost are two sites
let hosts = [];

async function refresh() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try { const url = new URL(tab.url); const web = /^https?:$/.test(url.protocol); host = web ? url.hostname : ''; site = web ? url.host : ''; } catch (error) { host = ''; site = ''; }
  hosts = (await chrome.storage.local.get({ hosts: [] })).hosts;
  const tracked = hosts.includes(host);
  $('site').textContent = site || 'No website open';
  $('state').dataset.on = String(tracked);
  $('state').textContent = !host ? 'Open a website to track it' : tracked ? 'Tracking views' : 'Not tracked';
  $('toggle').disabled = !host;
  $('toggle').textContent = tracked ? 'Stop tracking this site' : 'Track this site';
  $('toggle').className = tracked ? 'stop' : 'secondary';
    const { last } = await chrome.storage.local.get('last');
  $('last').textContent = last ? `Last batch: ${last.spans} view(s) from ${last.host}, helper answered ${last.status || 'nothing'}, ${Math.round((Date.now() - last.at) / 1000)}s ago.` : '';
  chrome.runtime.sendMessage({ type: 'ping' }, (reply) => {
    $('helper').dataset.ok = String(Boolean(reply?.ok));
    $('helper').textContent = reply?.ok ? 'Helper running' : 'Helper offline';
    $('hint').hidden = Boolean(reply?.ok);
    $('hint').textContent = reply?.ok ? '' : 'The local helper is not reachable. Start the stack with just up-dev.';
  });
}

$('toggle').addEventListener('click', async () => {
  const tracked = hosts.includes(host);
  if (!tracked) {
    // A prompt, from this click. Firefox does not grant the helper address at install, so ask for it with the site.
    const granted = await chrome.permissions.request({ origins: [`*://${host}/*`, 'http://127.0.0.1/*'] });
    if (!granted) return;
  } else {
    await chrome.permissions.remove({ origins: [`*://${host}/*`] });
  }
  const next = tracked ? hosts.filter((item) => item !== host) : [...hosts, host];
  await chrome.runtime.sendMessage({ type: 'hosts', hosts: next });
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab?.id) chrome.tabs.reload(tab.id);                             // scripts attach at document start
  window.close();
});

refresh();
