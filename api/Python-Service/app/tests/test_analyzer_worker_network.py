"""The analyzer worker holds project source, so its Compose networks give it no way out.

Only the relay publishes a port and joins a network with an exit; it passes encrypted bytes and has no certificate.
"""
from __future__ import annotations

import asyncio
import importlib.util

import yaml

from tests.test_worker_image_files import WORKER

ISOLATED = {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}


def _compose() -> tuple[dict, dict]:
    files = [yaml.safe_load((WORKER / name).read_text(encoding="utf-8"))
             for name in ("sonarqube-only.compose.yaml", "remote-worker.compose.yaml")]
    return ({name: service for file in files for name, service in file["services"].items()},
            {name: network or {} for file in files for name, network in file.get("networks", {}).items()})


def _relay():
    spec = importlib.util.spec_from_file_location("analyzer_worker_relay", WORKER / "relay.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_worker_joins_only_isolated_networks():
    services, networks = _compose()
    worker = services["analyzer-worker"]

    assert set(worker["networks"]) == {"analyzer_worker_sonar", "analyzer_relay"}
    for name in worker["networks"]:
        assert networks[name]["internal"] is True, name
        assert networks[name]["driver_opts"] == ISOLATED, name
    assert not {"ports", "network_mode", "extra_hosts", "dns"} & set(worker)


def test_only_the_relay_publishes_the_worker_port_and_it_has_no_secrets():
    services, networks = _compose()
    relay = services["analyzer-relay"]

    assert [name for name, service in services.items() if any("9443" in port for port in service.get("ports", []))] == ["analyzer-relay"]
    assert set(relay["networks"]) == {"analyzer_relay", "analyzer_ingress"}
    assert not networks["analyzer_ingress"].get("internal")
    assert not {"volumes", "environment", "env_file", "secrets"} & set(relay)
    assert relay["image"] == services["analyzer-worker"]["image"]
    assert relay["command"] == ["python", "/opt/analyzer-worker/relay.py"]
    assert "COPY analyzer-worker/relay.py /opt/analyzer-worker/relay.py" in (WORKER / "Dockerfile").read_text(encoding="utf-8")
    assert _relay().WORKER == ("analyzer-worker", 9443)


async def _exchange(answer, request: bytes, *, worker_up: bool = True) -> bytes:
    """Send ``request`` through the relay to a stand-in worker, end the sending side, and read the whole answer."""
    module = _relay()
    worker = await asyncio.start_server(answer, "127.0.0.1", 0)
    target = worker.sockets[0].getsockname()
    if not worker_up:
        worker.close()
        await worker.wait_closed()
    relay = await asyncio.start_server(lambda r, w: module.relay(r, w, target), "127.0.0.1", 0)
    reader, writer = await asyncio.open_connection(*relay.sockets[0].getsockname())
    try:
        writer.write(request)
        writer.write_eof()
        return await asyncio.wait_for(reader.read(), 20)
    finally:
        writer.close()
        relay.close()
        worker.close()


def test_relay_passes_large_requests_and_answers_unchanged():
    request, reply = bytes(range(256)) * 16_000, bytes(reversed(range(256))) * 16_000
    received = []

    async def answer(reader, writer):
        received.append(await reader.read())  # ends only when the relay passes the end of the request on
        writer.write(reply)
        await writer.drain()
        writer.close()

    assert asyncio.run(_exchange(answer, request)) == reply
    assert received == [request]


def test_relay_closes_the_connection_when_the_worker_is_down():
    assert asyncio.run(_exchange(lambda r, w: None, b"", worker_up=False)) == b""


def test_relay_ends_when_the_worker_closes_even_if_the_caller_never_does():
    async def run():
        module, ended = _relay(), asyncio.Event()

        async def relay_once(reader, writer):
            await module.relay(reader, writer, worker.sockets[0].getsockname())
            ended.set()

        async def close_at_once(reader, writer):
            writer.close()

        worker = await asyncio.start_server(close_at_once, "127.0.0.1", 0)
        relay = await asyncio.start_server(relay_once, "127.0.0.1", 0)
        _, writer = await asyncio.open_connection(*relay.sockets[0].getsockname())
        try:
            await asyncio.wait_for(ended.wait(), 5)
        finally:
            writer.close()
            relay.close()
            worker.close()

    asyncio.run(run())
