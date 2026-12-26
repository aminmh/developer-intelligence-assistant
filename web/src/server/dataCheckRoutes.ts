import crypto from 'node:crypto';
import type { Express, Request, Response } from 'express';
import { moduleRoutes } from './modules';

/**
 * Data checks of a project (.archcore/data-repair/data-checks-and-repair.spec.md, clauses 23-26).
 *
 * The Python service trusts the internal secret only, so access is decided here: members read, operators work with
 * checks, project admins decide which environments checks may run in. An execution token names one database of one
 * reporting container, and for a check the hash of the saved, confirmed definition, never one the browser sent.
 */
type User = { sub: string } | null;
export type DataCheckDependencies = {
  apiUrl: string;
  internalSecret: string;
  webOrigin: string;
  getUser: (response: Response) => User;
  canAccessProject: (user: User, projectId: string) => boolean;
  canOperateProject: (user: User, projectId: string) => boolean;
  isProjectAdmin: (user: User, projectId: string) => boolean;
};
type Role = 'member' | 'operator' | 'admin';
type Source = {
  project_id: string; environment: string; host_id: string; container_id: string;
  image_id: string; service: string; state: string; updated_at: string;
};
type SavedCheck = { digest: string; status: string; version: number };

const TOKEN_SECONDS = 120;
// Two answers of the external model, each within the 60 seconds the API gives it, and the search before them.
const DRAFT_MS = 150_000;
const MAX_BODY = 256 * 1024;
// The helper reads at most 4 MiB of catalog. The signed result repeats part of it.
const MAX_CATALOG = 12 * 1024 * 1024;
const BASE = '/api/runtime/projects/:projectId/data-checks';
const SLUG = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const CHECK_ID = /^dc_[0-9a-f]{32}$/;
const DIGEST = /^[0-9a-f]{64}$/;
// A guard against mistakes, not proof: the admin also has to confirm that the environment is not production.
const PRODUCTION_NAME = /^(production|prod|live)([_.-]|$)/i;
const SOURCE_FIELDS = ['project_id', 'environment', 'host_id', 'container_id', 'image_id'] as const;
const RESULT_FIELDS = ['operation', 'summary', 'provenance', 'sub', 'origin', 'expires_at', 'receipt'];

/** A refusal with its HTTP status. Anything else that is thrown is an unreachable service. */
class Refusal extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const isName = (value: unknown): value is string => typeof value === 'string'
  && value.length > 0 && value.length <= 256 && !/[\u0000-\u001f\u007f]/.test(value);
const onlyFields = (value: Record<string, unknown>, fields: readonly string[]) =>
  Object.keys(value).every(key => fields.includes(key));

function isSource(value: unknown): value is Source {
  return isObject(value) && SOURCE_FIELDS.every(key => isName(value[key]))
    && SLUG.test(value.project_id as string) && SLUG.test(value.environment as string)
    && DIGEST.test(value.container_id as string) && value.state === 'running';
}

