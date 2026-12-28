/** Shapes and wording for linked repositories: a front end and the back end it calls, in two projects. */

/** The other project's role: `provider` is called by this project, `consumer` calls it. */
import { ref } from 'vue';

/** The version of the linked repositories a chat reads, until the page is reloaded. */
export const linkedVersion = ref<'newest' | 'live'>('newest');

export type LinkRole = 'provider' | 'consumer';

export interface LinkedProject { project_id: string; role: LinkRole; matched_by: string; removable: boolean }

export type StackRole = 'frontend' | 'backend' | 'both';

export interface StackApplication {
  root: string;
  role: StackRole;
  language?: string | null;
  framework?: string | null;
  routes_reader?: string | null;
  requests_reader?: string | null;
  confidence?: number;
  reason?: string | null;
}

/** How DIA reads one repository. `unknown` has no applications, and says why. */
export interface ProjectStack {
  project_id: string;
  status: 'decided' | 'unsure' | 'unknown';
  decided_by?: 'ai' | 'operator';
  applications: StackApplication[];
  reason?: string;
  note?: string;
  readers: { routes: string[]; requests: string[] };
  folders: string[];
  can_change?: boolean;
}

export interface LinkMatches {
  available: boolean;
  reason?: string;
  /** The project whose code could not be read, when `available` is false. */
  unread_project_id?: string;
  found_by_ai?: boolean;
  requests?: number;
  unresolved_requests?: number;
  matched?: number;
  possible?: number;
  routes?: number;
  framework?: string;
}

export const linkKey = (row: Pick<LinkedProject, 'project_id' | 'role'>): string => `${row.role}:${row.project_id}`;

export const roleSentence = (row: LinkedProject): string =>
  `${row.role === 'provider' ? 'Called by this project' : 'Calls this project'} · ${row.matched_by === 'matched_by_path' ? 'linked by an operator' : 'paired by an API contract'}`;

const count = (value: number, one: string): string => `${value} ${one}${value === 1 ? '' : 's'}`;

/** What the match says about the link. Requests that could not be checked are never left out. */
export function matchSentence(matches: LinkMatches): { text: string; tone: 'ok' | 'warn' } {
  if (!matches.available) return { text: `Could not check${matches.unread_project_id ? ` (${matches.unread_project_id})` : ''}: ${matches.reason || 'the code could not be read.'}`, tone: 'warn' };
  const matched = matches.matched || 0;
  const possible = matches.possible || 0;
  const unresolved = matches.unresolved_requests || 0;
  const unread = unresolved ? ` ${count(unresolved, 'more request')} ${unresolved === 1 ? 'has' : 'have'} an address built at run time, so ${unresolved === 1 ? 'it' : 'they'} could not be checked.` : '';
  if (!matches.requests) return { text: `No request with a readable address was found in the front end.${unread}`, tone: 'warn' };
  return {
    text: `${matched} of ${count(matches.requests, 'request')} matched a back-end route${possible ? `, and ${possible} may match` : ''}.${unread}${matches.found_by_ai ? ' Part of this was found by AI, because no parser reads that stack.' : ''}`,
    tone: matched + possible > 0 ? 'ok' : 'warn',
  };
}

const ROLES: Record<StackRole, string> = { frontend: 'Front end', backend: 'Back end', both: 'Front end and back end' };

export const roleLabel = (role: StackRole): string => ROLES[role];

/** One application in words: what it is, where, and how its code is read. */
export function applicationSentence(item: StackApplication): string {
  const readers = [item.role === 'frontend' ? '' : item.routes_reader, item.role === 'backend' ? '' : item.requests_reader].filter(Boolean);
  const sure = item.confidence === undefined ? '' : ` · ${Math.round(item.confidence * 100)}% sure`;
  return `${roleLabel(item.role)}${item.framework ? ` in ${item.framework}` : ''} · ${item.root ? `folder ${item.root}` : 'whole repository'} · ${
    readers.length ? `read by the ${readers.join(' and ')} parser` : 'no parser, so AI finds its addresses'}${sure}`;
}

interface LiveVersionRow { revision_id: string; commit_sha: string | null; branch: string | null; chosen_by: string }

/** What an operator can name as live, what was named, and what it means now. */
export interface LiveOptions {
  project_id: string;
  choice: { branch: string | null; environment: string | null };
  branches: string[];
  environments: string[];
  live: LiveVersionRow | null;
  live_unknown: string | null;
  newest: LiveVersionRow | null;
  can_change?: boolean;
}

export function liveSentence(options: LiveOptions): string {
  if (!options.live) return `Live version unknown. ${options.live_unknown || ''}`.trim();
  const same = options.live.revision_id === options.newest?.revision_id;
  return `Live = ${options.live.chosen_by} (${(options.live.commit_sha || '').slice(0, 8)})${same ? ', which is also the newest' : ''}.`;
}
