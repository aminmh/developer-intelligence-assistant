/**
 * iCalendar (RFC 5545) text for the personal check-in feed
 * (.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md clauses 8-9).
 *
 * Each check-in is an all-day event on its due date (UTC day, as check-in due dates are), with a stable UID so
 * calendar apps update the entry instead of adding a new one when the check-in changes.
 */
export type FeedCheckIn = { id: string; project_id: string; title: string; status: string; severity: string; due_at: string | null };

const STATUS_LABELS: Record<string, string> = {
  open: 'Open', in_progress: 'In progress', awaiting_verification: 'Awaiting verification', snoozed: 'Snoozed',
  resolved: 'Resolved', dismissed: 'Dismissed',
};

/** Escape a TEXT value: backslash, semicolon, comma and newlines (RFC 5545 §3.3.11). */
export function escapeText(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n');
}

/** Fold a content line at 75 octets without splitting a UTF-8 character (RFC 5545 §3.1). */
export function foldLine(line: string): string {
  const parts: string[] = [];
  let current = '';
  let bytes = 0;
  for (const char of line) {
    const size = Buffer.byteLength(char, 'utf8');
    const limit = parts.length ? 74 : 75;  // continuation lines start with one space
    if (bytes + size > limit) {
      parts.push(current);
      current = '';
      bytes = 0;
    }
    current += char;
    bytes += size;
  }
  parts.push(current);
  return parts.join('\r\n ');
}

const day = (iso: string) => new Date(iso).toISOString().slice(0, 10).replace(/-/g, '');
const nextDay = (iso: string) => day(new Date(Date.parse(new Date(iso).toISOString().slice(0, 10)) + 86_400_000).toISOString());
const stamp = (date: Date) => date.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');

export function buildCalendar(checkIns: FeedCheckIn[], options: { appUrl: string; now?: Date }): string {
  const base = options.appUrl.replace(/\/+$/, '');
  const dtstamp = stamp(options.now ?? new Date());
  const lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Developer Assistant//Check-ins//EN', 'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH', 'X-WR-CALNAME:Check-ins'];
  for (const item of checkIns) {
    if (!item.due_at) continue;
    const link = `${base}/?project=${encodeURIComponent(item.project_id)}&checkin=${encodeURIComponent(item.id)}`;
    lines.push('BEGIN:VEVENT', `UID:${item.id}@developer-assistant`, `DTSTAMP:${dtstamp}`,
      `DTSTART;VALUE=DATE:${day(item.due_at)}`, `DTEND;VALUE=DATE:${nextDay(item.due_at)}`,
      `SUMMARY:${escapeText(`[${item.severity}] ${item.title}`)}`,
      `DESCRIPTION:${escapeText(`${STATUS_LABELS[item.status] || item.status} · project ${item.project_id}\n${link}`)}`,
      `URL:${link}`, 'TRANSP:TRANSPARENT', 'END:VEVENT');
  }
  lines.push('END:VCALENDAR');
  return lines.map(foldLine).join('\r\n') + '\r\n';
}
