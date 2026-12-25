"""Receive screen views from the Live screens browser extension and forward them to the local collector.

The extension sends page paths; the helper names each screen by the front end's route templates (RFC
live-screens-without-project-setup), stamps the Developer Assistant project and revision, and posts OTLP/JSON to the
collector on this machine. It applies the relay's rules (``BrowserTelemetry`` in the otel-core package): bounded body
and span count, hex IDs, bounded times and durations, and a route name made of safe characters.

Who may post: a web page can send a JSON POST only after a preflight this helper does not grant, and a ``text/plain``
POST is refused, so only an extension's background worker (Origin ``chrome-extension://...`` or ``moz-extension://...``) gets through. Hosts the
developer did not register are ignored.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

MAX_BODY_BYTES = 65536
MAX_SPANS = 30
MAX_DURATION_MS = 1_800_000
MAX_PAST_MS = 3_600_000
MAX_FUTURE_MS = 300_000
SCHEMA_VERSION = "indexer-telemetry-v2"
SCOPE_NAME = "indexr.browser"
COLLECTOR = "http://127.0.0.1:24318/v1/traces"
_HEX32, _HEX16 = re.compile(r"^[0-9a-f]{32}$"), re.compile(r"^[0-9a-f]{16}$")
_ROUTE = re.compile(r"^[A-Za-z0-9_\-./:{}*\[\]@ ()]{1,200}$")
_HOST = re.compile(r"^[a-z0-9][a-z0-9.-]{0,252}(:[0-9]{1,5})?$")
_PROJECT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_REVISION = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_ROUTE_MODULE = Path(__file__).resolve().parent.parent / "Python-Service" / "app" / "projects" / "frontend" / "route_match.py"


def site_key(origin: Any) -> str:
    """The site a page origin belongs to: its host, with the port when the origin names one. Two apps on one machine
    (``localhost:3000`` and ``localhost:5173``) are two sites."""
    return re.sub(r"^[a-z][a-z0-9+.-]*://", "", str(origin or ""), flags=re.I).split("/")[0].lower()


def _route_matcher_class():
    spec = importlib.util.spec_from_file_location("indexr_route_match", _ROUTE_MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)          # type: ignore[union-attr]
    return module.RouteMatcher


class LiveSites:
    """The sites the developer registered: host, or host:port -> front-end project, revision and route templates. Kept in
    one JSON file. A page is looked up by host:port first; a site registered without a port covers its other ports."""

    def __init__(self, path: Path):
        self.path = path
        self._matchers: dict[str, Any] = {}

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and isinstance(data.get("sites"), dict) else {"sites": {}}
        except (OSError, ValueError):
            return {"sites": {}}

    def register(self, host: Any, project_id: Any, revision_id: Any, templates: Any) -> dict[str, Any]:
        if not (isinstance(host, str) and _HOST.match(host) and isinstance(project_id, str) and _PROJECT.match(project_id)
                and isinstance(revision_id, str) and _REVISION.match(revision_id) and isinstance(templates, list)):
            raise ValueError("Invalid site.")
        clean = [t for t in templates if isinstance(t, str) and t.startswith("/") and len(t) <= 200 and _ROUTE.match(t)][:2000]
        data = self._read()
        bare = host.split(":")[0]
        if bare != host and (data["sites"].get(bare) or {}).get("project_id") == project_id:
            del data["sites"][bare]                                    # registered before sites had ports: replaced by this one
            self._matchers.pop(bare, None)
        data["sites"][host] = {"project_id": project_id, "revision_id": revision_id, "templates": clean}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.path)
        self._matchers.pop(host, None)
        return {"host": host, "project_id": project_id, "routes": len(clean)}

    def listing(self) -> list[dict[str, Any]]:
        """The registered sites without their templates."""
        return [{"host": host, "project_id": site.get("project_id"), "revision_id": site.get("revision_id"), "routes": len(site.get("templates") or [])}
                for host, site in sorted(self._read()["sites"].items())]

    def remove(self, host: Any) -> bool:
        data = self._read()
        if not isinstance(host, str) or host not in data["sites"]:
            return False
        del data["sites"][host]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.path)
        self._matchers.pop(host, None)
        return True

    def lookup(self, host: str) -> tuple[dict[str, Any], Any] | None:
        sites = self._read()["sites"]
        if host not in sites:
            host = host.split(":")[0]
        site = sites.get(host)
        if not site:
            return None
        if host not in self._matchers:
            self._matchers[host] = _route_matcher_class()(site.get("templates") or [])
        return site, self._matchers[host]


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def clean_span(raw: Any, matcher: Any, now_ms: int) -> dict[str, Any] | None:
    """One page span with a route template, or None when anything in it is out of bounds."""
    if not isinstance(raw, dict) or raw.get("type") != "page":
        return None
    trace_id, span_id, start, duration = raw.get("trace_id"), raw.get("span_id"), _int(raw.get("start_ms")), _int(raw.get("duration_ms"))
    if not (isinstance(trace_id, str) and _HEX32.match(trace_id) and trace_id.strip("0")
            and isinstance(span_id, str) and _HEX16.match(span_id) and span_id.strip("0")):
        return None
    if start is None or not now_ms - MAX_PAST_MS <= start <= now_ms + MAX_FUTURE_MS or duration is None or not 0 <= duration <= MAX_DURATION_MS:
        return None
    route = raw.get("route")
    if route is None:
        path = raw.get("path")
        if not isinstance(path, str) or len(path) > 500:
            return None
        route = matcher.match(path)                       # the path itself is never stored
    if not isinstance(route, str) or not _ROUTE.match(route):
        return None
    span: dict[str, Any] = {"trace_id": trace_id, "span_id": span_id, "route": route, "start_ms": start, "duration_ms": duration}
    for key in ("lcp_ms", "inp_ms", "fcp_ms", "ttfb_ms"):
        value = _int(raw.get(key))
        if value is not None and 0 <= value <= 600_000:
            span[key] = value
    cls = raw.get("cls")
    if isinstance(cls, (int, float)) and not isinstance(cls, bool) and 0 <= cls <= 100:
        span["cls"] = round(float(cls), 3)
    return span


def _attribute(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        typed = {"boolValue": value}
    elif isinstance(value, int):
        typed = {"intValue": str(value)}
    elif isinstance(value, float):
        typed = {"doubleValue": value}
    else:
        typed = {"stringValue": str(value)}
    return {"key": key, "value": typed}


def otlp_payload(spans: list[dict[str, Any]], project_id: str, revision_id: str) -> dict[str, Any]:
    """OTLP/JSON for the collector. The front end is both the resource's project and the views' named front end, so
    Live reads them as that front end's views with no back end involved."""
    entries = []
    for span in spans:
        attributes = [_attribute("browser.route", span["route"])]
        for key, name in (("lcp_ms", "browser.vital.lcp_ms"), ("inp_ms", "browser.vital.inp_ms"), ("cls", "browser.vital.cls"),
                          ("fcp_ms", "browser.vital.fcp_ms"), ("ttfb_ms", "browser.vital.ttfb_ms")):
            if key in span:
                attributes.append(_attribute(name, span[key]))
        attributes += [_attribute("browser.frontend.project_id", project_id), _attribute("browser.frontend.revision_id", revision_id)]
        entries.append({"traceId": span["trace_id"], "spanId": span["span_id"], "name": "browser.page", "kind": 3,
                        "startTimeUnixNano": f"{span['start_ms']}000000",
                        "endTimeUnixNano": f"{span['start_ms'] + span['duration_ms']}000000", "attributes": attributes})
    resource = [_attribute("indexer.schema.version", SCHEMA_VERSION), _attribute("indexer.project_id", project_id),
                _attribute("indexer.revision_id", revision_id), _attribute("indexer.code_dirty", False),
                _attribute("service.name", f"{project_id}-browser"),
                _attribute("indexer.sampling.ratio", "1")]
    return {"resourceSpans": [{"resource": {"attributes": resource}, "scopeSpans": [{"scope": {"name": SCOPE_NAME}, "spans": entries}]}]}


