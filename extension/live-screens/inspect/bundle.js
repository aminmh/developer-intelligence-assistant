/* Finds the source file of an Angular class in a webpack dev server's script. Each module there starts with a comment naming
 * its path. Only the scripts a page has loaded are read, so two apps of a monorepo with the same class are told apart. */
(function (root) {
  'use strict';

  /** [{name, file, selectors}] for the project's classes in one script; library modules are left out. */
  function classesIn(script) {
    const classes = [];
    const parts = String(script).split(/^\s*!\*\*\* (\S+?)(?: \+ \d+ modules)? \*\*\*!\s*$/m);  // text, path, text, path, text...
    for (let index = 1; index < parts.length; index += 2) {
      const file = parts[index];
      if (!/^\.{1,2}\//.test(file) || /node_modules/.test(file)) continue;
      const source = parts[index + 1];
      for (const [, name] of source.matchAll(/\bclass ([A-Za-z_$][\w$]*)/g)) classes.push({ name, file: file.replace(/^\.\//, '').replace(/[?|].*$/, ''), selectors: [...source.matchAll(/selectors: (\[\[.*?\]\])/g)].map((match) => match[1]) });
    }
    return classes;
  }

  /** The one file that declares the hint's class, using its selector when several do; undefined when that is not certain. */
  function fileOf(classes, hint) {
    let files = classes.filter((item) => item.name === hint.name);
    if (new Set(files.map((item) => item.file)).size > 1 && hint.selector) {
      const words = hint.selector.split(/[[\]="]+/).filter(Boolean);
      files = files.filter((item) => item.selectors.some((selector) => words.every((word) => selector.includes(`"${word}"`))));
    }
    const names = new Set(files.map((item) => item.file));
    return names.size === 1 ? [...names][0] : undefined;
  }

  /** [{line, file}]: where each module starts in a webpack, esbuild (Angular 17 and later) or Turbopack script, in order. */
  const MARKS = [/^\s*!\*\*\* (\S+?)(?: \+ \d+ modules)? \*\*\*!\s*$/, /^\/\/ ((?:\.{0,2}\/)*[\w@.()[\]-]+\/[\w@./()[\]-]+\.(?:[mc]?[jt]sx?|vue|svelte))\s*$/, /^"\[project\]\/(\S+) \[/];
  function modulesIn(script) {
    const found = [];
    String(script).split('\n').forEach((line, index) => {
      if (line.length > 500) return;
      for (const mark of MARKS) { const match = mark.exec(line); if (match) { found.push({ line: index + 1, file: match[1].replace(/^\.\//, '').replace(/[?|].*$/, '') }); return; } }
    });
    return found;
  }
  /** The file of a line in that script. */
  function fileAt(modules, line) {
    let file = null;
    for (const item of modules) { if (item.line > line) break; file = item.file; }
    return file;
  }

  /** [{fn, url, line}] of an error's stack, in Chrome's and Firefox's spelling, without extensions' own frames. */
  function framesOf(stack) {
    return String(stack || '').split('\n').map((row) => {
      const match = /^\s*at (?:(.*?) )?\(?((?:https?|webpack-internal):\/\/.+?):(\d+)(?::\d+)?\)?\s*$/.exec(row) || /^(.*?)@((?:https?|webpack-internal):\/\/.+?):(\d+)(?::\d+)?$/.exec(row);
      return match ? { fn: (match[1] || '').replace(/\s*\[as .*\]$/, '').replace(/^async ?/, ''), url: match[2], line: Number(match[3]) } : null;
    }).filter(Boolean).slice(0, 200);
  }

  const api = { classesIn, fileOf, modulesIn, fileAt, framesOf };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrBundle = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
