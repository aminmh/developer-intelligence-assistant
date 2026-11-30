/**
 * Developer Assistant for VS Code: warns front-end developers when a back-end change to an API
 * contract affects their code.
 *
 * Spec: .archcore/frontend-assist/contract-change-notifications.spec.md
 */
import * as vscode from 'vscode';
import { ApiError, DeveloperAssistantApi } from './api';
import { anchorRequest } from './anchor';
import { DIAGNOSTIC_SOURCE, ImpactDiagnostics } from './diagnostics';
import { DraftWatcher, gitHead } from './drafts';
import { atLeast, callSitesNote, canProposeContractPatch, CLIENT_MANIFEST, clientIsBehind, describe, EventList,
  originLine, projectOf, shownSeverity, title, type ChangeEvent, type ClientManifest, type EventDetail,
  type Severity } from './model';
import { ChangesTree } from './tree';

const TOKEN_KEY = 'developerAssistant.token';
const PROJECTS_KEY = 'developerAssistant.projects';
const POLL_MS = 2 * 60_000;
/** How long the live stream may stay silent before the extension switches to long-polling. */
const STREAM_WATCHDOG_MS = 10_000;
const LONG_POLL_SECONDS = 25;
const MAX_BACKOFF_MS = 60_000;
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
  private readonly diagnostics = new ImpactDiagnostics();
  private readonly tree: ChangesTree;
  private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  private readonly generated = new Map<string, string>();
  private stream: AbortController | undefined;
  private pollTimer: NodeJS.Timeout | undefined;
  private live = false;
  /** 'stream' while the live stream works; 'longpoll' when a proxy or tunnel holds it back. */
  private mode: 'stream' | 'longpoll' = 'stream';
  private longPoll: AbortController | undefined;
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
    });
    this.status.command = 'developerAssistant.focus';
    this.status.show();
    this.disposables.push(
      this.drafts, this.diagnostics, this.status,
      vscode.window.registerTreeDataProvider('developerAssistant.changes', this.tree),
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
    void vscode.commands.executeCommand('setContext', 'developerAssistant.state', state);
    this.tree.refresh();
  }

  private stop(): void {
    this.stream?.abort();
    this.stream = undefined;
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = undefined;
    this.longPoll?.abort();
    this.longPoll = undefined;
    this.live = false;
    this.mode = 'stream';
  }

  async restart(): Promise<void> {
    this.stop();
    this.events.clear();
    this.details.clear();
    this.diagnostics.clear();
    const token = await this.context.secrets.get(TOKEN_KEY);
    if (!token) {
      this.api = undefined;
      this.setStatus('signedOut', '$(key) Developer Assistant: sign in', 'Sign in to get API change alerts.');
      return;
    }
    this.api = new DeveloperAssistantApi(setting('serverUrl', 'http://localhost:3000'), token);
    let scoped: string[] | null = null;
    try {
      scoped = (await this.api.me()).projects;
    } catch (error) {
      const expired = error instanceof ApiError && error.status === 401;
      this.setStatus(expired ? 'tokenRejected' : 'unreachable', '$(error) Developer Assistant',
        expired ? 'The IDE token is invalid, expired, or revoked.' : `The server could not be reached: ${error}`);
      return;
    }
    this.projects = await this.resolveProjects(scoped);
    if (!this.projects.length) {
      this.setStatus('noProject', '$(question) Developer Assistant: no project', 'Choose which Developer Assistant project this workspace is.');
      return;
    }
    await this.backfill(false);
    this.connect(0);
    void this.drafts.refresh(this.roots);
    void this.checkGeneratedClients();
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
    for (const folder of folders) {
      for (const remote of await gitRemotes(folder.uri)) {
        try {
          const match = await this.api!.matchProjects(remote);
          for (const project of match.projects) found[project] ??= folder.uri.toString();
        } catch { /* matching is optional */ }
      }
    }
    for (const [project, folder] of Object.entries(found)) this.roots.set(project, vscode.Uri.parse(folder));
    if (Object.keys(found).length) await this.context.workspaceState.update(PROJECTS_KEY, found);
    return Object.keys(found);
  }

  /** Fetch events missed while not listening. `notify` shows toasts for new open ones. */
  private async backfill(notify: boolean): Promise<void> {
    if (!this.api) return;
    let added: ChangeEvent[] = [];
    for (const project of this.projects) {
      try {
        const { events } = await this.api.events(project, this.events.latestSeq(project));
        added = added.concat(events.filter((event) => this.events.add(event)));
      } catch (error) {
        if (error instanceof ApiError && error.status === 403) {
          vscode.window.showWarningMessage(`Developer Assistant: you no longer have access to project ${project}.`);
        }
      }
    }
    if (notify) for (const event of added) this.announce(event);
    await this.refreshDiagnostics();
    this.updateStatus();
  }

  private connect(attempt: number): void {
    if (!this.api) return;
    const controller = new AbortController();
    this.stream = controller;
    const api = this.api;
    // Some tunnels (cloudflared over HTTP/2, for example) deliver the stream's headers but hold back its
    // data. If the stream does not say "connected" in time, stop trusting it and long-poll instead.
    let opened = false;
    const watchdog = setTimeout(() => {
      if (opened || this.stream !== controller) return;
      this.stream = undefined;
      controller.abort();
      this.startLongPoll();
    }, STREAM_WATCHDOG_MS);
    api.stream(this.projects, controller.signal, (event) => void this.onPushed(event), () => {
      opened = true;
      clearTimeout(watchdog);
      this.live = true;
      attempt = 0;
      if (this.pollTimer) { clearInterval(this.pollTimer); this.pollTimer = undefined; }
      void this.backfill(true); // catch up on anything pushed while reconnecting
    }).catch(() => undefined).finally(() => {
      clearTimeout(watchdog);
      if (controller.signal.aborted || this.stream !== controller) return;
      this.live = false;
      this.updateStatus();
      // Disconnected: poll until the stream is back.
      this.pollTimer ??= setInterval(() => void this.backfill(true), POLL_MS);
      const delay = Math.min(MAX_BACKOFF_MS, 1000 * 2 ** attempt);
      setTimeout(() => { if (this.stream === controller) this.connect(attempt + 1); }, delay);
    });
  }

  /** Ask for newer events and let the server hold each request until one arrives; repeat until stopped. */
  private startLongPoll(): void {
    if (!this.api || this.longPoll) return;
    const controller = new AbortController();
    this.longPoll = controller;
    this.mode = 'longpoll';
    if (this.pollTimer) { clearInterval(this.pollTimer); this.pollTimer = undefined; }
    const api = this.api;
    void (async () => {
      let failures = 0;
      while (!controller.signal.aborted) {
        try {
          const answers = await Promise.all(this.projects.map((project) =>
            api.events(project, this.events.latestSeq(project), LONG_POLL_SECONDS, controller.signal)));
          failures = 0;
          if (!this.live) { this.live = true; this.updateStatus(); }
          for (const { events } of answers) {
            for (const event of [...events].sort((a, b) => a.seq - b.seq)) await this.onPushed(event);
          }
        } catch {
          if (controller.signal.aborted) return;
          failures += 1;
          if (this.live) { this.live = false; this.updateStatus(); }
          await new Promise((resolve) => setTimeout(resolve, Math.min(MAX_BACKOFF_MS, 2000 * 2 ** failures)));
        }
      }
    })();
  }

  private async onPushed(event: ChangeEvent): Promise<void> {
    if (!this.events.add(event)) return;
    this.announce(event);
    await this.refreshDiagnostics();
    this.updateStatus();
  }

  private updateStatus(): void {
    const open = this.events.open('risky');
    const breaking = open.filter((event) => event.max_severity === 'breaking').length;
    const icon = breaking ? '$(error)' : open.length ? '$(warning)' : '$(check)';
    const connection = !this.live ? 'Reconnecting (checking every 2 minutes)'
      : this.mode === 'longpoll' ? 'Live (long polling: this network or tunnel holds back streamed updates)' : 'Live';
    this.setStatus('ready', `${icon} API ${open.length ? `${open.length} change${open.length === 1 ? '' : 's'}` : 'OK'}`,
      `Developer Assistant — ${this.projects.join(', ')}\n${connection}`);
  }

  // ── presenting changes ──────────────────────────────────────────────────

  private announce(event: ChangeEvent): void {
    const threshold = setting<Severity>('notifyOn', 'risky');
    const severity = shownSeverity(event);
    if (event.acknowledged || !atLeast(severity, threshold)) return;
    if (event.kind === 'draft' && !setting('drafts.notify', true)) return;
    if (event.lane && !setting('branches.notify', false)) return;   // listed in the panel; not merged yet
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
      this.details.set(event.event_id, detail);
      const note = callSitesNote(detail.call_sites_from, await this.localHead(projectOf(event)));
      if (note) this.freshness.set(event.event_id, note);
      return detail;
    } catch {
      return undefined;
    }
  }

  private async refreshDiagnostics(): Promise<void> {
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
    if (!event || !this.api || !root || !event.to_version_id || !['contract', 'code'].includes(event.kind)) return;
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
          actions.push(...(meta.toVersionId ? [regenerate] : []), ...(event && canProposeContractPatch(event) ? [propose] : []),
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
