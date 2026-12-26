/**
 * A stand-in for the `vscode` module, so tests can start the real extension without an editor.
 * It keeps what the extension shows (`shown`) and implements only what the extension calls.
 */
import Module from 'node:module';

export const shown = {
  status: { text: '', tooltip: '' },
  badge: undefined as { value: number; tooltip: string } | undefined,
  context: new Map<string, unknown>(),
  messages: [] as string[],
  /** The button that the next message answers with, and the links opened from buttons. */
  answer: undefined as string | undefined,
  opened: [] as string[],
  commands: new Map<string, (...args: any[]) => unknown>(),
  tree: undefined as any,
  /** Problems-panel entries by file. */
  diagnostics: new Map<string, any[]>(),
};
/** Workspace files by path; any other path does not exist. */
export const files = new Map<string, string>();
export const settings = new Map<string, unknown>();

class Uri {
  constructor(readonly scheme: string, readonly path: string) {}
  get fsPath(): string { return this.path; }
  toString(): string { return `${this.scheme}:${this.path}`; }
  static parse(text: string): Uri { const at = text.indexOf(':'); return new Uri(text.slice(0, at), text.slice(at + 1)); }
  static joinPath(base: Uri, ...parts: string[]): Uri { return new Uri(base.scheme, [base.path, ...parts].join('/')); }
}

class EventEmitter {
  event = () => ({ dispose() { /* nothing to release */ } });
  fire(): void { /* tests read the tree when they need it */ }
  dispose(): void { /* nothing to release */ }
}

class Plain { constructor(...args: any[]) { Object.assign(this, { args }); } }
class Diagnostic { constructor(readonly range: unknown, readonly message: string, readonly severity: number) {} }
class TreeItem { constructor(readonly label: string, readonly collapsibleState = 0) {} }

const disposable = () => ({ dispose() { /* nothing to release */ } });
const message = async (text: string, ...actions: string[]) => { shown.messages.push(text); return actions.find((action) => action === shown.answer); };

const stub = {
  Uri, EventEmitter, TreeItem, ThemeIcon: Plain, ThemeColor: Plain, MarkdownString: Plain, Range: Plain, Position: Plain,
  Diagnostic, RelativePattern: Plain, CodeAction: Plain, CodeLens: Plain, DiagnosticRelatedInformation: Plain, Location: Plain,
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  StatusBarAlignment: { Left: 1, Right: 2 }, DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  CodeActionKind: { QuickFix: 'quickfix' }, ProgressLocation: { Notification: 15 },
  languages: {
    createDiagnosticCollection: () => ({ set: (uri: Uri, rows: any[]) => { shown.diagnostics.set(uri.path, rows); },
      delete: (uri: Uri) => { shown.diagnostics.delete(uri.path); }, clear: () => { shown.diagnostics.clear(); }, dispose() { /* nothing to release */ } }),
    registerCodeActionsProvider: disposable, registerCodeLensProvider: disposable,
  },
  extensions: { getExtension: () => undefined },
  env: { openExternal: async (uri: Uri) => { shown.opened.push(uri.toString()); return true; } },
  commands: {
    registerCommand: (name: string, action: (...args: any[]) => unknown) => { shown.commands.set(name, action); return disposable(); },
    executeCommand: async (name: string, key: string, value: unknown) => { if (name === 'setContext') shown.context.set(key, value); },
  },
  window: {
    createStatusBarItem: () => Object.assign(shown.status, { show() { /* always visible */ }, hide() { /* always visible */ }, dispose() { /* nothing to release */ } }),
    createOutputChannel: () => ({ appendLine() { /* not checked here */ }, show() { /* not checked here */ }, dispose() { /* nothing to release */ } }),
    createTreeView: (_id: string, options: { treeDataProvider: unknown }) => {
      shown.tree = options.treeDataProvider;
      return { set badge(value: any) { shown.badge = value; }, dispose() { /* nothing to release */ } };
    },
    showErrorMessage: message, showWarningMessage: message, showInformationMessage: message,
    activeTextEditor: undefined, onDidChangeActiveTextEditor: disposable,
  },
  workspace: {
    workspaceFolders: [{ uri: new Uri('file', '/nowhere/workspace'), name: 'workspace', index: 0 }],
    getConfiguration: () => ({ get: (key: string, fallback: unknown) => settings.has(key) ? settings.get(key) : fallback }),
    registerTextDocumentContentProvider: disposable, onDidChangeConfiguration: disposable, onDidChangeWorkspaceFolders: disposable,
    onDidSaveTextDocument: disposable, onDidOpenTextDocument: disposable, onDidChangeTextDocument: disposable,
    onDidCloseTextDocument: disposable, asRelativePath: (uri: Uri) => uri.path, textDocuments: [],
    findFiles: async () => [],
    fs: { stat: async (uri: Uri) => { if (!files.has(uri.path)) throw new Error('no such file'); return {}; },
      readFile: async (uri: Uri) => {
        if (!files.has(uri.path)) throw new Error('no such file');
        return new TextEncoder().encode(files.get(uri.path));
      }, writeFile: async () => undefined },
    openTextDocument: async () => { throw new Error('no such file'); },
  },
};

const loader = Module as unknown as { _load(request: string, ...rest: unknown[]): unknown };
const load = loader._load;
loader._load = function (request: string, ...rest: unknown[]) { return request === 'vscode' ? stub : load.call(this, request, ...rest); };
