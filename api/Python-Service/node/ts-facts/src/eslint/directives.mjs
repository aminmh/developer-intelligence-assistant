// Disable comments, detected by the application (spec rule 35). Inline configuration is off, so ESLint
// itself ignores `eslint-disable` comments; this rule reports each one as a message the runner turns
// into suppression ranges, and the matched findings are counted as suppressed instead of dropped.
// It reads comment tokens from the parser (script comments, and Vue template comments), not source text.

const KINDS = [["eslint-disable-next-line", "next-line"], ["eslint-disable-line", "line"],
  ["eslint-disable", "block"], ["eslint-enable", "enable"]];

/** `{ kind, rules }` for a directive comment's text, or null. */
export function parseDirective(text) {
  const value = String(text).trim();
  for (const [prefix, kind] of KINDS) {
    if (!value.startsWith(prefix)) continue;
    const rest = value.slice(prefix.length);
    if (rest && !/^\s/.test(rest)) return null;           // "eslint-disabled" is not a directive
    const list = rest.split(" -- ")[0].trim();             // " -- " starts a free-text reason
    const rules = list ? list.split(",").map((rule) => rule.trim()).filter(Boolean) : [];
    return { kind, rules };
  }
  return null;
}

export const directives = {
  meta: { type: "suggestion", schema: [] },
  create(context) {
    const sourceCode = context.sourceCode;
    return {
      "Program:exit"() {
        const comments = [...sourceCode.getAllComments(), ...(sourceCode.ast.templateBody?.comments || [])];
        for (const comment of comments) {
          const directive = parseDirective(comment.value);
          if (!directive) continue;
          context.report({ loc: comment.loc, message: JSON.stringify({ ...directive,
            line: comment.loc.start.line, endLine: comment.loc.end.line }) });
        }
      },
    };
  },
};

/** Whether a finding at `line` for `rule` is covered by the file's directives. */
export function suppressed(directiveList, rule, line) {
  const names = (item) => item.rules.length === 0 || item.rules.includes(rule);
  let blocked = false;
  for (const item of [...directiveList].sort((a, b) => a.line - b.line)) {
    if (item.kind === "next-line" && item.endLine + 1 === line && names(item)) return true;
    if (item.kind === "line" && item.line === line && names(item)) return true;
    if (item.line > line) continue;
    if (item.kind === "block" && names(item)) blocked = true;
    if (item.kind === "enable" && names(item)) blocked = false;
  }
  return blocked;
}
