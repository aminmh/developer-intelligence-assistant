"""Read-only Sentry API client (.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 3–6, F1).

Endpoints, checked against docs.sentry.io on 2026-11-28:
- ``GET /api/0/organizations/{org}/issues/?project=…`` (the per-project issues endpoint is deprecated);
- ``GET /api/0/organizations/{org}/issues/{id}/events/latest/``;
- ``GET /api/0/organizations/{org}/releases/{version}/``;
- ``GET /api/0/organizations/{org}/events/?dataset=spans`` (the ``transactions`` and ``discover`` datasets
  are absent from its dataset list) and ``GET /api/0/organizations/{org}/trace/{trace_id}/``.
Paging follows the ``Link`` header until ``rel="next"`` carries ``results="false"``.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from telemetry.sentry.connection import SentryError, check_host

TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 10_000_000
MAX_ISSUE_PAGES = 10  # 1 000 issues per sync at 100 per page
FIRST_SYNC_PERIOD = "90d"  # the issues list's time window; later syncs narrow it with lastSeen
MAX_TRACES = 200  # traces read per sync (spec clause 21)
TRACE_PERIOD = "14d"
TRANSACTION_FIELDS = ("trace", "transaction", "timestamp", "release", "span.duration")
# Attributes the span mapping uses; the trace endpoint returns only the ones it is asked for.
TRACE_ATTRIBUTES = ("code.function", "code.filepath", "code.lineno", "code.namespace", "http.route",
                    "http.request.method", "http.response.status_code", "db.system", "db.operation",
                    "db.collection.name", "release")

# (url, headers) -> (status, response headers, body)
Transport = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]

_LINK = re.compile(r'<([^>]+)>;\s*rel="(next|previous)";\s*results="(true|false)"')


class SentryRateLimited(SentryError):
    def __init__(self) -> None:
        super().__init__("sentry_rate_limited", "Sentry's rate limit is used up; the next sync continues from here.")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _error_body(exc: HTTPError) -> bytes:
    """The start of an error response (Sentry explains refusals there); empty when it cannot be read."""
    try:
        return exc.read(4096)
    except OSError:
        return b""


def _urllib_transport(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    parsed = urlsplit(url)
    check_host(parsed.hostname or "", parsed.port)  # every call, not only when the connection was saved
    try:
        with build_opener(_NoRedirect).open(Request(url, headers=headers), timeout=TIMEOUT_SECONDS) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            return response.status, {k.lower(): v for k, v in response.headers.items()}, body
    except HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, _error_body(exc)
    except (URLError, TimeoutError, OSError) as exc:
        raise SentryError("sentry_unreachable", "Sentry could not be reached. Check its URL and retry.") from exc


def _reason(body: bytes) -> str:
    """Sentry's own explanation of a refusal (its ``detail`` text), short and single-line; never the token."""
    try:
        data = json.loads(body or b"null")
    except (UnicodeError, ValueError):
        return ""
    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, dict):
        detail = detail.get("message")
    return " ".join(detail.split())[:200] if isinstance(detail, str) else ""


