"""Authenticated, bounded transport to the isolated analyzer worker."""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import re
import socket
import ssl
import zipfile
from typing import Any
from urllib.parse import urlsplit

from analyzer_worker.settings import effective_worker_target

MAX_WORKER_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_WORKER_RESPONSE_BYTES = 5 * 1024 * 1024
_SHA256 = re.compile(r"^[a-f0-9]{64}$")


class RemoteWorkerError(ValueError):
    """Safe error for worker connection, identity, or response failures."""


def _transport_error(exc: Exception) -> RemoteWorkerError:
    if isinstance(exc, ssl.SSLCertVerificationError):
        message = "The analyzer worker certificate is not trusted for this HTTPS hostname. Verify the worker CA and endpoint."
    elif isinstance(exc, socket.gaierror):
        message = "The API container could not resolve the analyzer worker hostname. Check the endpoint and container DNS."
    elif isinstance(exc, TimeoutError):
        message = "The analyzer worker connection timed out. Check that its HTTPS port is reachable from the API container."
    elif isinstance(exc, ConnectionRefusedError):
        message = "The analyzer worker refused the connection. Start the worker's HTTPS service and check its port. The endpoint must be reachable from the API container."
    elif isinstance(exc, ssl.SSLError):
        message = "The analyzer worker TLS handshake failed. Check that the worker trusts the API client certificate and serves HTTPS on this port."
    else:
        message = "The analyzer worker connection failed. Check the endpoint, worker service, and network access from the API container."
    return RemoteWorkerError(message)


def _connection(target: dict[str, Any], timeout: float,
                require_fingerprint: bool = True) -> tuple[http.client.HTTPSConnection, str]:
    endpoint = target.get("endpoint")
    pin = str(target.get("certificate_sha256") or "").lower()
    parsed = urlsplit(endpoint if isinstance(endpoint, str) else "")
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
            or (require_fingerprint and not _SHA256.fullmatch(pin))):
        raise RemoteWorkerError("The configured analyzer worker identity is invalid.")
    ca_file = os.environ.get("ANALYZER_WORKER_CA_FILE", "")
    cert_file = os.environ.get("ANALYZER_WORKER_CLIENT_CERT_FILE", "")
    key_file = os.environ.get("ANALYZER_WORKER_CLIENT_KEY_FILE", "")
    if not all(os.path.isfile(path) for path in (ca_file, cert_file, key_file)):
        raise RemoteWorkerError("The analyzer worker mutual-TLS identity is not installed in the API runtime.")
    try:
        context = ssl.create_default_context(cafile=ca_file)
        context.load_cert_chain(certfile=cert_file, keyfile=key_file)
        port = parsed.port or 443
        connection = http.client.HTTPSConnection(parsed.hostname, port, context=context, timeout=timeout)
        return connection, pin
    except (OSError, ssl.SSLError, ValueError) as exc:
        raise RemoteWorkerError("The analyzer worker TLS identity could not be loaded.") from exc


def get_worker_fingerprint(endpoint: str) -> dict[str, str]:
    """Return the TLS peer fingerprint only after CA and hostname validation."""
    connection, _ = _connection({"endpoint": endpoint}, timeout=12, require_fingerprint=False)
    try:
        connection.connect()
        if connection.sock is None:
            raise RemoteWorkerError("The analyzer worker connection did not establish TLS.")
        peer = connection.sock.getpeercert(binary_form=True)
        if not peer:
            raise RemoteWorkerError("The analyzer worker did not present a TLS certificate.")
        return {"certificate_sha256": hashlib.sha256(peer).hexdigest()}
    except RemoteWorkerError:
        raise
    except (OSError, ssl.SSLError, http.client.HTTPException, TimeoutError) as exc:
        raise _transport_error(exc) from exc
    finally:
        connection.close()


