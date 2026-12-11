// The ESLint runner (spec rule 35): pinned ESLint and bundled plugins, the application's flat
// configuration, no configuration lookup and no inline configuration. Disable comments are detected
// by the application and their matched findings returned with `suppressed: true`.
import path from "node:path";
import { ESLint } from "eslint";
import { config, RULE_IDS } from "./config.mjs";
import { suppressed } from "./directives.mjs";

export const ESLINT_SCHEMA = "ts-facts-eslint-1";
export const ESLINT_VERSION = "ts-facts-eslint-1";
const PATTERNS = ["**/*.js", "**/*.mjs", "**/*.cjs", "**/*.jsx", "**/*.ts", "**/*.tsx", "**/*.vue", "**/*.html"];
const MAX_EXAMPLES = 100;

const toPosix = (value) => value.split(path.sep).join("/");

export async function lint(root) {
  const eslint = new ESLint({
    cwd: root,
    overrideConfigFile: true,       // never look up eslint.config.* in the revision
    overrideConfig: config,
    allowInlineConfig: false,       // /* eslint ... */ and disable comments do not change the run
    errorOnUnmatchedPattern: false,
    warnIgnored: false,
    cache: false,
    fix: false,
  });
  const results = await eslint.lintFiles(PATTERNS);
  const findings = [];
  const unparsed = [];
  let unparsedCount = 0;
  for (const result of results) {
    const file = toPosix(path.relative(root, result.filePath));
    const directives = [];
    const messages = [];
    for (const message of result.messages) {
      if (message.ruleId === "da/disable-directives") {
        try {
          directives.push(JSON.parse(message.message));
        } catch { /* not ours */ }
      } else if (message.fatal || !message.ruleId) {
        unparsedCount += 1;
        if (unparsed.length < MAX_EXAMPLES)
          unparsed.push({ file, line: message.line || 1, message: String(message.message).slice(0, 300) });
      } else {
        messages.push(message);
      }
    }
    for (const message of messages) {
      findings.push({ file, line: message.line || 1, column: message.column || 1, rule: message.ruleId,
        message: String(message.message).slice(0, 600),
        suppressed: suppressed(directives, message.ruleId, message.line || 1) });
    }
  }
  findings.sort((a, b) => (a.file < b.file ? -1 : a.file > b.file ? 1 : a.line - b.line || a.column - b.column
    || (a.rule < b.rule ? -1 : a.rule > b.rule ? 1 : 0)));
  return {
    schema: ESLINT_SCHEMA,
    version: ESLINT_VERSION,
    eslint: ESLint.version,
    rules: RULE_IDS,
    files: results.length,
    findings,
    unparsed: { count: unparsedCount, examples: unparsed },
  };
}
