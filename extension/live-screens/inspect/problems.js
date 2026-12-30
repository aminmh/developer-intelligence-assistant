/* Turns what the page reports into a problem a developer can act on: which request of the UI map failed, or which file threw,
 * and in which component. Values that can belong to a person are taken out here, before anything is shown or sent.
 * Runs in the background worker. */
(function (root) {
  'use strict';
  const text = (value, limit) => (typeof value === 'string' ? value.slice(0, limit) : '');
  const ID = /^\d+$|^[0-9a-f]{8}-[0-9a-f-]{27}$|^[0-9a-f]{16,}$|[@%]|^(?=.*\d.*\d.*\d.*\d).+$|^.{41,}$/i;

  /** An error's message without addresses' queries, emails, ids, long numbers, free text in quotes, or SQL with its values. */
  function cleanText(value, limit = 500) {
    return text(value, 4000)
      .replace(/\((?:Connection|SQL):[\s\S]*$/, '(SQL left out)')
      .replace(/\b(https?:\/\/[^\s?#"')]+)[?#][^\s"')]*/gi, '$1')
      .replace(/[^\s@"'<>(]+@[^\s@"'<>)]+\.[^\s@"'<>),.]+/g, '<email>')
      .replace(/\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{22}\b/gi, '<id>')
      .replace(/\b(?=[\w-]*\d)(?=[\w-]*[a-z])[\w-]{24,}\b/gi, '<token>')
      .replace(/(["'`])((?:(?!\1)[^\n]){1,400})\1/g, (whole, quote, inside) => (/^[\w$.\-[\]\\:<>/{}#]{1,80}$/.test(inside) ? whole : `${quote}<text>${quote}`))
      .replace(/(SQLSTATE\[\w+\])|(?<!\w)\d[\d .,-]{2,}\d(?!\w)/g, (whole, keep) => keep || (whole.replace(/\D/g, '').length > 4 ? '<number>' : whole))
      .replace(/[\u0000-\u0008\u000b-\u001f]/g, ' ').trim().slice(0, limit);
  }

  function split(url) {
    let parsed;
    try { parsed = new URL(url, 'http://page.invalid'); } catch (error) { return null; }
    return { host: parsed.host, segments: parsed.pathname.split('/').filter(Boolean) };
  }
  /** An address without its query, and with ids as `{id}`; another host is named. */
  function cleanUrl(url, origin) {
    const parts = split(url);
    if (!parts) return '';
    const path = `/${parts.segments.map((part) => (ID.test(part) ? '{id}' : part)).join('/')}`;
    let own = '';
    try { own = new URL(origin).host; } catch (error) { /* no origin */ }
    return (parts.host === own || parts.host === 'page.invalid' ? path : `${parts.host}${path}`).slice(0, 300);
  }

  const isBlank = (part) => /[{}]|^:/.test(part);
  const templateOf = (url) => String(url).replace(/^[a-z][a-z0-9+.-]*:\/\/[^/]*/i, '').replace(/[?#].*$/, '').split('/').filter(Boolean);

  /** The UI map's requests an address belongs to: those with the most equal parts, compared from the end, since a front end adds
   * its API's base address at run time. `files` (of the stack) decide between equals. `sure` is false for a partial match. */
  function callsOf(map, method, url, files = []) {
    const actual = split(url)?.segments || [];
    let best = { score: 0, calls: [], sure: false };
    for (const call of map.http_calls || []) {
      if (!call.url || (method && call.method !== method && !/^(ANY|\*)$/.test(call.method || '*'))) continue;
      let template = templateOf(call.url);
      while (template.length && isBlank(template[0]) && (template.length > actual.length || !isBlank(template[1] || '{}'))) template = template.slice(1);   // {apiUrl}/orders
      if (!template.length || template.length > actual.length) continue;
      const tail = actual.slice(actual.length - template.length);
      if (!template.every((part, index) => isBlank(part) || part === tail[index])) continue;
      const equal = template.filter((part) => !isBlank(part)).length;
      if (!equal) continue;
      const score = equal * 100 + template.length + (files.some((file) => file === call.file || file.endsWith(`/${call.file}`)) ? 50 : 0);
      const extra = actual.slice(0, actual.length - template.length);
      const sure = extra.every((part) => /^(api|v\d+|rest|backend|index\.php)$/i.test(part)) || extra.length < 2;
      if (score > best.score) best = { score, calls: [call], sure };
      else if (score === best.score) best.calls.push(call);
    }
    if (new Set(best.calls.map((call) => call.url)).size > 1) best.sure = false;
    return { calls: best.calls, sure: best.sure };
  }

  /** The different requests of the UI map an address belongs to. `sure`: there is only one. */
  function callsNamed(map, method, url) {
    const { calls, sure } = callsOf(map, method || null, String(url || ''));
    const named = [...new Map(calls.map((call) => [`${call.method} ${call.url}`, { method: call.method, url: call.url }])).values()];
    return { calls: named, sure: sure && named.length === 1 };
  }

  /** The first frame in the project's own code, and the first one that is in a component. */
  function placeOf(map, frames) {
    const own = (Array.isArray(frames) ? frames : []).slice(0, 40).map((frame) => ({ file: text(frame?.file, 1000), fn: text(frame?.fn, 200) }))
      .filter((frame) => frame.file && !/(^|\/)node_modules\//.test(frame.file));
    let component = null;
    for (const frame of own) {
      const inside = root.IndexrMatch.inFile(map.components || [], frame.file);
      const owner = frame.fn.split('.')[0].replace(/^(new|async) /, '');
      component = inside.find((item) => item.name === owner) || (inside.length === 1 ? inside[0] : null);
      if (component) break;
    }
    return { place: own[0] || null, files: own.map((frame) => frame.file), component };
  }

  /** The frames that can have sent a request. A template that is being drawn creates the components in it, so a parent's
   * template is in the stack of what its children do when they start. */
  const callersOf = (frames) => (Array.isArray(frames) ? frames : []).filter((frame) => !/(^|\.)(\w+_Template|_sfc_render)$/.test(String(frame?.fn || '')));

  const short = (component) => ({ id: component.id, name: component.name, file: component.file });
  /** The component each call stack leads to, or null; and the components whose code has the request, for when none does. */
  function sendersOf(map, { method, url }, stacks) {
    const having = (field) => (map.components || []).filter((item) => (item[field] || []).some((index) => map.http_calls?.[index]?.method === method && map.http_calls[index].url === url));
    const direct = having('http_calls');
    return { senders: (Array.isArray(stacks) ? stacks : []).slice(0, 20).map((frames) => { const { component } = placeOf(map, callersOf(frames)); return component ? short(component) : null; }),
      candidates: [...direct, ...having('via_imports').filter((item) => !direct.includes(item))].slice(0, MAX_CANDIDATES).map(short) };
  }
  const MAX_CANDIDATES = 40, MAX_FINDINGS = 8;

  /** One report of the page as a problem; null when it says nothing. `raw.frames` come from the panel, which reads the scripts. */
  function describe(map, raw, origin) {
    const { place, files, component } = placeOf(map, raw?.type === 'request' ? callersOf(raw.frames) : raw?.frames);
    const at = Number(raw?.at) || Date.now();
    if (raw?.type === 'error') {
      const name = text(raw.name, 200).replace(/[^\w$.:]/g, '') || 'Error';
      const message = cleanText(raw.message);
      return { key: `error|${name}|${message}|${place?.file || ''}`, kind: 'error', title: `${name}: ${message}`, at, place, component: component ? short(component) : null, candidates: [], call: null };
    }
    if (raw?.type !== 'request') return null;
    const method = /^[A-Z]{2,10}$/.test(raw.method || '') ? raw.method : null;
    const { calls, sure } = callsOf(map, method, String(raw.url || ''), files);
    const url = calls.length && sure ? calls[0].url : cleanUrl(raw.url, origin);
    const found = [];
    if (!component && calls.length) {
      const wanted = new Set(calls.map((call) => (map.http_calls || []).indexOf(call)));
      const having = (field) => (map.components || []).filter((item) => (item[field] || []).some((index) => wanted.has(index)));
      found.push(...having('http_calls'));
      if (!found.length) found.push(...having('via_imports'));
    }
    const status = Number(raw.status) || 0;
    const server = raw.server && typeof raw.server === 'object' ? { exception: text(raw.server.exception, 300).replace(/[^\w\\$.:@/-]/g, ''), message: cleanText(raw.server.message), file: text(raw.server.file, 1000), line: Number(raw.server.line) || null } : null;
    return { key: `request|${method || ''}|${url}|${status}`, kind: 'request', title: `${method ? `${method} ` : ''}${url} ${status ? `returned ${status}` : 'got no answer'}`, at,
      method, url, status, ms: Number(raw.ms) || null, earlier: raw.earlier === true, server, place, component: component || (sure && found.length === 1) ? short(component || found[0]) : null,
      candidates: component || (sure && found.length === 1) ? [] : found.slice(0, MAX_CANDIDATES).map(short), host: split(raw.url)?.host || '',
      call: calls.length ? { method: calls[0].method, url: calls[0].url, sure } : null };
  }

  /** The address of a request as a contract knows it: what the front end adds in front stays, ids give way to the UI map's names. */
  function addressOf(call, url) {
    const actual = split(url)?.segments || [];
    let template = templateOf(call.url);
    while (template.length && isBlank(template[0]) && (template.length > actual.length || !isBlank(template[1] || '{}'))) template = template.slice(1);
    return `/${[...actual.slice(0, actual.length - template.length), ...template].join('/')}`;
  }

  /** What an answer that differs from the code or the contract tells, as a problem. */
  function describeAnswer(map, raw, { calls, items, more, contract }) {
    const { method, url } = calls[0];
    const wanted = new Set(calls.map((call) => (map.http_calls || []).indexOf(call)));
    const readers = new Set(items.flatMap((item) => item.reads.flatMap((read) => [...read.components])));
    const found = (map.components || []).filter((component) => readers.has(component.id) && (component.field_reads || []).some((read) => wanted.has(read.call))).map(short);
    const [first] = items.flatMap((item) => item.reads.flatMap((read) => read.places));
    return { key: `contract|${method}|${url}`, kind: 'contract', title: `${method} ${url} answered without what your code reads`, at: Number(raw.at) || Date.now(), method, url, status: Number(raw.status) || 0,
      findings: items.slice(0, MAX_FINDINGS).map(root.IndexrContract.say), more, contract, call: { method, url, sure: true }, place: first ? { file: first.file, fn: '' } : null,
      component: found.length === 1 ? found[0] : null, candidates: found.length === 1 ? [] : found.slice(0, MAX_CANDIDATES) };
  }

  /** The key of a request that worked, to compare with the problems': without the status. */
  function requestKey(map, raw, origin) {
    const { calls, sure } = callsOf(map, raw.method, String(raw.url || ''));
    return `request|${raw.method}|${calls.length && sure ? calls[0].url : cleanUrl(raw.url, origin)}|`;
  }

  /** A short mark of one exact address, to tell "this request works now" from "another id works". It cannot be read back. */
  function markOf(url) {
    let hash = 5381;
    for (const char of String(url || '').replace(/#.*$/, '')) hash = ((hash * 33) ^ char.codePointAt(0)) >>> 0;
    return hash.toString(36);
  }

  /** A problem's key without the request's method: the browser's own list of earlier requests does not know it. */
  const anyMethod = (key) => key.replace(/^request\|[A-Z]*\|/, 'request||');
  const sameProblem = (one, other) => one === other || (/^request\|\|/.test(one) || /^request\|\|/.test(other)) && anyMethod(one) === anyMethod(other);

  /** What a request that worked says about the problems: the ones it fixes, and the ones where only another address worked.
   * A problem with several failing addresses is fixed when each of them works. */
  function worked(problems, key, url) {
    const mark = markOf(url);
    const same = problems.filter((item) => item.kind === 'request' && (item.key.startsWith(key) || item.key.startsWith(anyMethod(key))));
    const fixed = [], other = [];
    for (const item of same) {
      const left = (item.marks || []).filter((entry) => entry !== mark);
      if (left.length === (item.marks || []).length) other.push(item);
      else { item.marks = left; (left.length ? other : fixed).push(item); }
    }
    return { fixed, other };
  }

  /** Whether an error is gone after a reload. Only one that came by itself, without a press, on the same page can be judged:
   * it had the time to come back, and nothing else that failed can be what kept it away. */
  function isGone(item, { path, sinceLoad, othersFailed }) {
    return item.kind === 'error' && item.before === true && item.alone === true && item.path === path && !othersFailed && sinceLoad >= Math.max(4000, (item.after || 0) + 3000);
  }

  /** A failed request as the UI map names it, with when it was sent, to find what the back end did; null when that is not certain. */
  function requestOf(problem) {
    const { call, at, ms, status, kind } = problem || {};
    if (kind !== 'request' || !call?.sure || !/^[A-Z]{2,10}$/.test(call.method || '')) return null;
    const whole = (value) => Math.max(0, Math.round(Number(value) || 0));
    return { method: call.method, url: text(call.url, 1000), status: whole(status), at: whole(at), ms: whole(ms), ...(/^[0-9a-f]{32}$/.test(problem.trace || '') ? { trace: problem.trace } : {}) };
  }

  /** What Developer Assistant is told: nothing the panel does not show. */
  function wire(problem) {
    if (!problem || typeof problem !== 'object') return null;
    return { kind: ['error', 'contract'].includes(problem.kind) ? problem.kind : 'request', title: cleanText(problem.title, 800),
      ...(problem.kind === 'contract' ? { findings: (problem.findings || []).slice(0, MAX_FINDINGS).map((line) => text(line, 500)) } : {}),
      ...(requestOf(problem) ? { request: requestOf(problem) } : {}),
      ...(problem.place?.file ? { place: { file: text(problem.place.file, 400), fn: text(problem.place.fn, 200) } } : {}),
      ...(problem.server?.exception ? { server: { exception: text(problem.server.exception, 300), message: cleanText(problem.server.message), file: text(problem.server.file, 400), line: Number(problem.server.line) || null } } : {}),
      ...(Array.isArray(problem.handlers) && problem.handlers.length === 1 && problem.handlers[0].file ? { handler: { project: text(problem.handlers[0].back_end, 128), handler: text(problem.handlers[0].handler, 300), file: text(problem.handlers[0].file, 400), line: Number(problem.handlers[0].line) || null } } : {}) };
  }

  const api = { cleanText, cleanUrl, callsOf, callsNamed, sendersOf, placeOf, describe, describeAnswer, addressOf, requestKey, markOf, sameProblem, worked, isGone, requestOf, wire };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; root.IndexrMatch = root.IndexrMatch || require('./match.js'); root.IndexrContract = root.IndexrContract || require('./contract.js'); }
  else root.IndexrProblems = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
