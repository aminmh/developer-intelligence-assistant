"""Local development contract URLs: a *.localhost server reached through the Docker host."""

import json

import pytest

from api_contracts import fetch
from api_contracts.fetch import FetchFailed, FetchRefused, fetch_contract, validate_url
from api_contracts.service import ContractInputError, ContractService, clean_source_input
from api_contracts.store import ContractStore

DOC = json.dumps({"openapi": "3.0.0", "info": {"title": "T", "version": "1"}, "paths": {}}).encode()


def test_public_mode_still_refuses_localhost_and_http():
    for url in ("https://shop.localhost/doc.json", "http://shop.example/doc.json"):
        try:
            fetch_contract(url, resolver=lambda *_: ["127.0.0.1"])
        except (FetchRefused, FetchFailed):
            continue
        raise AssertionError(url)


def test_local_mode_accepts_only_localhost_names():
    assert validate_url("https://snow.skiplanner.localhost/api/doc.json", local=True)[1:] == (
        "snow.skiplanner.localhost", 443)
    assert validate_url("http://localhost:8080/doc.json", local=True)[1:] == ("localhost", 8080)
    assert validate_url("http://api.localhost/x", local=True)[2] == 80
    for url in ("https://example.com/doc.json", "https://evil.localhost.example.com/x", "https://10.0.0.5/x",
                "https://127.0.0.1/x", "https://u:p@shop.localhost/x", "ftp://shop.localhost/x"):
        with pytest.raises(FetchRefused):
            validate_url(url, local=True)


def test_local_mode_connects_to_the_docker_host_and_keeps_the_original_host_name():
    seen = []

    def request(url, host, port, address, _deadline, local=False):
        seen.append((url, host, port, address, local))
        return 200, None, DOC

    def resolver(host, _port):
        assert host == fetch.LOCAL_DEV_HOST          # the .localhost name is never resolved
        return ["172.17.0.1"]

    body = fetch_contract("https://snow.skiplanner.localhost/api/doc.json", local=True,
                          resolver=resolver, request=request)
    assert body == DOC
    assert seen == [("https://snow.skiplanner.localhost/api/doc.json", "snow.skiplanner.localhost", 443,
                     "172.17.0.1", True)]


def test_local_mode_redirects_must_stay_on_localhost():
    def request(url, _host, _port, _address, _deadline, local=False):
        return 302, "https://evil.example/doc.json", b""

    with pytest.raises(FetchRefused):
        fetch_contract("https://a.localhost/x", local=True, resolver=lambda *_: ["172.17.0.1"], request=request)


def test_local_mode_without_the_docker_host_explains_how_to_fix_it():
    def resolver(*_):
        raise FetchFailed("unresolved")

    with pytest.raises(FetchFailed, match="host-gateway"):
        fetch_contract("https://a.localhost/x", local=True, resolver=resolver)


def test_the_server_can_turn_local_addresses_off(monkeypatch):
    monkeypatch.setenv("CONTRACT_LOCAL_DEV_URLS", "0")
    with pytest.raises(FetchRefused, match="turned off"):
        validate_url("https://a.localhost/x", local=True)


def test_a_source_remembers_that_it_is_local_and_refreshes_through_the_local_fetch(tmp_path):
    kind, _name, config = clean_source_input("url", "Ski", {"url": "https://s.localhost/doc.json", "local": True})
    assert (kind, config) == ("url", {"url": "https://s.localhost/doc.json", "local": True})
    assert "local" not in clean_source_input("url", "R", {"url": "https://x.example/a"})[2]
    with pytest.raises(ContractInputError):
        clean_source_input("url", "Bad", {"url": "https://x.example/a", "local": True})

    calls = []
    service = ContractService(ContractStore(tmp_path), fetcher=lambda url, **kw: calls.append((url, kw)) or DOC)
    source = service.store.create_source("backend", "url", "Ski", config)
    assert service.refresh(source["source_id"])["outcome"] == "created"
    assert calls == [("https://s.localhost/doc.json", {"local": True})]
