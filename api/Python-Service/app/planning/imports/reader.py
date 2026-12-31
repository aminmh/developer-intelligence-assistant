"""Reads an uploaded roadmap in a separate, limited process (.archcore/planning/planning.spec.md clauses 3, 4 and F1).

The file goes from the request's memory to that process through a pipe. It is never written to disk, so nothing is
left to delete after an import or after a crash.
"""
from __future__ import annotations

import json
import logging
import os
import resource
import subprocess
import sys
from pathlib import Path

from planning.imports.errors import UnreadableRoadmap

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024
TIMEOUT_SECONDS = 30
CPU_SECONDS = 20
MEMORY_BYTES = 512 * 1024 * 1024
KINDS = {".xlsx": "xlsx", ".csv": "csv", ".docx": "docx", ".md": "md", ".markdown": "md", ".txt": "txt", ".pdf": "pdf"}
_ADVICE = {
    ".xls": "Save it as .xlsx, then upload it again.", ".doc": "Save it as .docx, then upload it again.",
    ".xlsm": "It can hold macros. Save it as .xlsx, then upload it again.",
    ".docm": "It can hold macros. Save it as .docx, then upload it again."}
# How a process that has no memory left ends: Python says so, or the system could not load one of its libraries.
_NO_MEMORY = ("MemoryError", "failed to map segment from shared object", "Cannot allocate memory")
_APP = Path(__file__).resolve().parents[2]


def kind_of(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in KINDS:
        raise UnreadableRoadmap(f"Files of type {suffix[:10] or '(none)'} are not supported. "
                                + _ADVICE.get(suffix, "Use .xlsx, .csv, .docx, .md, .txt or .pdf."))
    return KINDS[suffix]


def _limit() -> None:
    for limit, value in ((resource.RLIMIT_CPU, CPU_SECONDS), (resource.RLIMIT_AS, MEMORY_BYTES), (resource.RLIMIT_FSIZE, 0),
                         (resource.RLIMIT_CORE, 0)):
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):  # macOS has no usable address-space limit; the container has
            pass


def read(filename: str, data: bytes, *, sheet: str | None = None, mapping: dict[str, int] | None = None, layout: dict | None = None) -> dict:
    """Items, warnings, columns and passages of the file. ``layout`` is the sheet and the meaning of its columns as confirmed
    for an earlier version. Raises UnreadableRoadmap with what to do."""
    kind = kind_of(filename)
    if len(data) > MAX_FILE_BYTES:
        raise UnreadableRoadmap("The file is larger than 20 MB. Remove images and unused sheets, then upload it again.")
    if not data:
        raise UnreadableRoadmap("The file is empty.")
    too_heavy = UnreadableRoadmap("The file takes too long or too much memory to read. Split it, or remove unused sheets and "
                                  "images, then upload it again.")
    try:
        done = subprocess.run(
            [sys.executable, "-m", "planning.imports.worker", kind, json.dumps({"sheet": sheet, "mapping": mapping, "layout": layout})],
            input=data, capture_output=True, timeout=TIMEOUT_SECONDS, cwd="/", preexec_fn=_limit, start_new_session=True,
            # The service's secrets stay out of the process that handles an untrusted file.
            env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(_APP), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"})
    except subprocess.TimeoutExpired as exc:
        raise too_heavy from exc
    try:
        answer = json.loads(done.stdout)
    except ValueError as exc:
        # The error text can quote the file, so only the kind of failure is logged.
        last = done.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
        logger.warning("planning_import_failed kind=%s exit=%s error_type=%s", kind, done.returncode, last[0].split(":")[0][:80])
        raise too_heavy if done.returncode < 0 or any(text in last[0] for text in _NO_MEMORY) else UnreadableRoadmap(
            "The file could not be read. Save a new copy and upload it, or use another format.") from exc
    if "error" in answer:
        raise UnreadableRoadmap(answer["error"])
    return answer
