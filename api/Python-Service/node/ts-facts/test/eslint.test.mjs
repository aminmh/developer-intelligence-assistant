import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { parseDirective, suppressed } from "../src/eslint/directives.mjs";
import { lint } from "../src/eslint/run.mjs";

test("disable directives are parsed from comment text, with rule lists and reasons", () => {
  assert.deepEqual(parseDirective(" eslint-disable-next-line no-eval, vue/no-v-html -- trusted "),
    { kind: "next-line", rules: ["no-eval", "vue/no-v-html"] });
  assert.deepEqual(parseDirective("eslint-disable"), { kind: "block", rules: [] });
  assert.deepEqual(parseDirective(" eslint-enable no-eval"), { kind: "enable", rules: ["no-eval"] });
  assert.equal(parseDirective("eslint-disabled"), null);
  assert.equal(parseDirective(" just a comment"), null);
});

test("suppression follows next-line, same-line and block directives", () => {
  const list = [{ kind: "next-line", rules: ["a"], line: 1, endLine: 1 }, { kind: "line", rules: [], line: 5, endLine: 5 },
    { kind: "block", rules: ["b"], line: 10, endLine: 10 }, { kind: "enable", rules: ["b"], line: 20, endLine: 20 }];
  assert.equal(suppressed(list, "a", 2), true);
  assert.equal(suppressed(list, "c", 2), false);
  assert.equal(suppressed(list, "anything", 5), true);
  assert.equal(suppressed(list, "b", 15), true);
  assert.equal(suppressed(list, "b", 25), false);
  assert.equal(suppressed(list, "b", 9), false);
});

test("lint uses only the application's configuration and reports suppressed findings", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "ts-facts-eslint-"));
  try {
    fs.mkdirSync(path.join(root, "src"));
    fs.writeFileSync(path.join(root, "src", "a.js"),
      "eval('1');\n// eslint-disable-next-line no-eval\neval('2');\n/* eslint no-eval: off */\neval('3');\n");
    // A project configuration that would throw if ESLint loaded it.
    fs.writeFileSync(path.join(root, "eslint.config.mjs"), "throw new Error('project config loaded');\n");
    const output = await lint(fs.realpathSync(root));
    const evals = output.findings.filter((item) => item.file === "src/a.js" && item.rule === "no-eval");
    assert.deepEqual(evals.map((item) => [item.line, item.suppressed]), [[1, false], [3, true], [5, false]]);
    assert.ok(output.rules.includes("no-eval") && output.eslint.startsWith("9."));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
