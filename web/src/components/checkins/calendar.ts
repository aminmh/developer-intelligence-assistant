/**
 * Calendar arithmetic for check-ins (plan T8, .archcore/check-in-calendar/check-in-calendar-mvp.plan.md).
 *
 * Due dates are the end of a UTC day (.archcore/check-in-calendar/check-in-lifecycle.spec.md, severity
 * table), so days here are UTC days and weeks start on Monday. Only check-ins someone still has to
 * act on (open, in progress) can be overdue.
 */
export type CheckInStatus = 'open' | 'in_progress' | 'awaiting_verification' | 'resolved' | 'snoozed' | 'dismissed';
export type Severity = 'critical' | 'high' | 'medium' | 'low';

export type CheckInItem = {
  id: string;
  title: string;
  status: CheckInStatus | string;
  severity: Severity | string;
  due_at: string | null;
  [key: string]: unknown;
};

export type CalendarDay<T extends CheckInItem = CheckInItem> = { key: string; today: boolean; items: T[] };
export type CalendarWeek<T extends CheckInItem = CheckInItem> = { days: CalendarDay<T>[]; overdue: T[]; undated: T[] };

const ACTIONABLE = new Set(['open', 'in_progress']);
const SEVERITY_RANK: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
const DAY_MS = 86_400_000;

/** The UTC calendar day (YYYY-MM-DD) of an ISO time or Date. */
export function dayKey(value: string | Date): string {
  return new Date(value).toISOString().slice(0, 10);
}

export function isOverdue(item: CheckInItem, now: Date = new Date()): boolean {
  return Boolean(item.due_at) && ACTIONABLE.has(item.status) && new Date(item.due_at as string).getTime() < now.getTime();
}

/** The seven UTC days, Monday first, of the week holding ``anchor``. */
export function weekDays(anchor: Date): string[] {
  const start = Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth(), anchor.getUTCDate());
  const monday = start - ((new Date(start).getUTCDay() + 6) % 7) * DAY_MS;
  return Array.from({ length: 7 }, (_, index) => dayKey(new Date(monday + index * DAY_MS)));
}

const byDueThenSeverity = (a: CheckInItem, b: CheckInItem) =>
  (a.due_at ?? '').localeCompare(b.due_at ?? '')
  || (SEVERITY_RANK[a.severity] ?? 9) - (SEVERITY_RANK[b.severity] ?? 9)
  || a.title.localeCompare(b.title);

/** One list for the agenda: overdue first (oldest due first), then by due date and severity, undated last. */
export function agenda<T extends CheckInItem>(items: T[], now: Date = new Date()): T[] {
  const overdue = items.filter((item) => isOverdue(item, now)).sort(byDueThenSeverity);
  const dated = items.filter((item) => item.due_at && !isOverdue(item, now)).sort(byDueThenSeverity);
  const undated = items.filter((item) => !item.due_at).sort((a, b) => a.title.localeCompare(b.title));
  return [...overdue, ...dated, ...undated];
}

/** The week of ``anchor`` with each check-in on its due day; overdue and undated items kept apart. */
export function groupWeek<T extends CheckInItem>(items: T[], now: Date = new Date(), anchor: Date = now): CalendarWeek<T> {
  const today = dayKey(now);
  const days = weekDays(anchor).map((key) => ({ key, today: key === today, items: [] as T[] }));
  const byKey = new Map(days.map((day) => [day.key, day]));
  const overdue: T[] = [];
  const undated: T[] = [];
  for (const item of agenda(items, now)) {
    if (isOverdue(item, now)) overdue.push(item);
    else if (!item.due_at) undated.push(item);
    else byKey.get(dayKey(item.due_at))?.items.push(item);
  }
  return { days, overdue, undated };
}
