"""Starts Developer measures. It collects nothing until a project admin switches it on (spec clause 1)."""
from __future__ import annotations


def keep_data() -> None:
    """Also while the module is off: facts about people older than 180 days are deleted at every start (clause 16)."""
    import logging

    from data_admin.paths import sqlite_files

    if not sqlite_files()["measures"].is_file():
        return
    try:
        from developer_measures.store import MeasuresStore

        MeasuresStore().forget_old()
    except Exception as exc:  # noqa: BLE001 — an unreadable file must not stop the API
        logging.getLogger(__name__).warning("Old developer measures were not deleted: %s", type(exc).__name__)


def start(host) -> None:
    from developer_measures.collect import collect_due
    from developer_measures.http import router

    host.app.include_router(router)
    host.every(300, "Developer measures round", collect_due)
