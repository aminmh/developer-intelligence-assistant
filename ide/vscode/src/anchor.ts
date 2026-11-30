/**
 * Find where a request named by the server sits in the developer's current copy of a file.
 *
 * The server's line numbers come from the last indexed revision; the developer may have edited
 * the file since. The request text (for example `GET /api/pets/${id}`) is re-found:
 *
 * 1. the reported line, if it still contains the request's path;
 * 2. otherwise the nearest line that does;
 * 3. otherwise nothing: the caller shows the warning on the file's first line.
 */

export interface Anchor {
  /** Zero-based line. */
  line: number;
  startColumn: number;
  endColumn: number;
  exact: boolean;
}

/** Literal parts of a request path that should appear in source: `/api/pets/${id}` → `/api/pets/`. */
export function pathNeedles(request: string): string[] {
  const url = request.replace(/^[A-Z]+\s+/, '').trim();
  const parts = url
    .split(/\$\{[^}]*\}|\{[^}]*\}|:[A-Za-z_]\w*/)
    .map((part) => part.replace(/^https?:\/\/[^/]+/, ''))
    .filter((part) => part.replace(/[/?&=]/g, '').length >= 2);
  // The longest literal piece first: it is the most specific.
  return [...new Set(parts)].sort((a, b) => b.length - a.length);
}

function locate(lineText: string, needles: string[]): [number, number] | null {
  for (const needle of needles) {
    const at = lineText.indexOf(needle);
    if (at >= 0) return [at, at + needle.length];
  }
  return null;
}

export function anchorRequest(text: string, reportedLine: number | null | undefined, request: string): Anchor | null {
  const lines = text.split(/\r?\n/);
  const needles = pathNeedles(request);
  if (!needles.length || !lines.length) return null;
  const reported = Math.min(Math.max((reportedLine ?? 1) - 1, 0), lines.length - 1);
  const here = locate(lines[reported], needles);
  if (here) return { line: reported, startColumn: here[0], endColumn: here[1], exact: true };
  for (let distance = 1; distance < lines.length; distance += 1) {
    for (const candidate of [reported - distance, reported + distance]) {
      if (candidate < 0 || candidate >= lines.length) continue;
      const found = locate(lines[candidate], needles);
      if (found) return { line: candidate, startColumn: found[0], endColumn: found[1], exact: false };
    }
  }
  return null;
}

/**
 * Where an operation (`GET /pets/{id}`) is declared in a contract document's text, YAML or JSON: the
 * method line under the path, else the path line, else null. Zero-based.
 */
export function operationLine(text: string, operation: string): number | null {
  const match = /^([A-Za-z]+)\s+(\S+)$/.exec(operation.trim());
  if (!match) return null;
  const method = match[1].toLowerCase();
  const path = match[2].replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const lines = text.split(/\r?\n/);
  const pathLine = lines.findIndex((line) => new RegExp(`^\\s*["']?${path}["']?\\s*:`).test(line));
  if (pathLine < 0) return null;
  const indent = (lines[pathLine].match(/^\s*/) || [''])[0].length;
  const methodPattern = new RegExp(`^\\s*["']?${method}["']?\\s*:`, 'i');
  for (let index = pathLine + 1; index < lines.length; index += 1) {
    const line = lines[index];
    if (!line.trim()) continue;
    const depth = (line.match(/^\s*/) || [''])[0].length;
    // YAML: leaving the path's block ends the search. JSON is usually indented the same way.
    if (depth <= indent && !/^\s*[}\]],?\s*$/.test(line)) break;
    if (methodPattern.test(line)) return index;
  }
  return pathLine;
}
