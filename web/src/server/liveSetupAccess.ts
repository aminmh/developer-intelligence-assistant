/**
 * Who may see which part of the Live setup: the back end that relays a front end's screen views can be a project the
 * user cannot open, so its changes, its candidates and its untagged views are shown only to people who can open it.
 * Used by the browser routes and the IDE routes alike. Spec: .archcore/frontend-assist/live-screens-setup-patch.spec.md
 */

type CanOpen = (projectId: string) => boolean;

/** Setup changes with the back end's part removed when the user cannot open the back-end project. */
export function visibleChanges(body: any, projectId: string, canOpen: CanOpen): any {
  const backend = body?.backend?.project_id;
  if (typeof backend !== 'string' || backend === projectId || canOpen(backend)) return body;
  return { ...body, projects: (body.projects || []).filter((project: any) => project.role !== 'backend'),
    commands: [], env: null, notes: [], backend: { project_id: backend, how_found: body.backend.how_found }, backend_hidden: true };
}

/** A 409's candidate back ends, limited to the ones the user can open; the message is rebuilt from them, since the
 * service's message names every candidate. */
export function visibleCandidates(body: any, canOpen: CanOpen): any {
  if (!Array.isArray(body?.candidates)) return body;
  const candidates = body.candidates.filter((id: unknown): id is string => typeof id === 'string' && canOpen(id));
  return { ...body, candidates,
    detail: `Name the back end that serves this front end${candidates.length ? `: one of ${candidates.join(', ')}` : ''}.` };
}

/** A setup status listing only the untagged back ends the user can open. */
export function visibleStatus(body: any, canOpen: CanOpen): any {
  if (!Array.isArray(body?.untagged)) return body;
  return { ...body, untagged: body.untagged.filter((row: any) => typeof row?.backend_project_id === 'string' && canOpen(row.backend_project_id)) };
}
