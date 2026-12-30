/* Measures the visit that is going on: LCP, INP and CLS of the page's current screen, as collector.js defines them, but on any
 * site and before the visit ends. Runs beside the panel (isolated world) while the inspector is open. What the inspector
 * causes itself is left out: its panel's text and movements, and presses on it or on the page while selecting. */
(function (root) {
  'use strict';

  const QUIET = 1000, LONGEST = 5000;                                       // ms

  /** `own(event)`: a press that is not the developer using the page. `inPanel(rect)`: a place inside the panel.
   * `path()`: the page's current screen address. `changed()`: called when a figure may have changed. */
  function watch(env, { own, inPanel, path, changed }) {
    const perf = env.performance;
    const supported = env.PerformanceObserver?.supportedEntryTypes || [];
    const opened = perf.now();
    const load = perf.getEntriesByType('navigation')[0];
    let at = path();
    // A page that changed its screen before the inspector opened does not say when, so only what follows can be told apart.
    let since = 'load', start = 0;
    try { if (path(new URL(load.name)) !== at) { since = 'opened'; start = opened; } } catch (error) { since = 'opened'; start = opened; }
    let lcp = null, painted = opened, shifts = [], presses = new Map();
    let unsettle = () => {};
    const ownTimes = [], ownPresses = new Set();

    const PRESSES = ['pointerdown', 'pointerup', 'click', 'keydown', 'keyup'];
    const onPress = (event) => { if (own(event)) { ownTimes.push(event.timeStamp); if (ownTimes.length > 200) ownTimes.shift(); } };
    PRESSES.forEach((type) => env.addEventListener(type, onPress, true));

    const handlers = {
      'largest-contentful-paint': (entry) => {
        painted = perf.now();
        if (entry.element || entry.startTime < opened) lcp = entry.startTime;   // text of the panel has no element here
      },
      'layout-shift': (entry) => {
        const sources = entry.sources || [];
        if (entry.hadRecentInput || (sources.length && sources.every((source) => !source.node && inPanel(source.currentRect)))) return;
        shifts.push({ at: entry.startTime, value: entry.value });
      },
      event: (entry) => {
        const id = entry.interactionId;
        if (!(id > 0)) return;
        if (ownTimes.some((time) => Math.abs(time - entry.startTime) < 0.05)) { ownPresses.add(id); presses.delete(id); }
        if (ownPresses.has(id)) return;                                    // one press is several events
        const known = presses.get(id);
        presses.set(id, { at: known?.at ?? entry.startTime, ms: Math.max(known?.ms || 0, entry.duration) });
      },
    };
    const observers = Object.entries(handlers).filter(([type]) => supported.includes(type)).map(([type, handle]) => {
      const observer = new env.PerformanceObserver((list) => { list.getEntries().forEach(handle); changed(); });
      try { observer.observe({ type, buffered: true, ...(type === 'event' ? { durationThreshold: 16 } : {}) }); } catch (error) { /* the figure stays unmeasured */ }
      return observer;
    });

    return {
      /** Call when the address may have changed: another path is another visit, as in collector.js. */
      moved() {
        const now = path();
        if (now === at) return;
        at = now; since = 'moved'; start = perf.now();
        shifts = []; presses = new Map();
        changed();
      },
      /** The figures so far; null for one that was not measured. LCP exists for a full page load only. */
      read() {
        const slowest = [...presses.values()].filter((press) => press.at >= start).map((press) => press.ms);
        return { since, lcp: since === 'load' ? lcp : null, inp: slowest.length ? Math.max(...slowest) : null,
          cls: supported.includes('layout-shift') ? shifts.filter((shift) => shift.at >= start).reduce((sum, shift) => sum + shift.value, 0) : null };
      },
      /** Calls back once the page has loaded and shown nothing larger for a second, at the first press or key, or after 5 s.
       * The browser reports only what is larger than all before it, so the panel's text would hide the page's own LCP. */
      settled(callback) {
        const from = perf.now();
        const ENDS = ['pointerdown', 'keydown'];
        const done = () => { unsettle(); callback(); };
        const timer = env.setInterval(() => {
          const now = perf.now();
          if (now - from >= LONGEST || (env.document.readyState === 'complete' && now - Math.max(painted, from) >= QUIET)) done();
        }, 100);
        ENDS.forEach((type) => env.addEventListener(type, done, true));
        unsettle = () => { env.clearInterval(timer); ENDS.forEach((type) => env.removeEventListener(type, done, true)); };
      },
      stop() {
        unsettle();
        observers.forEach((observer) => observer.disconnect());
        PRESSES.forEach((type) => env.removeEventListener(type, onPress, true));
      },
    };
  }

  const api = { watch };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrVisit = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
