"""AI review of recorded code changes, in the background.

Spec: @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 18-29).

A code change is recorded and shown before the model has judged it, with ``review: pending``. The store is the queue:
one thread reviews its pending events, one at a time and oldest first, so a restart loses nothing. A second thread ends
events that waited too long, also while the first one still waits for the model. Neither runs in an index job, so the
next commit is indexed while a review is running. An event ends once: the store ignores whoever comes second.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from api_contracts.ai_drift import Candidates, Reviewer, end_unreviewed, review
from projects.contract_breaks import MAX_ITEMS
from api_contracts.store import ContractStore

log = logging.getLogger(__name__)

REVIEW_LIMIT_SECONDS = 5 * 60
RETRY_SECONDS = 5.0      # after an error of the store itself
_ORDER = {"breaking": 0, "risky": 1, "safe": 2}


@dataclass(frozen=True)
class CodeFindings:
    """What a code change did: ``items`` need no model; ``candidates`` are the operations a model may judge."""

    items: list[dict[str, Any]]
    candidates: Candidates | None = None

    def with_inferred(self, inferred: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """All items; an inferred one replaces the coarser handler-changed signal of its operation."""
        covered = {item["operation"] for item in inferred}
        kept = [item for item in self.items
                if not (item["code"] == "handler_changed_contract_unchanged" and item["operation"] in covered)]
        return sorted([*kept, *inferred], key=lambda item: (_ORDER[item["severity"]], item["operation"] or "",
                                                            item["code"]))[:MAX_ITEMS]


class BackgroundReviews:
    def __init__(self, store: Callable[[], ContractStore], find_again: Callable[[dict[str, Any]], CodeFindings],
                 finish: Callable[[str, list[dict[str, Any]]], Any], *,
                 reviewer: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
                 limit: float = REVIEW_LIMIT_SECONDS) -> None:
        """``find_again`` repeats the search for candidates of an event recorded before a restart; ``finish`` stores
        and sends an event's final items."""
        self._store = store
        self._find_again = find_again
        self._finish = finish
        self.reviewer = reviewer
        self.limit = limit
        self._findings: dict[str, CodeFindings] = {}
        self._changed = threading.Condition()
        self._threads: list[threading.Thread] = []
        self._stopped = False

    def open(self, findings: CodeFindings, record: Callable[[], dict[str, Any] | None]) -> dict[str, Any] | None:
        """Record a pending event and queue its review."""
        with self._changed:            # held while recording, so the reviewer never sees the event without its findings
            event = record()
            if event:
                self._findings[event["event_id"]] = findings
                self._run()
        return event

    def start(self) -> None:
        """Continue the reviews a restart interrupted."""
        with self._changed:
            if self._store().pending_reviews():
                self._run()

    def stop(self) -> None:
        with self._changed:
            self._stopped = True
            self._changed.notify_all()
        for thread in self._threads:
            thread.join(timeout=5)

    def _run(self) -> None:
        if not self._threads:
            self._threads = [threading.Thread(target=self._loop, args=(step,), name=name, daemon=True)
                             for name, step in (("contract-reviews", self._review_next),
                                                ("contract-review-limit", self._end_overdue))]
            for thread in self._threads:
                thread.start()
        self._changed.notify_all()

    def _loop(self, step: Callable[[], None]) -> None:
        while not self._stopped:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 — the event stays pending and is tried again
                log.warning("contract_review_failed error_type=%s", type(exc).__name__)
                with self._changed:
                    if not self._stopped:
                        self._changed.wait(RETRY_SECONDS)

    def _time_left(self, event: dict[str, Any]) -> float:
        waited = datetime.now(timezone.utc) - datetime.fromisoformat(event["created_at"])
        return self.limit - waited.total_seconds()

    def _review_next(self) -> None:
        with self._changed:
            waiting = [event for event in self._store().pending_reviews() if self._time_left(event) > 0]
            if not waiting:
                if not self._stopped:
                    self._changed.wait()
                return
            event = waiting[0]
            findings = self._findings.get(event["event_id"])
        try:
            findings = findings or self._find_again(event)
        except Exception as exc:  # noqa: BLE001 — the revisions may have been removed since
            log.info("contract_review_code_unavailable event=%s error_type=%s", event["event_id"], type(exc).__name__)
            items = end_unreviewed(event["items"], "not reviewed by AI: the code of this change is no longer available.")
        else:
            reviewer = self.reviewer or Reviewer(time_left=lambda: self._time_left(event))
            items = findings.with_inferred(review(findings.candidates, reviewer) if findings.candidates else [])
        self._end(event, items)

    def _end_overdue(self) -> None:
        with self._changed:
            left = {event["event_id"]: self._time_left(event) for event in self._store().pending_reviews()}
            if all(seconds > 0 for seconds in left.values()):
                if not self._stopped:
                    self._changed.wait(min(left.values(), default=None))
                return
        for event in self._store().pending_reviews():
            if self._time_left(event) <= 0:
                self._end(event, end_unreviewed(
                    event["items"], f"not reviewed by AI: the review did not end within {self.limit / 60:g} minutes."))

    def _end(self, event: dict[str, Any], items: list[dict[str, Any]]) -> None:
        self._finish(event["event_id"], items)
        self._findings.pop(event["event_id"], None)
