/** Side panel: contract changes → affected operations → the calls in this workspace. */
import * as vscode from 'vscode';
import { eventContext, originLine, projectOf, shownSeverity, title, underReview, type ChangeEvent, type ChangeItem, type EventDetail,
  type ImpactCall, type ImpactEntry, type Severity } from './model';

type Node =
  | { kind: 'event'; event: ChangeEvent }
  | { kind: 'entry'; event: ChangeEvent; entry: ImpactEntry }
  | { kind: 'item'; event: ChangeEvent; item: ChangeItem }
  | { kind: 'call'; event: ChangeEvent; call: ImpactCall }
  | { kind: 'handler'; event: ChangeEvent; entry: ImpactEntry }
  | { kind: 'message'; text: string }
  | { kind: 'unreachable'; project: string }
  | { kind: 'seen'; events: ChangeEvent[] };

const ICONS: Record<Severity, vscode.ThemeIcon> = {
  breaking: new vscode.ThemeIcon('error', new vscode.ThemeColor('problemsErrorIcon.foreground')),
  risky: new vscode.ThemeIcon('warning', new vscode.ThemeColor('problemsWarningIcon.foreground')),
  safe: new vscode.ThemeIcon('pass'),
};

export interface TreeSource {
  events(): ChangeEvent[];
  detail(eventId: string): EventDetail | undefined;
  loadDetail(event: ChangeEvent): Promise<EventDetail | undefined>;
  rootFor(projectId: string): vscode.Uri | undefined;
  /** Projects whose changes could not be loaded. */
  unreachable(): string[];
}

export class ChangesTree implements vscode.TreeDataProvider<Node> {
  private readonly changed = new vscode.EventEmitter<Node | undefined>();
  readonly onDidChangeTreeData = this.changed.event;

  constructor(private readonly source: TreeSource) {}

  refresh(): void {
    this.changed.fire(undefined);
  }

