/**
 * Draft early warning for back-end developers: when the contract file of a project you serve is saved
 * with uncommitted changes, the server judges it against the newest committed version (storing nothing)
 * and you see what it would break in consumer code. "Warn consumers" shares it as a draft alert.
 *
 * Spec: .archcore/frontend-assist/contract-change-notifications.spec.md (drafts)
 */
import * as vscode from 'vscode';
import type { DeveloperAssistantApi } from './api';
import { operationLine } from './anchor';
import { draftSummary, type DraftPreview } from './model';

const DEBOUNCE_MS = 1500;
export const DRAFT_SCHEME = 'devassistant-draft';

interface Target { projectId: string; sourceId: string; name: string; uri: vscode.Uri }
interface Checked { target: Target; content: string; preview: DraftPreview }

export class DraftWatcher implements vscode.Disposable {
  private targets = new Map<string, Target>();
  private readonly timers = new Map<string, NodeJS.Timeout>();
  private readonly collection = vscode.languages.createDiagnosticCollection('developerAssistantDraft');
  private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 49);
  private last: Checked | undefined;
  private notifiedHash: string | undefined;
  private readonly disposables: vscode.Disposable[];

  constructor(private readonly api: () => DeveloperAssistantApi | undefined, private readonly log: (line: string) => void) {
    this.status.command = 'developerAssistant.showDraft';
    this.disposables = [this.collection, this.status,
      vscode.workspace.onDidSaveTextDocument((document) => this.onSave(document)),
      vscode.workspace.registerTextDocumentContentProvider(DRAFT_SCHEME, { provideTextDocumentContent: () => this.markdown() })];
  }

  dispose(): void {
    for (const timer of this.timers.values()) clearTimeout(timer);
    for (const disposable of this.disposables) disposable.dispose();
  }

  /** Learn which contract files this workspace serves: repository-path sources of its projects. */
  async refresh(roots: Map<string, vscode.Uri>): Promise<void> {
    this.targets.clear();
    this.clear();
    const api = this.api();
    if (!api) return;
    for (const [projectId, root] of roots) {
      try {
        const { sources = [] } = await api.contracts(projectId);
        for (const source of sources) {
          if (source.kind !== 'repo_path' || source.project_id !== projectId || !source.config?.path) continue;
          const uri = vscode.Uri.joinPath(root, source.config.path);
          this.targets.set(uri.fsPath, { projectId, sourceId: source.source_id, name: source.name, uri });
        }
      } catch (error) {
        this.log(`Contract sources of ${projectId} are unavailable: ${error instanceof Error ? error.message : error}`);
      }
    }
  }

  private onSave(document: vscode.TextDocument): void {
    const target = this.targets.get(document.uri.fsPath);
    if (!target || !vscode.workspace.getConfiguration('developerAssistant').get<boolean>('drafts.checkOnSave', true)) return;
    clearTimeout(this.timers.get(target.uri.fsPath));
    this.timers.set(target.uri.fsPath, setTimeout(() => void this.check(target, document.getText(), false), DEBOUNCE_MS));
  }

  /** The command: check the active contract file (or the only one) now. */
  async checkActive(): Promise<void> {
    const active = vscode.window.activeTextEditor?.document;
    const target = (active && this.targets.get(active.uri.fsPath)) || (this.targets.size === 1 ? [...this.targets.values()][0] : undefined);
    if (!target) {
      void vscode.window.showInformationMessage('Developer Assistant: open the contract file of a project you serve (a repository-path contract) to check it.');
      return;
    }
    const document = await vscode.workspace.openTextDocument(target.uri);
    await this.check(target, document.getText(), true);
  }

  private async check(target: Target, content: string, interactive: boolean): Promise<void> {
    const api = this.api();
    if (!api) return;
    let preview: DraftPreview;
    try {
      preview = await api.previewDraft(target.projectId, target.sourceId, content);
    } catch (error) {
      this.log(`Draft check failed: ${error instanceof Error ? error.message : error}`);
      if (interactive) void vscode.window.showErrorMessage(`Developer Assistant: ${error instanceof Error ? error.message : error}`);
      return;
    }
    const harmful = preview.items.filter((item) => item.severity !== 'safe');
    if (preview.unchanged || !harmful.length) {
      this.clear();
      if (interactive) void vscode.window.showInformationMessage(preview.unchanged
        ? `Developer Assistant: ${target.name} matches the committed contract.`
        : `Developer Assistant: this change to ${target.name} is safe for consumers.`);
      return;
    }
    this.last = { target, content, preview };
    this.render(target, content, preview);
    if (!interactive && this.notifiedHash === preview.draft_hash) return;
    this.notifiedHash = preview.draft_hash;
    const show = preview.max_severity === 'breaking' ? vscode.window.showWarningMessage : vscode.window.showInformationMessage;
    void show(`Developer Assistant: ${draftSummary(preview, target.name)}`, 'Show impact', 'Warn consumers').then((choice) => {
      if (choice === 'Show impact') void this.showImpact();
      if (choice === 'Warn consumers') void this.share();
    });
  }

  private render(target: Target, content: string, preview: DraftPreview): void {
    const byOperation = new Map<string, string[]>();
    for (const item of preview.items) {
      if (item.severity === 'safe') continue;
      const key = item.operation || '';
      byOperation.set(key, [...(byOperation.get(key) || []), item.message]);
    }
    const calls = new Map<string, number>();
    for (const consumer of preview.consumers) for (const call of consumer.calls) calls.set(call.operation, (calls.get(call.operation) || 0) + 1);
    const diagnostics: vscode.Diagnostic[] = [];
    for (const [operation, messages] of byOperation) {
      const line = (operation ? operationLine(content, operation) : null) ?? 0;
      const used = calls.get(operation);
      const diagnostic = new vscode.Diagnostic(new vscode.Range(line, 0, line, Number.MAX_SAFE_INTEGER),
        `Uncommitted change${operation ? ` to ${operation}` : ''}: ${messages.join(' ')}${used ? ` Used by ${used} consumer call${used === 1 ? '' : 's'}.` : ''}`,
        preview.max_severity === 'breaking' && used ? vscode.DiagnosticSeverity.Warning : vscode.DiagnosticSeverity.Information);
      diagnostic.source = 'Developer Assistant (draft)';
      diagnostics.push(diagnostic);
    }
    this.collection.set(target.uri, diagnostics);
    const icon = preview.max_severity === 'breaking' ? '$(warning)' : '$(info)';
    this.status.text = `${icon} Draft affects consumers`;
    this.status.tooltip = draftSummary(preview, target.name);
    this.status.show();
  }

  private clear(): void {
    this.last = undefined;
    this.collection.clear();
    this.status.hide();
  }

  async showImpact(): Promise<void> {
    if (!this.last) return;
    const uri = vscode.Uri.parse(`${DRAFT_SCHEME}:/draft-${this.last.preview.draft_hash.slice(0, 12)}.md`);
    await vscode.commands.executeCommand('markdown.showPreview', uri);
  }

  /** Send the checked draft to consumers. */
  async share(): Promise<void> {
    const api = this.api();
    if (!this.last || !api) {
      void vscode.window.showInformationMessage('Developer Assistant: save the contract file first, so there is a checked draft to share.');
      return;
    }
    const { target, content } = this.last;
    const head = await gitHead(target.uri);
    try {
      await api.shareDraft(target.projectId, target.sourceId, content, head?.branch, head?.commit);
      void vscode.window.showInformationMessage(`Developer Assistant: consumers of ${target.name} were warned about your draft. `
        + 'It closes when the change is committed (or after 72 hours).');
    } catch (error) {
      void vscode.window.showErrorMessage(`Developer Assistant: ${error instanceof Error ? error.message : error}`);
    }
  }

  private markdown(): string {
    if (!this.last) return 'No draft has been checked.';
    const { target, preview } = this.last;
    const lines = [`# Draft: ${target.name} (not committed)`, '', draftSummary(preview, target.name), '',
      `- Severity: ${preview.max_severity} (${preview.summary.breaking} breaking, ${preview.summary.risky} risky, ${preview.summary.safe} safe)`, ''];
    for (const item of preview.items) lines.push(`- **${item.severity}** ${item.operation ? `\`${item.operation}\` ` : ''}${item.message}`);
    for (const consumer of preview.consumers) {
      lines.push('', `## ${consumer.project_id}`, '');
      if (!consumer.calls.length) lines.push(consumer.call_count === null ? '_Its code is not indexed yet._' : '_No call reaches the changed operations._');
      for (const call of consumer.calls) lines.push(`- \`${call.file}:${call.line ?? '?'}\` ${call.symbol} — \`${call.request}\` (${call.operation})`);
    }
    return lines.join('\n');
  }
}

export async function gitHead(file: vscode.Uri): Promise<{ branch?: string; commit?: string } | undefined> {
  try {
    const extension = vscode.extensions.getExtension<any>('vscode.git');
    const git = extension ? (extension.isActive ? extension.exports : await extension.activate())?.getAPI?.(1) : undefined;
    const repository = git?.repositories?.find((repo: any) => file.fsPath.startsWith(repo.rootUri.fsPath));
    const head = repository?.state?.HEAD;
    return head ? { branch: head.name, commit: head.commit } : undefined;
  } catch {
    return undefined;
  }
}
