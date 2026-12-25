/** Problems-panel warnings on the exact front-end lines that call a changed API operation. */
import * as vscode from 'vscode';
import { anchorRequest } from './anchor';
import { projectOf, shownSeverity, staleMockWarnings, title, underReview, type EventDetail, type ImpactCall, type ImpactEntry } from './model';

export const DIAGNOSTIC_SOURCE = 'Developer Assistant';

/** What a warning is about, kept per diagnostic so quick fixes can act on it. */
export interface DiagnosticMeta {
  eventId: string;
  projectId: string;
  sourceId: string;
  toVersionId: string | null;
  operation: string;
}

export class ImpactDiagnostics implements vscode.Disposable {
  private readonly collection = vscode.languages.createDiagnosticCollection('developerAssistant');
  /** Diagnostic `code.value` → what it is about (quick fixes receive copies of diagnostics, not the originals). */
  private readonly meta = new Map<string, DiagnosticMeta>();

  dispose(): void {
    this.collection.dispose();
  }

  metaFor(diagnostic: vscode.Diagnostic): DiagnosticMeta | undefined {
    const code = typeof diagnostic.code === 'object' ? diagnostic.code.value : diagnostic.code;
    return code === undefined ? undefined : this.meta.get(String(code));
  }

  clear(): void {
    this.collection.clear();
    this.meta.clear();
  }

  /**
   * Show warnings for `details`, newest event first. When two events touch the same call, only the
   * newer one is shown: it describes the contract the code will meet next.
   */
  async render(details: EventDetail[], rootFor: (projectId: string) => vscode.Uri | undefined): Promise<void> {
    const byFile = new Map<string, { uri: vscode.Uri; diagnostics: vscode.Diagnostic[] }>();
    const shown = new Set<string>();
    this.meta.clear();
    // What AI review may still withdraw comes last, so it never hides a certain change of the same call.
    const sorted = [...details].sort((a, b) =>
      Number(underReview(a.event)) - Number(underReview(b.event)) || b.event.seq - a.event.seq);
    for (const detail of sorted) {
      const root = rootFor(projectOf(detail.event));
      if (!root) continue;
      for (const entry of detail.entries) {
        if (entry.severity === 'safe') continue;
        if (detail.event.kind === 'usage' || detail.recipient_role === 'provider') {
          // Usage events and the provider's own code changes: warn on the provider code that answers the operation.
          if (!entry.handler) continue;
          const key = `${entry.handler.file}:${entry.operation}:usage`;
          const uri = shown.has(key) ? undefined : await resolveFile(root, entry.handler.file);
          if (!uri) continue;
          shown.add(key);
          const line = Math.max((entry.handler.line ?? 1) - 1, 0);
          const diagnostic = this.make(new vscode.Range(line, 0, line, 0),
            underReview(detail.event) ? vscode.DiagnosticSeverity.Information : vscode.DiagnosticSeverity.Warning,
            `${title(detail.event, detail.contract.name)} — ${entry.operation}: ${entry.items.map((item) => item.message).join(' ')}`,
            detail, entry);
          const bucket = byFile.get(uri.toString()) ?? { uri, diagnostics: [] };
          bucket.diagnostics.push(diagnostic);
          byFile.set(uri.toString(), bucket);
          continue;
        }
        for (const call of entry.calls) {
          const key = `${call.file}:${call.line}:${entry.operation}`;
          if (shown.has(key)) continue;
          const uri = await resolveFile(root, call.file);
          if (!uri) continue;
          shown.add(key);
          const diagnostic = await this.diagnosticFor(uri, call, entry, detail);
          const bucket = byFile.get(uri.toString()) ?? { uri, diagnostics: [] };
          bucket.diagnostics.push(diagnostic);
          byFile.set(uri.toString(), bucket);
        }
      }
    }
    // Test mocks the new contract no longer agrees with: a warning on the mock's line.
    for (const warning of staleMockWarnings(sorted)) {
      const root = rootFor(warning.projectId);
      const uri = root ? await resolveFile(root, warning.file) : undefined;
      if (!uri) continue;
      const line = Math.max(warning.line - 1, 0);
      const diagnostic = new vscode.Diagnostic(new vscode.Range(line, 0, line, 0), warning.message, vscode.DiagnosticSeverity.Warning);
      diagnostic.source = DIAGNOSTIC_SOURCE;
      diagnostic.code = { value: `${warning.eventId}#mock${line}`, target: vscode.Uri.parse(
        `command:developerAssistant.showChange?${encodeURIComponent(JSON.stringify([warning.eventId]))}`) };
      const bucket = byFile.get(uri.toString()) ?? { uri, diagnostics: [] };
      bucket.diagnostics.push(diagnostic);
      byFile.set(uri.toString(), bucket);
    }
    this.collection.clear();
    for (const { uri, diagnostics } of byFile.values()) this.collection.set(uri, diagnostics);
  }