  getTreeItem(node: Node): vscode.TreeItem {
    switch (node.kind) {
      case 'message':
        return new vscode.TreeItem(node.text);
      case 'unreachable': {
        const item = new vscode.TreeItem(`${node.project} can't be reached`);
        item.description = 'Click to try again';
        item.iconPath = new vscode.ThemeIcon('debug-disconnect', new vscode.ThemeColor('problemsWarningIcon.foreground'));
        item.command = { command: 'developerAssistant.refresh', title: 'Try again' };
        return item;
      }
      case 'seen': {
        const item = new vscode.TreeItem('Seen', vscode.TreeItemCollapsibleState.Collapsed);
        item.id = 'seen';
        item.description = String(node.events.length);
        item.iconPath = new vscode.ThemeIcon('eye');
        return item;
      }
      case 'event': {
        const { event } = node;
        const counts = [event.summary.breaking && `${event.summary.breaking} breaking`, event.summary.risky && `${event.summary.risky} risky`,
          event.summary.safe && `${event.summary.safe} safe`].filter(Boolean).join(' · ');
        const label = title(event, this.source.detail(event.event_id)?.contract.name);
        const item = new vscode.TreeItem(label, vscode.TreeItemCollapsibleState.Collapsed);
        const origin = originLine(event);
        item.description = [counts, origin || new Date(event.created_at).toLocaleString()]
          .filter(Boolean).join(' · ');
        const severity = shownSeverity(event);
        item.iconPath = underReview(event) ? new vscode.ThemeIcon('sync~spin')
          : event.kind === 'draft' ? new vscode.ThemeIcon('edit', new vscode.ThemeColor('problemsWarningIcon.foreground'))
          : event.lane ? new vscode.ThemeIcon('git-branch', new vscode.ThemeColor('problemsWarningIcon.foreground'))
          : severity ? ICONS[severity] : undefined;
        item.contextValue = eventContext(event);
        item.tooltip = new vscode.MarkdownString([
          event.kind === 'draft' ? '_Draft — not committed yet. It may still change before it lands._\n' : '',
          event.origin?.subject ? `“${event.origin.subject}”\n` : '',
          ...event.headline.map((row) => `- **${row.severity}** ${row.message}`)].filter(Boolean).join('\n'));
        item.id = event.event_id;
        return item;
      }
      case 'entry': {
        const { entry } = node;
        const item = new vscode.TreeItem(entry.operation,
          entry.calls.length ? vscode.TreeItemCollapsibleState.Expanded : vscode.TreeItemCollapsibleState.Collapsed);
        const elsewhere = node.event.kind === 'usage';
        item.description = entry.calls.length ? `${entry.calls.length} use${entry.calls.length === 1 ? '' : 's'}${elsewhere
          ? ` in ${node.event.consumer_project_id}` : ' here'}` : elsewhere ? '' : 'not used here';
        item.iconPath = ICONS[entry.severity];
        item.tooltip = entry.items.map((row) => `${row.severity}: ${row.message}`).join('\n');
        return item;
      }
      case 'item': {
        const item = new vscode.TreeItem(node.item.message);
        item.iconPath = ICONS[node.item.severity];
        return item;
      }
      case 'call': {
        const { call } = node;
        const item = new vscode.TreeItem(`${call.file}${call.line ? `:${call.line}` : ''}`);
        item.description = [call.symbol, call.request].filter(Boolean).join(' — ');
        item.iconPath = new vscode.ThemeIcon('go-to-file');
        const root = this.source.rootFor(call.project_id || node.event.consumer_project_id);
        if (call.project_id && call.project_id !== projectOf(node.event)) {
          item.description = [call.project_id, item.description].filter(Boolean).join(' — ');
        }
        if (root) {
          item.command = { command: 'developerAssistant.openCall', title: 'Open',
            arguments: [vscode.Uri.joinPath(root, call.file), call.line, call.request] };
        }
        return item;
      }
      case 'handler': {
        const handler = node.entry.handler!;
        const item = new vscode.TreeItem(`Handler: ${handler.file}${handler.line ? `:${handler.line}` : ''}`);
        item.iconPath = new vscode.ThemeIcon('symbol-method');
        const root = this.source.rootFor(projectOf(node.event));
        if (root) {
          item.command = { command: 'developerAssistant.openCall', title: 'Open',
            arguments: [vscode.Uri.joinPath(root, handler.file), handler.line, ''] };
        }
        return item;
      }
    }
  }

  async getChildren(node?: Node): Promise<Node[]> {
    if (!node) {
      // Empty when there is nothing to list, so VS Code shows the welcome content with its buttons.
      const events = this.source.events();
      const seen = events.filter((event) => event.acknowledged);
      return [...this.source.unreachable().map((project): Node => ({ kind: 'unreachable', project })),
        ...events.filter((event) => !event.acknowledged).map((event): Node => ({ kind: 'event', event })),
        ...(seen.length ? [{ kind: 'seen', events: seen } as Node] : [])];
    }
    if (node.kind === 'seen') return node.events.map((event): Node => ({ kind: 'event', event }));
    if (node.kind === 'event') {
      const detail = this.source.detail(node.event.event_id) ?? await this.source.loadDetail(node.event);
      if (!detail) return node.event.headline.map((item) => ({ kind: 'item', event: node.event, item }));
      const entries: Node[] = detail.entries.map((entry) => ({ kind: 'entry', event: node.event, entry }));
      const general = detail.event.items.filter((item) => !item.operation);
      return [...entries, ...general.map((item): Node => ({ kind: 'item', event: node.event, item })),
        ...detail.notes.map((text): Node => ({ kind: 'message', text }))];
    }
    if (node.kind === 'entry') {
      return [...(node.entry.handler ? [{ kind: 'handler', event: node.event, entry: node.entry } as Node] : []),
        ...node.entry.items.map((item): Node => ({ kind: 'item', event: node.event, item })),
        ...node.entry.calls.map((call): Node => ({ kind: 'call', event: node.event, call }))];
    }
    return [];
  }
}
