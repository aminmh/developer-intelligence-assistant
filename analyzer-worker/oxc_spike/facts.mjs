#!/usr/bin/env node
// Oxc facts producer for the Oxc facts spike (branch spike/oxc-facts; throwaway, never merged).
// Plan: .archcore/frontend-assist/run-the-oxc-facts-spike.plan.md
//
//   node facts.mjs <app root> [--sample <name>]      -> facts JSON on stdout
//   node facts.mjs --version                          -> pinned package versions
//
// Reads source only: no project script, no network, no write. Recognizers check where a name
// comes from (its import) instead of matching names, and follow constants across files.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { parseSync, visitorKeys } from 'oxc-parser';
import { ResolverFactory } from 'oxc-resolver';

const require = createRequire(import.meta.url);

// Same file selection as projects/frontend/ui_map.py (_list_files, SKIP_DIRS, _SKIP_FILE).
const SKIP_DIRS = new Set(['.git', 'node_modules', 'vendor', 'dist', 'build', 'coverage', '.next', '.nuxt', '.output',
  '.angular', '.cache', 'tmp', 'temp', 'out', 'storybook-static', '__tests__', '__mocks__', 'e2e', 'cypress']);
const SKIP_FILE = /\.(spec|test|stories|d)\.[cm]?[jt]sx?$|\.config\.[cm]?[jt]s$/;
const SOURCE = ['.js', '.mjs', '.cjs', '.jsx', '.ts', '.mts', '.cts', '.tsx', '.vue'];
const HTTP_METHODS = new Set(['get', 'post', 'put', 'patch', 'delete', 'head', 'options']);
const ROUTE_KEYS = new Set(['component', 'Component', 'loadComponent', 'loadChildren', 'children', 'element', 'lazy',
  'redirectTo', 'redirect', 'action', 'loader', 'name']);
const VIEW_KEYS = ['component', 'Component', 'loadComponent', 'element', 'lazy', 'action', 'loader'];
// [package, imported name] pairs that create a store; the store name is the declared variable.
const STORE_CALLS = [['pinia', 'defineStore'], ['@reduxjs/toolkit', 'createSlice'], ['@reduxjs/toolkit', 'configureStore'],
  ['redux', 'createStore'], ['zustand', 'create'], ['vuex', 'createStore'], ['react', 'createContext'],
  ['react-router', 'createContext'], ['react-router-dom', 'createContext']];
const STORE_CLASSES = [['@tanstack/react-query', 'QueryClient']];

function listFiles(root) {
  const files = [];
  const visit = (dir) => {
    const entries = fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : 1));
    for (const e of entries) {
      if (e.isFile() && SOURCE.includes(path.extname(e.name).toLowerCase()) && !SKIP_FILE.test(e.name)) {
        files.push(path.relative(root, path.join(dir, e.name)).split(path.sep).join('/'));
      }
    }
    for (const e of entries) if (e.isDirectory() && !SKIP_DIRS.has(e.name.toLowerCase())) visit(path.join(dir, e.name));
  };
  visit(root);
  return files;
}

function lineStarts(text) {
  const starts = [0];
  for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) === 10) starts.push(i + 1);
  return starts;
}

function lineOf(starts, offset) {
  let lo = 0, hi = starts.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (starts[mid] <= offset) lo = mid; else hi = mid - 1; }
  return lo + 1;
}

