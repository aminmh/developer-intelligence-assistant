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

/** Whether the stages can still change by themselves: a failed one is tried again later. */
export const stagesMayChange = (stages: IndexStage[] = []): boolean =>
  !!unfinishedStage(stages) || stages.some((stage) => stage.state === 'failed');

export const stagePercent = (stage: IndexStage): number =>
  stage.total ? Math.min(100, Math.floor(stage.done * 100 / stage.total)) : 0;

/** "Embeddings: 120 of 13,383", and why it stands still; empty for a stage that is complete or does not apply. */
export function describeStage(stage: IndexStage): string {
  if (stage.state === 'complete' || (stage.state === 'skipped' && !stage.error)) return '';
  const name = NAMES[stage.stage] ?? stage.stage;
  const count = stage.total ? `${name}: ${stage.done.toLocaleString('en-US')} of ${stage.total.toLocaleString('en-US')}` : name;
  if (stage.state === 'failed') return `${count} · failed, will be tried again${stage.error ? ` (${stage.error})` : ''}`;
  if (stage.state === 'partial' && !stage.error) return `${count} · the rest follows with the next revisions`;
  if (stage.state === 'partial' || stage.state === 'skipped') return `${count} · stopped`;
  return count;
}
