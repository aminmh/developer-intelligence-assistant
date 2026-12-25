import type { RuntimeProjectRecord } from '../types';

export type RuntimeProjectOption = RuntimeProjectRecord & { key: string };

export function runtimeSetupReadiness(
  projectId: string, commit: string,
  revisions: Pick<RuntimeProjectRecord, 'project_id' | 'revision_id' | 'commit_sha' | 'state'>[],
  inventoryAvailable = true,
): { status: 'ready' | 'missing' | 'mismatch' | 'unknown'; revisionId?: string } {
  if (!inventoryAvailable) return { status: 'unknown' };
  const ready = revisions.filter((row) => row.project_id === projectId && row.state === 'ready' && row.revision_id);
  const matching = ready.find((row) => commit && row.commit_sha === commit);
  if (matching) return { status: 'ready', revisionId: matching.revision_id! };
  return { status: ready.length ? 'mismatch' : 'missing' };
}

/** Ready indexed revisions of a project with a full commit, newest first, one row per revision. */
export function reusableRevisions(
  projectId: string,
  revisions: Pick<RuntimeProjectRecord, 'project_id' | 'revision_id' | 'commit_sha' | 'state' | 'updated_at'>[],
): { revisionId: string; commit: string; updatedAt: string }[] {
  const seen = new Set<string>();
  return revisions
    .filter((row) => row.project_id === projectId && row.state === 'ready' && row.revision_id
      && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(row.commit_sha || ''))
    .filter((row) => !seen.has(row.revision_id!) && !!seen.add(row.revision_id!))
    .map((row) => ({ revisionId: row.revision_id!, commit: row.commit_sha!, updatedAt: row.updated_at || '' }))
    .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
}

/** The revision containers should appear under: the one matching the detected commit, else the newest, else none. */
export function defaultReusedRevision(revisions: { revisionId: string; commit: string }[], detectedCommit: string): string {
  return revisions.find((row) => row.commit === detectedCommit)?.revisionId || revisions[0]?.revisionId || '';
}

export function phpRuntimeSetupCommand(directory: string, projectId: string): string {
  const quote = (value: string) => `'${value.replaceAll("'", "'\\''")}'`;
  return `just php-otel-setup ${quote(directory)} --project-id ${quote(projectId)}`;
}

const PLACEHOLDER_COMMIT = /^0+$/; // databases are labelled with an all-zero commit, which is not a running revision

/** Whether containers of this commit are running now: the option's commit is one a running container reports. */
export function runsNow(option: Pick<RuntimeProjectRecord, 'commit_sha' | 'running_commit_shas'>): boolean {
  const commit = option.commit_sha;
  return !!commit && !PLACEHOLDER_COMMIT.test(commit) && (option.running_commit_shas || []).includes(commit);
}

