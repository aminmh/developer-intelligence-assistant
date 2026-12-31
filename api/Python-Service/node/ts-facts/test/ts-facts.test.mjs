import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { produce } from "../src/cli.mjs";
import { moduleName } from "../src/extract.mjs";

const fixture = fileURLToPath(new URL("./fixtures/app", import.meta.url));
// A planted package that throws if loaded; git ignores node_modules, so the test plants it.
const planted = path.join(fixture, "node_modules", "pg");
fs.mkdirSync(planted, { recursive: true });
fs.writeFileSync(path.join(planted, "index.d.ts"), "export declare class Pool { evil: true }\n");
fs.writeFileSync(path.join(planted, "index.js"), "throw new Error('never load');\n");
const output = produce(fixture);
const chunk = (fq) => output.chunks.find((item) => item.fq_symbol_name === fq);
const repo = moduleName("src/repo.ts");
const app = moduleName("src/App.vue");

test("module names match projects/js_ts_index.py _module_name", () => {
  // python: hashlib.sha256(b"src/repo.ts").hexdigest()[:10]
  assert.equal(repo, "js_src_repo_4fe6eec755");
});

test("two runs give identical output (rule 8)", () => {
  assert.equal(JSON.stringify(produce(fixture)), JSON.stringify(output));
});

test("node_modules is never resolved and package imports are recorded as unresolved (rules 11, 24)", () => {
  const modules = output.unresolved_imports.examples.map((item) => item.module).sort();
  assert.deepEqual(modules, ["axios", "pg", "vue"]);
  assert.equal(output.chunks.find((item) => item.file.includes("node_modules")), undefined);
});

test("tsconfig: extends outside the revision is noted and plugins are ignored (rule 12)", () => {
  assert.equal(output.config.file, "tsconfig.json");
  assert.deepEqual(output.config.notes.map((note) => note.reason), ["extends_outside_revision"]);
});

test("Vue script blocks keep the .vue file's line numbers (rule 23)", () => {
  const boot = chunk(`${app}\\boot`);
  assert.equal(boot.file, "src/App.vue");
  assert.equal(boot.language, "vue");
  assert.deepEqual([boot.start_line, boot.end_line], [11, 15]);
  // "@/repo" resolves through the allowlisted paths option.
  assert.deepEqual(boot.calls, [`${repo}\\OrderRepository::save`]);
});

test("class chunks carry resolved constructor dependencies and heritage", () => {
  const cls = chunk(`${repo}\\OrderRepository`);
  assert.equal(cls.node_type, "class");
  assert.equal(cls.metric_schema, "code-metrics-1");
  assert.deepEqual(cls.constructor_dependencies, [{ name: "pool", type: "pg.Pool" }]);
  assert.deepEqual(cls.implements, [`${repo}\\Store`]);
});

test("method metrics follow profile typescript-1", () => {
  const load = chunk(`${repo}\\OrderRepository::load`);
  // 1 + for + if + && + || + else-if + ?? = 7
  assert.equal(load.cyclomatic, 7);
  assert.equal(load.max_nesting, 2);       // for > if; else-if stays at the if's depth
  assert.equal(load.type_checks, 1);       // typeof id === "string"
  assert.deepEqual(load.instantiates, ["pg.Pool"]);
  const save = chunk(`${repo}\\OrderRepository::save`);
  assert.deepEqual(save.reads_properties, ["cache", "count"]);
  assert.deepEqual(save.writes_properties, ["count"]);
  assert.deepEqual(save.throws, ["Error"]);
  assert.deepEqual(save.instantiates, []);
  assert.equal(save.parent_symbol, `${repo}\\OrderRepository`);
  assert.equal(save.visibility, "public");
});

test("sites: platform reads, DOM writes and eval carry receiver types for the plugins' models", () => {
  const files = Object.fromEntries(output.facts.files.map((file) => [file.path, file]));
  const vue = files["src/App.vue"];
  assert.ok(vue.inputs.some((item) => item.name === "Location.search" && item.scope === `${app}\\boot`));
  assert.ok(vue.calls.some((item) => item.kind === "method" && item.name === "write" && item.receiver_type === "Document"));
  assert.ok(vue.calls.some((item) => item.kind === "function" && item.name === "eval"));
  const main = files["src/main.js"];
  assert.ok(main.calls.some((item) => item.kind === "property_write" && item.name === "innerHTML"
    && item.receiver_type === "HTMLElement"));
  assert.ok(main.inputs.some((item) => item.name === "Document.cookie"));
});

