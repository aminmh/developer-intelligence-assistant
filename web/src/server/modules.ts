/**
 * Which modules this install runs, as the Python API reports them, and the answer for one that does not
 * (.archcore/modules/optional-modules.spec.md clauses 4, 32 and F7).
 *
 * A route names its module where it is registered: `needs('chat')` before the handler, or `moduleRoutes(app, 'schema')`
 * for a file whose routes all belong to one module. Both run after sign-in or the token check, because only then is
 * the route reached. A route that checks a token itself calls `refusedAsOff` after that check.
 */
import type { Express, NextFunction, Request, Response } from 'express';

export type ModuleInfo = {
  name: string; title: string; audience: string; requires: string[]; views: string[]; settings: unknown[];
  status: 'enabled' | 'disabled' | 'degraded'; reason: string | null; detail: string | null;
};
export interface Modules {
  /** Every module, or null when the list cannot be read. */
  list(): Promise<ModuleInfo[] | null>;
  /** The module when its routes do not exist in the API; null when it answers or the list cannot be read. */
  off(name: string): Promise<ModuleInfo | null>;
}
type Options = { apiUrl: string; internalSecret: string; fetchImpl?: typeof fetch; now?: () => number };

// The selection changes only when the API restarts. An unreadable list is asked for again sooner.
const KEEP_MS = 30_000;
const RETRY_MS = 3_000;

export function createModules({ apiUrl, internalSecret, fetchImpl = fetch, now = Date.now }: Options): Modules {
  let kept: { rows: ModuleInfo[] | null; until: number } | null = null;
  let reading: Promise<ModuleInfo[] | null> | null = null;
  const read = async (): Promise<ModuleInfo[] | null> => {
    let rows: ModuleInfo[] | null = null;
    try {
      const response = await fetchImpl(`${apiUrl}/modules`, { headers: { 'X-Internal-Secret': internalSecret }, signal: AbortSignal.timeout(5_000) });
      const body = response.ok ? await response.json() as { modules?: unknown } : {};
      if (Array.isArray(body.modules)) rows = body.modules as ModuleInfo[];
    } catch { /* F7: the caller goes on without the list */ }
    kept = { rows, until: now() + (rows ? KEEP_MS : RETRY_MS) };
    return rows;
  };
  const list = async () => {
    if (kept && now() < kept.until) return kept.rows;
    reading ??= read().finally(() => { reading = null; });
    return kept?.rows ?? reading;   // an old list answers while the new one is read: the API's own checks may take seconds
  };
  return {
    list,
    off: async (name) => (await list())?.find((item) => item.name === name
      && (item.status === 'disabled' || item.reason === 'failed_to_load')) ?? null,
  };
}

const modulesOf = (app: Pick<Express, 'locals'> | undefined): Modules | undefined => app?.locals?.modules;

/** True unless the module is known to be off; for timed work and events that arrive for it. */
export async function moduleRunning(app: Express, name: string): Promise<boolean> {
  return !await modulesOf(app)?.off(name);
}

/** Answers `module_disabled` and returns true when the module is off. */
export async function refusedAsOff(req: Request, res: Response, name: string): Promise<boolean> {
  const off = await modulesOf(req.app)?.off(name);
  if (!off) return false;
  res.status(404).json({ code: 'module_disabled', module: name, title: off.title, detail: off.detail || `The module ${off.title} is switched off.` });
  return true;
}

export function needs(name: string) {
  return async (req: Request, res: Response, next: NextFunction) => { if (!await refusedAsOff(req, res, name)) next(); };
}

type Method = 'get' | 'post' | 'put' | 'patch' | 'delete';
/** The app, with every route registered through it belonging to one module. */
export function moduleRoutes(app: Express, name: string): Pick<Express, Method> {
  const guard = needs(name);
  return Object.fromEntries((['get', 'post', 'put', 'patch', 'delete'] as Method[]).map((method) =>
    [method, (path: string, ...handlers: unknown[]) => (app[method] as any)(path, guard, ...handlers)])) as unknown as Pick<Express, Method>;
}

/** `GET /api/modules` for the web app's navigation and its Modules page. */
export function registerModuleList(app: Express): void {
  app.get('/api/modules', async (_req, res) => {
    const modules = await modulesOf(app)?.list();
    return modules ? res.json({ modules }) : res.status(502).json({ detail: 'The modules of this install are unavailable. Retry the request.' });
  });
}