export function registerDataCheckRoutes(server: Express, dependencies: DataCheckDependencies) {
  const app = moduleRoutes(server, 'data-checks');
  function authorize(req: Request, res: Response, role: Role): { user: NonNullable<User>; project: string } {
    const user = dependencies.getUser(res);
    const project = req.params.projectId;
    if (!user?.sub) throw new Refusal(401, 'Sign in to use data checks.');
    if (!SLUG.test(project)) throw new Refusal(400, 'Invalid project id.');
    if (!dependencies.canAccessProject(user, project)) throw new Refusal(403, 'Project access denied.');
    if (role === 'operator' && !dependencies.canOperateProject(user, project)) {
      throw new Refusal(403, 'Operator access to this project is required.');
    }
    if (role === 'admin' && !dependencies.isProjectAdmin(user, project)) {
      throw new Refusal(403, 'Administrator access to this project is required.');
    }
    if (req.method !== 'GET' && req.get('origin') !== dependencies.webOrigin) {
      throw new Refusal(403, 'Data check requests must come from the application origin.');
    }
    if (dependencies.internalSecret.length < 32) {
      throw new Refusal(503, 'Data check authorization is not configured. Configure the shared application secret.');
    }
    return { user, project };
  }

  const call = (path: string, user: NonNullable<User>, method = 'GET', body?: unknown, limit = MAX_BODY, timeout = 10_000) => {
    const text = body === undefined ? undefined : JSON.stringify(body);
    if (text !== undefined && text.length > limit) throw new Refusal(413, 'The request is too large.');
    return fetch(`${dependencies.apiUrl}${path}`, {
      method, body: text, signal: AbortSignal.timeout(timeout),
      headers: { 'X-Internal-Secret': dependencies.internalSecret, 'X-User-Id': user.sub,
        'X-Application-Origin': dependencies.webOrigin, ...(text === undefined ? {} : { 'Content-Type': 'application/json' }) },
    });
  };
  const projectPath = (project: string, suffix: string) => `/data-checks/projects/${encodeURIComponent(project)}${suffix}`;
  const checkPathOf = (project: string, checkId: string, suffix = '') => projectPath(project, `/checks/${checkId}${suffix}`);
  const checkPath = (req: Request, project: string, suffix = '') => {
    if (!CHECK_ID.test(req.params.checkId)) throw new Refusal(400, 'Invalid data check id.');
    return checkPathOf(project, req.params.checkId, suffix);
  };
  const reply = async (res: Response, upstream: globalThis.Response) => {
    if (upstream.status === 204) return res.status(204).end();
    return res.status(upstream.status).json(await upstream.json());
  };
  /** The body as an object with known fields only, so nothing unexpected, such as sample rows, is passed on. */
  const bodyOf = (req: Request, fields: readonly string[]) => {
    if (!isObject(req.body) || !onlyFields(req.body, fields)) throw new Refusal(400, `Send only: ${fields.join(', ')}.`);
    return req.body;
  };

  function route(method: 'get' | 'post' | 'put' | 'delete', path: string, role: Role,
                 handler: (req: Request, res: Response, user: NonNullable<User>, project: string) => Promise<unknown>) {
    app[method](`${BASE}${path}`, async (req: Request, res: Response) => {
      try {
        const { user, project } = authorize(req, res, role);
        return await handler(req, res, user, project);
      } catch (error) {
        if (error instanceof Refusal) return res.status(error.status).json({ detail: error.message });
        return res.status(502).json({ detail: 'Data checks are unavailable. Check that the API service is running and up to date.' });
      }
    });
  }

  async function enabledEnvironments(project: string, user: NonNullable<User>): Promise<Set<string>> {
    const upstream = await call(projectPath(project, '/environments'), user);
    const data = await upstream.json() as { environments?: unknown };
    if (!upstream.ok || !Array.isArray(data.environments)) throw new Error('unavailable');
    // The name rule is applied again: a setting saved some other way must not open such an environment.
    return new Set(data.environments.filter(isObject)
      .filter(row => row.enabled === true && typeof row.environment === 'string' && !PRODUCTION_NAME.test(row.environment))
      .map(row => row.environment as string));
  }

  async function reportingSources(project: string, user: NonNullable<User>): Promise<Source[]> {
    const upstream = await call(`/schema-drafts/runtime/sources?${new URLSearchParams({ project_id: project })}`, user);
    const data = await upstream.json() as { sources?: unknown };
    if (!upstream.ok || !Array.isArray(data.sources) || data.sources.length > 2000) throw new Error('unavailable');
    return data.sources.filter(isSource).filter(row => row.project_id === project);
  }

  // Checks

  route('get', '/checks', 'member', async (req, res, user, project) => {
    const query = new URLSearchParams();
    for (const key of ['namespace', 'table']) {
      const value = req.query[key];
      if (value === undefined) continue;
      if (!isName(value)) throw new Refusal(400, `Invalid ${key}.`);
      query.set(key, value);
    }
    return reply(res, await call(projectPath(project, `/checks?${query}`), user));
  });

  route('post', '/checks', 'operator', async (req, res, user, project) => {
    const body = bodyOf(req, ['definition', 'origin', 'revision_id', 'source_references', 'rule_document_id']);
    return reply(res, await call(projectPath(project, '/checks'), user, 'POST', body));
  });

  route('get', '/checks/:checkId', 'member', async (req, res, user, project) =>
    reply(res, await call(checkPath(req, project), user)));

  route('get', '/checks/:checkId/query', 'member', async (req, res, user, project) => {
    const { engine } = req.query;
    const key: unknown[] = req.query.key === undefined ? [] : Array.isArray(req.query.key) ? req.query.key : [req.query.key];
    if (!isName(engine) || key.length > 16 || !key.every(isName)) throw new Refusal(400, 'Select a database engine.');
    const query = new URLSearchParams([['engine', engine], ...key.map(name => ['key', String(name)])]);
    return reply(res, await call(checkPath(req, project, `/query?${query}`), user));
  });

  route('put', '/checks/:checkId', 'operator', async (req, res, user, project) =>
    reply(res, await call(checkPath(req, project), user, 'PUT', bodyOf(req, ['definition', 'version']))));

  route('put', '/checks/:checkId/status', 'operator', async (req, res, user, project) =>
    reply(res, await call(checkPath(req, project, '/status'), user, 'PUT', bodyOf(req, ['status', 'version']))));

  route('delete', '/checks/:checkId', 'operator', async (req, res, user, project) =>
    reply(res, await call(checkPath(req, project), user, 'DELETE')));

  route('post', '/checks/:checkId/runs', 'operator', async (req, res, user, project) =>
    reply(res, await call(checkPath(req, project, '/runs'), user, 'POST', bodyOf(req, RESULT_FIELDS))));

  // The API verifies that the preview was signed for this user and for exactly this check and rule.
  route('post', '/checks/:checkId/package', 'operator', async (req, res, user, project) =>
    reply(res, await call(checkPath(req, project, '/package'), user, 'POST', bodyOf(req, ['repair', 'version', 'preview', 'row_limit', 'cause', 'cause_revision']))));

  route('post', '/suggestions', 'operator', async (req, res, user, project) =>
    reply(res, await call(projectPath(project, '/suggestions'), user, 'POST', bodyOf(req, RESULT_FIELDS), MAX_CATALOG)));

  route('post', '/draft', 'operator', async (req, res, user, project) =>
    reply(res, await call(projectPath(project, '/draft'), user, 'POST', bodyOf(req, ['description', 'engine', 'table', 'tables']), MAX_CATALOG, DRAFT_MS)));

  // Environments

  route('get', '/environments', 'member', async (_req, res, user, project) => {
    const upstream = await call(projectPath(project, '/environments'), user);
    if (!upstream.ok) return reply(res, upstream);
    const { environments } = await upstream.json() as { environments: unknown };
    const operator = dependencies.canOperateProject(user, project);
    // Null when it is unknown: the settings stay readable while Runtime is down.
    const sources = operator ? await reportingSources(project, user).catch(() => null) : null;
    return res.json({ environments, can_operate: operator, can_administer: dependencies.isProjectAdmin(user, project),
      reporting: sources && [...new Set<string>(sources.map(row => row.environment))].sort()
        .map(environment => ({ environment, production_name: PRODUCTION_NAME.test(environment) })) });
  });

  route('put', '/environments/:environment', 'admin', async (req, res, user, project) => {
    const { environment } = req.params;
    if (!SLUG.test(environment)) throw new Refusal(400, 'Invalid environment name.');
    const body = bodyOf(req, ['enabled', 'not_production']);
    if (typeof body.enabled !== 'boolean') throw new Refusal(400, 'Say whether the environment is enabled.');
    if (body.enabled && PRODUCTION_NAME.test(environment)) {
      throw new Refusal(422, 'Data checks cannot run in an environment with a production name. Download the query instead.');
    }
    if (body.enabled && body.not_production !== true) {
      throw new Refusal(422, 'Confirm that this environment is not production.');
    }
    return reply(res, await call(projectPath(project, `/environments/${encodeURIComponent(environment)}`), user, 'PUT',
      { enabled: body.enabled }));
  });

  // Execution

  route('get', '/sources', 'operator', async (_req, res, user, project) => {
    const [enabled, sources] = await Promise.all([enabledEnvironments(project, user), reportingSources(project, user)]);
    return res.json({ sources: sources.filter(row => enabled.has(row.environment)) });
  });

  route('post', '/authorization', 'operator', async (req, res, user, project) => {
    const body = bodyOf(req, ['operation', 'source', 'database', 'schemas', 'check_id', 'version', 'repair']);
    const { operation, source } = body;
    const database = body.database ?? '';
    const schemas = body.schemas ?? [];
    if ((operation !== 'describe' && operation !== 'check' && operation !== 'preview') || !isSource(source) || source.project_id !== project) {
      throw new Refusal(400, 'Select an operation and a reporting container of this project.');
    }
    if (!Array.isArray(schemas) || schemas.length > 64 || !schemas.every(isName) || new Set(schemas).size !== schemas.length) {
      throw new Refusal(400, 'Select valid schemas.');
    }
    if (operation === 'preview' ? !isObject(body.repair) : body.repair !== undefined) {
      throw new Refusal(400, 'Send a repair rule with a preview, and with nothing else.');
    }
    if (operation !== 'describe') {
      if (!isName(database) || schemas.length || typeof body.check_id !== 'string' || !CHECK_ID.test(body.check_id)
        || !Number.isInteger(body.version)) {
        throw new Refusal(400, 'Select a database and a version of a saved check.');
      }
    } else if ((database !== '' && !isName(database)) || body.check_id !== undefined || body.version !== undefined) {
      throw new Refusal(400, 'Select a valid database.');
    }

    const [enabled, sources] = await Promise.all([enabledEnvironments(project, user), reportingSources(project, user)]);
    if (!enabled.has(source.environment)) {
      throw new Refusal(403, 'Data checks are not enabled for this environment. A project administrator can enable it.');
    }
    if (!sources.some(row => SOURCE_FIELDS.every(key => row[key] === source[key]))) {
      throw new Refusal(409, 'The container is no longer reporting in this project and environment. Refresh and select it again.');
    }

    const scope: Record<string, unknown> = { database, schemas };
    if (operation === 'check') {
      const upstream = await call(projectPath(project, `/checks/${body.check_id}`), user);
      if (upstream.status === 404) throw new Refusal(404, 'Data check not found.');
      const check = (await upstream.json() as { check?: SavedCheck }).check;
      if (!upstream.ok || !check || !DIGEST.test(check.digest)) throw new Error('unavailable');
      if (check.version !== body.version) throw new Refusal(409, 'Someone changed this check. Reload it and try again.');
      if (check.status !== 'confirmed') throw new Refusal(409, 'Confirm the check before you run it.');
      scope.check_sha256 = check.digest;
    }
    if (operation === 'preview') {
      // The API decides whether the rule fits the check, and binds both in one hash.
      const upstream = await call(checkPathOf(project, body.check_id as string, '/repair'), user, 'POST', { repair: body.repair, version: body.version });
      if (upstream.status === 404 || upstream.status === 409 || upstream.status === 422) return reply(res, upstream);
      const { digest } = await upstream.json() as { digest?: unknown };
      if (!upstream.ok || typeof digest !== 'string' || !DIGEST.test(digest)) throw new Error('unavailable');
      scope.repair_sha256 = digest;
    }
    res.setHeader('Cache-Control', 'no-store');
    return res.json({ token: helperToken(user.sub, operation, source, scope), expires_in: TOKEN_SECONDS });
  });

  /** For one use: the helper remembers the id for as long as the token lives. */
  function helperToken(sub: string, operation: string, source: Source, scope: Record<string, unknown>): string {
    const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
    const claims = { aud: 'runtime-helper', origin: dependencies.webOrigin, sub,
      exp: Math.floor(Date.now() / 1000) + TOKEN_SECONDS, jti: crypto.randomUUID(),
      operation: `runtime-data-check-${operation}`,
      ...Object.fromEntries(SOURCE_FIELDS.map(key => [key, source[key]])), ...scope };
    const signed = `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode(claims)}`;
    const key = crypto.createHmac('sha256', dependencies.internalSecret).update('devassistant-runtime-helper-v1').digest();
    return `${signed}.${crypto.createHmac('sha256', key).update(signed).digest('base64url')}`;
  }
}