def request_worker(target: dict[str, Any], method: str, path: str,
             payload: dict[str, Any] | None = None, timeout: float = 12,
             max_bytes: int = MAX_WORKER_RESPONSE_BYTES) -> dict[str, Any]:
    connection, expected_pin = _connection(target, timeout)
    try:
        connection.connect()
        if connection.sock is None:
            raise RemoteWorkerError("The analyzer worker connection did not establish TLS.")
        peer = connection.sock.getpeercert(binary_form=True)
        if not peer or not hashlib.sha256(peer).hexdigest() == expected_pin:
            raise RemoteWorkerError("The analyzer worker certificate does not match the saved fingerprint.")
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise RemoteWorkerError("The analyzer worker response exceeded its size limit.")
        if response.status < 200 or response.status >= 300:
            detail = ""
            try:
                error_body = json.loads(raw)
                if isinstance(error_body, dict) and isinstance(error_body.get("detail"), str):
                    detail = error_body["detail"].strip()[:240]
            except (ValueError, UnicodeError):
                pass
            if payload:
                for credential_field in ("token", "sonarqube_token"):
                    secret = payload.get(credential_field)
                    if isinstance(secret, str) and secret:
                        detail = detail.replace(secret, "[redacted]")
            raise RemoteWorkerError(detail or "The analyzer worker rejected the request.")
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError) as exc:
            raise RemoteWorkerError("The analyzer worker returned invalid structured output.") from exc
        if not isinstance(result, dict):
            raise RemoteWorkerError("The analyzer worker returned invalid structured output.")
        return result
    except RemoteWorkerError:
        raise
    except (OSError, ssl.SSLError, http.client.HTTPException, TimeoutError) as exc:
        raise _transport_error(exc) from exc
    finally:
        connection.close()


def get_worker_capabilities(target: dict[str, Any]) -> dict[str, Any]:
    response = request_worker(target, "GET", "/v1/capabilities")
    if response.get("schema_version") != 1 or not isinstance(response.get("analyzers"), dict):
        raise RemoteWorkerError("The analyzer worker returned an unsupported capability response.")
    return response["analyzers"]


def get_worker_producers(target: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The producers a worker advertises with their versions; ``{}`` for workers that predate them."""
    from producers.location import advertised_producers

    response = request_worker(target, "GET", "/v1/capabilities")
    if response.get("schema_version") != 1:
        raise RemoteWorkerError("The analyzer worker returned an unsupported capability response.")
    return advertised_producers(response)


def check_worker(target: dict[str, Any]) -> dict[str, Any]:
    capabilities = get_worker_capabilities(target)
    return {"status": "ready", "analyzers": capabilities}


def source_bundle(archive_data: bytes, files: list[str]) -> tuple[bytes, dict[str, int]]:
    """Create a transient archive containing only validated inventory paths."""
    from infra.source_archive import MAX_FILE_BYTES, MAX_SCAN_BYTES, safe_archive_path

    selected = set(files)
    total = 0
    line_counts: dict[str, int] = {}
    output = io.BytesIO()
    try:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as bundle:
            seen: set[str] = set()
            for member in sorted(source.infolist(), key=lambda item: item.filename):
                path = safe_archive_path(member.filename)
                if path not in selected or member.is_dir():
                    continue
                mode = (member.external_attr >> 16) & 0o170000
                if mode == 0o120000 or member.file_size > MAX_FILE_BYTES or path in seen:
                    raise RemoteWorkerError("The selected source archive contains an unsafe or duplicate file.")
                total += member.file_size
                if total > MAX_SCAN_BYTES:
                    raise RemoteWorkerError("The selected business source exceeds the worker transfer limit.")
                data = source.read(member)
                if len(data) != member.file_size:
                    raise RemoteWorkerError("The selected source archive contains an incomplete file.")
                bundle.writestr(path, data)
                line_counts[path] = data.count(b"\n") + 1
                seen.add(path)
            if seen != selected:
                raise RemoteWorkerError("The indexed source inventory does not match the selected revision archive.")
    except RemoteWorkerError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise RemoteWorkerError("The selected revision source archive is invalid.") from exc
    result = output.getvalue()
    if len(result) > MAX_WORKER_ARCHIVE_BYTES:
        raise RemoteWorkerError("The selected source bundle exceeds the worker transfer limit.")
    return result, line_counts


def capability_snapshot(settings: dict[str, Any]) -> dict[str, Any]:
    """Report remote-worker availability without claiming analyzer coverage."""
    target = effective_worker_target(settings)
    if target is None:
        reason = "Configure a trusted remote worker and consent to source transfer."
        return {"worker": {"enabled": False, "status": "unavailable", "reason": reason},
                "sonarqube": {"enabled": bool(settings.get("sonarqube", {}).get("enabled")),
                              "status": "unavailable", "reason": reason}}
    try:
        capabilities = get_worker_capabilities(target)
        worker_status = "ready"
        worker_reason = None
    except Exception as exc:
        capabilities = {}
        worker_status = "unavailable"
        worker_reason = str(exc)[:240]
    return {
        "worker": {"enabled": bool(target), "status": worker_status, "reason": worker_reason},
        "sonarqube": capabilities.get("sonarqube", {"enabled": False, "status": worker_status,
                                                       "reason": worker_reason}),
        "scip": capabilities.get("scip", {"enabled": False, "status": worker_status,
                                             "reason": worker_reason}),
    }
