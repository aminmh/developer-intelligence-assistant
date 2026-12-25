"""Where the pinned Betterleaks binary is; None when this installation has none."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def scanner() -> str | None:
    configured = os.environ.get("BETTERLEAKS_BIN")
    if configured:
        return configured if Path(configured).is_file() and os.access(configured, os.X_OK) else None
    return shutil.which("betterleaks")
