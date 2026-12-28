/**
 * What the web app shows of each module (.archcore/modules/optional-modules.spec.md clauses 7, 8, 29, F5 and F7).
 *
 * The API's list decides which views show; the names here only give their order. A view is `tab` or `tab/panel`, as in
 * the address. Without a list, every view shows.
 */
import type { Ref } from 'vue';

export type ModuleInfo = {
  name: string; title: string; purpose: string; audience: 'developer' | 'team' | 'both'; requires: string[]; views: string[];
  status: 'enabled' | 'disabled' | 'degraded'; reason: string | null; detail: string | null;
  /** `configured` is null when only a project or the web app holds the setting, or the module does not run. */
  settings: { name: string; title: string; required: boolean; features: string[]; configured: boolean | null; reason: string | null }[];
  /** On the core only: what this install leaves out, whichever modules run. */
  hidden_views?: string[];
};

/** Every tab, in the order of the sidebar. */
export const APP_TABS = ['chat', 'files', 'code-quality', 'runtime', 'check-ins', 'planning', 'handoff', 'schema', 'ui-map', 'data', 'logs', 'config'] as const;
export type AppTab = typeof APP_TABS[number];
export const QUALITY_PANELS = ['assessment', 'compare', 'regression', 'tests', 'performance', 'rules'] as const;
export const KNOWLEDGE_PANELS = ['files', 'git-source', 'business-rules', 'api-contracts'] as const;
/** A part of Planning that belongs to another module. */
export const PLANNING_PANELS = ['measures'] as const;
export const CONFIG_PANELS = ['appearance', 'models', 'prompt', 'retrieval', 'tools', 'runtime', 'ide', 'browser-extension', 'reporting', 'frameworks', 'modules'] as const;

const AUDIENCE = { developer: 'Developers', team: 'Teams', both: 'Developers and teams' } as const;
const STATUS = { enabled: 'On', disabled: 'Off', degraded: 'Needs attention' } as const;
/** The rows of Settings > Modules (clause 9). `missing` holds only what the API checked and found absent. */
export const moduleRows = (modules: ModuleInfo[]) => modules.map((module) => ({
  name: module.name, title: module.title, purpose: module.purpose, audience: AUDIENCE[module.audience], state: module.status,
  status: STATUS[module.status], reason: module.detail,
  requires: module.requires.map((name) => modules.find((other) => other.name === name)?.title ?? name),
  missing: module.settings.filter((setting) => setting.configured === false)
    .map((setting) => ({ title: setting.title, reason: setting.reason, features: setting.features })),
}));

/** A module whose routes answer: neither switched off nor failed to load. */
export const runs = (module: ModuleInfo) => module.status !== 'disabled' && module.reason !== 'failed_to_load';

export function moduleViews(modules: Ref<ModuleInfo[] | null>) {
  const owners = (view: string) => (modules.value ?? []).filter((module) => module.views.some((own) => own === view || own.startsWith(`${view}/`)));
  /** Whether navigation offers the view: while a module of it is on, or when it belongs to no module. */
  const shown = (view: string) => {
    if ((modules.value ?? []).some((module) => module.hidden_views?.includes(view))) return false;
    const all = owners(view);
    return !all.length || all.some((module) => module.status !== 'disabled');
  };
  /** The modules of a view that shows nothing, because none of them runs; empty for a view that works. */
  const stopped = (view: string) => { const all = owners(view); return all.some(runs) ? [] : all; };
  return {
    shown, stopped,
    /** Whether a module runs; a page asks before it calls or offers something of another module. */
    on: (name: string) => (modules.value ?? []).every((module) => module.name !== name || runs(module)),
    /** Selected, but its files could not be loaded. */
    failed: (name: string) => (modules.value ?? []).some((module) => module.name === name && module.reason === 'failed_to_load'),
    title: (name: string) => modules.value?.find((module) => module.name === name)?.title ?? name,
    /** The modules of exactly this view that run with something missing. */
    limited: (view: string) => (modules.value ?? []).filter((module) => runs(module) && module.status === 'degraded' && module.detail && module.views.includes(view)),
    /** The view to open when the address names none. */
    first: <T extends string>(names: readonly T[], tab = ''): T => names.find((name) => shown(tab ? `${tab}/${name}` : name)) ?? names[0],
  };
}
