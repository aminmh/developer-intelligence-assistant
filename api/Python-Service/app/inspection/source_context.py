"""Redacted source excerpts around an indexed revision's symbols, as evidence for a model."""
from __future__ import annotations

import re
import zipfile
from io import BytesIO

from runtime.model_json import AnalysisError

MAX_SOURCE_FILES = 8
MAX_SOURCE_FILE_BYTES = 64 * 1024
MAX_SOURCE_CONTEXT_CHARS = 24_000
# Lines of a method shown around its definition: its docblock or attributes above, one line below. Wider windows
# mostly repeated neighbouring methods and made up over half of the prompt.
SOURCE_LINES_BEFORE = 4
SOURCE_LINES_AFTER = 1
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:password|passwd|secret|token|api[_-]?key|client[_-]?secret|private[_-]?key)\b\s*[:=]\s*)(?:['\"][^'\"]{3,}['\"]|[^\s,;]{8,})"
)
_CREDENTIAL_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")
_PRIVATE_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)


def redact_source(source: str) -> str:
    source = _CREDENTIAL_ASSIGNMENT.sub(r"\1[REDACTED]", source)
    source = _CREDENTIAL_BEARER.sub("Bearer [REDACTED]", source)
    return _PRIVATE_KEY_BLOCK.sub("[REDACTED PRIVATE KEY]", source)


def source_context(archive: bytes, definitions: dict[str, dict], symbol_ids: list[str]) -> dict[str, dict]:
    paths = []
    for symbol_id in symbol_ids:
        definition = definitions.get(symbol_id)
        if definition and definition["file"] not in paths:
            paths.append(definition["file"])
    paths = paths[:MAX_SOURCE_FILES]
    extracted: dict[str, str] = {}
    try:
        with zipfile.ZipFile(BytesIO(archive)) as bundle:
            for path in paths:
                try:
                    info = bundle.getinfo(path)
                    if info.file_size > MAX_SOURCE_FILE_BYTES:
                        continue
                    extracted[path] = redact_source(bundle.read(path).decode("utf-8", errors="replace"))
                except KeyError:
                    continue
    except (zipfile.BadZipFile, OSError) as exc:
        raise AnalysisError("Indexed source is unavailable for this revision.") from exc
    output: dict[str, dict] = {}
    emitted: dict[str, set[int]] = {}
    budget = MAX_SOURCE_CONTEXT_CHARS
    for symbol_id in symbol_ids:
        definition = definitions.get(symbol_id)
        if not definition or definition["file"] not in extracted or budget <= 0:
            continue
        lines = extracted[definition["file"]].splitlines()
        start = max(1, definition["line"] - SOURCE_LINES_BEFORE)
        end = min(len(lines), max(definition["line"], definition["end_line"]) + SOURCE_LINES_AFTER)
        shown = emitted.setdefault(definition["file"], set())
        # Line numbers stay on every line, so omitting blank lines and lines already sent loses nothing.
        rows = [f"{number}: {lines[number - 1].rstrip()}" for number in range(start, end + 1)
                if number not in shown and lines[number - 1].strip()]
        shown.update(range(start, end + 1))
        text = "\n".join(rows) or f"(lines {start}-{end} are shown with an earlier symbol)"
        text = text[:budget]
        budget -= len(text)
        output[symbol_id] = {**definition, "source": text}
    return output
