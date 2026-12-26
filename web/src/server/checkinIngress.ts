import type { Express, Request, Response } from 'express';
import { buildCalendar, type FeedCheckIn } from './ics';
import { refusedAsOff } from './modules';

/**
 * Check-in endpoints that work without a browser session
 * (.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md):
 * scripts post custom events with a project event token. Registered before sessions.
 */
type User = { sub: string; email?: string; name?: string };

export type CheckinIngressDependencies = {
  apiUrl: string;
  internalSecret: string;
  /** Public address of the web app, for links in the calendar feed. */
  appUrl: string;
  eventTokenFor: (authorization: string | undefined) => { project_id: string; issuer: User; token_id: string } | null;
  canOperateProject: (user: User, projectId: string) => boolean;
  userForFeedToken?: (token: string) => User | null;
  canAccessProject?: (user: User, projectId: string) => boolean;
};

const MAX_EVENTS = 200;

export function registerCheckinIngress(app: Express, dependencies: CheckinIngressDependencies) {
  const internal = (path: string, actor: string, init: RequestInit = {}) => fetch(`${dependencies.apiUrl}${path}`, {
    ...init,
    headers: { 'X-Internal-Secret': dependencies.internalSecret, 'X-User-Id': actor,
      ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
  });

  app.post('/api/checkin-events/projects/:projectId', async (req: Request, res: Response) => {
    const token = dependencies.eventTokenFor(req.header('authorization'));
    // F1: missing, malformed, unknown, expired or another project's token reach nothing.
    if (!token || token.project_id !== req.params.projectId) {
      return res.status(401).json({ detail: 'A valid event token for this project is required.' });
    }
    // F2: the token works only while its issuer can still operate the project.
    if (!dependencies.canOperateProject(token.issuer, token.project_id)) {
      return res.status(403).json({ detail: 'The person who created this event token can no longer manage the project.' });
    }
    if (await refusedAsOff(req, res, 'check-ins')) return;
    const events = req.body?.events;
    const complete = req.body?.complete_types ?? [];
    if (!Array.isArray(events) || events.length > MAX_EVENTS || !events.every((event) => event && typeof event === 'object')) {
      return res.status(400).json({ detail: `events must be a list of at most ${MAX_EVENTS} objects.` });
    }
    if (!events.every((event) => event.type === 'custom_event')) {
      return res.status(400).json({ detail: 'Event tokens post custom_event events only.' });
    }
    if (!Array.isArray(complete) || !complete.every((type) => type === 'custom_event')) {
      return res.status(400).json({ detail: 'complete_types may only name custom_event.' });
    }
    try {
      const upstream = await internal(`/checkins/projects/${encodeURIComponent(token.project_id)}/events`,
        `system:event-token:${token.token_id}`, { method: 'POST', body: JSON.stringify({
          source: 'custom', events: events.map((event) => ({ ...event, source: 'custom' })), complete_types: complete }) });
      return res.status(upstream.status).json(await upstream.json().catch(() => ({ detail: 'The events could not be recorded.' })));
    } catch { return res.status(502).json({ detail: 'The events could not be recorded.' }); }
  });

  // The personal calendar feed: the cal_ token in the path is the only credential (spec 7-9, F3-F4).
  app.get('/api/checkin-feed/:file', async (req: Request, res: Response) => {
    const match = FEED_FILE.exec(req.params.file || '');
    const user = match && dependencies.userForFeedToken ? dependencies.userForFeedToken(match[1]) : null;
    if (!user) return res.status(404).json({ detail: 'Calendar feed not found.' });
    if (await refusedAsOff(req, res, 'check-ins')) return;
    try {
      const upstream = await internal(`/checkins?${new URLSearchParams({ owner_sub: user.sub, limit: '1000' })}`, user.sub);
      if (!upstream.ok) return res.status(503).json({ detail: 'Check-ins are unavailable; try again later.' });
      const { check_ins: checkIns = [] } = await upstream.json() as { check_ins?: FeedCheckIn[] };
      const visible = checkIns.filter((item) => FEED_STATUSES.has(item.status) && item.due_at
        && (!dependencies.canAccessProject || dependencies.canAccessProject(user, item.project_id)));
      res.set('Content-Type', 'text/calendar; charset=utf-8');
      res.set('Cache-Control', 'private, max-age=300');
      res.set('Referrer-Policy', 'no-referrer');
      res.set('Content-Disposition', 'inline; filename="check-ins.ics"');
      return res.status(200).send(buildCalendar(visible, { appUrl: dependencies.appUrl }));
    } catch { return res.status(503).json({ detail: 'Check-ins are unavailable; try again later.' }); }
  });
}

const FEED_FILE = /^(cal_[0-9a-f]{24}\.[A-Za-z0-9_-]{43})\.ics$/;
// Check-ins someone still has to act on or wait for; resolved and dismissed ones leave the calendar.
const FEED_STATUSES = new Set(['open', 'in_progress', 'awaiting_verification', 'snoozed']);
