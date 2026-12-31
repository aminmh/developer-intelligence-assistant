// Source inventory and compiler options for one revision root.
// Spec: .archcore/code-quality/language-fact-producers.spec.md, rules 11, 12 and 22.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

export const SOURCE_SUFFIXES = [".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue"];
export const SKIP_DIRS = new Set([".git", "node_modules", "vendor", "dist", "build", "coverage", ".next", ".nuxt",
  ".cache", "tmp", "temp", "out"]);
export const MAX_FILES = 4000;
export const MAX_FILE_BYTES = 1_000_000;

// Data-only compiler options a project file may set (rule 12). Everything else is application-owned.
export const ALLOWED_OPTIONS = new Set(["baseUrl", "paths", "rootDirs", "jsx", "jsxImportSource", "target", "module",
  "moduleResolution", "allowJs", "checkJs", "experimentalDecorators", "emitDecoratorMetadata",
  "useDefineForClassFields", "strict", "noImplicitAny", "strictNullChecks", "strictFunctionTypes",
  "strictBindCallApply", "strictPropertyInitialization", "noImplicitThis", "useUnknownInCatchVariables",
  "alwaysStrict", "exactOptionalPropertyTypes"]);

const toPosix = (value) => value.split(path.sep).join("/");

/** Inventoried source files under root, sorted, with the files skipped for size or count. */
export function inventory(root) {
  const files = [];
  const skipped = [];
  const walk = (directory) => {
    let entries;
    try {
      entries = fs.readdirSync(directory, { withFileTypes: true });
    } catch {
      return;
    }
    entries.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    for (const entry of entries) {
      const full = path.join(directory, entry.name);
      if (entry.isSymbolicLink()) continue;
      if (entry.isDirectory()) {
        if (!SKIP_DIRS.has(entry.name.toLowerCase())) walk(full);
        continue;
      }
      if (!entry.isFile() || !SOURCE_SUFFIXES.includes(path.extname(entry.name).toLowerCase())) continue;
      if (entry.name.endsWith(".d.ts")) continue;
      const relative = toPosix(path.relative(root, full));
      if (files.length >= MAX_FILES) {
        skipped.push({ file: relative, reason: "file_count_limit" });
        continue;
      }
      if (fs.statSync(full).size > MAX_FILE_BYTES) {
        skipped.push({ file: relative, reason: "file_size_limit" });
        continue;
      }
      files.push(relative);
    }
  };
  walk(root);
  return { files, skipped };
}

function inside(root, candidate) {
  const relative = path.relative(root, candidate);
  return relative !== "" && !relative.startsWith("..") && !path.isAbsolute(relative)
    && !relative.split(path.sep).includes("node_modules");
}

function readConfig(file) {
  const parsed = ts.parseConfigFileTextToJson(file, fs.readFileSync(file, "utf8"));
  return parsed.error ? null : parsed.config;
}

/** The tsconfig.json or jsconfig.json of `folder`, else of the nearest folder above it inside `root`. One that cannot
 * be read is noted and passed over. */
function nearestConfig(root, folder, notes) {
  for (let current = folder; ; current = path.dirname(current)) {
    for (const file of ["tsconfig.json", "jsconfig.json"].map((name) => path.join(current, name))) {
      if (!fs.existsSync(file)) continue;
      if (readConfig(file)) return file;
      notes.push({ file: toPosix(path.relative(root, file)), reason: "unreadable_config" });
    }
    if (current === root || !inside(root, current)) return null;
  }
}

/** Compiler options of the config nearest to `folder`. A config without aliases that only lists others in `references`
 * (the usual layout of Vite and Angular) gives way to the first of those that has aliases. */
export function projectOptions(root, folder = root) {
  const notes = [];
  const start = nearestConfig(root, folder, notes);
  if (!start) return { options: {}, notes, configFile: null };
  const own = configOptions(root, start, notes);
  if (own.options.paths || own.options.baseUrl) return own;
  for (const reference of [].concat(readConfig(start).references || []).slice(0, 32)) {
    if (typeof reference?.path !== "string") continue;
    let target = path.resolve(path.dirname(start), reference.path);
    if (!target.endsWith(".json")) target = path.join(target, "tsconfig.json");
    if (!inside(root, target) || !fs.existsSync(target) || !readConfig(target)) continue;
    const other = configOptions(root, target, notes);
    if (other.options.paths || other.options.baseUrl) return other;
  }
  return own;
}

