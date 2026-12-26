/**
 * Release readiness gate in a browser session (@.archcore/release/release-readiness-gate.spec.md).
 *
 * Readers of the project may read a gate; an operator's read may also start a missing regression check.
 * Recording a baseline (clause 20) and accepting a finding (clause 16) are operator actions in a browser
 * session only: a request carrying an IDE token is refused with 403 (F6), even an operator's own token,
 * because an agent must never approve its own release
 * (@.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md).
 * Only the documented fields are forwarded; the recording user is always the session user.
 */
import type { Express, Request, Response } from 'express';
import { moduleRoutes } from './modules';

type User = { sub: string } | null | undefined;

/** A full Git commit SHA (SHA-1 or SHA-256) and an environment name, as the Python service validates them. */
export const COMMIT_SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
export const ENVIRONMENT = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
// A Git branch name as the Git source accepts it; the API applies the full rule (release-gate-branch-input F3).
const BRANCH = /^(?![-.])(?!.*\.\.)(?!.*\/\/)(?!.*@\{)(?!.*\.lock(?:\/|$))(?!.*\/\.)[A-Za-z0-9._\/-]{1,255}(?<![./])$/;
export const isBranchName = (value: string) => BRANCH.test(value);

/**
 * The gate query for the API (release-gate-branch-input clauses 1-3, F3): an environment, a candidate commit or
 * branch, and optionally a baseline commit or branch. A side never names both. Returns the reason when refused.
 */
export function gateQuery(read: (name: string) => string): URLSearchParams | string {
  const environment = read('environment');
  const candidate = read('candidate'), candidateBranch = read('candidate_branch');
  const baseline = read('baseline'), baselineBranch = read('baseline_branch');
  if (!ENVIRONMENT.test(environment)) return 'Name an environment such as production.';
  if (candidate && candidateBranch) return 'Name the candidate as a commit or a branch, not both.';
  if (baseline && baselineBranch) return 'Name the baseline as a commit or a branch, not both.';
  if (!candidate && !candidateBranch) return 'Name a full candidate commit SHA or a candidate branch.';
  if (candidate && !COMMIT_SHA.test(candidate)) return 'The candidate commit must be a full commit SHA.';
  if (baseline && !COMMIT_SHA.test(baseline)) return 'The baseline commit must be a full commit SHA.';
  if (candidateBranch && !isBranchName(candidateBranch)) return 'The candidate branch is not a valid Git branch name.';
  if (baselineBranch && !isBranchName(baselineBranch)) return 'The baseline branch is not a valid Git branch name.';
  return new URLSearchParams({ ...(candidate ? { candidate } : { candidate_branch: candidateBranch }), environment,
    ...(baseline ? { baseline } : {}), ...(baselineBranch ? { baseline_branch: baselineBranch } : {}) });
}

/** The project's Git token for one request, read through the desktop helper; null when none is saved or reachable. */
export type GitTokenReader = (projectId: string, credentialId: string) => Promise<string | null>;

type HeadDeps = { apiUrl: string; internalSecret: string; gitToken?: GitTokenReader };
type HeadAnswer = { branch: string; head: string | null; state: string; reason: string };

/** The project's Git source (any owner) and its token for this request, or null when it has none. */
async function sourceAndToken(deps: HeadDeps, projectId: string) {
  const listed = await fetch(`${deps.apiUrl}/telemetry/git/sources`,
    { headers: { 'X-Internal-Secret': deps.internalSecret }, signal: AbortSignal.timeout(10_000) });
  const sources = listed.ok ? ((await listed.json().catch(() => ({}))) as any).sources ?? [] : [];
  const source = sources.find((item: any) => item?.project_id === projectId);
  if (!source) return null;
  const token = deps.gitToken ? await deps.gitToken(projectId, source.credential_id).catch(() => null) : null;
  return { source, token };
}

async function branchHead(deps: HeadDeps, projectId: string, context: { source: any; token: string | null },
  branch: string, fetchHead: boolean): Promise<HeadAnswer | null> {
  const response = await fetch(`${deps.apiUrl}/telemetry/git/projects/${encodeURIComponent(projectId)}/branch-head`, {
    method: 'POST', signal: AbortSignal.timeout(20_000),
    headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': context.source.user_id, 'Content-Type': 'application/json' },
    body: JSON.stringify({ branch, ...(context.token ? { token: context.token } : {}), ...(fetchHead ? {} : { fetch: false }) }),
  });
  return response.ok ? await response.json().catch(() => null) as HeadAnswer | null : null;
}

/**
 * Release-gate-branch-input clauses 4-5, 13-14, 19 and F2: for each branch a gate read names, ask the API for its
 * remote head with the project's Git source token, and pass the head on so the gate compares it. In mode `auto`
 * an unindexed head is fetched (and named in `fetching`, so the gate says indexing); in mode `ask` nothing is
 * fetched and the gate answers `branch_not_indexed`. An unreachable remote passes `remote_note`; a project without
 * a Git source passes `git_source=none`. Reads that name only commits are passed through unchanged.
 */
export async function withBranchHeads(deps: HeadDeps, projectId: string, query: URLSearchParams,
  mode: 'auto' | 'ask' = 'auto'): Promise<URLSearchParams> {
  const sides = (['candidate', 'baseline'] as const).filter((side) => query.get(`${side}_branch`));
  if (!sides.length) return query;
  try {
    const context = await sourceAndToken(deps, projectId);
    const result = new URLSearchParams(query);
    if (!context) { result.set('git_source', 'none'); return result; }
    const fetching: string[] = [];
    for (const side of sides) {
      const head = await branchHead(deps, projectId, context, query.get(`${side}_branch`)!, mode === 'auto');
      if (head && ['indexed', 'indexing', 'fetching', 'not_indexed'].includes(head.state) && typeof head.head === 'string') {
        result.set(`${side}_head`, head.head);
        if (head.state === 'fetching') fetching.push(side);
      } else if (head?.state === 'unreachable') {
        result.set('remote_note', String(head.reason || 'The remote could not be read.').slice(0, 240));
      }
    }
    if (fetching.length) result.set('fetching', fetching.join(','));
    return result;
  } catch { return query; }
}

/** Clause 16: fetch and index the named branch heads after the user chose a new revision or a replacement. */
export async function fetchBranches(deps: HeadDeps, projectId: string, branches: string[]): Promise<HeadAnswer[]> {
  const context = await sourceAndToken(deps, projectId);
  if (!context) throw new Error('The project has no Git source to fetch branches from.');
  const answers: HeadAnswer[] = [];
  for (const branch of branches) {
    const head = await branchHead(deps, projectId, context, branch, true);
    answers.push(head ?? { branch, head: null, state: 'unreachable', reason: 'The branch could not be fetched.' });
  }
  return answers;
}

export type BranchRow = { name: string; commit: string | null; indexed_commit: string | null; indexed: boolean; is_default: boolean };
export type BranchList = { branches: BranchRow[]; source: 'remote' | 'indexed_only'; truncated: boolean; reason: string };

/**
 * Release-gate-branch-input clauses 9-10 and F4: the remote's branches (listed with the project's Git token, default
 * first) merged with every branch that has an indexed commit. A branch is indexed when its remote head is its newest
 * indexed commit. Without a token, a helper or a reachable remote, only indexed branches are listed, with the reason.
 */
export async function listBranches(deps: { apiUrl: string; internalSecret: string; gitToken?: GitTokenReader },
  projectId: string, userId: string): Promise<BranchList> {
  const headers = { 'X-Internal-Secret': deps.internalSecret };
  const indexedResponse = await fetch(`${deps.apiUrl}/projects/${encodeURIComponent(projectId)}/release-branches`,
    { headers: { ...headers, 'X-User-Id': userId }, signal: AbortSignal.timeout(10_000) });
  const indexed: Array<{ name: string; indexed_commit: string }> = indexedResponse.ok
    ? ((await indexedResponse.json().catch(() => ({}))) as any).branches ?? [] : [];
  const byName = new Map(indexed.map((row) => [row.name, row.indexed_commit]));
  const indexedOnly = (reason: string): BranchList => ({ source: 'indexed_only', truncated: false, reason,
    branches: [...indexed].sort((a, b) => a.name.localeCompare(b.name))
      .map((row) => ({ name: row.name, commit: null, indexed_commit: row.indexed_commit, indexed: true, is_default: false })) });
  let remote: any = null;
  try {
    const listed = await fetch(`${deps.apiUrl}/telemetry/git/sources`, { headers, signal: AbortSignal.timeout(10_000) });
    const source = (listed.ok ? ((await listed.json().catch(() => ({}))) as any).sources ?? [] : [])
      .find((item: any) => item?.project_id === projectId);
    if (!source) return indexedOnly('The project has no Git source, so only indexed branches are listed.');
    const token = deps.gitToken ? await deps.gitToken(projectId, source.credential_id).catch(() => null) : null;
    const response = await fetch(`${deps.apiUrl}/telemetry/git/inspect`, {
      method: 'POST', signal: AbortSignal.timeout(20_000),
      headers: { ...headers, 'X-User-Id': source.user_id, 'Content-Type': 'application/json' },
      body: JSON.stringify({ repository: source.remote_url || source.repository, ...(token ? { token } : {}) }),
    });
    remote = await response.json().catch(() => ({}));
    if (!response.ok) {
      return indexedOnly(`The repository's branches could not be listed: ${String(remote?.detail || response.status).slice(0, 200)}`);
    }
  } catch {
    return indexedOnly('The repository could not be reached, so only indexed branches are listed.');
  }
  const rows: BranchRow[] = (remote.branches ?? []).map((item: any) => {
    const indexedCommit = byName.get(item.name) ?? null;
    return { name: item.name, commit: item.commit, indexed_commit: indexedCommit, indexed: indexedCommit === item.commit,
      is_default: item.is_default === true };
  });
  const seen = new Set(rows.map((row) => row.name));
  for (const row of indexed) {
    if (!seen.has(row.name)) rows.push({ name: row.name, commit: null, indexed_commit: row.indexed_commit, indexed: true, is_default: false });
  }
  return { branches: rows, source: 'remote', truncated: remote.truncated === true, reason: '' };
}

export interface ReleaseGateDependencies {
  apiUrl: string;
  internalSecret: string;
  gitToken?: GitTokenReader;
  getUser: (res: Response) => User;
  canReadProject: (user: User, projectId: string) => boolean;
  canOperateProject: (user: User, projectId: string) => boolean;
}

const projectPath = (projectId: string) => `/projects/${encodeURIComponent(projectId)}`;

export function registerReleaseGateRoutes(server: Express, deps: ReleaseGateDependencies): void {
  const app = moduleRoutes(server, 'release-gate');
  const access = (req: Request, res: Response, operate: boolean) => {
    if (operate && /^bearer\s+ide_/i.test(req.get('authorization') || '')) {
      res.status(403).json({ detail: 'IDE tokens read release gates only; accept findings and record baselines in the browser.' });
      return null;
    }
    const user = deps.getUser(res);
    if (!user?.sub) { res.status(401).json({ detail: 'Sign in to use the release gate.' }); return null; }
    if (!deps.canReadProject(user, req.params.projectId)) { res.status(403).json({ detail: 'Project access denied.' }); return null; }
    if (operate && !deps.canOperateProject(user, req.params.projectId)) {
      res.status(403).json({ detail: 'Operator access is required to accept findings or record baselines.' });
      return null;
    }
    return user;
  };
  const forward = async (res: Response, user: { sub: string }, path: string, fallback: string,
    init: RequestInit = {}, extra: Record<string, string> = {}) => {
    try {
      const upstream = await fetch(`${deps.apiUrl}${path}`, {
        ...init,
        headers: { 'X-Internal-Secret': deps.internalSecret, 'X-User-Id': user.sub,
          ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...extra },
        signal: AbortSignal.timeout(60_000),
      });
      const data: any = await upstream.json().catch(() => ({ detail: fallback }));
      return res.status(upstream.status).json(data);
    } catch {
      return res.status(502).json({ detail: fallback });
    }
  };
  const text = (value: unknown) => (typeof value === 'string' ? value : '');

  app.get('/api/release/projects/:projectId/branches', async (req, res) => {
    const user = access(req, res, false); if (!user) return;
    try { return res.json(await listBranches(deps, req.params.projectId, user.sub)); }
    catch { return res.status(502).json({ detail: 'The branch list is unavailable.' }); }
  });

  // Fetching a branch head adds revisions, so it is an operator action (clause 16).
  app.post('/api/release/projects/:projectId/branches/fetch', async (req, res) => {
    const user = access(req, res, true); if (!user) return;
    const branches = Array.isArray(req.body?.branches) ? req.body.branches.filter((item: unknown) => typeof item === 'string') : [];
    if (!branches.length || branches.length > 2 || !branches.every(isBranchName)) {
      return res.status(400).json({ detail: 'Name one or two valid branches to fetch.' });
    }
    try { return res.json({ results: await fetchBranches(deps, req.params.projectId, branches) }); }
    catch (cause: any) { return res.status(422).json({ detail: cause?.message || 'The branches could not be fetched.' }); }
  });

  app.get('/api/release/projects/:projectId/gate', async (req, res) => {
    const user = access(req, res, false); if (!user) return;
    const parsed = gateQuery((name) => text(req.query[name]));
    if (typeof parsed === 'string') return res.status(400).json({ detail: parsed });
    // The panel asks before fetching when its revision picker is on an older revision (clauses 13-14).
    const mode = text(req.query.fetch_branches) === 'ask' ? 'ask' : 'auto';
    const query = await withBranchHeads(deps, req.params.projectId, parsed, mode);
    const canStart: Record<string, string> = deps.canOperateProject(user, req.params.projectId) ? { 'X-Release-Can-Start': 'true' } : {};
    return forward(res, user, `${projectPath(req.params.projectId)}/release-gate?${query}`,
      'The release gate is unavailable.', {}, canStart);
  });

  app.put('/api/release/projects/:projectId/baselines/:environment', async (req, res) => {
    const user = access(req, res, true); if (!user) return;
    if (!ENVIRONMENT.test(req.params.environment || '')) return res.status(400).json({ detail: 'Invalid environment name.' });
    const body = { commit_sha: req.body?.commit_sha };
    return forward(res, user, `${projectPath(req.params.projectId)}/release-baselines/${encodeURIComponent(req.params.environment)}`,
      'The baseline could not be recorded.', { method: 'PUT', body: JSON.stringify(body) });
  });

  app.post('/api/release/projects/:projectId/acceptances', async (req, res) => {
    const user = access(req, res, true); if (!user) return;
    const source = req.body && typeof req.body === 'object' ? req.body : {};
    const body = { check_id: source.check_id, finding_id: source.finding_id, reason: source.reason,
      ...(source.days !== undefined ? { days: source.days } : {}) };
    return forward(res, user, `${projectPath(req.params.projectId)}/release-gate/acceptances`,
      'The finding could not be accepted.', { method: 'POST', body: JSON.stringify(body) });
  });
}
