"""Starts Developer measures. It collects nothing until a project admin switches it on (spec clause 1)."""
from __future__ import annotations


def start(host) -> None:
    from developer_measures.collect import collect_due
    from developer_measures.http import router

    host.app.include_router(router)
    host.every(300, "Developer measures round", collect_due)
