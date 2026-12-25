/** Shapes the Developer Assistant server sends, and the in-memory event list (no editor APIs). */

export type Severity = 'breaking' | 'risky' | 'safe';

export interface ChangeItem {
  severity: Severity;
  code: string;
  operation: string | null;
  pointer: string;
  message: string;
}

/** Who caused an event: the commit's author, branch and time, or a draft's author. Email is never pushed. */
export interface Origin {
  author?: string;
  committer?: string;
  branch?: string;
  commit_sha?: string;
  committed_at?: string;
  subject?: string;
  pushed_by?: string;
  project_id?: string;
  draft?: boolean;
}

/**
 * - contract / code / draft: something on the provider side changed (draft: not committed yet); sent to consumers.
 * - usage: a consumer's use of the API changed; sent to the contract's providers.
 */
export type EventKind = 'contract' | 'code' | 'usage' | 'draft';

/** One change event as listed or pushed: the most severe items only (`headline`). */
export interface ChangeEvent {
  seq: number;
  event_id: string;
  source_id: string;
  provider_project_id: string;
  /** For usage events, the consumer that moved; otherwise the receiving project. */
  consumer_project_id: string;
  /** The project this listing or push is for (older servers leave it out: then it is `consumer_project_id`). */
  recipient_project_id?: string;
  /** Whether that project receives it as the contract's consumer, or its provider (whose code moved). */
  recipient_role?: 'consumer' | 'provider';
  origin?: Origin | null;
  state?: string | null;
  /** Set when the change was made on a branch other than the one the contract tracks (not merged yet). */
  lane?: string | null;
  kind: EventKind;
  from_version_id: string | null;
  to_version_id: string | null;
  from_revision_id: string | null;
  to_revision_id: string | null;
  max_severity: Severity | null;
  summary: Record<Severity, number>;
  headline: ChangeItem[];
  created_at: string;
  acknowledged?: boolean;
  item_count?: number;
  /** AI review of a back-end code change: running, ended, or ended without finding an effect. Unset: none was needed. */
  review?: 'pending' | 'done' | 'cleared' | null;
}

/** A request in consumer code. `project_id` is set when it lives in another project (usage events). */
export interface ImpactCall { file: string; line: number | null; symbol: string; request: string; project_id?: string }

export interface ImpactEntry {
  operation: string;
  change: string;
  severity: Severity;
  items: ChangeItem[];
  calls: ImpactCall[];
  components: Array<{ id: string; name: string; file: string }>;
  routes: string[];
  /** Usage events: the provider file whose code answers the operation. */
  handler?: { file: string; line: number | null } | null;
}

/** The consumer revision a detail's call sites were read from. */
export interface CallSitesFrom { revision_id: string; commit_sha?: string | null; branch?: string | null; indexed_at?: string | null }

export interface EventDetail {
  event: ChangeEvent & { items: ChangeItem[] };
  call_sites_from?: CallSitesFrom | null;
  consumer_project_id: string;
  recipient_project_id?: string;
  recipient_role?: 'consumer' | 'provider';
  attachment_id: string | null;
  contract: { source_id: string; name: string; project_id: string };
  revision_id: string | null;
  entries: ImpactEntry[];
  notes: string[];
  /** Test mocks of the consumer that the new contract version no longer agrees with (agent-written-test-checks clause 37). */
  stale_mocks?: StaleMock[];
}

export interface StaleMock {
  file: string;
  test: string;
  line: number;
  operation: string;
  fields: string[];
  problem: string;
}

