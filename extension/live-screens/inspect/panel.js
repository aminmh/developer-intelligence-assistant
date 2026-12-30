/* The component inspector on the page (isolated world): highlights what the pointer is over, picks a component on press, and
 * shows its UI map details. Injected each time inspecting starts; a second injection turns it off. Everything from the page
 * or the map is written as text, never as HTML. */
(function () {
  'use strict';
  if (globalThis.__indexrInspect) return globalThis.__indexrInspect.close();

  const STYLE = `
    :host { all: initial; position: fixed; inset: 0; width: 100vw; height: 100vh; max-width: none; max-height: none; margin: 0; padding: 0; border: 0;
      background: transparent; overflow: visible; pointer-events: none; z-index: 2147483647; }
    * { box-sizing: border-box; }
    .box { position: fixed; display: none; border: 2px solid #67e8f9; border-radius: 4px; background: rgb(103 232 249 / .12); }
    .box span { position: absolute; left: -2px; bottom: 100%; max-width: 22rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 2px 7px;
      border-radius: 5px 5px 5px 0; background: #0d1226; color: #e6ebf5; font: 600 11px/1.5 ui-monospace, Menlo, Consolas, monospace; }
    .box.low span { bottom: auto; top: 0; }
    .panel { position: fixed; right: 16px; bottom: 16px; display: flex; flex-direction: column; width: 372px; max-width: calc(100vw - 32px); max-height: min(70vh, 640px);
      border: 1px solid rgb(148 163 255 / .28); border-radius: 14px; background: #0d1224; color: #e6ebf5; box-shadow: 0 18px 50px rgb(0 0 0 / .5);
      font: 13px/1.45 Inter, system-ui, -apple-system, "Segoe UI", sans-serif; pointer-events: auto; color-scheme: dark; }
    .panel.left { right: auto; left: 16px; }
    header { display: flex; align-items: center; gap: 6px; padding: 9px 9px 9px 14px; border-bottom: 1px solid rgb(148 163 255 / .14); }
    header b { flex: 1; font-size: 12.5px; }
    button { height: 28px; padding: 0 10px; border: 1px solid rgb(148 163 255 / .25); border-radius: 8px; background: transparent; color: #c6cfe2; font: 600 12px/1 inherit; font-family: inherit; cursor: pointer; }
    button:hover { border-color: #67e8f9; color: #fff; }
    button:focus-visible, select:focus-visible { outline: 2px solid #67e8f9; outline-offset: 1px; }
    button[aria-pressed="true"] { border-color: #67e8f9; background: rgb(103 232 249 / .16); color: #a5f3fc; }
    button.icon { width: 28px; padding: 0; }
    main { padding: 12px 14px 14px; overflow-y: auto; overflow-wrap: anywhere; }
    h2 { margin: 0; font-size: 16px; line-height: 1.3; }
    h3 { margin: 13px 0 5px; font-size: 12px; font-weight: 600; color: #a3aec4; }
    p { margin: 4px 0 0; }
    ul { margin: 0; padding: 0; list-style: none; }
    li + li { margin-top: 6px; }
    .sent li + li { margin-top: 14px; }
    code, .mono { font: 12px/1.5 ui-monospace, Menlo, Consolas, monospace; }
    .dim { color: #94a0b8; font-size: 12px; }
    .warn { margin: 8px 0 0; padding: 7px 10px; border-radius: 8px; background: rgb(251 191 36 / .12); color: #fcd34d; font-size: 12px; }
    .gap { margin-top: 9px; }
    .answer { margin: 3px 0 0; padding-left: 9px; border-left: 2px solid rgb(103 232 249 / .45); }
    .ask { margin: 11px 0 0; padding: 10px; border: 1px solid rgb(148 163 255 / .2); border-radius: 10px; background: #111830; }
    textarea { display: block; width: 100%; min-height: 56px; max-height: 180px; padding: 7px 9px; border: 1px solid rgb(148 163 255 / .25); border-radius: 8px; background: #0d1224;
      color: #e6ebf5; font: 13px/1.45 inherit; font-family: inherit; resize: vertical; }
    textarea:focus-visible { outline: 2px solid #67e8f9; outline-offset: 1px; }
    textarea::placeholder { color: #94a0b8; }
    .ask .row { margin-top: 8px; }
    .turn { margin-bottom: 12px; padding-bottom: 10px; border-bottom: 1px solid rgb(148 163 255 / .14); }
    .question { font-weight: 600; white-space: pre-wrap; }
    .turn pre { margin: 7px 0 0; padding: 8px 10px; border-radius: 8px; background: #0a0e1c; overflow-x: auto; white-space: pre; overflow-wrap: normal; font: 12px/1.5 ui-monospace, Menlo, Consolas, monospace; }
    .turn p, .turn .item { margin: 7px 0 0; }
    .turn .item { display: flex; gap: 7px; }
    .turn code { padding: 0 4px; border-radius: 4px; background: rgb(148 163 255 / .14); }
    button.main { border-color: #67e8f9; background: #67e8f9; color: #0d1224; }
    button.main:hover { background: #a5f3fc; color: #0d1224; }
    button:disabled { opacity: .55; cursor: default; }
    button.alert { border-color: #fb7185; color: #fecdd3; }
    .problem { margin: 8px 0 0; padding: 9px 11px; border: 1px solid rgb(251 113 133 / .35); border-radius: 10px; background: rgb(251 113 133 / .07); }
    .problem.better { border-color: rgb(110 231 183 / .4); background: rgb(110 231 183 / .06); }
    .problem .mono b { color: #fecdd3; }
    .problem.better .mono b { color: #a7f3d0; }
    .good { color: #a7f3d0; font-size: 12px; }
    .fair { color: #fcd34d; font-size: 12px; }
    .poor { color: #fda4af; font-size: 12px; }
    [hidden] { display: none !important; }
    .tabs { display: flex; gap: 20px; margin: 6px -14px 18px; padding: 0 14px; border-bottom: 1px solid rgb(148 163 255 / .16); }
    .tab { height: auto; margin-bottom: -1px; padding: 9px 0 12px; border: 0; border-bottom: 2px solid transparent; border-radius: 0; color: #94a0b8; font-size: 13px; }
    .tab:hover { border-color: rgb(148 163 255 / .4); }
    .tab[aria-selected="true"] { border-color: #67e8f9; color: #fff; }
    [role="tabpanel"] > h3:first-child { margin-top: 0; }
    .lead { display: flex; align-items: flex-end; gap: 10px; }
    .lead > :first-child { flex: 1; min-width: 0; }
    .lead b { font-weight: 600; }
    .lead button { flex: none; }
    .metric { padding: 10px 0; }
    .metric + .metric { border-top: 1px solid rgb(148 163 255 / .16); }
    .big { flex: none; font-size: 22px; line-height: 1.15; font-weight: 600; font-variant-numeric: tabular-nums; }
    .none { color: #94a0b8; }
    .scale { position: relative; display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 3px; height: 6px; margin: 9px 0 6px; }
    .scale i { border-radius: 3px; background: rgb(52 211 153 / .55); }
    .scale i:nth-child(2) { background: rgb(251 191 36 / .55); }
    .scale i:nth-child(3) { background: rgb(251 113 133 / .55); }
    .dot { position: absolute; top: -5px; width: 16px; height: 16px; margin-left: -8px; border: 3px solid #0d1224; border-radius: 50%; background: #fff; box-shadow: inset 0 0 0 2px currentColor; transition: left .35s; }
    .tick { position: absolute; top: -5px; width: 2px; height: 16px; margin-left: -1px; border-radius: 1px; background: #c6cfe2; }
    .key { display: flex; flex-wrap: wrap; gap: 4px 16px; }
    .key > span { display: inline-flex; align-items: center; gap: 7px; }
    .key .sample { position: static; margin: 0; }
    .key .dot { width: 8px; height: 8px; border: 0; box-shadow: none; }
    .key .tick { height: 12px; }
    hr { height: 1px; margin: 12px 0 11px; border: 0; background: rgb(148 163 255 / .16); }
    table { width: 100%; margin-top: 9px; border-collapse: collapse; table-layout: fixed; font-variant-numeric: tabular-nums; }
    th { padding: 0 0 6px; color: #94a0b8; font-size: 11px; font-weight: 400; text-align: right; }
    td { padding: 9px 0; border-top: 1px solid rgb(148 163 255 / .16); font-size: 13px; font-weight: 600; text-align: right; vertical-align: top; }
    td[class] { font-size: 13px; }
    th:first-child, td:first-child { width: 40%; padding-right: 8px; font-weight: 400; text-align: left; }
    small { display: block; font-size: 11px; font-weight: 400; }
    @media (prefers-reduced-motion: reduce) { .dot { transition: none; } }
    a { color: #a5f3fc; }
    details { margin-top: 4px; }
    summary { cursor: pointer; }
    summary:focus-visible { outline: 2px solid #67e8f9; outline-offset: 1px; border-radius: 4px; }
    details > p { margin-left: 14px; }
    p + .row { margin-top: 6px; }
    .method { font-weight: 700; color: #67e8f9; }
    .row { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
    .chip { height: auto; padding: 3px 9px; border-radius: 999px; font: 12px/1.4 ui-monospace, Menlo, Consolas, monospace; text-align: left; overflow-wrap: anywhere; }
    span.chip { border: 1px solid rgb(148 163 255 / .16); color: #c6cfe2; }
    .chip[aria-current="true"] { border-color: #67e8f9; color: #a5f3fc; }
    select { max-width: 100%; height: 28px; border: 1px solid rgb(148 163 255 / .25); border-radius: 8px; background: #111830; color: #e6ebf5; font: inherit; font-size: 12px; }
  `;

  const h = (tag, props, ...children) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (typeof value === 'function') node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    }
    node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
    return node;
  };

  const host = document.createElement('indexr-inspector');
  const shadow = host.attachShadow({ mode: 'closed' });
  try {
    const sheet = new CSSStyleSheet();                                    // not subject to the page's Content-Security-Policy
    sheet.replaceSync(STYLE);
    shadow.adoptedStyleSheets = [sheet];
  } catch (error) { shadow.append(h('style', null, STYLE)); }              // Firefox: no adopted sheets from a content script
  const label = h('span');
  const box = h('div', { class: 'box' }, label);
  const body = h('main', { 'aria-live': 'polite' });
  const toggle = h('button', { type: 'button', 'aria-pressed': 'true', title: 'While selecting, presses pick a component instead of using the page', onclick: () => select(!selecting) }, 'Selecting');
  const listButton = h('button', { type: 'button', 'aria-pressed': 'false', title: 'Failed requests and errors on this page', onclick: () => (view.name === 'problems' ? back() : showProblems()) }, 'Problems');
  const panel = h('section', { class: 'panel', role: 'region', 'aria-label': 'Component inspector' },
    h('header', null, h('b', null, 'Inspector'), listButton, toggle,
      h('button', { type: 'button', class: 'icon', title: 'Move to the other side', 'aria-label': 'Move to the other side', onclick: () => panel.classList.toggle('left') }, '⇄'),
      h('button', { type: 'button', class: 'icon', title: 'Close (Esc)', 'aria-label': 'Close', onclick: () => close() }, '✕')),
    body);
  shadow.append(box, panel);
  host.style.visibility = 'hidden';                                        // until resume() knows whether the page was reloaded for it
  document.documentElement.append(host);
  /** The top layer, so the panel also shows above a page's modal dialog. */
  const raise = () => { try { host.popover = 'manual'; if (host.matches(':popover-open')) host.hidePopover(); host.showPopover(); } catch (error) { /* z-index only */ } };
  raise();

  let selecting = true;
  let hovered = null;
  let asked = 0;                                                          // drops an answer that a newer pick has overtaken
  let project = null;
  let chain = [];
  let view = { name: 'intro' };                                            // what the panel shows, and the component's id

  const ask = async (message) => {
    try { return (await chrome.runtime.sendMessage(message)) || { error: 'Developer Assistant did not answer. Try again.' }; }
    catch (error) { return { error: 'The extension was updated or reloaded. Reload this page and start again.' }; }
  };

  function detect(element) {
    let answer = null;
    const listen = (event) => { try { answer = JSON.parse(event.detail); } catch (error) { answer = null; } };
    document.addEventListener('indexr-inspect-answer', listen, { once: true });
    element.dispatchEvent(new CustomEvent('indexr-inspect', { bubbles: true, composed: true }));
    document.removeEventListener('indexr-inspect-answer', listen);
    return answer || { framework: null, build: null, hints: [] };
  }

  /** Angular before 17 tells a class's name but not its file; the dev server's scripts do. They are read once each, when needed. */
  const scripts = new Map();
  async function withFiles(found) {
    if (found.framework !== 'angular' || found.hints.every((hint) => hint.file)) return found.hints;
    const urls = new Set([...document.scripts].map((script) => script.src));
    for (const entry of performance.getEntriesByType('resource')) if (entry.initiatorType === 'script') urls.add(entry.name);
    await Promise.all([...urls].map(async (url) => {
      let own = false;
      try { const parsed = new URL(url); own = parsed.origin === location.origin && !/\/(vendor|polyfills|runtime|styles)\.js$/.test(parsed.pathname); } catch (error) { /* not an address */ }
      if (!own || scripts.has(url)) return;
      scripts.set(url, []);
      try { scripts.set(url, globalThis.IndexrBundle.classesIn(await (await fetch(url, { cache: 'force-cache' })).text())); } catch (error) { scripts.delete(url); }
    }));
    const classes = [...scripts.values()].flat();
    return found.hints.map((hint) => (hint.file ? hint : { ...hint, file: globalThis.IndexrBundle.fileOf(classes, hint) }));
  }

  const fileName = (file) => String(file || '').split(/[\\/]/).pop();
  function highlight(element) {
    if (element === hovered) return;
    hovered = element;
    const rect = element?.getBoundingClientRect();
    if (!rect || !(rect.width || rect.height)) { box.style.display = 'none'; return; }
    const own = detect(element).hints.find((hint) => !/node_modules\//.test(hint.file || ''));
    label.textContent = own ? own.name || fileName(own.file) : element.localName;
    Object.assign(box.style, { display: 'block', left: `${rect.left}px`, top: `${rect.top}px`, width: `${rect.width}px`, height: `${rect.height}px` });
    box.classList.toggle('low', rect.top < 24);
  }

  // --- what the panel shows
  const show = (...children) => { view = { name: 'other' }; listButton.setAttribute('aria-pressed', 'false'); body.replaceChildren(...children.flat().filter(Boolean)); body.scrollTop = 0; };
  const section = (title, content, empty) => [h('h3', null, title), content || h('p', { class: 'dim' }, empty)];
  const chips = (items) => items.length ? h('div', { class: 'row' }, items.map((item) => h('button', { type: 'button', class: 'chip', onclick: () => open(item.id) }, item.name))) : null;

  /** The whole workspace stands for "work it out from the page". */
  const appLabel = (app) => app.name || (project.apps.some((item) => item.workspace === app.root)
    ? `This page's application${project.automatic && project.app_name ? ` (${project.app_name})` : ''}` : `${app.root || '(project root)'} · ${app.framework}`);

  function appChoice() {
    if (!project || project.apps.length < 2) return null;
    return h('p', null, h('select', { 'aria-label': 'Application', onchange: async (event) => { await load({ type: 'inspect:app', app: event.target.value }); } },
      project.apps.map((app) => h('option', { value: app.root, selected: app.root === project.app }, appLabel(app)))));
  }

  function intro() {
    if (project?.error) return show(h('h2', null, 'Not connected'), h('p', { class: 'warn' }, project.error));
    show(h('h2', null, 'Pick a component'), h('p', { class: 'dim' }, 'Press any part of the page. Turn off Selecting to use the page, and press Esc to stop.'),
      problems.length > 0 && h('div', { class: 'row gap' }, h('button', { type: 'button', class: 'alert', onclick: () => showProblems() }, `See ${plural(problems.length, 'problem')} on this page`)),
      project && h('p', { class: 'dim' }, `${project.project_id}${project.app_name ? ` · ${project.app_name}` : ''} · ${project.components} components · indexed revision ${project.revision}`), appChoice());
    view = { name: 'intro' };
  }

  function around(currentId, currentIndex) {
    if (chain.length < 2) return null;
    const rows = chain.map((entry, index) => {
      const current = index === currentIndex || (currentIndex === undefined && entry.id !== undefined && entry.id === currentId);
      return entry.state === 'mapped'
        ? h('button', { type: 'button', class: 'chip', 'aria-current': current ? 'true' : null, onclick: () => open(entry.id) }, entry.name)
        : h('span', { class: 'chip', 'aria-current': current ? 'true' : null, title: entry.state === 'outside' ? 'Not in this project\'s UI map' : entry.file }, entry.name || fileName(entry.file) || '(unnamed)');
    });
    return section('Inside, from the page down', h('div', { class: 'row' }, rows.reverse().flatMap((row, index) => (index ? [h('span', { class: 'dim' }, '›'), row] : [row]))));
  }

  const plural = (count, word, many = `${word}s`) => `${count} ${count === 1 ? word : many}`;
  const names = (items) => items.slice(0, 3).map((item) => item.name).join(', ') + (items.length > 3 ? ` and ${items.length - 3} more` : '');

  /** The screens a change reaches, and what the map cannot follow to a screen: a short list must not look complete. */
  function reach(item) {
    const { mixed, screens, containers, opened, layouts, unused, unused_note: unusedNote, has_routes: hasRoutes } = item.impact;
    const inside = containers ? `, through ${plural(containers, 'component')} that contain${containers === 1 ? 's' : ''} it` : '';
    const lines = [];
    if (screens.length) lines.push(h('p', null, h('b', null, `Reaches ${mixed ? 'up to ' : ''}${plural(screens.length, 'screen')}`), `${inside}.`), screenChips(screens),
      mixed > 0 && h('p', { class: 'warn' }, `This project's UI map covers ${mixed} applications together, so this list includes screens of the others.`));
    else if (unused) lines.push(h('p', null, h('b', null, 'Nothing in the project uses it.')), unusedNote && h('p', { class: 'dim' }, unusedNote));
    else if (!hasRoutes) lines.push(h('p', null, `This project has no client routes in the UI map, so its screens cannot be listed${containers ? `. ${plural(containers, 'component')} contain${containers === 1 ? 's' : ''} it` : ''}.`));
    else if (!opened.length && !layouts.length) lines.push(h('p', null, 'No screen in the UI map renders it.'));
    if (hasRoutes && !unused) {
      const self = opened.some((entry) => entry.id === item.id);
      const others = opened.filter((entry) => entry.id !== item.id);
      if (self) lines.push(h('p', { class: 'warn' }, 'Code opens it, for example as a dialog. The UI map does not know on which screens.'));
      if (others.length) lines.push(h('p', { class: 'warn' }, `${screens.length ? 'Also shown' : 'Shown'} through ${names(others)}, which code opens, for example as a dialog. The UI map does not know on which screens.`));
      if (layouts.length) lines.push(h('p', { class: 'warn' }, `${layouts.some((entry) => entry.id === item.id) ? 'It is around other screens' : `It is inside ${names(layouts)}, which is around other screens`}, so a change can show on any of them.`));
    }
    return lines.filter(Boolean);
  }
  function screenChips(screens) {
    const row = h('div', { class: 'row' });
    const fill = (shown) => row.replaceChildren(...shown.map((path) => h('span', { class: 'chip' }, path)),
      ...(shown.length < screens.length ? [h('button', { type: 'button', class: 'chip', onclick: () => fill(screens) }, `Show all ${screens.length}`)] : []));
    fill(screens.length > 8 ? screens.slice(0, 6) : screens);
    return row;
  }

  // --- Requests: what the page really sent, out of everything the code can send
  const seen = new Map();                                                  // the page's requests since it loaded (called.js)
  let lost = false;                                                        // the browser's own list was full before the inspector opened
  let sent = null;                                                         // the Requests section that is shown now
  const timings = [];                                                      // trace IDs the back end gave, and answers from inside the browser
  const timer = new PerformanceObserver((list) => list.getEntries().forEach((entry) => globalThis.IndexrCalled.noteTiming(timings, entry)));
  try { timer.observe({ type: 'resource', buffered: true }); } catch (error) { /* without it, requests are matched by time */ }
  const timingOf = (entry) => globalThis.IndexrCalled.timingOf(timings, entry);
  let sorting = 0;
  /** After new requests: finds which of the UI map's they are, and draws the section again. */
  function sentMore() {
    if (!sent || sorting) return;
    sorting = setTimeout(async () => {
      const fresh = [...seen.values()].filter((entry) => !entry.calls);
      const reply = fresh.length ? await ask({ type: 'inspect:seen', seen: fresh.map(({ method, url }) => ({ method, url })) }) : { found: [] };
      sorting = 0;
      (reply.found || []).forEach((found, index) => Object.assign(fresh[index], found));
      if (sent?.node.isConnected) sent.draw(); else sent = null;
      if (!reply.error && [...seen.values()].some((entry) => !entry.calls)) sentMore();
    }, 250);
  }

  const MAX_CONFIRMED = 8;                                                 // looked up without a press, per component shown
  let turnToConfirm = Promise.resolve();
  /** Looks for a request the page sent in the linked back end's OpenTelemetry data, one after another. A recent one may not
   * be stored yet, so it is looked for again after 5 and 15 seconds. */
  function confirm(row) {
    const { last } = row;
    const { start } = last;
    const problem = globalThis.IndexrCalled.lookupOf(row);
    const mine = last.proof = { at: last.at, loading: true };
    const current = () => last.proof === mine && host.isConnected && sent?.node.isConnected;
    const read = async (waits) => {
      if (!current()) { if (last.proof === mine) last.proof = null; return; }
      // The browser measures a request when its whole answer has arrived, a moment after the page got it.
      for (let tries = 0; tries < 4 && !last.earlier && last.start === start && !timingOf(last); tries += 1) await new Promise((resolve) => setTimeout(resolve, 150));
      const timing = timingOf({ mark: last.mark, start });
      if (timing?.inside) { Object.assign(mine, { loading: false, inside: true, back_ends: [] }); if (sent?.node.isConnected) sent.draw(); return; }
      const reply = await ask({ type: 'inspect:evidence', problem: { ...problem, ...(timing?.trace ? { trace: timing.trace } : {}) }, issues: false });
      const again = !reply.error && waits.length > 0 && reply.evidence.back_ends.some((entry) => entry.retry);
      Object.assign(mine, { loading: false, error: reply.error || null, back_ends: reply.evidence?.back_ends || [], hidden: reply.evidence?.hidden || 0, waiting: again });
      if (sent?.node.isConnected) sent.draw();
      if (again) setTimeout(() => read(waits.slice(1)), waits[0]);
    };
    turnToConfirm = turnToConfirm.then(() => read(Date.now() - last.at < 20000 ? [5000, 10000] : []));
  }

  /** Finds which component sent a request, from the call stacks it was sent with. Scripts are read for it, so only for
   * requests that are shown. */
  async function findSenders(row, entry) {
    const open = [...entry.from.values()].filter((item) => !item.asked);
    open.forEach((item) => { item.asked = true; });
    const stacks = await Promise.all(open.map((item) => (item.frames ? filesOf(item.frames) : [])));
    const reply = await ask({ type: 'inspect:senders', call: { method: row.call.method, url: row.call.url }, stacks });
    if (reply.error) return;
    open.forEach((item, index) => { item.sender = reply.senders[index] || null; });
    const all = [...entry.from.values()];
    entry.senders = [...new Map(all.filter((item) => item.sender).map((item) => [item.sender.id, item.sender])).values()];
    entry.unknown = all.some((item) => !item.sender);
    const here = entry.senders.length ? [] : onPage(reply.candidates);
    entry.probable = here.length === 1 ? here[0] : null;
    if (sent?.node.isConnected) sent.draw();
  }
  function sentBy(row, item) {
    if (row.fits.some((entry) => entry.senders === undefined)) return null;
    const name = (one) => (one.id === item.id ? h('b', null, one.name) : h('button', { type: 'button', class: 'chip', onclick: () => open(one.id) }, one.name));
    const senders = [...new Map(row.fits.flatMap((entry) => entry.senders).map((one) => [one.id, one])).values()];
    const list = senders.flatMap((one, index) => (index ? [h('span', { class: 'dim' }, 'and'), name(one)] : [name(one)]));
    const some = row.fits.some((entry) => entry.unknown);
    if (senders.length) return h('div', { class: 'row' }, h('span', { class: 'dim' }, 'Sent by'), list, some && h('span', { class: 'dim' }, row.fits.some((entry) => entry.earlier) ? '· earlier ones are not known' : 'and code that the call stack does not name'));
    const probable = row.fits.map((entry) => entry.probable).find(Boolean);
    if (probable) return h('div', { class: 'row' }, h('span', { class: 'dim' }, 'Probably sent by'), name(probable), h('span', { class: 'dim' }, 'the only one on the page whose code can'));
    return h('div', { class: 'dim' }, row.last.earlier ? 'Reload the page with the inspector open to see which component sent it.' : 'The call stack does not show which component sent it.');
  }

  /** When a route was last recorded, whoever called it. */
  function lastUsed(entry, usage) {
    const row = usage?.[entry.back_end];
    const route = row?.available && row.routes[entry.route];
    if (!route) return null;
    const days = Math.round(row.hours / 24);
    const span = days > 1 ? `${days} days` : `${row.hours} hours`;
    const young = row.since && Date.now() - row.since < row.hours * 3600000 * 0.95;
    const within = young ? `since the first recorded request on ${new Date(row.since).toLocaleDateString([], { day: 'numeric', month: 'long' })}` : `in the last ${span}`;
    return h('div', null, route.requests ? [h('b', null, `Last recorded ${ago(route.last)}`), h('span', { class: 'dim' }, ` · ${plural(route.requests, 'request')} ${within}`)] : h('span', { class: 'dim' }, `Not recorded ${within}`));
  }

  /** The back-end code of one request: what OpenTelemetry recorded, else what the code says can answer it. */
  function answeredBy(row, possible, backEnds, usage) {
    const proof = row?.last.proof;
    const recorded = (proof?.back_ends || []).filter((entry) => entry.request || entry.candidates?.length);
    const code = (entry, lead, ...more) => h('div', { class: 'answer' }, h('span', { class: 'dim' }, lead), h('b', { class: 'mono' }, entry.handler),
      h('div', { class: 'dim' }, `${entry.back_end || entry.project_id} · ${entry.file ? `${entry.file}${entry.line ? `:${entry.line}` : ''}` : 'its code is not in the project'}`), more);
    if (recorded.length) {
      return recorded.map((entry) => {
        const one = entry.request;
        const facts = one && queries(one).filter(Boolean);
        return code(entry, '→ ', h('div', { class: 'good' }, '✓ Recorded by OpenTelemetry', one?.matched_by === 'trace' ? h('span', { class: 'dim', title: 'The back end gave this request\'s trace ID to the page' }, ' · exactly this request') : one && h('span', { class: 'dim', title: 'The back end gives no trace ID, so another request to this route at the same moment can be taken for it' }, ' · matched by time'),
            proof.at !== row.last.at && h('span', { class: 'dim' }, ` · the one sent at ${clockTime(proof.at)}`)),
          one ? h('div', null, result(one)) : h('div', { class: 'dim' }, `${entry.fits} recorded requests of this route fit it in time, so its own figures are not certain.`),
          facts?.length > 0 && h('details', { open: row.last.open, ontoggle: (event) => { row.last.open = event.target.open; } }, h('summary', { class: 'dim' }, 'Its queries'), facts));
      });
    }
    const lines = !possible ? [] : possible.length ? possible.map((entry) => code(entry, entry.possible ? 'possibly ' : '→ ', !row && lastUsed(entry, usage)))
      : [h('div', { class: 'dim' }, `No route in ${backEnds.join(' or ')} answers this.`)];
    if (!proof) return row?.sure && globalThis.IndexrCalled.lookupOf(row) ? [...lines, h('div', { class: 'row gap' }, h('button', { type: 'button', class: 'chip', onclick: () => { confirm(row); sent?.draw(); } }, 'Look for it in OpenTelemetry'))] : lines;
    const say = proof.inside ? ['Answered inside the browser, from its cache, so it did not reach the back end.'] : proof.loading ? ['Looking for it in OpenTelemetry…'] : proof.error ? [`OpenTelemetry data could not be read: ${proof.error}`] : proof.waiting ? ['Not in OpenTelemetry yet. Looking again in a few seconds…']
      : !proof.back_ends.length ? [proof.hidden ? 'It is answered by a back end you cannot open in Developer Assistant.' : null]
        : [...new Set(proof.back_ends.flatMap((entry) => entry.missing || []))].map((line) => (/^No stored request/.test(line) ? 'OpenTelemetry has no record of this request.' : line));
    return [...lines, ...say.filter(Boolean).map((line) => h('div', { class: 'dim' }, line))];
  }
  const clockTime = (at) => new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

  /** The component's requests: the ones the page sent first, then the others its code can make. */
  function requests(item) {
    sent = null;
    if (!item.requests.length) return section('Requests', null, 'This component makes no requests itself or through the modules it imports.');
    for (const entry of seen.values()) if (entry.proof && (entry.proof.at !== entry.at || entry.proof.loading || entry.proof.waiting || entry.proof.error)) entry.proof = null;
    let handlers = null, unfold = null, automatic = 0, usage = null, usageNote = null;
    const status = h('p', { class: 'dim' }, 'Finding the back-end code that answers them. The first time can take a minute…');
    const top = h('div'), rest = h('ul'), restTitle = h('summary', { class: 'dim' });
    const others = h('details', { class: 'gap' }, restTitle, rest);
    restTitle.addEventListener('click', () => { unfold = !others.open; });
    const line = (call, row) => h('li', null, h('div', { class: 'mono' }, h('span', { class: 'method' }, call.method), ` ${call.url}`),
      row && h('div', null, h('span', { class: row.last.status >= 400 ? 'poor' : 'good' }, row.last.status || (row.last.earlier ? 'Sent' : 'No answer')), h('span', { class: 'dim' }, ` in ${time(row.last.ms)} · at ${clockTime(row.last.at)}`,
        row.count > 1 && ` · ${row.count} times${row.addresses > 1 ? `, ${row.addresses} addresses` : ''}`, row.last.earlier ? ' · before the inspector opened' : row.last.at < opened && ' · before the page\'s address changed')),
      row && sentBy(row, item),
      row && !row.sure && h('div', { class: 'dim' }, 'Possibly this one: the address also fits another request in the code.'),
      h('div', { class: 'dim' }, call.at, call.direct ? '' : ' · through imports', call.dynamic ? ' · address built at run time, so it cannot be recognized' : ''),
      empties.has(`${call.method} ${call.url}`) && h('div', { class: 'dim' }, 'Its last answer had an empty list: ', marked(empties.get(`${call.method} ${call.url}`).map((path) => `\`${path}\``).join(', '))),
      answeredBy(row, handlers?.requests[item.requests.indexOf(call)], handlers?.back_ends, usage));
    let drawn = '';
    const draw = () => {
      const { called, rest: left } = globalThis.IndexrCalled.split(item.requests, seen);
      for (const row of called) if (!row.last.proof && automatic < MAX_CONFIRMED && globalThis.IndexrCalled.lookupOf(row)) { automatic += 1; confirm(row); }
      for (const row of called) for (const entry of row.fits) if ([...entry.from.values()].some((place) => !place.asked)) findSenders(row, entry);
      const state = JSON.stringify([called, left.length, handlers, usage, usageNote, opened, lost, [...empties]]);
      if (state === drawn) return;                                         // nothing new: keep what the developer reads or has focused
      drawn = state;
      top.replaceChildren(...[called.length ? h('ul', { class: 'sent' }, called.map((row) => line(row.call, row))) : h('p', { class: 'dim' }, 'The page has sent none of these since it loaded. The app may use an answer it already has.'),
        lost && h('p', { class: 'dim' }, 'The page sent more requests than the browser lists, so some from before the inspector opened can be missing. Reload the page with the inspector open to see them all.')].filter(Boolean));
      others.hidden = !left.length;
      others.open = unfold ?? !called.length;
      restTitle.textContent = `In the code, not sent since the page loaded: ${left.length}`;
      rest.replaceChildren(...left.map((call) => line(call, null)), ...(left.length && (usage || usageNote) ? [h('li', { class: 'dim' }, usageNote || 'Recorded by OpenTelemetry in the back end, for any page or client. An endpoint that was not recorded can still be in use.')] : []));
    };
    /** Read when the other requests are looked at: until then nobody needs it. */
    const readUsage = async () => {
      if (!others.open || others.hidden || !handlers || usage || usageNote) return;
      usageNote = 'Reading when they were last used…';
      const reply = await ask({ type: 'inspect:usage', id: item.id });
      const known = Object.entries(reply.usage || {});
      usage = known.some(([, row]) => row.available) ? reply.usage : null;
      const missing = known.filter(([, row]) => !row.available).map(([name, row]) => `${name}: ${row.reason}`);
      usageNote = usage ? null : `When they were last used is not known. ${reply.error || missing.join(' ')}`.trim();
      if (node.isConnected) draw();
    };
    others.addEventListener('toggle', readUsage);
    ask({ type: 'inspect:handlers', id: item.id }).then((reply) => {
      if (!status.isConnected) return;
      const say = (message) => { status.textContent = message; };
      if (reply.error) return say(`The back-end code could not be read: ${reply.error}`);
      if (reply.state === 'none') return say('No back end is known for this project. Attach its API contract, or link the back end under API contracts.');
      if (reply.state === 'hidden') return say('Your token cannot read the back-end project, so its code is not shown.');
      if (reply.state === 'unavailable') return say(`The back-end code could not be read. ${reply.reasons.join(' ')}`);
      status.remove();
      handlers = reply;
      draw();
      readUsage();
    });
    const node = h('div', { 'aria-live': 'off' }, status, top, others);
    sent = { node, draw };
    setTimeout(() => { if (sent?.node === node && node.isConnected) { draw(); sentMore(); } }, 0);
    return section('Requests', node);
  }

  /** Filled in after the details show: matching requests to contracts can take a while. */
  function operations(item) {
    const place = h('div', { class: 'gap' }, h('p', { class: 'dim' }, 'Matching its requests to API contracts…'));
    ask({ type: 'inspect:operations', id: item.id }).then((reply) => {
      if (!place.isConnected) return;
      if (reply.error) place.replaceChildren(h('p', { class: 'dim' }, `API operations could not be read: ${reply.error}`));
      else if (!reply.operations.length) place.replaceChildren(h('p', { class: 'dim' }, 'None of its requests match an API contract attached to this project.'));
      else {
        place.replaceChildren(h('p', null, h('b', null, `Calls ${plural(reply.operations.length, 'API operation')}`)),
          h('ul', null, reply.operations.map((entry) => h('li', null, h('div', { class: 'mono' }, entry.operation), h('div', { class: 'dim' }, entry.contract)))));
      }
    });
    return place;
  }

  /** The visit that is going on, measured here: the only figures that can show what the last edit did. */
  const basePath = () => (document.querySelector('base[href]') ? new URL(document.baseURI).pathname : '');
  /** The browser reports the panel with its shadow around it (18 px down, 50 px wide), so its rectangle is larger than the
   * panel's own. The panel grows upwards, so only its sides say something. */
  const SHADOW = 80;
  const inPanel = (rect) => { const own = panel.getBoundingClientRect(); return rect.left >= own.left - SHADOW && rect.right <= own.right + SHADOW; };
  const visit = globalThis.IndexrVisit.watch(window, { inPanel, own: (event) => ours(event) || (selecting && !event.type.startsWith('key')), changed: () => drawVisit(),
    path: (url = location) => globalThis.IndexrScreens.viewPath(url.pathname, url.hash, basePath()) });
  const GRADES = { good: 'good', fair: 'needs improvement', poor: 'poor' };
  const pagePath = () => globalThis.IndexrScreens.viewPath(location.pathname, location.hash, basePath());
  /** One figure of this visit on a scale from good to poor, with the usual one of the page as a thin line. Its nodes stay, so the dot moves. */
  const metric = (title, name) => {
    const note = h('div', { class: 'dim' }), value = h('div', { class: 'big' }), dot = h('span', { class: 'dot' }), tick = h('span', { class: 'tick' }), usual = h('div', { class: 'dim' });
    const place = (node, vital) => { node.hidden = !vital?.grade; if (vital?.grade) node.style.left = `${Math.min(98, Math.max(2, vital.at))}%`; };
    return {
      node: h('div', { class: 'metric' }, h('div', { class: 'lead' }, h('div', null, h('b', null, title), ' ', h('span', { class: 'dim' }, name), note), value),
        h('div', { class: 'scale', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'), tick, dot), usual),
      draw(vital, hint, recorded) {
        value.textContent = vital.text;
        value.className = `big ${vital.grade || 'none'}`;
        note.textContent = vital.grade ? GRADES[vital.grade][0].toUpperCase() + GRADES[vital.grade].slice(1) : hint;
        note.className = vital.grade || 'dim';
        dot.className = `dot ${vital.grade || ''}`;
        place(dot, vital);
        place(tick, recorded);
        usual.textContent = recorded?.grade ? `Usually ${recorded.text}${recorded.grade === 'good' ? '' : `, ${GRADES[recorded.grade]}`}` : '';
        usual.hidden = !recorded?.grade;
      },
    };
  };
  const metrics = [metric('Loading', 'LCP'), metric('Response', 'INP'), metric('Stability', 'CLS')];
  const visitPath = h('div', { class: 'dim mono' });
  const visitPlace = h('div', { 'aria-live': 'off' }, h('div', { class: 'lead' }, h('div', null, h('b', null, 'This page now'), visitPath),
    h('button', { type: 'button', title: 'Loads the page again and brings the inspector back', onclick: () => reload() }, '↻ Reload and measure')), metrics.map((item) => item.node));
  let drawn = '', page = null, measured = pagePath(), readMetrics = () => {};      // `page`: the recorded figures of the page's own screen
  function drawVisit() {
    if (measured !== pagePath()) { measured = pagePath(); page = null; readMetrics(); }
    const now = visit.read();
    const vitals = globalThis.IndexrScreens.vitals(now);
    const state = JSON.stringify([now.since, vitals, selecting, page, measured]);
    if (state === drawn) return;
    drawn = state;
    visitPath.textContent = `${page?.path || measured}${now.since === 'opened' ? ' · since the inspector opened' : ''}`;
    const hints = [now.since === 'load' ? 'Not reported by the browser' : 'Measured on a full page load only', selecting ? 'Turn off Selecting and use the page' : 'Press or type on the page', 'Not measured by this browser'];
    metrics.forEach((item, index) => item.draw(vitals[index], hints[index], page?.views ? page.vitals[index] : null));
  }

  /** The Performance tab: this visit, then Live's figures for the component's other screens, filled in when they are read. */
  function performanceOf(item) {
    const key = h('div', { class: 'key dim' }), rest = h('div');
    readMetrics = () => {
      if (!rest.isConnected) return;
      const path = pagePath();
      key.replaceChildren('Reading the recorded views…');
      ask({ type: 'inspect:screens', id: item.id, place: { path: location.pathname, hash: location.hash, base: basePath() } }).then((reply) => {
        if (!rest.isConnected || path !== pagePath()) return;              // another component or screen is asked for by now
        page = reply.page || null;
        drawVisit();
        const period = reply.hours ? ` in the last ${plural(reply.hours, 'hour')}` : '';
        key.replaceChildren(...(page?.views ? [h('span', null, h('span', { class: 'dot sample' }), 'This visit'), h('span', null, h('span', { class: 'tick sample' }), `Usual, from ${plural(page.views, 'view')}${period}`)]
          : page ? [`No recorded views of this page${period}.`] : []));
        const message = (title, text) => [h('hr'), h('b', null, title), h('p', { class: 'dim' }, text)];
        if (reply.error) return rest.replaceChildren(...message('Recorded views could not be read', reply.error));
        if (reply.state === 'unknown') return rest.replaceChildren();
        if (reply.state === 'off') return rest.replaceChildren(...message('No recorded views', reply.reason));
        if (reply.state === 'unavailable') return rest.replaceChildren(...message('Recorded views could not be read', reply.reason));
        if (reply.state === 'empty') return rest.replaceChildren(...message(`No recorded views${period || ' yet'}`, 'Register this address in the UI map\'s Live tab, then press "Track this site" in the extension.'));
        const cell = (vital) => h('td', { class: vital.grade || 'none' }, vital.text, vital.grade && vital.grade !== 'good' && h('small', null, vital.grade === 'poor' ? 'poor' : 'needs work'));
        const row = (screen) => h('tr', null, h('td', null, h('span', { class: 'mono' }, screen.path), h('small', { class: 'dim' }, screen.views ? plural(screen.views, 'view') : 'No views')), screen.vitals.map(cell));
        const rows = h('tbody', null, reply.rows.slice(0, 4).map(row));
        const more = reply.rows.length > 4 && h('button', { type: 'button', class: 'gap', onclick: () => { rows.replaceChildren(...reply.rows.map(row)); more.remove(); } }, `Show all ${reply.rows.length}`);
        const about = [page?.views && `This page: ${plural(page.views, 'view')}${page.last ? `, the last one ${ago(page.last)}` : ''}${page.poor ? `, ${page.poor}% of them poor` : ''}.`,
          `The recorded figures describe the whole screen, not this component alone. Usual means that three in four completed views${period} were at least this good. Views from before your latest change can be included.`,
          reply.counted && `Only the project's latest ${reply.counted} views are counted.`, reply.shared && 'Applications of this workspace that have the same route share its figures.'].filter(Boolean).join(' ');
        rest.replaceChildren(...[h('hr'), reply.rows.length > 0 && h('b', null, 'Other screens it appears on'),
          reply.rows.length > 0 && h('table', null, h('thead', null, h('tr', null, ['Screen', 'LCP', 'INP', 'CLS'].map((name) => h('th', { scope: 'col' }, name)))), rows), more,
          h('details', { class: 'gap' }, h('summary', { class: 'dim' }, 'About these figures'), h('p', { class: 'dim' }, about))].filter(Boolean));
      });
    };
    return [visitPlace, key, rest];
  }

  /** Two views of one component. The chosen one stays for the next component, and after a reload. */
  let tab = 'details';
  function tabs(details, fill) {
    const panes = { details: h('div', { role: 'tabpanel', id: 'details', 'aria-labelledby': 'tab-details' }, details), performance: h('div', { role: 'tabpanel', id: 'performance', 'aria-labelledby': 'tab-performance' }) };
    const names = Object.keys(panes);
    const buttons = names.map((name) => h('button', { type: 'button', class: 'tab', role: 'tab', id: `tab-${name}`, 'aria-controls': name, onclick: () => choose(name) }, name[0].toUpperCase() + name.slice(1)));
    function choose(name) {
      tab = name;
      names.forEach((other, index) => { panes[other].hidden = other !== name; buttons[index].setAttribute('aria-selected', String(other === name)); buttons[index].tabIndex = other === name ? 0 : -1; });
      if (name === 'performance' && !panes.performance.firstChild) { panes.performance.append(...fill()); readMetrics(); }
      if (view.name === 'detail') { view.tab = name; keep(); }
    }
    const onArrow = (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      const next = names.length - 1 - names.indexOf(tab);                  // there are two
      choose(names[next]);
      buttons[next].focus();
    };
    return { nodes: [h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'About this component', onkeydown: onArrow }, buttons), panes.details, panes.performance], start: () => choose(tab) };
  }

  /** What the page says about its own application, read from its root element before anything is picked. */
  function pageHints() {
    const start = document.querySelector('[ng-version] > *, #root > *, #app > *, #__next > *, #__nuxt > *');
    return start ? withFiles(detect(start)) : [];
  }

  /** Hands the shown component to the developer's coding agent. Of the page itself only the pressed element's tag and
   * class names go along, without the ones a framework adds; its text and attributes stay here. */
  const about = (element) => element && { tag: element.localName, classes: [...element.classList].filter((name) => !/^(ng-|svelte-|cdk-)/.test(name)).slice(0, 12) };
  function handOff(item, pressed) {
    const line = h('p', { class: 'dim' }, 'Sharing the selection with your coding agent…');
    ask({ type: 'inspect:select', id: item.id, element: pressed }).then((reply) => {
      line.textContent = reply.error ? `Your coding agent cannot see this selection: ${reply.error}`
        : 'A coding agent connected to Developer Assistant can see this selection. Ask it to change “the selected component”.';
    });
    return line;
  }

  // --- Ask AI: Developer Assistant's own AI answers in the panel and changes nothing; the agent can be given the request.
  const talks = new Map();                                                // component id -> its conversation, while the panel is open
  const stepName = (tool) => (/^code_/.test(tool) ? 'Reading the code' : tool === 'frontend_ui_map' ? 'Reading the UI map' : 'Looking something up');

  function rich(markdown) {
    const parts = (items) => items.map((part) => (part.code ? h('code', null, part.text) : part.bold ? h('b', null, part.text) : part.text));
    return globalThis.IndexrAnswer.blocks(markdown).map((block) => {
      if (block.type === 'code' || block.type === 'table') return h('pre', { tabindex: '0' }, block.text);
      if (block.type === 'title') return h('p', null, h('b', null, ...parts(block.parts)));
      if (block.type === 'text') return h('p', null, ...parts(block.parts));
      return block.items.map((entry) => h('div', { class: 'item', style: `margin-left:${entry.level * 14}px` }, h('span', { class: 'dim' }, entry.mark), h('span', null, ...parts(entry.parts))));
    }).flat();
  }

  /** The box is built once for the shown component; an answer being written changes only its own part of it. */
  function talkOf(id) {
    if (!talks.has(id)) talks.set(id, { id, conversation: crypto.randomUUID(), turns: [], open: false, draft: '', port: null, given: null });
    return talks.get(id);
  }
  function askBox(item, pressed) {
    const talk = talkOf(item.id);
    if (pressed) talk.pressed = pressed;                                    // coming back through the panel keeps the last pressed element
    const place = h('div');
    if (talk.open) place.append(openBox(talk));
    else place.append(h('div', { class: 'row gap' }, h('button', { type: 'button', class: 'main', onclick: () => { talk.open = true; place.replaceChildren(openBox(talk)); place.querySelector('textarea').focus(); } }, 'Ask AI')));
    return place;
  }

  function openBox(talk) {
    const turns = h('div');
    const note = h('p', { class: 'dim' });
    const send = () => { const question = input.value.trim(); if (!question || talk.port) return; input.value = talk.draft = ''; answer(talk, question); };
    const input = h('textarea', { rows: '2', maxlength: '4000', 'aria-label': 'Your question or change', placeholder: 'Ask about this component, or describe a change',
      oninput: () => { talk.draft = input.value; talk.draw(); },
      onkeydown: (event) => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(); } } });
    input.value = talk.draft;
    const asking = h('button', { type: 'button', class: 'main', onclick: () => { if (!talk.port) return send(); talk.port.disconnect(); finish(talk, { type: 'error', error: 'Stopped.' }); } });
    const giving = h('button', { type: 'button', onclick: () => give(talk, input.value.trim(), null, giving) }, 'Send to my coding agent');
    for (const turn of talk.turns) turn.node = null;
    talk.draw = () => {
      for (const turn of talk.turns) {
        if (!turn.node) turns.append(turn.node = h('div', { class: 'turn' })); else if (turn.drawn) continue;
        drawTurn(talk, turn);
      }
      asking.textContent = talk.port ? 'Stop' : 'Ask';
      asking.disabled = !talk.port && !input.value.trim();
      giving.disabled = !input.value.trim();
      note.textContent = talk.given || 'Asking uses Developer Assistant\'s AI model. It reads the indexed code and changes nothing.';
    };
    talk.draw();
    return h('div', { class: 'ask' }, turns, input, h('div', { class: 'row' }, asking, giving), note);
  }

  function drawTurn(talk, turn) {
    const pass = turn.done && turn.answer && !turn.refused && h('button', { type: 'button', onclick: () => give(talk, turn.question, turn.answer, pass, turn.problem) }, 'Send to my coding agent');
    turn.node.replaceChildren(...[h('div', { class: 'question' }, turn.question), turn.problem && h('p', { class: 'dim mono' }, turn.problem.title), ...rich(turn.answer),
      !turn.done && h('p', { class: 'dim' }, `${turn.step || (turn.answer ? 'Writing' : 'Thinking')}…`),
      turn.cut && h('p', { class: 'warn' }, 'The answer was cut off.'),
      turn.error && h('p', { class: turn.error === 'Stopped.' ? 'dim' : 'warn' }, turn.error), pass && h('div', { class: 'row' }, pass)].filter(Boolean));
    turn.drawn = turn.done;
  }

  async function give(talk, text, answer, button, problem) {
    button.disabled = true;
    const reply = await ask({ type: 'inspect:select', id: talk.id, element: talk.pressed || null, request: { text, answer, problem } });
    button.disabled = false;
    if (problem && !reply.error) handed = problem.key;
    watching = true;
    talk.given = reply.error ? `Your coding agent cannot see it: ${reply.error}` : 'Saved for your coding agent. Tell it: “do what I asked in the panel”.';
    talk.draw();
    keep();
  }

  function finish(talk, last) {
    const turn = talk.turns[talk.turns.length - 1];
    if (!turn || turn.done) return;
    talk.port = null;
    Object.assign(turn, { done: true, step: null }, last.type === 'error' ? { error: last.error } : { answer: last.answer || turn.answer, cut: last.cut, refused: last.refused });
    talk.draw?.();
    keep();
  }

  function answer(talk, question, problem = talk.problem) {                // a follow-up is about the same problem
    const turn = { question, answer: '', done: false, problem };
    talk.problem = problem;
    watching = true;
    talk.turns.push(turn);
    talk.given = null;
    let port;
    try { port = chrome.runtime.connect({ name: 'inspect-ask' }); } catch (error) { return finish(talk, { type: 'error', error: 'The extension was updated or reloaded. Reload this page and start again.' }); }
    talk.port = port;
    let waiting = 0;
    const later = () => { waiting = waiting || setTimeout(() => { waiting = 0; if (!turn.done) talk.draw(); }, 80); };   // not once per word
    port.onMessage.addListener((message) => {
      if (turn.done) return;
      if (message.type === 'text') { turn.answer += message.text; turn.step = null; later(); }
      else if (message.type === 'step') { turn.step = stepName(message.name); later(); }
      else finish(talk, message);
    });
    port.onDisconnect.addListener(() => { if (!turn.done) finish(talk, { type: 'error', error: 'The answer stopped before it was finished. Ask again.' }); });
    port.postMessage({ id: talk.id, element: talk.pressed || null, question, conversation: talk.conversation, problem: problem || null });
    talk.draw();
  }

  // --- Problems: what failed on the page since it loaded, tied to the project's code, for the AI or the coding agent.
  const MAX_PROBLEMS = 30;
  const FIX = 'What causes this problem, and what is the smallest fix? Say how sure you are, and what to check if you are not.';
  let problems = [];                                                       // the newest first
  let watching = false;                                                    // come back after a reload, with the problems and talks
  let since = null;
  const modules = new Map();                                               // script address -> promise of where its modules start

  /** The source file of each frame: from its address, or from the module marks in a bundled script of the page's own origin. */
  const LIBRARY = /\/(node_modules|@vite|@id)\/|\/(vendor|polyfills|runtime)\.js(\?|$)/;
  const callFrames = (stack) => globalThis.IndexrBundle.framesOf(stack).filter((frame) => !LIBRARY.test(frame.url)).slice(0, 60);
  async function filesOf(calls) {
    const frames = [];
    for (const frame of calls) {
      let file = null;
      const inPack = /^webpack-internal:.*?\/\.\/(.+?)(?:\?.*)?$/.exec(frame.url);
      if (inPack) file = inPack[1];
      else try {
        const url = new URL(frame.url);
        if (url.origin !== location.origin) continue;
        if (/\/(node_modules|@vite|@id)\//.test(url.pathname) || /\/(vendor|polyfills|runtime)\.js$/.test(url.pathname)) continue;
        if (/\.(vue|svelte|tsx?|jsx)$/.test(url.pathname)) file = decodeURIComponent(url.pathname).replace(/^\/(@fs\/)?/, '');
        else {
          if (!modules.has(url.href)) modules.set(url.href, fetch(url.href, { cache: 'force-cache' }).then((response) => response.text()).then(globalThis.IndexrBundle.modulesIn, () => []));
          const starts = await modules.get(url.href);
          file = starts.length ? globalThis.IndexrBundle.fileAt(starts, frame.line) : /\/src\//.test(url.pathname) ? url.pathname.slice(1) : null;
        }
      } catch (error) { continue; }
      if (file) frames.push({ file, fn: frame.fn });
    }
    return frames;
  }

  const answered = new Set();                                              // hosts that gave any answer since the page loaded
  const hostOf = (url) => { try { return new URL(url).host; } catch (error) { return ''; } };

  /** Of the components that can send a request, the ones that are on the page now. */
  function onPage(candidates) {
    let hints = [];
    const listen = (event) => { try { hints = JSON.parse(event.detail); } catch (error) { hints = []; } };
    document.addEventListener('indexr-present-answer', listen, { once: true });
    document.dispatchEvent(new CustomEvent('indexr-present'));
    document.removeEventListener('indexr-present-answer', listen);
    return candidates.filter((item) => hints.some((hint) => (hint.file && String(hint.file).endsWith(`/${item.file}`)) || String(hint.name).replace(/^_+|\d+$/g, '') === item.name));
  }

  let turnOf = Promise.resolve();
  let waiting = 0;
  /** One report after another, so counts and order hold; a page that fails all the time cannot fill the queue. */
  function onReport(event) {
    let report;
    try { report = JSON.parse(event.detail); } catch (error) { return; }
    if (report?.url && (report.type === 'ok' || report.status)) answered.add(hostOf(report.url));
    if (report?.type === 'ok' || report?.type === 'request') { globalThis.IndexrCalled.note(seen, { ...report, frames: callFrames(report.stack) }); sentMore(); }
    if (report?.type !== 'since' && waiting >= 60) return;
    waiting += 1;
    turnOf = turnOf.then(() => take(report)).catch(() => {}).then(() => { waiting -= 1; });
  }
  async function take(report) {
    await connected;
    if (report.type === 'since') {
      if (since !== null) return;
      since = report.ms;
      // Requests from before the inspector was opened: the browser keeps their address, status and time, not their method.
      const entries = performance.getEntriesByType('resource').filter((entry) => entry.startTime < since);
      lost = entries.length >= globalThis.IndexrCalled.LIST_SIZE;
      for (const entry of entries) {
        if (/^(fetch|xmlhttprequest)$/.test(entry.initiatorType)) globalThis.IndexrCalled.note(seen, { url: entry.name, status: entry.responseStatus, ms: entry.duration, at: Math.round(performance.timeOrigin + entry.startTime), start: entry.startTime, earlier: true });
      }
      sentMore();
      for (const entry of entries) {
        if (/^(fetch|xmlhttprequest)$/.test(entry.initiatorType) && entry.responseStatus >= 400) {
          await add({ type: 'request', url: entry.name, status: entry.responseStatus, ms: Math.round(entry.duration), at: Math.round(performance.timeOrigin + entry.startTime), earlier: true });
        }
      }
      return;
    }
    if (report.type === 'ok') {
      if (!problems.some((item) => item.kind === 'request' && (!item.method || item.method === report.method))) return;
      const { key } = await ask({ type: 'inspect:worked', report });
      if (!key) return;
      const { fixed, other } = globalThis.IndexrProblems.worked(problems, key, report.url);
      other.forEach((item) => { item.similar = Date.now(); });
      if (fixed.length) clear(fixed, true); else if (other.length) changed();
      return;
    }
    if (report.type === 'shape') { await compared(report); return; }
    await add({ ...report, frames: await filesOf(globalThis.IndexrBundle.framesOf(report.stack)), stack: undefined });
  }

  /** One answer, compared with the fields the code reads and the contract. A difference in a field the code reads is a problem;
   * others are only listed. The problem leaves the list when each address that had it answers right again. */
  const others = new Map();                                                // request -> differences in fields the code does not read
  const empties = new Map();                                               // request -> the empty lists of its last answer
  let checkNote = null;
  async function compared(report) {
    const reply = await ask({ type: 'inspect:check', report });
    if (reply.error) { checkNote = reply.error; return; }
    if (!reply.key || !project?.answers) return;
    checkNote = reply.note;
    if (reply.empty.length) empties.set(reply.name, reply.empty); else empties.delete(reply.name);
    if (reply.rest.length) others.set(reply.name, reply); else others.delete(reply.name);
    const mark = globalThis.IndexrProblems.markOf(report.url.replace(/[?#].*$/, ''));
    const known = problems.find((item) => item.key === reply.key);
    if (!reply.problem) {
      if (!known) { changed(); return; }
      known.marks = known.marks.filter((entry) => entry !== mark);
      if (known.marks.length) { known.similar = Date.now(); changed(); } else clear([known], true);
      return;
    }
    place(reply.problem);
    const item = known ? { ...known, ...reply.problem, component: reply.problem.component || known.component, count: known.count + 1, before: false, similar: null } : { ...reply.problem, count: 1 };
    item.marks = [...new Set([...(known?.marks || []), mark])].slice(-20);
    problems = [item, ...problems.filter((entry) => entry !== known)].slice(0, MAX_PROBLEMS);
    changed();
    behind(item);
  }
  /** Of the components a problem can be about, the ones on the page now. */
  function place(problem) {
    if (!problem.candidates.length) return;
    problem.here = onPage(problem.candidates);
    if (problem.here.length === 1 && problem.call?.sure) { [problem.component] = problem.here; problem.guessed = true; }
  }
  function behind(item) {
    if (item.call && !item.handlers) ask({ type: 'inspect:behind', method: item.call.method, url: item.call.url }).then((reply) => { if (reply.found?.length) { item.handlers = reply.found; changed(); } });
  }
  const checkAnswers = (on) => document.dispatchEvent(new CustomEvent('indexr-watch', { detail: on ? 'check' : 'uncheck' }));
  async function toggleAnswers() {
    const on = !project.answers;
    const reply = await ask({ type: 'inspect:answers', on });
    if (reply.error) { checkNote = reply.error; showProblems(); return; }
    project.answers = on;
    checkNote = null;
    checkAnswers(on);
    if (!on) { others.clear(); empties.clear(); clear(problems.filter((item) => item.kind === 'contract')); }
    showProblems();
  }
  // An error that comes without a press since the page or its address changed comes from opening the page: a reload repeats it.
  let pressed = 0;
  let opened = performance.timeOrigin;
  let address = location.href;
  const onPagePress = (event) => { if (!ours(event)) pressed = Date.now(); };
  function onAddress() { visit.moved(); if (location.href !== address) { address = location.href; opened = Date.now(); sentMore(); } }
  const pathNow = () => location.pathname + (/^#!?\//.test(location.hash) ? location.hash : '');

  /** Takes problems off the list. A fixed one is named once, and the coding agent is no longer told to fix it. */
  let cleared = [];
  let handed = null;                                                       // the key of the problem the agent was given last
  function clear(items, fixed) {
    problems = problems.filter((item) => !items.includes(item));
    if (fixed) cleared = [...items.map((item) => item.title), ...cleared].slice(0, 5);
    for (const item of items) {
      const talk = item.component && talks.get(item.component.id);
      if (talk?.problem?.key === item.key) talk.problem = undefined;       // the next question is not about it any more
      if (handed === item.key && item.component) { handed = null; ask({ type: 'inspect:select', id: item.component.id, element: talk?.pressed || null }); }
    }
    changed();
  }
  /** A request that did not fail when the error came, and fails now: the code that threw may not have run. */
  const hidden = (error) => problems.some((item) => item.kind === 'request' && !item.before && !error.along?.some((key) => globalThis.IndexrProblems.sameProblem(key, item.key)));
  const leaveOut = () => {
    const gone = problems.filter((item) => globalThis.IndexrProblems.isGone(item, { path: pathNow(), sinceLoad: Date.now() - opened, othersFailed: hidden(item) }));
    if (gone.length) clear(gone, true);
  };

  async function add(report) {
    onAddress();
    const { problem } = await ask({ type: 'inspect:problem', report });
    if (!problem) return;
    place(problem);
    const known = problems.find((item) => globalThis.IndexrProblems.sameProblem(item.key, problem.key));
    if (known) problems = problems.filter((item) => item !== known);
    const item = known ? Object.assign(known, problem.method ? { key: problem.key, method: problem.method, title: problem.title, earlier: false } : {}, { count: known.count + 1, at: problem.at, ms: problem.ms, evidence: null, similar: null, before: false, place: problem.place || known.place, component: known.component || problem.component }) : { ...problem, count: 1 };
    if (item.kind === 'request') Object.assign(item, { mark: globalThis.IndexrProblems.markOf(report.url), start: Number(report.start) || 0, trace: null });
    if (item.kind === 'request') setTimeout(() => { item.trace = timingOf(item)?.trace || null; }, 700);   // measured a moment after the answer
    if (item.kind === 'request') item.marks = [...new Set([...(item.marks || []), globalThis.IndexrProblems.markOf(report.url)])].slice(-20);
    else Object.assign(item, { path: pathNow(), alone: pressed <= opened, after: Math.max(0, item.at - opened) });
    problems = [item, ...problems].slice(0, MAX_PROBLEMS);
    changed();
    behind(item);
  }

  let places = [];                                                         // the parts of the panel that list problems now
  function changed() {
    const open = problems.filter((item) => !item.before).length;
    listButton.textContent = open ? `Problems ${open}` : 'Problems';
    listButton.classList.toggle('alert', open > 0);
    places = places.filter((place) => place.node.isConnected);
    places.forEach((place) => place.draw());
    if (view.name === 'intro' && problems.length) intro();
    keep();
  }
  function listed(draw) {
    const node = h('div');
    const place = { node, draw: () => node.replaceChildren(...draw().flat().filter(Boolean)) };
    place.draw();
    places.push(place);
    return node;
  }
  const ago = (at) => { const seconds = Math.max(0, Math.round((Date.now() - at) / 1000)); return seconds < 2 ? 'just now' : seconds < 60 ? `${seconds} s ago` : seconds < 5400 ? `${Math.round(seconds / 60)} min ago` : seconds < 129600 ? `${Math.round(seconds / 3600)} hours ago` : `${Math.round(seconds / 86400)} days ago`; };
  const tail = (file) => (String(file).split('/').length > 5 ? `…/${String(file).split('/').slice(-4).join('/')}` : file);

  /** Reads what the back end did for a failed request. The collector writes in batches, so a request that is not stored yet
   * is looked for again after 5 and 15 seconds. */
  async function lookBehind(item, waits = [5000, 10000]) {
    const { at } = item;
    if (waits.length === 2) item.evidence = { loading: true };
    changed();
    const reply = await ask({ type: 'inspect:evidence', problem: { kind: item.kind, call: item.call, at, ms: item.ms, status: item.status, server: item.server, trace: item.trace || timingOf(item)?.trace } });
    if (item.at !== at || !problems.includes(item) || !host.isConnected) return;      // it failed again meanwhile, or is gone
    const again = !reply.error && waits.length > 0 && reply.evidence.back_ends.some((row) => row.retry);
    item.evidence = reply.error ? { error: reply.error } : { ...reply.evidence, waiting: again };
    changed();
    if (again) setTimeout(() => { if (item.at === at && item.evidence?.waiting && problems.includes(item) && host.isConnected) lookBehind(item, waits.slice(1)); }, waits[0]);
  }
  const time = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms * 10) / 10} ms`);
  const lastPart = (name) => String(name || '').split('\\').pop();
  const query = (entry) => `${entry.operation || 'Query'}${entry.tables?.length ? ` on ${entry.tables.join(', ')}` : ''}${entry.issued_by ? ` · ${lastPart(entry.issued_by)}` : ''}`;
  const result = (request) => [h('b', null, `${request.status_code ?? 'No status'} in ${time(request.duration_ms)}`), request.queries ? ` · ${plural(request.queries, 'query', 'queries')} in ${time(request.queries_ms)}` : ' · no queries', request.incomplete && ' (not all of it was stored)'];
  const queries = (request) => [request.error_type && h('p', { class: 'dim' }, `Error type: ${lastPart(request.error_type)}`),
    request.slowest && h('p', { class: 'dim' }, `Slowest, ${time(request.slowest.duration_ms)}: ${query(request.slowest)}`),
    ...request.repeated.map((entry) => h('p', { class: 'dim' }, h('b', null, `${entry.count} times, ${time(entry.total_ms)}: `), query(entry)))];
  function backEnd(item) {
    if (item.kind !== 'request' || !item.call?.sure || item.before) return null;
    const found = item.evidence;
    if (!found) return h('div', { class: 'row gap' }, h('button', { type: 'button', onclick: () => lookBehind(item) }, 'What the back end did'));
    if (found.loading) return h('p', { class: 'dim' }, 'Reading what the back end did…');
    if (found.error) return h('p', { class: 'warn' }, found.error);
    const parts = found.back_ends.flatMap((row) => {
      const { request, candidates = [], issues = [] } = row;
      const answered = (request || candidates[0])?.status_code;
      return [
        answered && !item.status && h('p', { class: 'warn' }, `The back end did answer, with ${request || candidates.every((entry) => entry.status_code === answered) ? answered : 'more than one status'}. The browser did not let the page read it: check the allowed origins (CORS).`),
        ...(request ? [h('p', null, result(request)), ...queries(request)] : []),
        candidates.length > 0 && h('p', null, `${row.fits} stored requests fit this one${row.fits > candidates.length ? `; these are the ${candidates.length} nearest in time` : ', the nearest in time first'}. Open one for its queries.`),
        ...candidates.map((entry) => h('details', { open: entry.open, ontoggle: (event) => { entry.open = event.target.open; } }, h('summary', null, result(entry), h('span', { class: 'dim' }, ` · ${entry.started < item.at ? 'just before' : `${time(entry.started - item.at)} after`} it was sent${entry.repeated.length ? ' · repeated queries' : ''}`)), ...queries(entry))),
        ...issues.map((issue) => h('p', null, issue.same_error && h('b', null, 'Same error in Sentry: '), !issue.same_error && 'Sentry: ',
          issue.link ? h('a', { href: issue.link, target: '_blank', rel: 'noreferrer' }, lastPart(issue.type)) : lastPart(issue.type),
          h('span', { class: 'dim' }, ` ${issue.message || ''} · ${plural(issue.count, 'time')}, last ${ago(Date.parse(issue.last_seen) || Date.now())}${issue.environment ? ` in ${issue.environment}` : ''}`))),
        issues.some((issue) => issue.other_code) && h('p', { class: 'dim' }, 'The release behind these issues is not known, so their code may differ from yours.'),
        ...(row.missing || []).filter((line) => !(found.waiting && row.retry && /^No stored request/.test(line))).map((line) => h('p', { class: 'dim' }, line)),
      ].filter(Boolean);
    });
    return h('div', { class: 'answer gap' }, h('span', { class: 'dim' }, 'What the back end did'), ...parts,
      found.waiting && h('p', { class: 'dim' }, 'The request is not stored yet. Looking again in a few seconds…'),
      !found.back_ends.length && h('p', { class: 'dim' }, found.hidden ? 'It is answered by a back end you cannot open in Developer Assistant.' : 'No back end of this project answers this request.'));
  }

  /** Text with field names between backticks. */
  const marked = (line) => String(line).split('`').map((part, index) => (index % 2 ? h('code', null, part) : part));
  const fromContract = (contract) => contract && `Compared with ${contract.name}${contract.from ? `, version of ${contract.from}` : ''}.${contract.missing ? ' Its file is no longer in the back end\'s newest code, so the contract may be the outdated side.' : ''}`;

  function card(item, current) {
    const target = current || item.component;
    const lines = [];
    if (item.kind === 'contract') lines.push(h('ul', { class: 'gap' }, item.findings.map((line) => h('li', null, marked(line)))), item.more > 0 && h('p', { class: 'dim' }, `And ${item.more} more.`), item.contract && h('p', { class: 'dim' }, fromContract(item.contract)));
    if (item.server) lines.push(h('p', null, h('b', null, item.server.exception.split('\\').pop()), `: ${item.server.message}`), item.server.file && h('p', { class: 'mono dim' }, `${tail(item.server.file)}${item.server.line ? `:${item.server.line}` : ''}`));
    for (const handler of item.handlers || []) lines.push(h('div', { class: 'answer' }, h('span', { class: 'dim' }, handler.possible || !item.call?.sure ? 'possibly ' : '→ '), h('b', { class: 'mono' }, handler.handler), h('div', { class: 'dim' }, `${handler.back_end} · ${handler.file || ''}${handler.line ? `:${handler.line}` : ''}`)));
    lines.push(backEnd(item));
    if (item.place && item.kind !== 'contract') lines.push(h('p', { class: 'mono dim' }, `${item.kind === 'request' ? 'Sent' : 'Thrown'} from ${tail(item.place.file)}${item.place.fn ? ` · ${item.place.fn}` : ''}`));
    const state = item.before ? h('p', { class: 'good' }, item.kind === 'contract' ? 'Not checked again since the page reloaded. It leaves this list when the answer is right.' : item.kind === 'request' ? 'Not sent again since the page reloaded. It leaves this list when it works.'
      : hidden(item) ? 'Not seen since the page reloaded, but a request fails now that did not before, so it may only be hidden.'
        : item.alone && item.path === pathNow() ? 'Not seen since the page reloaded. Checking for a few more seconds…' : 'Not seen since the page reloaded. Repeat what caused it to be sure.')
      : item.similar ? h('p', { class: 'dim' }, `${item.kind === 'contract' ? 'Right' : 'Worked'} ${ago(item.similar)} with other values, not yet with the ones that failed.`)
        : h('p', { class: 'dim' }, `${item.count > 1 ? `${item.count} times, last ` : ''}${ago(item.at)}${item.earlier ? ', before the inspector was opened' : ''}`);
    if (item.kind === 'request' && !item.status && !item.before) lines.unshift(h('p', null, 'The server did not answer, or the browser blocked its answer. The browser\'s Network tab shows which.'));
    const chips = (entries) => entries.map((entry) => h('button', { type: 'button', class: 'chip', onclick: () => { item.component = entry; changed(); } }, entry.name));
    const others = item.candidates.filter((entry) => !item.here?.some((other) => other.id === entry.id));
    const pass = h('button', { type: 'button', onclick: async () => {
      pass.disabled = true;
      const reply = await ask({ type: 'inspect:select', id: target.id, element: talkOf(target.id).pressed || null, request: { text: 'Find the cause of this problem and fix it.', problem: item } });
      watching = true;
      handed = reply.error ? handed : item.key;
      item.given = reply.error ? `Your coding agent cannot see it: ${reply.error}` : 'Saved for your coding agent. Tell it: “do what I asked in the panel”. Then repeat what failed here.';
      changed();
    } }, 'Send to my coding agent');
    return h('div', { class: `problem${item.before ? ' better' : ''}` }, h('div', { class: 'mono' }, h('b', null, item.title)), state, ...lines.filter(Boolean),
      !current && item.component && h('div', { class: 'row gap' }, h('span', { class: 'dim' }, item.guessed ? 'Probably in' : 'In'), h('button', { type: 'button', class: 'chip', onclick: () => open(item.component.id) }, item.component.name)),
      target ? h('div', { class: 'row gap' }, h('button', { type: 'button', class: 'main', onclick: () => fix(item, target) }, 'Suggest a fix'), pass, h('button', { type: 'button', title: 'Take it off this list', onclick: () => clear([item]) }, 'Clear'))
        : item.candidates.length ? [h('p', { class: 'dim' }, item.here?.length ? 'Which component is it about? These are on the page and can send it:' : 'None of the components that can send it is on the page now.'),
          h('div', { class: 'row gap' }, chips(item.here || []), others.length > 0 && (item.all ? chips(others)
            : h('button', { type: 'button', class: 'chip', onclick: () => { item.all = true; changed(); } }, `Show ${others.length}${item.here?.length ? ' more' : ''}`)))]
          : h('p', { class: 'dim' }, 'The page does not say which component this is about. Press the part of the page where it happens.'),
      item.given && h('p', { class: 'dim' }, item.given));
  }

  /** When nothing from one server gets through, that is the problem, not the components that asked. */
  function silent() {
    const hosts = new Map();
    for (const item of problems) if (item.kind === 'request' && !item.status && !item.before && item.host && !answered.has(item.host)) hosts.set(item.host, (hosts.get(item.host) || 0) + 1);
    return [...hosts].filter(([, count]) => count > 1).map(([name, count]) => h('p', { class: 'warn' }, h('b', null, `No request to ${name} got an answer (${count} listed here).`),
      ' Check the server before the code: it may not be running, the browser may not trust its certificate, or it may not allow requests from this page (CORS).'));
  }

  /** Loads the page again; the panel comes back with what it shows now. */
  function reload() {
    watching = true;
    ask({ type: 'inspect:reload', state: snapshot() }).then((reply) => { if (reply.error) show(h('p', { class: 'warn' }, reply.error)); });
  }
  function showProblems() {
    show(h('h2', null, 'Problems on this page'), project?.error ? h('p', { class: 'warn' }, project.error)
      : listed(() => [cleared.length > 0 && h('p', { class: 'good' }, `Fixed and cleared: ${cleared.join('; ')}.`), silent(), problems.length ? problems.map((item) => card(item)) : h('p', { class: 'dim' }, cleared.length ? 'No problems left.' : 'No failed requests or errors so far. Turn off Selecting and repeat what goes wrong.'),
        project.answers && checkNote && h('p', { class: 'dim' }, checkNote), project.answers && others.size > 0 && rest()]),
    h('div', { class: 'row gap' }, h('button', { type: 'button', onclick: reload }, 'Reload and watch from the start'),
      !project?.error && h('button', { type: 'button', 'aria-pressed': String(project?.answers === true), title: 'Compares the fields of each JSON answer with the ones your code reads and the API contract', onclick: toggleAnswers }, 'Check answers'),
      problems.length > 0 && h('button', { type: 'button', onclick: () => { cleared = []; clear(problems); showProblems(); } }, 'Clear all')),
    forgets && h('p', { class: 'warn' }, 'Firefox closes the inspector when this page reloads; its list comes back when you start it again. To keep it open, press the extension\'s icon, save the connection again, and allow this site.'),
    h('p', { class: 'dim' }, 'Errors thrown before you opened the inspector are not listed. Emails, ids and quoted text are taken out of the messages. What a request sent is never read.', project?.answers ? ' Answers are checked from now on: their field names and types are compared in the extension, and no value leaves the page.' : ''));
    view = { name: 'problems' };
    listButton.setAttribute('aria-pressed', 'true');
    keep();
  }
  let restOpen = false;
  /** Differences from the contract in fields the code does not read: they break nothing here. */
  const rest = () => h('details', { class: 'gap', open: restOpen, ontoggle: (event) => { restOpen = event.target.open; } },
    h('summary', { class: 'dim' }, `${plural(others.size, 'answer differs', 'answers differ')} from the contract only in fields your code does not seem to read`),
    [...others].map(([name, entry]) => [h('p', { class: 'mono' }, name), h('p', { class: 'dim' }, fromContract(entry.contract)), ...entry.rest.map((line) => h('p', { class: 'dim' }, marked(line)))]).flat());
  let before = { name: 'intro' };
  const back = () => (before.name === 'detail' ? open(before.id) : intro());

  /** Asks the AI about the problem, in the talk of the component it is about. */
  async function fix(item, target) {
    const talk = talkOf(target.id);
    talk.open = true;
    await open(target.id);
    if (view.id !== target.id) return;
    if (!talk.port) answer(talk, FIX, item);
    body.querySelector('.ask')?.scrollIntoView({ block: 'start' });
  }

  /** In a component's details: its own problems, and the ones the page could not place. */
  const problemsOf = (item) => listed(() => {
    const own = problems.filter((entry) => entry.component?.id === item.id);
    const loose = problems.filter((entry) => !entry.component && !entry.before);
    return [own.length > 0 && section(own.length === 1 ? 'Problem here' : 'Problems here', own.map((entry) => card(entry, item))),
      loose.length > 0 && section('Problems without a component', h('ul', null, loose.slice(0, 5).map((entry) => h('li', null, h('div', { class: 'mono' }, entry.title),
        h('div', { class: 'row' }, h('button', { type: 'button', class: 'chip', onclick: () => { entry.component = { id: item.id, name: item.name }; changed(); } }, 'It happens here'))))))].flat();
  });

  // --- What survives a reload while something is being fixed: the background worker keeps it until the panel is closed.
  const snapshot = () => ({ problems, handed, view, talks: [...talks.values()].filter((talk) => talk.turns.length || talk.draft).slice(-5).map(({ id, conversation, turns, open: isOpen, draft, given, pressed, problem }) => ({
    id, conversation, open: isOpen, draft, given, pressed, problem, turns: turns.slice(-6).map((turn) => ({ question: turn.question, answer: turn.answer, problem: turn.problem, done: true, cut: turn.cut, refused: turn.refused, error: turn.done ? turn.error : 'The page reloaded before the answer was finished. Ask again.' })) })) });
  let saving = 0;
  function keep() {
    if (!watching || saving) return;
    saving = setTimeout(() => { saving = 0; ask({ type: 'inspect:keep', state: snapshot() }); }, 100);
  }
  let forgets = false;                                                     // Firefox: a reload ends the access that one press gave
  async function resume() {
    const { state, stays } = await ask({ type: 'inspect:resume' });
    forgets = stays === false;
    const appear = () => { host.style.visibility = ''; };
    if (!state) { appear(); return null; }
    visit.settled(appear);
    watching = true;
    const failing = (state.problems || []).filter((item) => item.kind === 'request').map((item) => item.key);
    problems = (state.problems || []).map((item) => ({ ...item, before: true, along: failing }));
    handed = state.handed || null;
    for (const talk of state.talks || []) talks.set(talk.id, { ...talk, port: null });
    return state.view;
  }

  function showDetail(item, notes, index, element) {
    const pressed = about(element) || null;
    const shown = tabs([handOff(item, pressed), problemsOf(item), askBox(item, pressed), around(item.id, index),
      h('h3', null, 'If you change it'), reach(item), item.requests.length > 0 && operations(item),
      item.routes.length > 0 && item.routes.length < item.impact.screens.length && section('Its own routes', h('div', { class: 'row' }, item.routes.map((path) => h('span', { class: 'chip' }, path)))),
      section('Uses', chips(item.uses), 'No project components.'),
      section('Used by', chips(item.used_by), 'No other component.'),
      section('Stores and services', item.stores.length ? h('ul', null, item.stores.map((store) => h('li', null, h('b', null, store.name), h('span', { class: 'dim' }, ` · ${store.kind} · ${store.at}`)))) : null, 'None.'),
      requests(item)].flat(), () => performanceOf(item));
    show(h('h2', null, item.name), h('p', { class: 'mono' }, `${item.file}:${item.line}`, item.selector ? ` · <${item.selector}>` : ''),
      item.other_apps.length > 0 && h('p', { class: 'dim' }, `Also in ${item.other_apps.join(', ')}.`), notes, shown.nodes);
    view = before = { name: 'detail', id: item.id, tab };
    shown.start();
    keep();
  }

  async function open(id) {
    const turn = asked += 1;
    const reply = await ask({ type: 'inspect:component', id });
    if (turn !== asked) return;
    if (reply.error) return show(h('p', { class: 'warn' }, reply.error));
    showDetail(reply.detail);
  }

  const FRAMEWORKS = { angular: 'Angular', react: 'React', vue: 'Vue', svelte: 'Svelte' };
  async function pick(element) {
    const found = detect(element);
    const turn = asked += 1;
    chain = [];
    if (project?.error) await load({ type: 'inspect:open' });
    if (turn !== asked) return;
    if (project?.error) return intro();
    if (found.build === 'production') {
      return show(h('h2', null, 'Production build'), h('p', null, `This page is a production build of ${FRAMEWORKS[found.framework]}, which leaves out component names and files. Open the app from its development server.`));
    }
    if (!found.hints.length) return show(h('h2', null, 'No component here'), h('p', null, 'No Angular, React, Vue 3 or Svelte component wrote this element. It may be static HTML, or in a frame.'));
    show(h('p', { class: 'dim' }, 'Looking it up…'));
    const reply = await ask({ type: 'inspect:resolve', hints: await withFiles(found) });
    if (turn !== asked) return;
    if (reply.error) return show(h('p', { class: 'warn' }, reply.error));
    chain = reply.chain;
    const entry = chain[reply.picked];
    const notes = [];
    if (reply.picked > 0) notes.push(h('p', { class: 'dim' }, `The element itself is drawn by ${chain.slice(0, reply.picked).map((item) => item.name || 'a library').join(', ')}, which is not in the UI map.`));
    if (found.overlay) notes.push(h('p', { class: 'warn' }, 'This is in an Angular overlay. For a template overlay, Angular names the component around the one that opened it, so check the parents.'));
    if (!entry) return show(h('h2', null, 'Not in the UI map'), h('p', null, `None of the components around this element are in the indexed revision: ${chain.map((item) => item.name || fileName(item.file)).join(', ')}.`), appChoice());
    if (entry.state === 'ambiguous') {
      return show(h('h2', null, entry.name), h('p', null, 'Several components have this name, and the page does not say which one this is:'),
        h('ul', null, entry.ids.map((id) => h('li', null, h('button', { type: 'button', class: 'chip', onclick: () => open(id) }, id.split('#')[0])))), notes, around(undefined, reply.picked));
    }
    if (entry.state === 'unindexed') {
      return show(h('h2', null, entry.name || fileName(entry.file)), h('p', { class: 'mono' }, entry.file),
        h('p', { class: 'warn' }, `Not in the indexed revision${project.apps.length > 1 ? ' of this application' : ''}. It may be newer than the last index${project.apps.length > 1 ? ', or belong to another application' : ''}.`), appChoice(), notes, around(undefined, reply.picked));
    }
    if (entry.how === 'name') notes.push(h('p', { class: 'dim' }, 'Matched by name only: this build does not say which file the component is in.'));
    showDetail(reply.detail, notes, reply.picked, reply.picked === 0 ? element : null);   // a library's element is not in this component's source
  }

  // --- the page's pointer events, while selecting
  const EVENTS = ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'touchstart', 'touchend'];
  const ours = (event) => event.composedPath().includes(host);
  function onPress(event) {
    if (!selecting || ours(event) || event.button > 0) return;            // the context menu keeps working
    if (event.cancelable) event.preventDefault();
    event.stopImmediatePropagation();
    if (event.type !== 'pointerdown') return;
    raise();
    pick(event.composedPath()[0]);
  }
  let frame = 0;
  function onMove(event) {
    if (!selecting) return;
    const element = ours(event) ? null : event.composedPath()[0];
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => highlight(element instanceof Element ? element : null));
  }
  const onScroll = () => { hovered = null; box.style.display = 'none'; };
  // What is typed in the panel must not reach the page's shortcuts, and its dialogs must not take the focus back.
  for (const type of ['keydown', 'keyup', 'keypress', 'beforeinput', 'input', 'paste', 'copy', 'cut', 'focusin', 'focusout']) shadow.addEventListener(type, (event) => event.stopPropagation());
  const typing = () => shadow.activeElement?.localName === 'textarea';
  const onKey = (event) => { if (event.key === 'Escape' && typing() && ours(event)) { event.stopImmediatePropagation(); shadow.activeElement.blur(); } else if (event.key === 'Escape') { event.preventDefault(); event.stopImmediatePropagation(); close(); } };

  function select(on) {
    selecting = on;
    toggle.setAttribute('aria-pressed', String(on));
    if (!on) onScroll();
    drawVisit();
  }
  async function load(message) {
    project = await ask({ ...message, hints: await pageHints() });
    if (!project.error) checkAnswers(project.answers);
    for (const entry of seen.values()) { entry.calls = undefined; entry.proof = null; entry.senders = undefined; entry.from.forEach((place) => { place.asked = false; }); }   // another application has another UI map
    chain = [];
    intro();
  }
  function close() {
    EVENTS.forEach((type) => window.removeEventListener(type, onPress, true));
    window.removeEventListener('pointermove', onMove, true);
    window.removeEventListener('scroll', onScroll, true);
    window.removeEventListener('keydown', onKey, true);
    cancelAnimationFrame(frame);
    for (const talk of talks.values()) talk.port?.disconnect();
    clearTimeout(saving);
    clearTimeout(sorting);
    timer.disconnect();
    clearInterval(clock);
    clearInterval(checking);
    visit.stop();
    window.navigation?.removeEventListener?.('currententrychange', onAddress);
    window.removeEventListener('pointerdown', onPagePress, true);
    window.removeEventListener('keydown', onPagePress, true);
    document.removeEventListener('indexr-problem', onReport);
    document.dispatchEvent(new CustomEvent('indexr-watch', { detail: 'stop' }));
    ask({ type: 'inspect:drop' });
    host.remove();
    delete globalThis.__indexrInspect;
  }

  window.addEventListener('pointerdown', onPagePress, true);
  window.addEventListener('keydown', onPagePress, true);
  EVENTS.forEach((type) => window.addEventListener(type, onPress, { capture: true, passive: false }));
  window.addEventListener('pointermove', onMove, true);
  window.addEventListener('scroll', onScroll, true);
  window.addEventListener('keydown', onKey, true);
  globalThis.__indexrInspect = { close };
  show(h('p', { class: 'dim' }, 'Reading the UI map…'));
  drawVisit();
  document.addEventListener('indexr-problem', onReport);
  const resumed = resume();
  const connected = resumed.then(() => load({ type: 'inspect:open' }));     // a problem is placed in the UI map, so it waits for it
  const clock = setInterval(() => { if (places.length && !shadow.activeElement) places.forEach((place) => place.draw()); }, 10000);   // "5 s ago" moves on
  window.navigation?.addEventListener?.('currententrychange', onAddress);
  const checking = setInterval(() => { onAddress(); if (problems.some((item) => item.before)) leaveOut(); }, 1000);
  document.dispatchEvent(new CustomEvent('indexr-watch', { detail: 'start' }));
  connected.then(async () => {
    const last = await resumed;
    if (last && view.name === 'intro' && !project.error) { changed(); if (last.name === 'detail') { tab = last.tab === 'performance' ? last.tab : 'details'; await open(last.id); } else if (last.name === 'problems' || problems.length) showProblems(); }
  });
})();
