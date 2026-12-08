import pytest  # noqa: F401

def test_a_cancel_stops_the_language_servers_that_have_no_checkpoint(monkeypatch):
    import threading
    from telemetry import source
    from lsp import client

    stopped = threading.Event()
    monkeypatch.setattr(client, "stop_all_servers", lambda: stopped.set() or 1)
    with source._heartbeat(lambda *a, **k: None, "Language servers", 12, 58, interval=0.01, cancelled=lambda: True):
        assert stopped.wait(2), "a cancelled job must stop its running language servers"
