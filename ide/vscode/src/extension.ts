/**
 * Developer Assistant for VS Code: warns front-end developers when a back-end change to an API
 * contract affects their code.
 *
 * Spec: .archcore/frontend-assist/contract-change-notifications.spec.md
 */
import * as vscode from 'vscode';
import { ApiError, DeveloperAssistantApi } from './api';
import { anchorRequest } from './anchor';
import { Delivery, isTokenRejected, retryUntilReachable } from './delivery';
import { DIAGNOSTIC_SOURCE, ImpactDiagnostics } from './diagnostics';
import { DraftWatcher, gitHead } from './drafts';
import { atLeast, callSitesNote, canProposeContractPatch, canRegenerate, CLIENT_MANIFEST, clientIsBehind, describe, EventList,
  originLine, projectOf, shownSeverity, statusLines, staysInside, title, underReview, type ChangeEvent, type ClientManifest, type EventDetail,
  type Severity } from './model';
import { nextTaskLink, nextTaskNews, nextTaskText, NEXT_TASKS_EVERY_MS } from './nextTasks';
import { ChangesTree } from './tree';

const TOKEN_KEY = 'developerAssistant.token';
const NEXT_TASKS_KEY = 'developerAssistant.nextTasks';
const PROJECTS_KEY = 'developerAssistant.projects';
const GENERATED_SCHEME = 'devassistant-generated';
const CHANGE_SCHEME = 'devassistant-change';

type PanelState = 'starting' | 'signedOut' | 'tokenRejected' | 'unreachable' | 'noProject' | 'ready';

function setting<T>(key: string, fallback: T): T {
  return vscode.workspace.getConfiguration('developerAssistant').get<T>(key, fallback);
}

class Controller implements vscode.Disposable {
  private api: DeveloperAssistantApi | undefined;
  private projects: string[] = [];
  /** Consumer project → the workspace folder that holds its code. */
  private readonly roots = new Map<string, vscode.Uri>();
  private readonly events = new EventList();
  private readonly details = new Map<string, EventDetail>();
  /** Events the developer was notified about, so a review that ends later does not repeat the message. */
  private readonly announced = new Set<string>();
  private rendering: Promise<void> = Promise.resolve();
  private readonly diagnostics = new ImpactDiagnostics();
  private readonly tree: ChangesTree;
  private readonly view: vscode.TreeView<unknown>;
  private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  private readonly generated = new Map<string, string>();
  private delivery: Delivery | undefined;
  /** Aborted when the extension reconnects, so an older start never goes on next to a newer one. */
  private session = new AbortController();
  private readonly disposables: vscode.Disposable[] = [];
  readonly drafts: DraftWatcher;
  /** Local HEAD commit per project root, to tell how fresh the server's call sites are. */
  private readonly heads = new Map<string, string>();
  /** Per event: a note when its call sites come from another commit than the local checkout. */
  private readonly freshness = new Map<string, string>();

