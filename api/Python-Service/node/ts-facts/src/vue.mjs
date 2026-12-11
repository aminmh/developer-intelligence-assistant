// Vue single-file components: script blocks as one virtual module whose lines equal the .vue file's
// lines (rule 23). Blocks are padded with empty lines to their start line, so no position mapping is
// needed: a location in the virtual module is the same location in the .vue file.
import { parse } from "@vue/compiler-sfc";

/** `{ text, extension, malformed }` for one .vue file; text is "" when it has no script block. */
export function vueScript(source) {
  let descriptor;
  let errors = [];
  try {
    ({ descriptor, errors } = parse(source, { sourceMap: false, ignoreEmpty: false }));
  } catch {
    return { text: "", extension: ".ts", malformed: true };
  }
  const blocks = [descriptor.script, descriptor.scriptSetup].filter(Boolean)
    .sort((a, b) => a.loc.start.offset - b.loc.start.offset);
  const lang = blocks.map((block) => block.lang).find(Boolean) || "js";
  const extension = { ts: ".ts", tsx: ".tsx", jsx: ".jsx" }[lang] || ".js";
  let text = "";
  let line = 1;
  for (const block of blocks) {
    const startLine = block.loc.start.line;
    // The block's content starts on its opening tag's line, after the tag.
    const prefix = startLine - line;
    if (prefix > 0) {
      text += "\n".repeat(prefix);
      line += prefix;
    }
    const column = block.loc.start.column - 1;
    text += " ".repeat(Math.max(0, column)) + block.content;
    line += (block.content.match(/\n/g) || []).length;
  }
  return { text, extension, malformed: errors.length > 0 };
}
