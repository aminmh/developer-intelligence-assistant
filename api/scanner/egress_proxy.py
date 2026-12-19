"""Egress proxy: the scanner container's only way out (live-target-evidence spec clauses 25, 31g).

Listens for proxy traffic on PROXY_PORT (the scanner network) and for control requests on CONTROL_PORT.
Only python-api holds the control token, so the scanner cannot widen its own allowlist. A job allows the
target's host and port, connected at the address python-api pinned (no new DNS lookup, so no rebinding);
for browser audits it may also allow extra host names, which are resolved here and refused when they
point at private, loopback or link-local addresses. Everything else is refused and counted per job.
Standard library only.
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import socket
from typing import Any

PROXY_PORT = int(os.environ.get("LIVE_EGRESS_PROXY_PORT", "3128"))
CONTROL_PORT = int(os.environ.get("LIVE_EGRESS_CONTROL_PORT", "8091"))
TOKEN = os.environ.get("LIVE_EGRESS_CONTROL_TOKEN", "")
MAX_HEAD = 16384
IDLE_SECONDS = 120

JOBS: dict[str, dict[str, Any]] = {}


def allow(job_id: str, hosts: list[dict[str, Any]]) -> None:
    entries = []
    for host in hosts[:30]:
        name = str(host.get("host") or "").lower().strip(".")
        port = int(host.get("port") or 443)
        if name and 0 < port < 65536:
            entries.append({"host": name, "port": port, "address": host.get("address"),
                            "any_port": bool(host.get("any_port"))})
    JOBS[job_id] = {"hosts": entries, "blocked_requests": 0, "blocked_hosts": set(), "allowed_requests": 0}


def clear(job_id: str) -> None:
    JOBS.pop(job_id, None)


def stats(job_id: str) -> dict[str, Any]:
    job = JOBS.get(job_id) or {}
    return {"requests": job.get("blocked_requests", 0), "hosts": len(job.get("blocked_hosts", ())),
            "host_names": sorted(job.get("blocked_hosts", ()))[:20], "allowed_requests": job.get("allowed_requests", 0)}


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
                or ip.is_unspecified)


def decide(host: str, port: int, resolver=socket.getaddrinfo) -> tuple[str | None, str | None]:
    """(address to connect, job id) when an active job allows host:port; (None, job id or None) otherwise."""
    host = host.lower().strip(".").strip("[]")
    for job_id, job in JOBS.items():
        for entry in job["hosts"]:
            if entry["host"] != host or (entry["port"] != port and not entry["any_port"]):
                continue
            if entry.get("address"):
                job["allowed_requests"] += 1
                return entry["address"], job_id
            try:
                addresses = [info[4][0] for info in resolver(host, port, type=socket.SOCK_STREAM)]
            except OSError:
                addresses = []
            public = [address for address in addresses if _public(address)]
            if public:
                job["allowed_requests"] += 1
                return public[0], job_id
    for job in JOBS.values():   # a single job runs at a time; count the refusal against it
        job["blocked_requests"] += 1
        job["blocked_hosts"].add(host)
    return None, None


def parse_head(head: bytes) -> tuple[str, str, int, bytes]:
    """(method, host, port, request to forward) from a proxy request head; ValueError when malformed."""
    lines = head.split(b"\r\n")
    method, target, version = lines[0].decode("latin-1").split(" ", 2)
    if method == "CONNECT":
        host, _, port = target.rpartition(":")
        return method, host, int(port), b""
    if not target.startswith("http://"):
        raise ValueError("absolute-form http:// request expected")
    rest = target[len("http://"):]
    authority, slash, path = rest.partition("/")
    host, _, port = authority.rpartition(":") if ":" in authority.split("]")[-1] else (authority, "", "80")
    headers = [line for line in lines[1:] if line and not line.lower().startswith((b"proxy-", b"connection:"))]
    forward = b"\r\n".join([f"{method} /{path if slash else ''} {version}".encode("latin-1"), *headers,
                            b"Connection: close", b"", b""])
    return method, host, int(port or 80), forward


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await asyncio.wait_for(reader.read(65536), IDLE_SECONDS):
            writer.write(data)
            await writer.drain()
    except (asyncio.TimeoutError, ConnectionError, OSError):
        pass
    finally:
        writer.close()


async def handle_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        if len(head) > MAX_HEAD:
            raise ValueError("head too large")
        method, host, port, forward = parse_head(head)
    except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
        writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        writer.close()
        return
    address, _job = decide(host, port)
    if address is None:
        writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nX-DevAssistant-Egress: blocked\r\n\r\n")
        writer.close()
        return
    try:
        upstream_reader, upstream_writer = await asyncio.wait_for(asyncio.open_connection(address, port), 15)
    except (OSError, asyncio.TimeoutError):
        writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        writer.close()
        return
    if method == "CONNECT":
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
    else:
        upstream_writer.write(forward)
    await asyncio.gather(_pipe(reader, upstream_writer), _pipe(upstream_reader, writer))


async def handle_control(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    status, body = 404, {"error": "not found"}
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        lines = head.decode("latin-1").split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        headers = {line.split(":", 1)[0].lower(): line.split(":", 1)[1].strip() for line in lines[1:] if ":" in line}
        length = min(int(headers.get("content-length") or 0), 65536)
        payload = json.loads(await reader.readexactly(length) or b"{}") if length else {}
        if not TOKEN or not hmac.compare_digest(headers.get("authorization", ""), f"Bearer {TOKEN}"):
            status, body = 401, {"error": "unauthorized"}
        elif method == "POST" and path == "/allow":
            allow(str(payload["job_id"])[:64], list(payload.get("hosts") or []))
            status, body = 200, {"ok": True}
        elif method == "POST" and path == "/clear":
            clear(str(payload.get("job_id"))[:64])
            status, body = 200, {"ok": True}
        elif method == "GET" and path.startswith("/stats/"):
            status, body = 200, stats(path.removeprefix("/stats/")[:64])
    except (ValueError, KeyError, asyncio.IncompleteReadError, asyncio.TimeoutError):
        status, body = 400, {"error": "bad request"}
    data = json.dumps(body).encode()
    writer.write(f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n"
                 f"Connection: close\r\n\r\n".encode() + data)
    await writer.drain()
    writer.close()


async def main() -> None:
    proxy = await asyncio.start_server(handle_proxy, "0.0.0.0", PROXY_PORT, limit=MAX_HEAD * 2)
    control = await asyncio.start_server(handle_control, "0.0.0.0", CONTROL_PORT)
    async with proxy, control:
        await asyncio.gather(proxy.serve_forever(), control.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
