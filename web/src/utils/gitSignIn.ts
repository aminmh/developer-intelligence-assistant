export type GitProvider = { provider: 'gitlab' | 'github'; label: string; host: string };

/** The provider a subject signed in with; null for an SSO account. */
export const providerOf = (subject: string | undefined, providers: GitProvider[]) =>
  providers.find((item) => subject?.startsWith(`${item.provider}:`)) ?? null;

/** `team/My Shop` → `My-Shop`: a starting point the user can edit. */
export const suggestProjectId = (path: string) =>
  (path.split('/').pop() ?? '').replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^[^A-Za-z0-9]+/, '').slice(0, 128);

export const signInMessage = (outcome: string | null) => ({
  failed: 'Sign-in did not finish. Try again.',
  no_projects: 'You signed in, but none of your repositories is connected to a project here. Ask an administrator to connect one or to give you access.',
  unavailable: 'Git could not be reached to check your access. Try again in a few minutes.',
} as Record<string, string>)[outcome ?? ''] ?? '';

/** "GitLab, checked 2 days ago" for a member whose access comes from Git. */
export const gitMemberNote = (git: { provider: string; checked_at: string; active: boolean }, now = Date.now()) => {
  const days = Math.max(0, Math.floor((now - Date.parse(git.checked_at)) / 86_400_000));
  const when = days === 0 ? 'today' : days === 1 ? 'yesterday' : `${days} days ago`;
  return `from ${git.provider === 'github' ? 'GitHub' : 'GitLab'}, ${git.active ? `checked ${when}` : `paused until they sign in again (checked ${when})`}`;
};
