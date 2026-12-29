import 'dotenv/config';
import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import express, { type Request, type Response, type NextFunction } from 'express';
import { isMemberRequest } from './planningRoutes';
import { serverMode } from './serverMode';

type Role = 'viewer' | 'operator' | 'admin';
/** `email_verified`: the provider says the address belongs to this person. Without it, an address proves nothing. */
type User = { sub: string; email?: string; name?: string; email_verified?: boolean };
type Store = {
  sessions: Record<string, { user: User; expires: number }>;
  /** `provider` marks a GitLab or GitHub sign-in; without it the flow belongs to the OIDC issuer. */
  flows: Record<string, { state: string; nonce: string; verifier: string; expires: number; provider?: string }>;
  memberships: Array<{ project_id: string; subject: string; role: Role }>;
  /** Subjects with full access to every project and to data management. */
  global_admins: string[];
  /** Personal tokens IDE extensions use to read contract changes as their owner. Only a hash is kept. */
  ide_tokens: IdeTokenRow[];
  /** Check-in event and calendar feed tokens; only a hash is kept
   * (.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md). */
  checkin_tokens: CheckinTokenRow[];
  /** Access read from GitLab or GitHub at sign-in (.archcore/git-sign-in/git-sign-in.spec.md); hand-given roles stay in `memberships`. */
  git_access: GitAccessRow[];
  /** Projects added from a Git repository, and the repository whose members may open them. */
  git_projects: GitProjectRow[];
};
export type GitAccessRow = {
  project_id: string; subject: string; role: 'viewer' | 'operator'; repository: string; name?: string;
  /** When the provider last confirmed the membership; access pauses GIT_ACCESS_TTL_MS later. */
  checked_at: string;
};
export type GitProjectRow = { project_id: string; repository: string; private: boolean; created_by: string };
type CheckinTokenRow = {
  token_id: string; kind: 'event' | 'feed'; token_sha256: string; name: string;
  /** Event tokens: the project they post for. */
  project_id?: string;
  /** Event tokens: the operator who issued it (their access backs it). Feed tokens: the user whose feed it opens. */
  user: User;
  created_at: string; expires_at: string | null; last_used_at: string | null;
};
type IdeTokenRow = {
  token_id: string; token_sha256: string; user: User; name: string;
  created_at: string; expires_at: string; last_used_at: string | null;
  /** Teammate and CI tokens: the projects the token may read, and who issued it (their access backs the token). */
  projects?: string[]; issued_by?: User;
  /** CI tokens only: the one project the token uploads tool reports for. */
  ci_project?: string;
};
/** Who an IDE token acts for. Teammate and CI tokens carry their project scope and issuer; `ci` marks a CI token. */
export type IdeTokenUser = User & { projects?: string[]; issued_by?: User; ci?: boolean };

export const GIT_ACCESS_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const COOKIE = 'devassistant_session';
const GIT_FLOW_COOKIE = 'devassistant_git_flow';
const FLOW_COOKIE = 'devassistant_oidc_flow';
const SESSION_TTL_MS = Number(process.env.SESSION_TTL_MS || 8 * 60 * 60 * 1000);
const issuer = (process.env.OIDC_ISSUER || '').replace(/\/+$/, '');
const internalIssuer = (process.env.OIDC_INTERNAL_ISSUER || issuer).replace(/\/+$/, '');
const clientId = process.env.OIDC_CLIENT_ID || '';
const clientSecret = process.env.OIDC_CLIENT_SECRET || '';
const redirectUri = process.env.OIDC_REDIRECT_URI || '';
const bootstrapAdmin = process.env.OIDC_BOOTSTRAP_ADMIN_SUB || '';
const sessionSecret = process.env.SESSION_SECRET || '';
const storePath = process.env.AUTH_STORE_PATH || path.join(process.cwd(), 'data', 'auth-store.json');
const secureCookie = process.env.SESSION_COOKIE_SECURE !== 'false';
const developmentUser: User = { sub: 'local-development', name: 'Local development' };
const developmentMode = () => process.env.NODE_ENV === 'development';

export type MembershipChange = { project_id: string; subject: string; role: Role | null };
const membershipListeners: Array<(change: MembershipChange) => void> = [];
const signInListeners: Array<(user: User) => void> = [];
/** Work that follows a stored membership change (project handoff assignments). Never blocks or fails the change. */
export function authOnMembershipChange(listener: (change: MembershipChange) => void): void { membershipListeners.push(listener); }
/** Work that follows a completed sign-in (recording the member's OIDC e-mail). */
export function authOnSignIn(listener: (user: User) => void): void { signInListeners.push(listener); }
function notify<T>(listeners: Array<(value: T) => void>, value: T): void {
  for (const listener of listeners) { try { listener(value); } catch { /* listeners report their own errors */ } }
}
const signOutListeners: Array<(sessionKey: string) => void> = [];
/** Work that follows a sign-out (dropping the session's Git token). */
export function authOnSignOut(listener: (sessionKey: string) => void): void { signOutListeners.push(listener); }
/** Every project membership, for reconciling handoff assignments. Paused Git access counts: a holiday ends no assignment. */
export function authMemberships(): MembershipChange[] { return allMemberships(readStore()); }
function allMemberships(store: Store, gitRows = store.git_access): Array<{ project_id: string; subject: string; role: Role }> {
  const byHand = new Set(store.memberships.map((row) => `${row.project_id}\n${row.subject}`));
  return [...store.memberships, ...gitRows.filter((row) => !byHand.has(`${row.project_id}\n${row.subject}`))]
    .map(({ project_id, subject, role }) => ({ project_id, subject, role }));
}
const gitAccessLive = (row: GitAccessRow, now = Date.now()) => Date.parse(row.checked_at) + GIT_ACCESS_TTL_MS > now;
/** Memberships that give access now: hand-given roles first, then Git access confirmed in the last 7 days. */
function liveMemberships(store: Store) { return allMemberships(store, store.git_access.filter((row) => gitAccessLive(row))); }

