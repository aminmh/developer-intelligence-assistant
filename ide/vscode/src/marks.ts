/**
 * Which lines get a warning for a set of changes, and what it says (no editor APIs).
 *
 * ide/shared/cases/marks.json holds this and the JetBrains plugin's Marks.kt to the same behavior.
 */
import { projectOf, shownSeverity, staleMockWarnings, title, underReview, type EventDetail } from './model';

export interface Mark {
  projectId: string;
  file: string;
  /** One-based, as the server reported it. */
  line: number | null;
  /** The request to look for near that line; null: the line itself is meant (a handler or a test mock). */
  request: string | null;
  /** `info`: AI review is running and may find no effect. */
  level: 'breaking' | 'risky' | 'info';
  message: string;
  eventId: string;
  /** Null for test mocks. */
  operation: string | null;
}

/**
 * When two events touch the same call, only the newer one is marked: it describes the contract the code will meet next.
 * What AI review may still withdraw comes last, so it never hides a certain change of the same call.
 */
export function marksOf(details: EventDetail[]): Mark[] {
  const marks: Mark[] = [];
  const taken = new Set<string>();
  const add = (key: string, mark: Mark) => {
    if (taken.has(`${mark.projectId}:${key}`)) return;
    taken.add(`${mark.projectId}:${key}`);
    marks.push(mark);
  };
  const sorted = [...details].sort((a, b) => Number(underReview(a.event)) - Number(underReview(b.event)) || b.event.seq - a.event.seq);
  for (const detail of sorted) {
    const { event } = detail;
    for (const entry of detail.entries) {
      if (entry.severity === 'safe') continue;
      const common = { projectId: projectOf(event), eventId: event.event_id, operation: entry.operation };
      const text = (reasons: string[]) => `${title(event, detail.contract.name)} — ${entry.operation}: ${reasons.join(' ') || 'the operation changed.'}`;
      if (event.kind === 'usage' || detail.recipient_role === 'provider') {
        // Usage events and the provider's own code changes: the provider code that answers the operation.
        if (entry.handler) add(`${entry.handler.file}:${entry.operation}:usage`, { ...common, file: entry.handler.file, line: entry.handler.line,
          request: null, level: underReview(event) ? 'info' : 'risky', message: text(entry.items.map((item) => item.message)) });
        continue;
      }
      // Drafts and changes on another branch are heads-ups, never more than risky.
      const severity = shownSeverity({ ...event, max_severity: entry.severity });
      for (const call of entry.calls) add(`${call.file}:${call.line}:${entry.operation}`, { ...common, file: call.file, line: call.line,
        request: call.request, level: underReview(event) ? 'info' : severity === 'breaking' ? 'breaking' : 'risky',
        message: text(entry.items.filter((item) => item.severity !== 'safe').map((item) => item.message)) });
    }
  }
  for (const { projectId, file, line, message, eventId } of staleMockWarnings(details)) {
    marks.push({ projectId, file, line, request: null, level: 'risky', message, eventId, operation: null });
  }
  return marks;
}