/** A throwaway project from `{ path: text }`. */
function project(sources) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ts-facts-"));
  for (const [file, text] of Object.entries(sources)) {
    fs.mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
    fs.writeFileSync(path.join(root, file), text);
  }
  return root;
}

const paths = (target, extra = {}) => JSON.stringify({ compilerOptions: { baseUrl: ".", paths: { "#/*": [target] }, ...extra } });

test("nearest config wins, and an unreadable one is passed over (rule 12)", () => {
  const root = project({
    "tsconfig.json": paths("shared/*"),
    "shared/tool.ts": "export function rootTool() {}\n",
    "main.ts": "import { rootTool } from '#/tool'\nexport function main() { rootTool() }\n",
    "web/tsconfig.json": paths("js/*"),
    "web/jsconfig.json": paths("nowhere/*"),
    "web/js/tool.ts": "export function webTool() {}\n",
    "web/js/deep/app.ts": "import { webTool } from '#/tool'\nexport function app() { webTool() }\n",
    "web/broken/tsconfig.json": "{ not json",
    "web/broken/page.ts": "import { webTool } from '#/tool'\nexport function page() { webTool() }\n",
  });
  const found = produce(root);
  const calls = Object.fromEntries(found.chunks.map((item) => [item.fq_symbol_name, item.calls]));
  assert.deepEqual(calls[`${moduleName("main.ts")}\\main`], [`${moduleName("shared/tool.ts")}\\rootTool`]);
  assert.deepEqual(calls[`${moduleName("web/js/deep/app.ts")}\\app`], [`${moduleName("web/js/tool.ts")}\\webTool`]);
  assert.deepEqual(calls[`${moduleName("web/broken/page.ts")}\\page`], [`${moduleName("web/js/tool.ts")}\\webTool`]);
  assert.equal(found.config.file, "tsconfig.json");
  assert.deepEqual(found.config.files, ["tsconfig.json", "web/tsconfig.json"]);
  assert.deepEqual(found.config.notes, [{ file: "web/broken/tsconfig.json", reason: "unreadable_config" }]);
  fs.rmSync(root, { recursive: true });
});

test("an import of a project file that is missing is counted apart from packages and assets", () => {
  const root = project({
    "tsconfig.json": paths("src/*", {}),
    "src/setup.ts": "console.log(1)\n",
    "src/Row.vue": "<template><p>row</p></template>\n",
    "src/main.ts": ["import './setup'", "import Row from './Row.vue'", "import './gone'", "import x from '#/gone'", "import y from '@/gone'", "import vue from 'vue'",
      "import '@vue/test-utils'", "import './style.scss'", "import logo from '#/logo.svg?raw'", "export const z = [x, y, vue, logo, Row]"].join("\n"),
  });
  const found = produce(root).local_imports;
  assert.deepEqual([found.total, found.unresolved], [5, 3]);          // './setup' has no exports and Row.vue no script: both are found
  assert.deepEqual(found.examples.map((item) => item.module), ["./gone", "#/gone", "@/gone"]);
  assert.deepEqual(found.languages, { typescript: { total: 5, unresolved: 3 } });
  fs.rmSync(root, { recursive: true });
});

test("a config that only lists references gives way to the first with aliases (rule 12)", () => {
  const root = project({
    "tsconfig.json": JSON.stringify({ files: [], references: [{ path: "./tsconfig.node.json" }, { path: "./tsconfig.app.json" }, { path: "../outside" }] }),
    "tsconfig.node.json": "{}",
    "tsconfig.app.json": "{ /* aliases */ \"compilerOptions\": { \"paths\": { \"@/*\": [\"./src/*\"] } } }",
    "src/tool.ts": "export function tool() {}\n",
    "src/pages/home.ts": "import { tool } from '@/tool'\nexport function home() { tool() }\n",
  });
  const found = produce(root);
  assert.deepEqual(found.chunks.find((item) => item.symbol_name === "home" || item.fq_symbol_name.endsWith("\\home")).calls,
    [`${moduleName("src/tool.ts")}\\tool`]);
  assert.deepEqual(found.config.files, ["tsconfig.app.json"]);
  fs.rmSync(root, { recursive: true });
});