// Script blocks of a file: [{code, filename, base}] where base is the block's offset in the file.
function scriptBlocks(rel, text) {
  if (!rel.endsWith('.vue')) return [{ code: text, filename: rel.replace(/\.(mts|cts)$/, '.ts'), base: 0 }];
  const blocks = [];
  const re = /<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi;
  for (let m; (m = re.exec(text));) {
    const lang = (/\blang\s*=\s*["']?([A-Za-z]+)/.exec(m[1]) || [])[1] || 'js';
    const base = m.index + m[0].indexOf('>') + 1;
    blocks.push({ code: m[2], filename: `block.${lang === 'tsx' ? 'tsx' : lang === 'ts' ? 'ts' : lang === 'jsx' ? 'jsx' : 'js'}`, base });
  }
  return blocks;
}

function* walk(node, ancestors = []) {
  if (!node || typeof node.type !== 'string') return;
  yield [node, ancestors];
  const keys = visitorKeys[node.type] || [];
  const next = [...ancestors, node];
  for (const key of keys) {
    const child = node[key];
    if (Array.isArray(child)) { for (const c of child) yield* walk(c, next); } else if (child) yield* walk(child, next);
  }
}

function unwrap(node) {
  while (node && ['TSAsExpression', 'TSSatisfiesExpression', 'TSNonNullExpression', 'ParenthesizedExpression',
    'TSTypeAssertion', 'ChainExpression'].includes(node.type)) node = node.expression;
  return node;
}

function propName(prop) {
  if (!prop || prop.type !== 'Property' || prop.computed) return null;
  if (prop.key.type === 'Identifier') return prop.key.name;
  if (prop.key.type === 'Literal') return String(prop.key.value);
  return null;
}

function props(obj) {
  const out = {};
  for (const p of obj.properties || []) { const name = propName(p); if (name) out[name] = p.value; }
  return out;
}

function pascal(stem) {
  return stem.includes('-') ? stem.split('-').map((s) => s.charAt(0).toUpperCase() + s.slice(1)).join('') : stem;
}

class Project {
  constructor(root) {
    this.root = path.resolve(root);
    const tsconfig = path.join(this.root, 'tsconfig.json');
    const base = {
      extensions: ['.ts', '.tsx', '.js', '.jsx', '.mjs', '.mts', '.vue', '.json'],
      conditionNames: ['import', 'module', 'browser', 'default'],
      mainFields: ['module', 'main'],
    };
    // One missing referenced tsconfig makes every lookup fail, so fall back step by step.
    this.resolvers = fs.existsSync(tsconfig)
      ? [new ResolverFactory({ ...base, tsconfig: { configFile: tsconfig, references: 'auto' } }),
        new ResolverFactory({ ...base, tsconfig: { configFile: tsconfig } }), new ResolverFactory(base)]
      : [new ResolverFactory(base)];
    this.resolverErrors = new Set();
    this.files = new Map();
  }

  load(rel) {
    if (this.files.has(rel)) return this.files.get(rel);
    let text;
    try { text = fs.readFileSync(path.join(this.root, rel), 'utf8'); } catch { return null; }
    const starts = lineStarts(text);
    const file = { rel, text, starts, blocks: [], errors: 0, imports: new Map(), consts: new Map(), exportsLocal: new Map(),
      classes: new Map(), specifiers: [] };
    for (const block of scriptBlocks(rel, text)) {
      const result = parseSync(block.filename, block.code, { sourceType: 'module' });
      file.errors += result.errors.length;
      file.blocks.push({ ...block, program: result.program, module: result.module });
      for (const imp of result.module.staticImports) {
        const source = imp.moduleRequest.value;
        file.specifiers.push(source);
        for (const entry of imp.entries) {
          if (entry.isType) continue;
          const kind = entry.importName.kind;
          file.imports.set(entry.localName.value, { source, name: kind === 'Default' ? 'default' : kind === 'Name' ? entry.importName.name : '*' });
        }
      }
      for (const exp of result.module.staticExports) {
        for (const entry of exp.entries) {
          if (entry.moduleRequest) { file.specifiers.push(entry.moduleRequest.value); continue; }
          if (entry.exportName.kind === 'Name' && entry.localName.name) file.exportsLocal.set(entry.exportName.name, entry.localName.name);
          if (entry.exportName.kind === 'Default' && entry.localName.name) file.exportsLocal.set('default', entry.localName.name);
        }
      }
      for (const dyn of result.module.dynamicImports) {
        const raw = block.code.slice(dyn.moduleRequest.start, dyn.moduleRequest.end);
        const m = /^(['"`])([^'"`$]*)\1$/.exec(raw.trim());
        if (m) file.specifiers.push(m[2]);
      }
      for (let stmt of result.program.body) {
        const exported = stmt.type === 'ExportNamedDeclaration' || stmt.type === 'ExportDefaultDeclaration';
        if (exported && stmt.declaration) stmt = stmt.declaration;
        if (stmt.type === 'VariableDeclaration') {
          for (const d of stmt.declarations) if (d.id.type === 'Identifier') file.consts.set(d.id.name, { init: d.init, stmt, block });
        } else if ((stmt.type === 'ClassDeclaration' || stmt.type === 'FunctionDeclaration') && stmt.id) {
          file.classes.set(stmt.id.name, { node: stmt, block });
        }
      }
    }
    this.files.set(rel, file);
    return file;
  }

  line(file, block, offset) { return lineOf(file.starts, block.base + offset); }

  resolve(specifier, fromRel) {
    if (typeof specifier !== 'string') return null;
    let found = null;
    for (const resolver of this.resolvers) {
      try { found = resolver.sync(path.dirname(path.join(this.root, fromRel)), specifier); } catch { found = null; }
      if (found && found.path) break;
      if (found && /tsconfig/i.test(found.error || '')) this.resolverErrors.add(found.error);
    }
    if (!found || !found.path) return null;
    const rel = path.relative(this.root, found.path).split(path.sep).join('/');
    return rel.startsWith('..') || rel.split('/').includes('node_modules') ? null : rel;
  }

  // Where a local name was imported from: {source, name} or null.
  importOf(file, local) { return file.imports.get(local) || null; }

  isImport(file, local, pkg, name) {
    const imp = this.importOf(file, local);
    return Boolean(imp && imp.source === pkg && imp.name === name);
  }

  // Follow an expression to the node it stands for: local consts, imported exports, object members.
  value(node, file, depth = 0) {
    node = unwrap(node);
    if (!node || depth > 6) return { node, file };
    if (node.type === 'Identifier') {
      const local = file.consts.get(node.name);
      if (local && local.init) return this.value(local.init, file, depth + 1);
      const imp = this.importOf(file, node.name);
      if (imp && imp.name !== '*') {
        const target = this.load(this.resolve(imp.source, file.rel) || '');
        if (target) {
          const localName = target.exportsLocal.get(imp.name) || imp.name;
          const def = target.consts.get(localName);
          if (def && def.init) return this.value(def.init, target, depth + 1);
        }
      }
      return { node, file };
    }
    if (node.type === 'MemberExpression' && !node.computed && node.property.type === 'Identifier') {
      const object = this.value(node.object, file, depth + 1);
      if (object.node && object.node.type === 'ObjectExpression') {
        const member = props(object.node)[node.property.name];
        if (member) return this.value(member, object.file, depth + 1);
      }
    }
    return { node, file };
  }

  // A string or template with every unknown part as {}; null when nothing is known.
  str(node, file, depth = 0) {
    const { node: n, file: f } = this.value(node, file, depth);
    if (!n) return null;
    if (n.type === 'Literal' && typeof n.value === 'string') return n.value;
    if (n.type === 'TemplateLiteral') {
      let out = '';
      n.quasis.forEach((q, i) => {
        out += q.value.cooked ?? q.value.raw;
        if (i < n.expressions.length) { const part = this.str(n.expressions[i], f, depth + 1); out += part ?? '{}'; }
      });
      return out;
    }
    if (n.type === 'ConditionalExpression') {
      // `'/articles' + (feed ? '/feed' : '')`: a branch that adds nothing makes the other one an optional suffix.
      const yes = this.str(n.consequent, f, depth + 1), no = this.str(n.alternate, f, depth + 1);
      return yes === '' || no === '' ? '' : null;
    }
    if (n.type === 'BinaryExpression' && n.operator === '+') {
      const left = this.str(n.left, f, depth + 1), right = this.str(n.right, f, depth + 1);
      if (left === null && right === null) return null;
      return (left ?? '{}') + (right ?? '{}');
    }
    return null;
  }

  firstDynamicImport(node, file) {
    for (const [n] of walk(node)) {
      if (n.type === 'ImportExpression') { const s = this.str(n.source, file); if (s) return this.resolve(s, file.rel); }
    }
    return null;
  }

  bindingFile(name, file) {
    if (file.classes.has(name) || file.consts.has(name)) return file.rel;
    const imp = this.importOf(file, name);
    return imp ? this.resolve(imp.source, file.rel) : null;
  }
}

// ── recognizers ───────────────────────────────────────────────────────────────

function httpClientsOf(project, file, block) {
  // Names whose value is an HTTP client: `this.<field>` for Angular HttpClient fields, plus axios/ky/ofetch bindings.
  const fields = new Set();
  const locals = new Set();
  for (const [local, imp] of file.imports) {
    if ((imp.source === 'axios' && imp.name === 'default') || (imp.source === 'ky' && imp.name === 'default')
      || (imp.source === 'ofetch' && imp.name === 'ofetch')) locals.add(local);
  }
  for (const [name, def] of file.consts) {
    const init = unwrap(def.init);
    if (init && init.type === 'CallExpression') {
      const callee = unwrap(init.callee);
      if (callee.type === 'MemberExpression' && callee.object.type === 'Identifier' && locals.has(callee.object.name)
        && callee.property.name === 'create') locals.add(name);
    }
  }
  for (const [n] of walk(block.program)) {
    if (n.type === 'PropertyDefinition' && n.key.type === 'Identifier' && n.value) {
      const v = unwrap(n.value);
      if (v.type === 'CallExpression' && v.callee.type === 'Identifier' && project.isImport(file, v.callee.name, '@angular/core', 'inject')
        && v.arguments[0] && v.arguments[0].type === 'Identifier'
        && project.isImport(file, v.arguments[0].name, '@angular/common/http', 'HttpClient')) fields.add(n.key.name);
    }
    if (n.type === 'TSParameterProperty' && n.parameter.type === 'Identifier') {
      const t = n.parameter.typeAnnotation?.typeAnnotation;
      if (t && t.type === 'TSTypeReference' && t.typeName.type === 'Identifier'
        && project.isImport(file, t.typeName.name, '@angular/common/http', 'HttpClient')) fields.add(n.parameter.name);
    }
  }
  return { fields, locals };
}

function isClient(callee, clients) {
  const object = unwrap(callee.object);
  if (object.type === 'Identifier') return clients.locals.has(object.name);
  return object.type === 'MemberExpression' && object.object.type === 'ThisExpression' && !object.computed
    && clients.fields.has(object.property.name);
}

function visibleEndpoint(url) {
  return url !== null && url.replace(/\{\}/g, '').replace(/^[a-z]+:\/\/[^/]+/i, '').replace(/\//g, '').length > 0;
}

function httpCalls(project, file, block, out) {
  const clients = httpClientsOf(project, file, block);
  for (const [n] of walk(block.program)) {
    if (n.type !== 'CallExpression') continue;
    const callee = unwrap(n.callee);
    const args = n.arguments;
    let method = null, url = null, at = callee.start;
    if (callee.type === 'Identifier' && callee.name === 'fetch' && !file.imports.has('fetch') && !file.consts.has('fetch') && args[0]) {
      url = project.str(args[0], file);
      const options = args[1] && unwrap(args[1]).type === 'ObjectExpression' ? props(unwrap(args[1])) : {};
      method = options.method ? project.str(options.method, file) : 'GET';
    } else if (callee.type === 'MemberExpression' && !callee.computed && callee.property.type === 'Identifier') {
      const name = callee.property.name;
      at = callee.property.start;
      const config = args[0] && unwrap(args[0]).type === 'ObjectExpression' ? props(unwrap(args[0])) : null;
      if (HTTP_METHODS.has(name.toLowerCase()) && isClient(callee, clients) && args[0]) {
        method = name; url = project.str(args[0], file);
      } else if (name === 'request' && config && (config.path || config.url) && config.method) {
        // An object-configured request: axios.request({url, method}) or a generated client's this.request({path, method}).
        method = project.str(config.method, file); url = project.str(config.path || config.url, file);
      }
    }
    if (method && visibleEndpoint(url)) {
      out.push({ method: method.toUpperCase(), url, file: file.rel, line: project.line(file, block, at) });
    }
  }
}

function decoratorNames(node) {
  return (node.decorators || []).map((d) => unwrap(d.expression))
    .map((e) => (e.type === 'CallExpression' && e.callee.type === 'Identifier' ? e.callee.name : null)).filter(Boolean);
}

function hasJsx(node) {
  for (const [n] of walk(node)) if (n.type === 'JSXElement' || n.type === 'JSXFragment') return true;
  return false;
}

function componentsAndStores(project, file, block, components, stores) {
  for (let stmt of block.program.body) {
    const declStart = stmt.start;
    if ((stmt.type === 'ExportNamedDeclaration' || stmt.type === 'ExportDefaultDeclaration') && stmt.declaration) stmt = stmt.declaration;
    if (stmt.type === 'ClassDeclaration' && stmt.id) {
      const names = decoratorNames(stmt);
      const line = project.line(file, block, stmt.id.start);
      if (names.some((d) => project.isImport(file, d, '@angular/core', 'Component'))) components.push({ name: stmt.id.name, file: file.rel, line });
      else if (names.some((d) => project.isImport(file, d, '@angular/core', 'Injectable'))) stores.push({ name: stmt.id.name, file: file.rel, line });
      else if (/^[A-Z]/.test(stmt.id.name) && hasJsx(stmt)) components.push({ name: stmt.id.name, file: file.rel, line });
    } else if (stmt.type === 'FunctionDeclaration' && stmt.id && /^[A-Z]/.test(stmt.id.name) && hasJsx(stmt.body)) {
      components.push({ name: stmt.id.name, file: file.rel, line: project.line(file, block, declStart) });
    } else if (stmt.type === 'VariableDeclaration') {
      for (const d of stmt.declarations) {
        if (d.id.type !== 'Identifier' || !d.init) continue;
        const init = unwrap(d.init);
        const line = project.line(file, block, declStart);
        if (init.type === 'CallExpression' && init.callee.type === 'Identifier') {
          const callee = init.callee.name;
          if (STORE_CALLS.some(([pkg, name]) => project.isImport(file, callee, pkg, name))) { stores.push({ name: d.id.name, file: file.rel, line }); continue; }
          if (project.isImport(file, callee, 'vue', 'defineComponent')) { components.push({ name: d.id.name, file: file.rel, line }); continue; }
        }
        if (init.type === 'NewExpression' && init.callee.type === 'Identifier'
          && STORE_CLASSES.some(([pkg, name]) => project.isImport(file, init.callee.name, pkg, name))) { stores.push({ name: d.id.name, file: file.rel, line }); continue; }
        if (/^[A-Z]/.test(d.id.name) && ['ArrowFunctionExpression', 'FunctionExpression', 'CallExpression'].includes(init.type) && hasJsx(init)) {
          components.push({ name: d.id.name, file: file.rel, line });
        }
      }
    }
  }
}

// ── routes ────────────────────────────────────────────────────────────────────

function isRouteObject(obj) {
  if (!obj || obj.type !== 'ObjectExpression') return false;
  const keys = Object.keys(props(obj));
  return (keys.includes('path') || keys.includes('index')) && keys.some((k) => ROUTE_KEYS.has(k) || k === 'index');
}

function isRouteArray(project, array, file) {
  return array.type === 'ArrayExpression' && array.elements.some((e) => e && isRouteObject(project.value(e, file).node));
}

function joinPath(prefix, segment) {
  if (segment.startsWith('/')) return segment;
  const base = prefix.replace(/\/$/, '');
  return segment ? `${base}/${segment}` : (base || '/');
}

function routeFile(project, p, file) {
  for (const key of ['component', 'Component']) {
    if (!p[key]) continue;
    const v = unwrap(p[key]);
    if (v.type === 'Identifier') return project.bindingFile(v.name, file);
    const dyn = project.firstDynamicImport(v, file);
    if (dyn) return dyn;
  }
  for (const key of ['loadComponent', 'lazy']) if (p[key]) { const dyn = project.firstDynamicImport(p[key], file); if (dyn) return dyn; }
  if (p.element) {
    const el = unwrap(p.element);
    if (el.type === 'JSXElement' && el.openingElement.name.type === 'JSXIdentifier') return project.bindingFile(el.openingElement.name.name, file);
  }
  return null;
}

function routeArraysIn(project, file) {
  // Route arrays of a file that are not the `children` of another route object.
  const arrays = [];
  for (const block of file.blocks) {
    for (const [n, ancestors] of walk(block.program)) {
      if (n.type !== 'ArrayExpression' || !isRouteArray(project, n, file)) continue;
      const parent = ancestors[ancestors.length - 1];
      const owner = ancestors[ancestors.length - 2];
      // The children of any route-like object (including a path-less layout root) belong to that object.
      if (parent && parent.type === 'Property' && propName(parent) === 'children' && owner && owner.type === 'ObjectExpression'
        && Object.keys(props(owner)).some((k) => ROUTE_KEYS.has(k))) continue;
      arrays.push(n);
    }
  }
  return arrays;
}

function emitRoutes(project, array, file, prefix, out, mounted, depth = 0, parentEmitted = false) {
  if (depth > 8) return;
  for (const element of array.elements) {
    if (!element) continue;
    const { node: obj, file: objFile } = project.value(element, file);
    if (!isRouteObject(obj) && !(obj && obj.type === 'ObjectExpression' && props(obj).children)) continue;
    const p = props(obj);
    let segment = p.path ? project.str(p.path, objFile) : (p.index ? '' : null);
    if (segment !== null && /^\*\*?$|^\/?:pathMatch/.test(segment)) continue;
    if ((p.redirectTo || p.redirect) && !VIEW_KEYS.some((k) => p[k])) continue;
    const full = segment === null ? prefix : joinPath(prefix, segment);
    const children = p.children ? project.value(p.children, objFile) : null;
    const hasView = VIEW_KEYS.some((k) => p[k]);
    // A default child at its parent's path (`path: ''`, `index`) renders inside an emitted parent: list the path once.
    const samePath = parentEmitted && full === prefix;
    const emitted = segment !== null && !samePath && (hasView || (!children && !p.loadChildren));
    if (emitted) out.push({ path: full, file: routeFile(project, p, objFile) });
    if (children && children.node && children.node.type === 'ArrayExpression') {
      emitRoutes(project, children.node, children.file, full, out, mounted, depth + 1, emitted || (samePath && parentEmitted));
    }
    if (p.loadChildren) {
      const target = project.load(project.firstDynamicImport(p.loadChildren, objFile) || '');
      if (target) { mounted.add(target.rel); for (const a of routeArraysIn(project, target)) emitRoutes(project, a, target, full, out, mounted, depth + 1); }
    }
  }
}

// ── main ──────────────────────────────────────────────────────────────────────

function facts(root, sample) {
  const started = process.hrtime.bigint();
  const project = new Project(root);
  const rels = listFiles(project.root);
  const out = { producer: 'oxc', sample, http_calls: [], components: [], routes: [], stores: [], imports: [], parse_errors: [] };
  for (const rel of rels) {
    const file = project.load(rel);
    if (!file) continue;
    if (file.errors) out.parse_errors.push({ file: rel, count: file.errors });
    if (rel.endsWith('.vue')) out.components.push({ name: pascal(path.basename(rel, '.vue')), file: rel, line: 1 });
    for (const block of file.blocks) {
      httpCalls(project, file, block, out.http_calls);
      componentsAndStores(project, file, block, out.components, out.stores);
    }
    for (const specifier of file.specifiers) out.imports.push({ file: rel, specifier, resolved: project.resolve(specifier, rel) });
  }
  const mounted = new Set();
  const roots = [];
  for (const rel of rels) for (const array of routeArraysIn(project, project.files.get(rel))) roots.push([array, project.files.get(rel)]);
  const pending = [];
  for (const [array, file] of roots) { const routes = []; emitRoutes(project, array, file, '/', routes, mounted); pending.push([file.rel, routes]); }
  for (const [rel, routes] of pending) if (!mounted.has(rel)) out.routes.push(...routes);
  out.resolver_errors = [...project.resolverErrors].map((e) => e.replace(project.root + path.sep, ''));
  out.seconds = Number(process.hrtime.bigint() - started) / 1e9;
  return out;
}

const args = process.argv.slice(2);
if (args[0] === '--version') {
  const version = (name) => JSON.parse(fs.readFileSync(require.resolve(`${name}/package.json`), 'utf8')).version;
  process.stdout.write(JSON.stringify({ 'oxc-parser': version('oxc-parser'), 'oxc-resolver': version('oxc-resolver'), node: process.version }) + '\n');
} else if (args[0]) {
  const option = (name, fallback) => { const i = args.indexOf(name); return i > 0 ? args[i + 1] : fallback; };
  const sample = option('--sample', path.basename(path.resolve(args[0])));
  const runs = Math.max(1, Number(option('--runs', '1')));
  // Each run starts from an empty file cache; the result is the last run with the median time of all runs.
  const results = Array.from({ length: runs }, () => facts(args[0], sample));
  const times = results.map((r) => r.seconds).sort((a, b) => a - b);
  const result = { ...results[results.length - 1], seconds: times[Math.floor(times.length / 2)], runs: times };
  process.stdout.write(JSON.stringify(result, null, 1) + '\n');
} else {
  process.stderr.write('usage: facts.mjs <app root> [--sample <name>] | --version\n');
  process.exit(2);
}
