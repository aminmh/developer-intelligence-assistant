"""Starts data checks and repair."""
from __future__ import annotations


def start(host) -> None:
    from data_checks.http import router

    host.app.include_router(router)
