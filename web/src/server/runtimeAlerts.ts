import type { Express, Response } from 'express';
import { createCredentialHelper } from './codeQualityRoutes';
import { moduleRoutes, moduleRunning } from './modules';
import { serverMode } from './serverMode';

/**
 * Runtime performance alerts: each user's browser asks for the alerts of their projects, and the desktop helper shows
 * the ones no browser showed. Contract: .archcore/runtime-telemetry/runtime-performance-alerts.spec.md
 */
type AuthUser = { sub: string; email?: string; name?: string } | null;
type Alert = { seq: number; id: string; project_id: string; title: string; body: string };

export type RuntimeAlertDependencies = {
  apiUrl: string;
  internalSecret: string;
  helperUrl: string;
  webOrigin: string;
  getUser: (response: Response) => AuthUser;
  canAccessProject: (user: AuthUser, projectId: string) => boolean;
  canChangeSettings: (user: AuthUser) => boolean;
  /** How often to look for alerts the helper has to show; 0 disables it. */
  desktopIntervalMs?: number;
};

/** A browser has this long to show an alert before the desktop helper does. */
const BROWSER_SECONDS = 10;
/** An alert that waited longer, for example while the computer slept, is not worth a pop-up. */
const DESKTOP_MAX_AGE_SECONDS = 120;
const UNAVAILABLE = 'Runtime alerts are unavailable.';

export function registerRuntimeAlertRoutes(expressApp: Express, dependencies: RuntimeAlertDependencies) {
  const app = moduleRoutes(expressApp, 'runtime');
  const python = async (path: string, init: { method?: string; body?: unknown } = {}) => {
    const response = await fetch(`${dependencies.apiUrl}/telemetry/runtime${path}`, {
      method: init.method ?? 'GET',
      headers: { 'X-Internal-Secret': dependencies.internalSecret, ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
      ...(init.body ? { body: JSON.stringify(init.body) } : {}),
      signal: AbortSignal.timeout(15_000),
    });
    return { response, data: await response.json().catch(() => ({ detail: UNAVAILABLE })) as any };
  };
  const guarded = (handler: (req: any, res: Response, user: NonNullable<AuthUser>) => Promise<unknown>) => async (req: any, res: Response) => {
    const user = dependencies.getUser(res);
    if (!user?.sub) return res.status(401).json({ detail: 'Sign in to see Runtime alerts.' });
    try { return await handler(req, res, user); } catch { return res.status(502).json({ detail: UNAVAILABLE }); }
  };
  const settingsFor = (data: any, user: AuthUser) => ({ ...data, can_edit: dependencies.canChangeSettings(user), desktop: !serverMode() });

  const showOnDesktop = async (title: string, text: string): Promise<{ shown: boolean; detail?: string }> => {
    if (serverMode()) return { shown: false, detail: 'A public server has no desktop helper.' };
    const { helperAuthorization } = createCredentialHelper(dependencies);
    try {
      const response = await fetch(`${dependencies.helperUrl}/notify`, {
        method: 'POST',
        headers: { Origin: dependencies.webOrigin, Authorization: `Bearer ${helperAuthorization('runtime-notify', 'desktop')}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, text }),
        signal: AbortSignal.timeout(10_000),
      });
      if (response.ok) return { shown: true };
      if (response.status === 404) return { shown: false, detail: 'The desktop helper is from an older version. Run just up again.' };
      const data = await response.json().catch(() => ({})) as any;
      return { shown: false, detail: data.detail || 'The desktop helper refused the notification.' };
    } catch {
      return { shown: false, detail: 'The desktop helper does not answer. Start Developer Assistant with just up.' };
    }
  };

  app.get('/api/runtime/alerts', guarded(async (req, res, user) => {
    const after = req.query?.after;
    if (after !== undefined && !/^\d{1,15}$/.test(String(after))) return res.status(422).json({ detail: 'Invalid alert cursor.' });
    const { response, data } = await python(`/alerts${after === undefined ? '' : `?after=${after}`}`);
    if (!response.ok || !Array.isArray(data.alerts)) return res.status(response.ok ? 502 : response.status).json({ detail: UNAVAILABLE });
    return res.json({ cursor: data.cursor, alerts: data.alerts.filter((alert: Alert) => dependencies.canAccessProject(user, alert.project_id)) });
  }));

  app.post('/api/runtime/alerts/test-desktop', guarded(async (_req, res, user) => {
    if (!dependencies.canChangeSettings(user)) return res.status(403).json({ detail: 'Operator or administrator access is required.' });
    const result = await showOnDesktop('Test alert', 'Runtime alerts reach this desktop.');
    return res.status(result.shown ? 200 : 503).json(result);
  }));

  app.post('/api/runtime/alerts/:alertId/claim', guarded(async (req, res, user) => {
    const path = `/alerts/${encodeURIComponent(req.params.alertId)}`;
    const { response, data } = await python(path);
    // Another project's alert looks the same as one that does not exist.
    if (!response.ok || !dependencies.canAccessProject(user, data.project_id)) return res.status(404).json({ detail: 'Alert was not found.' });
    const claim = await python(`${path}/claim`, { method: 'POST', body: { claimer: `user:${user.sub}` } });
    return res.status(claim.response.status).json(claim.data);
  }));

  app.get('/api/runtime/alert-settings', guarded(async (_req, res, user) => {
    const { response, data } = await python('/alert-settings');
    return res.status(response.status).json(response.ok ? settingsFor(data, user) : data);
  }));

  app.put('/api/runtime/alert-settings', guarded(async (req, res, user) => {
    if (!dependencies.canChangeSettings(user)) return res.status(403).json({ detail: 'Operator or administrator access is required to change Runtime alerts.' });
    const { response, data } = await python('/alert-settings', { method: 'PUT', body: req.body ?? {} });
    return res.status(response.status).json(response.ok ? settingsFor(data, user) : data);
  }));

  /** Show the alerts no browser claimed in time. One attempt each: a repeated pop-up is worse than a missed one. */
  const showUnclaimed = async () => {
    const { response, data } = await python(`/alerts/unclaimed?min_age=${BROWSER_SECONDS}&max_age=${DESKTOP_MAX_AGE_SECONDS}`);
    if (!response.ok || !Array.isArray(data.alerts)) return;
    for (const alert of data.alerts as Alert[]) {
      const claim = await python(`/alerts/${encodeURIComponent(alert.id)}/claim`, { method: 'POST', body: { claimer: 'desktop' } });
      if (!claim.data.claimed) continue;
      const result = await showOnDesktop(alert.title, alert.body);
      if (!result.shown) console.warn(`Runtime alert was not shown on the desktop: ${result.detail}`);
    }
  };
  let running = false;
  const tick = async () => {
    if (running || serverMode()) return;
    running = true;
    try { if (await moduleRunning(expressApp, 'runtime')) await showUnclaimed(); } catch { /* API unavailable: try again next round */ } finally { running = false; }
  };
  const interval = dependencies.desktopIntervalMs ?? 5_000;
  if (interval > 0) setInterval(() => void tick(), interval).unref?.();
  return { tick };
}
