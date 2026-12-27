import assert from 'node:assert/strict';
import test from 'node:test';
import { handshakeSummary, offerRegistration, STEP_LABEL, stepTone, type HandshakeView } from '../src/utils/gitHandshake';

const view = (states: string[], extra: Partial<HandshakeView> = {}): HandshakeView => ({
  provider: 'gitlab', webhook_url: 'https://dia.example.com/api/git/gitlab/webhook', can_manage_webhooks: true,
  steps: (['repository', 'webhook', 'delivery'] as const).map((name, index) =>
    ({ name, state: states[index] as any, reason: `${name} reason`, fix: states[index] === 'failed' ? `${name} fix` : '' })),
  ...extra,
});

test('every step has a label and a tone; failures are bad, unknowns are warnings', () => {
  assert.deepEqual(Object.keys(STEP_LABEL), ['repository', 'webhook', 'delivery']);
  assert.deepEqual(['passed', 'failed', 'unknown', 'skipped'].map((state) => stepTone(state as any)), ['ok', 'bad', 'warn', 'dim']);
});

test('the summary counts passed steps and names the first one that needs attention', () => {
  assert.deepEqual(handshakeSummary(view(['passed', 'passed', 'passed'])), { done: true, text: 'Connected: all 3 steps passed.' });
  assert.deepEqual(handshakeSummary(view(['passed', 'failed', 'skipped'])),
    { done: false, text: '1 of 3 steps passed. Next: Webhook registered.' });
});

test('registration is offered only when the token may manage webhooks and the webhook step failed', () => {
  assert.equal(offerRegistration(view(['passed', 'failed', 'unknown'])), true);
  assert.equal(offerRegistration(view(['passed', 'passed', 'unknown'])), false);
  assert.equal(offerRegistration(view(['passed', 'failed', 'unknown'], { can_manage_webhooks: false })), false);
  assert.equal(offerRegistration(view(['failed', 'skipped', 'skipped'])), false);
});