/** Allowlisted compilerOptions of one config, following `extends` inside root only. */
function configOptions(root, start, notes) {
  const chain = [];
  const seen = new Set();
  let current = start;
  while (current && !seen.has(current) && chain.length < 8) {
    seen.add(current);
    const config = readConfig(current);
    if (!config) {
      notes.push({ file: toPosix(path.relative(root, current)), reason: "unreadable_config" });
      break;
    }
    chain.unshift({ file: current, options: config.compilerOptions || {} });
    const parents = [].concat(config.extends || []);
    current = null;
    for (const parent of parents) {
      if (typeof parent !== "string" || !parent.startsWith(".")) {
        notes.push({ file: toPosix(path.relative(root, chain[0].file)), reason: "extends_outside_revision",
          target: String(parent).slice(0, 160) });
        continue;
      }
      let target = path.resolve(path.dirname(chain[0].file), parent);
      if (!target.endsWith(".json")) target += ".json";
      if (!inside(root, target) || !fs.existsSync(target)) {
        notes.push({ file: toPosix(path.relative(root, chain[0].file)), reason: "extends_outside_revision",
          target: parent.slice(0, 160) });
        continue;
      }
      current = target;
      break;
    }
  }
  const merged = {};
  for (const { file, options } of chain) {
    for (const [key, value] of Object.entries(options)) {
      if (!ALLOWED_OPTIONS.has(key)) continue;
      // baseUrl and paths are relative to the file that declares them.
      if (key === "baseUrl" && typeof value === "string") merged.baseUrl = path.resolve(path.dirname(file), value);
      else if (key === "paths" && !("baseUrl" in options) && !merged.baseUrl) {
        merged.paths = value;
        merged.pathsBasePath = path.dirname(file);
      } else merged[key] = value;
    }
  }
  const { pathsBasePath, ...json } = merged;
  const converted = ts.convertCompilerOptionsFromJson(json, root);
  const options = converted.options;
  if (pathsBasePath) options.pathsBasePath = pathsBasePath;
  return { options, notes, configFile: toPosix(path.relative(root, start)) };
}

/** The options for the imports of each file: those of the config nearest to it (rule 12). */
export class NearestOptions {
  constructor(root) {
    this.root = root;
    this.byFolder = new Map();   // folder -> { options, notes, configFile }
    this.byConfig = new Map();   // config file -> compiler options, shared by the folders it covers
  }

  settings(folder) {
    if (!this.byFolder.has(folder)) this.byFolder.set(folder, projectOptions(this.root, folder));
    return this.byFolder.get(folder);
  }

  /** The compiler options for the imports of one file. */
  for(fileName) {
    const { options, configFile } = this.settings(path.dirname(fileName));
    if (!this.byConfig.has(configFile)) this.byConfig.set(configFile, compilerOptions(options));
    return this.byConfig.get(configFile);
  }

  configFiles() {
    return [...new Set([...this.byFolder.values()].map((item) => item.configFile).filter(Boolean))].sort();
  }

  notes() {
    const found = new Map();
    for (const { notes } of this.byFolder.values())
      for (const note of notes) found.set(JSON.stringify(note), note);
    return [...found.keys()].sort().map((key) => found.get(key));
  }
}

const ASSET = /\.(css|pcss|scss|sass|less|styl|svg|png|jpe?g|gif|webp|avif|ico|json5?|html?|md|ya?ml|txt|wasm|woff2?|ttf|mp[34]|webm|glsl)$/i;

/** True for an import that names a source file of the project: a relative path, or an alias of its config. */
export function namesProjectFile(module, options) {
  const name = module.split("?", 1)[0];
  if (ASSET.test(name)) return false;
  if (/^(\.|\/|@\/|~\/)/.test(name)) return true;      // "@/" and "~/" are no package names
  return Object.entries(options.paths || {}).some(([pattern, targets]) => {
    if (pattern === "*" || [].concat(targets).every((target) => String(target).includes("node_modules"))) return false;
    const [start, end] = pattern.split("*");
    return end === undefined ? name === pattern : name.length >= start.length + end.length && name.startsWith(start) && name.endsWith(end);
  });
}

/** Application-owned options over the allowlisted project options (rule 22). */
export function compilerOptions(projectSettings) {
  return {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    jsx: ts.JsxEmit.Preserve,
    experimentalDecorators: true,
    ...projectSettings,
    allowJs: true,
    checkJs: false,
    noEmit: true,
    skipLibCheck: true,
    types: [],
    typeRoots: [],
    allowArbitraryExtensions: false,
    noResolve: false,
    plugins: [],
    maxNodeModuleJsDepth: 0,
  };
}
