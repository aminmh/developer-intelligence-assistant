/** The browser extension's setup page (Settings > Browser extension): its address, and what differs per browser. */
export const EXTENSION_PANEL = 'browser-extension';

export function extensionPageLink(projectId = ''): string {
  const params = new URLSearchParams({ tab: 'config', panel: EXTENSION_PANEL, ...(projectId ? { project: projectId } : {}) });
  return `/?${params}`;
}

export type Browser = 'chromium' | 'firefox';

/** A page cannot link to these addresses, so the user copies them. */
export const BROWSER_PAGES: Record<Browser, string> = { chromium: 'chrome://extensions', firefox: 'about:debugging#/runtime/this-firefox' };

export const browserOf = (userAgent: string): Browser => (/\bFirefox\//.test(userAgent) ? 'firefox' : 'chromium');
