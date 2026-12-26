/** Shapes and texts of the Measures tab (.archcore/planning/developer-measures.spec.md). */
import { plural } from './planningView';

export interface Figures {
  finished: number; points: number | null; commits: number; agent_commits: number | null; succeeded: number; failed: number;
  failed_by: Partial<Record<'rejected' | 'reopened' | 'sent back', number>>; failed_finished_later: number; rework_share: number | null; rewritten: number; added: number;
  comments: number; threads: number; merges: number; lines: number; comments_given: number; merges_commented: number; bugs: number;
}
export interface Row { person_id: string; display: string; tasks: number; figures: Figures | null }
export interface Candidate { repository: string; sha: string; lines: number; person_id: string | null; subject: string | null; at: string | null }
export interface Decision { state: 'confirmed' | 'rejected'; repository: string | null; sha: string | null; person_id: string | null; reason: string; decided_by: string; decided_at: string }
export interface Bug { issue_key: string; title: string; fixed_at: string; fixes: { repository: string; sha: string; subject: string }[]; candidates: Candidate[]; decision: Decision | null }
export interface Settings { enabled: boolean; review: string[]; rejected: string[]; bug_types: string[]; updated_at: string | null }
export interface Measures {
  settings: Settings; statuses: { id: string; name: string; category: string }[]; types: string[]; jira: boolean; days: number; periods: number[]; running: boolean;
  people?: Row[]; bugs?: Bug[]; names?: Record<string, string>; authors?: { email: string; name: string; commits: number; state: 'matched' | 'unmatched' | 'nobody'; person_id: string | null }[];
  sources?: { source: string; label: string; since: string | null; last_done_at: string | null; last_error: string | null }[]; without_code?: string[];
}
export interface Excluded { exclusion_id: string; reason: string; actor: string; at: string }
interface Item { kind: 'task' | 'commit' | 'merge'; ref: string; excluded: Excluded | null }
export interface Behind {
  person_id: string; display: string; days: number; enough: boolean; tasks_counted: number; figures: Figures | null;
  tasks: (Item & { key: string; title: string; points: number | null; at: string; result: 'succeeded' | 'failed' | 'finished'; reason: string | null; finished_later: boolean })[];
  commits: (Item & { repository: string; sha: string; at: string; subject: string; added: number; bulk: boolean; agent: boolean | null; keys: string[]; rewritten: number })[];
  merges: (Item & { iid: number; title: string; url: string; merged_at: string; comments: number; threads: number; lines: number })[];
  bugs: Pick<Bug, 'issue_key' | 'title' | 'fixed_at' | 'decision'>[];
}

/** What a new admin most likely means: names in Jira differ, so these are only ticked, never applied unseen. */
export function suggested(found: Pick<Measures, 'statuses' | 'types' | 'settings'>): Settings {
  if (found.settings.updated_at) return { ...found.settings };
  const ids = (test: RegExp, done: boolean) => found.statuses.filter((row) => test.test(row.name) && (row.category === 'done') === done).map((row) => row.id);
  return { ...found.settings, review: ids(/review|test|qa|verif/i, false), rejected: ids(/reject|cancel|declin|won'?t/i, true), bug_types: found.types.filter((name) => /bug|defect/i.test(name)) };
}

const REASONS = ['rejected', 'reopened', 'sent back'] as const;
/** The cells of one row. Each figure stands beside the amount of work it belongs to. */
export function cells(figures: Figures): { label: string; main: string; more: string }[] {
  const failed = REASONS.filter((name) => figures.failed_by[name]).map((name) => `${figures.failed_by[name]} ${name}`).join(', ');
  return [
    { label: 'Work on the plan', main: `${figures.finished} finished`, more: [figures.points ? plural(figures.points, 'point') : '', `${plural(figures.commits, 'commit')} naming a task`, figures.agent_commits ? `${figures.agent_commits} made with a coding agent` : ''].filter(Boolean).join(' · ') },
    { label: 'Task results', main: `${figures.succeeded} succeeded, ${figures.failed} failed`, more: failed && `${failed}${figures.failed_finished_later ? `; ${figures.failed_finished_later} finished later` : ''}` },
    { label: 'Rework', main: figures.rework_share === null ? 'No lines read' : `${figures.rework_share}%`, more: figures.rework_share === null ? '' : `${figures.rewritten} of ${figures.added} lines changed again within 30 days` },
    { label: 'Review comments', main: figures.merges ? `${figures.comments} received` : 'No merges read', more: [figures.merges ? `${plural(figures.threads, 'thread')} on ${plural(figures.merges, 'merge request')}, ${figures.lines} lines` : '', `${figures.comments_given} given`].filter(Boolean).join(' · ') },
    { label: 'Bugs', main: `${figures.bugs} confirmed`, more: `beside ${plural(figures.finished, 'finished task')}` },
  ];
}
