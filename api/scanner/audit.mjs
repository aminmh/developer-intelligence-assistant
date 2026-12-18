// Lighthouse browser audits for the live part (live-target-evidence spec clauses 31a-31k).
// Usage: node audit.mjs job.json result.json. Runs each page `runs` times in a fresh Chromium whose only exit
// is the egress proxy; aborts requests to the target whose method is not GET, HEAD or OPTIONS when
// `block_writes` is set (31f), counts requests the proxy refused per page (31g), and writes summaries only:
// metrics, category scores and failed audits, never page content.
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const root = process.env.LIGHTHOUSE_ROOT || "/usr/local/lib/node_modules/lighthouse";
const require = createRequire(`${root}/package.json`);
const lighthouse = (await import(pathToFileURL(`${root}/core/index.js`).href)).default;
const puppeteer = (await import(pathToFileURL(require.resolve("puppeteer-core")).href)).default;

const [jobPath, resultPath] = process.argv.slice(2);
const job = JSON.parse(readFileSync(jobPath, "utf8"));
const proxy = process.env.HTTPS_PROXY;
const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);
const SECURITY = new Set(["is-on-https", "csp-xss", "redirects-http"]);
const RELIABILITY = new Set(["errors-in-console", "deprecations", "inspector-issues"]);

function summary(lhr) {
  const audit = (id) => lhr.audits[id] || {};
  const metric = (id) => (typeof audit(id).numericValue === "number" ? audit(id).numericValue : null);
  const failed = [];
  for (const ref of lhr.categories.accessibility?.auditRefs || []) {
    const item = audit(ref.id);
    if (item.score !== null && item.score !== undefined && item.score < 1 && item.scoreDisplayMode !== "informative") {
      failed.push({ id: ref.id, title: item.title, group: "accessibility", count: item.details?.items?.length || 0 });
    }
  }
  for (const id of [...SECURITY, ...RELIABILITY]) {
    const item = audit(id);
    if (item.score !== null && item.score !== undefined && item.score < 1) {
      failed.push({ id, title: item.title, group: SECURITY.has(id) ? "security" : "reliability",
                    count: item.details?.items?.length || 0 });
    }
  }
  const scores = {};
  for (const [name, category] of Object.entries(lhr.categories)) scores[name] = category.score;
  return {
    metrics: { lcp_ms: metric("largest-contentful-paint"), tbt_ms: metric("total-blocking-time"),
               cls: metric("cumulative-layout-shift"), fcp_ms: metric("first-contentful-paint"), si_ms: metric("speed-index") },
    scores, audits: failed, lighthouse_version: lhr.lighthouseVersion,
    form_factor: lhr.configSettings.formFactor, throttling: lhr.configSettings.throttlingMethod,
  };
}

async function auditOnce(page) {
  const browser = await puppeteer.launch({
    executablePath: process.env.CHROME_PATH || "/usr/bin/chromium", headless: true,
    args: [`--proxy-server=${proxy}`, "--proxy-bypass-list=<-loopback>", "--no-sandbox", "--disable-dev-shm-usage",
           "--no-first-run", "--disable-background-networking", "--disable-sync"],
  });
  let blockedRequests = 0;
  const blockedHosts = new Set();
  try {
    const tab = await browser.newPage();
    if (job.cookies?.length) await tab.setCookie(...job.cookies);
    await tab.setRequestInterception(true);
    tab.on("request", (request) => {
      if (request.isInterceptResolutionHandled()) return;
      const sameOrigin = new URL(request.url()).origin === job.target_origin;
      if (job.block_writes && sameOrigin && !SAFE.has(request.method())) {
        blockedRequests += 1;
        return request.abort("blockedbyclient");
      }
      return request.continue();
    });
    tab.on("requestfailed", (request) => {
      if ((request.failure()?.errorText || "").includes("TUNNEL_CONNECTION_FAILED")) blockedHosts.add(new URL(request.url()).host);
    });
    tab.on("response", (response) => {
      if (response.headers()["x-devassistant-egress"] === "blocked") blockedHosts.add(new URL(response.url()).host);
    });
    const desktop = job.form_factor === "desktop";
    const result = await lighthouse(page.url, {
      output: "json", logLevel: "error", onlyCategories: ["performance", "accessibility", "best-practices"],
      formFactor: desktop ? "desktop" : "mobile", throttlingMethod: job.throttling || "simulate",
      screenEmulation: desktop ? { mobile: false, width: 1350, height: 940, deviceScaleFactor: 1, disabled: false } : undefined,
      extraHeaders: { "X-DevAssistant-Benchmark": job.run_id },
    }, undefined, tab);
    return { ...summary(result.lhr), blocked_requests: blockedRequests, blocked_hosts: [...blockedHosts] };
  } finally {
    await browser.close();
  }
}

const pages = [];
for (const page of job.pages) {
  const runs = [];
  const hosts = new Set();
  let blocked = 0;
  for (let index = 0; index < (job.runs || 3); index += 1) {
    try {
      const run = await auditOnce(page);
      runs.push(run);
      blocked += run.blocked_requests;
      run.blocked_hosts.forEach((host) => hosts.add(host));
    } catch (error) {
      runs.push({ error: String(error?.message || error).slice(0, 200) });
    }
  }
  pages.push({ route: page.route, runs: runs.filter((run) => !run.error), errors: runs.filter((run) => run.error).length,
               blocked_requests: blocked, blocked_hosts: hosts.size });
}
writeFileSync(resultPath, JSON.stringify({ pages }));
