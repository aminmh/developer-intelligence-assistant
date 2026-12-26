import { makeRequest } from '../../ui/makeRequest';
import type { Call } from './planningView';

/** Requests of one project. A refusal is thrown with the reason the server gave. */
export function planningCall(projectId: string, area = 'planning'): Call {
  return async (path, method = 'GET', body, headers) => {
    const response = await makeRequest(`/api/${area}/projects/${encodeURIComponent(projectId)}${path}`, {
      method, ...(body === undefined ? {} : headers ? { headers, body: body as BodyInit } : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }) });
    if (response.status === 204) return undefined as any;
    const found = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof found.detail === 'string' ? found.detail : typeof found.error === 'string' ? found.error : 'Planning did not answer. Try again.');
    return found;
  };
}