  constructor(private readonly context: vscode.ExtensionContext, log: (line: string) => void = () => undefined) {
    this.drafts = new DraftWatcher(() => this.api, log);
    this.tree = new ChangesTree({
      events: () => this.events.all(),
      detail: (eventId) => this.details.get(eventId),
      loadDetail: (event) => this.loadDetail(event),
      rootFor: (projectId) => this.roots.get(projectId),
      unreachable: () => this.delivery?.inState('unreachable') ?? [],
    });
    this.view = vscode.window.createTreeView('developerAssistant.changes', { treeDataProvider: this.tree });
    this.status.command = 'developerAssistant.focus';
    this.status.show();
    this.disposables.push(
      this.drafts, this.diagnostics, this.status,
      this.view,
      vscode.workspace.registerTextDocumentContentProvider(GENERATED_SCHEME, {
        provideTextDocumentContent: (uri) => this.generated.get(uri.path) ?? '',
      }),
      vscode.workspace.registerTextDocumentContentProvider(CHANGE_SCHEME, {
        provideTextDocumentContent: (uri) => this.changeMarkdown(uri.path.replace(/^\//, '').replace(/\.md$/, '')),
      }),
      vscode.languages.registerCodeActionsProvider({ scheme: 'file' }, this.codeActions(),
        { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }),
      vscode.workspace.onDidChangeConfiguration((change) => {
        if (change.affectsConfiguration('developerAssistant')) void this.restart();
      }),
      vscode.workspace.onDidChangeWorkspaceFolders(() => void this.restart()),
    );
  }

  dispose(): void {
    this.stop();
    for (const disposable of this.disposables) disposable.dispose();
  }

  // ── lifecycle ────────────────────────────────────────────────────────────

  /**
   * Status bar text plus the panel state. The state drives the panel's welcome content (sign-in and
   * project buttons, in package.json `viewsWelcome`), which VS Code shows only while the tree is empty.
   */
  private setStatus(state: PanelState, text: string, tooltip: string): void {
    this.status.text = text;
    this.status.tooltip = tooltip;
    const waiting = this.events.confirmed('risky').length;
    this.view.badge = waiting ? { value: waiting, tooltip: `${waiting} new API change${waiting === 1 ? '' : 's'}` } : undefined;
    void vscode.commands.executeCommand('setContext', 'developerAssistant.state', state);
    this.tree.refresh();
  }

  private stop(): void {
    this.session.abort();
    this.delivery?.stop();
    this.delivery = undefined;
  }

  async restart(): Promise<void> {
    this.stop();
    const { signal } = this.session = new AbortController();
    this.events.clear();
    this.details.clear();
    this.announced.clear();
    this.diagnostics.clear();
    const token = await this.context.secrets.get(TOKEN_KEY);
    if (signal.aborted) return;
    if (!token) {
      this.api = undefined;
      this.setStatus('signedOut', '$(key) Developer Assistant: sign in', 'Sign in to get API change alerts.');
      return;
    }
    const api = this.api = new DeveloperAssistantApi(setting('serverUrl', 'http://localhost:3000'), token);
    let projects: string[] | undefined;
    try {
      projects = await retryUntilReachable(async () => this.resolveProjects((await api.me()).projects), signal,
        (error) => this.setStatus('unreachable', '$(error) Developer Assistant',
          `The server could not be reached: ${error instanceof Error ? error.message : error}\nTrying again automatically.`));
    } catch {
      this.tokenRejected();
      return;
    }
    if (!projects) return;                                         // a newer start took over
    this.watchNextTasks(api, signal);
    this.projects = projects;
    if (!projects.length) {
      this.setStatus('noProject', '$(question) Developer Assistant: no project', 'Choose which Developer Assistant project this workspace is.');
      return;
    }
    const delivery = this.delivery = new Delivery(api, {
      onEvents: (events, notify) => void this.received(events, notify),
      onChange: () => this.updateStatus(),
      onAccessLost: (project) => void vscode.window.showWarningMessage(
        `Developer Assistant: you no longer have access to project ${project}.`),
      onTokenRejected: () => this.tokenRejected(),
    }, projects);
    await delivery.start();
    if (signal.aborted) return;
    void this.drafts.refresh(this.roots);
    void this.checkGeneratedClients();
  }

  /** Tell the developer about the task DIA suggests next, now and every few minutes. */
  private watchNextTasks(api: DeveloperAssistantApi, signal: AbortSignal): void {
    if (!setting('nextTasks.notify', true)) return;
    const look = async () => {
      try {
        const { tasks } = await api.nextTasks();
        if (signal.aborted) return;
        // Remembered for all windows, and before the message shows, so a second window does not repeat it.
        const { tell, known } = nextTaskNews(tasks, this.context.globalState.get<string[]>(NEXT_TASKS_KEY, []));
        await this.context.globalState.update(NEXT_TASKS_KEY, known);
        for (const task of tell) {
          const link = nextTaskLink(setting('serverUrl', 'http://localhost:3000'), task);
          void vscode.window.showInformationMessage(`Developer Assistant: ${nextTaskText(task)}`, ...(link ? ['Open in DIA'] : [])).then((choice) => {
            if (choice && link) void vscode.env.openExternal(vscode.Uri.parse(link));
          });
        }
      } catch { /* an older server, Planning switched off, or a teammate token: API alerts go on without it */ }
    };
    void look();
    const timer = setInterval(() => void look(), NEXT_TASKS_EVERY_MS);
    signal.addEventListener('abort', () => clearInterval(timer), { once: true });
  }

  private tokenRejected(): void {
    this.setStatus('tokenRejected', '$(error) Developer Assistant', 'The IDE token is invalid, expired, or revoked.');
  }

  /** The commit the project's checkout is at (cached per session). */
  private async localHead(projectId: string): Promise<string | undefined> {
    const root = this.roots.get(projectId);
    if (!root) return undefined;
    const cached = this.heads.get(root.toString());
    if (cached) return cached;
    const head = (await gitHead(root))?.commit;
    if (head) this.heads.set(root.toString(), head);
    return head;
  }

  /** Warn once when client code generated here is older than the contract version its project follows. */
  private async checkGeneratedClients(): Promise<void> {
    if (!this.api) return;
    for (const [projectId, root] of this.roots) {
      const folder = vscode.Uri.joinPath(root, setting('generatedClient.outputDir', 'src/api/generated'));
      let manifest: ClientManifest | undefined;
      try {
        manifest = JSON.parse(new TextDecoder().decode(await vscode.workspace.fs.readFile(vscode.Uri.joinPath(folder, CLIENT_MANIFEST))));
      } catch { continue; }                                      // nothing generated here, or not by this extension
      try {
        const { attachments = [] } = await this.api.contracts(projectId);
        const followed = attachments.find((row) => row.role === 'consumer' && row.source_id === manifest!.source_id);
        if (!clientIsBehind(manifest, followed?.resolved_version?.version_id)) continue;
        const choice = await vscode.window.showWarningMessage(
          `Developer Assistant: the generated API client in ${vscode.workspace.asRelativePath(folder)} is from an older contract version.`,
          'Regenerate', 'Not now');
        if (choice === 'Regenerate') {
          await this.writeGenerated(root, manifest!.source_id, followed!.resolved_version!.version_id, manifest!.target, 'latest');
        }
      } catch { /* the check is a convenience */ }
    }
  }

  /**
   * Projects from settings, then a teammate token's own projects, then the remembered choice, then the
   * git remote. Each maps to a workspace folder.
   */
  private async resolveProjects(scoped: string[] | null): Promise<string[]> {
    this.roots.clear();
    const folders = vscode.workspace.workspaceFolders ?? [];
    const first = folders[0]?.uri;
    if (scoped?.length && !setting<string[]>('projects', []).filter(Boolean).length) {
      for (const project of scoped) if (first) this.roots.set(project, first);
      return first ? scoped : [];
    }
    const configured = setting<string[]>('projects', []).filter(Boolean);
    const remembered = this.context.workspaceState.get<Record<string, string>>(PROJECTS_KEY, {});
    if (configured.length) {
      for (const project of configured) if (first) this.roots.set(project, first);
      return configured;
    }
    if (Object.keys(remembered).length) {
      for (const [project, folder] of Object.entries(remembered)) this.roots.set(project, vscode.Uri.parse(folder));
      return Object.keys(remembered);
    }
    const found: Record<string, string> = {};
    let unreachable: unknown;
    for (const folder of folders) {
      for (const remote of await gitRemotes(folder.uri)) {
        try {
          const match = await this.api!.matchProjects(remote);
          for (const project of match.projects) found[project] ??= folder.uri.toString();
        } catch (error) {
          if (isTokenRejected(error)) throw error;
          if (!(error instanceof ApiError) || error.status >= 500) unreachable = error;   // otherwise matching is optional
        }
      }
    }
    if (unreachable && !Object.keys(found).length) throw unreachable;
    for (const [project, folder] of Object.entries(found)) this.roots.set(project, vscode.Uri.parse(folder));
    if (Object.keys(found).length) await this.context.workspaceState.update(PROJECTS_KEY, found);
    return Object.keys(found);
  }

  private async received(events: ChangeEvent[], notify: boolean): Promise<void> {
    const arrivals = events.map((event) => ({ event, arrival: this.events.add(event) })).filter(({ arrival }) => arrival !== 'same');
    if (!arrivals.length) return;
    for (const { event, arrival } of arrivals) {
      if (arrival !== 'new') {                                      // what was read about the earlier copy is outdated
        this.details.delete(event.event_id);
        this.freshness.delete(event.event_id);
      }
      if (notify && arrival !== 'removed') this.announce(this.events.get(event.event_id)!);
    }
    this.updateStatus();
    await this.refreshDiagnostics();
  }

  private updateStatus(): void {
    const { delivery } = this;
    if (!delivery) return;
    const { text, tooltip } = statusLines({ open: this.events.confirmed('risky'),
      reviewing: this.events.open('risky').filter(underReview).length, projects: this.projects, live: delivery.live,
      mode: delivery.mode, unreachable: delivery.inState('unreachable'), forbidden: delivery.inState('forbidden') });
    this.setStatus('ready', text, tooltip);
  }

  // ── presenting changes ──────────────────────────────────────────────────

  private announce(event: ChangeEvent): void {
    const threshold = setting<Severity>('notifyOn', 'risky');
    const severity = shownSeverity(event);
    if (event.acknowledged || !atLeast(severity, threshold) || underReview(event) || this.announced.has(event.event_id)) return;
    if (event.kind === 'draft' && !setting('drafts.notify', true)) return;
    if (event.lane && !setting('branches.notify', false)) return;   // listed in the panel; not merged yet
    this.announced.add(event.event_id);
    const text = `Developer Assistant: ${describe(event, this.details.get(event.event_id)?.contract.name)}`;
    const show = severity === 'breaking' ? vscode.window.showErrorMessage : vscode.window.showWarningMessage;
    const actions = canProposeContractPatch(event) ? ['Propose contract update', 'Details', 'Acknowledge']
      : ['Show affected code', 'Details', 'Acknowledge'];
    void show(text, ...actions).then((choice) => {
      if (choice === 'Propose contract update') void this.proposeContractPatch(event.event_id);
      if (choice === 'Show affected code') void vscode.commands.executeCommand('workbench.actions.view.problems');
      if (choice === 'Details') void this.showChange(event.event_id);
      if (choice === 'Acknowledge') void this.acknowledge(event.event_id);
    });
  }

  private async loadDetail(event: ChangeEvent): Promise<EventDetail | undefined> {
    const cached = this.details.get(event.event_id);
    if (cached || !this.api) return cached;
    try {
      const detail = await this.api.eventDetail(projectOf(event), event.event_id);
      const current = this.events.get(event.event_id);
      if (!current || detail.event.seq < current.seq) return undefined;      // replaced while it was being read
      this.details.set(event.event_id, detail);
      const note = callSitesNote(detail.call_sites_from, await this.localHead(projectOf(event)));
      if (note) this.freshness.set(event.event_id, note);
      return detail;
    } catch {
      return undefined;
    }
  }

  /** One at a time and in order, so a slower, earlier round never puts back the warnings of a removed event. */
  private refreshDiagnostics(): Promise<void> {
    this.rendering = this.rendering.then(() => this.renderDiagnostics()).catch(() => undefined);
    return this.rendering;
  }

  private async renderDiagnostics(): Promise<void> {
    const open = this.events.open('risky');
    const details = (await Promise.all(open.map((event) => this.loadDetail(event)))).filter(Boolean) as EventDetail[];
    await this.diagnostics.render(details, (project) => this.roots.get(project));
    this.tree.refresh();
  }

  private changeMarkdown(eventId: string): string {
    const event = this.events.get(eventId);
    const detail = this.details.get(eventId);
    if (!event) return 'This change is no longer loaded.';
    const origin = event.origin;
    const lines = [`# ${title(event, detail?.contract.name)}`, '',
      ...(event.review === 'pending' ? ['> AI review of the back-end code is running. This page changes when it ends.', ''] : []),
      ...(event.kind === 'draft' ? ['> Draft: this change is not committed yet and may still change. It closes when it is committed.', ''] : []),
      `- When: ${new Date(event.created_at).toLocaleString()}`,
      ...(origin ? [`- Who: ${originLine(event) || 'unknown'}`] : []),
      ...(origin?.subject ? [`- Commit: “${origin.subject}”`] : []),
      `- Severity: ${event.max_severity} (${event.summary.breaking} breaking, ${event.summary.risky} risky, ${event.summary.safe} safe)`,
      `- Project: ${projectOf(event)}${event.kind === 'usage' ? ` (consumer: ${event.consumer_project_id})` : ''}`, ''];
    if (origin) {
      lines.push('### Timeline', '');
      if (origin.committed_at) lines.push(`- ${new Date(origin.committed_at).toLocaleString()} — committed${origin.author ? ` by ${origin.author}` : ''}`);
      lines.push(`- ${new Date(event.created_at).toLocaleString()} — ${event.kind === 'draft' ? 'shared as a draft' : 'detected by Developer Assistant'}`);
      if (event.acknowledged) lines.push('- acknowledged by you');
      lines.push('');
    }
    for (const entry of detail?.entries ?? []) {
      lines.push(`## ${entry.operation} — ${entry.severity}`, '');
      for (const item of entry.items) lines.push(`- **${item.severity}** ${item.message}${item.pointer ? ` \`${item.pointer}\`` : ''}`);
      if (entry.handler) lines.push('', `Handled in \`${entry.handler.file}${entry.handler.line ? `:${entry.handler.line}` : ''}\``);
      if (entry.calls.length) {
        lines.push('', event.kind === 'usage' ? `Called from ${event.consumer_project_id}:` : 'Used here:', '');
        for (const call of entry.calls) lines.push(`- \`${call.file}:${call.line ?? '?'}\` ${call.symbol} — \`${call.request}\``);
      } else if (event.kind !== 'usage') lines.push('', '_No request in this project uses this operation._');
      lines.push('');
    }
    for (const note of detail?.notes ?? []) lines.push(`> ${note}`);
    const freshness = detail && this.freshness.get(eventId);
    if (freshness) lines.push('', `> ${freshness}`);
    return lines.join('\n');
  }

  // ── commands ────────────────────────────────────────────────────────────

  async signIn(): Promise<void> {
    const token = await vscode.window.showInputBox({
      title: 'Developer Assistant: Sign in', password: true, ignoreFocusOut: true,
      prompt: 'Paste an IDE token from Developer Assistant → Settings → IDE extension.',
      validateInput: (value) => (/^ide_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$/.test(value.trim()) ? undefined : 'This is not an IDE token.'),
    });
    if (!token) return;
    await this.context.secrets.store(TOKEN_KEY, token.trim());
    await this.restart();
  }

  async signOut(): Promise<void> {
    await this.context.secrets.delete(TOKEN_KEY);
    await this.restart();
  }

  async chooseProjects(): Promise<void> {
    const value = await vscode.window.showInputBox({
      title: 'Developer Assistant projects for this workspace',
      prompt: 'Project IDs, separated by commas. Leave empty to match by git remote again.',
      value: this.projects.join(', '),
    });
    if (value === undefined) return;
    const folder = vscode.workspace.workspaceFolders?.[0]?.uri.toString();
    const chosen = value.split(',').map((part) => part.trim()).filter(Boolean);
    await this.context.workspaceState.update(PROJECTS_KEY,
      folder && chosen.length ? Object.fromEntries(chosen.map((project) => [project, folder])) : {});
    await this.restart();
  }

  async acknowledge(target?: string | { event?: ChangeEvent }): Promise<void> {
    const eventId = typeof target === 'string' ? target : target?.event?.event_id;
    const event = eventId ? this.events.get(eventId) : undefined;
    if (!event || !this.api) return;
    try {
      await this.api.acknowledge(projectOf(event), event.event_id);
    } catch (error) {
      void vscode.window.showErrorMessage(`Developer Assistant: ${error instanceof Error ? error.message : error}`);
      return;
    }
    this.events.acknowledge(event.event_id);
    await this.refreshDiagnostics();
    this.updateStatus();
  }

  async showChange(target?: string | { event?: ChangeEvent }): Promise<void> {
    const eventId = typeof target === 'string' ? target : target?.event?.event_id;
    const event = eventId ? this.events.get(eventId) : undefined;
    if (!event) return;
    await this.loadDetail(event);
    const document = await vscode.workspace.openTextDocument(vscode.Uri.parse(`${CHANGE_SCHEME}:/${event.event_id}.md`));
    await vscode.commands.executeCommand('markdown.showPreview', document.uri);
  }

  /** Ask the AI for the contract update matching changed back-end code, and show it for review. */
  async proposeContractPatch(target?: string | { event?: ChangeEvent }): Promise<void> {
    const eventId = typeof target === 'string' ? target : target?.event?.event_id;
    const event = eventId ? this.events.get(eventId) : undefined;
    if (!event || !this.api) return;
    if (!canProposeContractPatch(event)) {
      void vscode.window.showInformationMessage('Developer Assistant: contract updates are proposed for your own code changes.');
      return;
    }
    const patch = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification,
      title: 'Developer Assistant: asking the AI for the matching contract update' },
    () => this.api!.contractPatch(projectOf(event), event.event_id))
      .then((value) => value, (error) => { void vscode.window.showErrorMessage(`Developer Assistant: ${error.message}`); return undefined; });
    if (!patch) return;
    const document = await vscode.workspace.openTextDocument({ language: 'yaml', content:
      `# Proposed contract update for ${patch.operations.join(', ')}\n# ${patch.explanation}\n# ${patch.note}\n\n${patch.patch_yaml}\n` });
    await vscode.window.showTextDocument(document, { preview: false });
  }

  /** Regenerate typed client code from the changed contract version, preview it, then write it. */
  async regenerate(target?: string | { event?: ChangeEvent }): Promise<void> {
    const eventId = typeof target === 'string' ? target : target?.event?.event_id;
    const event = eventId ? this.events.get(eventId) : undefined;
    const root = event && this.roots.get(projectOf(event));
    if (!event || !this.api || !root || !event.to_version_id || !canRegenerate(event)) return;
    const kind = setting<string>('generatedClient.target', '') || await vscode.window.showQuickPick(
      ['models', 'angular', 'react', 'vue'], { title: 'Generate which client code?' });
    if (!kind) return;
    if (await this.writeGenerated(root, event.source_id, event.to_version_id, kind, event.event_id)) {
      void vscode.window.showInformationMessage('Developer Assistant: review the generated files, then acknowledge the change.',
        'Acknowledge').then((answer) => { if (answer) void this.acknowledge(event.event_id); });
    }
  }

  /**
   * Generate client code for one contract version, preview or write it, and record which version it came from
   * (CLIENT_MANIFEST), so a later check can tell when it falls behind. Returns true when files were written.
   */
  private async writeGenerated(root: vscode.Uri, sourceId: string, versionId: string, kind: string, key: string): Promise<boolean> {
    const result = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification,
      title: 'Developer Assistant: generating client code' }, () => this.api!.generate(sourceId, versionId, kind))
      .then((value) => value, (error) => { void vscode.window.showErrorMessage(`Developer Assistant: ${error.message}`); return undefined; });
    if (!result) return false;
    const outside = result.files.find((file) => !staysInside(file.path));
    if (outside) {
      void vscode.window.showErrorMessage(`Developer Assistant: nothing was written. The server named a file outside the folder: ${outside.path}`);
      return false;
    }
    const folder = vscode.Uri.joinPath(root, setting('generatedClient.outputDir', 'src/api/generated'));
    for (const file of result.files) this.generated.set(`/${key}/${file.path}`, file.content);
    const choice = await vscode.window.showInformationMessage(
      `Write ${result.files.length} generated file(s) to ${vscode.workspace.asRelativePath(folder)}?`,
      { modal: true, detail: result.notes.join('\n') || undefined }, 'Write', 'Preview changes');
    if (choice === 'Preview changes') {
      for (const file of result.files) {
        const generatedUri = vscode.Uri.parse(`${GENERATED_SCHEME}:/${key}/${file.path}`);
        await vscode.commands.executeCommand('vscode.diff', vscode.Uri.joinPath(folder, file.path), generatedUri,
          `${file.path} (current ↔ generated)`);
      }
      return false;
    }
    if (choice !== 'Write') return false;
    for (const file of result.files) {
      await vscode.workspace.fs.writeFile(vscode.Uri.joinPath(folder, file.path), new TextEncoder().encode(file.content));
    }
    const manifest: ClientManifest = { source_id: sourceId, version_id: versionId, target: kind, generated_at: new Date().toISOString() };
    await vscode.workspace.fs.writeFile(vscode.Uri.joinPath(folder, CLIENT_MANIFEST),
      new TextEncoder().encode(JSON.stringify(manifest, null, 2) + '\n'));
    return true;
  }

  private codeActions(): vscode.CodeActionProvider {
    return {
      provideCodeActions: (_document, _range, context) => {
        const actions: vscode.CodeAction[] = [];
        for (const diagnostic of context.diagnostics) {
          if (diagnostic.source !== DIAGNOSTIC_SOURCE) continue;
          const meta = this.diagnostics.metaFor(diagnostic);
          if (!meta) continue;
          const regenerate = new vscode.CodeAction('Regenerate API client from the new contract', vscode.CodeActionKind.QuickFix);
          regenerate.command = { command: 'developerAssistant.regenerateClient', title: regenerate.title, arguments: [meta.eventId] };
          regenerate.diagnostics = [diagnostic];
          regenerate.isPreferred = true;
          const details = new vscode.CodeAction(`Show what changed in ${meta.operation}`, vscode.CodeActionKind.QuickFix);
          details.command = { command: 'developerAssistant.showChange', title: details.title, arguments: [meta.eventId] };
          const ack = new vscode.CodeAction('Acknowledge this API change', vscode.CodeActionKind.QuickFix);
          ack.command = { command: 'developerAssistant.acknowledge', title: ack.title, arguments: [meta.eventId] };
          const event = this.events.get(meta.eventId);
          const propose = new vscode.CodeAction('Propose the matching contract update (AI)', vscode.CodeActionKind.QuickFix);
          propose.command = { command: 'developerAssistant.proposeContractPatch', title: propose.title, arguments: [meta.eventId] };
          actions.push(...(event && canRegenerate(event) ? [regenerate] : []), ...(event && canProposeContractPatch(event) ? [propose] : []),
            details, ack);
        }
        return actions;
      },
    };
  }
}

