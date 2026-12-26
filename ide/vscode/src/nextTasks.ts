/** The next tasks that DIA suggests to the token's owner after a merge: what to tell, and where the link leads (no editor APIs). */

/** One row of `GET /api/ide/next-tasks`. */
export interface NextTask {
  project_id: string; next_id: string; issue_key: string; title: string; reason: string; merge: string | null; created_at: string;
}

export const NEXT_TASKS_EVERY_MS = 5 * 60_000;

const oneLine = (text: string) => text.replace(/\s+/g, ' ').trim();

export function nextTaskText(task: NextTask): string {
  return oneLine(`${task.merge ? `“${task.merge}” was merged. ` : ''}Your next task could be ${task.issue_key}: ${task.title}. ${task.reason}`);
}

/** The page where the developer takes or skips the task; an editor token can do neither. */
export function nextTaskLink(server: string, task: NextTask): string | null {
  const base = server.trim().replace(/\/+$/, '');
  return /^https?:\/\//i.test(base) ? `${base}/?tab=planning&panel=mine&project=${encodeURIComponent(task.project_id)}` : null;
}

/** Each task is told once. `known` afterwards holds the listed tasks only, so it cannot grow without end. */
export function nextTaskNews<T extends { next_id: string }>(listed: T[], known: string[]): { tell: T[]; known: string[] } {
  return { tell: listed.filter((task) => !known.includes(task.next_id)), known: listed.map((task) => task.next_id) };
}
