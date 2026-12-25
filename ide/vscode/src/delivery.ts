/**
 * How change events reach the editor: the first connection, the live stream, and long-polling (no editor APIs).
 *
 * Spec: .archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 1-6)
 *
 * Every project has its own cursor and its own state, so one project that is slow, unreachable or no longer
 * allowed never holds back the others.
 */
import { ApiError } from './api';
import type { ChangeEvent } from './model';

export const LONG_POLL_SECONDS = 25;
const MAX_BACKOFF_MS = 60_000;

/** `connecting` until the first answer; `forbidden` is final until the extension reconnects. */
export type ProjectState = 'connecting' | 'live' | 'unreachable' | 'forbidden';

export interface DeliveryApi {
  events(projectId: string, after: number, waitSeconds: number, cancel: AbortSignal): Promise<{ events: ChangeEvent[] }>;
  stream(projectIds: string[], signal: AbortSignal, onEvent: (event: ChangeEvent) => void, onOpen: () => void): Promise<void>;
}

export interface DeliveryHost {
  /** Events of one project, oldest first; they may repeat. `notify` is false for what existed before the start. */
  onEvents(events: ChangeEvent[], notify: boolean): void;
  /** The connection or a project's state changed. */
  onChange(): void;
  onAccessLost(projectId: string): void;
  onTokenRejected(): void;
}

export interface DeliveryTimes {
  /** How long the live stream may stay silent before the extension switches to long-polling. */
  watchdogMs: number;
  /** How often to ask again while the stream is down, or for a project that did not answer. */
  pollMs: number;
  backoffMs(failures: number): number;
}

const TIMES: DeliveryTimes = {
  watchdogMs: 10_000,
  pollMs: 2 * 60_000,
  backoffMs: (failures) => Math.min(MAX_BACKOFF_MS, 1000 * 2 ** failures),
};

/** Resolves after `ms`, or at once when `signal` aborts. */
function sleep(ms: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => { clearTimeout(timer); signal.removeEventListener('abort', done); resolve(); };
    const timer = setTimeout(done, ms);
    signal.addEventListener('abort', done);
  });
}