function emptyStore(): Store { return { sessions: {}, flows: {}, memberships: [], global_admins: [], ide_tokens: [], checkin_tokens: [], git_access: [], git_projects: [] }; }
function readStore(): Store {
  try {
    const parsed = JSON.parse(fs.readFileSync(storePath, 'utf8')) as Partial<Store>;
    const store = { ...emptyStore(), ...parsed };
    if (!Array.isArray(store.global_admins)) store.global_admins = [];
    if (!Array.isArray(store.ide_tokens)) store.ide_tokens = [];
    if (!Array.isArray(store.checkin_tokens)) store.checkin_tokens = [];
    if (!Array.isArray(store.git_access)) store.git_access = [];
    if (!Array.isArray(store.git_projects)) store.git_projects = [];
    return store;
  } catch { return emptyStore(); }
}
function writeStore(store: Store): void {
  fs.mkdirSync(path.dirname(storePath), { recursive: true });
  const tmp = `${storePath}.${crypto.randomUUID()}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(store), { mode: 0o600 });
  fs.renameSync(tmp, storePath);
  try { fs.chmodSync(storePath, 0o600); } catch { /* best effort on non-POSIX filesystems */ }
}
function configured(): boolean {
  let parsedIssuer: URL;
  let parsedInternalIssuer: URL;
  try {
    parsedIssuer = new URL(issuer);
    parsedInternalIssuer = new URL(internalIssuer);
  } catch { return false; }
  const localIssuer = parsedIssuer.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(parsedIssuer.hostname);
  const internalIsLocal = parsedInternalIssuer.protocol === 'http:' && ['localhost', '127.0.0.1', 'keycloak'].includes(parsedInternalIssuer.hostname);
  return Boolean((parsedIssuer.protocol === 'https:' || localIssuer)
    && (parsedInternalIssuer.protocol === 'https:' || internalIsLocal)
    && parsedIssuer.pathname === parsedInternalIssuer.pathname
    && !parsedIssuer.username && !parsedIssuer.password && !parsedIssuer.search && !parsedIssuer.hash
    && !parsedInternalIssuer.username && !parsedInternalIssuer.password && !parsedInternalIssuer.search && !parsedInternalIssuer.hash
    && clientId && clientSecret && redirectUri && bootstrapAdmin && sessionSecret.length >= 32);
}
function parseCookies(req: Request): Record<string, string> {
  return Object.fromEntries((req.headers.cookie || '').split(';').map((part) => {
    const idx = part.indexOf('=');
    if (idx < 0) return ['', ''];
    try { return [part.slice(0, idx).trim(), decodeURIComponent(part.slice(idx + 1).trim())]; }
    catch { return ['', '']; }
  }).filter(([key]) => key));
}
function sessionKey(sessionId: string): string {
  return crypto.createHmac('sha256', sessionSecret).update(sessionId).digest('hex');
}
function setCookie(res: Response, name: string, value: string, maxAge: number): void {
  const pieces = [`${name}=${encodeURIComponent(value)}`, 'Path=/', 'HttpOnly', 'SameSite=Lax', `Max-Age=${Math.floor(maxAge / 1000)}`];
  if (secureCookie) pieces.push('Secure');
  res.append('Set-Cookie', pieces.join('; '));
}
function clearCookie(res: Response, name: string): void {
  const pieces = [`${name}=`, 'Path=/', 'HttpOnly', 'SameSite=Lax', 'Max-Age=0'];
  if (secureCookie) pieces.push('Secure');
  res.append('Set-Cookie', pieces.join('; '));
}
function sessionUser(req: Request): User | null {
  if (developmentMode()) return developmentUser;
  const sid = parseCookies(req)[COOKIE];
  if (!sid) return null;
  const store = readStore();
  const key = sessionKey(sid);
  const session = store.sessions[key];
  if (!session || session.expires < Date.now()) {
    if (session) { delete store.sessions[key]; writeStore(store); }
    return null;
  }
  return session.user;
}
function roleFor(user: User, projectId: string, store = readStore()): Role | null {
  if (isGlobalAdminIn(user, store)) return 'admin';
  return liveMemberships(store).find((row) => row.project_id === projectId && row.subject === user.sub)?.role ?? null;
}

let discoveryCache: { expires: number; value: any } | null = null;
async function discovery(): Promise<any> {
  if (discoveryCache && discoveryCache.expires > Date.now()) return discoveryCache.value;
  const response = await fetch(`${internalIssuer}/.well-known/openid-configuration`, { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error('OIDC discovery failed');
  const metadata = await response.json();
  if (metadata.issuer !== issuer || !metadata.authorization_endpoint || !metadata.token_endpoint || !metadata.jwks_uri) throw new Error('Invalid OIDC discovery document');
  const internalEndpoint = (endpoint: unknown): string => {
    if (typeof endpoint !== 'string' || !endpoint.startsWith(`${issuer}/`)) throw new Error('Invalid OIDC back-channel endpoint');
    return `${internalIssuer}${endpoint.slice(issuer.length)}`;
  };
  const value = { ...metadata, token_endpoint: internalEndpoint(metadata.token_endpoint), jwks_uri: internalEndpoint(metadata.jwks_uri) };
  discoveryCache = { expires: Date.now() + 10 * 60_000, value };
  return value;
}
function base64url(value: Buffer | string): string { return Buffer.from(value).toString('base64url'); }
async function verifyIdToken(token: string, nonce: string, jwksUri: string): Promise<User> {
  const parts = token.split('.');
  if (parts.length !== 3) throw new Error('Malformed ID token');
  const header = JSON.parse(Buffer.from(parts[0], 'base64url').toString('utf8'));
  const claims = JSON.parse(Buffer.from(parts[1], 'base64url').toString('utf8'));
  if (!['RS256', 'PS256', 'ES256'].includes(header.alg) || !header.kid) throw new Error('Unsupported ID token signing algorithm');
  const jwksResponse = await fetch(jwksUri, { headers: { Accept: 'application/json' } });
  if (!jwksResponse.ok) throw new Error('OIDC key lookup failed');
  const jwks = await jwksResponse.json() as { keys?: any[] };
  const jwk = jwks.keys?.find((key) => key.kid === header.kid && (!key.use || key.use === 'sig') && (!key.alg || key.alg === header.alg));
  if (!jwk) throw new Error('OIDC signing key was not found');
  const publicKey = crypto.createPublicKey({ key: jwk, format: 'jwk' });
  const digest = header.alg === 'ES256' ? 'sha256' : 'RSA-SHA256';
  const signedBytes = Buffer.from(`${parts[0]}.${parts[1]}`);
  const signature = Buffer.from(parts[2], 'base64url');
  const valid = header.alg === 'PS256'
    ? crypto.verify(digest, signedBytes, { key: publicKey, padding: crypto.constants.RSA_PKCS1_PSS_PADDING, saltLength: 32 }, signature)
    : header.alg === 'ES256'
      ? crypto.verify(digest, signedBytes, { key: publicKey, dsaEncoding: 'ieee-p1363' }, signature)
      : crypto.verify(digest, signedBytes, publicKey, signature);
  const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  if (!valid || claims.iss !== issuer || !aud.includes(clientId) || (claims.azp && claims.azp !== clientId)
      || !Number.isFinite(claims.exp) || !Number.isFinite(claims.iat)
      || claims.exp <= Date.now() / 1000 || claims.iat > Date.now() / 1000 + 60 || claims.nonce !== nonce || typeof claims.sub !== 'string') {
    throw new Error('ID token validation failed');
  }
  return { sub: claims.sub, email: claims.email, name: claims.name, email_verified: claims.email_verified === true };
}

export function installOidcAuth(app: express.Express): void {
  const router = express.Router();
  router.get('/login', async (_req, res) => {
    if (!configured()) return res.status(503).json({ error: 'OIDC authentication is not configured.' });
    try {
      const provider = await discovery();
      const flowId = crypto.randomBytes(32).toString('base64url');
      const state = crypto.randomBytes(32).toString('base64url');
      const nonce = crypto.randomBytes(32).toString('base64url');
      const verifier = crypto.randomBytes(48).toString('base64url');
      const store = readStore();
      store.flows[flowId] = { state, nonce, verifier, expires: Date.now() + 10 * 60_000 };
      writeStore(store);
      setCookie(res, FLOW_COOKIE, flowId, 10 * 60_000);
      const url = new URL(provider.authorization_endpoint);
      url.search = new URLSearchParams({ response_type: 'code', client_id: clientId, redirect_uri: redirectUri,
        scope: 'openid profile email', state, nonce, code_challenge: base64url(crypto.createHash('sha256').update(verifier).digest()), code_challenge_method: 'S256' }).toString();
      return res.redirect(url.toString());
    } catch { return res.status(502).json({ error: 'OIDC provider could not be reached.' }); }
  });
  router.get('/callback', async (req, res) => {
    const flowId = parseCookies(req)[FLOW_COOKIE];
    const store = readStore();
    const flow = flowId ? store.flows[flowId] : undefined;
    if (!configured() || !flow || flow.provider || flow.expires < Date.now() || req.query.state !== flow.state || typeof req.query.code !== 'string') {
      return res.status(401).send('OIDC sign-in could not be validated. Please restart sign-in.');
    }
    delete store.flows[flowId!];
    writeStore(store);
    try {
      const provider = await discovery();
      const authMethods = provider.token_endpoint_auth_methods_supported || ['client_secret_basic'];
      const tokenForm = new URLSearchParams({ grant_type: 'authorization_code', code: String(req.query.code), redirect_uri: redirectUri,
        client_id: clientId, code_verifier: flow.verifier });
      const tokenHeaders: Record<string, string> = { 'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json' };
      if (authMethods.includes('client_secret_post')) tokenForm.set('client_secret', clientSecret);
      else if (authMethods.includes('client_secret_basic')) {
        tokenHeaders.Authorization = `Basic ${Buffer.from(`${encodeURIComponent(clientId)}:${encodeURIComponent(clientSecret)}`).toString('base64')}`;
      } else throw new Error('Unsupported OIDC token endpoint authentication method');
      const tokenResponse = await fetch(provider.token_endpoint, { method: 'POST', headers: tokenHeaders, body: tokenForm });
      const tokens = await tokenResponse.json() as any;
      if (!tokenResponse.ok || typeof tokens.id_token !== 'string') throw new Error('Code exchange failed');
      const user = await verifyIdToken(tokens.id_token, flow.nonce, provider.jwks_uri);
      authStartSession(res, user);
      clearCookie(res, FLOW_COOKIE);
      return res.redirect('/');
    } catch { clearCookie(res, FLOW_COOKIE); return res.status(401).send('OIDC sign-in failed. Please restart sign-in.'); }
  });
  router.post('/logout', (req, res) => {
    const sid = parseCookies(req)[COOKIE];
    const store = readStore();
    if (sid) delete store.sessions[sessionKey(sid)];
    writeStore(store);
    if (sid) notify(signOutListeners, sessionKey(sid));
    clearCookie(res, COOKIE);
    res.json({ success: true });
  });
  // `just reset-password` ends the account's sessions: a new password must not leave the old sign-in open.
  router.delete('/internal/sessions/:subject', (req, res) => {
    const expected = Buffer.from(process.env.RAG_CALLBACK_SECRET || '');
    const provided = Buffer.from(req.get('x-internal-secret') || '');
    if (expected.length < 32 || expected.length !== provided.length || !crypto.timingSafeEqual(expected, provided)) {
      return res.status(401).json({ error: 'Internal service credentials required.' });
    }
    const store = readStore();
    const keys = Object.keys(store.sessions).filter((key) => store.sessions[key].user.sub === req.params.subject);
    for (const key of keys) delete store.sessions[key];
    writeStore(store);
    for (const key of keys) notify(signOutListeners, key);
    res.json({ ended: keys.length, sign_in_required: !developmentMode() });
  });
  router.get('/me', (req, res) => {
    const user = sessionUser(req);
    if (!user) return res.status(401).json({ error: 'Authentication required.' });
    const store = readStore();
    const projects: Array<{ project_id: string; role: Role }> = liveMemberships(store).filter((row) => row.subject === user.sub).map(({ project_id, role }) => ({ project_id, role }));
    const globalAdmin = isGlobalAdminIn(user, store);
    if (globalAdmin) projects.push({ project_id: '*', role: 'admin' });
    res.json({ user, projects, globalAdmin, developmentMode: developmentMode() });
  });
  router.get('/global-admins', (req, res) => {
    const user = sessionUser(req);
    if (!user) return res.status(401).json({ error: 'Authentication required.' });
    const store = readStore();
    if (!isGlobalAdminIn(user, store)) return res.status(403).json({ error: 'Global administrator access required.' });
    res.json({ admins: globalAdminRows(store), known_users: knownUsers(store) });
  });
  router.put('/global-admins/:subject', (req, res) => {
    const user = sessionUser(req);
    if (!user) return res.status(401).json({ error: 'Authentication required.' });
    const store = readStore();
    if (!isGlobalAdminIn(user, store)) return res.status(403).json({ error: 'Global administrator access required.' });
    const subject = req.params.subject.trim();
    if (!subject || subject.length > 256) return res.status(400).json({ error: 'Invalid subject.' });
    if (!store.global_admins.includes(subject)) store.global_admins.push(subject);
    writeStore(store);
    res.json({ admins: globalAdminRows(store) });
  });
  router.delete('/global-admins/:subject', (req, res) => {
    const user = sessionUser(req);
    if (!user) return res.status(401).json({ error: 'Authentication required.' });
    const store = readStore();
    if (!isGlobalAdminIn(user, store)) return res.status(403).json({ error: 'Global administrator access required.' });
    const subject = req.params.subject;
    if (subject === bootstrapAdmin) return res.status(409).json({ error: 'The bootstrap administrator is set by OIDC_BOOTSTRAP_ADMIN_SUB and cannot be removed here.' });
    const remaining = store.global_admins.filter((row) => row !== subject);
    if (!bootstrapAdmin && remaining.length === 0) return res.status(409).json({ error: 'The last global administrator cannot be removed.' });
    store.global_admins = remaining;
    writeStore(store);
    res.json({ admins: globalAdminRows(store) });
  });
  router.get('/projects/:projectId/members', (req, res) => {
    const user = sessionUser(req);
    if (!user || roleFor(user, req.params.projectId) !== 'admin') return res.status(user ? 403 : 401).json({ error: 'Project admin access required.' });
    res.json({ members: projectMembers(readStore(), req.params.projectId) });
  });
  router.put('/projects/:projectId/members/:subject', express.json(), (req, res) => {
    const user = sessionUser(req);
    if (!user || roleFor(user, req.params.projectId) !== 'admin') return res.status(user ? 403 : 401).json({ error: 'Project admin access required.' });
    const role = req.body?.role as Role;
    if (!['viewer', 'operator', 'admin'].includes(role) || !req.params.subject || req.params.subject.length > 256) return res.status(400).json({ error: 'Invalid project membership.' });
    const store = readStore();
    store.memberships = store.memberships.filter((row) => !(row.project_id === req.params.projectId && row.subject === req.params.subject));
    store.memberships.push({ project_id: req.params.projectId, subject: req.params.subject, role });
    writeStore(store);
    notify(membershipListeners, { project_id: req.params.projectId, subject: req.params.subject, role });
    res.json({ success: true });
  });
  router.delete('/projects/:projectId/members/:subject', (req, res) => {
    const user = sessionUser(req);
    if (!user || roleFor(user, req.params.projectId) !== 'admin') return res.status(user ? 403 : 401).json({ error: 'Project admin access required.' });
    const store = readStore();
    const existed = store.memberships.some((row) => row.project_id === req.params.projectId && row.subject === req.params.subject);
    store.memberships = store.memberships.filter((row) => !(row.project_id === req.params.projectId && row.subject === req.params.subject));
    const fromGit = store.git_access.find((row) => row.project_id === req.params.projectId && row.subject === req.params.subject);
    // Git would grant it again at the next sign-in, so removing it here would only look like it worked.
    if (!existed && fromGit) return res.status(409).json({ error: 'This access comes from Git. Remove the person from the repository there.' });
    writeStore(store);
    if (existed) notify(membershipListeners, { project_id: req.params.projectId, subject: req.params.subject, role: fromGit?.role ?? null });
    res.json({ success: true });
  });
  app.use('/api/auth', router);
  app.use('/api', (req: Request, res: Response, next: NextFunction) => {
    if (req.method === 'OPTIONS') return next();
    if (!developmentMode() && !configured()) return res.status(503).json({ error: 'OIDC authentication is not configured.' });
    const user = sessionUser(req);
    if (!user) return res.status(401).json({ error: 'Authentication required.' });
    (res.locals as any).authUser = user;
    if (req.method === 'POST' && req.path === '/bug-reporting/events') return next();
    // app.use() never fills route params, so the project in the URL path is read here directly.
    const scope = requestProjectScope(req.path, req.body?.project_id, req.query.project_id);
    if ('error' in scope) return res.status(400).json({ error: scope.error });
    const projectId = scope.projectId;
    // Settings, logs and saved analyses cover the whole server. Naming one's own project must not open them.
    if (serverWide(req.method, req.path) && !isAdmin(user)) return res.status(403).json({ error: 'Administrator access required.' });
    const readOnlyPost = ['/query', '/query/stream', '/query/result', '/answer', '/code/read', '/code/impact'].includes(req.path)
      || /^\/query\/[^/]+\/evaluate$/.test(req.path)
      || /^\/projects\/[^/]+\/route-callers\/?$/i.test(req.path);   // only a POST because it carries a list of routes
    if (req.method === 'POST' && req.path === '/runtime/setup-authorization') {
      if (!authCanRunRuntimeSetup(user)) return res.status(403).json({ error: 'Operator or administrator access is required to set up Runtime.' });
      return next();
    }
    // A user manages their own IDE tokens; the routes check ownership and the application origin.
    if (req.path === '/ide-tokens' || req.path.startsWith('/ide-tokens/')) return next();
    // Adding a project from Git: the route checks the repository role, the project ID and the application origin.
    if (/^\/git-projects(\/repositories)?\/?$/i.test(req.path)) return next();
    // A member manages only their own commit addresses; the handoff service scopes them to the caller.
    if (req.path === '/handoff/identities') return next();
    const safeRequest = ['GET', 'HEAD'].includes(req.method);
    if (req.path.startsWith('/data-admin') && !safeRequest && !authIsGlobalAdmin(user)) {
      return res.status(403).json({ error: 'Global administrator access required.' });
    }
    if (projectId) {
      const role = roleFor(user, projectId);
      if (!role) return res.status(403).json({ error: 'Project access denied.' });
      if (!['GET', 'HEAD'].includes(req.method) && !(req.method === 'POST' && readOnlyPost) && !isMemberRequest(req.method, req.path) && role === 'viewer') {
        return res.status(403).json({ error: 'Operator access required.' });
      }
    } else {
      const safeMethod = ['GET', 'HEAD'].includes(req.method);
      if (!safeMethod && !(req.method === 'POST' && readOnlyPost) && !isAdmin(user)) {
        return res.status(403).json({ error: 'Project scope or administrator access is required.' });
      }
    }
    next();
  });
}

const SERVER_WIDE = /^\/(config|runtime\/settings|logs|analysis|evaluator)(\/|$)/i;
const SERVER_WIDE_WRITES = /^\/(tools|chat\/system-prompt|framework-updates|lmstudio|health\/test|docretrieval|structure|code\/index|embeddings\/rebuild-route-feedback)(\/|$)/i;
/** Whether a request reaches data or settings of the whole server, whatever project it names. Express ignores case, so this does too. */
export function serverWide(method: string, requestPath: string): boolean {
  return SERVER_WIDE.test(requestPath) || (!['GET', 'HEAD'].includes(method) && SERVER_WIDE_WRITES.test(requestPath));
}

// ── GitLab and GitHub sign-in (.archcore/git-sign-in/git-sign-in.spec.md) ──

export function authConfigured(): boolean { return configured(); }

/** Start a browser session for a verified user. Returns the key the session is stored under. */
export function authStartSession(res: Response, user: User): string {
  const sid = crypto.randomBytes(32).toString('base64url');
  const store = readStore();
  const key = sessionKey(sid);
  store.sessions[key] = { user, expires: Date.now() + SESSION_TTL_MS };
  writeStore(store);
  setCookie(res, COOKIE, sid, SESSION_TTL_MS);
  notify(signInListeners, user);
  return key;
}
/** The key of the request's session, or null without a session cookie. */
export function authSessionKey(req: Request): string | null {
  const sid = parseCookies(req)[COOKIE];
  return sid ? sessionKey(sid) : null;
}

/** A sign-in flow for one Git provider: the state and PKCE verifier stay here, tied to this browser by a cookie. */
export function authStartGitFlow(res: Response, provider: string): { state: string; challenge: string } {
  const flowId = crypto.randomBytes(32).toString('base64url');
  const state = crypto.randomBytes(32).toString('base64url');
  const verifier = crypto.randomBytes(48).toString('base64url');
  const store = readStore();
  for (const [id, flow] of Object.entries(store.flows)) if (flow.expires < Date.now()) delete store.flows[id];
  store.flows[flowId] = { state, nonce: '', verifier, provider, expires: Date.now() + 10 * 60_000 };
  writeStore(store);
  setCookie(res, GIT_FLOW_COOKIE, flowId, 10 * 60_000);
  return { state, challenge: base64url(crypto.createHash('sha256').update(verifier).digest()) };
}
/** The verifier of a returning Git flow, once; null when the flow, provider or state does not match or has expired. */
export function authTakeGitFlow(req: Request, res: Response, provider: string, state: unknown): string | null {
  const flowId = parseCookies(req)[GIT_FLOW_COOKIE];
  const store = readStore();
  const flow = flowId && Object.hasOwn(store.flows, flowId) ? store.flows[flowId] : undefined;
  clearCookie(res, GIT_FLOW_COOKIE);
  if (!flow || flow.provider !== provider) return null;
  delete store.flows[flowId];
  writeStore(store);
  return flow.expires >= Date.now() && flow.state === state ? flow.verifier : null;
}

/** One repository's answer for a user: their role, null when Git says they are not a member, undefined when it could not be asked. */
export type GitCheck = { project_id: string; repository: string; role: 'viewer' | 'operator' | null | undefined };
/**
 * Replace what Git grants a user with fresh answers. An unanswered check keeps the old row and its date, so an
 * outage neither removes nor extends access; anything not checked any more (source gone or no longer trusted) goes.
 */
export function authReplaceGitAccess(user: User, checks: GitCheck[]): void {
  const store = readStore();
  const before = allMemberships(store).filter((row) => row.subject === user.sub);
  const old = store.git_access.filter((row) => row.subject === user.sub);
  const next: GitAccessRow[] = [];
  for (const projectId of new Set(checks.map((check) => check.project_id))) {
    const mine = checks.filter((check) => check.project_id === projectId);
    const granted = mine.find((check) => check.role === 'operator') ?? mine.find((check) => check.role === 'viewer');
    if (granted?.role) {
      next.push({ project_id: projectId, subject: user.sub, role: granted.role, repository: granted.repository,
        ...(user.name ? { name: user.name } : {}), checked_at: new Date().toISOString() });
      continue;
    }
    const kept = old.find((row) => row.project_id === projectId
      && mine.some((check) => check.role === undefined && check.repository === row.repository));
    if (kept) next.push(kept);
  }
  store.git_access = [...store.git_access.filter((row) => row.subject !== user.sub), ...next];
  writeStore(store);
  const after = allMemberships(store).filter((row) => row.subject === user.sub);
  for (const row of after) {
    if (before.find((old) => old.project_id === row.project_id)?.role !== row.role) notify(membershipListeners, row);
  }
  for (const row of before) {
    if (!after.some((now) => now.project_id === row.project_id)) notify(membershipListeners, { ...row, role: null });
  }
}
/** Record a project added from Git and its creator's access. */
export function authAddGitProject(user: User, project: Omit<GitProjectRow, 'created_by'>): void {
  const store = readStore();
  store.git_projects = [...store.git_projects.filter((row) => row.project_id !== project.project_id), { ...project, created_by: user.sub }];
  store.git_access = store.git_access.filter((row) => !(row.project_id === project.project_id && row.subject === user.sub));
  store.git_access.push({ project_id: project.project_id, subject: user.sub, role: 'operator', repository: project.repository,
    ...(user.name ? { name: user.name } : {}), checked_at: new Date().toISOString() });
  writeStore(store);
  notify(membershipListeners, { project_id: project.project_id, subject: user.sub, role: 'operator' });
}
export function authGitProject(projectId: string): GitProjectRow | null {
  return readStore().git_projects.find((row) => row.project_id === projectId) ?? null;
}
/** Whether any role, token or Git record already names this project. */
export function authKnowsProject(projectId: string): boolean {
  const store = readStore();
  const same = (value?: string) => value?.toLowerCase() === projectId.toLowerCase();
  return [...store.memberships, ...store.git_access, ...store.git_projects, ...store.checkin_tokens].some((row) => same(row.project_id))
    || store.ide_tokens.some((row) => same(row.ci_project) || row.projects?.some(same));
}
/**
 * Whether members of this source's repository may open its project. An operator can connect any repository, so only
 * an administrator's source counts, or the repository a project was added from.
 */
export function authTrustsGitSource(source: { project_id: string; user_id: string; repository: string }): boolean {
  const store = readStore();
  return source.user_id === developmentUser.sub || roleFor({ sub: source.user_id }, source.project_id, store) === 'admin'
    || store.git_projects.some((row) => row.project_id === source.project_id && row.repository === source.repository);
}
/** A project's members for its administrators; `git` tells access read from Git from a hand-given role. */
function projectMembers(store: Store, projectId: string) {
  const fromGit = store.git_access.filter((row) => row.project_id === projectId);
  return allMemberships(store).filter((row) => row.project_id === projectId).map(({ subject, role }) => {
    const row = fromGit.find((candidate) => candidate.subject === subject);
    const byHand = store.memberships.some((candidate) => candidate.project_id === projectId && candidate.subject === subject);
    return { subject, role, ...(row?.name ? { name: row.name } : {}),
      ...(row && !byHand ? { git: { provider: subject.split(':')[0], checked_at: row.checked_at, active: gitAccessLive(row) } } : {}) };
  });
}

/**
 * The project a request acts on. The URL path wins; a different project_id in the body or query is
 * refused, so a role in one project cannot authorize a write to another.
 */
export function requestProjectScope(requestPath: string, bodyProject: unknown, queryProject: unknown): { projectId: string } | { error: string } {
  let pathProject = '';
  // `/projects/scope` lists the caller's own projects; `scope` is no project there. The route filters by role.
  const match = /^\/projects\/scope\/?$/i.test(requestPath) ? null : /\/projects\/([^/]+)/i.exec(requestPath);
  if (match) {
    try { pathProject = decodeURIComponent(match[1]).trim(); } catch { return { error: 'Invalid project identity.' }; }
  }
  const others = [bodyProject, queryProject]
    .filter((value) => value !== undefined && value !== null && value !== '')
    .map((value) => String(value).trim());
  if (pathProject && others.some((value) => value !== pathProject)) return { error: 'The request names two different projects.' };
  return { projectId: pathProject || others[0] || '' };
}

export function authRoleFor(user: User, projectId: string): Role | null { return roleFor(user, projectId); }

// ── IDE tokens (@.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md) ──

export const IDE_TOKEN_TTL_MS = 90 * 24 * 60 * 60 * 1000;
export const MAX_IDE_TOKENS_PER_USER = 20;
const IDE_TOKEN = /^ide_([0-9a-f]{24})\.([A-Za-z0-9_-]{43})$/;
const sha256 = (value: string) => crypto.createHash('sha256').update(value).digest('hex');
const publicToken = ({ token_sha256: _hash, user, issued_by: issuer, ci_project: ciProject, ...row }: IdeTokenRow) =>
  ({ ...row, kind: ciProject ? 'ci' as const : issuer ? 'teammate' as const : 'personal' as const,
    ...(issuer && !ciProject ? { teammate: user.name } : {}), ...(issuer ? { issued_by: issuer.name || issuer.email || issuer.sub } : {}) });
/** The user who manages a token: its owner, or for a teammate token, its issuer. */
const managerOf = (row: IdeTokenRow) => (row.issued_by ?? row.user).sub;

/** `Bearer ide_<id>.<secret>` → its parts, or null. */
export function parseIdeToken(header: string | undefined): { tokenId: string; token: string } | null {
  const match = /^Bearer (\S+)$/.exec(header || '');
  const parts = match && IDE_TOKEN.exec(match[1]);
  return parts ? { tokenId: parts[1], token: match![1] } : null;
}

/** A new token for the user. The token text is returned once and never stored. */
function storeNewToken(manager: User, build: (tokenId: string, tokenHash: string, now: number) => IdeTokenRow) {
  const store = readStore();
  const now = Date.now();
  store.ide_tokens = store.ide_tokens.filter((row) => Date.parse(row.expires_at) > now);
  if (store.ide_tokens.filter((row) => managerOf(row) === manager.sub).length >= MAX_IDE_TOKENS_PER_USER) {
    throw new Error(`You already manage ${MAX_IDE_TOKENS_PER_USER} IDE tokens. Revoke one first.`);
  }
  const tokenId = crypto.randomBytes(12).toString('hex');
  const token = `ide_${tokenId}.${crypto.randomBytes(32).toString('base64url')}`;
  const row = build(tokenId, sha256(token), now);
  store.ide_tokens.push(row);
  writeStore(store);
  return { token, row: publicToken(row) };
}

/** A new token for the user. The token text is returned once and never stored. */
export function authCreateIdeToken(user: User, name: string): { token: string; row: ReturnType<typeof publicToken> } {
  return storeNewToken(user, (tokenId, tokenHash, now) => ({
    token_id: tokenId, token_sha256: tokenHash, user: { sub: user.sub, email: user.email, name: user.name },
    name: name.trim().slice(0, 80) || 'IDE', created_at: new Date(now).toISOString(),
    expires_at: new Date(now + IDE_TOKEN_TTL_MS).toISOString(), last_used_at: null }));
}

/**
 * A token for a teammate who has no account here (for example a front-end developer on another network).
 * It reads only `projects`, and only while the issuer can still access each of them.
 */
export function authIssueTeammateToken(issuer: User, teammate: string, projects: string[]): { token: string; row: ReturnType<typeof publicToken> } {
  const label = teammate.trim().slice(0, 80) || 'Teammate';
  return storeNewToken(issuer, (tokenId, tokenHash, now) => ({
    token_id: tokenId, token_sha256: tokenHash, user: { sub: `ide-teammate:${tokenId}`, name: label },
    name: label, created_at: new Date(now).toISOString(), expires_at: new Date(now + IDE_TOKEN_TTL_MS).toISOString(),
    last_used_at: null, projects: [...new Set(projects)].sort(),
    issued_by: { sub: issuer.sub, email: issuer.email, name: issuer.name } }));
}

/**
 * A CI token for one project. It uploads tool reports for a commit, while its issuer keeps access.
 */
export function authIssueCiToken(issuer: User, projectId: string): { token: string; row: ReturnType<typeof publicToken> } {
  const label = `CI for ${projectId}`;
  return storeNewToken(issuer, (tokenId, tokenHash, now) => ({
    token_id: tokenId, token_sha256: tokenHash, user: { sub: `ide-ci:${tokenId}`, name: label },
    name: label, created_at: new Date(now).toISOString(), expires_at: new Date(now + IDE_TOKEN_TTL_MS).toISOString(),
    last_used_at: null, projects: [projectId], ci_project: projectId,
    issued_by: { sub: issuer.sub, email: issuer.email, name: issuer.name } }));
}

/** Whether the user may manage a project; CI tokens are managed by every administrator of their project. */
type ManagesProject = (projectId: string) => boolean;
const manages = (row: IdeTokenRow, user: User, managesProject?: ManagesProject) =>
  managerOf(row) === user.sub || Boolean(row.ci_project && managesProject?.(row.ci_project));

/** The user's own tokens, the teammate tokens they issued, and the CI tokens of projects they administer. */
export function authListIdeTokens(user: User, managesProject?: ManagesProject): Array<ReturnType<typeof publicToken>> {
  return readStore().ide_tokens.filter((row) => manages(row, user, managesProject)).map(publicToken);
}

export function authRevokeIdeToken(user: User, tokenId: string, managesProject?: ManagesProject): boolean {
  const store = readStore();
  const kept = store.ide_tokens.filter((row) => !(row.token_id === tokenId && manages(row, user, managesProject)));
  if (kept.length === store.ide_tokens.length) return false;
  store.ide_tokens = kept;
  writeStore(store);
  return true;
}

/** The user an `Authorization: Bearer ide_…` header acts for, or null when missing, wrong, expired, or revoked. */
export function authUserForIdeToken(header: string | undefined): IdeTokenUser | null {
  const parsed = parseIdeToken(header);
  if (!parsed) return null;
  const store = readStore();
  const row = store.ide_tokens.find((candidate) => candidate.token_id === parsed.tokenId);
  if (!row || Date.parse(row.expires_at) <= Date.now()) return null;
  const expected = Buffer.from(row.token_sha256, 'hex');
  const given = Buffer.from(sha256(parsed.token), 'hex');
  if (expected.length !== given.length || !crypto.timingSafeEqual(expected, given)) return null;
  // Recorded at most once a minute, so a long-lived stream does not rewrite the store constantly.
  if (!row.last_used_at || Date.now() - Date.parse(row.last_used_at) > 60_000) {
    row.last_used_at = new Date().toISOString();
    writeStore(store);
  }
  if (!row.issued_by) return row.user;
  return { ...row.user, projects: row.projects ?? [], issued_by: row.issued_by, ...(row.ci_project ? { ci: true } : {}) };
}
/** Whether a request comes from a signed-in browser or a valid IDE or CI token, for checks before the session guard. */
export function authIsKnownCaller(req: Request): boolean {
  return Boolean(sessionUser(req) || authUserForIdeToken(req.headers.authorization));
}

// ── Check-in event and feed tokens (.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md) ──

export const EVENT_TOKEN_TTL_MS = 365 * 24 * 60 * 60 * 1000;
export const MAX_EVENT_TOKENS_PER_PROJECT = 20;
const CHECKIN_TOKEN = /^(evt|cal)_([0-9a-f]{24})\.([A-Za-z0-9_-]{43})$/;
const liveCheckinTokens = (store: Store, now = Date.now()) =>
  store.checkin_tokens.filter((row) => !row.expires_at || Date.parse(row.expires_at) > now);
const publicEventToken = (row: CheckinTokenRow) => ({
  token_id: row.token_id, name: row.name, project_id: row.project_id, issued_by: row.user.name || row.user.email || row.user.sub,
  created_at: row.created_at, expires_at: row.expires_at, last_used_at: row.last_used_at });

/** The stored row a token text names, after a constant-time hash check; null when unknown, expired or of another kind. */
function checkinTokenRow(store: Store, text: string, kind: CheckinTokenRow['kind']): CheckinTokenRow | null {
  const parts = CHECKIN_TOKEN.exec(text);
  if (!parts || (parts[1] === 'evt') !== (kind === 'event')) return null;
  const row = liveCheckinTokens(store).find((candidate) => candidate.token_id === parts[2] && candidate.kind === kind);
  if (!row) return null;
  const expected = Buffer.from(row.token_sha256, 'hex');
  const given = Buffer.from(sha256(text), 'hex');
  if (expected.length !== given.length || !crypto.timingSafeEqual(expected, given)) return null;
  if (!row.last_used_at || Date.now() - Date.parse(row.last_used_at) > 60_000) {
    row.last_used_at = new Date().toISOString();
    writeStore(store);
  }
  return row;
}

/** A token that lets scripts post custom check-in events for one project. The text is returned once, never stored. */
export function authIssueEventToken(issuer: User, projectId: string, name: string) {
  const store = readStore();
  const now = Date.now();
  store.checkin_tokens = liveCheckinTokens(store, now);
  if (store.checkin_tokens.filter((row) => row.kind === 'event' && row.project_id === projectId).length >= MAX_EVENT_TOKENS_PER_PROJECT) {
    throw new Error(`This project already has ${MAX_EVENT_TOKENS_PER_PROJECT} event tokens. Revoke one first.`);
  }
  const tokenId = crypto.randomBytes(12).toString('hex');
  const token = `evt_${tokenId}.${crypto.randomBytes(32).toString('base64url')}`;
  const row: CheckinTokenRow = { token_id: tokenId, kind: 'event', token_sha256: sha256(token),
    name: name.trim().slice(0, 80) || 'Event sender', project_id: projectId,
    user: { sub: issuer.sub, email: issuer.email, name: issuer.name }, created_at: new Date(now).toISOString(),
    expires_at: new Date(now + EVENT_TOKEN_TTL_MS).toISOString(), last_used_at: null };
  store.checkin_tokens.push(row);
  writeStore(store);
  return { token, row: publicEventToken(row) };
}

export function authListEventTokens(projectId: string) {
  return liveCheckinTokens(readStore()).filter((row) => row.kind === 'event' && row.project_id === projectId).map(publicEventToken);
}

export function authRevokeEventToken(projectId: string, tokenId: string): boolean {
  const store = readStore();
  const kept = store.checkin_tokens.filter((row) => !(row.kind === 'event' && row.project_id === projectId && row.token_id === tokenId));
  if (kept.length === store.checkin_tokens.length) return false;
  store.checkin_tokens = kept;
  writeStore(store);
  return true;
}

/** The project and issuer an `Authorization: Bearer evt_…` header posts for, or null. */
export function authEventTokenFor(header: string | undefined): { project_id: string; issuer: User; token_id: string } | null {
  const match = /^Bearer (\S+)$/.exec(header || '');
  if (!match) return null;
  const row = checkinTokenRow(readStore(), match[1], 'event');
  return row && row.project_id ? { project_id: row.project_id, issuer: row.user, token_id: row.token_id } : null;
}

/** A personal calendar feed token; a new one replaces the user's previous one. The text is returned once. */
export function authIssueFeedToken(user: User): { token: string; created_at: string } {
  const store = readStore();
  store.checkin_tokens = liveCheckinTokens(store).filter((row) => !(row.kind === 'feed' && row.user.sub === user.sub));
  const tokenId = crypto.randomBytes(12).toString('hex');
  const token = `cal_${tokenId}.${crypto.randomBytes(32).toString('base64url')}`;
  const createdAt = new Date().toISOString();
  store.checkin_tokens.push({ token_id: tokenId, kind: 'feed', token_sha256: sha256(token), name: 'Calendar feed',
    user: { sub: user.sub, email: user.email, name: user.name }, created_at: createdAt, expires_at: null, last_used_at: null });
  writeStore(store);
  return { token, created_at: createdAt };
}

export function authFeedTokenStatus(user: User): { created_at: string; last_used_at: string | null } | null {
  const row = readStore().checkin_tokens.find((candidate) => candidate.kind === 'feed' && candidate.user.sub === user.sub);
  return row ? { created_at: row.created_at, last_used_at: row.last_used_at } : null;
}

export function authRevokeFeedToken(user: User): boolean {
  const store = readStore();
  const kept = store.checkin_tokens.filter((row) => !(row.kind === 'feed' && row.user.sub === user.sub));
  if (kept.length === store.checkin_tokens.length) return false;
  store.checkin_tokens = kept;
  writeStore(store);
  return true;
}

/** The user whose feed a `cal_…` token opens, or null when unknown or revoked. */
export function authUserForFeedToken(token: string): User | null {
  return checkinTokenRow(readStore(), token, 'feed')?.user ?? null;
}

export function authStoreSnapshot(): Store { return readStore(); }
/** Projects the user holds any role in (global admins see every project through other checks). */
export function authProjectsFor(user: User | null | undefined): string[] {
  if (!user) return [];
  return [...new Set(liveMemberships(readStore()).filter((row) => row.subject === user.sub).map((row) => row.project_id))];
}
/** Drop every membership of a purged project so a later project with the same id starts with no members. */
export function authRemoveProjectMemberships(projectId: string): void {
  const store = readStore();
  const kept = store.memberships.filter((row) => row.project_id !== projectId);
  const gitAccess = store.git_access.filter((row) => row.project_id !== projectId);
  const gitProjects = store.git_projects.filter((row) => row.project_id !== projectId);
  if (kept.length === store.memberships.length && gitAccess.length === store.git_access.length
      && gitProjects.length === store.git_projects.length) return;
  store.memberships = kept;
  store.git_access = gitAccess;
  store.git_projects = gitProjects;
  writeStore(store);
}
export function authIsBootstrapAdmin(user: User): boolean {
  return Boolean((developmentMode() && user.sub === developmentUser.sub) || (bootstrapAdmin && user.sub === bootstrapAdmin));
}
/** Bootstrap admin, development user, or a subject on the stored global admin list. */
export function authIsGlobalAdmin(user: User | null | undefined): boolean {
  return Boolean(user && isGlobalAdminIn(user, readStore()));
}
export function authCanRunRuntimeSetup(user: User): boolean {
  if (authIsGlobalAdmin(user)) return true;
  return liveMemberships(readStore()).some((row) => row.subject === user.sub && (row.role === 'operator' || row.role === 'admin'));
}
/** Who may change or read what belongs to the whole server. On a public server, the admin of one project may not
 * (.archcore/installation/public-server-mode.spec.md clause 11). */
function isAdmin(user: User): boolean {
  const store = readStore();
  if (serverMode()) return isGlobalAdminIn(user, store);
  return isGlobalAdminIn(user, store) || store.memberships.some((row) => row.subject === user.sub && row.role === 'admin');
}
function isGlobalAdminIn(user: User, store: Store): boolean {
  return authIsBootstrapAdmin(user) || store.global_admins.includes(user.sub);
}
function globalAdminRows(store: Store): Array<{ subject: string; bootstrap: boolean }> {
  const rows = store.global_admins.map((subject) => ({ subject, bootstrap: subject === bootstrapAdmin }));
  if (bootstrapAdmin && !store.global_admins.includes(bootstrapAdmin)) rows.unshift({ subject: bootstrapAdmin, bootstrap: true });
  return rows;
}
/** Subjects the app has seen, so an admin can pick one without copying an OIDC subject by hand. */
function knownUsers(store: Store): User[] {
  const bySub = new Map<string, User>();
  for (const session of Object.values(store.sessions)) bySub.set(session.user.sub, session.user);
  for (const row of store.git_access) if (!bySub.has(row.subject)) bySub.set(row.subject, { sub: row.subject, name: row.name });
  for (const row of store.memberships) if (!bySub.has(row.subject)) bySub.set(row.subject, { sub: row.subject });
  return [...bySub.values()];
}