class SentryClient:
    def __init__(self, base_url: str, token: str, *, transport: Transport | None = None):
        if not isinstance(token, str) or not token.strip() or len(token) > 8192:
            raise SentryError("sentry_credentials", "Save a Sentry auth token in the OS credential store and retry.")
        self.base_url = base_url.rstrip("/")
        self._token = token.strip()
        self._transport = transport or _urllib_transport
        self.listing_complete = False

    # --- transport ------------------------------------------------------------------------------------

    def _get(self, url: str) -> tuple[Any, dict[str, str]]:
        status, headers, body = self._transport(url, {"Authorization": f"Bearer {self._token}",
                                                      "Accept": "application/json"})
        if status in (401, 403):
            raise SentryError("sentry_credentials", "Sentry rejected the token. Check its scopes "
                              "(event:read, project:read, org:read) and its organization.")
        if status == 429:
            raise SentryRateLimited()
        if status in (301, 302, 303, 307, 308):
            raise SentryError("sentry_redirect", "Sentry redirected the request; check the configured URL.")
        if status == 404:
            raise SentryError("sentry_not_found", "Sentry has no such organization, project, issue or release.")
        if status != 200:
            reason = _reason(body)
            raise SentryError("sentry_failed", f"Sentry answered HTTP {status}" + (f": {reason}" if reason else "."))
        if len(body) > MAX_RESPONSE_BYTES:
            raise SentryError("sentry_too_large", "Sentry returned more data than the size limit.")
        try:
            data = json.loads(body or b"null")
        except (UnicodeError, ValueError) as exc:
            raise SentryError("sentry_invalid", "Sentry returned an invalid response.") from exc
        return data, headers

    @staticmethod
    def rate_limit_exhausted(headers: dict[str, str]) -> bool:
        return headers.get("x-sentry-rate-limit-remaining", "").strip() == "0"

    def _url(self, path: str, params: dict[str, Any] | list[tuple[str, Any]] | None = None) -> str:
        return f"{self.base_url}/api/0/{path}" + (f"?{urlencode(params, doseq=True)}" if params else "")

    # --- endpoints ------------------------------------------------------------------------------------

    def project_id(self, organization: str, project: str) -> str:
        """The numeric id of a Sentry project: the issues list accepts only ids, not slugs."""
        if project.isdigit():
            return project
        data, _ = self._get(self._url(f"projects/{quote(organization)}/{quote(project)}/"))
        found = data.get("id") if isinstance(data, dict) else None
        if not isinstance(found, (str, int)) or not str(found).isdigit():
            raise SentryError("sentry_invalid", "Sentry returned an invalid project.")
        return str(found)

    def issues(self, organization: str, project: str, *, since: str | None = None,
               max_pages: int = MAX_ISSUE_PAGES) -> Iterator[dict[str, Any]]:
        """Unresolved issues of one Sentry project, newest activity first, seen after ``since`` (clause 5).

        Raises ``SentryRateLimited`` when Sentry says no requests remain (clause 4); issues already
        yielded stay valid. ``listing_complete`` reads True only once every page was read.
        """
        self.listing_complete = False
        project = self.project_id(organization, project)
        query = "is:unresolved" + (f" lastSeen:>{since}" if since else "")
        url: str | None = self._url(f"organizations/{quote(organization)}/issues/",
                                    [("project", project), ("query", query), ("sort", "date"),
                                     ("limit", 100), ("statsPeriod", FIRST_SYNC_PERIOD)])
        for _ in range(max_pages):
            data, headers = self._get(url)
            if not isinstance(data, list):
                raise SentryError("sentry_invalid", "Sentry returned an invalid issue list.")
            yield from (item for item in data if isinstance(item, dict))
            url = next((link for link, rel, more in _LINK.findall(headers.get("link", ""))
                        if rel == "next" and more == "true"), None)
            if url is not None and not url.startswith(self.base_url + "/api/0/"):
                raise SentryError("sentry_invalid", "Sentry pointed the next page at another host.")
            if url is None:
                self.listing_complete = True
                return
            if self.rate_limit_exhausted(headers):
                raise SentryRateLimited()

    def transactions(self, organization: str, project: str, *, since: str | None = None,
                     limit: int = MAX_TRACES) -> Iterator[dict[str, Any]]:
        """Server transactions of one Sentry project, oldest first, after ``since`` (clause 20).

        Oldest first, so a sync cut short still moves forward. ``listing_complete`` reads True
        only when Sentry had no more rows.
        """
        self.listing_complete = False
        query = f"is_transaction:true span.op:http.server project:{project}" + (f" timestamp:>{since}" if since else "")
        params: list[tuple[str, Any]] = [("dataset", "spans"), ("query", query), ("sort", "timestamp"),
                                         ("per_page", 100), ("statsPeriod", TRACE_PERIOD)]
        params += [("field", field) for field in TRANSACTION_FIELDS]
        url: str | None = self._url(f"organizations/{quote(organization)}/events/", params)
        yielded = 0
        while url is not None and yielded < limit:
            data, headers = self._get(url)
            rows = data.get("data") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise SentryError("sentry_invalid", "Sentry returned an invalid transaction list.")
            for row in rows:
                if isinstance(row, dict) and yielded < limit:
                    yielded += 1
                    yield row
            url = next((link for link, rel, more in _LINK.findall(headers.get("link", ""))
                        if rel == "next" and more == "true"), None)
            if url is not None and not url.startswith(self.base_url + "/api/0/"):
                raise SentryError("sentry_invalid", "Sentry pointed the next page at another host.")
            if url is None:
                self.listing_complete = True
            elif self.rate_limit_exhausted(headers):
                raise SentryRateLimited()

    def trace(self, organization: str, trace_id: str) -> list[dict[str, Any]]:
        """Every span of one trace as Sentry's nested tree (clause 21)."""
        if not re.fullmatch(r"[0-9a-f]{32}", str(trace_id)):
            raise SentryError("sentry_invalid", "Sentry returned an invalid trace id.")
        params = [("statsPeriod", TRACE_PERIOD)] + [("additional_attributes", a) for a in TRACE_ATTRIBUTES]
        data, _ = self._get(self._url(f"organizations/{quote(organization)}/trace/{trace_id}/", params))
        if not isinstance(data, list):
            raise SentryError("sentry_invalid", "Sentry returned an invalid trace.")
        return [item for item in data if isinstance(item, dict)]

    def latest_event(self, organization: str, issue_id: str) -> dict[str, Any]:
        data, _ = self._get(self._url(f"organizations/{quote(organization)}/issues/{quote(str(issue_id))}/events/latest/"))
        if not isinstance(data, dict):
            raise SentryError("sentry_invalid", "Sentry returned an invalid event.")
        return data

    def release(self, organization: str, version: str) -> dict[str, Any]:
        data, _ = self._get(self._url(f"organizations/{quote(organization)}/releases/{quote(version, safe='')}/"))
        if not isinstance(data, dict):
            raise SentryError("sentry_invalid", "Sentry returned an invalid release.")
        return data