STATS: dict[str, Any] = {"received": 0, "forwarded": 0, "failed": 0, "last_error": None, "via": None}
_CONTAINER: dict[str, Any] = {"id": None, "at": 0.0}


def _post_http(body: bytes) -> bool:
    request = urllib.request.Request(COLLECTOR, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=1.5) as response:      # noqa: S310 — a fixed loopback address
            return 200 <= response.status < 300
    except OSError:
        return False


def _collector_container() -> str | None:
    """The collector's container, for stacks whose collector sits on an internal Docker network (the runtime profile):
    its published port never reaches the host, so the helper hands the batch to a process inside the container."""
    if _CONTAINER["id"] and time.time() - _CONTAINER["at"] < 60:
        return _CONTAINER["id"]
    try:
        found = subprocess.run(["docker", "ps", "-q", "--filter", "label=com.docker.compose.service=telemetry-collector-runtime"],
                               capture_output=True, text=True, timeout=5, check=False).stdout.split()
    except (OSError, subprocess.SubprocessError):
        found = []
    _CONTAINER.update(id=found[0] if found else None, at=time.time())
    return _CONTAINER["id"]


def _post_docker(body: bytes) -> bool:
    container = _collector_container()
    if not container:
        return False
    try:
        run = subprocess.run(["docker", "exec", "-i", container, "wget", "-q", "-O", "/dev/null", "--header=Content-Type: application/json",
                              "--post-file=/dev/stdin", "http://127.0.0.1:4318/v1/traces"],
                             input=body, capture_output=True, timeout=8, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return run.returncode == 0


def _post(payload: dict[str, Any]) -> bool:
    """Forward to the collector: its published port when the host can reach it, else through its container."""
    body = json.dumps(payload).encode()
    if _post_http(body):
        STATS["via"] = "port"
        return True
    if _post_docker(body):
        STATS["via"] = "docker"
        return True
    STATS["last_error"] = "The collector is not reachable: port 24318 is closed and no collector container is running."
    return False


def handle_views(body: bytes, origin: str, sites: LiveSites, *, send: Callable[[dict[str, Any]], bool] = _post,
                 now_ms: int | None = None) -> int:
    """Validate and forward one batch; returns how many spans were forwarded. Never raises: the caller answers 204."""
    try:
        if not body or len(body) > MAX_BODY_BYTES:
            return 0
        data = json.loads(body)
        if not isinstance(data, dict) or data.get("v") != 1 or not isinstance(data.get("spans"), list):
            return 0
        host = site_key(data.get("origin"))
        found = sites.lookup(host) if _HOST.match(host) else None
        if found is None:
            return 0
        site, matcher = found
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        spans = [span for span in (clean_span(raw, matcher, now) for raw in data["spans"][:MAX_SPANS]) if span]
        if not spans:
            return 0
        STATS["received"] += len(spans)
        if send(otlp_payload(spans, site["project_id"], site["revision_id"])):
            STATS["forwarded"] += len(spans)
            return len(spans)
        STATS["failed"] += len(spans)
        return 0
    except Exception:  # noqa: BLE001 — telemetry must never fail the helper
        return 0


def extension_origin(origin: str) -> bool:
    """Chrome gives an extension a 32-letter ID; Firefox a random UUID per install."""
    return re.fullmatch(r"chrome-extension://[a-p]{32}|moz-extension://[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", origin or "") is not None


def _main(argv: list[str]) -> int:
    """``python3 live_views_local.py register --host H --project P --revision R --routes routes.json``: register a site
    by hand until the Live tab does it."""
    import argparse
    import os
    parser = argparse.ArgumentParser(description=_main.__doc__)
    parser.add_argument("command", choices=["register"])
    parser.add_argument("--host", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--routes", required=True, help="JSON list of route templates (the UI map's routes[].path)")
    args = parser.parse_args(argv)
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    try:
        result = LiveSites(base / "devassistant" / "runtime" / "live-sites.json").register(
            args.host, args.project, args.revision, json.loads(Path(args.routes).read_text()))
    except (ValueError, OSError) as exc:
        print(f"Not registered: {exc}")
        return 1
    print(f"Registered {result['host']} for {result['project_id']} with {result['routes']} routes.")
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
