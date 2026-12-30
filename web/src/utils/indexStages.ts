/** Work on a revision's index that goes on after the revision is ready (the API's `stages`). */
export interface IndexStage {
  stage: string;
  state: 'pending' | 'running' | 'complete' | 'partial' | 'failed' | 'skipped';
  done: number;
  total: number;
  error: string | null;
}

const NAMES: Record<string, string> = { references: 'References', embeddings: 'Embeddings' };

/** The stage that still adds to the index, or null when all have finished. */
export const unfinishedStage = (stages: IndexStage[] = []): IndexStage | null =>
  stages.find((stage) => stage.state === 'pending' || stage.state === 'running') ?? null;

/** Whether a user stopped a stage, which then goes on only when asked to. */
export const wasStopped = (stages: IndexStage[] = []): boolean =>
  stages.some((stage) => stage.error === 'cancelled' && (stage.state === 'partial' || stage.state === 'skipped'));

const NO_MODEL = 'no_embedding_model';
const REFUSED = 'refused_by_model';

/** Whether the revision was indexed without an embedding model and there is one now. Cohere has a rebuild of its own. */
export const canAddEmbeddings = (stages: IndexStage[] = [], provider: string): boolean =>
  provider !== 'none' && provider !== 'cohere' && stages.some((stage) => stage.error === NO_MODEL && !unfinishedStage([stage]));

/** Whether the stages can still change by themselves: a failed one is tried again later. */
export const stagesMayChange = (stages: IndexStage[] = []): boolean =>
  !!unfinishedStage(stages) || stages.some((stage) => stage.state === 'failed');

export const stagePercent = (stage: IndexStage): number =>
  stage.total ? Math.min(100, Math.floor(stage.done * 100 / stage.total)) : 0;

/** "Embeddings: 120 of 13,383", and why it stands still; empty for a stage that is complete or does not apply. */
export function describeStage(stage: IndexStage): string {
  if (stage.state === 'complete' || (stage.state === 'skipped' && !stage.error)) return '';
  const name = NAMES[stage.stage] ?? stage.stage;
  if (stage.error === NO_MODEL && !stage.done) return `${name}: none, code is found by keywords`;
  const count = stage.total ? `${name}: ${stage.done.toLocaleString('en-US')} of ${stage.total.toLocaleString('en-US')}` : name;
  // Language servers read the whole project before the first count, which can take minutes.
  if (!stage.total && stage.state === 'running') return `${name}: starting`;
  if (!stage.total && stage.state === 'pending') return `${name}: waiting`;
  if (stage.state === 'failed') return `${count} · failed, will be tried again${stage.error ? ` (${stage.error})` : ''}`;
  if (stage.state === 'partial' && !stage.error) return `${count} · the rest follows with the next revisions`;
  if (stage.error === NO_MODEL) return `${count} · no embedding model`;
  if (stage.error === REFUSED) return `${count} · the model refused the rest, keywords still find it`;
  if (stage.state === 'partial' || stage.state === 'skipped') return `${count} · stopped`;
  return count;
}

/** Says that nothing is being waited for while a background step runs, or after one ended short of its total. */
export function readyNote(stages: IndexStage[] = []): string {
  const stage = unfinishedStage(stages);
  if (!stage) {
    // A partial step without an error ran out of its time. Its count looks like work that is still going on.
    return stages.some((ended) => ended.state === 'partial' && !ended.error)
      ? 'Indexing is finished and nothing is running: you can use search and chat. Some of the index is missing; the next revisions add the rest.' : '';
  }
  const missing = stage.stage === 'references' ? 'some callers and references can be missing' : 'search by meaning is incomplete';
  return `Indexing is done: you can use search and chat now. Until this background step finishes, ${missing}, and Code Quality assessment waits for it.`;
}
