/* Runs in the extension's isolated world (document_start) on the chosen sites: passes the collector's batches to the
 * background worker. The page cannot reach the helper itself (mixed content in Safari, local-network prompts in Chrome),
 * and the background worker is not bound by the page's rules. */
(function () {
  'use strict';
  window.addEventListener('message', function (event) {
    var data = event.data;
    if (event.source !== window || !data || data.source !== 'indexr-live' || data.type !== 'batch') return;
    var batch = data.payload;
    if (!batch || batch.v !== 1 || !Array.isArray(batch.spans) || batch.spans.length > 20) return;
    try { chrome.runtime.sendMessage({ type: 'batch', spans: batch.spans }); } catch (error) { /* the extension was reloaded */ }
  });
})();
