"""The analyzer worker and SonarQube hold project source, so their Compose networks give them no way out.

Only the relays publish ports and join a network with an exit; each passes bytes to one service and has no secrets.
"""
from __future__ import annotations

import asyncio
import importlib.util
import subprocess

import pytest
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


@pytest.mark.parametrize("name, joined", [
    ("analyzer-worker", {"analyzer_worker_sonar", "analyzer_relay"}),
    ("sonarqube", {"analyzer_private", "analyzer_worker_sonar", "sonarqube_relay"}),
    ("sonarqube-db", {"analyzer_private"}),
])
def test_services_with_project_source_join_only_isolated_networks(name, joined):
    services, networks = _compose()

    assert set(services[name]["networks"]) == joined
    for network in joined:
        assert networks[network]["internal"] is True, network
        assert networks[network]["driver_opts"] == ISOLATED, network
    assert not {"ports", "network_mode", "extra_hosts", "dns"} & set(services[name])


@pytest.mark.parametrize("name, networks_joined, port, passes_to", [
    ("analyzer-relay", {"analyzer_relay", "analyzer_ingress"}, "9443", "analyzer-worker"),
    ("sonarqube-relay", {"sonarqube_relay", "sonarqube_management"}, "9000", "sonarqube"),
])
def test_relays_publish_one_port_for_one_service_and_hold_no_secrets(name, networks_joined, port, passes_to):
    services, _ = _compose()
    relay = services[name]

    assert set(relay["networks"]) == networks_joined
    assert [published.rsplit(":", 1)[-1] for published in relay["ports"]] == [port]
    assert relay["command"] == ["python", "/opt/analyzer-worker/relay.py", port, f"{passes_to}:{port}"]
    assert not {"volumes", "environment", "env_file", "secrets"} & set(relay)
    assert relay["image"] == services["analyzer-worker"]["image"]
    assert "COPY analyzer-worker/relay.py /opt/analyzer-worker/relay.py" in (WORKER / "Dockerfile").read_text(encoding="utf-8")


def test_an_update_recreates_the_database_container_with_its_name():
    services, _ = _compose()

    # Without this entry the service equals the older file's, and Compose reattaches the old container without its name.
    assert services["sonarqube-db"]["networks"]["analyzer_private"]["aliases"] == ["sonarqube-db"]


def test_only_relays_publish_ports_and_sonarqube_stays_on_loopback():
    services, _ = _compose()

    assert {name for name, service in services.items() if service.get("ports")} == {"analyzer-relay", "sonarqube-relay"}
    assert all(port.startswith("127.0.0.1:") for port in services["sonarqube-relay"]["ports"])


@pytest.mark.parametrize("status, healthy", [("UP", True), ("STARTING", False), ("DB_MIGRATION_NEEDED", False), ("DOWN", False)])
def test_sonarqube_is_healthy_only_when_it_is_up(tmp_path, status, healthy):
    services, _ = _compose()
    kind, command = services["sonarqube"]["healthcheck"]["test"]
    curl = tmp_path / "curl"
    curl.write_text(f"#!/bin/sh\necho '{{\"id\":\"1\",\"version\":\"26.9\",\"status\":\"{status}\"}}'\n", encoding="utf-8")
    curl.chmod(0o755)

    result = subprocess.run(["sh", "-c", command], env={"PATH": f"{tmp_path}:/usr/bin:/bin"}, check=False)

    assert kind == "CMD-SHELL" and (result.returncode == 0) is healthy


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
