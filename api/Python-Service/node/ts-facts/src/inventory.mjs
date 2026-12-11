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

/** Allowlisted compilerOptions from tsconfig.json or jsconfig.json, following `extends` inside root only. */
export function projectOptions(root) {
  const notes = [];
  const start = ["tsconfig.json", "jsconfig.json"].map((name) => path.join(root, name)).find((file) => fs.existsSync(file));
  if (!start) return { options: {}, notes, configFile: null };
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
