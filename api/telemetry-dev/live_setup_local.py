"""Apply a Live screens setup patch on this computer, for the desktop helper.

Developer Assistant builds the patch from the indexed code (spec frontend-assist/live-screens-setup-patch); the browser
hands it to the helper. The helper asks the developer to choose the checkout folder in a native dialog (never a path
from the browser), checks that the patch applies there, and applies it only after the desktop approval, refusing
when a file it touches changed since the preview. The patch never touches .env files or anything outside the folder.
Approval rules: .archcore/runtime-telemetry/runtime-setup-in-browser-with-desktop-approval.adr.md
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

MAX_DIFF_BYTES = 2_000_000
PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_DIFF_PATH = re.compile(r"^diff --git a/(\S+) b/(\S+)$", re.MULTILINE)
_ENV_FILE = re.compile(r"(^|/)\.env(\.[A-Za-z0-9_-]+)?$")
_ENV_EXAMPLES = {".env.example", ".env.dist", ".env.template"}


class LiveSetupError(Exception):
    """A setup patch that cannot be planned or applied, with the reason to show the developer."""


def _files(diff: str) -> list[str]:
    """The relative paths a patch touches; refuses .env files, absolute paths and paths that leave the folder."""
    files: list[str] = []
    for before, after in _DIFF_PATH.findall(diff):
        for path in (before, after):
            parts = path.split("/")
            if path.startswith("/") or not path or ".." in parts or any(part == "" for part in parts):
                raise LiveSetupError(f"The patch names a path outside the project folder: {path}")
            if _ENV_FILE.search(path) and parts[-1] not in _ENV_EXAMPLES:
                raise LiveSetupError(f"The patch would change {path}; local .env files are never changed.")
        if after not in files:
            files.append(after)
    if not files:
        raise LiveSetupError("The patch changes no files.")
    return sorted(files)


def _git_apply(folder: Path, diff: str, *, check: bool, three_way: bool) -> subprocess.CompletedProcess:
    if not shutil.which("git"):
        raise LiveSetupError("git is not installed, so the patch cannot be applied here.")
    command = ["git", "-C", str(folder), "apply", *(["--3way"] if three_way else []), *(["--check"] if check else []), "-"]
    try:
        return subprocess.run(command, input=diff, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise LiveSetupError("git apply did not finish in time.") from exc


def _fingerprint(folder: Path, files: list[str]) -> dict[str, str | None]:
    """A checksum of each file the patch touches (None for a file that does not exist yet)."""
    sums: dict[str, str | None] = {}
    for path in files:
        target = folder / path
        sums[path] = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
    return sums


def plan_live_setup(project_id: str, diff: str, *, choose: Callable[[str], Path]) -> dict:
    """Check that ``diff`` applies to the checkout folder the developer chooses, without changing anything."""
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise LiveSetupError("Invalid project ID.")
    if not isinstance(diff, str) or not diff.strip() or len(diff.encode()) > MAX_DIFF_BYTES:
        raise LiveSetupError("The setup patch is missing or too large.")
    files = _files(diff)
    folder = Path(choose(project_id)).expanduser().resolve()
    if not folder.is_dir():
        raise LiveSetupError(f"{folder} is not a folder.")
    git = (folder / ".git").exists()
    checked = _git_apply(folder, diff, check=True, three_way=git)
    if checked.returncode != 0:
        reason = (checked.stderr or checked.stdout).strip().splitlines()[-1:] or ["git apply refused it"]
        raise LiveSetupError(f"The patch does not apply to {folder}: {reason[0]} Is this the {project_id} checkout?")
    return {"project_id": project_id, "folder": str(folder), "files": files, "git": git, "diff": diff,
            "fingerprint": _fingerprint(folder, files)}


def choose_checkout(project_id: str) -> Path:
    """A native folder chooser for the checkout to set up; the developer's choice, never a path from the browser."""
    import os
    import sys

    prompt = f"Choose your {project_id} checkout to set up Live screen views in"
    if sys.platform == "darwin" and shutil.which("osascript"):
        command = ["osascript", "-e", "on run argv\nactivate\nreturn POSIX path of (choose folder with prompt (item 1 of argv))\nend run", prompt]
    elif (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and shutil.which("zenity"):
        command = ["zenity", "--file-selection", "--directory", "--title", prompt]
    else:
        raise LiveSetupError("No desktop session is available to choose a folder. Download the patch instead.")
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired as exc:
        raise LiveSetupError("Choosing a folder timed out; nothing was changed.") from exc
    folder = result.stdout.strip()
    if result.returncode != 0 or not folder:
        raise LiveSetupError("No folder was chosen; nothing was changed.")
    path = Path(folder).expanduser().resolve()
    if path == Path.home() or path == Path("/"):
        raise LiveSetupError("Choose the project's folder, not your home folder or the disk root.")
    return path


def apply_live_setup(plan: dict, *, approve: Callable[..., None]) -> dict:
    """Apply a previewed patch after the desktop approval. Refuses, before asking, when a file it touches changed since
    the preview; a cancelled approval (the approver raises) changes nothing."""
    folder = Path(plan["folder"])
    if _fingerprint(folder, plan["files"]) != plan["fingerprint"]:
        raise LiveSetupError("Files in the checkout changed since the preview. Review the changes again.")
    approve("Set up Live screen views",
            [f"Folder: {folder}", f"Project: {plan['project_id']}",
             *[f"Change {path}" for path in plan["files"]],
             "Applied with git apply" + (" --3way, onto your current work." if plan["git"] else "."),
             "Nothing is committed; review the changes with git diff."],
            "Developer Assistant will change these files so the app reports its screen views to the Live tab.")
    if _fingerprint(folder, plan["files"]) != plan["fingerprint"]:            # edited while the dialog was open
        raise LiveSetupError("Files in the checkout changed during the approval. Review the changes again.")
    applied = _git_apply(folder, plan["diff"], check=False, three_way=plan["git"])
    if applied.returncode != 0:
        reason = (applied.stderr or applied.stdout).strip().splitlines()[-1:] or ["git apply refused it"]
        raise LiveSetupError(f"The patch could not be applied: {reason[0]}")
    return {"project_id": plan["project_id"], "folder": str(folder), "files": plan["files"]}
