import type { Express } from 'express';
import { timingSafeEqual } from 'node:crypto';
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
export type GitTarget = { project_id: string; user_id: string; credential_id: string; branch?: string };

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

export function registerGitLabWebhook(app: Express, deps: GitWebhookDependencies) {
  const secretOf = deps.secret ?? (() => process.env.GIT_GITLAB_WEBHOOK_SECRET || '');
  app.post(GITLAB_WEBHOOK_PATH, async (req, res) => {
    const secret = secretOf();
    if (secret.length < 32) return res.status(503).json({ detail: 'GitLab webhook verification is not configured.' });
    if (Number(req.header('content-length') || 0) > MAX_PAYLOAD_BYTES) {
      return res.status(413).json({ detail: 'GitLab webhook payload exceeds the configured limit.' });
    }
    if (!sameSecret(req.header('x-gitlab-token') || '', secret)) {
      return res.status(401).json({ detail: 'GitLab webhook verification failed.' });
    }
    const payload = (req.body && typeof req.body === 'object') ? req.body as any : {};
    if (req.header('x-gitlab-event') === 'Deployment Hook') {
      // A successful deploy records the environment's release baseline (release-gate-automation spec clause 6).
      const event = deployEventFromGitLab(payload);
      if (!event) return res.status(202).json({ accepted: true, ignored: true });
      try {
        const forwarded = await forwardDeployEvent(deps.apiUrl, deps.internalSecret, event);
        return res.status(forwarded.status).json(forwarded.status === 202 ? { accepted: true, ...(forwarded.body as object) }
          : { detail: 'The release baseline could not be recorded.' });
      } catch { return res.status(503).json({ detail: 'The release baseline could not be recorded.' }); }
    }
    if (req.header('x-gitlab-event') !== 'Push Hook') return res.status(202).json({ accepted: true, ignored: true });
    const repository = payload.project?.web_url;
    const ref = payload.ref;
    const deleted = /^0+$/.test(String(payload.after || ''));
    if (typeof repository !== 'string' || typeof ref !== 'string' || deleted) {
      return res.status(202).json({ accepted: true, ignored: true });
    }
    try {
      const targetResponse = await fetch(
        `${deps.apiUrl}/telemetry/git/webhook-target?repository=${encodeURIComponent(repository)}`,
        { headers: { 'X-Internal-Secret': deps.internalSecret } });
      const target = await targetResponse.json().catch(() => ({})) as GitTarget;
      if (!targetResponse.ok || ref !== `refs/heads/${target.branch}`) return res.status(202).json({ accepted: true, ignored: true });
      const pushedBy = typeof payload.user_name === 'string' ? payload.user_name.slice(0, 200) : undefined;
      if (!await deps.syncGitTarget(target, pushedBy)) return res.status(503).json({ detail: 'Verified webhook synchronization failed.' });
      return res.status(202).json({ accepted: true });
    } catch { return res.status(503).json({ detail: 'Verified webhook synchronization failed.' }); }
  });
}