/** "3 min ago" for an ISO time, "just now" under a minute; empty when the time is unreadable. */
export function agoText(iso: string | undefined | null, now = Date.now()): string {
  const then = iso ? Date.parse(iso) : NaN;
  if (!Number.isFinite(then)) return '';
  const seconds = Math.max(0, Math.round((now - then) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}

/** The revision of a project that sent the newest server span: the one the application is configured with. */
export function receivingOption<T extends RuntimeProjectOption>(options: T[], projectId: string): T | null {
  let best: T | null = null;
  for (const option of options) {
    if (option.project_id !== projectId || !option.revision_id || !option.telemetry?.last_span_at) continue;
    if (!best || option.telemetry.last_span_at > best.telemetry!.last_span_at) best = option;
  }
  return best;
}

/** What to tell a developer looking at a revision: it receives traces, or another revision of the project does. */
export function traceNote<T extends RuntimeProjectOption>(selected: T | null, options: T[]):
  { kind: 'receiving' | 'elsewhere' | 'none'; target?: T } {
  if (!selected?.revision_id) return { kind: 'none' };
  if (selected.telemetry?.last_span_at) return { kind: 'receiving' };
  const other = receivingOption(options, selected.project_id);
  return other ? { kind: 'elsewhere', target: other } : { kind: 'none' };
}

/** The text of a project / revision option in the selector: which revision it is, where it came from, and whether
 *  its containers are running or traces are arriving, so the revision Runtime was set up with is easy to spot. */
export function runtimeOptionLabel(option: RuntimeProjectOption, now = Date.now()): string {
  const revision = option.revision_id ? `Revision ${option.revision_id.slice(4, 12)}` : 'Docker only · no indexed revision';
  const commit = option.commit_sha && !PLACEHOLDER_COMMIT.test(option.commit_sha) && option.revision_id ? option.commit_sha.slice(0, 7) : '';
  const source = [option.commit?.branch, commit].filter(Boolean).join(' ');
  const traces = option.telemetry?.last_span_at ? `◉ traces ${agoText(option.telemetry.last_span_at, now)}` : '';
  return [option.project_id, revision, source, runsNow(option) ? '● running now' : '', traces].filter(Boolean).join(' · ');
}

// Source revisions have their own identity; ZIP uploads need no Git commit.
export function runtimeProjectOptions(projects: RuntimeProjectRecord[]): RuntimeProjectOption[] {
  const options = new Map<string, RuntimeProjectOption>();
  // A running commit that some revision of the same project covers needs no "Docker only" option of its own.
  const indexedCommits = new Map<string, Set<string>>();
  for (const project of projects) {
    if (project.revision_id && project.commit_sha) {
      indexedCommits.set(project.project_id, (indexedCommits.get(project.project_id) || new Set()).add(project.commit_sha));
    }
  }
  for (const project of projects) {
    if (project.revision_id) {
      const key = `${project.project_id}:${project.revision_id}`;
      options.set(key, { ...project, key });
    }
    for (const commit of [project.commit_sha, ...(project.running_commit_shas || [])]) {
      if (!commit || PLACEHOLDER_COMMIT.test(commit) || indexedCommits.get(project.project_id)?.has(commit)
          || (project.revision_id && commit === project.commit_sha)) continue;
      const key = `${project.project_id}:docker-only`;
      if (!options.has(key)) options.set(key, {
        ...project, key, commit_sha: commit, revision_id: null, state: 'awaiting_source',
      });
    }
  }
  return [...options.values()];
}

/** The revision a Runtime setup used: recorded by newer helpers, else the indexed revision of the setup's commit. */
export function setupRevisionId(
  setup: { project_id: string; commit?: string | null; revision_id?: string | null },
  projects: Pick<RuntimeProjectRecord, 'project_id' | 'revision_id' | 'commit_sha'>[],
): string | null {
  if (setup.revision_id) return setup.revision_id;
  if (!setup.commit) return null;
  return projects.find((row) => row.project_id === setup.project_id && row.commit_sha === setup.commit && row.revision_id)?.revision_id || null;
}

export interface UnindexedRevision { project_id: string; revision_id: string; last_span_at: string; server_spans: number }

/** The ready indexed revisions of a project a developer can point the app at, newest first (at most `limit`). */
export function pointAtOptions(options: RuntimeProjectOption[], projectId: string, limit = 3): RuntimeProjectOption[] {
  return options.filter((item) => item.project_id === projectId && item.revision_id && item.state === 'ready')
    .sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || '')).slice(0, limit);
}

/** The revision the project's app reports under when it is not indexed and nothing indexed has sent anything newer. */
export function unindexedReporter(
  unindexed: UnindexedRevision[], options: RuntimeProjectOption[], projectId: string,
): UnindexedRevision | null {
  const newestIndexed = options.filter((item) => item.project_id === projectId && item.telemetry?.last_span_at)
    .map((item) => item.telemetry!.last_span_at).sort().pop() || '';
  return unindexed.find((item) => item.project_id === projectId && item.last_span_at > newestIndexed) || null;
}

/** The line to put in the application's .env to report under an indexed revision. */
export const revisionEnvLine = (revisionId: string): string => `INDEXER_REVISION_ID=${revisionId}`;
