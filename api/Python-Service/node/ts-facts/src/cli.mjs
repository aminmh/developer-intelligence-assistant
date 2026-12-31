#!/usr/bin/env node
// ts-facts: one TypeScript program over a revision's JS/TS files and Vue script blocks.
// Usage: node [--permission --allow-fs-read=<root> --allow-fs-read=<package>] src/cli.mjs --root <dir> [--eslint]
// Writes one JSON document (schema ts-facts-1) to stdout. It reads only files under --root and its
// own installation, never resolves node_modules, loads no project plugins and runs nothing.
// Spec: .archcore/code-quality/language-fact-producers.spec.md, rules 9-13 and 22-24.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import { compilerOptions, inventory, NearestOptions } from "./inventory.mjs";
import { Extractor } from "./extract.mjs";
import { vueScript } from "./vue.mjs";

export const PRODUCER = "ts-facts";
export const VERSION = "ts-facts-2";
export const SCHEMA = "ts-facts-1";
export const FACTS_SCHEMA = "ts-facts-facts-1";
export const METRIC_PROFILE = "typescript-1";

const libDirectory = path.dirname(fileURLToPath(import.meta.resolve("typescript")));

export function produce(rootArgument) {
  const root = fs.realpathSync(path.resolve(rootArgument));
  const { files: relatives, skipped } = inventory(root);
  const nearest = new NearestOptions(root);
  const config = nearest.settings(root);
  const options = compilerOptions(config.options);

  const virtual = new Map();   // file name the compiler sees -> text (Vue script blocks)
  const realPath = new Map();  // file name the compiler sees -> relative path of the real file
  const files = [];
  const malformed = new Set();
  for (const relative of relatives) {
    const absolute = path.join(root, relative);
    if (relative.toLowerCase().endsWith(".vue")) {
      const { text, extension, malformed: broken } = vueScript(fs.readFileSync(absolute, "utf8"));
      if (broken) malformed.add(relative);
      // "./App.vue" imports resolve to "App.vue.ts": the compiler tries the name plus an extension.
      const fileName = absolute + extension;
      if (!text.trim()) {       // a template alone has nothing to read, but importing it is no gap
        virtual.set(fileName, "export {};\n");
        realPath.set(fileName, relative);
        continue;
      }
      virtual.set(fileName, text);
      realPath.set(fileName, relative);
      files.push({ relative, fileName });
    } else {
      realPath.set(absolute, relative);
      files.push({ relative, fileName: absolute });
    }
  }

  const allowed = (fileName) => {
    const resolved = path.resolve(fileName);
    if (resolved.split(path.sep).includes("node_modules") && !resolved.startsWith(libDirectory)) return false;
    return resolved.startsWith(root + path.sep) || resolved.startsWith(libDirectory + path.sep);
  };
  const host = ts.createCompilerHost(options, true);
  const readFile = host.readFile.bind(host);
  const fileExists = host.fileExists.bind(host);
  const directoryExists = host.directoryExists?.bind(host);
  const getSourceFile = host.getSourceFile.bind(host);
  host.fileExists = (fileName) => virtual.has(fileName) || (allowed(fileName) && fileExists(fileName));
  host.readFile = (fileName) => virtual.get(fileName) ?? (allowed(fileName) ? readFile(fileName) : undefined);
  host.directoryExists = (name) => {
    const resolved = path.resolve(name);
    if (resolved.split(path.sep).includes("node_modules") && !resolved.startsWith(libDirectory)) return false;
    return directoryExists ? directoryExists(name) : true;
  };
  host.getDirectories = () => [];  // no @types discovery
  host.realpath = (name) => name;
  host.getSourceFile = (fileName, languageVersion, onError, shouldCreate) => {
    if (virtual.has(fileName)) return ts.createSourceFile(fileName, virtual.get(fileName), languageVersion, true);
    if (!allowed(fileName)) return undefined;
    return getSourceFile(fileName, languageVersion, onError, shouldCreate);
  };

  // One program, but each import is resolved with the config nearest to its file (rule 12).
  const resolutions = new Map();   // file name the compiler sees -> module -> resolved file name or null
  host.resolveModuleNameLiterals = (literals, containing, redirected, _options, sourceFile) => {
    const own = nearest.for(containing);
    if (!resolutions.has(containing)) resolutions.set(containing, new Map());
    return literals.map((literal) => {
      const found = ts.resolveModuleName(literal.text, containing, own, host, undefined, redirected,
        ts.getModeForUsageLocation(sourceFile, literal, own));
      resolutions.get(containing).set(literal.text, found.resolvedModule?.resolvedFileName ?? null);
      return found;
    });
  };

  const program = ts.createProgram({ rootNames: files.map((file) => file.fileName), options, host });
  for (const { relative, fileName } of files) {
    const sourceFile = program.getSourceFile(fileName);
    if (!sourceFile || program.getSyntacticDiagnostics(sourceFile).length) malformed.add(relative);
  }
  const extractor = new Extractor(program, files, realPath, { resolutions, optionsFor: (fileName) => nearest.for(fileName) });
  const { chunks, facts } = extractor.run();
  const unsupported = [...skipped.map((item) => ({ file: item.file, construct: item.reason })), ...extractor.unsupported];
  const complete = !malformed.size && !unsupported.length && !extractor.unsupportedCount;
  return {
    schema: SCHEMA,
    producer: PRODUCER,
    version: VERSION,
    metric_profile: METRIC_PROFILE,
    typescript: ts.version,
    files: files.length,
    chunks,
    facts: { schema: FACTS_SCHEMA, language: "typescript", files: facts },
    coverage: complete ? "complete" : "partial",
    malformed_files: [...malformed].sort(),
    unsupported_constructs: unsupported.slice(0, 100),
    unsupported_count: skipped.length + extractor.unsupportedCount,
    unresolved_imports: { count: extractor.unresolvedImportCount, examples: extractor.unresolvedImports },
    // Relative and alias imports: they name a file of the project, so one that found none is a gap in the graph.
    local_imports: { total: extractor.localImportCount, unresolved: extractor.unresolvedLocalImportCount,
      languages: extractor.localImportsByLanguage, examples: extractor.unresolvedLocalImports },
    config: { file: config.configFile, files: nearest.configFiles(), notes: nearest.notes().slice(0, 100) },
    error: null,
  };
}

async function main(argv) {
  const index = argv.indexOf("--root");
  if (index < 0 || !argv[index + 1]) {
    process.stderr.write("usage: ts-facts --root <dir> [--eslint]\n");
    return 64;
  }
  const root = fs.realpathSync(path.resolve(argv[index + 1]));
  // --eslint: the frontend rules (spec rule 35) instead of chunks and facts.
  const output = argv.includes("--eslint") ? await (await import("./eslint/run.mjs")).lint(root) : produce(root);
  process.stdout.write(JSON.stringify(output));
  return 0;
}

if (process.argv[1] && fs.realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = await main(process.argv.slice(2));
}
