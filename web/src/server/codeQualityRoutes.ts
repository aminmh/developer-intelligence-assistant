import type { Express, Response } from 'express';
import { syncFields, type SignInToken } from './gitLoginRoutes';
import { createHmac, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';
import { RAGService } from './rag';
import { CHECKIN_WEBHOOK_EVENTS, mapWebhookEvent } from './githubCheckins';
import { checkAccess, findHook, providerTarget, registerHook, registryNow, requestTestDelivery, step, waitForDelivery, WEBHOOK_EVENTS,
  type Step } from './gitHandshake';
import { moduleRunning, needs } from './modules';
import { serverMode } from './serverMode';

type AuthUser = { sub: string; email?: string; name?: string } | null;

type RouteDependencies = {
  apiUrl: string;
  internalSecret: string;
  getUser: (response: Response) => AuthUser;
  canAccessProject: (user: AuthUser, projectId: string) => boolean;
  canManageProject?: (user: AuthUser, projectId: string) => boolean;
  /** Operator or admin of the project: may change settings and start work such as benchmarks. */
  canOperateProject?: (user: AuthUser, projectId: string) => boolean;
  isGlobalAdmin: (user: AuthUser) => boolean;
  helperUrl: string;
  webOrigin: string;
  /** How often to re-sync Outline business rules for every connected project; 0 disables it. */
  ruleSyncIntervalMs?: number;
  /** How often to fetch every connected Git branch, catching missed webhooks; 0 disables it. */
  gitReconcileIntervalMs?: number;
  /** How long the handshake waits for a test delivery (default 30 s), and how often it looks. */
  handshakeDeliveryTimeoutMs?: number;
  handshakePollMs?: number;
  /** The configuring user's own Git token while they are signed in with Git, for a source without a saved token
   * (.archcore/git-sign-in/git-sign-in.spec.md). */
  signInToken?: (sub: string, source: { remote_url?: string | null }) => SignInToken | null;
  /** Whether a project was added from a private repository, which cannot be fetched without a token. */
  isPrivateGitProject?: (projectId: string) => boolean;
};

/** Signed requests to the desktop OS credential helper (Bearer tokens of saved benchmark targets). */
export function createCredentialHelper(dependencies: { helperUrl: string; webOrigin: string; internalSecret: string }) {
  const helperAuthorization = (operation: string, targetId: string, projectId?: string) => {
    const now = Math.floor(Date.now() / 1000);
    const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
    const header = encode({ alg: 'HS256', typ: 'JWT' });
    const claims = encode({ aud: 'runtime-helper', origin: dependencies.webOrigin, operation,
      target_id: targetId, ...(projectId ? { project_id: projectId } : {}), exp: now + 120, jti: randomUUID() });
    const key = createHmac('sha256', dependencies.internalSecret).update('devassistant-runtime-helper-v1').digest();
    const signature = createHmac('sha256', key).update(`${header}.${claims}`).digest('base64url');
    return `${header}.${claims}.${signature}`;
  };
  const callCredentialHelper = async (targetId: string, operation: string, method: 'POST' | 'DELETE', body: Record<string, unknown>) => {
    const token = helperAuthorization(operation, targetId);
    const response = await fetch(`${dependencies.helperUrl}/code-quality-bearer${operation === 'code-quality-benchmark-use' ? '-use' : ''}`, {
      method,
      headers: { Origin: dependencies.webOrigin, Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, target_id: targetId }),
      signal: AbortSignal.timeout(10_000),
    });
    const data = await response.json().catch(() => ({ detail: 'The desktop OS credential helper returned an invalid response.' }));
    return { response, data };
  };
  return { helperAuthorization, callCredentialHelper };
}