/** One Problems-panel warning per stale mock line, newest event first; a line warned by a newer event is skipped. */
export function staleMockWarnings(details: EventDetail[]): Array<{ projectId: string; file: string; line: number; message: string; eventId: string }> {
  const seen = new Set<string>();
  const out: Array<{ projectId: string; file: string; line: number; message: string; eventId: string }> = [];
  for (const detail of [...details].sort((a, b) => b.event.seq - a.event.seq)) {
    if (detail.event.kind !== 'contract') continue;
    for (const mock of detail.stale_mocks ?? []) {
      const key = `${mock.file}:${mock.line}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const fields = mock.fields.length ? ` (${mock.fields.join(', ')})` : '';
      out.push({ projectId: projectOf(detail.event), file: mock.file, line: mock.line, eventId: detail.event.event_id,
        message: `This mock of ${mock.operation} no longer matches ${detail.contract.name}${fields}: ${mock.problem}. `
          + `Test "${mock.test}" may pass while the real API differs.` });
    }
  }
  return out;
}

/** A contract draft judged before it is committed (nothing is stored until it is shared). */
export interface DraftPreview {
  source_id: string;
  base_version_id: string;
  draft_hash: string;
  unchanged: boolean;
  max_severity: Severity | null;
  summary: Record<Severity, number>;
  items: ChangeItem[];
  consumers: Array<{ project_id: string; call_count: number | null; calls: Array<ImpactCall & { operation: string }> }>;
}

const RANK: Record<Severity, number> = { breaking: 0, risky: 1, safe: 2 };

/** The project an event was listed or pushed for. */
export function projectOf(event: Pick<ChangeEvent, 'recipient_project_id' | 'consumer_project_id'>): string {
  return event.recipient_project_id || event.consumer_project_id;
}

/** The severity to show: drafts and changes on another branch are heads-ups, never more than risky. */
export function shownSeverity(event: Pick<ChangeEvent, 'kind' | 'max_severity'> & { lane?: string | null }): Severity | null {
  return (event.kind === 'draft' || event.lane) && event.max_severity === 'breaking' ? 'risky' : event.max_severity;
}

/**
 * Whether an event is only a possibility so far: AI review of the back-end code is running and may find no effect.
 * It is shown, but never announced or counted. A breaking change needs no model, so it does not wait.
 */
export function underReview(event: Pick<ChangeEvent, 'review' | 'max_severity'>): boolean {
  return event.review === 'pending' && event.max_severity !== 'breaking';
}

/** What kind of change it was, in a few words. */
export function title(event: ChangeEvent, contractName?: string): string {
  const base = `${baseTitle(event, contractName)}${underReview(event) ? ' (AI review running)' : ''}`;
  return event.lane ? `${base} on branch ${event.lane} (not merged)` : base;
}

function baseTitle(event: ChangeEvent, contractName?: string): string {
  const name = contractName || 'An API contract';
  switch (event.kind) {
    case 'code': return event.recipient_role === 'provider'
      ? `Your code changed; ${contractName || 'the contract'} was not updated` : 'Back-end code changed';
    case 'draft': return `Draft: ${name} (not committed)`;
    case 'usage': return `${event.consumer_project_id} changed how it uses ${contractName || 'the API'}`;
    default: return `${name} changed`;
  }
}

/** "by Amin · release.5.6.0 · a81f12c · 29 Nov 14:45"; empty when the server said nothing about it. */
export function originLine(event: ChangeEvent, locale?: string): string {
  const origin = event.origin;
  if (!origin) return '';
  const who = origin.author || origin.pushed_by;
  const when = origin.committed_at || (origin.draft ? event.created_at : undefined);
  const parts = [
    who && `by ${who}${origin.pushed_by && origin.pushed_by !== who ? ` (pushed by ${origin.pushed_by})` : ''}`,
    origin.branch,
    origin.commit_sha && origin.commit_sha.slice(0, 7),
    when && new Date(when).toLocaleString(locale, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }),
  ];
  return parts.filter(Boolean).join(' · ');
}

export function atLeast(severity: Severity | null | undefined, threshold: Severity): boolean {
  return severity != null && RANK[severity] <= RANK[threshold];
}

/** What an arriving event did to the list; `same` when the extension already had it. */
export type Arrival = 'new' | 'updated' | 'removed' | 'same';

/**
 * The events the extension knows about, per consumer project. Events arrive from three places
 * (initial backfill, the live stream, polling after a disconnect) and may repeat; `add` keeps one
 * copy of each, the one with the highest `seq`: an event gets a new `seq` when its AI review ends.
 */
export class EventList {
  private readonly byId = new Map<string, ChangeEvent>();
  /** Events whose review found nothing, by the `seq` they were withdrawn at: an older copy may still arrive. */
  private readonly withdrawn = new Map<string, number>();

  add(event: ChangeEvent): Arrival {
    const known = this.byId.get(event.event_id);
    if (event.seq < Math.max(known?.seq ?? 0, this.withdrawn.get(event.event_id) ?? 0)) return 'same';
    if (event.review === 'cleared') {
      this.withdrawn.set(event.event_id, event.seq);
      return this.byId.delete(event.event_id) ? 'removed' : 'same';
    }
    this.byId.set(event.event_id, { ...known, ...event, acknowledged: event.acknowledged ?? known?.acknowledged ?? false });
    return !known ? 'new' : event.seq > known.seq ? 'updated' : 'same';
  }

  acknowledge(eventId: string): void {
    const event = this.byId.get(eventId);
    if (event) event.acknowledged = true;
  }

  get(eventId: string): ChangeEvent | undefined {
    return this.byId.get(eventId);
  }

  /** Newest first. */
  all(): ChangeEvent[] {
    return [...this.byId.values()].sort((a, b) => b.seq - a.seq);
  }

  /** Unacknowledged events at or above `threshold`, newest first. */
  open(threshold: Severity): ChangeEvent[] {
    return this.all().filter((event) => !event.acknowledged && atLeast(shownSeverity(event), threshold));
  }

  /** The open events that are certain enough to count and announce. */
  confirmed(threshold: Severity): ChangeEvent[] {
    return this.open(threshold).filter((event) => !underReview(event));
  }

  clear(): void {
    this.byId.clear();
    this.withdrawn.clear();
  }
}

/**
 * One line for a notification:
 * "Pets API changed (by Amin on main): Response property tag was removed. (+2 more)".
 */
export function describe(event: ChangeEvent, contractName?: string): string {
  const first = event.headline[0];
  const who = event.origin?.author || event.origin?.pushed_by;
  const what = `${title(event, contractName)}${who ? ` (by ${who}${event.origin?.branch ? ` on ${event.origin.branch}` : ''})` : ''}`;
  if (!first) return `${what}.`;
  const more = Math.max(0, (event.summary.breaking || 0) + (event.summary.risky || 0) - 1);
  return `${what}: ${first.message}${more ? ` (+${more} more)` : ''}`;
}

/** One sentence for the author: "Your uncommitted change to Pets API breaks 3 calls in web." */
export function draftSummary(preview: DraftPreview, name: string): string {
  const harmful = (preview.summary.breaking || 0) + (preview.summary.risky || 0);
  const calls = preview.consumers.filter((row) => row.call_count);
  const where = calls.length
    ? ` affects ${calls.map((row) => `${row.call_count} call${row.call_count === 1 ? '' : 's'} in ${row.project_id}`).join(', ')}`
    : preview.consumers.length ? ` touches ${harmful} operation change${harmful === 1 ? '' : 's'} (no matching calls found in ${preview.consumers.map((row) => row.project_id).join(', ')})`
      : ` has ${harmful} breaking or risky change${harmful === 1 ? '' : 's'} (no project follows this contract yet)`;
  return `Your uncommitted change to ${name}${where}.`;
}

/** An AI-proposed OpenAPI fragment for operations whose code changed (never applied automatically). */
export interface ContractPatch { event_id: string; operations: string[]; patch_yaml: string; explanation: string; note: string }

/** Whether the developer can ask for a contract update proposal for this event. */
export function canProposeContractPatch(event: Pick<ChangeEvent, 'kind' | 'recipient_role'>): boolean {
  return event.kind === 'code' && event.recipient_role === 'provider';
}

/** Whether typed client code can be generated from this event: only these kinds name a contract version. */
export function canRegenerate(event: Pick<ChangeEvent, 'kind' | 'to_version_id'>): boolean {
  return Boolean(event.to_version_id) && (event.kind === 'contract' || event.kind === 'code');
}

/** The commands that work for an event, by their name after `developerAssistant.`. */
export function commandsFor(event: ChangeEvent): string[] {
  return ['showChange', ...(event.acknowledged ? [] : ['acknowledge']), ...(canRegenerate(event) ? ['regenerateClient'] : []),
    ...(canProposeContractPatch(event) ? ['proposeContractPatch'] : [])];
}

/** The panel's `viewItem` for an event: its menu entries in package.json look for `;<command>;`. */
export function eventContext(event: ChangeEvent): string {
  return `event;${commandsFor(event).join(';')};`;
}

/** Status bar text and tooltip. Projects that cannot be reached are named; the others stay connected. */
export function statusLines(state: { open: ChangeEvent[]; reviewing: number; projects: string[]; live: boolean; mode: 'stream' | 'longpoll';
  unreachable: string[]; forbidden: string[] }): { text: string; tooltip: string } {
  const { open, unreachable, forbidden } = state;
  const icon = open.some((event) => shownSeverity(event) === 'breaking') ? '$(error)' : open.length ? '$(warning)' : '$(check)';
  const changes = open.length ? `${open.length} change${open.length === 1 ? '' : 's'}` : 'OK';
  const missing = unreachable.length ? ` · ${unreachable.join(', ')} unreachable` : '';
  const reached = state.projects.filter((project) => !unreachable.includes(project) && !forbidden.includes(project));
  const connection = !state.live ? 'Reconnecting (checking every 2 minutes)'
    : state.mode === 'longpoll' ? 'Live (long polling: this network or tunnel holds back streamed updates)' : 'Live';
  return { text: `${icon} API ${changes}${missing}`, tooltip: ['Developer Assistant',
    ...(state.reviewing ? [`AI review running for ${state.reviewing} more change${state.reviewing === 1 ? '' : 's'}`] : []),
    ...(reached.length ? [`${reached.join(', ')}: ${connection}`] : []),
    ...(unreachable.length ? [`${unreachable.join(', ')}: could not be reached, trying again automatically`] : []),
    ...(forbidden.length ? [`${forbidden.join(', ')}: you no longer have access`] : [])].join('\n') };
}

/**
 * A note when the call sites come from another commit than the developer's checkout: lines are re-found in the
 * local files, but calls added since that commit are not checked. Undefined when they match or nothing is known.
 */
export function callSitesNote(from: CallSitesFrom | null | undefined, localHead: string | undefined): string | undefined {
  const indexed = from?.commit_sha;
  if (!indexed || !localHead || indexed === localHead) return undefined;
  const when = from?.indexed_at ? `, indexed ${from.indexed_at.replace(' ', 'T').slice(0, 16).replace('T', ' ')}` : '';
  return `Call sites come from commit ${indexed.slice(0, 7)}${from?.branch ? ` on ${from.branch}` : ''}${when}; `
    + `your checkout is at ${localHead.slice(0, 7)}. Lines are re-found in your files, but calls added since then are not checked.`;
}

/** What the extension records next to client code it generated, to tell later whether it fell behind. */
export interface ClientManifest { source_id: string; version_id: string; target: string; generated_at: string }

export const CLIENT_MANIFEST = '.developer-assistant.json';

/** True when generated client code was made from another version than the one the project now follows. */
export function clientIsBehind(manifest: ClientManifest | undefined, followedVersionId: string | null | undefined): boolean {
  return Boolean(manifest && followedVersionId && manifest.version_id !== followedVersionId);
}

/** Whether a path stays in the folder it is relative to. The paths of generated files come from the server. */
export function staysInside(path: string): boolean {
  return Boolean(path.trim()) && !/[\\:\0]/.test(path)
    && path.split('/').every((part) => part && part !== '.' && part !== '..' && part.toLowerCase() !== '.git');
}

/** A Git remote without the user name and password that some checkouts keep in it. */
export function withoutCredentials(remote: string): string {
  return remote.replace(/^(https?:\/\/)[^/@]*@/i, '$1');
}
