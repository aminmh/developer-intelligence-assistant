"""Probe a back end's browser relay from the developer's computer (spec live-screens-setup-adapts, clauses 11-15).

The Developer Assistant containers cannot reach a back end that lives at a local address such as
``shop.example.localhost``, so the first two checks run here: is the snippet served, and does the relay accept a test
view. The page then reads the stored result from the API for the remaining checks. Nothing is written to any file.
"""

from __future__ import annotations

import json
import re
import secrets
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

TEST_ROUTE = "/__live_verify__"          # the API keeps views on this route out of Live
RELAY_PATH = "/_indexer/browser"
COOKIE_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,100}$")
MAX_BODY = 262144
_LOCAL_SUFFIXES = (".localhost", ".test", ".local")

Http = Callable[..., "tuple[int, dict[str, str], bytes]"]   # (method, url, headers, body) -> (status, headers, body)


class ProbeError(ValueError):
    """The request names an address or value the probe will not use."""


def _is_local(host: str) -> bool:
    return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(_LOCAL_SUFFIXES)


def base_url(value: Any) -> str:
    """``scheme://host[:port]`` of the back end as the developer's browser reaches it; anything else is refused."""
    if not isinstance(value, str) or len(value) > 300:
        raise ProbeError("Enter the back end's address, for example https://shop.example.localhost.")
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ProbeError("Enter the back end's address, for example https://shop.example.localhost.")
    port = f":{parts.port}" if parts.port else ""
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}{port}"


def _request(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, dict[str, str], bytes]:
    host = urlsplit(url).hostname or ""
    context = ssl.create_default_context()
    if _is_local(host):                                     # a local gateway's certificate is not trusted
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=8, context=context) as response:   # noqa: S310 — http(s) only, checked
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read(MAX_BODY)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read(MAX_BODY)


def _script_frontend(script: str) -> dict[str, str] | None:
    match = re.search(r'"frontend"\s*:\s*\{\s*"projectId"\s*:\s*"([^"]{1,128})"\s*,\s*"revisionId"\s*:\s*"([^"]{1,128})"', script)
    return {"project_id": match.group(1), "revision_id": match.group(2)} if match else None


def probe(backend: Any, session_cookie: Any = "jwt", *, http: Http | None = None,
          now_ms: int | None = None) -> dict[str, Any]:
    """Steps one and two: the snippet is served, and the relay answers a test view. Returns the two step results, the
    front-end tag the snippet carries, and the trace IDs of the test view and of the control sent without the cookie."""
    http = http or _request
    base = base_url(backend)
    cookie = session_cookie if isinstance(session_cookie, str) and COOKIE_NAME.match(session_cookie) else "jwt"
    result: dict[str, Any] = {"script": {"state": "fail", "reason": ""}, "relay": {"state": "skipped", "reason": ""},
                              "frontend": None, "trace_id": None, "control_trace_id": None, "session_cookie": cookie}
    try:
        status, headers, body = http("GET", f"{base}{RELAY_PATH}/script", {"Accept": "application/javascript"}, None)
    except (OSError, urllib.error.URLError) as exc:
        result["script"]["reason"] = f"{base} could not be reached ({type(exc).__name__})."
        return result
    text = body.decode("utf-8", errors="replace")
    script = result["script"]
    if status == 404:
        script["reason"] = ("The address answered 404 for /_indexer/browser/script. "
                            + ("A plain \"404 page not found\" comes from a gateway such as Traefik: no route sends /_indexer to the back end."
                               if text.strip().lower().startswith("404 page not found")
                               else "The back end does not serve the relay: check INDEXER_OTEL_BROWSER=true and the front controller hook."))
        script["kind"] = "gateway" if text.strip().lower().startswith("404 page not found") else "backend"
        return result
    if status != 200 or "__INDEXR_BROWSER__" not in text:
        script["reason"] = f"/_indexer/browser/script answered {status} without the browser snippet."
        script["kind"] = "other"
        return result
    script.update(state="ok", reason="The snippet is served.")
    result["frontend"] = _script_frontend(text)

    now = now_ms if now_ms is not None else int(time.time() * 1000)

    def view(trace_id: str) -> bytes:
        span = {"type": "page", "trace_id": trace_id, "span_id": secrets.token_hex(8), "route": TEST_ROUTE,
                "start_ms": now, "duration_ms": 1, "cls": 0}
        payload: dict[str, Any] = {"v": 1, "spans": [span]}
        if result["frontend"]:
            payload["frontend"] = result["frontend"]
        return json.dumps(payload).encode()

    def send(trace_id: str, with_cookie: bool) -> int:
        headers = {"Content-Type": "text/plain", "Sec-Fetch-Site": "same-origin"}
        if with_cookie:
            headers["Cookie"] = f"{cookie}=live-verify"
        return http("POST", f"{base}{RELAY_PATH}", headers, view(trace_id))[0]

    trace_id, control = secrets.token_hex(16), secrets.token_hex(16)
    try:
        accepted = send(trace_id, True)
        send(control, False)
    except (OSError, urllib.error.URLError) as exc:
        result["relay"] = {"state": "fail", "reason": f"The relay could not be reached ({type(exc).__name__})."}
        return result
    if accepted != 204:
        result["relay"] = {"state": "fail", "reason": f"The relay answered {accepted} instead of 204 to the test view."}
        return result
    result["relay"] = {"state": "ok", "reason": "The relay accepted the test view."}
    result["trace_id"], result["control_trace_id"] = trace_id, control
    return result