/**
 * Fetch URLs of the folder's git remotes. Uses VS Code's built-in Git extension when it is available
 * and has found the repository; otherwise reads `.git/config` directly. Git is optional: without
 * remotes the user chooses projects by hand.
 */
async function gitRemotes(folder: vscode.Uri): Promise<string[]> {
  try {
    const extension = vscode.extensions.getExtension<any>('vscode.git');
    const git = extension ? (extension.isActive ? extension.exports : await extension.activate())?.getAPI?.(1) : undefined;
    const repository = git?.repositories?.find((repo: any) => folder.fsPath.startsWith(repo.rootUri.fsPath))
      ?? git?.repositories?.[0];
    const remotes = (repository?.state?.remotes ?? []).map((remote: any) => remote.fetchUrl || remote.pushUrl).filter(Boolean);
    if (remotes.length) return remotes;
  } catch { /* the Git extension is disabled or failed: fall back to the config file */ }
  try {
    const config = new TextDecoder().decode(await vscode.workspace.fs.readFile(vscode.Uri.joinPath(folder, '.git', 'config')));
    return [...config.matchAll(/^\s*url\s*=\s*(\S+)\s*$/gm)].map((match) => match[1]);
  } catch {
    return [];
  }
}

async function openCall(uri: vscode.Uri, line: number | null, request: string): Promise<void> {
  const document = await vscode.workspace.openTextDocument(uri);
  const anchor = anchorRequest(document.getText(), line, request);
  const position = anchor ? new vscode.Position(anchor.line, anchor.startColumn) : new vscode.Position(Math.max((line ?? 1) - 1, 0), 0);
  await vscode.window.showTextDocument(document, { selection: new vscode.Range(position, position) });
}

