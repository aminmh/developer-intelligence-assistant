/** HTTP client for the Developer Assistant `/api/ide` routes (no editor APIs). */
import { withoutCredentials, type ChangeEvent, type ContractPatch, type DraftPreview, type EventDetail } from './model';
import type { NextTask } from './nextTasks';
import { SseParser } from './sse';

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

export interface GeneratedFiles {
  target: string;
  files: Array<{ path: string; content: string }>;
  notes: string[];
}

export class DeveloperAssistantApi {
  constructor(private readonly baseUrl: string, private readonly token: string) {}

  private url(path: string): string {
    return `${this.baseUrl.replace(/\/+$/, '')}/api/ide${path}`;
  }

  private async request<T>(path: string, init: RequestInit = {}, timeoutMs = 30_000, cancel?: AbortSignal): Promise<T> {
    const timeout = AbortSignal.timeout(timeoutMs);
    const response = await fetch(this.url(path), {
      ...init,
      headers: { Authorization: `Bearer ${this.token}`, Accept: 'application/json',
        ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...(init.headers as Record<string, string> || {}) },
      signal: cancel ? AbortSignal.any([timeout, cancel]) : timeout,
    });
    const data = await response.json().catch(() => ({})) as any;
    if (!response.ok) throw new ApiError(response.status, data.detail || data.error || `Request failed (${response.status}).`);
    return data as T;
  }

  me() {
    return this.request<{ user: { sub: string; name?: string }; projects: string[] | null }>('/me');
  }

  /** The next tasks suggested to the token's owner, in every project they can open. */
  nextTasks() {
    return this.request<{ tasks: NextTask[] }>('/next-tasks');
  }

  matchProjects(remote: string) {
    return this.request<{ repository: string | null; projects: string[] }>(`/projects/match?remote=${encodeURIComponent(withoutCredentials(remote))}`);
  }

  /**
   * Events newer than `after`. With `waitSeconds` the server holds the request until a change arrives
   * (long-polling, at most 25 s): this works through proxies and tunnels that hold back the live stream.
   * `updates=1`, here and for the stream: this client replaces an event it shows when the event arrives again.
   */
  events(projectId: string, after = 0, waitSeconds = 0, cancel?: AbortSignal) {
    return this.request<{ events: ChangeEvent[]; latest_seq: number }>(
      `/projects/${encodeURIComponent(projectId)}/events?after=${after}&updates=1${waitSeconds ? `&wait=${waitSeconds}` : ''}`,
      {}, (waitSeconds + 20) * 1000, cancel);
  }

  eventDetail(projectId: string, eventId: string) {
    return this.request<EventDetail>(`/projects/${encodeURIComponent(projectId)}/events/${eventId}`, {}, 90_000);
  }

  acknowledge(projectId: string, eventId: string) {
    return this.request<{ acknowledged: boolean }>(`/projects/${encodeURIComponent(projectId)}/events/${eventId}/ack`,
      { method: 'POST', body: '{}' });
  }

  /** The project's contract sources and attachments (repository-path sources name their file). */
  contracts(projectId: string) {
    return this.request<{ sources?: Array<{ source_id: string; kind: string; name: string; project_id: string;
      config?: { path?: string } }>;
      attachments?: Array<{ source_id: string; role: string; resolved_version?: { version_id: string } | null }> }>(
      `/projects/${encodeURIComponent(projectId)}/contracts`);
  }

  /** Judge an uncommitted contract document; the server stores nothing. */
  previewDraft(projectId: string, sourceId: string, content: string) {
    return this.request<DraftPreview>(`/projects/${encodeURIComponent(projectId)}/contracts/${sourceId}/drafts/preview`,
      { method: 'POST', body: JSON.stringify({ content }) }, 90_000);
  }

  /** Send the draft to the contract's consumers as a draft alert (replaces your previous draft). */
  shareDraft(projectId: string, sourceId: string, content: string, branch?: string, baseCommit?: string) {
    return this.request<{ event: ChangeEvent }>(`/projects/${encodeURIComponent(projectId)}/contracts/${sourceId}/drafts`,
      { method: 'POST', body: JSON.stringify({ content, branch, base_commit: baseCommit }) }, 90_000);
  }

  /** An AI-proposed OpenAPI fragment matching changed back-end code; nothing is written. */
  contractPatch(projectId: string, eventId: string) {
    return this.request<ContractPatch>(`/projects/${encodeURIComponent(projectId)}/events/${eventId}/contract-patch`,
      { method: 'POST', body: '{}' }, 190_000);
  }

  generate(sourceId: string, versionId: string, target: string) {
    return this.request<GeneratedFiles>(`/contracts/sources/${sourceId}/versions/${versionId}/generate`,
      { method: 'POST', body: JSON.stringify({ target }) }, 60_000);
  }

  /**
   * Read the live stream until it ends or `signal` aborts. Calls `onEvent` for every pushed change.
   * Resolves when the stream closes normally; rejects on connection or HTTP errors.
   */
  async stream(projectIds: string[], signal: AbortSignal, onEvent: (event: ChangeEvent) => void,
               onOpen?: () => void): Promise<void> {
    const response = await fetch(this.url(`/events/stream?projects=${encodeURIComponent(projectIds.join(','))}&updates=1`), {
      headers: { Authorization: `Bearer ${this.token}`, Accept: 'text/event-stream' }, signal,
    });
    if (!response.ok || !response.body) {
      const data = await response.json().catch(() => ({})) as any;
      throw new ApiError(response.status, data.detail || `The update stream is unavailable (${response.status}).`);
    }
    const parser = new SseParser();
    const decoder = new TextDecoder();
    const reader = response.body.getReader();
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) return;
        for (const message of parser.push(decoder.decode(value, { stream: true }))) {
          if (message.event === 'connected') onOpen?.();
          if (message.event !== 'contract.changed') continue;
          try { onEvent(JSON.parse(message.data) as ChangeEvent); } catch { /* a malformed message is skipped */ }
        }
      }
    } finally {
      await reader.cancel().catch(() => undefined);
    }
  }
}
