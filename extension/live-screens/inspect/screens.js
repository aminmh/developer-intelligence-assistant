/* Live's figures for the screens a component is on: which screen the page's address is, and each screen's Web Vitals as the
 * panel shows them. They belong to a whole screen, never to one component. Runs in the background worker, and beside the
 * panel for the figures of the visit that is going on. */
(function (root) {
  'use strict';

  /** The path the router sees. The same as in collector.js, which has to stand alone in the page. */
  function viewPath(pathname, hash, basePath) {
    let path = String(pathname || '/');
    const base = String(basePath || '');
    if (/^#!?\//.test(hash || '')) path = String(hash).replace(/^#!?/, '').split('?')[0];
    else if (base && base !== '/' && path.startsWith(base)) path = `/${path.slice(base.length)}`;
    else if (base && base !== '/' && `${path}/` === base) path = '/';
    return path.startsWith('/') ? path : `/${path}`;
  }

  const FIXED = 2, PARAMETER = 1, REST = 0;                                // a fixed part beats a parameter, which beats a catch-all
  const partsOf = (value) => value.split('?')[0].split('#')[0].split('/').filter(Boolean);
  const kindOf = (part) => (part === '*' || part === '**' || /^\[\[?\.\.\.[\w-]+\]?\]$/.test(part) ? REST : part.startsWith(':') || /^\[[\w-]+\]$/.test(part) ? PARAMETER : FIXED);

  /** How a template fits a path, part by part, or null when it does not. */
  function fit(template, path) {
    const scores = [];
    for (const [index, part] of template.entries()) {
      const kind = kindOf(part);
      if (kind === REST) return [...scores, REST];                         // it takes the rest, including nothing
      if (index >= path.length || (kind === FIXED && part !== path[index])) return null;
      scores.push(kind);
    }
    return template.length === path.length ? scores : null;
  }
  function better(one, other) {
    const exact = (scores) => (scores.includes(REST) ? 0 : 1);
    if (exact(one) !== exact(other)) return exact(one) > exact(other);
    for (let index = 0; index < Math.max(one.length, other.length); index += 1) if (one[index] !== other[index]) return (one[index] ?? -1) > (other[index] ?? -1);
    return false;
  }

  /** The route path of the UI map that names an address, or null. The local helper names the stored views by the same rules
   * (projects/frontend/route_match.py), so the two must agree: screens.test.js has the cases of test_route_match.py. */
  function screenAt(map, path) {
    const actual = partsOf(path);
    let best = null;
    for (const { path: template } of map.routes || []) {
      if (typeof template !== 'string' || !template.startsWith('/')) continue;
      const scores = fit(partsOf(template), actual);
      if (scores && (!best || better(scores, best.scores))) best = { template, scores };
    }
    return best?.template ?? null;
  }

  const number = (value) => (typeof value === 'number' && Number.isFinite(value) ? value : null);
  const time = (value) => (value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`);
  /** One figure with its grade by Google's thresholds, as in the Live tab (web/src/utils/uiMap.ts). Not measured is not zero. */
  function vital(name, raw, good, poor, write) {
    const value = number(raw);
    return { name, text: value === null ? '–' : write(value), grade: value === null ? null : value <= good ? 'good' : value <= poor ? 'fair' : 'poor' };
  }

  const vitals = ({ lcp, inp, cls }) => [vital('LCP', lcp, 2500, 4000, time), vital('INP', inp, 200, 500, time), vital('CLS', cls, 0.1, 0.25, (value) => String(Math.round(value * 1000) / 1000))];

  /** What the panel lists: the page's own screen first, also without views, then the others that have some, as Live orders
   * them. `quiet` counts the rest, `counted` the views the figures come from when older ones were left out. */
  function summary(answer, screens, here) {
    if (answer?.available !== true) return { state: 'unavailable', reason: String(answer?.reason || 'Screen metrics could not be read.') };
    const known = (Array.isArray(answer.screens) ? answer.screens : []).filter((screen) => typeof screen?.route === 'string');
    const hours = number(answer.window_hours);
    if (!known.length) return { state: 'empty', hours };
    const wanted = new Set(here ? [here, ...screens] : screens);
    const row = (path, screen) => ({ path, here: path === here, views: number(screen?.views) || 0,
      last: Date.parse(`${String(screen?.last_view || '').replace(' ', 'T').slice(0, 23)}Z`) || null, poor: Math.round((number(screen?.poor_share) || 0) * 100),
      vitals: screen ? vitals({ lcp: screen.lcp_p75_ms, inp: screen.inp_p75_ms, cls: screen.cls_p75 }) : [] });
    const rows = known.filter((screen) => screen.route !== here && wanted.has(screen.route)).map((screen) => row(screen.route, screen));
    if (here) rows.unshift(row(here, known.find((screen) => screen.route === here)));
    return { state: 'ready', hours, rows, quiet: wanted.size - rows.length,
      counted: answer.truncated === true ? known.reduce((sum, screen) => sum + (number(screen.views) || 0), 0) : null };
  }

  const api = { viewPath, screenAt, vitals, summary };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrScreens = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
