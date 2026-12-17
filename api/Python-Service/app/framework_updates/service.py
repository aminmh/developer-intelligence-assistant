"""Settings, schedule and latest report of the framework release check.

Decision: @.archcore/framework-version-up-to-date/framework-plugins-declare-verified-version-ranges.adr.md
(decision 6). A global administrator runs the check now or schedules it daily, weekly or monthly; it is
off by default, so the product makes no calls to Packagist, npm or GitHub until someone turns it on or
presses "Update now". One check runs at a time. The latest report is kept in the settings store.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)

STORE_KEY = "frameworkReleaseCheck"
REPORT_KEY = "frameworkReleaseCheckReport"
FREQUENCIES = {"off": None, "daily": timedelta(days=1), "weekly": timedelta(days=7), "monthly": timedelta(days=30)}
DEFAULT = {"frequency": "off", "updated_at": None, "last_run_at": None, "last_trigger": None, "last_error": None}
# A run that failed outright is tried again after this long, not on every poll of the scheduler.
RETRY_AFTER = timedelta(hours=6)

_running = threading.Lock()
_state_lock = threading.Lock()


class FrameworkCheckError(ValueError):
    """A request the check cannot accept (HTTP 422)."""


class FrameworkCheckBusy(RuntimeError):
    """A check is already running (HTTP 409)."""


def _store(store: Any = None) -> Any:
    if store is not None:
        return store
    from infra.settings_store import settings_store

    return settings_store


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def get_settings(store: Any = None) -> dict:
    stored = _store(store).get(STORE_KEY, None)
    return {**DEFAULT, **(stored if isinstance(stored, dict) else {})}


def _update(changes: dict, store: Any = None) -> dict:
    with _state_lock:
        current = {**get_settings(store), **changes}
        _store(store).set(STORE_KEY, current)
        return current


def set_frequency(frequency: Any, store: Any = None) -> dict:
    if frequency not in FREQUENCIES:
        raise FrameworkCheckError(f"frequency must be one of: {', '.join(FREQUENCIES)}.")
    return _update({"frequency": frequency, "updated_at": _iso(_now())}, store)


def latest_report(store: Any = None) -> dict | None:
    report = _store(store).get(REPORT_KEY, None)
    return report if isinstance(report, dict) else None


def next_run_at(settings: dict) -> str | None:
    """When the schedule runs next; None when it is off."""
    period = FREQUENCIES.get(settings.get("frequency"))
    if period is None:
        return None
    last = settings.get("last_run_at")
    if not last:
        return _iso(_now())
    wait = RETRY_AFTER if settings.get("last_error") else period
    return _iso(datetime.fromisoformat(last) + wait)


def status(store: Any = None) -> dict:
    settings = get_settings(store)
    return {"settings": settings, "frequencies": list(FREQUENCIES), "running": _running.locked(),
            "next_run_at": next_run_at(settings), "report": latest_report(store)}


def run(trigger: str, store: Any = None, check: Callable[[], dict] | None = None) -> dict:
    """Run one check now and keep its report; raises ``FrameworkCheckBusy`` while another one runs."""
    if not _running.acquire(blocking=False):
        raise FrameworkCheckBusy("A framework release check is already running.")
    try:
        if check is None:
            from framework_updates.check import run_check as check
        started = _now()
        try:
            report = {**check(), "trigger": trigger}
        except Exception as exc:  # noqa: BLE001 — recorded, retried later; never fatal to the API
            logger.warning("framework release check failed: %s", type(exc).__name__)
            _update({"last_run_at": _iso(started), "last_trigger": trigger,
                     "last_error": f"The check failed ({type(exc).__name__})."}, store)
            raise
        _store(store).set(REPORT_KEY, report)
        _update({"last_run_at": _iso(started), "last_trigger": trigger, "last_error": None}, store)
        return report
    finally:
        _running.release()


def start(trigger: str, store: Any = None, check: Callable[[], dict] | None = None) -> threading.Thread:
    """Run the check in a background thread ("Update now"); raises ``FrameworkCheckBusy`` when one runs."""
    if _running.locked():
        raise FrameworkCheckBusy("A framework release check is already running.")

    def target() -> None:
        try:
            run(trigger, store, check)
        except FrameworkCheckBusy:
            pass
        except Exception:  # noqa: BLE001 — already recorded by run()
            pass

    thread = threading.Thread(target=target, name="framework-release-check", daemon=True)
    thread.start()
    return thread


def run_if_due(store: Any = None, check: Callable[[], dict] | None = None, now: datetime | None = None) -> bool:
    """The scheduler's poll: run when the schedule is on and its next run time has passed."""
    settings = get_settings(store)
    due = next_run_at(settings)
    if due is None or _running.locked():
        return False
    if settings.get("last_run_at") and datetime.fromisoformat(due) > (now or _now()):
        return False                   # never run: due at once
    try:
        run("scheduled", store, check)
    except Exception:  # noqa: BLE001 — recorded by run(); the next poll waits RETRY_AFTER
        return False
    return True
