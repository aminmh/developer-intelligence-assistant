/**
 * The linked front ends that call a back-end route, as the web server lets one user see them, and how to say it.
 * "Could not check" is never "not used". Spec: .archcore/linked-repositories/linked-repositories.spec.md
 */
export type CallerWhen = 'now' | 'next_release' | 'live_unknown';
export type RouteStatus = 'called' | 'none' | 'unchecked';

export interface RouteCaller {
  project_id: string;
  route: string;
  request: string;
  when: CallerWhen;
  gone_in_newest: boolean;
  possible: boolean;
  found_by?: 'parser' | 'ai' | null;
  files: Array<{ file: string; line: number | null }>;
  components: Array<{ name: string; file: string; through_imports?: boolean }>;
  screens: Array<{ path: string; app: string | null }>;
}

interface Version { revision_id: string; commit_sha: string | null; branch: string | null; chosen_by: string }

export interface FrontEnd {
  project_id: string;
  checked: boolean;
  reason: string | null;
  live?: Version | null;
  live_unknown?: string | null;
  newest?: Version | null;
  unresolved_requests?: number;
}

export interface RouteCallers {
  project_id: string;
  /** Linked front ends this user cannot open. */
  hidden: number;
  front_ends: FrontEnd[];
  routes: Array<{ route: string; status: RouteStatus; callers: RouteCaller[] }>;
  notes: string[];
}

export const CALLER_LABEL: Record<CallerWhen, string> = {
  now: 'Breaks users now', next_release: 'Breaks at the next release', live_unknown: 'Called by the newest front end; the live version is unknown',
};

const short = (sha: string | null | undefined) => (sha || '').slice(0, 8);

function note(end: FrontEnd): string[] {
  if (!end.checked && !end.newest) return [`${end.project_id} could not be checked. ${end.reason || ''}`.trim()];
  const live = end.live ? `live = ${end.live.chosen_by}${end.live.commit_sha ? ` (${short(end.live.commit_sha)})` : ''}` : `live is unknown: ${end.live_unknown || 'it was not chosen.'}`;
  const newest = end.checked ? `newest = ${short(end.newest?.commit_sha) || 'newest indexed revision'}` : end.reason || 'its newest code could not be read.';
  const unread = end.unresolved_requests ? ` ${end.unresolved_requests} of its requests build their address at run time and could not be checked.` : '';
  return [`${end.project_id}: ${live}${live.endsWith('.') ? '' : ';'} ${newest}${newest.endsWith('.') ? '' : '.'}${unread}`];
}

/** Python's answer without the front ends `canRead` refuses, and one status per route. */
export function readableCallers(body: any, canRead: (projectId: string) => boolean): RouteCallers {
  const all: any[] = Array.isArray(body?.front_ends) ? body.front_ends : [];
  const readable = all.filter((end) => canRead(String(end.project_id)));
  const hidden = all.length - readable.length;
  const callers: RouteCaller[] = readable.flatMap((end) => (end.callers || []).map((caller: any) => ({ ...caller, project_id: end.project_id })));
  const cut = readable.some((end) => (end.callers_total || 0) > (end.callers || []).length);
  const complete = !hidden && !cut && readable.every((end) => end.checked);
  return {
    project_id: String(body?.project_id || ''), hidden,
    front_ends: readable.map(({ callers: _callers, ...end }) => end),
    routes: (Array.isArray(body?.routes) ? body.routes : []).map((route: string) => {
      const found = callers.filter((caller) => caller.route === route);
      return { route, status: found.length ? 'called' : complete ? 'none' : 'unchecked', callers: found };
    }),
    notes: [...readable.flatMap(note), ...(cut ? ['Only the first 100 callers of a front end are listed.'] : []),
      ...(hidden ? [`${hidden} linked front ${hidden === 1 ? 'end was' : 'ends were'} not checked, because you cannot open ${hidden === 1 ? 'it' : 'them'}.`] : [])],
  };
}

/** What the Routes tab says about one route. */
export function callersOf(result: RouteCallers, route: { method: string; path: string }): { status: RouteStatus; callers: RouteCaller[]; text: string; tone: 'bad' | 'warn' | 'none' } {
  const found = result.routes.find((row) => row.route === `${(route.method || 'ANY').toUpperCase()} ${route.path}`);
  if (!found || found.status === 'unchecked') return { status: 'unchecked', callers: [], text: 'Could not check', tone: 'warn' };
  if (found.status === 'none') return { status: 'none', callers: [], text: 'No caller found', tone: 'none' };
  const live = found.callers.filter((caller) => caller.when === 'now');
  if (live.length) {
    const first = live.every((caller) => caller.gone_in_newest);
    return { ...found, text: first ? `${CALLER_LABEL.now}. The newest front end no longer calls it, so release that first.` : CALLER_LABEL.now, tone: 'bad' };
  }
  const next = found.callers.some((caller) => caller.when === 'next_release');
  return { ...found, text: CALLER_LABEL[next ? 'next_release' : 'live_unknown'], tone: 'warn' };
}
