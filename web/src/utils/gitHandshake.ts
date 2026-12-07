/**
 * Git source handshake view (@.archcore/code-quality/git-source-handshake.spec.md clause 15): how each step reads in
 * the Git source tab. The web server decides every state; these helpers only present it.
 */

export type StepName = 'repository' | 'status_scope' | 'webhook' | 'delivery';
export type StepState = 'passed' | 'failed' | 'unknown' | 'skipped';
export type HandshakeStep = { name: StepName; state: StepState; reason: string; fix: string };
export type HandshakeView = {
  provider: 'gitlab' | 'github'; webhook_url: string; can_manage_webhooks: boolean; steps: HandshakeStep[];
  manual?: { webhook_url: string; events: string[] };
};

export const STEP_LABEL: Record<StepName, string> = {
  repository: 'Repository reachable',
  status_scope: 'Can post commit statuses',
  webhook: 'Webhook registered',
  delivery: 'Test delivery verified',
};

export type Tone = 'ok' | 'bad' | 'warn' | 'dim';
const TONE: Record<StepState, Tone> = { passed: 'ok', failed: 'bad', unknown: 'warn', skipped: 'dim' };
export const stepTone = (state: StepState): Tone => TONE[state] ?? 'dim';

/** One line over the steps: done when all pass, else the count and the first step that needs attention. */
export function handshakeSummary(view: HandshakeView): { done: boolean; text: string } {
  const passed = view.steps.filter((item) => item.state === 'passed').length;
  if (passed === view.steps.length) return { done: true, text: `Connected: all ${passed} steps passed.` };
  const next = view.steps.find((item) => item.state === 'failed') ?? view.steps.find((item) => item.state !== 'passed');
  return { done: false, text: `${passed} of ${view.steps.length} steps passed.${next ? ` Next: ${STEP_LABEL[next.name]}.` : ''}` };
}

/** The register button appears only when the app may manage webhooks and none points at the address yet. */
export const offerRegistration = (view: HandshakeView) =>
  view.can_manage_webhooks && view.steps.some((item) => item.name === 'webhook' && item.state === 'failed');
