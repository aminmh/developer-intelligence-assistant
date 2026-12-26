import type { Express } from 'express';
import { createHash, timingSafeEqual } from 'node:crypto';
import { moduleRunning } from './modules';
import { deployEventFromGitLab, forwardDeployEvent } from './releaseStatusPublisher';

/**
 * GitLab push webhook: a verified push makes Developer Assistant fetch the branch head and index it, so API
 * consumers hear about the change without anyone running an index command.
 * Spec: .archcore/frontend-assist/contract-change-notifications.spec.md (automatic triggers);
 * gateway exposure: .archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md.
 *
 * Registered before session authentication: GitLab has no session. The shared secret (X-Gitlab-Token) is
 * the only credential, compared in constant time. As with the GitHub webhook, the payload's commits are never
 * trusted: the branch is fetched again and only the repository, branch and pusher name are read from it.
 */
export type GitTarget = { project_id: string; user_id: string; credential_id: string; branch?: string; remote_url?: string | null };

export type GitWebhookDependencies = {
  apiUrl: string;
  internalSecret: string;
  /** Fetch and index a configured Git source (shared with the GitHub webhook and the scheduled reconcile). */
  syncGitTarget: (target: GitTarget, pushedBy?: string) => Promise<boolean>;
  secret?: () => string;
};

export const GITLAB_WEBHOOK_PATH = '/api/git/gitlab/webhook';
const MAX_PAYLOAD_BYTES = 1_000_000;

function sameSecret(given: string, expected: string): boolean {
  const a = Buffer.from(given);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

type WebhookTarget = GitTarget & { repository?: string; secret_sha256?: string };

/** The configured source for a repository URL, or null when none uses it (or the lookup failed). */
async function lookupTarget(deps: GitWebhookDependencies, repository: unknown): Promise<WebhookTarget | null> {
  if (typeof repository !== 'string' || !repository || repository.length > 500) return null;
  try {
    const response = await fetch(`${deps.apiUrl}/telemetry/git/webhook-target?repository=${encodeURIComponent(repository)}`,
      { headers: { 'X-Internal-Secret': deps.internalSecret } });
    if (!response.ok) return null;
    return await response.json() as WebhookTarget;
  } catch { return null; }
}

const sha256 = (value: string) => createHash('sha256').update(value).digest('hex');

export function registerGitLabWebhook(app: Express, deps: GitWebhookDependencies) {
  const secretOf = deps.secret ?? (() => process.env.GIT_GITLAB_WEBHOOK_SECRET || '');
  app.post(GITLAB_WEBHOOK_PATH, async (req, res) => {
    if (Number(req.header('content-length') || 0) > MAX_PAYLOAD_BYTES) {
      return res.status(413).json({ detail: 'GitLab webhook payload exceeds the configured limit.' });
    }
    const payload = (req.body && typeof req.body === 'object') ? req.body as any : {};
    const given = req.header('x-gitlab-token') || '';
    // The source's own secret first (git-source-handshake clauses 5 and 7): the payload only says which source to
    // check, and an unknown repository is refused exactly like a wrong secret (F1).
    const target = await lookupTarget(deps, payload.project?.web_url);
    const envSecret = secretOf();
    let verified: boolean;
    if (target?.secret_sha256) {
      verified = sameSecret(sha256(given), target.secret_sha256);
    } else if (envSecret.length >= 32) {
      verified = sameSecret(given, envSecret);
    } else if (target || !payload.project?.web_url) {
      // Nothing to verify with: neither the source nor the server has a secret (spec clause 25 of contract changes).
      return res.status(503).json({ detail: 'GitLab webhook verification is not configured.' });
    } else {
      verified = false;
    }
    if (!verified) return res.status(401).json({ detail: 'GitLab webhook verification failed.' });
    if (target?.repository) {
      // A verified delivery proves the handshake's last step (clause 8); recording it never blocks the event.
      await fetch(`${deps.apiUrl}/telemetry/git/webhook-verified`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': deps.internalSecret },
        body: JSON.stringify({ repository: target.repository }), signal: AbortSignal.timeout(2000),
      }).catch(() => undefined);
    }
    if (req.header('x-gitlab-event') === 'Deployment Hook') {
      // A successful deploy records the environment's release baseline (release-gate-automation spec clause 6).
      const event = deployEventFromGitLab(payload);
      if (!event || !await moduleRunning(app, 'release-gate')) return res.status(202).json({ accepted: true, ignored: true });
      try {
        const forwarded = await forwardDeployEvent(deps.apiUrl, deps.internalSecret, event);
        return res.status(forwarded.status).json(forwarded.status === 202 ? { accepted: true, ...(forwarded.body as object) }
          : { detail: 'The release baseline could not be recorded.' });
      } catch { return res.status(503).json({ detail: 'The release baseline could not be recorded.' }); }
    }
    if (req.header('x-gitlab-event') === 'Merge Request Hook') {
      // A merge can lead to a next task (planning spec clauses 23 and 27). Only the repository and the number go on; the
      // API reads the merge request from GitLab, and its 10-minute check repairs what fails here.
      const { action, iid } = payload.object_attributes ?? {};
      if (action !== 'merge' || !Number.isSafeInteger(iid) || iid < 1 || !target?.repository || !await moduleRunning(app, 'planning')) {
        return res.status(202).json({ accepted: true, ignored: true });
      }
      const forwarded = await fetch(`${deps.apiUrl}/planning/merges/events`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Internal-Secret': deps.internalSecret },
        body: JSON.stringify({ repository: target.repository, iid }), signal: AbortSignal.timeout(10_000),
      }).catch(() => null);
      return forwarded?.ok ? res.status(202).json({ accepted: true }) : res.status(503).json({ detail: 'The merge could not be passed on.' });
    }
    if (req.header('x-gitlab-event') !== 'Push Hook') return res.status(202).json({ accepted: true, ignored: true });
    const ref = payload.ref;
    const deleted = /^0+$/.test(String(payload.after || ''));
    if (!target || typeof ref !== 'string' || deleted || ref !== `refs/heads/${target.branch}`) {
      return res.status(202).json({ accepted: true, ignored: true });
    }
    try {
      const pushedBy = typeof payload.user_name === 'string' ? payload.user_name.slice(0, 200) : undefined;
      const { project_id, user_id, credential_id, branch, remote_url } = target;
      if (!await deps.syncGitTarget({ project_id, user_id, credential_id, branch, ...(remote_url ? { remote_url } : {}) }, pushedBy)) {
        return res.status(503).json({ detail: 'Verified webhook synchronization failed.' });
      }
      return res.status(202).json({ accepted: true });
    } catch { return res.status(503).json({ detail: 'Verified webhook synchronization failed.' }); }
  });
}
