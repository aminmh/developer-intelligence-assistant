/* The inspector's part of the background worker: which project a page belongs to, its UI map, and answers for the panel.
 * The IDE token stays here and in trusted extension pages; a content script or a page never receives it. */
(function (root) {
  'use strict';
  const MAP_TTL = 10 * 60 * 1000;
  const PROJECT = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
  const maps = new Map();                                                 // address|project|app -> {at, promise}
  const METRICS_TTL = 30 * 1000;                                           // views keep arriving while the developer uses the page
  const metrics = new Map();                                               // address|project -> the figures of its screens
  const answers = new Map();                                               // address|project|revision -> the back-end code behind its requests
  /** origin|project -> the workspace application last seen on it. In session storage, since the worker stops when idle. */
  const seenApp = {
    get: async (key) => (await chrome.storage.session.get({ seenApps: {} })).seenApps[key],
    set: async (key, app) => { const { seenApps } = await chrome.storage.session.get({ seenApps: {} }); if (seenApps[key] !== app) await chrome.storage.session.set({ seenApps: { ...seenApps, [key]: app } }); },
  };

  try { chrome.storage.local.setAccessLevel?.({ accessLevel: 'TRUSTED_CONTEXTS' })?.catch?.(() => {}); } catch (error) { /* Firefox */ }

  const DEFAULT_ADDRESS = 'http://localhost:3000';
  const originOf = (address) => { try { const url = new URL(address); return /^https?:$/.test(url.protocol) ? url.origin : ''; } catch (error) { return ''; } };
  async function config() {
    const { inspect } = await chrome.storage.local.get({ inspect: {} });
    return { address: inspect.address || DEFAULT_ADDRESS, token: inspect.token || '', sites: inspect.sites || {} };
  }
  const save = (change) => config().then((current) => chrome.storage.local.set({ inspect: { ...current, ...change } }));

  /** What the helper on this computer knows about a page: the project it is registered for, and Developer Assistant's address. */
  async function lookup(origin, helper) {
    try {
      const response = await fetch(`${helper}/live-views/lookup`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ origin }), signal: AbortSignal.timeout(2000) });
      return response.ok ? await response.json() : null;
    } catch (error) { return null; }                                     // the helper is optional here
  }

  /** The address to offer before the first connection: the Developer Assistant this copy was downloaded from, else the one
   * the helper on this computer belongs to. Never from an open page, which could name itself to get the token. */
  async function offeredAddress(origin, helper) {
    try {
      const packed = originOf((await (await fetch(chrome.runtime.getURL('connection.json'))).json()).address);
      if (packed) return packed;
    } catch (error) { /* loaded from the repository, which has no such file */ }
    return originOf((await lookup(origin, helper))?.app_address) || DEFAULT_ADDRESS;
  }

  /** The project the developer chose for this origin, else the one its address is registered for in the Live tab. */
  async function projectFor(origin, current, helper) {
    const chosen = current.sites[origin];
    if (chosen?.project) return { project: chosen.project, app: chosen.app, source: 'chosen' };
    const found = await lookup(origin, helper);
    if (PROJECT.test(found?.project_id || '')) return { project: found.project_id, app: chosen?.app, source: 'registered' };
    return { project: '', app: undefined, source: null };
  }

  /** One request to Developer Assistant; the response only when it is a good one. */
  async function call({ address, token }, path, { method = 'GET', body, signal }) {
    let response;
    try {
      response = await fetch(`${address}/api/ide/${path.startsWith('/') ? path.slice(1) : `projects/${path}`}`, { method, signal, credentials: 'omit', cache: 'no-store',
        headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) });
    } catch (error) { throw new Error(`Developer Assistant did not answer at ${address}. Check that it is running and that the extension may reach that address.`); }
    if (response.ok) return response;
    const answer = await response.json().catch(() => null);
    if (response.status === 401) throw new Error('Developer Assistant refused the token. Create a new one in Settings → IDE extension and save it in the extension.');
    throw Object.assign(new Error(typeof answer?.detail === 'string' ? answer.detail : `Developer Assistant answered ${response.status}.`), { status: response.status, code: answer?.code });
  }
  /** Reads from Developer Assistant, or saves `body` there when one is given. */
  const read = (current, path, body) => call(current, path, { ...(body ? { method: 'PUT', body } : {}), signal: AbortSignal.timeout(body ? 10000 : 95000) })
    .then((response) => response.json().catch(() => null));

  async function fetchMap(current, project, app) {
    const body = await read(current, `${encodeURIComponent(project)}/ui-map${app ? `?app=${encodeURIComponent(app)}` : ''}`);
    if (!body?.framework) throw new Error(`${project} has no Angular, React, Vue or Svelte application in its indexed revision.`);
    return body;
  }

  async function mapFor(origin, helper, fresh, forced) {
    const current = await config();
    if (!current.token) throw new Error('Open the extension and connect it to Developer Assistant with an IDE token.');
    const { project, app: chosen } = await projectFor(origin, current, helper);
    const app = forced ?? chosen;
    if (!project) throw new Error(`No project is set for ${origin}. Open the extension and enter the project ID.`);
    const key = `${current.address}|${project}|${app || ''}`;
    let entry = maps.get(key);
    if (!entry || fresh || Date.now() - entry.at > MAP_TTL) {
      entry = { at: Date.now(), promise: fetchMap(current, project, app), operations: new Map() };
      maps.set(key, entry);
      entry.promise.catch(() => { if (maps.get(key) === entry) maps.delete(key); });
    }
    return { project, map: await entry.promise, current, entry, chosen, app };
  }

  /** The map to answer from: of the application the developer chose, else of the workspace application the page's
   * components belong to. It is worked out again on every pick, since one address can serve several applications. */
  async function mapOfPage(origin, helper, fresh, hints) {
    const loaded = await mapFor(origin, helper, fresh);
    if (loaded.chosen || !loaded.map.workspace_apps?.length) return loaded;
    const key = `${origin}|${loaded.project}`;
    const found = root.IndexrMatch.appOf(hints, loaded.map);
    if (found) await seenApp.set(key, found);
    const app = found || await seenApp.get(key);
    if (!app) return loaded;
    const base = loaded.map.app_root ? `${loaded.map.app_root}/` : '';
    return { ...(await mapFor(origin, helper, fresh, base + app)), automatic: true };
  }

  /** The API operations a component's requests call. Developer Assistant matches them to the project's contracts. */
  async function operationsOf({ project, map, current, entry }, id) {
    if (!map.components.some((component) => component.id === id)) throw new Error('That component is no longer in the UI map.');
    if (!entry.operations.has(id)) {
      const promise = read(current, `${encodeURIComponent(project)}/components/impact?component=${encodeURIComponent(id)}`);
      entry.operations.set(id, promise);
      promise.catch(() => entry.operations.delete(id));
    }
    const { operations } = await entry.operations.get(id);
    return { operations: (Array.isArray(operations) ? operations : []).slice(0, 100).map((item) => ({ operation: String(item?.operation || ''), contract: String(item?.contract || '') })) };
  }

  /** Live's figures for the page's own screen and for the others a component is on. */
  async function screensOf({ project, map, current }, { id, place }) {
    const detail = root.IndexrMatch.detail(map, id);
    if (!detail) throw new Error('That component is no longer in the UI map.');
    const { screens } = detail.impact;
    const here = root.IndexrScreens.screenAt(map, root.IndexrScreens.viewPath(place?.path, place?.hash, place?.base));
    if (!screens.length && !here) return { state: 'unknown' };
    const key = `${current.address}|${project}`;
    let entry = metrics.get(key);
    if (!entry || Date.now() - entry.at > METRICS_TTL) {
      entry = { at: Date.now(), promise: read(current, `${encodeURIComponent(project)}/screens`) };
      metrics.set(key, entry);
      entry.promise.catch(() => { if (metrics.get(key) === entry) metrics.delete(key); });
    }
    let answer;
    try { answer = await entry.promise; } catch (error) {
      if (error.code === 'module_disabled') return { state: 'off', reason: error.message };
      throw error.status === 404 ? new Error('This Developer Assistant does not give the extension screen metrics yet. Update it.') : error;
    }
    return { ...root.IndexrScreens.summary(answer, screens, here), shared: (map.workspace_apps || []).length > 1 };
  }

  /** The back-end code behind every request of the project, asked for once per map: the same for each application of it. */
  function answerOf({ project, map, current }) {
    const key = `${current.address}|${project}|${map.revision_id}`;
    let entry = answers.get(key);
    if (!entry || Date.now() - entry.at > MAP_TTL) {
      entry = { at: Date.now(), promise: read(current, `${encodeURIComponent(project)}/request-handlers`) };
      answers.set(key, entry);
      entry.promise.catch(() => { if (answers.get(key) === entry) answers.delete(key); });
    }
    return entry.promise;
  }
  async function handlersOf(loaded, id) {
    if (!loaded.map.components.some((component) => component.id === id)) throw new Error('That component is no longer in the UI map.');
    return root.IndexrMatch.handlers(loaded.map, id, await answerOf(loaded));
  }

  /** When the routes behind a component's requests were last recorded. The figures move on, so they are kept for a minute. */
  const usages = new Map();
  async function usageOf(loaded, id) {
    const { requests } = await handlersOf(loaded, id);
    const key = `${loaded.current.address}|${loaded.project}`;
    let entry = usages.get(key);
    if (!entry || Date.now() - entry.at > 60_000) {
      entry = { at: Date.now(), promise: read(loaded.current, `${encodeURIComponent(loaded.project)}/request-usage`) };
      usages.set(key, entry);
      entry.promise.catch(() => { if (usages.get(key) === entry) usages.delete(key); });
    }
    return { usage: root.IndexrMatch.usage(await entry.promise, requests) };
  }

  /** The operation an address has in the contracts attached to the project, with its schemas and where it comes from; null
   * when no contract has it. Asked for once per map and address. */
  function operationAt({ project, current, entry }, method, address) {
    entry.contracts = entry.contracts || read(current, `${encodeURIComponent(project)}/contracts`)
      .then((body) => (body?.attachments || []).filter((item) => /^cs_/.test(item.source_id) && /^cv_/.test(item.resolved_version?.version_id)));
    entry.contracts.catch(() => { entry.contracts = undefined; });
    entry.schemas = entry.schemas || new Map();
    const key = `${method} ${address}`;
    if (!entry.schemas.has(key)) {
      const promise = entry.contracts.then(async (attached) => {
        for (const { source_id: id, source, resolved_version: version } of attached) {
          try {
            const { operation } = await read(current, `/contracts/sources/${id}/versions/${version.version_id}/operation?${new URLSearchParams({ method, path: address })}`);
            return { operation, contract: { name: String(source?.name || version.title || 'API contract'), from: String(version.created_at || '').slice(0, 10), missing: source?.status === 'missing' } };
          } catch (error) { if (error.status !== 404 && error.status !== 400) throw error; }
        }
        return { operation: null, contract: null, none: !attached.length };
      });
      entry.schemas.set(key, promise);
      promise.catch(() => entry.schemas.delete(key));
    }
    return entry.schemas.get(key);
  }

  /** Compares one answer's shape with the fields the code reads and the contract. The shape goes no further than this. */
  async function checkAnswer(loaded, report) {
    const { map } = loaded, { IndexrProblems, IndexrContract } = root;
    const method = String(report?.method || ''), url = String(report?.url || '');
    const { calls, sure } = IndexrProblems.callsOf(map, method, url);
    const shape = IndexrContract.cleanShape(report?.shape);
    if (!sure || !shape) return {};
    let known = { operation: null, contract: null }, note = null;
    try { known = await operationAt(loaded, method, IndexrProblems.addressOf(calls[0], url)); } catch (error) { note = `The API contract could not be read: ${error.message}`; }
    if (known.none) note = 'No API contract is attached to this project, so only the fields your code reads are checked.';
    const items = IndexrContract.check(shape, IndexrContract.readsOf(map, calls), IndexrContract.schemaFor(known.operation, report.status), known.operation?.schemas);
    const told = items.filter((item) => item.read), rest = items.filter((item) => !item.read);
    const name = `${calls[0].method} ${calls[0].url}`;
    return { key: `contract|${calls[0].method}|${calls[0].url}`, name, note, empty: IndexrContract.empties(shape),
      problem: told.length ? IndexrProblems.describeAnswer(map, report, { calls, items: told, more: Math.max(0, told.length - 8), contract: known.contract }) : null,
      rest: rest.slice(0, 10).map(IndexrContract.say), contract: known.contract };
  }

  /** What the back end did for a request, with the Sentry issues of its code when they are wanted. Never kept here. */
  async function evidenceOf({ project, current }, problem, issues) {
    const request = root.IndexrProblems.requestOf(problem);
    if (!request) throw new Error('This request is not certain in the UI map, so it cannot be looked up in the back end.');
    const answer = await read(current, `${encodeURIComponent(project)}/request-evidence?${new URLSearchParams({ ...request, exception: String(problem.server?.exception || '').slice(0, 300), ...(issues ? {} : { issues: 'false' }) })}`);
    return { evidence: { back_ends: Array.isArray(answer?.back_ends) ? answer.back_ends.slice(0, 5) : [], hidden: Number(answer?.hidden) || 0 } };
  }

  /** tab -> what the panel shows, while it should come back after a reload. In session storage, one change after another. */
  let keeping = Promise.resolve();
  function keep(tabId, change) {
    keeping = keeping.catch(() => {}).then(async () => {
      const { kept } = await chrome.storage.session.get({ kept: {} });
      const next = change(kept[tabId]);
      if (next === kept[tabId]) return;
      if (next) kept[tabId] = next; else delete kept[tabId];
      await chrome.storage.session.set({ kept });
    });
    return keeping;
  }
  const keptFor = async (tabId) => (await chrome.storage.session.get({ kept: {} })).kept[tabId];

  /** The shown component as Developer Assistant takes it: its id, and the pressed element's tag and class names. */
  function selection({ map, app }, { id, element }) {
    if (!map.components.some((component) => component.id === id)) throw new Error('That component is no longer in the UI map.');
    return { component: id, app: app || '', ...(/^rev_[0-9a-f]{32}$/.test(map.revision_id) ? { revision_id: map.revision_id } : {}),
      ...(element ? { element: { tag: String(element.tag || '').slice(0, 80), classes: (Array.isArray(element.classes) ? element.classes : []).slice(0, 12).map((name) => String(name).slice(0, 80)) } } : {}) };
  }

  /** Saves what the panel shows for the developer's own coding agent, one save after another so the newest one stays. With
   * `request`, also what the developer typed for it, and the AI's answer to that. */
  let saving = Promise.resolve();
  function selectFor(loaded, message) {
    const { project, current } = loaded;
    const { text, answer } = message.request || {};
    const body = { ...selection(loaded, message), ...(text ? { request: { text: String(text).slice(0, 4000), ...(answer ? { answer: String(answer).slice(0, 20000) } : {}),
      ...(message.request.problem ? { problem: root.IndexrProblems.wire(message.request.problem) } : {}) } } : {}) };
    saving = saving.catch(() => {}).then(() => read(current, `${encodeURIComponent(project)}/selection`, body));
    return saving.then(() => ({ ok: true }));
  }

  /** One question per port, from the panel: {id, element, question, conversation}. It answers with `text`, `step`, `done` and
   * `error` messages. The developer's token stays here, and the page's origin comes from the browser. */
  function ask(port, helperReady) {
    const stop = new AbortController();
    const awake = setInterval(() => chrome.runtime.getPlatformInfo(() => {}), 20000);   // a quiet minute must not end the worker
    const end = (last) => { clearInterval(awake); if (!stop.signal.aborted) { try { port.postMessage(last); port.disconnect(); } catch (error) { /* closed */ } } };
    port.onDisconnect.addListener(() => { clearInterval(awake); stop.abort(); });
    port.onMessage.addListener(async (message) => {
      try {
        if (!port.sender?.tab || !port.sender.url) throw new Error('Unknown request.');
        const loaded = await mapOfPage(new URL(port.sender.url).origin, await helperReady, false);
        const response = await call(loaded.current, `${encodeURIComponent(loaded.project)}/ask`, { method: 'POST', signal: stop.signal,
          body: { ...selection(loaded, message), question: String(message.question || ''), conversation_id: String(message.conversation || ''),
            ...(message.problem ? { problem: root.IndexrProblems.wire(message.problem) } : {}) } });
        let last = null;
        const feed = root.IndexrAnswer.events((event) => {
          const item = root.IndexrAnswer.shown(event);
          if (item?.type === 'done' || item?.type === 'error') last = last || item;
          else if (item && !stop.signal.aborted) port.postMessage(item);
        });
        const decoder = new TextDecoder();
        const reader = response.body.getReader();
        for (let part = await reader.read(); !part.done; part = await reader.read()) feed(decoder.decode(part.value, { stream: true }));
        end(last || { type: 'error', error: 'The answer stopped before it was finished. Ask again.' });
      } catch (error) { end({ type: 'error', error: stop.signal.aborted ? 'Stopped.' : String(error?.message || error) }); }
    });
  }

  /** `early`: right after a reload, so that errors from the page's first moment are seen; the panel follows when it is ready. */
  async function start(tabId, early = false) {
    let answers = false;
    try { answers = (await config()).sites[new URL((await chrome.tabs.get(tabId)).url).origin]?.answers === true; } catch (error) { /* the panel says it again */ }
    await chrome.scripting.executeScript({ target: { tabId }, world: 'MAIN', files: ['inspect/watch.js', 'inspect/detect.js'], injectImmediately: early });
    if (answers) await chrome.scripting.executeScript({ target: { tabId }, injectImmediately: early, func: () => { document.dispatchEvent(new CustomEvent('indexr-watch', { detail: 'check' })); } });
    await chrome.scripting.executeScript({ target: { tabId }, world: 'ISOLATED', files: ['inspect/bundle.js', 'inspect/answer.js', 'inspect/match.js', 'inspect/problems.js', 'inspect/called.js', 'inspect/screens.js', 'inspect/visit.js', 'inspect/panel.js'] });
  }

  /** Brings the inspector back in a tab that reloaded, on the same origin only. The old page may still answer for a moment,
   * and an address that changes without a reload keeps its panel, so it waits for a page without one. */
  const returning = new Set();
  async function again(tabId) {
    if (returning.has(tabId)) return;
    returning.add(tabId);
    try {
      const wanted = await keptFor(tabId);
      for (let attempt = 0; wanted && attempt < 20; attempt += 1) {
        let page = null;
        try { [{ result: page }] = await chrome.scripting.executeScript({ target: { tabId }, injectImmediately: true, func: () => ({ origin: location.origin, open: Boolean(globalThis.__indexrInspect) }) }); } catch (error) { /* between two pages, or no longer allowed */ }
        if (page && page.origin !== wanted.origin) { await keep(tabId, () => undefined); return; }
        if (page && !page.open) { await start(tabId, true); return; }
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
    } catch (error) { /* the developer can start it again */ } finally { returning.delete(tabId); }
  }

  /** From the panel, a content script: the page's origin comes from the browser, never from the message. */
  async function fromPanel(message, sender, helper) {
    const origin = new URL(sender.url).origin;
    const tabId = sender.tab.id;
    if (message.type === 'inspect:resume') {
      const kept = await keptFor(tabId);
      const site = `${new URL(origin).protocol}//${new URL(origin).hostname}/*`;
      const stays = !chrome.runtime.getURL('').startsWith('moz-extension:') || await chrome.permissions.contains({ origins: [site] }).catch(() => true);
      return { state: kept?.origin === origin ? kept.state : null, stays };
    }
    if (message.type === 'inspect:drop') { await keep(tabId, () => undefined); return { ok: true }; }
    if (message.type === 'inspect:keep' || message.type === 'inspect:reload') {
      await keep(tabId, () => ({ origin, state: message.state }));
      if (message.type === 'inspect:reload') await chrome.tabs.reload(tabId);
      return { ok: true };
    }
    if (message.type === 'inspect:app') {
      const { sites } = await config();
      await save({ sites: { ...sites, [origin]: { ...sites[origin], app: String(message.app || '').slice(0, 200) } } });
    }
    if (message.type === 'inspect:answers') {
      const { sites } = await config();
      await save({ sites: { ...sites, [origin]: { ...sites[origin], answers: message.on === true } } });
      return { ok: true };
    }
    const loaded = await mapOfPage(origin, helper, message.type === 'inspect:open' || message.type === 'inspect:app', message.hints);
    const { project, map } = loaded;
    if (message.type === 'inspect:resolve') {
      const found = root.IndexrMatch.match(message.hints, map);
      const entry = found.chain[found.picked];
      return { ...found, detail: entry?.id ? root.IndexrMatch.detail(map, entry.id) : null };
    }
    if (message.type === 'inspect:component') {
      const detail = root.IndexrMatch.detail(map, message.id);
      return detail ? { detail } : { error: 'That component is no longer in the UI map.' };
    }
    if (message.type === 'inspect:operations') return operationsOf(loaded, message.id);
    if (message.type === 'inspect:screens') return screensOf(loaded, message);
    if (message.type === 'inspect:select') return selectFor(loaded, message);
    if (message.type === 'inspect:handlers') return handlersOf(loaded, message.id);
    if (message.type === 'inspect:problem') return { problem: root.IndexrProblems.describe(map, message.report, origin) };
    if (message.type === 'inspect:seen') return { found: (Array.isArray(message.seen) ? message.seen : []).slice(0, 300).map((entry) => root.IndexrProblems.callsNamed(map, entry?.method, entry?.url)) };
    if (message.type === 'inspect:senders') return root.IndexrProblems.sendersOf(map, message.call || {}, message.stacks);
    if (message.type === 'inspect:usage') return usageOf(loaded, message.id);
    if (message.type === 'inspect:worked') return { key: root.IndexrProblems.requestKey(map, message.report || {}, origin) };
    if (message.type === 'inspect:check') return checkAnswer(loaded, message.report);
    if (message.type === 'inspect:evidence') return evidenceOf(loaded, message.problem, message.issues !== false);
    if (message.type === 'inspect:behind') return { found: root.IndexrMatch.behind(await answerOf(loaded), String(message.method || ''), String(message.url || '')) };
    return { project_id: project, revision: String(map.revision?.commit_sha || map.revision_id || '').replace(/^rev_/, '').slice(0, 8), components: map.components.length,
      apps: (map.apps || []).map((app) => ({ root: app.root, framework: app.meta_framework || app.framework, name: app.name, workspace: app.workspace })),
      answers: loaded.current.sites[origin]?.answers === true,
      app: loaded.chosen ? map.app ?? map.app_root ?? '' : map.workspace_apps?.length ? '' : map.app ?? map.app_root ?? '',
      app_name: (map.apps || []).find((app) => app.name && app.root === map.app)?.name || null, automatic: Boolean(loaded.automatic) };
  }

  /** From the popup. The token is reported as saved or not, never sent back. */
  async function fromPopup(message, helper) {
    const current = await config();
    if (message.type === 'inspect:status') {
      const { project, source } = await projectFor(message.origin, current, helper);
      const address = current.token ? current.address : await offeredAddress(message.origin, helper);
      return { address, connected: Boolean(current.token), project, source };
    }
    if (message.type === 'inspect:projects') {
      if (!current.token) return { projects: [] };
      const response = await call(current, '/projects', { signal: AbortSignal.timeout(10000) })
        .catch((error) => { throw error.status === 404 ? new Error('This Developer Assistant cannot list its projects yet. Update it.') : error; });
      const { projects } = await response.json();
      return { projects: (Array.isArray(projects) ? projects : []).filter((project) => PROJECT.test(project)) };
    }
    if (message.type === 'inspect:save') {
      const address = originOf(message.address);
      if (!address) return { error: 'Enter the address of Developer Assistant, for example http://localhost:3000.' };
      const token = String(message.token || '').trim();
      if (token && !/^ide_[^\s]{8,300}$/.test(token)) return { error: 'An IDE token starts with ide_. Create one in Settings → IDE extension.' };
      if (!token && address !== current.address) return { error: 'Enter a token for this address.' };   // a saved token is never sent to another address
      if (!token && !current.token) return { error: 'Enter an IDE token. Create one in Settings → IDE extension.' };
      const project = String(message.project || '').trim();
      if (project && !PROJECT.test(project)) return { error: 'That is not a project ID.' };
      const sites = { ...current.sites };
      if (project) sites[message.origin] = { ...(sites[message.origin]?.project === project ? sites[message.origin] : {}), project };
      else delete sites[message.origin];
      await save({ address, token: token || current.token, sites });
      return { ok: true };
    }
    if (message.type === 'inspect:start') { await start(message.tabId); return { ok: true }; }
    return { error: 'Unknown request.' };
  }

  root.IndexrInspect = {
    start,
    ask,
    again,
    forget: (tabId) => keep(tabId, () => undefined).catch(() => {}),
    handles: (message) => typeof message?.type === 'string' && message.type.startsWith('inspect:'),
    handle: (message, sender, helper) => (sender.tab && sender.url && !sender.url.startsWith(chrome.runtime.getURL('')) ? fromPanel(message, sender, helper) : fromPopup(message, helper))
      .catch((error) => ({ error: String(error?.message || error) })),
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
