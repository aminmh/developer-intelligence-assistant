/* The popup's inspector card: start inspecting, and the connection to Developer Assistant. */
'use strict';
(async function () {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  let origin = '';
  try { const url = new URL(tab.url); origin = /^https?:$/.test(url.protocol) ? url.origin : ''; } catch (error) { origin = ''; }

  const openSettings = (open) => { $('settings').hidden = !open; $('edit').setAttribute('aria-expanded', String(open)); };
  let status = {};
  const needToken = () => { $('token').required = !status.connected || $('address').value.replace(/\/+$/, '') !== status.address; };   // checked before the browser asks for permission
  async function refreshInspect() {
    status = await chrome.runtime.sendMessage({ type: 'inspect:status', origin });
    const ready = Boolean(origin && status.connected && status.project);
    $('connection').textContent = !origin ? 'Open your app to inspect it.' : !status.connected ? 'Connect with an IDE token from Settings → IDE extension.'
      : !status.project ? 'Choose the project of this site.' : `Project ${status.project}${status.source === 'registered' ? ' (from the Live tab)' : ''}`;
    $('inspect').disabled = !ready;
    $('address').value = status.address;
    $('token').placeholder = status.connected ? 'Saved. Type to replace' : 'ide_…';
    showProjects([], status.connected ? 'Loading your projects…' : 'Save the address and token first. Your projects then appear here.');
    needToken();
    if (origin && !ready) openSettings(true);
    if (status.connected) await loadProjects();
  }

  /** The list of projects. The saved one stays in it, even when it is not indexed: a save must not change it unseen. */
  function showProjects(projects, note) {
    const chosen = status.source === 'chosen' ? status.project : '';
    const option = (value, text) => { const item = document.createElement('option'); item.value = value; item.textContent = text; return item; };
    const missing = chosen && !projects.includes(chosen);
    $('project').replaceChildren(option('', status.source === 'registered' ? `From the Live tab: ${status.project}` : projects.length ? 'Choose a project…' : 'No project'),
      ...(missing ? [option(chosen, projects.length ? `${chosen} (not found)` : chosen)] : []), ...projects.map((project) => option(project, project)));
    $('project').value = chosen;
    $('project').disabled = !projects.length;
    $('projects').textContent = note || (missing ? `“${chosen}” is not an indexed project you can open. Choose another one.` : '');
    if (missing && !note) openSettings(true);
  }
  async function loadProjects() {
    const answer = await chrome.runtime.sendMessage({ type: 'inspect:projects' });
    showProjects(answer.projects || [], answer.error || (answer.projects.length ? '' : 'No indexed projects yet. Index one in Developer Assistant.'));
  }
  $('address').addEventListener('input', needToken);

  $('edit').addEventListener('click', () => openSettings($('settings').hidden));
  $('settings').addEventListener('submit', async (event) => {
    event.preventDefault();
    $('problem').textContent = '';
    let host = '';
    try { host = new URL($('address').value).hostname; } catch (error) { /* reported by the save below */ }
    // Both start before any await: the prompt needs this press, and in Firefox it closes the popup.
    const saving = chrome.runtime.sendMessage({ type: 'inspect:save', origin, address: $('address').value, token: $('token').value, project: $('project').value });
    // Chrome's one-time access to a page outlives its reload, Firefox's does not: there, ask for the page's site as well.
    const page = chrome.runtime.getURL('').startsWith('moz-extension:') && /^https?:/.test(origin || '') ? new URL(origin).hostname : '';
    const hosts = [...new Set([host, page].filter(Boolean))];
    const allowing = host ? chrome.permissions.request({ origins: hosts.map((name) => `*://${name}/*`) }).catch(() => false) : false;
    const saved = await saving;
    if (saved.error) { $('problem').textContent = saved.error; return; }
    if (!(await allowing)) { $('problem').textContent = 'Saved, but the browser did not allow the extension to reach that address.'; return; }
    $('token').value = '';
    openSettings(false);
    refreshInspect();
  });
  $('inspect').addEventListener('click', async () => {
    const reply = await chrome.runtime.sendMessage({ type: 'inspect:start', tabId: tab.id });
    if (reply.error) { $('connection').textContent = 'The browser does not allow extensions on this page.'; return; }
    window.close();
  });
  refreshInspect();
})();
