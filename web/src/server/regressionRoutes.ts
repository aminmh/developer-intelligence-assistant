/**
 * Regression checks between a base and a candidate revision (@.archcore/regression/regression-check.spec.md).
 *
 * Readers of the project may list and read checks. Starting or deleting one is an operator action,
 * because a check spends model budget on equivalence review. Only the documented fields are forwarded.
 * Replay runs send HTTP to the user's own saved targets; a Bearer target's token is fetched from the
 * OS credential helper here, passed to Python for that run, and never stored.
 * Upgrade baselines (@.archcore/regression/upgrade-baseline.spec.md) follow the same rules: readers
 * read them; ranking, selecting, probes, settings, recording and tests need operator access.
 */
import type { Express, Response } from 'express';
import { needs } from './modules';

type User = { sub: string } | null | undefined;

export interface RegressionDependencies {
  apiUrl: string;
  internalSecret: string;
  getUser: (res: Response) => User;
  canReadProject: (user: User, projectId: string) => boolean;
  canOperateProject: (user: User, projectId: string) => boolean;
  /** Bearer token of a saved benchmark target, from the desktop OS credential helper. */
  bearerToken?: (targetId: string) => Promise<{ status: number; token?: string; detail?: string }>;
}

const checksPath = (projectId: string, checkId = '') =>
  `/projects/${encodeURIComponent(projectId)}/regression-checks${checkId ? `/${encodeURIComponent(checkId)}` : ''}`;