export function registerCodeQualityRoutes(app: Express, dependencies: RouteDependencies): {
  syncGitTarget: (target: { project_id: string; user_id: string; credential_id: string; branch?: string }, pushedBy?: string) => Promise<boolean>;
  /** The saved Git source token, for reading GitHub check-in events; null when none is saved or the helper is down. */
  gitToken: (projectId: string, credentialId: string) => Promise<string | null>;
} {
  const userFor = (res: Response) => dependencies.getUser(res);
  const authenticated = (res: Response) => {
    const user = userFor(res);
    if (!user?.sub) {
      res.status(401).json({ detail: 'Sign in to use code quality assessment.' });
      return null;
    }
    return user;
  };
  const forward = (path: string, user: AuthUser, init: RequestInit = {}) => fetch(`${dependencies.apiUrl}${path}`, {
    ...init,
    headers: {
      'X-Internal-Secret': dependencies.internalSecret,
      ...(user?.sub ? { 'X-User-Id': user.sub } : {}),
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init.headers as Record<string, string> || {}),
    },
  });
  const reply = async (response: Response, upstream: globalThis.Response, fallback: string) =>
    response.status(upstream.status).json(await upstream.json().catch(() => ({ detail: fallback })));
  const allowed = (res: Response, projectId: string) => {
    const user = authenticated(res);
    if (!user) return null;
    if (!dependencies.canAccessProject(user, projectId)) {
      res.status(403).json({ detail: 'Project access denied.' });
      return null;
    }
    return user;
  };
  const { helperAuthorization, callCredentialHelper } = createCredentialHelper(dependencies);
  const callGitCredentialHelper = async (projectId: string, targetId: string,
    operation: 'code-quality-github-manage' | 'code-quality-github-fetch',
    method: 'POST' | 'DELETE', body: Record<string, unknown>) => {
    if (serverMode()) {
      // A public server has no desktop helper: the API keeps the token encrypted and answers in the helper's shape
      // (.archcore/installation/public-server-mode.spec.md clause 9).
      const action = method === 'DELETE' ? 'remove' : operation === 'code-quality-github-fetch' ? 'read' : body.action;
      const response = await forward(`/telemetry/git/projects/${encodeURIComponent(projectId)}/credential`, null,
        { method: 'POST', body: JSON.stringify({ action, credential_id: targetId, ...(action === 'save' ? { token: body.token } : {}) }),
          signal: AbortSignal.timeout(15_000) });
      return { response, data: await response.json().catch(() => ({ detail: 'The token store returned an invalid response.' })) as any };
    }
    const token = helperAuthorization(operation, targetId, projectId);
    const path = operation === 'code-quality-github-fetch' ? '/code-quality-github-use' : '/code-quality-github';
    const response = await fetch(`${dependencies.helperUrl}${path}`, {
      method,
      headers: { Origin: dependencies.webOrigin, Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, project_id: projectId, target_id: targetId }),
      signal: AbortSignal.timeout(15_000),
    });
    const data = await response.json().catch(() => ({ detail: 'The desktop OS credential helper returned an invalid response.' }));
    return { response, data };
  };
  const callOutlineCredentialHelper = async (projectId: string, targetId: string,
    operation: 'code-quality-outline-manage' | 'code-quality-outline-fetch',
    method: 'POST' | 'DELETE', body: Record<string, unknown>) => {
    const authorization = helperAuthorization(operation, targetId, projectId);
    const path = operation === 'code-quality-outline-fetch' ? '/code-quality-outline-use' : '/code-quality-outline';
    const response = await fetch(dependencies.helperUrl + path, {
      method,
      headers: { Origin: dependencies.webOrigin, Authorization: 'Bearer ' + authorization, 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, project_id: projectId, target_id: targetId }),
      signal: AbortSignal.timeout(15_000),
    });
    const data = await response.json().catch(() => ({ detail: 'The desktop OS credential helper returned an invalid response.' }));
    return { response, data };
  };
  const callSonarCredentialHelper = async (projectId: string, targetId: string,
    operation: 'code-quality-sonarqube-manage' | 'code-quality-sonarqube-fetch',
    method: 'POST' | 'DELETE', body: Record<string, unknown>) => {
    const authorization = helperAuthorization(operation, targetId, projectId);
    const path = operation === 'code-quality-sonarqube-fetch' ? '/code-quality-sonarqube-use' : '/code-quality-sonarqube';
    const response = await fetch(dependencies.helperUrl + path, {
      method,
      headers: { Origin: dependencies.webOrigin, Authorization: 'Bearer ' + authorization, 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, project_id: projectId, target_id: targetId }),
      signal: AbortSignal.timeout(15_000),
    });
    const data = await response.json().catch(() => ({ detail: 'The desktop OS credential helper returned an invalid response.' }));
    return { response, data };
  };

  app.get('/api/code-quality/projects/:projectId/git-source', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user), 'Git source settings are unavailable.');
    } catch { return res.status(502).json({ detail: 'Git source settings are unavailable.' }); }
  });

  app.put('/api/code-quality/projects/:projectId/git-source', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const previousResponse = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user);
      const previous = await previousResponse.json().catch(() => ({})) as any;
      const upstream = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user,
        { method: 'PUT', body: JSON.stringify({ repository: req.body?.repository, branch: req.body?.branch,
          ...(typeof req.body?.reuse_credential_from === 'string' ? { reuse_credential_from: req.body.reuse_credential_from } : {}) }) });
      const result = await upstream.json().catch(() => ({})) as any;
      // A token another project of this user still uses is theirs to keep: only an unshared one is removed.
      if (upstream.ok && previous.source?.credential_id && !(previous.source.shared_with?.length)
          && previous.source.credential_id !== result.source?.credential_id) {
        await callGitCredentialHelper(req.params.projectId, previous.source.credential_id,
          'code-quality-github-manage', 'DELETE', {}).catch(() => undefined);
      }
      return res.status(upstream.status).json(result);
    } catch { return res.status(502).json({ detail: 'Git source settings could not be saved.' }); }
  });

  // A new webhook secret for the project's Git source, shown this once with the address and events to enter at the
  // provider (git-source-handshake clauses 1-4). Replacing a secret breaks the provider's webhook until it is
  // updated, so it is an operator action; the answer is never cached.
  const WEBHOOK_PATHS: Record<string, string> = { gitlab: '/api/git/gitlab/webhook', github: '/api/code-quality/github/webhook' };
  // The address GitLab and GitHub call (git-source-handshake clause 16): the administrator's saved address, else
  // GIT_WEBHOOK_PUBLIC_URL, else the web origin. Changing it moves every project's webhooks, so only global admins may.
  const webhookAddress = async (): Promise<{ url: string; source: 'setting' | 'environment' | 'origin' }> => {
    try {
      const saved = await forward('/telemetry/git/webhook-address', null);
      const data = saved.ok ? await saved.json().catch(() => ({})) as any : {};
      if (typeof data.url === 'string' && data.url) return { url: data.url, source: 'setting' };
    } catch { /* fall back to the configured default */ }
    if (process.env.GIT_WEBHOOK_PUBLIC_URL) return { url: process.env.GIT_WEBHOOK_PUBLIC_URL.replace(/\/+$/, ''), source: 'environment' };
    return { url: dependencies.webOrigin.replace(/\/+$/, ''), source: 'origin' };
  };
  app.get('/api/code-quality/git-webhook-address', async (req, res) => {
    const user = authenticated(res); if (!user) return;
    try { return res.json(await webhookAddress()); }
    catch { return res.status(502).json({ detail: 'The webhook address is unavailable.' }); }
  });
  app.put('/api/code-quality/git-webhook-address', async (req, res) => {
    const user = authenticated(res); if (!user) return;
    if (!dependencies.isGlobalAdmin(user)) return res.status(403).json({ detail: 'Only a global administrator can change the webhook address.' });
    const url = req.body?.url === null || req.body?.url === '' ? null : req.body?.url;
    try {
      const upstream = await forward('/telemetry/git/webhook-address', user, { method: 'PUT', body: JSON.stringify({ url }) });
      const result = await upstream.json().catch(() => ({})) as any;
      if (!upstream.ok) return res.status(upstream.status).json({ detail: result.detail || 'The webhook address could not be saved.' });
      return res.json(await webhookAddress());
    } catch { return res.status(502).json({ detail: 'The webhook address could not be saved.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/git-source/webhook-secret', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
        return res.status(403).json({ detail: 'Operator access is required to set the webhook secret.' });
      }
      const upstream = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}/webhook-secret`, user,
        { method: 'POST' });
      const result = await upstream.json().catch(() => ({})) as any;
      res.setHeader('Cache-Control', 'no-store');
      if (!upstream.ok) return res.status(upstream.status).json({ detail: result.detail || 'The webhook secret could not be set.' });
      const base = (await webhookAddress()).url;
      const provider = result.provider === 'github' ? 'github' : 'gitlab';
      return res.status(200).json({ secret: result.secret, provider, set_at: result.set_at,
        webhook_url: `${base}${WEBHOOK_PATHS[provider]}`, events: WEBHOOK_EVENTS[provider as 'gitlab' | 'github'] });
    } catch { return res.status(502).json({ detail: 'The webhook secret could not be set.' }); }
  });

  // ----- Git source handshake (@.archcore/code-quality/git-source-handshake.spec.md, clauses 9-15) -----
  // The saved token for one request, read through the desktop helper as sync reads it; null when none is saved or the
  // helper is not running (F2). The handshake never stores it.
  const savedGitToken = async (projectId: string, credentialId: string): Promise<string | null> => {
    try {
      const status = await callGitCredentialHelper(projectId, credentialId, 'code-quality-github-manage', 'POST', { action: 'status' });
      if (!status.response.ok || status.data.saved !== true) return null;
      const credential = await callGitCredentialHelper(projectId, credentialId, 'code-quality-github-fetch', 'POST', {});
      return credential.response.ok && typeof credential.data.token === 'string' ? credential.data.token : null;
    } catch { return null; }
  };
  type HandshakeResult = { provider: string; webhook_url: string; can_manage_webhooks: boolean; steps: Step[];
    manual?: { webhook_url: string; events: string[] } };
  type HandshakeContext = { source: any; target: NonNullable<ReturnType<typeof providerTarget>>; token: string | null; webhookUrl: string };
  const handshakeContext = async (projectId: string, user: AuthUser): Promise<HandshakeContext | { error: number; detail: string }> => {
    const sourceResponse = await forward(`/telemetry/git/projects/${encodeURIComponent(projectId)}`, user);
    const source = (await sourceResponse.json().catch(() => ({})) as any).source;
    if (!sourceResponse.ok || !source) return { error: 404, detail: 'Save a Git source for this project first.' };
    const target = providerTarget(source);
    if (!target) return { error: 422, detail: 'The handshake supports GitLab and GitHub repositories only.' };
    return { source, target, token: await savedGitToken(projectId, source.credential_id),
      webhookUrl: `${(await webhookAddress()).url}${WEBHOOK_PATHS[target.provider]}` };
  };
  const runHandshake = async (projectId: string, user: AuthUser, deliver = false): Promise<HandshakeResult | { error: number; detail: string }> => {
    const context = await handshakeContext(projectId, user);
    if ('error' in context) return context;
    const { source, target, token, webhookUrl } = context;
    const base = { provider: target.provider, webhook_url: webhookUrl, can_manage_webhooks: false };
    if (!token) {
      return { ...base, steps: [step('repository', 'failed', 'No token is saved for this source, or the desktop helper is not running.',
        'Start the desktop helper and save a token in the Access token field.'),
      step('webhook', 'skipped'), step('delivery', 'skipped')] };
    }
    const access = await checkAccess(target, token, fetch);
    if (access.step.state !== 'passed') {
      return { ...base, steps: [access.step, step('webhook', 'skipped'), step('delivery', 'skipped')] };
    }
    const manual = { webhook_url: webhookUrl, events: WEBHOOK_EVENTS[target.provider] };
    let webhook: Step;
    let hook: { id: string } | null = null;
    if (access.canManageHooks) {
      hook = await findHook(target, token, webhookUrl, fetch).catch(() => null);
      webhook = hook ? step('webhook', 'passed', `A webhook for ${webhookUrl} exists.`)
        : step('webhook', 'failed', `No webhook points at ${webhookUrl}.`, 'Register the webhook from this tab.');
    } else if (source.webhook_verified_at) {
      webhook = step('webhook', 'passed', 'A verified delivery arrived, so a webhook with the right secret exists.');
    } else {
      // Clause 13: the app may not add or even list webhooks with this token, so the operator adds it by hand.
      webhook = step('webhook', 'failed', 'The saved token cannot manage webhooks, so the app cannot add or see one.',
        'Add the webhook by hand with the address and events shown, and the secret from Generate secret.');
    }
    return { ...base, can_manage_webhooks: access.canManageHooks, ...(access.canManageHooks ? {} : { manual }),
      steps: [access.step, webhook, await deliveryStep(projectId, user, context, hook, token, deliver)] };
  };
  // Clause 14 and F4: on request, have the provider send a test event and wait for the webhook route to record it;
  // otherwise report the last verified delivery.
  const deliveryStep = async (projectId: string, user: AuthUser, context: HandshakeContext, hook: { id: string } | null,
    token: string, deliver: boolean): Promise<Step> => {
    const last = context.source.webhook_verified_at as string | null;
    if (!deliver || !hook) {
      if (last) return step('delivery', 'passed', `Last verified delivery: ${last} UTC.`);
      return step('delivery', 'unknown', 'No verified delivery yet.',
        hook ? 'Run the handshake to send a test delivery.' : 'Push to the branch once the webhook exists; the delivery is recorded here.');
    }
    const since = registryNow();
    const requested = await requestTestDelivery(context.target, token, hook.id, fetch);
    if (requested.ok === false) return step('delivery', 'failed', requested.reason, 'Check the webhook in the provider settings.');
    const readVerifiedAt = async () => {
      const response = await forward(`/telemetry/git/projects/${encodeURIComponent(projectId)}`, user);
      return ((await response.json().catch(() => ({})) as any).source?.webhook_verified_at as string | null) ?? null;
    };
    const timeout = dependencies.handshakeDeliveryTimeoutMs ?? 30_000;
    const arrived = await waitForDelivery(readVerifiedAt, since, timeout, dependencies.handshakePollMs ?? 1_000);
    return arrived ? step('delivery', 'passed', `The test delivery arrived and was verified at ${arrived} UTC.`)
      : step('delivery', 'failed', `No verified delivery arrived within ${Math.round(timeout / 1000)} seconds at ${context.webhookUrl}.`,
        'Make sure the provider can reach that address, or change the webhook address; then run the handshake again.');
  };
  app.post('/api/code-quality/projects/:projectId/git-source/handshake', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
        return res.status(403).json({ detail: 'Operator access is required to send a test delivery.' });
      }
      const result = await runHandshake(req.params.projectId, user, true);
      return 'error' in result ? res.status(result.error).json({ detail: result.detail }) : res.json(result);
    } catch { return res.status(502).json({ detail: 'The handshake could not run.' }); }
  });
  // Clauses 11-12, F3: register or update the source's webhook with a fresh secret. The secret is kept only after the
  // provider accepted it, so a refusal leaves the source exactly as it was; it is never sent to the browser.
  app.post('/api/code-quality/projects/:projectId/git-source/handshake/register', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
        return res.status(403).json({ detail: 'Operator access is required to register the webhook.' });
      }
      const context = await handshakeContext(req.params.projectId, user);
      if ('error' in context) return res.status(context.error).json({ detail: context.detail });
      const { target, token, webhookUrl } = context;
      if (!token) return res.status(422).json({ detail: 'No token is saved for this source, or the desktop helper is not running.' });
      const access = await checkAccess(target, token, fetch);
      if (!access.canManageHooks) {
        return res.status(422).json({ detail: 'The saved token cannot manage webhooks. Add the webhook by hand.',
          manual: { webhook_url: webhookUrl, events: WEBHOOK_EVENTS[target.provider] } });
      }
      const secret = randomBytes(32).toString('base64url');
      const registered = await registerHook(target, token, webhookUrl, secret, fetch);
      if (registered.ok === false) return res.status(502).json({ detail: registered.reason });
      const stored = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}/webhook-secret`, user,
        { method: 'PUT', body: JSON.stringify({ secret, hook_id: registered.id }) });
      if (!stored.ok) {
        return res.status(502).json({ detail: 'The webhook was registered, but its secret could not be saved. Register it again.' });
      }
      const result = await runHandshake(req.params.projectId, user, true);
      return 'error' in result ? res.status(result.error).json({ detail: result.detail }) : res.json(result);
    } catch { return res.status(502).json({ detail: 'The webhook could not be registered.' }); }
  });
  app.get('/api/code-quality/projects/:projectId/git-source/handshake', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const result = await runHandshake(req.params.projectId, user);
      return 'error' in result ? res.status(result.error).json({ detail: result.detail }) : res.json(result);
    } catch { return res.status(502).json({ detail: 'The handshake could not run.' }); }
  });

  // The user's other projects on the same Git host whose token is saved, so one token can serve every project on
  // that host. The helper confirms a token is really saved; its credential id never reaches the browser.
  const sharedCandidates = async (user: AuthUser, projectId: string, repository: string) => {
    const response = await forward(`/telemetry/git/credential-sources?repository=${encodeURIComponent(repository)}`
      + `&project_id=${encodeURIComponent(projectId)}`, user);
    const data = response.ok ? await response.json().catch(() => ({})) as any : {};
    const found: { project_id: string; repository: string; credential_id: string }[] = [];
    for (const row of data.sources ?? []) {
      if (!dependencies.canAccessProject(user, row.project_id)) continue;
      const status = await callGitCredentialHelper(row.project_id, row.credential_id, 'code-quality-github-manage', 'POST', { action: 'status' })
        .catch(() => null);
      if (status?.response.ok && status.data.saved === true) found.push(row);
    }
    return found;
  };

  app.get('/api/code-quality/projects/:projectId/git-source/shared-credentials', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      if (typeof req.query.repository !== 'string' || !req.query.repository) return res.json({ sources: [] });
      const found = await sharedCandidates(user, req.params.projectId, req.query.repository);
      const byCredential = new Map<string, { project_id: string; repository: string; projects: string[] }>();
      for (const row of found) {
        const entry = byCredential.get(row.credential_id);
        if (entry) entry.projects.push(row.project_id);
        else byCredential.set(row.credential_id, { project_id: row.project_id, repository: row.repository, projects: [row.project_id] });
      }
      return res.json({ sources: [...byCredential.values()] });
    } catch { return res.status(502).json({ detail: 'Saved tokens for this host could not be checked.' }); }
  });

  // List a repository's branches (HTTPS or SSH URL) before saving it. A token typed here is used once for the
  // request and never stored; the saved credential is not reused, so it cannot be sent to a host the user just typed.
  app.post('/api/code-quality/projects/:projectId/git-source/inspect', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      let token = typeof req.body?.token === 'string' && req.body.token ? req.body.token : undefined;
      if (!token && typeof req.body?.use_saved_token_from === 'string') {
        // Only a token saved for the same host and port is ever used, and only for projects the user can open.
        const donor = (await sharedCandidates(user, req.params.projectId, String(req.body?.repository ?? '')))
          .find((row) => row.project_id === req.body.use_saved_token_from);
        const saved = donor ? await savedGitToken(donor.project_id, donor.credential_id) : null;
        if (!saved) return res.status(422).json({ detail: 'No token is saved for this Git host in that project.' });
        token = saved;
      }
      const upstream = await forward('/telemetry/git/inspect', user,
        { method: 'POST', body: JSON.stringify({ repository: req.body?.repository, ...(token ? { token } : {}) }) });
      return await reply(res, upstream, 'The repository could not be inspected.');
    } catch { return res.status(502).json({ detail: 'The repository could not be inspected.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/git-source/credential', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const config = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.source?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      const result = await callGitCredentialHelper(req.params.projectId, credentialId, 'code-quality-github-manage', 'POST',
        { action: 'save', token: req.body?.token });
      return res.status(result.response.status).json(result.data);
    } catch { return res.status(503).json({ detail: 'The Git token could not be saved.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/git-source/credential', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const config = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.source?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      const result = await callGitCredentialHelper(req.params.projectId, credentialId, 'code-quality-github-manage', 'POST', { action: 'status' });
      return res.status(result.response.status).json(result.data);
    } catch { return res.status(503).json({ detail: 'The OS credential store is unavailable.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/git-source/credential', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const config = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.source?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      if (data.source?.shared_with?.length) {
        // Other projects still use this token: give this one its own empty credential instead of deleting it.
        const detached = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user,
          { method: 'PUT', body: JSON.stringify({ repository: data.source.remote_url || data.source.repository, branch: data.source.branch,
            fresh_credential: true }) });
        return res.status(detached.ok ? 200 : detached.status).json(detached.ok ? { saved: false, unlinked: true } : await detached.json().catch(() => ({})));
      }
      const result = await callGitCredentialHelper(req.params.projectId, credentialId, 'code-quality-github-manage', 'DELETE', {});
      return res.status(result.response.status).json(result.data);
    } catch { return res.status(503).json({ detail: 'The Git token could not be removed.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/git-source/sync', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const config = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}`, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.source?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      const signIn = dependencies.signInToken?.(user.sub, data.source) ?? null;
      const credentialStatus = await callGitCredentialHelper(req.params.projectId, credentialId,
        'code-quality-github-manage', 'POST', { action: 'status' }).catch((error) => { if (signIn) return null; throw error; });
      if (signIn && (!credentialStatus?.response.ok || credentialStatus.data.saved !== true)) {
        const synced = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}/sync`, user,
          { method: 'POST', body: JSON.stringify(syncFields(signIn)) });
        return await reply(res, synced, 'Git source synchronization failed.');
      }
      if (!credentialStatus) return res.status(503).json({ detail: 'The desktop OS credential helper is unavailable.' });
      if (!credentialStatus.response.ok) return res.status(credentialStatus.response.status).json(credentialStatus.data);
      let token: string | undefined;
      if (credentialStatus.data.saved === true) {
        const credential = await callGitCredentialHelper(req.params.projectId, credentialId,
          'code-quality-github-fetch', 'POST', {});
        if (!credential.response.ok || typeof credential.data.token !== 'string') return res.status(credential.response.status).json(credential.data);
        token = credential.data.token;
      }
      const result = await forward(`/telemetry/git/projects/${encodeURIComponent(req.params.projectId)}/sync`, user,
        { method: 'POST', body: JSON.stringify(token ? { token } : {}) });
      return await reply(res, result, 'Git source synchronization failed.');
    } catch { return res.status(502).json({ detail: 'Git source synchronization failed. Check the repository and retry.' }); }
  });

  // Fetch the branch with the saved token (from the desktop helper) and sync it as the configuring user.
  // The webhook and the scheduled reconcile share this; neither trusts a pushed commit on its own.
  type GitTarget = { project_id: string; user_id: string; credential_id: string; branch?: string; remote_url?: string | null };
  const syncGitTarget = async (target: GitTarget, pushedBy?: string): Promise<boolean> => {
    const signIn = dependencies.signInToken?.(target.user_id, target) ?? null;
    const credentialStatus = await callGitCredentialHelper(target.project_id, target.credential_id,
      'code-quality-github-manage', 'POST', { action: 'status' }).catch((error) => { if (signIn) return null; throw error; });
    const useSignIn = signIn && (!credentialStatus?.response.ok || credentialStatus.data.saved !== true);
    if (!useSignIn && !credentialStatus?.response.ok) return false;
    // Without any token a private repository can only fail; its last good state stays until a token is there.
    if (!useSignIn && credentialStatus?.data.saved !== true && dependencies.isPrivateGitProject?.(target.project_id)) return false;
    let token: string | undefined;
    if (!useSignIn && credentialStatus?.data.saved === true) {
      const credential = await callGitCredentialHelper(target.project_id, target.credential_id, 'code-quality-github-fetch', 'POST', {});
      if (!credential.response.ok || typeof credential.data.token !== 'string') return false;
      token = credential.data.token;
    }
    const sync = await forward(`/telemetry/git/projects/${encodeURIComponent(target.project_id)}/sync`,
      { sub: target.user_id }, { method: 'POST', body: JSON.stringify({ ...(useSignIn ? syncFields(signIn) : token ? { token } : {}),
        ...(pushedBy ? { pushed_by: pushedBy } : {}) }) });
    return sync.ok;
  };
  const runScheduledGitReconcile = async () => {
    try {
      const listed = await forward('/telemetry/git/sources', null);
      if (!listed.ok) return;
      const { sources = [] } = await listed.json().catch(() => ({})) as { sources?: GitTarget[] };
      for (const source of sources) {
        // A stopped desktop helper or unreachable GitHub only skips this round; the next one retries.
        await syncGitTarget(source).catch(() => false);
      }
    } catch { /* API unavailable: try again next round */ }
  };
  const gitReconcileInterval = dependencies.gitReconcileIntervalMs ?? 10 * 60_000;
  if (gitReconcileInterval > 0) {
    setTimeout(() => void runScheduledGitReconcile(), 60_000).unref?.();
    setInterval(() => void runScheduledGitReconcile(), gitReconcileInterval).unref?.();
  }

  app.post('/api/code-quality/github/webhook', async (req, res) => {
    const envSecret = process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET || '';
    const rawBody = (req as any).rawBody as Buffer | undefined;
    if (!Buffer.isBuffer(rawBody) || rawBody.length > 1_000_000) return res.status(413).json({ detail: 'GitHub webhook payload exceeds the configured limit.' });
    // The source the payload names decides which secret verifies the signature (git-source-handshake clauses 6-7):
    // its own secret when it has one, else the server-wide one. The payload is read only to find the source.
    let named: unknown;
    try { named = JSON.parse(rawBody.toString('utf8'))?.repository?.full_name; } catch { named = undefined; }
    let source: any = null;
    if (typeof named === 'string' && named && named.length <= 200) {
      try {
        const found = await forward(`/telemetry/git/webhook-target?repository=${encodeURIComponent(named)}`, null);
        source = found.ok ? await found.json().catch(() => null) : null;
      } catch { source = null; }
    }
    const secret = typeof source?.secret === 'string' && source.secret ? source.secret : envSecret;
    if (secret.length < 32) {
      return source ? res.status(503).json({ detail: 'GitHub webhook verification is not configured.' })
        : res.status(envSecret ? 401 : 503).json({ detail: envSecret ? 'GitHub webhook verification failed.'
          : 'GitHub webhook verification is not configured.' });
    }
    const signature = req.header('x-hub-signature-256') || '';
    const expected = `sha256=${createHmac('sha256', secret).update(rawBody).digest('hex')}`;
    const signatureBytes = Buffer.from(signature);
    const expectedBytes = Buffer.from(expected);
    if (signatureBytes.length !== expectedBytes.length || !timingSafeEqual(signatureBytes, expectedBytes)) {
      return res.status(401).json({ detail: 'GitHub webhook verification failed.' });
    }
    if (typeof source?.repository === 'string') {
      // A verified delivery proves the handshake's last step (clause 8); recording it never blocks the event.
      await forward('/telemetry/git/webhook-verified', null, { method: 'POST', body: JSON.stringify({ repository: source.repository }) })
        .catch(() => undefined);
    }
    if (req.header('x-github-event') === 'ping') return res.status(202).json({ accepted: true });
    const githubEvent = req.header('x-github-event') || '';
    if (CHECKIN_WEBHOOK_EVENTS.has(githubEvent)) {
      if (!await moduleRunning(app, 'check-ins')) return res.status(202).json({ accepted: true, ignored: true });
      // CI runs, closed pull requests and Dependabot alerts become check-in events for the tracked branch
      // (.archcore/check-in-calendar/check-in-source-events.spec.md clause 12).
      try {
        const payload = JSON.parse(rawBody.toString('utf8'));
        const repository = payload.repository?.full_name;
        if (typeof repository !== 'string') return res.status(202).json({ accepted: true, ignored: true });
        const targetResponse = await forward(`/telemetry/git/webhook-target?repository=${encodeURIComponent(repository)}`, null);
        const target = await targetResponse.json().catch(() => ({})) as any;
        const events = targetResponse.ok && typeof target.branch === 'string' ? mapWebhookEvent(githubEvent, payload, target.branch) : [];
        if (!events.length) return res.status(202).json({ accepted: true, ignored: true });
        const posted = await forward(`/checkins/projects/${encodeURIComponent(target.project_id)}/events`, { sub: 'system:github-webhook' },
          { method: 'POST', body: JSON.stringify({ source: 'github', events, complete_types: [] }) });
        return posted.ok ? res.status(202).json({ accepted: true })
          : res.status(503).json({ detail: 'The check-in event could not be recorded.' });
      } catch { return res.status(503).json({ detail: 'The check-in event could not be recorded.' }); }
    }
    if (githubEvent !== 'push') return res.status(202).json({ accepted: true, ignored: true });
    try {
      const payload = JSON.parse(rawBody.toString('utf8'));
      const repository = payload.repository?.full_name;
      const ref = payload.ref;
      if (typeof repository !== 'string' || typeof ref !== 'string' || payload.deleted === true) {
        return res.status(202).json({ accepted: true, ignored: true });
      }
      const targetResponse = await forward(`/telemetry/git/webhook-target?repository=${encodeURIComponent(repository)}`, null);
      const target = await targetResponse.json().catch(() => ({})) as any;
      if (!targetResponse.ok || ref !== `refs/heads/${target.branch}`) return res.status(202).json({ accepted: true, ignored: true });
      if (!await syncGitTarget(target)) return res.status(503).json({ detail: 'Verified webhook synchronization failed.' });
      return res.status(202).json({ accepted: true });
    } catch { return res.status(503).json({ detail: 'Verified webhook synchronization failed.' }); }
  });

  // ----- Setup Performance: project-scoped targets and background benchmarks -----
  // Starting load or changing targets is an operator action; viewers may only read results.
  const operator = (res: Response, projectId: string) => {
    const user = allowed(res, projectId);
    if (!user) return null;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, projectId)) {
      res.status(403).json({ detail: 'Operator access is required to configure or run benchmarks.' });
      return null;
    }
    return user;
  };
  const perfPath = (projectId: string, suffix = '') => `/code-quality/projects/${encodeURIComponent(projectId)}/performance${suffix}`;
  const ownedTarget = async (projectId: string, targetId: string, user: AuthUser) => {
    const upstream = await forward(perfPath(projectId, `/targets/${encodeURIComponent(targetId)}`), user);
    const data = await upstream.json().catch(() => ({})) as any;
    return { upstream, target: upstream.ok ? data.target : null, data };
  };

  app.get('/api/code-quality/projects/:projectId/performance/targets', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(perfPath(req.params.projectId, '/targets'), user), 'Performance targets are unavailable.');
    } catch { return res.status(502).json({ detail: 'Performance targets are unavailable.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/performance/targets', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const previous = typeof req.body?.target_id === 'string' ? await ownedTarget(req.params.projectId, req.body.target_id, user) : null;
      const saved = await forward(perfPath(req.params.projectId, '/targets'), user, { method: 'POST', body: JSON.stringify(req.body ?? {}) });
      const data = await saved.json().catch(() => ({ detail: 'Performance target could not be saved.' })) as any;
      // A target that no longer uses a Bearer token must not keep one in the OS credential store.
      if (saved.ok && previous?.target?.auth_mode === 'bearer' && data.target?.auth_mode !== 'bearer') {
        await callCredentialHelper(data.target.target_id, 'code-quality-bearer-manage', 'DELETE', {}).catch(() => undefined);
      }
      return res.status(saved.status).json(data);
    } catch { return res.status(502).json({ detail: 'Performance target could not be saved.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/performance/targets/:targetId', async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const owned = await ownedTarget(req.params.projectId, req.params.targetId, user);
      if (!owned.upstream.ok) return res.status(owned.upstream.status).json(owned.data);
      if (owned.target?.auth_mode === 'bearer') {
        const credential = await callCredentialHelper(req.params.targetId, 'code-quality-bearer-manage', 'DELETE', {});
        if (!credential.response.ok) return res.status(credential.response.status).json(credential.data);
      }
      return await reply(res, await forward(perfPath(req.params.projectId, `/targets/${encodeURIComponent(req.params.targetId)}`), user,
        { method: 'DELETE' }), 'Performance target could not be removed.');
    } catch { return res.status(502).json({ detail: 'Performance target could not be removed.' }); }
  });

  const credentialRoute = (method: 'get' | 'post' | 'delete', action: (targetId: string, body: any) => Promise<{ response: globalThis.Response; data: any }>, fallback: string) => {
    app[method]('/api/code-quality/projects/:projectId/performance/targets/:targetId/credential', async (req, res) => {
      try {
        const user = method === 'get' ? allowed(res, req.params.projectId) : operator(res, req.params.projectId); if (!user) return;
        const owned = await ownedTarget(req.params.projectId, req.params.targetId, user);
        if (!owned.upstream.ok) return res.status(owned.upstream.status).json(owned.data);
        const credential = await action(req.params.targetId, req.body);
        return res.status(credential.response.status).json(credential.data);
      } catch { return res.status(503).json({ detail: fallback }); }
    });
  };
  credentialRoute('get', (id) => callCredentialHelper(id, 'code-quality-bearer-manage', 'POST', { action: 'status' }),
    'The desktop OS credential helper is unavailable. Start or restart Developer Assistant and retry.');
  credentialRoute('post', (id, body) => callCredentialHelper(id, 'code-quality-bearer-manage', 'POST', { action: 'save', token: body?.token }),
    'The Bearer token could not be saved to the OS credential store.');
  credentialRoute('delete', (id) => callCredentialHelper(id, 'code-quality-bearer-manage', 'DELETE', {}),
    'The Bearer token could not be removed from the OS credential store.');

  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/performance/routes', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/performance/routes`;
      return await reply(res, await forward(path, user), 'Sampled Runtime routes are unavailable.');
    } catch { return res.status(502).json({ detail: 'Sampled Runtime routes are unavailable.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/performance/runs', needs('code-quality'), async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      const targetId = String(req.body?.target_id || '');
      const owned = await ownedTarget(req.params.projectId, targetId, user);
      if (!owned.upstream.ok) return res.status(owned.upstream.status).json(owned.data);
      const body: Record<string, unknown> = { target_id: targetId, routes: req.body?.routes, revision_id: req.body?.revision_id };
      if (owned.target.auth_mode === 'bearer') {
        const credential = await callCredentialHelper(targetId, 'code-quality-benchmark-use', 'POST', {});
        if (!credential.response.ok || typeof credential.data.token !== 'string') {
          return res.status(credential.response.status === 200 ? 503 : credential.response.status).json(credential.data);
        }
        body.bearer_token = credential.data.token;
      } else if (owned.target.auth_mode === 'http_login') {
        body.login_credentials = req.body?.login_credentials;
      }
      // Returns at once (202): the benchmark runs in the background and the browser polls it.
      return await reply(res, await forward(perfPath(req.params.projectId, '/runs'), user, { method: 'POST', body: JSON.stringify(body) }),
        'Performance benchmark could not be started.');
    } catch { return res.status(502).json({ detail: 'Performance benchmark could not be started. Check the target and authentication, then retry.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/performance/runs', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(perfPath(req.params.projectId, '/runs'), user), 'Performance history is unavailable.');
    } catch { return res.status(502).json({ detail: 'Performance history is unavailable.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/performance/runs/:runId', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(perfPath(req.params.projectId, `/runs/${encodeURIComponent(req.params.runId)}`), user),
        'Performance run is unavailable.');
    } catch { return res.status(502).json({ detail: 'Performance run is unavailable.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/performance/runs/:runId', needs('code-quality'), async (req, res) => {
    try {
      const user = operator(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(perfPath(req.params.projectId, `/runs/${encodeURIComponent(req.params.runId)}`), user,
        { method: 'DELETE' }), 'The benchmark run could not be cancelled or deleted.');
    } catch { return res.status(502).json({ detail: 'The benchmark run could not be cancelled or deleted.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/performance/runs/:runId/traces', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(perfPath(req.params.projectId, `/runs/${encodeURIComponent(req.params.runId)}/traces`), user),
        'Traced benchmark requests are unavailable.');
    } catch { return res.status(502).json({ detail: 'Traced benchmark requests are unavailable.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/performance/runs/:runId/script', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const upstream = await forward(perfPath(req.params.projectId, `/runs/${encodeURIComponent(req.params.runId)}/script`), user);
      if (!upstream.ok) return await reply(res, upstream, 'The k6 script could not be exported.');
      res.setHeader('Content-Type', 'text/javascript; charset=utf-8');
      res.setHeader('Content-Disposition', `attachment; filename="benchmark-${String(req.params.runId).replace(/[^a-f0-9-]/gi, '').slice(0, 36)}.js"`);
      return res.status(200).send(await upstream.text());
    } catch { return res.status(502).json({ detail: 'The k6 script could not be exported.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/performance/compare', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(perfPath(req.params.projectId, '/compare'), user,
        { method: 'POST', body: JSON.stringify(req.body ?? {}) }), 'Performance runs could not be compared.');
    } catch { return res.status(502).json({ detail: 'Performance runs could not be compared.' }); }
  });

  app.get('/api/code-quality/projects', async (_req, res) => {
    try {
      const user = authenticated(res);
      if (!user) return;
      const upstream = await forward('/telemetry/runtime/projects', user);
      const data = await upstream.json().catch(() => []);
      if (!upstream.ok || !Array.isArray(data)) return res.status(upstream.status || 502).json({ detail: 'Indexed project inventory is unavailable.' });
      const projects = data.filter((item: any) => typeof item.project_id === 'string' && typeof item.revision_id === 'string'
        && dependencies.canAccessProject(user, item.project_id))
        .map((item: any) => ({ project_id: item.project_id, revision_id: item.revision_id,
          commit_sha: item.commit_sha, source_ref: item.source_ref, state: item.state, updated_at: item.updated_at,
          commit: typeof item.commit?.subject === 'string' ? { subject: item.commit.subject } : null,
          dirty: item.dirty === true }));
      return res.json({ projects });
    } catch {
      return res.status(502).json({ detail: 'Indexed project inventory is unavailable.' });
    }
  });

  app.get('/api/code-quality/preferences', needs('code-quality'), async (_req, res) => {
    try {
      const user = authenticated(res);
      if (!user) return;
      return await reply(res, await forward('/code-quality/preferences', user), 'Assessment preferences are unavailable.');
    } catch {
      return res.status(502).json({ detail: 'Assessment preferences are unavailable.' });
    }
  });

  app.put('/api/code-quality/preferences', needs('code-quality'), async (req, res) => {
    try {
      const user = authenticated(res);
      if (!user) return;
      return await reply(res, await forward('/code-quality/preferences', user, {
        method: 'PUT', body: JSON.stringify({ weights: req.body?.weights }),
      }), 'Assessment preferences could not be saved.');
    } catch {
      return res.status(502).json({ detail: 'Assessment preferences could not be saved.' });
    }
  });

  app.get('/api/code-quality/projects/:projectId/exclusions', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/exclusions`;
      return await reply(res, await forward(path, user), 'Assessment exclusions are unavailable.');
    } catch {
      return res.status(502).json({ detail: 'Assessment exclusions are unavailable.' });
    }
  });

  app.put('/api/code-quality/projects/:projectId/exclusions', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/exclusions`;
      return await reply(res, await forward(path, user, {
        method: 'PUT', body: JSON.stringify({ patterns: req.body?.patterns }),
      }), 'Assessment exclusions could not be saved.');
    } catch {
      return res.status(502).json({ detail: 'Assessment exclusions could not be saved.' });
    }
  });

  app.get('/api/code-quality/projects/:projectId/business-rules', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      return await reply(res, await forward(`/code-quality/projects/${encodeURIComponent(req.params.projectId)}/business-rules`, user), 'Business rules are unavailable.');
    } catch { return res.status(502).json({ detail: 'Business rules are unavailable.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/business-rules', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/business-rules`;
      return await reply(res, await forward(path, user, { method: 'POST', body: JSON.stringify(req.body) }), 'Business rule could not be saved.');
    } catch { return res.status(502).json({ detail: 'Business rule could not be saved.' }); }
  });

  app.put('/api/code-quality/projects/:projectId/business-rules/:ruleId', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/business-rules/${encodeURIComponent(req.params.ruleId)}`;
      return await reply(res, await forward(path, user, { method: 'PUT', body: JSON.stringify(req.body) }), 'Business rule could not be updated.');
    } catch { return res.status(502).json({ detail: 'Business rule could not be updated.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/business-rules/:ruleId', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/business-rules/${encodeURIComponent(req.params.ruleId)}`;
      return await reply(res, await forward(path, user, { method: 'DELETE' }), 'Business rule could not be deleted.');
    } catch { return res.status(502).json({ detail: 'Business rule could not be deleted.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/outline', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const upstream = await forward(base, user);
      const data = await upstream.json().catch(() => ({})) as any;
      const credentialId = data.connection?.credential_id;
      let credential: Record<string, unknown> = { saved: false };
      if (upstream.ok && typeof credentialId === 'string') {
        try {
          const result = await callOutlineCredentialHelper(req.params.projectId, credentialId,
            'code-quality-outline-manage', 'POST', { action: 'status' });
          credential = result.response.ok ? result.data : { saved: false, detail: result.data.detail };
        } catch {
          credential = { saved: false, detail: 'The host OS credential helper is unavailable. Restart the local helper and retry.' };
        }
      }
      return res.status(upstream.status).json({ ...data, credential });
    } catch { return res.status(502).json({ detail: 'Outline settings are unavailable.' }); }
  });

  app.put('/api/code-quality/projects/:projectId/outline', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const previousResponse = await forward(base, user);
      const previous = await previousResponse.json().catch(() => ({})) as any;
      const endpointChanged = !!previous.connection
        && req.body?.instance_url !== previous.connection.instance_url;
      if (endpointChanged && !(typeof req.body?.token === 'string' && req.body.token.trim())) {
        return res.status(422).json({ detail: 'Enter the API token for the new Outline instance before saving it.' });
      }
      const credentialId = !endpointChanged && typeof previous.connection?.credential_id === 'string'
        ? previous.connection.credential_id : randomUUID();
      const upstream = await forward(base, user, { method: 'PUT', body: JSON.stringify({
        instance_url: req.body?.instance_url, collection_id: req.body?.collection_id, credential_id: credentialId,
      }) });
      const data = await upstream.json().catch(() => ({})) as any;
      if (!upstream.ok || !data.connection) return res.status(upstream.status).json(data);
      const submittedToken = typeof req.body?.token === 'string' ? req.body.token : '';
      if (submittedToken.trim()) {
        const saved = await callOutlineCredentialHelper(req.params.projectId, credentialId,
          'code-quality-outline-manage', 'POST', { action: 'save', token: submittedToken });
        if (!saved.response.ok) {
          if (previous.connection) {
            await forward(base, user, { method: 'PUT', body: JSON.stringify(previous.connection) }).catch(() => undefined);
          } else {
            await forward(base, user, { method: 'DELETE' }).catch(() => undefined);
          }
          return res.status(saved.response.status).json(saved.data);
        }
      }
      if (previous.connection?.credential_id && previous.connection.credential_id !== credentialId) {
        await callOutlineCredentialHelper(req.params.projectId, previous.connection.credential_id,
          'code-quality-outline-manage', 'DELETE', {}).catch(() => undefined);
      }
      const status = await callOutlineCredentialHelper(req.params.projectId, credentialId,
        'code-quality-outline-manage', 'POST', { action: 'status' });
      return res.status(upstream.status).json({ ...data, credential: status.response.ok ? status.data : { saved: false, detail: status.data.detail } });
    } catch { return res.status(502).json({ detail: 'Outline settings could not be saved.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/outline', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const previousResponse = await forward(base, user);
      const previous = await previousResponse.json().catch(() => ({})) as any;
      if (previousResponse.ok && previous.connection?.credential_id) {
        const removed = await callOutlineCredentialHelper(req.params.projectId, previous.connection.credential_id,
          'code-quality-outline-manage', 'DELETE', {});
        if (!removed.response.ok) return res.status(removed.response.status).json(removed.data);
      }
      const upstream = await forward(base, user, { method: 'DELETE' });
      const data = await upstream.json().catch(() => ({})) as any;
      return res.status(upstream.status).json(data);
    } catch { return res.status(502).json({ detail: 'Outline connection could not be removed.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/outline/collections', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const configResponse = await forward(base, user);
      const config = await configResponse.json().catch(() => ({})) as any;
      const credentialId = config.connection?.credential_id;
      let outlineToken = typeof req.body?.token === 'string' ? req.body.token : '';
      const requestedUrl = req.body?.instance_url;
      const savedInstanceMatches = requestedUrl === config.connection?.instance_url;
      if (!outlineToken.trim() && savedInstanceMatches && typeof credentialId === 'string') {
        const result = await callOutlineCredentialHelper(req.params.projectId, credentialId,
          'code-quality-outline-fetch', 'POST', {});
        if (!result.response.ok) return res.status(result.response.status).json(result.data);
        outlineToken = typeof result.data.token === 'string' ? result.data.token : '';
      }
      if (!outlineToken.trim()) return res.status(422).json({ detail: 'Enter the API token for this Outline instance.' });
      const upstream = await forward(base + '/collections', user,
        { method: 'POST', body: JSON.stringify({ instance_url: req.body?.instance_url || config.connection?.instance_url, token: outlineToken }) });
      return await reply(res, upstream, 'Outline collections could not be loaded.');
    } catch { return res.status(502).json({ detail: 'Outline collections could not be loaded.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/outline/documents', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const configResponse = await forward(base, user);
      const config = await configResponse.json().catch(() => ({})) as any;
      const credentialId = config.connection?.credential_id;
      if (!configResponse.ok || !config.connection) return res.status(configResponse.status).json(config);
      if (typeof credentialId !== 'string') return res.status(503).json({ detail: 'The saved Outline credential is unavailable.' });
      const credential = await callOutlineCredentialHelper(req.params.projectId, credentialId,
        'code-quality-outline-fetch', 'POST', {});
      if (!credential.response.ok || typeof credential.data.token !== 'string') {
        return res.status(credential.response.status || 503).json({ detail: credential.data.detail || 'The saved Outline token could not be read from the OS credential store.' });
      }
      const documents = await forward(base + '/documents', user, {
        method: 'POST', body: JSON.stringify({ token: credential.data.token }),
      });
      return await reply(res, documents, 'Outline documents could not be loaded.');
    } catch { return res.status(502).json({ detail: 'Outline documents could not be loaded.' }); }
  });

  // ----- Business rule knowledge: synced Outline index, links and developer aids -----
  // Only this server can read the Outline token (from the desktop credential helper), so it starts every sync.
  const syncOutlineRules = async (projectId: string, credentialId: string, user: AuthUser) => {
    const credential = await callOutlineCredentialHelper(projectId, credentialId, 'code-quality-outline-fetch', 'POST', {});
    if (!credential.response.ok || typeof credential.data.token !== 'string') {
      return { status: credential.response.status || 503,
        data: { detail: credential.data.detail || 'The saved Outline token could not be read from the OS credential store.' } };
    }
    const upstream = await forward(`/code-quality/projects/${encodeURIComponent(projectId)}/outline/sync`, user,
      { method: 'POST', body: JSON.stringify({ token: credential.data.token }) });
    return { status: upstream.status, data: await upstream.json().catch(() => ({ detail: 'Business rules could not be synced.' })) };
  };
  const ruleSyncUser = { sub: 'system:business-rule-sync' };
  const runScheduledRuleSync = async () => {
    if (!await moduleRunning(app, 'business-rules')) return;
    try {
      const listed = await forward('/code-quality/outline/connections', ruleSyncUser);
      if (!listed.ok) return;
      const { connections = [] } = await listed.json().catch(() => ({})) as { connections?: { project_id: string; credential_id: string }[] };
      for (const connection of connections) {
        // A stopped desktop helper or unreachable Outline only skips this round; the last synced copy stays.
        await syncOutlineRules(connection.project_id, connection.credential_id, ruleSyncUser).catch(() => undefined);
      }
    } catch { /* API unavailable: try again next round */ }
  };
  const ruleSyncInterval = dependencies.ruleSyncIntervalMs ?? 10 * 60_000;
  if (ruleSyncInterval > 0) {
    setTimeout(() => void runScheduledRuleSync(), 30_000).unref?.();
    setInterval(() => void runScheduledRuleSync(), ruleSyncInterval).unref?.();
  }

  app.post('/api/code-quality/projects/:projectId/outline/sync', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const configResponse = await forward(`/code-quality/projects/${encodeURIComponent(req.params.projectId)}/outline`, user);
      const config = await configResponse.json().catch(() => ({})) as any;
      if (!configResponse.ok || !config.connection) {
        return res.status(configResponse.ok ? 404 : configResponse.status).json({ detail: config.detail || 'Connect an Outline collection before syncing business rules.' });
      }
      if (typeof config.connection.credential_id !== 'string') return res.status(503).json({ detail: 'The saved Outline credential is unavailable.' });
      const result = await syncOutlineRules(req.params.projectId, config.connection.credential_id, user);
      return res.status(result.status).json(result.data);
    } catch { return res.status(502).json({ detail: 'Business rules could not be synced.' }); }
  });

  const ruleKnowledgePath = (projectId: string, suffix = '') =>
    `/code-quality/projects/${encodeURIComponent(projectId)}/rule-knowledge${suffix}`;
  const queryString = (query: Record<string, unknown>, keys: string[]) => {
    const params = new URLSearchParams();
    for (const key of keys) {
      const value = query[key];
      for (const item of Array.isArray(value) ? value : value === undefined ? [] : [value]) {
        if (typeof item === 'string') params.append(key, item);
      }
    }
    const text = params.toString();
    return text ? `?${text}` : '';
  };
  const ruleKnowledgeRoute = (method: 'get' | 'post' | 'put', suffix: string, upstreamSuffix: (req: any) => string,
    fallback: string) => {
    app[method](`/api/code-quality/projects/:projectId/rule-knowledge${suffix}`, needs('business-rules'), async (req, res) => {
      try {
        const user = allowed(res, req.params.projectId); if (!user) return;
        const init: RequestInit = method === 'get' ? {} : { method: method.toUpperCase(), body: JSON.stringify(req.body ?? {}) };
        return await reply(res, await forward(ruleKnowledgePath(req.params.projectId, upstreamSuffix(req)), user, init), fallback);
      } catch { return res.status(502).json({ detail: fallback }); }
    });
  };
  ruleKnowledgeRoute('get', '', () => '', 'Business rules are unavailable.');
  ruleKnowledgeRoute('put', '/settings', () => '/settings', 'Business rule settings could not be saved.');
  ruleKnowledgeRoute('get', '/links', (req) => '/links' + queryString(req.query, ['doc_id', 'symbol_id', 'file']), 'Business rule links are unavailable.');
  ruleKnowledgeRoute('post', '/links/suggest', () => '/links/suggest', 'Code links could not be suggested.');
  ruleKnowledgeRoute('put', '/links', () => '/links', 'The business rule link could not be saved.');
  ruleKnowledgeRoute('get', '/coverage', (req) => '/coverage' + queryString(req.query, ['revision_id']), 'Business rule coverage is unavailable.');
  ruleKnowledgeRoute('post', '/impact', () => '/impact', 'The diff could not be checked against business rules.');
  ruleKnowledgeRoute('get', '/runtime', (req) => '/runtime' + queryString(req.query, ['revision_id']), 'Business rule runtime data is unavailable.');
  ruleKnowledgeRoute('post', '/:docId/tests', (req) => `/${encodeURIComponent(req.params.docId)}/tests`, 'Test skeletons could not be generated.');

  app.post('/api/code-quality/projects/:projectId/outline/credential', needs('business-rules'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const config = await forward(base, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.connection?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      const result = await callOutlineCredentialHelper(req.params.projectId, credentialId,
        'code-quality-outline-manage', 'POST', { action: 'save', token: req.body?.token });
      return res.status(result.response.status).json(result.data);
    } catch { return res.status(503).json({ detail: 'The Outline token could not be saved to the OS credential store.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/external-analyzers', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const upstream = await forward(`/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`, user);
      const data = await upstream.json().catch(() => ({})) as any;
      const credentialId = data.settings?.sonarqube?.credential_id;
      if (!upstream.ok || typeof credentialId !== 'string') return res.status(upstream.status).json(data);
      const status = await callSonarCredentialHelper(req.params.projectId, credentialId,
        'code-quality-sonarqube-manage', 'POST', { action: 'status' });
      return res.status(upstream.status).json({ ...data, sonarqube_credential: status.response.ok ? status.data : { saved: false, detail: status.data.detail } });
    } catch { return res.status(502).json({ detail: 'External analyzer settings are unavailable.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/external-analyzers/worker/check', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers/worker/check`;
      return await reply(res, await forward(path, user, {
        method: 'POST', body: JSON.stringify({ worker: req.body?.worker || {} }),
      }), 'Analyzer worker connection could not be verified.');
    } catch {
      return res.status(502).json({ detail: 'Analyzer worker connection could not be verified.' });
    }
  });

  app.post('/api/code-quality/projects/:projectId/external-analyzers/worker/fingerprint', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers/worker/fingerprint`;
      return await reply(res, await forward(path, user, {
        method: 'POST', body: JSON.stringify({ endpoint: req.body?.endpoint }),
      }), 'Analyzer worker fingerprint could not be fetched.');
    } catch {
      return res.status(502).json({ detail: 'Analyzer worker fingerprint could not be fetched.' });
    }
  });

  app.post('/api/code-quality/projects/:projectId/external-analyzers/sonarqube/check', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`;
      const configResponse = await forward(base, user);
      const config = await configResponse.json().catch(() => ({})) as any;
      const credentialId = config.settings?.sonarqube?.credential_id;
      if (!configResponse.ok) return res.status(configResponse.status).json(config);
      if (typeof credentialId !== 'string') {
        return res.status(409).json({ detail: 'Save a SonarQube token in the OS credential store before testing access.' });
      }
      const credential = await callSonarCredentialHelper(req.params.projectId, credentialId,
        'code-quality-sonarqube-fetch', 'POST', {});
      if (!credential.response.ok || typeof credential.data.token !== 'string') {
        return res.status(credential.response.status || 503).json({
          detail: credential.data.detail || 'The saved SonarQube token could not be read from the OS credential store.',
        });
      }
      const path = `${base}/sonarqube/check`;
      const upstream = await forward(path, user, {
        method: 'POST',
        body: JSON.stringify({
          server_url: req.body?.server_url,
          project_key: req.body?.project_key,
          worker: req.body?.worker,
          sonarqube_token: credential.data.token,
        }),
      });
      return await reply(res, upstream, 'SonarQube project access could not be verified.');
    } catch {
      return res.status(502).json({ detail: 'SonarQube project access could not be verified.' });
    }
  });

  // The Check-ins view lists the project's open SonarQube issues next to its Sentry issues. The saved token is read from the
  // OS credential store here and handed to the API for this one call; it never reaches the browser.
  app.get('/api/code-quality/projects/:projectId/external-analyzers/sonarqube/issues', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`;
      const configResponse = await forward(base, user);
      const config = await configResponse.json().catch(() => ({})) as any;
      if (!configResponse.ok) return res.status(configResponse.status).json(config);
      const sonar = config.settings?.sonarqube;
      if (!sonar?.server_url || !sonar?.project_key || typeof sonar.credential_id !== 'string') {
        return res.status(409).json({ detail: 'Set up SonarQube (server, project key and token) to see its findings here.' });
      }
      const credential = await callSonarCredentialHelper(req.params.projectId, sonar.credential_id,
        'code-quality-sonarqube-fetch', 'POST', {});
      if (!credential.response.ok || typeof credential.data.token !== 'string') {
        return res.status(credential.response.status || 503).json({
          detail: credential.data.detail || 'The saved SonarQube token could not be read from the OS credential store.',
        });
      }
      return await reply(res, await forward(`${base}/sonarqube/issues`, user, {
        method: 'POST', body: JSON.stringify({ sonarqube_token: credential.data.token }),
      }), 'SonarQube findings could not be read.');
    } catch {
      return res.status(502).json({ detail: 'SonarQube findings could not be read.' });
    }
  });

  app.put('/api/code-quality/projects/:projectId/external-analyzers', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const base = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`;
      const oldResponse = await forward(base, user);
      const oldData = await oldResponse.json().catch(() => ({})) as any;
      const credentialId = req.body?.sonarqube?.credential_id || oldData.settings?.sonarqube?.credential_id || randomUUID();
      const payload = { ...req.body, sonarqube: { ...req.body?.sonarqube, credential_id: credentialId } };
      const upstream = await forward(base, user, { method: 'PUT', body: JSON.stringify(payload) });
      const data = await upstream.json().catch(() => ({})) as any;
      if (!upstream.ok) return res.status(upstream.status).json(data);
      if (typeof req.body?.sonarqube?.token === 'string' && req.body.sonarqube.token.trim()) {
        const saved = await callSonarCredentialHelper(req.params.projectId, credentialId,
          'code-quality-sonarqube-manage', 'POST', { action: 'save', token: req.body.sonarqube.token });
        if (!saved.response.ok) return res.status(saved.response.status).json(saved.data);
      }
      if (oldData.settings?.sonarqube?.credential_id && oldData.settings.sonarqube.credential_id !== credentialId) {
        await callSonarCredentialHelper(req.params.projectId, oldData.settings.sonarqube.credential_id,
          'code-quality-sonarqube-manage', 'DELETE', {}).catch(() => undefined);
      }
      const status = await callSonarCredentialHelper(req.params.projectId, credentialId,
        'code-quality-sonarqube-manage', 'POST', { action: 'status' });
      return res.status(upstream.status).json({ ...data, sonarqube_credential: status.response.ok ? status.data : { saved: false, detail: status.data.detail } });
    } catch { return res.status(502).json({ detail: 'External analyzer settings could not be saved.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/external-analyzers/credential', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const config = await forward(`/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.settings?.sonarqube?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      const result = await callSonarCredentialHelper(req.params.projectId, credentialId,
        'code-quality-sonarqube-manage', 'POST', { action: 'save', token: req.body?.token });
      return res.status(result.response.status).json(result.data);
    } catch { return res.status(503).json({ detail: 'The SonarQube token could not be saved to the OS credential store.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/external-analyzers/credential', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const config = await forward(`/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`, user);
      const data = await config.json().catch(() => ({})) as any;
      const credentialId = data.settings?.sonarqube?.credential_id;
      if (!config.ok || typeof credentialId !== 'string') return res.status(config.status || 404).json(data);
      const result = await callSonarCredentialHelper(req.params.projectId, credentialId,
        'code-quality-sonarqube-manage', 'DELETE', {});
      return res.status(result.response.status).json(result.data);
    } catch { return res.status(503).json({ detail: 'The SonarQube token could not be removed from the OS credential store.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/reports', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId);
      if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/reports`;
      return await reply(res, await forward(path, user), 'Assessment history is unavailable.');
    } catch {
      return res.status(502).json({ detail: 'Assessment history is unavailable.' });
    }
  });

  app.get('/api/code-quality/projects/:projectId/reports/:reportId', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId);
      if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/reports/${encodeURIComponent(req.params.reportId)}`;
      return await reply(res, await forward(path, user), 'Assessment report is unavailable.');
    } catch {
      return res.status(502).json({ detail: 'Assessment report is unavailable.' });
    }
  });

  app.delete('/api/code-quality/projects/:projectId/reports/:reportId', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId);
      if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/reports/${encodeURIComponent(req.params.reportId)}`;
      return await reply(res, await forward(path, user, { method: 'DELETE' }), 'Assessment report could not be removed.');
    } catch {
      return res.status(502).json({ detail: 'Assessment report could not be removed.' });
    }
  });

  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/source', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId);
      if (!user) return;
      const filePath = typeof req.query.file_path === 'string' ? req.query.file_path : '';
      const line = typeof req.query.line === 'string' ? req.query.line : '1';
      const startLine = typeof req.query.start_line === 'string' ? req.query.start_line : '';
      if (!filePath || !/^\d+$/.test(line) || (startLine && !/^\d+$/.test(startLine))) {
        return res.status(400).json({ detail: 'Select a valid source file and line.' });
      }
      const query = new URLSearchParams({ file_path: filePath, line });
      if (startLine) query.set('start_line', startLine);
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/source?${query.toString()}`;
      return await reply(res, await forward(path, user), 'Revision source is unavailable.');
    } catch {
      return res.status(502).json({ detail: 'Revision source is unavailable.' });
    }
  });

  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/directories', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId);
      if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/directories`;
      return await reply(res, await forward(path, user), 'Revision directories are unavailable.');
    } catch {
      return res.status(502).json({ detail: 'Revision directories are unavailable.' });
    }
  });

  // Stage and percent of a revision's running index job, polled by the progress bar.
  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/index-progress', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/index-progress`;
      return await reply(res, await forward(path, user), 'Index progress is unavailable.');
    } catch { return res.status(502).json({ detail: 'Index progress is unavailable.' }); }
  });

  // Where a revision's code graph is thin, and calls seen running that it does not have.
  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/graph-gaps', async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/graph-gaps`;
      return await reply(res, await forward(path, user), 'The graph report is unavailable.');
    } catch { return res.status(502).json({ detail: 'The graph report is unavailable.' }); }
  });

  // Rebuild a Git revision's index (vectors and graph) from its stored source. It re-embeds every chunk,
  // so it needs the same authority as removing the revision.
  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/reindex', async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (!dependencies.canManageProject?.(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project administrator can re-index a revision.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/reindex`;
      return await reply(res, await forward(path, user, { method: 'POST' }), 'The revision could not be re-indexed.');
    } catch { return res.status(502).json({ detail: 'The revision could not be re-indexed. Check API availability and retry.' }); }
  });

  // Stop an unfinished index job of a revision. Whoever may start indexing (operator or admin) may stop it.
  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/cancel-index', async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project operator or administrator can cancel indexing.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/cancel-index`;
      return await reply(res, await forward(path, user, { method: 'POST' }), 'Indexing could not be cancelled.');
    } catch { return res.status(502).json({ detail: 'Indexing could not be cancelled. Check API availability and retry.' }); }
  });

  // Go on with the background indexing that somebody stopped. Whoever may stop it may continue it.
  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/continue-index', async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project operator or administrator can continue indexing.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/continue-index`;
      return await reply(res, await forward(path, user, { method: 'POST' }), 'Indexing could not be continued.');
    } catch { return res.status(502).json({ detail: 'Indexing could not be continued. Check API availability and retry.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/revisions/:revisionId', async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (!dependencies.canManageProject?.(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project administrator can remove a revision.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}`;
      const upstream = await forward(path, user, { method: 'DELETE' });
      if (upstream.ok) {
        for (const file of [...RAGService.getFiles()]) {
          if (file.projectId === req.params.projectId && file.revisionId === req.params.revisionId) await RAGService.deleteFile(file.id);
        }
      }
      return await reply(res, upstream, 'Revision could not be removed.');
    } catch { return res.status(502).json({ detail: 'Revision removal could not complete. Retry after checking API availability.' }); }
  });

  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/precheck', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/precheck`;
      return await reply(res, await forward(path, user), 'The project index could not be checked.');
    } catch {
      return res.status(502).json({ detail: 'The project index could not be checked. Retry after checking API availability.' });
    }
  });

  // False-positive marks: a reviewer says a finding's rule is not a real problem, with a short reason. Later assessments
  // leave it out of the score and tell the model. Reading needs project access; changing marks needs an operator, and a mark
  // for all projects needs the global administrator because it changes other projects' scores.
  app.get('/api/code-quality/projects/:projectId/false-positives', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/false-positives`;
      return await reply(res, await forward(path, user), 'The false-positive marks could not be read.');
    } catch { return res.status(502).json({ detail: 'The false-positive marks could not be read. Check API availability and retry.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/false-positives', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project operator or administrator can mark false positives.' });
    }
    if (req.body?.scope === 'global' && !dependencies.isGlobalAdmin(user)) {
      return res.status(403).json({ detail: 'Only the global administrator can mark a false positive for all projects.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/false-positives`;
      return await reply(res, await forward(path, user, { method: 'POST', body: JSON.stringify(req.body ?? {}) }), 'The false positive could not be saved.');
    } catch { return res.status(502).json({ detail: 'The false positive could not be saved. Check API availability and retry.' }); }
  });

  app.delete('/api/code-quality/projects/:projectId/false-positives/:markId', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project operator or administrator can remove a false-positive mark.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/false-positives/${encodeURIComponent(req.params.markId)}`;
      return await reply(res, await forward(path, user, { method: 'DELETE' }), 'The false-positive mark could not be removed.');
    } catch { return res.status(502).json({ detail: 'The false-positive mark could not be removed. Check API availability and retry.' }); }
  });

  // AI suggestions on a report: a fix for one piece of evidence, or an improvement plan for the whole assessment. A developer
  // starts each with a button; nothing is applied. Starting one sends report text and source to the remote model, so it needs
  // an operator (and the project's remote-model consent, which the API checks).
  app.get('/api/code-quality/projects/:projectId/reports/:reportId/suggestions', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/reports/${encodeURIComponent(req.params.reportId)}/suggestions`;
      return await reply(res, await forward(path, user), 'The AI suggestions could not be read.');
    } catch { return res.status(502).json({ detail: 'The AI suggestions could not be read. Check API availability and retry.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/reports/:reportId/suggestions', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
      return res.status(403).json({ detail: 'Only a project operator or administrator can ask for AI suggestions.' });
    }
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/reports/${encodeURIComponent(req.params.reportId)}/suggestions`;
      return await reply(res, await forward(path, user, { method: 'POST', body: JSON.stringify(req.body ?? {}) }), 'The AI suggestion could not be started.');
    } catch { return res.status(502).json({ detail: 'The AI suggestion could not be started. Check API availability and retry.' }); }
  });

  // The newest background assessment of a revision: lets a reloaded or re-opened page follow a run it started.
  app.get('/api/code-quality/projects/:projectId/revisions/:revisionId/assessment-run', needs('code-quality'), async (req, res) => {
    const user = allowed(res, req.params.projectId);
    if (!user) return;
    try {
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/assessment-run`;
      return await reply(res, await forward(path, user), 'The assessment status could not be read.');
    } catch { return res.status(502).json({ detail: 'The assessment status could not be read. Check API availability and retry.' }); }
  });

  // Only the user who started an assessment may cancel it; the API checks that and stops its live checks.
  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/assessment-run/:runId/cancel', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/assessment-run/${encodeURIComponent(req.params.runId)}/cancel`;
      return await reply(res, await forward(path, user, { method: 'POST' }), 'The assessment could not be cancelled.');
    } catch { return res.status(502).json({ detail: 'The assessment could not be cancelled. Check API availability and retry.' }); }
  });

  // The developer's answer to a live part waiting for authentication. Nothing here stores or logs it.
  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/assessment-run/:runId/authenticate', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
        return res.status(403).json({ detail: 'Operator access is required to run live checks against a target.' });
      }
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/assessment-run/${encodeURIComponent(req.params.runId)}/authenticate`;
      return await reply(res, await forward(path, user, { method: 'POST', body: JSON.stringify(req.body || {}) }), 'Authentication could not be tried.');
    } catch { return res.status(502).json({ detail: 'Authentication could not be tried. Check API availability and retry.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/assess', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId);
      if (!user) return;
      // `?background=true` starts the assessment as a run and answers at once; the page then follows the run.
      const background = req.query?.background === 'true' ? '?background=true' : '';
      // Optional live checks against a saved target (live-target-evidence spec clauses 1-6): only a project
      // operator or administrator may send them, and a Bearer token comes from the OS credential store.
      let live: Record<string, unknown> | undefined;
      if (req.body?.live !== undefined && req.body?.live !== null) {
        if (typeof req.body.live !== 'object') return res.status(422).json({ detail: 'Live-check settings are invalid.' });
        if (dependencies.canOperateProject && !dependencies.canOperateProject(user, req.params.projectId)) {
          return res.status(403).json({ detail: 'Operator access is required to run live checks against a target.' });
        }
        const targetId = String(req.body.live.target_id || '');
        const owned = await ownedTarget(req.params.projectId, targetId, user);
        if (!owned.upstream.ok) return res.status(owned.upstream.status).json(owned.data);
        live = { target_id: targetId, level: req.body.live.level };
        // What the developer gave to authenticate with, for this run only; the API validates it.
        if (req.body.live.auth !== undefined) live.auth = req.body.live.auth;
        if (owned.target.auth_mode === 'bearer') {
          // Without a readable saved token the run still starts: it pauses and asks the developer to authenticate.
          const credential = await callCredentialHelper(targetId, 'code-quality-benchmark-use', 'POST', {}).catch(() => null);
          if (credential?.response.ok && typeof credential.data.token === 'string') live.bearer_token = credential.data.token;
        }
      }
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/assess${background}`;
      const projectPath = '/code-quality/projects/' + encodeURIComponent(req.params.projectId) + '/outline';
      const configResponse = await forward(projectPath, user);
      const config = await configResponse.json().catch(() => ({})) as any;
      let outlineToken: string | undefined;
      let outlineCredentialError: string | undefined;
      const credentialId = config.connection?.credential_id;
      if (configResponse.ok && typeof credentialId === 'string') {
        try {
          const result = await callOutlineCredentialHelper(req.params.projectId, credentialId,
            'code-quality-outline-fetch', 'POST', {});
          if (result.response.ok && typeof result.data.token === 'string') outlineToken = result.data.token;
          else outlineCredentialError = result.data.detail || 'The saved Outline token could not be read from the OS credential store.';
        } catch {
          outlineCredentialError = 'The host OS credential helper is unavailable. Restart the local helper and retry.';
        }
      }
      const externalConfigResponse = await forward(`/code-quality/projects/${encodeURIComponent(req.params.projectId)}/external-analyzers`, user);
      const externalConfig = await externalConfigResponse.json().catch(() => ({})) as any;
      let sonarqubeToken: string | undefined;
      const sonar = externalConfig.settings?.sonarqube;
      if (externalConfigResponse.ok && sonar?.enabled === true && typeof sonar.credential_id === 'string') {
        try {
          const credential = await callSonarCredentialHelper(req.params.projectId, sonar.credential_id,
            'code-quality-sonarqube-fetch', 'POST', {});
          if (credential.response.ok && typeof credential.data.token === 'string') sonarqubeToken = credential.data.token;
        } catch { /* The API reports an unavailable integration without failing other analyzers. */ }
      }
      return await reply(res, await forward(path, user, {
        method: 'POST', body: JSON.stringify({
          ...(outlineToken ? { outline_token: outlineToken } : {}),
          ...(outlineCredentialError ? { outline_credential_error: outlineCredentialError } : {}),
          ...(sonarqubeToken ? { sonarqube_token: sonarqubeToken } : {}),
          ...(live ? { live } : {}),
        }),
      }), 'Assessment could not be completed. Retry the request.');
    } catch {
      return res.status(502).json({ detail: 'Assessment could not be completed. Retry the request.' });
    }
  });

  // Project-scoped rule packs apply to everyone's assessments of that project, so listing or
  // saving one needs access to the project; user packs need only a signed-in user.
  const ruleUser = (res: Response, projectId: unknown) =>
    typeof projectId === 'string' && projectId ? allowed(res, projectId) : authenticated(res);

  app.get('/api/code-quality/rules', needs('code-quality'), async (req, res) => {
    try {
      const projectId = typeof req.query.project_id === 'string' ? req.query.project_id : '';
      const user = ruleUser(res, projectId); if (!user) return;
      const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
      return await reply(res, await forward(`/code-quality/rules${query}`, user), 'Custom rules are unavailable.');
    } catch { return res.status(502).json({ detail: 'Custom rules are unavailable.' }); }
  });

  app.post('/api/code-quality/rules', needs('code-quality'), async (req, res) => {
    try {
      const user = ruleUser(res, req.body?.scope === 'project' ? req.body?.project_id : ''); if (!user) return;
      return await reply(res, await forward('/code-quality/rules', user, { method: 'POST', body: JSON.stringify(req.body) }), 'Rule set could not be saved.');
    } catch { return res.status(502).json({ detail: 'Rule set could not be saved.' }); }
  });

  app.post('/api/code-quality/rules/generate', needs('code-quality'), async (req, res) => {
    try {
      const user = authenticated(res); if (!user) return;
      return await reply(res, await forward('/code-quality/rules/generate', user, { method: 'POST', body: JSON.stringify(req.body) }), 'The rule could not be generated.');
    } catch { return res.status(502).json({ detail: 'The rule could not be generated. Retry.' }); }
  });

  app.post('/api/code-quality/rules/test', needs('code-quality'), async (req, res) => {
    try {
      const user = authenticated(res); if (!user) return;
      return await reply(res, await forward('/code-quality/rules/test', user, { method: 'POST', body: JSON.stringify(req.body) }), 'Rule tests could not run.');
    } catch { return res.status(502).json({ detail: 'Rule tests could not run.' }); }
  });

  app.put('/api/code-quality/rules/:ruleId', needs('code-quality'), async (req, res) => {
    try {
      const user = ruleUser(res, req.body?.scope === 'project' ? req.body?.project_id : ''); if (!user) return;
      return await reply(res, await forward(`/code-quality/rules/${encodeURIComponent(req.params.ruleId)}`, user,
        { method: 'PUT', body: JSON.stringify(req.body) }), 'Rule set could not be updated.');
    } catch { return res.status(502).json({ detail: 'Rule set could not be updated.' }); }
  });

  app.post('/api/code-quality/rules/:ruleId/test', needs('code-quality'), async (req, res) => {
    try {
      const user = authenticated(res); if (!user) return;
      return await reply(res, await forward(`/code-quality/rules/${encodeURIComponent(req.params.ruleId)}/test`, user,
        { method: 'POST', body: '{}' }), 'Rule tests could not run.');
    } catch { return res.status(502).json({ detail: 'Rule tests could not run.' }); }
  });

  app.patch('/api/code-quality/rules/:ruleId/enabled', needs('code-quality'), async (req, res) => {
    try {
      const user = authenticated(res); if (!user) return;
      return await reply(res, await forward(`/code-quality/rules/${encodeURIComponent(req.params.ruleId)}/enabled`, user,
        { method: 'PATCH', body: JSON.stringify(req.body) }), 'Rule state could not be changed.');
    } catch { return res.status(502).json({ detail: 'Rule state could not be changed.' }); }
  });

  app.delete('/api/code-quality/rules/:ruleId', needs('code-quality'), async (req, res) => {
    try {
      const user = authenticated(res); if (!user) return;
      return await reply(res, await forward(`/code-quality/rules/${encodeURIComponent(req.params.ruleId)}`, user,
        { method: 'DELETE' }), 'Rule set could not be deleted.');
    } catch { return res.status(502).json({ detail: 'Rule set could not be deleted.' }); }
  });

  app.post('/api/code-quality/projects/:projectId/revisions/:revisionId/rules/preview', needs('code-quality'), async (req, res) => {
    try {
      const user = allowed(res, req.params.projectId); if (!user) return;
      const path = `/code-quality/projects/${encodeURIComponent(req.params.projectId)}/revisions/${encodeURIComponent(req.params.revisionId)}/rules/preview`;
      return await reply(res, await forward(path, user, { method: 'POST', body: JSON.stringify(req.body) }), 'Rule preview could not complete. Retry.');
    } catch { return res.status(502).json({ detail: 'Rule preview could not complete. Check the project revision and retry.' }); }
  });
  const gitToken = async (projectId: string, credentialId: string): Promise<string | null> => {
    // The fetch operation's token, reused for statuses so the desktop helper needs no new operation (ADR).
    const credential = await callGitCredentialHelper(projectId, credentialId, 'code-quality-github-fetch', 'POST', {});
    return credential.response.ok && typeof credential.data.token === 'string' ? credential.data.token : null;
  };
  return { syncGitTarget, gitToken };
}
