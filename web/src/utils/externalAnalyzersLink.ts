/**
 * External analyzers (the SonarQube setup) moved from Code quality to Check-ins, next to the Sentry issues.
 * Links to the old tab (`?tab=code-quality&panel=external`) open the new place: `?tab=check-ins&panel=sonarqube`.
 */
export const SONARQUBE_PANEL = 'sonarqube';

export function legacyExternalAnalyzersSearch(search: string): string | null {
  const params = new URLSearchParams(search);
  if (params.get('tab') !== 'code-quality' || params.get('panel') !== 'external') return null;
  params.set('tab', 'check-ins');
  params.set('panel', SONARQUBE_PANEL);
  return `?${params}`;
}

/** Rewrites the address bar before the app reads its tab; true when it was an old link. */
export function openLegacyExternalAnalyzersLink(): boolean {
  const search = legacyExternalAnalyzersSearch(window.location.search);
  if (search === null) return false;
  window.history.replaceState(window.history.state, '', `${window.location.pathname}${search}${window.location.hash}`);
  return true;
}

export const sonarqubePanelRequested = (search: string): boolean => new URLSearchParams(search).get('panel') === SONARQUBE_PANEL;