/** The token itself was refused, so trying again cannot help. */
export function isTokenRejected(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

/**
 * Run the first exchange with the server until it succeeds, waiting longer after each failure (at most 60 s).
 * Resolves to undefined when `signal` aborts; rejects only when the server refuses the token.
 */
export async function retryUntilReachable<T>(attempt: () => Promise<T>, signal: AbortSignal,
                                             onUnreachable: (error: unknown) => void,
                                             backoffMs = TIMES.backoffMs): Promise<T | undefined> {
  for (let failures = 1; !signal.aborted; failures += 1) {
    try {
      const result = await attempt();
      return signal.aborted ? undefined : result;
    } catch (error) {
      if (signal.aborted) return undefined;
      if (isTokenRejected(error)) throw error;
      onUnreachable(error);
      await sleep(backoffMs(failures), signal);
    }
  }
  return undefined;
}

export class Delivery {
  /** 'stream' while the live stream works; 'longpoll' when a proxy or tunnel holds it back. */
  mode: 'stream' | 'longpoll' = 'stream';
  private streamOpen = false;
  private readonly states = new Map<string, ProjectState>();
  private readonly cursors = new Map<string, number>();
  private readonly stopped = new AbortController();
  private stream: AbortController | undefined;
  private pollTimer: NodeJS.Timeout | undefined;
  private readonly times: DeliveryTimes;

  constructor(private readonly api: DeliveryApi, private readonly host: DeliveryHost, projects: string[],
              times: Partial<DeliveryTimes> = {}) {
    this.times = { ...TIMES, ...times };
    for (const project of projects) this.states.set(project, 'connecting');
  }

  /** Load what exists, then keep listening until `stop`. Resolves once every project was asked once. */
  async start(): Promise<void> {
    const listed = this.catchUp(this.active());
    this.connect(0);                                              // a slow project does not hold back the others
    this.pollTimer = setInterval(() => {
      if (this.mode === 'longpoll') return;                       // its loops retry by themselves
      void this.catchUp(this.streamOpen ? this.inState('unreachable') : this.active());
    }, this.times.pollMs);
    await listed;
  }

  stop(): void {
    this.stopped.abort();
    this.stream?.abort();
    clearInterval(this.pollTimer);
  }

  /** Whether changes arrive as they happen for every project that can be reached. */
  get live(): boolean {
    if (this.mode === 'stream') return this.streamOpen;
    return this.inState('live').length > 0;
  }

  inState(state: ProjectState): string[] {
    return [...this.states].filter(([, value]) => value === state).map(([project]) => project);
  }

  private active(): string[] {
    return [...this.states.keys()].filter((project) => this.states.get(project) !== 'forbidden');
  }

  // ── answers ─────────────────────────────────────────────────────────────

  private received(project: string, events: ChangeEvent[]): void {
    const known = this.cursors.get(project);
    this.cursors.set(project, Math.max(known ?? 0, ...events.map((event) => event.seq)));
    this.setState(project, 'live');
    // A project's first answer is its history: list it without announcing every old change.
    if (events.length) this.host.onEvents([...events].sort((a, b) => a.seq - b.seq), known !== undefined);
  }

  /** Records a failed request of one project. Returns false when asking again is pointless. */
  private failed(project: string, error: unknown): boolean {
    if (this.stopped.signal.aborted) return false;
    if (isTokenRejected(error)) {
      this.stop();
      this.host.onTokenRejected();
      return false;
    }
    if (error instanceof ApiError && error.status === 403) {
      const first = this.states.get(project) !== 'forbidden';
      this.setState(project, 'forbidden');
      if (first) this.host.onAccessLost(project);
      return false;
    }
    this.setState(project, 'unreachable');
    return true;
  }

  private setState(project: string, state: ProjectState): void {
    if (this.states.get(project) === state) return;
    this.states.set(project, state);
    this.host.onChange();
  }

  /** Ask each project once for what it has after its cursor; each answer is shown as it arrives. */
  private async catchUp(projects: string[]): Promise<void> {
    const { signal } = this.stopped;
    await Promise.all(projects.map(async (project) => {
      try {
        const { events } = await this.api.events(project, this.cursors.get(project) ?? 0, 0, signal);
        if (!signal.aborted) this.received(project, events);
      } catch (error) {
        this.failed(project, error);
      }
    }));
  }

  // ── live stream ─────────────────────────────────────────────────────────

  private connect(attempt: number): void {
    const projects = this.active();
    if (this.stopped.signal.aborted || !projects.length) return;
    const controller = new AbortController();
    this.stream = controller;
    let failure: unknown;
    // Some tunnels (cloudflared over HTTP/2, for example) deliver the stream's headers but hold back its
    // data. If the stream does not say "connected" in time, stop trusting it and long-poll instead.
    const watchdog = setTimeout(() => {
      if (this.stream !== controller) return;
      this.stream = undefined;
      controller.abort();
      this.startLongPoll();
    }, this.times.watchdogMs);
    this.api.stream(projects, controller.signal, (event) => this.pushed(event), () => {
      clearTimeout(watchdog);
      if (controller.signal.aborted) return;
      attempt = 0;
      this.streamOpen = true;
      this.host.onChange();
      void this.catchUp(projects);                                // anything pushed while reconnecting
    }).catch((error) => { failure = error; }).finally(async () => {
      clearTimeout(watchdog);
      if (controller.signal.aborted || this.stream !== controller) return;
      if (isTokenRejected(failure)) { this.failed(projects[0], failure); return; }
      if (this.streamOpen) { this.streamOpen = false; this.host.onChange(); }
      // The stream is refused as a whole when one project is not allowed: ask each one, to drop only that one.
      if (failure instanceof ApiError && failure.status === 403) await this.catchUp(projects);
      await sleep(this.times.backoffMs(attempt), this.stopped.signal);
      if (this.stream === controller) this.connect(attempt + 1);
    });
  }

  private pushed(event: ChangeEvent): void {
    const project = event.recipient_project_id || event.consumer_project_id;
    if (this.stopped.signal.aborted || this.states.get(project) === 'forbidden') return;
    // Without a first answer the cursor stays unset, so the project's history is still asked for.
    const known = this.cursors.get(project);
    if (known !== undefined) this.cursors.set(project, Math.max(known, event.seq));
    this.host.onEvents([event], true);
  }

  // ── long-polling ────────────────────────────────────────────────────────

  private startLongPoll(): void {
    if (this.stopped.signal.aborted) return;
    this.mode = 'longpoll';
    this.streamOpen = false;
    this.host.onChange();
    for (const project of this.active()) void this.poll(project);
  }

  /** One project's loop: the server holds each request until a change arrives; repeat until stopped. */
  private async poll(project: string): Promise<void> {
    const { signal } = this.stopped;
    let failures = 0;
    while (!signal.aborted) {
      const cursor = this.cursors.get(project);
      try {
        const { events } = await this.api.events(project, cursor ?? 0, cursor === undefined ? 0 : LONG_POLL_SECONDS, signal);
        if (signal.aborted) return;
        failures = 0;
        this.received(project, events);
      } catch (error) {
        if (!this.failed(project, error)) return;
        failures += 1;
        await sleep(this.times.backoffMs(failures), signal);
      }
    }
  }
}
