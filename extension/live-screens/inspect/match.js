/* Finds the components a page element was written in, in the project's UI map. Runs in the background worker. */
(function (root) {
  'use strict';

  const text = (value, limit) => (typeof value === 'string' && value ? value.slice(0, limit) : undefined);

  /** Hints come through the page, so only bounded strings are kept. */
  function cleanHints(raw) {
    return (Array.isArray(raw) ? raw : []).slice(0, 60).map((hint) => ({
      name: text(hint?.name, 200), file: text(hint?.file, 1000)?.replace(/\\/g, '/'), selector: text(hint?.selector, 200), own: hint?.own === true,
    })).filter((hint) => hint.name || hint.file);
  }

  const isLibrary = (file) => /(^|\/)node_modules\//.test(file || '');
  const selectorKey = (selector) => String(selector || '').replace(/["'\s]/g, '');

  /** Components declared in the hint's file. The page gives an absolute path or one from the dev server's root; the map
   * gives paths from the application's folder, so the longest map path the hint ends with wins. */
  function inFile(components, file) {
    let best = [];
    for (const component of components) {
      if (file !== component.file && !file.endsWith(`/${component.file}`)) continue;
      if (best.length && component.file.length < best[0].file.length) continue;
      if (best.length && component.file.length > best[0].file.length) best = [];
      best.push(component);
    }
    return best;
  }

  /** One hint: `mapped` (with how it was found), `ambiguous`, `unindexed` (a project file the map does not list) or `outside`
   * (a library's component, or one whose file the build does not tell). `owner` is the mapped component around it. */
  function resolve(hint, components, owner) {
    if (isLibrary(hint.file)) return { state: 'outside', name: hint.name };
    const local = hint.file ? inFile(components, hint.file) : [];
    const exact = local.filter((component) => component.name === hint.name);
    if (exact.length === 1) return { state: 'mapped', id: exact[0].id, how: 'file' };
    if (hint.own && local.length === 1) return { state: 'mapped', id: local[0].id, how: 'file' };
    if (hint.selector) {
      const wanted = selectorKey(hint.selector);
      const selected = components.filter((component) => selectorKey(component.selector).split(',').includes(wanted));
      if (selected.length === 1) return { state: 'mapped', id: selected[0].id, how: 'selector' };
    }
    if (!(hint.own && hint.file)) {
      // By name: a bundler may add a digit to a repeated class name. The owner's `uses` tells two of the same name apart.
      let named = components.filter((component) => component.name === hint.name);
      if (!named.length && hint.name) named = components.filter((component) => component.name === hint.name.replace(/\d+$/, ''));
      const used = named.filter((component) => owner?.uses?.includes(component.id));
      if (used.length === 1) return { state: 'mapped', id: used[0].id, how: 'uses' };
      if (named.length === 1) return { state: 'mapped', id: named[0].id, how: 'name' };
      if (named.length > 1) return { state: 'ambiguous', name: hint.name, ids: named.map((component) => component.id) };
    }
    if (local.length === 1) return { state: 'mapped', id: local[0].id, how: 'file' };
    return hint.file ? { state: 'unindexed', name: hint.name, file: hint.file } : { state: 'outside', name: hint.name };
  }

  /** The chain around an element, innermost first, without repeats; `picked` is the first entry that is the project's own code. */
  function match(rawHints, map) {
    const components = map.components || [];
    const byId = new Map(components.map((component) => [component.id, component]));
    const chain = [];
    let owner = null;
    for (const hint of cleanHints(rawHints).reverse()) {                 // outermost first: each entry's owner is known
      const entry = resolve(hint, components, owner);
      if (entry.state === 'mapped') { owner = byId.get(entry.id); entry.name = owner.name; }
      const last = chain[0];
      if (last && last.state === entry.state && (entry.id ? last.id === entry.id : last.name === entry.name && last.file === entry.file)) continue;
      chain.unshift(entry);
    }
    return { chain, picked: chain.findIndex((entry) => entry.state !== 'outside') };
  }

  /** The workspace application an element is in: the one that contains a component around it that no other contains. */
  function appOf(rawHints, map) {
    const { chain } = match(rawHints, map);
    const byId = new Map((map.components || []).map((component) => [component.id, component]));
    const only = chain.map((entry) => (entry.id ? byId.get(entry.id)?.apps : null)).filter((apps) => apps?.length === 1).map((apps) => apps[0]);
    return only.length && only.every((app) => app === only[0]) ? only[0] : null;
  }

  /** The component the application starts from: code renders it too, but around every screen. The map does not mark it. */
  const isRoot = (component) => component.selector === 'app-root' || /^(App|AppComponent|AppRoot)$/.test(component.name);

  /** What changing one component reaches: the screens that render it, through every component that contains it. A dialog
   * opened from code has no route or template above it, so `opened` names what the map cannot follow to a screen. */
  function impact(map, id) {
    const components = map.components || [];
    const byId = new Map(components.map((component) => [component.id, component]));
    const parents = new Map();
    for (const component of components) for (const child of component.uses || []) parents.set(child, [...(parents.get(child) || []), component.id]);
    const reached = new Set([id]);                                       // grows while it is read: parents of parents
    for (const item of reached) for (const parent of parents.get(item) || []) reached.add(parent);
    const routes = (map.routes || []).filter((route) => route.component_id && reached.has(route.component_id));
    const screens = new Set([...routes.filter((route) => route.component_id === id), ...routes].map((route) => route.path));
    const opened = [], layouts = [];
    for (const item of reached) {
      const component = byId.get(item);
      if (!component) continue;
      for (const path of component.layout_of || []) screens.add(path);
      if (parents.has(item) || component.unused || (component.layout_of || []).length || routes.some((route) => route.component_id === item)) continue;
      (component.layout || isRoot(component) ? layouts : opened).push({ id: item, name: component.name });
    }
    // A map from before DIA told a workspace's applications apart gives each root the routes of all of them.
    const roots = components.filter((component) => isRoot(component) && !component.apps);
    const mixed = roots.length > 1 && roots.some((component) => reached.has(component.id) && (component.layout_of || []).length) ? roots.length : 0;
    return { mixed, screens: [...screens], containers: reached.size - 1, opened, layouts, unused: byId.get(id)?.unused === true,
      unused_note: map.unused_note || null, has_routes: (map.routes || []).length > 0 };
  }

  /** What the UI map shows about one component (web/src/utils/uiMap.ts: routesOf, usedBy, requestsOf). */
  function detail(map, id) {
    const byId = new Map((map.components || []).map((component) => [component.id, component]));
    const component = byId.get(id);
    if (!component) return null;
    const short = (item) => ({ id: item.id, name: item.name });
    const stores = new Map((map.stores || []).map((store) => [store.id, store]));
    const seen = new Set();
    const requests = [];
    for (const [ids, direct] of [[component.http_calls, true], [component.via_imports, false]]) {
      for (const index of ids || []) {
        const call = map.http_calls?.[index];
        if (!call || seen.has(index)) continue;
        seen.add(index);
        requests.push({ method: call.method, url: call.url || call.raw, dynamic: !call.url, at: `${call.file}:${call.line}`, direct });
      }
    }
    return {
      other_apps: (component.apps || []).filter((app) => app !== map.app).map((app) => (map.workspace_apps || []).find((item) => item.root === app)?.name || app),
      id: component.id, name: component.name, file: component.file, line: component.line, selector: component.selector || null,
      routes: (map.routes || []).filter((route) => route.component_id === id).map((route) => route.path),
      uses: (component.uses || []).map((item) => byId.get(item)).filter(Boolean).map(short),
      used_by: [...byId.values()].filter((item) => (item.uses || []).includes(id)).map(short),
      stores: (component.stores || []).map((item) => stores.get(item)).filter(Boolean).map((store) => ({ name: store.name, kind: store.kind, at: `${store.file}:${store.line}` })),
      requests, impact: impact(map, id),
    };
  }

  /** The routes that answer one request of the map, over the back ends that could be read. */
  function behind(answer, method, url) {
    const short = (value) => (typeof value === 'string' ? value.slice(0, 400) : null);
    return (Array.isArray(answer?.back_ends) ? answer.back_ends : []).filter((row) => row.available).flatMap((row) => (row.handlers?.[`${method} ${url}`] || []).map((item) => ({
      back_end: row.project_id, route: short(item.route), handler: short(item.handler) || 'closure', file: short(item.file), line: Number(item.line) || null, possible: item.possible === true })));
  }

  /** The back-end code behind a component's requests, in their order: `found` per back end, or null where the map has no
   * address to look up. `state` says why nothing can be found at all. */
  function handlers(map, id, answer) {
    const requests = detail(map, id)?.requests || [];
    const all = Array.isArray(answer?.back_ends) ? answer.back_ends : [];
    const usable = all.filter((row) => row.available);
    return {
      state: usable.length ? 'ready' : all.length ? 'unavailable' : answer?.hidden ? 'hidden' : 'none',
      reasons: all.filter((row) => !row.available).map((row) => `${row.project_id}: ${row.reason}`),
      back_ends: usable.map((row) => row.project_id), hidden: Number(answer?.hidden) || 0,
      requests: requests.map((call) => (call.dynamic ? null : behind(answer, call.method, call.url))),
    };
  }

  /** When the routes behind a component's requests were last recorded: per back end, only the routes `found` names. */
  function usage(answer, found) {
    const wanted = new Set(found.flat().filter(Boolean).map((entry) => `${entry.back_end} ${entry.route}`));
    return Object.fromEntries((Array.isArray(answer?.back_ends) ? answer.back_ends : []).map((row) => [row.project_id, {
      available: row.available === true, reason: typeof row.reason === 'string' ? row.reason.slice(0, 400) : null, since: Number(row.since) || null, hours: Number(row.window_hours) || 0,
      routes: Object.fromEntries(Object.entries(row.routes || {}).filter(([route]) => wanted.has(`${row.project_id} ${route}`)).map(([route, item]) => [route, { requests: Number(item?.requests) || 0, last: Number(item?.last) || null }])),
    }]));
  }

  const api = { cleanHints, inFile, match, detail, impact, appOf, handlers, behind, usage };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrMatch = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
