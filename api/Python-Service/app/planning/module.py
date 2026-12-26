"""Starts Planning. Its interrupted runs are closed by the shared run store at every start (spec F6)."""
from __future__ import annotations


def start(host) -> None:
    from planning.http import router

    host.app.include_router(router)