  private async diagnosticFor(uri: vscode.Uri, call: ImpactCall, entry: ImpactEntry, detail: EventDetail): Promise<vscode.Diagnostic> {
    let range = new vscode.Range(0, 0, 0, 0);
    let moved = false;
    try {
      const text = new TextDecoder().decode(await vscode.workspace.fs.readFile(uri));
      const anchor = anchorRequest(text, call.line, call.request);
      if (anchor) {
        range = new vscode.Range(anchor.line, anchor.startColumn, anchor.line, anchor.endColumn);
        moved = !anchor.exact;
      }
    } catch { /* unreadable: keep the first line */ }
    const reasons = entry.items.filter((item) => item.severity !== 'safe').map((item) => item.message);
    const message = `${title(detail.event, detail.contract.name)} — ${entry.operation}: ${reasons.join(' ') || 'the operation changed.'}`
      + (moved ? ' (location re-found after local edits)' : '');
    // A draft is a heads-up: never an error, since it may change before it is committed.
    const severity = detail.event.kind === 'draft' ? shownSeverity({ kind: 'draft', max_severity: entry.severity }) : entry.severity;
    return this.make(range, underReview(detail.event) ? vscode.DiagnosticSeverity.Information
      : severity === 'breaking' ? vscode.DiagnosticSeverity.Error : vscode.DiagnosticSeverity.Warning,
      message, detail, entry);
  }

  private make(range: vscode.Range, severity: vscode.DiagnosticSeverity, message: string, detail: EventDetail,
               entry: ImpactEntry): vscode.Diagnostic {
    const diagnostic = new vscode.Diagnostic(range, message, severity);
    diagnostic.source = DIAGNOSTIC_SOURCE;
    const code = `${detail.event.event_id}#${this.meta.size}`;
    diagnostic.code = { value: code, target: vscode.Uri.parse(`command:developerAssistant.showChange?${encodeURIComponent(JSON.stringify([detail.event.event_id]))}`) };
    // Only a committed contract version can regenerate a client; drafts and usage events cannot.
    const regenerable = (detail.event.kind === 'contract' || detail.event.kind === 'code') && detail.recipient_role !== 'provider';
    this.meta.set(code, { eventId: detail.event.event_id, projectId: projectOf(detail.event),
      sourceId: detail.contract.source_id, toVersionId: regenerable ? detail.event.to_version_id : null,
      operation: entry.operation });
    return diagnostic;
  }
}

/** The workspace file for a project-relative path; falls back to a search when the app sits in a subfolder. */
async function resolveFile(root: vscode.Uri, relative: string): Promise<vscode.Uri | undefined> {
  const direct = vscode.Uri.joinPath(root, relative);
  try {
    await vscode.workspace.fs.stat(direct);
    return direct;
  } catch { /* not at the root */ }
  const pattern = new vscode.RelativePattern(root, `**/${relative}`);
  const [found] = await vscode.workspace.findFiles(pattern, '**/node_modules/**', 1);
  return found;
}
