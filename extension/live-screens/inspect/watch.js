/* Runs in the page (world MAIN) while the component inspector is open: reports the requests it sends (method, address, status, time and call stack)
 * and errors that are thrown or logged, as events on the document that only carry strings. It never reads what a request sent. Of a response it
 * reads only a server error's own report (exception, message, file, line), and only when the status is 500 or more. When the
 * developer turned the check of answers on, it also reads JSON answers, and passes on their field names and types: no value. */
(function (root) {
  'use strict';
  var MAX_QUEUE = 100;

  /** The exception a back end in debug mode names in a JSON error: Laravel's and Symfony's shapes. */
  function serverError(text) {
    var body;
    if (typeof text !== 'string' || text.length > 5000000) return null;
    try { body = JSON.parse(text); } catch (error) { return null; }
    if (!body || typeof body !== 'object') return null;
    var first = Array.isArray(body.trace) && body.trace[0] ? body.trace[0] : {};
    var exception = body.exception || body.class;
    if (typeof exception !== 'string') return null;
    return { exception: exception.slice(0, 300), message: String(body.message || body.detail || '').slice(0, 2000),
             file: String(body.file || first.file || '').slice(0, 1000), line: Number(body.line || first.line) || null };
  }

  /** The error behind what a framework logs; null for a failed request, which is reported as a request. */
  function original(value) {
    for (var i = 0; i < 4 && value; i += 1) {
      var inner = value.rejection || value.ngOriginalError;
      if (!inner || typeof inner !== 'object') break;
      value = inner;
    }
    if (!value || typeof value !== 'object' || typeof value.message !== 'string') return null;
    if (value.name === 'HttpErrorResponse' || value.name === 'AbortError' || value.isAxiosError) return null;
    return value;
  }

  /** The field names and types of JSON values taken together: {t: types, k: fields, i: list item, e: empty list, cut: true when
   * not everything was looked at}. Of a list, the first 20 items stand for all. */
  function shapeOf(values, depth, left) {
    var node = { t: [] }, objects = [], items = [], lists = 0;
    values.forEach(function (value) {
      var type = value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
      if (node.t.indexOf(type) < 0) node.t.push(type);
      if (type === 'object') objects.push(value);
      if (type === 'array') { lists += 1; if (items.length < 100) items.push.apply(items, value.slice(0, 20)); }
    });
    if (depth > 8 && (objects.length || items.length)) { node.cut = true; if (objects.length) node.k = {}; return node; }
    if (objects.length) {
      var byName = new Map();
      node.k = {};
      objects.forEach(function (object) { Object.keys(object).forEach(function (name) { if (!byName.has(name)) byName.set(name, []); byName.get(name).push(object[name]); }); });
      byName.forEach(function (children, name) {
        left.count -= 1;
        if (left.count < 0 || name.length > 100 || name === '__proto__') node.cut = true;
        else node.k[name] = shapeOf(children, depth + 1, left);
      });
    }
    if (lists && !items.length) node.e = true;
    if (items.length) node.i = shapeOf(items, depth + 1, left);
    return node;
  }
  var MAX_ANSWER = 1000000;
  function isJson(type, length) { return /[/+]json/i.test(type || '') && !(Number(length) > MAX_ANSWER); }

  function install(env) {
    var doc = env.document, on = false, ready = false, queue = [], checking = false, looked = new Map(), reported = new WeakSet(), xhrs = new WeakMap(), hooks = [];
    var since = env.performance ? env.performance.now() : 0;

    function emit(item) {
      if (!on) return;
      if (!ready) { if (queue.length < MAX_QUEUE) queue.push(item); return; }
      doc.dispatchEvent(new env.CustomEvent('indexr-problem', { detail: JSON.stringify(item) }));
    }
    /** Our own listeners stay out of Angular's zone, so watching a page does not make it render again. */
    function outside(run) { return env.Zone && env.Zone.root ? env.Zone.root.run(run) : run(); }
    /** An Error made at the call: its stack tells which code sent the request. */
    function here() {
      var limit = env.Error.stackTraceLimit;
      env.Error.stackTraceLimit = 200;                                     // interceptors put many library frames before the component
      try { return new env.Error(); } finally { env.Error.stackTraceLimit = limit; }
    }
    function absolute(url) { try { return new env.URL(String(url), doc.baseURI || env.location.href).href; } catch (error) { return ''; } }
    function begin(method, url) { return { method: String(method || 'GET').toUpperCase().slice(0, 10), url: absolute(url).slice(0, 4000), at: Date.now(), t0: env.performance.now(), from: here() }; }
    function end(call, status, text) {
      if (!/^https?:/.test(call.url)) return;
      if (status && status < 400) { emit({ type: 'ok', method: call.method, url: call.url, status: status, at: call.at, start: call.t0, ms: Math.round(env.performance.now() - call.t0), stack: String(call.from.stack || '').slice(0, 40000) }); return; }
      emit({ type: 'request', method: call.method, url: call.url, status: status, at: call.at, start: call.t0, ms: Math.round(env.performance.now() - call.t0),
             stack: String(call.from.stack || '').slice(0, 40000), server: status >= 500 ? serverError(text) : null });
    }
    /** Whether this answer is to be looked at: the check is on, and the same address was not looked at a moment ago. */
    function toLook(call, status, type, length) {
      if (!on || !checking || status < 200 || status > 299 || !/^https?:/.test(call.url) || !isJson(type, length)) return false;
      var key = call.method + ' ' + call.url, now = env.performance.now();
      if (now - (looked.get(key) || -5000) < 1000) return false;
      if (looked.size > 300) looked.clear();
      looked.set(key, now);
      return true;
    }
    /** Works when the page is idle. `give` returns the answer's value, or its text. */
    function look(call, status, give) {
      function work() {
        try {
          if (!on || !checking) return;
          var value = give();
          if (typeof value === 'string') { if (value.length > MAX_ANSWER) return; value = JSON.parse(value); }
          emit({ type: 'shape', method: call.method, url: call.url, status: status, at: call.at, shape: shapeOf([value], 0, { count: 500 }) });
        } catch (error) { /* not JSON after all */ }
      }
      if (typeof env.requestIdleCallback === 'function') env.requestIdleCallback(work, { timeout: 2000 }); else env.setTimeout(work, 50);
    }
    function report(value) {
      var error = original(value);
      if (!error || reported.has(error) || /^ResizeObserver loop/.test(error.message)) return;
      reported.add(error);
      emit({ type: 'error', name: String(error.name || 'Error').slice(0, 200), message: error.message.slice(0, 2000), stack: String(error.stack || '').slice(0, 8000), at: Date.now() });
    }

    /** Puts `make(original)` in place, and remembers how to take it away if nobody has wrapped it since. */
    function hook(target, name, make) {
      if (!target || typeof target[name] !== 'function') return;
      var before = target[name], own = Object.prototype.hasOwnProperty.call(target, name), after = make(before);
      target[name] = after;
      hooks.push(function () { if (target[name] !== after) return; if (own) target[name] = before; else delete target[name]; });
    }
    function onError(event) {
      if (event.error) report(event.error);
      else if (event.message && event.filename) emit({ type: 'error', name: 'Error', message: String(event.message).slice(0, 2000), at: Date.now(), stack: 'at (' + event.filename + ':' + event.lineno + ':' + event.colno + ')' });
    }
    function onRejection(event) { report(event.reason); }

    function start() {
      if (on) return;
      on = true;
      hook(env, 'fetch', function (before) {
        return function (input, init) {
          var call = null;
          try { if (on) call = begin((init && init.method) || (input && input.method), input && input.url ? input.url : input); } catch (error) { call = null; }
          var answer = before.apply(this, arguments);
          if (call) {
            try {
              outside(function () {
                answer.then(function (response) {
                  if (response.status < 500) {
                    if (toLook(call, response.status, response.headers.get('content-type'), response.headers.get('content-length'))) {
                      response.clone().text().then(function (text) { look(call, response.status, function () { return text; }); }, function () {});
                    }
                    end(call, response.status || 200);                      // an opaque answer has no status
                    return;
                  }
                  response.clone().text().then(function (text) { end(call, response.status, text); }, function () { end(call, response.status); });
                }, function (error) {
                  if (error && typeof error === 'object') { if (error.name === 'AbortError') return; reported.add(error); }
                  end(call, 0);
                });
              });
            } catch (error) { /* never break the page's request */ }
          }
          return answer;
        };
      });
      var xhr = env.XMLHttpRequest && env.XMLHttpRequest.prototype;
      hook(xhr, 'open', function (before) {
        return function (method, url) { if (on) xhrs.set(this, [method, url]); return before.apply(this, arguments); };
      });
      hook(xhr, 'send', function (before) {
        return function () {
          var self = this, opened = xhrs.get(self);
          if (on && opened) {
            try {
              var call = begin(opened[0], opened[1]), aborted = false;
              outside(function () {
                self.addEventListener('abort', function () { aborted = true; }, { once: true });
                self.addEventListener('loadend', function () {
                  if (aborted) return;
                  var text = null;
                  if (self.status >= 500) try { text = self.responseType === '' || self.responseType === 'text' ? self.responseText : self.responseType === 'json' ? JSON.stringify(self.response) : null; } catch (error) { text = null; }
                  end(call, self.status, text);
                  if (/^(|text|json)$/.test(self.responseType) && toLook(call, self.status, self.getResponseHeader('content-type'), self.getResponseHeader('content-length'))) {
                    look(call, self.status, function () { return self.responseType === 'json' ? self.response : self.responseText; });
                  }
                }, { once: true });
              });
            } catch (error) { /* never break the page's request */ }
          }
          return before.apply(self, arguments);
        };
      });
      hook(env.console, 'error', function (before) {
        return function () {
          if (on) try { Array.prototype.some.call(arguments, function (value) { if (!value || typeof value !== 'object' || typeof value.message !== 'string') return false; report(value); return true; }); } catch (error) { /* never break logging */ }
          return before.apply(this, arguments);
        };
      });
      env.addEventListener('error', onError);
      env.addEventListener('unhandledrejection', onRejection);
    }
    function stop() {
      on = ready = checking = false;
      queue = [];
      hooks.splice(0).forEach(function (undo) { undo(); });
      env.removeEventListener('error', onError);
      env.removeEventListener('unhandledrejection', onRejection);
    }

    outside(function () {
      doc.addEventListener('indexr-watch', function (event) {
        if (event.detail === 'check' || event.detail === 'uncheck') { checking = event.detail === 'check'; return; }
        if (event.detail !== 'start') { stop(); return; }
        if (!on) since = env.performance.now();
        start();
        ready = true;
        emit({ type: 'since', ms: since });                                  // what failed before this is read from the browser's own list
        queue.splice(0).forEach(emit);
      });
    });
    start();
  }

  if (typeof module !== 'undefined' && module.exports) { module.exports = { install: install, shapeOf: shapeOf, serverError: serverError, original: original }; return; }
  if (!root || root.__indexrWatch) return;
  root.__indexrWatch = true;
  install(root);
})(typeof window !== 'undefined' ? window : undefined);
