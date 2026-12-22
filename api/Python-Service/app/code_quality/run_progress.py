"""What a running assessment is doing now, for the lines under its progress bar.

Each line is one agent's task, with a percentage where there is a real count. Kept in memory for the run's
lifetime only. Reporting never fails the assessment, and costs nothing outside a tracked run.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import threading
from typing import Iterator

MAX_STEPS = 60


class Tracker:
    def __init__(self):
        self._lock = threading.Lock()
        self._steps: list[dict] = []

    def step(self, agent: str, task: str, percent: float | None = None) -> None:
        """``agent`` now does ``task``; its earlier task, if another one, is done."""
        value = None if percent is None else max(0, min(100, round(percent)))
        with self._lock:
            current = next((s for s in reversed(self._steps) if s["agent"] == agent and s["state"] == "running"), None)
            if current and current["task"] == task:
                current["percent"] = value
                return
            if current:
                self._close(current)
            self._steps.append({"agent": agent, "task": task, "percent": value, "state": "running"})
            del self._steps[:-MAX_STEPS]

    def done(self, agent: str) -> None:
        with self._lock:
            for item in self._steps:
                if item["agent"] == agent and item["state"] == "running":
                    self._close(item)

    @staticmethod
    def _close(item: dict) -> None:
        item["state"] = "done"
        if item["percent"] is not None:
            item["percent"] = 100

    def steps(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._steps]


_current: ContextVar[Tracker | None] = ContextVar("assessment_tracker", default=None)
_runs: dict[str, Tracker] = {}


@contextmanager
def tracking(run_id: str) -> Iterator[Tracker]:
    tracker = _runs[run_id] = Tracker()
    token = _current.set(tracker)
    try:
        yield tracker
    finally:
        _current.reset(token)
        _runs.pop(run_id, None)


def steps(run_id: str) -> list[dict]:
    tracker = _runs.get(run_id)
    return tracker.steps() if tracker else []


def current() -> Tracker:
    """This thread's tracker; a throwaway one outside a tracked run. Take it before starting threads."""
    return _current.get() or Tracker()


def step(agent: str, task: str, percent: float | None = None) -> None:
    current().step(agent, task, percent)


def done(agent: str) -> None:
    current().done(agent)