export function activate(context: vscode.ExtensionContext): void {
  const log = vscode.window.createOutputChannel('Developer Assistant');
  context.subscriptions.push(log);
  let controller: Controller | undefined;
  let startupError: unknown;

  /** Run a command; if the extension could not start, say why instead of failing silently. */
  const run = (name: string, action: (controller: Controller, ...args: any[]) => unknown) =>
    vscode.commands.registerCommand(`developerAssistant.${name}`, async (...args: any[]) => {
      if (!controller) {
        log.show(true);
        void vscode.window.showErrorMessage(`Developer Assistant could not start: ${startupError}. See the “Developer Assistant” output.`);
        return;
      }
      try {
        return await action(controller, ...args);
      } catch (error) {
        log.appendLine(`[${new Date().toISOString()}] ${name} failed: ${error instanceof Error ? error.stack : error}`);
        void vscode.window.showErrorMessage(`Developer Assistant: ${error instanceof Error ? error.message : error}`);
      }
    });

  // Commands are registered before anything that can fail, so the buttons always answer.
  context.subscriptions.push(
    run('signIn', (c) => c.signIn()),
    run('signOut', (c) => c.signOut()),
    run('chooseProjects', (c) => c.chooseProjects()),
    run('refresh', (c) => c.restart()),
    run('acknowledge', (c, target) => c.acknowledge(target)),
    run('showChange', (c, target) => c.showChange(target)),
    run('regenerateClient', (c, target) => c.regenerate(target)),
    run('proposeContractPatch', (c, target) => c.proposeContractPatch(target)),
    run('checkDraft', (c) => c.drafts.checkActive()),
    run('showDraft', (c) => c.drafts.showImpact()),
    run('shareDraft', (c) => c.drafts.share()),
    vscode.commands.registerCommand('developerAssistant.openCall', openCall),
    vscode.commands.registerCommand('developerAssistant.focus', () => vscode.commands.executeCommand('developerAssistant.changes.focus')),
  );
  try {
    controller = new Controller(context, (line) => log.appendLine(`[${new Date().toISOString()}] ${line}`));
    context.subscriptions.push(controller);
  } catch (error) {
    startupError = error instanceof Error ? error.message : error;
    log.appendLine(`[${new Date().toISOString()}] Startup failed: ${error instanceof Error ? error.stack : error}`);
    return;
  }
  log.appendLine(`[${new Date().toISOString()}] Developer Assistant started (server ${setting('serverUrl', 'http://localhost:3000')}).`);
  controller.restart().catch((error) => log.appendLine(`[${new Date().toISOString()}] Start failed: ${error instanceof Error ? error.stack : error}`));
}

export function deactivate(): void { /* disposables are released by the extension context */ }
