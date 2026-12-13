/* Runs in the page (world MAIN, document_start) on sites the developer chose. Reports one screen view per navigation:
 * the path relative to the page's <base>, load timings and Web Vitals. It sends the path, never a screen name: the helper
 * resolves it against the front end's route templates, so no router hook is needed in any framework. A page that
 * already calls window.indexrBrowser.setRoute(name) keeps working: the name is sent as `route` and wins. */
(function (root) {
  'use strict';

  /** The path the router sees: relative to <base href> when the page has one (a tenant prefix), or the hash path of a hash router. */
  function viewPath(pathname, hash, basePath) {
    var path = pathname || '/';
    if (hash && /^#!?\//.test(hash)) path = hash.replace(/^#!?/, '').split('?')[0];
    else if (basePath && basePath !== '/' && path.indexOf(basePath) === 0) path = '/' + path.slice(basePath.length);
    else if (basePath && basePath !== '/' && path + '/' === basePath) path = '/';
    return path.charAt(0) === '/' ? path : '/' + path;
  }

  function randomHex(length, crypto) {
    var bytes = new Uint8Array(length / 2);
    crypto.getRandomValues(bytes);
    var out = '';
    for (var i = 0; i < bytes.length; i += 1) out += (bytes[i] < 16 ? '0' : '') + bytes[i].toString(16);
    return /^0+$/.test(out) ? randomHex(length, crypto) : out;
  }

  function int(value) { return typeof value === 'number' && isFinite(value) && value >= 0 ? Math.round(value) : undefined; }

  /** One `page` span in the shape the relay validates, plus `path` (or `route`) for the helper to resolve. */
  function buildSpan(view, endedAt) {
    var span = { type: 'page', trace_id: view.trace, span_id: view.span, start_ms: view.start,
                 duration_ms: Math.min(Math.max(0, Math.round(endedAt - view.t0)), 1800000) };
    if (view.route) span.route = view.route; else span.path = view.path;
    ['fcp_ms', 'lcp_ms', 'ttfb_ms'].forEach(function (key) { var value = int(view[key]); if (value !== undefined) span[key] = value; });
    if (typeof view.cls === 'number' && view.cls >= 0 && view.cls <= 100) span.cls = Math.round(view.cls * 1000) / 1000;
    return span;
  }

  function install(env) {
    if (env.indexrBrowser || env.top !== env.self) return;       // already installed by the project, or inside a frame
    var doc = env.document, perf = env.performance;
    var baseElement = null, view = null, pending = [];

    function basePath() {
      baseElement = baseElement || doc.querySelector && doc.querySelector('base[href]');
      if (!baseElement) return null;
      try { return new env.URL(baseElement.getAttribute('href'), env.location.href).pathname; } catch (error) { return null; }
    }
    function currentPath() { return viewPath(env.location.pathname, env.location.hash, basePath()); }
    function startView(initial) {
      view = { trace: randomHex(32, env.crypto), span: randomHex(16, env.crypto), start: Date.now(), t0: perf.now(), path: currentPath(), initial: initial };
      if (initial) {
        var nav = perf.getEntriesByType && perf.getEntriesByType('navigation')[0];
        if (nav) { view.ttfb_ms = nav.responseStart; view.t0 = 0; view.start = Math.round(perf.timeOrigin); }
      }
    }
    function endView() {
      if (!view) return;
      pending.push(buildSpan(view, perf.now()));
      view = null;
    }
    function flush() {
      if (!pending.length) return;
      var spans = pending.splice(0, 20);
      try { env.postMessage({ source: 'indexr-live', type: 'batch', payload: { v: 1, spans: spans } }, env.location.origin); } catch (error) { /* never break the page */ }
    }
    function navigated() {
      if (!view) return;
      var path = currentPath();
      if (path === view.path && !view.route) return;
      endView(); flush(); startView(false);
    }

    startView(true);
    if (env.PerformanceObserver) {
      var observe = function (type, handler) {
        try { new env.PerformanceObserver(function (list) { list.getEntries().forEach(handler); }).observe({ type: type, buffered: true }); } catch (error) { /* unsupported entry type */ }
      };
      observe('paint', function (entry) { if (entry.name === 'first-contentful-paint' && view && view.initial) view.fcp_ms = entry.startTime; });
      observe('largest-contentful-paint', function (entry) { if (view && view.initial) view.lcp_ms = entry.startTime; });
      observe('layout-shift', function (entry) { if (view && !entry.hadRecentInput) view.cls = (view.cls || 0) + entry.value; });
    }
    ['pushState', 'replaceState'].forEach(function (name) {
      var original = env.history[name];
      env.history[name] = function () { var result = original.apply(this, arguments); env.setTimeout(navigated, 0); return result; };
    });
    env.addEventListener('popstate', function () { env.setTimeout(navigated, 0); });
    env.addEventListener('hashchange', function () { env.setTimeout(navigated, 0); });
    doc.addEventListener('visibilitychange', function () { if (doc.visibilityState === 'hidden') { endView(); flush(); startView(false); } });
    env.addEventListener('pagehide', function () { endView(); flush(); });
    env.indexrBrowser = {
      sampled: true,
      setRoute: function (route) { if (view && typeof route === 'string' && route.length <= 200) view.route = route; },
      flush: function () { endView(); flush(); startView(false); },
      traceparent: function () { return view ? '00-' + view.trace + '-' + view.span + '-01' : null; },
    };
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { viewPath: viewPath, buildSpan: buildSpan, randomHex: randomHex, install: install };
  else if (root && root.document) install(root);
})(typeof window !== 'undefined' ? window : undefined);
