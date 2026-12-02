"""Progress of uploaded-archive indexing jobs, read from the per-job status files in the download directory."""
from __future__ import annotations

import json
import time
from pathlib import Path

from infra.settings import settings

# Progress is written after every batch; a running job silent this long died with its process
# (for example a service restart), so it is reported as failed instead of "indexing" forever.
SILENCE_SECONDS = 300
INTERRUPTED = "Indexing was interrupted (the service restarted or stopped). Start indexing again."


def flag_interrupted(status: dict, path: Path) -> dict:
    if status.get("status") in {"done", "error", "unknown", "cancelled"}:
        return status
    try:
        silent = time.time() - path.stat().st_mtime
    except OSError:
        return status
    if silent > SILENCE_SECONDS:
        return {**status, "status": "error", "stage": "error", "error": INTERRUPTED}
    return status


def latest_for_collection(collection: str) -> dict | None:
    """Newest job status (with its ``download_id``) whose target collection is ``collection``."""
    newest, newest_time = None, 0.0
    for path in Path(settings.download_dir).glob("*.status.json"):
        try:
            mtime = path.stat().st_mtime
            if mtime <= newest_time:
                continue
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if data.get("collection_name") == collection:
            newest = {"download_id": path.name[: -len(".status.json")], **flag_interrupted(data, path)}
            newest_time = mtime
    return newest


class IndexCancelled(RuntimeError):
    """The user cancelled this indexing job; it stops at the next checkpoint."""


def _cancel_marker(download_id: str) -> Path:
    return Path(settings.download_dir) / f"{download_id}.cancel"


def request_cancel(download_id: str) -> None:
    """Ask a running upload indexing job to stop; it checks between batches."""
    _cancel_marker(download_id).write_text("1")


def raise_if_cancelled(download_id: str) -> None:
    if _cancel_marker(download_id).exists():
        raise IndexCancelled("Indexing was cancelled.")


def cancel_for_collection(collection: str) -> bool:
    """Cancel the newest unfinished upload job that targets ``collection``. True when one was running."""
    job = latest_for_collection(collection)
    if not job or job.get("status") in {"done", "error", "unknown", "cancelled"}:
        return False
    request_cancel(job["download_id"])
    return True
