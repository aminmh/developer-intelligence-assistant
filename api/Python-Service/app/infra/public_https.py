"""One HTTPS request to a server a user named, such as Jira or GitLab.

The host is resolved once, every address is checked, and the connection goes to the checked address, so a DNS answer
that changes in between reaches nothing internal. The certificate is verified for the host name. Redirects are not
followed: they could carry the token elsewhere.
"""
from __future__ import annotations

from dataclasses import dataclass
import http.client
import ipaddress
import json
import socket
import ssl
from typing import Any, Callable
from urllib.parse import urlsplit

TIMEOUT_SECONDS = 20
MAX_BYTES = 20_000_000


class RemoteError(RuntimeError):
    """The server could not be used; the message is safe to show and holds no address, token or answer text."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict[str, str]
    data: Any


# (method, url, headers, JSON body or None) -> Answer
Transport = Callable[[str, str, dict[str, str], Any], Answer]


def _allowed(address: str, private: bool) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        ip = inner if inner is not None else ip
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return False
    return ip.is_global or (private and ip.is_private)


def checked_address(host: str, port: int, *, private: bool = False) -> str:
    try:
        found = list(dict.fromkeys(item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError) as exc:
        raise RemoteError("host_unresolved", "The server's address could not be found. Check the spelling.") from exc
    if not found or not all(_allowed(address, private) for address in found):
        raise RemoteError("host_blocked", "The server's address is private or local, which is not allowed here.")
    return found[0]


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, address: str):
        super().__init__(host, port, timeout=TIMEOUT_SECONDS, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        self.sock = self._context.wrap_socket(socket.create_connection((self._address, self.port), self.timeout), server_hostname=self.host)


def transport(*, private: bool = False) -> Transport:
    """``private`` also allows addresses of a company network; loopback and link-local stay refused."""
    def send(method: str, url: str, headers: dict[str, str], body: Any = None) -> Answer:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            raise RemoteError("url_invalid", "Use an https:// address without a user name or password.")
        port = parts.port or 443
        connection = _Pinned(parts.hostname, port, checked_address(parts.hostname, port, private=private))
        data = None if body is None else json.dumps(body).encode()
        sent = {"Accept": "application/json", "User-Agent": "developer-assistant", **headers}
        try:
            connection.request(method, (parts.path or "/") + (f"?{parts.query}" if parts.query else ""), body=data,
                               headers=sent | ({"Content-Type": "application/json"} if data is not None else {}))
            response = connection.getresponse()
            raw = response.read(MAX_BYTES + 1)
        except ssl.SSLCertVerificationError as exc:
            raise RemoteError("certificate", "The server's certificate is not valid for its name.") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise RemoteError("unreachable", "The server could not be reached.") from exc
        finally:
            connection.close()
        if len(raw) > MAX_BYTES:
            raise RemoteError("too_large", "The server sent more data than the size limit.")
        try:
            found = json.loads(raw) if raw.strip() else None
        except (UnicodeError, ValueError):
            found = None
        return Answer(response.status, {key.lower(): value for key, value in response.getheaders()}, found)
    return send
