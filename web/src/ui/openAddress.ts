/** Open a page of this app by its address parameters, as the browser's back button does: every view reads them again. */
export function openAddress(parameters: Record<string, string>): void {
  const url = new URL(window.location.href);
  url.search = new URLSearchParams(parameters).toString();
  window.history.pushState(window.history.state, '', url);
  window.dispatchEvent(new PopStateEvent('popstate', { state: window.history.state }));
}
