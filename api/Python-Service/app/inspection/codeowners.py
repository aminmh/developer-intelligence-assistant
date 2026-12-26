"""The CODEOWNERS file of an indexed revision."""
from __future__ import annotations

import zipfile
from io import BytesIO

# GitHub looks in this order and uses the first file it finds.
CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
MAX_CODEOWNERS_BYTES = 128 * 1024


def read_codeowners(archive: bytes) -> str | None:
    with zipfile.ZipFile(BytesIO(archive)) as bundle:
        for path in CODEOWNERS_PATHS:
            try:
                info = bundle.getinfo(path)
            except KeyError:
                continue
            if info.file_size <= MAX_CODEOWNERS_BYTES:
                return bundle.read(path).decode("utf-8", errors="replace")
    return None
