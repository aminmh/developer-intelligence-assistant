import type { Express, Request, Response } from 'express';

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
}
