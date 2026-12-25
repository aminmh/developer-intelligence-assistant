/** A stand-in for the server's event routes, and a recorder of what the client reports (used by two test files). */
import assert from 'node:assert/strict';
import type { DeliveryApi, DeliveryHost } from '../src/delivery';
import type { ChangeEvent } from '../src/model';

export const FAST = { watchdogMs: 5, pollMs: 15, backoffMs: () => 5 };

export function event(seq: number, project: string): ChangeEvent {
  return { seq, event_id: `ce_${project}_${seq}`, source_id: 'cs_1', provider_project_id: 'api', consumer_project_id: project,
    kind: 'contract', from_version_id: 'cv_a', to_version_id: 'cv_b', from_revision_id: null, to_revision_id: null,
    max_severity: 'breaking', summary: { breaking: 1, risky: 0, safe: 0 }, headline: [], created_at: '2026-12-25T10:00:00Z' };
}

export async function until(condition: () => boolean, message: string | (() => string)): Promise<void> {
  for (let waited = 0; waited < 2000; waited += 2) {
    if (condition()) return;
    await new Promise((resolve) => setTimeout(resolve, 2));
  }
  assert.fail(`timed out: ${typeof message === 'string' ? message : message()}`);
}

/** A server whose stream is held back (or works), and whose long polls wait until `push`, `fail` or `allow`. */
export class FakeApi implements DeliveryApi {
  readonly stored = new Map<string, ChangeEvent[]>();
  readonly errors = new Map<string, Error>();
  readonly requests: Array<{ project: string; after: number; wait: number }> = [];
  readonly streams: string[][] = [];
  streamWorks = false;
  streamError: Error | undefined;
  private held: Array<{ project: string; settle: () => void }> = [];
  private sink: ((event: ChangeEvent) => void) | undefined;
  private closeStream: (() => void) | undefined;

  holding(project: string): boolean { return this.held.some((row) => row.project === project); }

  push(row: ChangeEvent): void {
    const project = row.consumer_project_id;
    this.stored.set(project, [...this.stored.get(project) ?? [], row]);
    this.sink?.(row);
    this.release(project);
  }

  fail(project: string, error: Error): void { this.errors.set(project, error); this.release(project); }

  endStream(): void { this.closeStream?.(); }

  private release(project: string): void {
    const ready = this.held.filter((row) => row.project === project);
    this.held = this.held.filter((row) => row.project !== project);
    for (const row of ready) row.settle();
  }

  events(project: string, after: number, wait: number, cancel: AbortSignal): Promise<{ events: ChangeEvent[] }> {
    this.requests.push({ project, after, wait });
    const answer = () => {
      const error = this.errors.get(project);
      if (error) throw error;
      return { events: (this.stored.get(project) ?? []).filter((row) => row.seq > after).reverse() };
    };
    return new Promise((resolve, reject) => {
      const settle = () => { try { resolve(answer()); } catch (error) { reject(error); } };
      cancel.addEventListener('abort', () => reject(new Error('aborted')));
      if (!wait || this.errors.has(project) || (this.stored.get(project) ?? []).some((row) => row.seq > after)) settle();
      else this.held.push({ project, settle });
    });
  }

  stream(projects: string[], signal: AbortSignal, onEvent: (event: ChangeEvent) => void, onOpen: () => void): Promise<void> {
    this.streams.push(projects);
    if (this.streamError) return Promise.reject(this.streamError);
    return new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(new Error('aborted')));
      if (!this.streamWorks) return;
      this.sink = onEvent;
      this.closeStream = () => { this.sink = undefined; resolve(); };
      onOpen();
    });
  }
}

export class Recorder implements DeliveryHost {
  readonly shown: Array<{ id: string; notify: boolean }> = [];
  readonly lost: string[] = [];
  rejected = 0;
  onEvents(events: ChangeEvent[], notify: boolean): void { for (const row of events) this.shown.push({ id: row.event_id, notify }); }
  onChange(): void { /* the tests read the state itself */ }
  onAccessLost(project: string): void { this.lost.push(project); }
  onTokenRejected(): void { this.rejected += 1; }
  ids(): string[] { return this.shown.map((row) => row.id); }
}
