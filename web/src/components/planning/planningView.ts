/** Types and words of the Planning page (.archcore/planning/planning.spec.md). Nothing here is reactive. */
export type Role = 'viewer' | 'operator' | 'admin';
export interface Item {
  item_id?: string; title: string; detail: string; status: string; owner: string; goal: string; goal_id?: string | null; section: string; reference: string;
  start_on: string | null; due_on: string | null; size: string | null; priority: string | null; jira_key: string | null; from_model?: boolean;
}
export interface Roadmap { roadmap_id: string; name: string; filename: string; version: number; imported_by: string; imported_at: string; items: Item[] }
export interface Goal { goal_id: string; kind: 'goal' | 'constraint'; title: string; detail: string; importance: string }
export interface Wish {
  request_id: string; title: string; detail: string; status: string; goal_id: string | null; due_on: string | null; size: string | null; priority: string | null;
  jira_key: string | null; created_by: string; created_at: string;
}
export interface Capacity { capacity_id: string; label: string; days: number; starts_on: string; ends_on: string }
export interface Part { part: string; points: number; reason: string }
export interface Row {
  id: string; source: 'roadmap' | 'jira' | 'request' | 'evidence'; origin: string; title: string; detail: string; owner: string; score: number; parts: Part[];
  due_on: string | null; size: string | null; jira_key: string | null; jira_url: string | null; waits: string | null; fit: 'fits' | 'over' | 'unknown' | null;
  merged: { id: string; source: string; title: string }[]; computed_position: number; moved?: boolean;
  decision: { action: string; reason: string; actor: string; at: string } | null; note: { why: string; risks: string[]; missing: string[] } | null;
}
export interface Suggestion { suggestion_id: string; kind: 'goal' | 'duplicate'; title: string; target_title: string; why: string }
export interface Coverage { evidence: { status: 'ok' | 'off' | 'unavailable'; count?: number; unavailable?: string[]; reason?: string };
  jira?: { status: 'ok' | 'off' | 'unavailable'; reason?: string; last_sync_at?: string | null; left_out?: number } }
export interface Jira {
  base_url: string; username: string; project_keys: string[]; last_sync_at: string | null; last_error: string | null; left_out: number; issues: number; syncing: boolean;
  links: { link_id: string; kind: string; label: string; url: string; error: string | null; issues: number }[];
}
export interface Recommendation {
  recommendation_id: string; version: number; created_at: string; created_by: string; model: string | null; model_note: string | null; summary: string; rows: Row[];
  total: number; capacity_days: number | null; coverage: Coverage; inputs_changed: boolean; suggestions: Suggestion[];
  rejected_rows: { id: string; title: string; reason: string; actor: string; at: string }[];
}
export interface Overview {
  role: Role; jira: Jira | null; model: { consent: boolean; configured: boolean }; roadmaps: Roadmap[]; goals: Goal[]; requests: Wish[]; capacity: Capacity[];
  recommendation: Recommendation | null; running: boolean; failed: string | null;
}
export interface Changes { added: string[]; removed: string[]; changed: { title: string; fields: Record<string, [string | null, string | null]> }[] }
export interface Preview {
  filename: string; items: Item[]; warnings: string[]; sheets: string[]; sheet: string; columns: { index: number; name: string; field: string | null; sample: string }[];
  has_text: boolean; model_blocked: string | null; version: number; changes: Changes | null; new_goals: string[];
}
export interface Decision { decision_id: number; version: number | null; title: string; action: string; reason: string; actor: string; at: string; inputs_hash: string }

export const FILE_TYPES = '.xlsx,.csv,.docx,.md,.txt,.pdf';
export const MAX_FILE_BYTES = 20 * 1024 * 1024;
export const STALE_DAYS = 7;
export const SOURCES: Record<string, string> = { roadmap: 'Roadmap', jira: 'Jira', request: 'Request', evidence: 'Problem DIA found' };
export const STATUSES: Record<string, string> = { todo: 'To do', in_progress: 'In progress', blocked: 'Blocked', done: 'Done', dropped: 'Dropped' };
export const PRIORITIES: Record<string, string> = { highest: 'Highest', high: 'High', medium: 'Medium', low: 'Low' };
export const PARTS: Record<string, string> = { goals: 'Goals', date: 'Due date', priority: 'Priority', evidence: 'Problems found', size: 'Size' };
export const ACTIONS: Record<string, string> = { accept: 'Accepted', reject: 'Rejected', move: 'Moved', reopen: 'Reopened' };
export const FIELDS: Record<string, string> = {
  title: 'Title', detail: 'Description', status: 'Status', owner: 'Owner', goal: 'Goal', start_on: 'Start date', due_on: 'Due date', size: 'Size', priority: 'Priority',
  jira_key: 'Jira key', reference: 'Reference' };

export const day = (value: string | null | undefined) => (value ? value.slice(0, 10) : '');
/** Date and time in the reader's own time zone. */
export const when = (value: string | null | undefined) => (value ? new Date(value).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : 'never');
export const plural = (count: number, one: string, many = `${one}s`) => `${count.toLocaleString('en-US')} ${count === 1 ? one : many}`;
export const canOperate = (role: Role) => role !== 'viewer';

/** Why the list may no longer be right, or ''. */
export function staleSentence(found: Recommendation, now = Date.now()): string {
  if (found.inputs_changed) return 'The roadmap, goals, requests or capacity changed after this list was made. Make a new one to include that.';
  const age = Math.floor((now - Date.parse(found.created_at)) / 86_400_000);
  return age > STALE_DAYS ? `This list is ${age} days old, so due dates and problems may have changed. Make a new one.` : '';
}

/** What the list could not see, said plainly; empty when nothing is missing. */
export function coverageSentences({ evidence, jira }: Coverage): string[] {
  const other = jira?.status === 'unavailable' ? [`Jira was not up to date: ${jira.reason}${jira.last_sync_at ? ` Its last sync was ${when(jira.last_sync_at)}.` : ''}`] : [];
  if (evidence.status !== 'ok') return [`Problems DIA found are not on the list. ${evidence.reason ?? ''}`.trim(), ...other];
  return [...(evidence.unavailable ?? []).map((reason) => `Not read: ${reason}`), ...other];
}

export function fitSentence(row: Row, capacityDays: number | null): string {
  if (capacityDays === null || !row.fit) return '';
  return { fits: 'Fits in the next two weeks', over: 'Does not fit in the next two weeks', unknown: 'Size in days unknown' }[row.fit];
}

export function changesSentence(changes: Changes): string {
  const { added, changed, removed } = changes;
  return added.length + changed.length + removed.length
    ? `${added.length} added, ${changed.length} changed, ${removed.length} removed.` : 'Nothing differs from the stored version.';
}

/** The column of each field, after a person picked another field for one column. A field has one column at most. */
export function remap(columns: Preview['columns'], index: number, field: string): Record<string, number> {
  const mapping: Record<string, number> = {};
  for (const column of columns) if (column.field && column.field !== field && column.index !== index) mapping[column.field] = column.index;
  if (field) mapping[field] = index;
  return mapping;
}

export type Call = <T = any>(path: string, method?: string, body?: unknown, headers?: Record<string, string>) => Promise<T>;

export const messageOf = (cause: any): string => (typeof cause?.message === 'string' && cause.message ? cause.message : 'Something went wrong. Try again.');
