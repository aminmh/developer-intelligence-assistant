"""Shared test isolation."""
import sys

import pytest


@pytest.fixture(autouse=True)
def _isolated_handoff_registries(monkeypatch):
    """``handoff.http`` registers agent-activity providers at import; tests that want them add their own.

    Without this, a note drafted in one test after another imported the router would read the default stores.
    """
    notes, brief = sys.modules.get("handoff.notes"), sys.modules.get("handoff.brief")
    if notes is not None:
        monkeypatch.setattr(notes, "_providers", [])
        monkeypatch.setattr(notes, "_detail_providers", [])
    if brief is not None:
        monkeypatch.setattr(brief, "_extra_sections", {})
    yield
