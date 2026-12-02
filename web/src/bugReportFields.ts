export const assetPath = /^assets\/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{6,}\.js$/;
const kinds = new Set(['TypeError', 'ReferenceError', 'RangeError', 'SyntaxError', 'Error', 'AssertionError']);

export function safeKind(error: unknown): string {
  return error instanceof Error && kinds.has(error.name) ? error.name : 'UnexpectedError';
}