export function registerRegressionRoutes(app: Express, deps: RegressionDependencies): void {
  const access = (res: Response, projectId: string, operate: boolean) => {
    const user = deps.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use regression checks.' }); return null; }
    if (!deps.canReadProject(user, projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    if (operate && !deps.canOperateProject(user, projectId)) {
      res.status(403).json({ detail: 'Operator access is required to start or delete regression checks.' });
      return null;
    }
    return user;
  };
  const forward = async (res: Response, user: { sub: string }, path: string, fallback: string, init: RequestInit = {}) => {
    try {
      const upstream = await fetch(`${deps.apiUrl}${path}`, {
        ...init,
        headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub,
          ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
        signal: AbortSignal.timeout(60_000),
      });
      if (upstream.status === 204) return res.status(204).end();
      const data: any = await upstream.json().catch(() => ({ detail: fallback }));
      // FastAPI wraps a dict detail ({detail, active_check_id}) in another detail.
      const body = data && typeof data.detail === 'object' && data.detail ? data.detail : data;
      return res.status(upstream.status).json(body);
    } catch {
      return res.status(502).json({ detail: fallback });
    }
  };

  app.get('/api/regression/projects/:projectId/checks', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checksPath(req.params.projectId), 'Regression checks are unavailable.');
  });

  app.post('/api/regression/projects/:projectId/checks', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    const body = req.body && typeof req.body === 'object' ? req.body : {};
    const forwarded = { base_revision_id: body.base_revision_id, candidate_revision_id: body.candidate_revision_id };
    return forward(res, user, checksPath(req.params.projectId), 'The regression check could not be started.',
      { method: 'POST', body: JSON.stringify(forwarded) });
  });

  app.get('/api/regression/projects/:projectId/checks/:checkId', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checksPath(req.params.projectId, req.params.checkId), 'The regression check is unavailable.');
  });

  // One page of a report section (@.archcore/regression/regression-report-triage.spec.md clause 12).
  const ROW_PARAMS = ['section', 'verdict', 'role', 'coverage', 'q', 'sort', 'offset', 'limit'];
  app.get('/api/regression/projects/:projectId/checks/:checkId/rows', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    const query = new URLSearchParams();
    for (const key of ROW_PARAMS) {
      const value = req.query[key];
      if (typeof value === 'string' && value) query.set(key, value.slice(0, 200));
    }
    return forward(res, user, `${checksPath(req.params.projectId, req.params.checkId)}/rows?${query}`,
      'The regression report rows are unavailable.');
  });

  // Module boundary rules (@.archcore/regression/dependency-and-boundary-diff.spec.md): readers see them,
  // operators replace them. Only the documented rule fields are forwarded.
  const rulesPath = (projectId: string) => `/projects/${encodeURIComponent(projectId)}/boundary-rules`;
  app.get('/api/regression/projects/:projectId/boundary-rules', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, rulesPath(req.params.projectId), 'Boundary rules are unavailable.');
  });
  app.put('/api/regression/projects/:projectId/boundary-rules', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    const rules = Array.isArray(req.body?.rules) ? req.body.rules : null;
    if (!rules) return res.status(400).json({ detail: 'rules must be a list.' });
    const fields = ['rule_id', 'from', 'to', 'kind', 'severity', 'message'];
    const forwarded = rules.map((rule: any) => (rule && typeof rule === 'object'
      ? Object.fromEntries(fields.filter((key) => rule[key] !== undefined).map((key) => [key, rule[key]])) : rule));
    return forward(res, user, rulesPath(req.params.projectId), 'The boundary rules could not be saved.',
      { method: 'PUT', body: JSON.stringify({ rules: forwarded }) });
  });

  app.delete('/api/regression/projects/:projectId/checks/:checkId', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, checksPath(req.params.projectId, req.params.checkId), 'The regression check could not be deleted.',
      { method: 'DELETE' });
  });

  // --- replay ---------------------------------------------------------------------------------------
  const checkPath = (req: any, suffix: string) => checksPath(req.params.projectId, req.params.checkId) + suffix;
  const body = (req: any) => (req.body && typeof req.body === 'object' && !Array.isArray(req.body) ? req.body : {});
  const pick = (value: Record<string, unknown>, keys: string[]) =>
    Object.fromEntries(keys.filter((key) => value[key] !== undefined).map((key) => [key, value[key]]));
  const upstreamJson = async (user: { sub: string }, path: string) => {
    const response = await fetch(`${deps.apiUrl}${path}`, {
      headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub }, signal: AbortSignal.timeout(30_000),
    });
    return { response, data: await response.json().catch(() => ({})) as any };
  };

  app.get('/api/regression/projects/:projectId/checks/:checkId/replay', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checkPath(req, '/replay'), 'Replay details are unavailable.');
  });

  app.get('/api/regression/projects/:projectId/checks/:checkId/replay-runs/:runId', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checkPath(req, `/replay-runs/${encodeURIComponent(req.params.runId)}`), 'The replay run is unavailable.');
  });

  app.put('/api/regression/projects/:projectId/checks/:checkId/probes', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, checkPath(req, '/probes'), 'The probes could not be saved.',
      { method: 'PUT', body: JSON.stringify(pick(body(req), ['probes'])) });
  });

  app.post('/api/regression/projects/:projectId/checks/:checkId/probes/generate', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, checkPath(req, '/probes/generate'), 'Probes could not be proposed.', { method: 'POST', body: '{}' });
  });

  app.post('/api/regression/projects/:projectId/checks/:checkId/probes/import', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, checkPath(req, '/probes/import'), 'The requests could not be imported.',
      { method: 'POST', body: JSON.stringify(pick(body(req), ['text', 'target_id', 'mode'])) });
  });

  app.put('/api/regression/projects/:projectId/checks/:checkId/replay-settings', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, checkPath(req, '/replay-settings'), 'Replay settings could not be saved.', {
      method: 'PUT',
      body: JSON.stringify(pick(body(req), ['baseline_target_id', 'candidate_target_id', 'disposable', 'reset_path', 'ignore'])),
    });
  });

  // Characterization tests (spec clauses 19-21): a ZIP the developer adds to the project; nothing is run here.
  const testBundle = async (req: any, res: Response, user: { sub: string }, path: string, filename: string) => {
    if (req.query.format !== 'zip') return forward(res, user, path, 'Tests could not be generated.', { method: 'POST', body: '{}' });
    try {
      const upstream = await fetch(`${deps.apiUrl}${path}?format=zip`, {
        method: 'POST',
        headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub, 'Content-Type': 'application/json' },
        body: '{}',
        signal: AbortSignal.timeout(180_000),
      });
      if (!upstream.ok || upstream.headers.get('content-type') !== 'application/zip') {
        const data: any = await upstream.json().catch(() => ({}));
        return res.status(upstream.ok ? 502 : upstream.status).json({ detail: typeof data.detail === 'string' ? data.detail : 'Tests could not be generated.' });
      }
      res.setHeader('Content-Type', 'application/zip');
      res.setHeader('Content-Disposition', `attachment; filename="${encodeURIComponent(filename)}"`);
      return res.status(200).send(Buffer.from(await upstream.arrayBuffer()));
    } catch {
      return res.status(502).json({ detail: 'Tests could not be generated.' });
    }
  };
  app.post('/api/regression/projects/:projectId/checks/:checkId/tests', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return testBundle(req, res, user, checkPath(req, '/tests'), `regression-tests-${req.params.checkId}.zip`);
  });

  /**
   * Start a replay run: the target comes from the body or the saved settings; a Bearer target's token is
   * fetched from the credential helper and sent to Python for this run only.
   */
  const startRun = async (req: any, res: Response, user: { sub: string }, statePath: string, runsPath: string,
    kind: 'baseline' | 'candidate', forwardKind: boolean) => {
    const fallback = 'The replay could not be started.';
    try {
      let targetId = typeof body(req).target_id === 'string' ? body(req).target_id : '';
      if (!targetId) {
        const state = await upstreamJson(user, statePath);
        if (!state.response.ok) return res.status(state.response.status).json(state.data);
        targetId = state.data.settings?.[`${kind}_target_id`] || '';
      }
      if (!targetId) return res.status(422).json({ detail: `Choose the ${kind} target first.` });
      const target = await upstreamJson(user,
        `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/performance/targets/${encodeURIComponent(targetId)}`);
      if (!target.response.ok) return res.status(target.response.status).json(target.data);
      const forwarded: Record<string, unknown> = { ...(forwardKind ? { kind } : {}), target_id: targetId };
      if (target.data.target?.auth_mode === 'bearer') {
        const credential = deps.bearerToken ? await deps.bearerToken(targetId) : { status: 503, detail: 'The credential helper is unavailable.' };
        if (!credential.token) return res.status(credential.status === 200 ? 503 : credential.status).json({ detail: credential.detail || fallback });
        forwarded.bearer_token = credential.token;
      }
      return forward(res, user, runsPath, fallback, { method: 'POST', body: JSON.stringify(forwarded) });
    } catch {
      return res.status(502).json({ detail: fallback });
    }
  };
  app.post('/api/regression/projects/:projectId/checks/:checkId/replay-runs', needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    const { kind } = body(req);
    if (kind !== 'baseline' && kind !== 'candidate') return res.status(422).json({ detail: 'kind must be baseline or candidate.' });
    return startRun(req, res, user, checkPath(req, '/replay'), checkPath(req, '/replay-runs'), kind, true);
  });

  // --- upgrade baselines (@.archcore/regression/upgrade-baseline.spec.md) ----------------------------
  // Readers read baselines; ranking, selecting, probes, settings, recording and tests are operator actions.
  const baselinePath = (req: any, suffix = '') => `/projects/${encodeURIComponent(req.params.projectId)}/baselines`
    + (req.params.baselineId ? `/${encodeURIComponent(req.params.baselineId)}` : '') + suffix;
  const B = '/api/regression/projects/:projectId/baselines';

  app.get(B, async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, baselinePath(req), 'Upgrade baselines are unavailable.');
  });
  app.post(B, async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, baselinePath(req), 'The baseline could not be created.',
      { method: 'POST', body: JSON.stringify(pick(body(req), ['revision', 'packages'])) });
  });
  app.get(`${B}/:baselineId`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, baselinePath(req), 'The baseline is unavailable.');
  });
  app.get(`${B}/:baselineId/runs/:runId`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, baselinePath(req, `/runs/${encodeURIComponent(req.params.runId)}`), 'The recording run is unavailable.');
  });
  app.put(`${B}/:baselineId/selection`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    const selection = Array.isArray(body(req).selection)
      ? body(req).selection.map((row: any) => (row && typeof row === 'object' ? pick(row, ['method', 'path']) : row)) : body(req).selection;
    return forward(res, user, baselinePath(req, '/selection'), 'The selection could not be saved.',
      { method: 'PUT', body: JSON.stringify({ selection }) });
  });
  app.post(`${B}/:baselineId/probes/generate`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, baselinePath(req, '/probes/generate'), 'Probes could not be proposed.', { method: 'POST', body: '{}' });
  });
  app.put(`${B}/:baselineId/probes`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, baselinePath(req, '/probes'), 'The probes could not be saved.',
      { method: 'PUT', body: JSON.stringify(pick(body(req), ['probes'])) });
  });
  app.put(`${B}/:baselineId/replay-settings`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, baselinePath(req, '/replay-settings'), 'Replay settings could not be saved.', {
      method: 'PUT', body: JSON.stringify(pick(body(req), ['baseline_target_id', 'disposable', 'reset_path', 'ignore'])),
    });
  });
  app.post(`${B}/:baselineId/runs`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return startRun(req, res, user, baselinePath(req), baselinePath(req, '/runs'), 'baseline', false);
  });
  app.post(`${B}/:baselineId/tests`, needs('regression'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return testBundle(req, res, user, baselinePath(req, '/tests'), `baseline-tests-${req.params.baselineId}.zip`);
  });

  // --- legacy test bootstrapper (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md) -------------
  // Where to test first is read-only. Uploading or deleting a report changes the check, so it is an operator
  // action like saving probes; the report itself is the developer's own test output, parsed and summarized upstream.
  app.get('/api/regression/projects/:projectId/test-priorities', needs('test-checks'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    const revisionId = typeof req.query.revision_id === 'string' ? req.query.revision_id : '';
    if (!revisionId) return res.status(422).json({ detail: 'Choose a revision.' });
    return forward(res, user, `/projects/${encodeURIComponent(req.params.projectId)}/test-priorities?revision_id=${encodeURIComponent(revisionId)}`,
      'Test priorities are unavailable.');
  });

  app.get('/api/regression/projects/:projectId/checks/:checkId/reports', needs('test-checks'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checkPath(req, '/reports'), 'Reports are unavailable.');
  });

  app.post('/api/regression/projects/:projectId/checks/:checkId/reports', needs('test-checks'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    const value = pick(body(req), ['role', 'kind', 'label', 'content']);
    if (typeof value.content !== 'string' || value.content.length > 10 * 1024 * 1024) {
      return res.status(422).json({ detail: 'Upload a report of at most 10 MB.' });
    }
    return forward(res, user, checkPath(req, '/reports'), 'The report could not be uploaded.',
      { method: 'POST', body: JSON.stringify(value) });
  });

  app.delete('/api/regression/projects/:projectId/checks/:checkId/reports/:reportId', needs('test-checks'), async (req, res) => {
    const user = access(res, req.params.projectId, true); if (!user) return;
    return forward(res, user, checkPath(req, `/reports/${encodeURIComponent(req.params.reportId)}`),
      'The report could not be deleted.', { method: 'DELETE' });
  });

  app.get('/api/regression/projects/:projectId/checks/:checkId/verification', needs('test-checks'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checkPath(req, '/verification'), 'Verification is unavailable.');
  });

  // Weakened tests in the pair (.archcore/agent-test-checks/agent-written-test-checks.spec.md); read only.
  app.get('/api/regression/projects/:projectId/checks/:checkId/test-changes', needs('test-checks'), async (req, res) => {
    const user = access(res, req.params.projectId, false); if (!user) return;
    return forward(res, user, checkPath(req, '/test-changes'), 'Test changes are unavailable.');
  });
}
