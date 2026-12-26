/** Problems-panel warnings on the exact front-end lines that call a changed API operation. */
import * as vscode from 'vscode';
import { anchorRequest } from './anchor';
import { marksOf, type Mark } from './marks';
import type { EventDetail } from './model';

export const DIAGNOSTIC_SOURCE = 'Developer Assistant';

const LEVELS: Record<Mark['level'], vscode.DiagnosticSeverity> = { breaking: vscode.DiagnosticSeverity.Error,
  risky: vscode.DiagnosticSeverity.Warning, info: vscode.DiagnosticSeverity.Information };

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

  /** Show warnings for `details`; marks.ts decides which lines get one. */
  async render(details: EventDetail[], rootFor: (projectId: string) => vscode.Uri | undefined): Promise<void> {
    const byFile = new Map<string, { uri: vscode.Uri; diagnostics: vscode.Diagnostic[] }>();
    const byEvent = new Map(details.map((detail) => [detail.event.event_id, detail]));
    this.meta.clear();
    for (const mark of marksOf(details)) {
      const root = rootFor(mark.projectId);
      const uri = root ? await resolveFile(root, mark.file) : undefined;
      if (!uri) continue;
      const bucket = byFile.get(uri.toString()) ?? { uri, diagnostics: [] };
      bucket.diagnostics.push(await this.diagnosticFor(uri, mark, byEvent.get(mark.eventId)!));
      byFile.set(uri.toString(), bucket);
    }
    this.collection.clear();
    for (const { uri, diagnostics } of byFile.values()) this.collection.set(uri, diagnostics);
  }

  private async diagnosticFor(uri: vscode.Uri, mark: Mark, detail: EventDetail): Promise<vscode.Diagnostic> {
    const line = Math.max((mark.line ?? 1) - 1, 0);
    let range = new vscode.Range(line, 0, line, 0);
    let moved = false;
    if (mark.request !== null) {
      range = new vscode.Range(0, 0, 0, 0);                        // when the request is not found: the file's first line
      try {
        const text = new TextDecoder().decode(await vscode.workspace.fs.readFile(uri));
        const anchor = anchorRequest(text, mark.line, mark.request);
        if (anchor) {
          range = new vscode.Range(anchor.line, anchor.startColumn, anchor.line, anchor.endColumn);
          moved = !anchor.exact;
        }
      } catch { /* unreadable: keep the first line */ }
    }
    const diagnostic = new vscode.Diagnostic(range, `${mark.message}${moved ? ' (location re-found after local edits)' : ''}`, LEVELS[mark.level]);
    diagnostic.source = DIAGNOSTIC_SOURCE;
    const code = mark.operation === null ? `${mark.eventId}#mock${line}` : `${mark.eventId}#${this.meta.size}`;
    diagnostic.code = { value: code, target: vscode.Uri.parse(`command:developerAssistant.showChange?${encodeURIComponent(JSON.stringify([mark.eventId]))}`) };
    if (mark.operation === null) return diagnostic;                  // a test mock: nothing to regenerate
    // Only a committed contract version can regenerate a client; drafts and usage events cannot.
    const regenerable = (detail.event.kind === 'contract' || detail.event.kind === 'code') && detail.recipient_role !== 'provider';
    this.meta.set(code, { eventId: mark.eventId, projectId: mark.projectId, sourceId: detail.contract.source_id,
      toVersionId: regenerable ? detail.event.to_version_id : null, operation: mark.operation });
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
