"""Routes and requests of an application no parser reads: the model finds them, and each must be on the lines it cites.

An item is kept only when every fixed part of its address is on the cited line, or on the lines it says the address is
built from (a router prefix, a base URL). The rest is dropped and counted.
"""

from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath
from typing import Any, Callable

from projects.stack.evidence import read_clean, walk
from projects.stack.model import AnswerUnreadable, StackUnavailable, ask, require_model
from projects.stack.store import StackStore

VERSION = 2                       # raise when a question or the check changes
ROUTES, REQUESTS = "routes", "requests"
MAX_LISTED = 1_500
MAX_PICKED = 40
MAX_FILE_CHARS = 60_000
MAX_BATCH_CHARS = 45_000
MAX_ITEMS = 2_000
WORKERS = 4
MAX_SPLITS = 2                    # a batch whose answer was cut off is asked in halves, then in quarters
_NOT_SOURCE = {".md", ".txt", ".json", ".lock", ".css", ".scss", ".sass", ".less", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
               ".woff", ".woff2", ".ttf", ".eot", ".otf", ".pdf", ".map", ".csv", ".sql", ".zip", ".gz", ".jar", ".mp3", ".mp4", ".webm", ".po", ".mo", ""}
_METHOD = re.compile(r"^(?:[A-Z]{3,7}|\*)$")
_WORD = re.compile(r"[^/\s\"'`?#(),;:{}$<>=\[\]&|]+")
_PARAMETER = re.compile(r"^\{[A-Za-z_][\w.-]*\??\}$")
_WHAT = {
    ROUTES: ("declare HTTP routes (which address is answered by which code)",
             "Every HTTP route declared in these files. \"name\" is the function, method or class that answers it, as written on the cited line."),
    REQUESTS: ("send HTTP requests to a back end, or define the client or the base address those requests use",
               "Every HTTP request these files send to a back end. \"name\" is the function or component it is sent from."),
}
_PICK = """These are the source files of one application ({framework}, {language}). Name the files that most likely {what}.
Return {{"files": [...]}} with at most {limit} paths copied exactly from the list, the most likely first."""
_FIND = """{what} The application uses {framework} ({language}).

For each give:
- "method": the HTTP method in capitals, or "*" when any method is answered or the method cannot be told.
- "path": the full address from "/", with prefixes applied. Write a part that is filled in at run time as "{{name}}".
- "file" and "line": where it is written. The number before each line is its line number.
- "built_from": a list of {{"file", "line"}} for other lines that hold a part of the address, such as a router prefix. Often empty.
- "name".

Leave out an address you cannot read from these lines. Never guess one. Return {{"items": [...]}}, or an empty list."""


def _segments(path: str) -> list[str]:
    return [part for part in path.split("/") if part]


def _checked(item: Any, lines: dict[str, list[str]]) -> dict[str, Any] | None:
    """The item in stored form, or None when its lines do not show it."""
    if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"].startswith("/") or len(item["path"]) > 500:
        return None
    method = str(item.get("method") or "").upper()
    if not _METHOD.match(method):
        return None
    built_from = item.get("built_from") or []
    places = [item, *(built_from if isinstance(built_from, list) else [])]
    cited = []
    for place in places:
        file, line = (place.get("file"), place.get("line")) if isinstance(place, dict) else (None, None)
        if not isinstance(file, str) or file not in lines or not isinstance(line, int) or isinstance(line, bool) or not 1 <= line <= len(lines[file]):
            return None
        cited.append(lines[file][line - 1])
    path = re.split(r"[?#]", item["path"], maxsplit=1)[0]
    text = "\n".join(cited)
    words = set(_WORD.findall(text))
    for segment in _segments(path):
        if "{" in segment or "}" in segment:
            if not _PARAMETER.match(segment):
                return None
        elif segment not in words:                  # a whole segment, so `/order` is not read out of `/orders`
            return None
    if not any("{" not in segment for segment in _segments(path)) and "/" not in text:
        return None
    name = item.get("name") if isinstance(item.get("name"), str) else ""
    return {"method": method, "path": path or "/", "file": item["file"], "line": item["line"], "name": name.strip()[:120]}


def _batches(texts: dict[str, str]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = [{}]
    size = 0
    for file, text in texts.items():
        if found[-1] and size + len(text) > MAX_BATCH_CHARS:
            found.append({})
            size = 0
        found[-1][file] = text
        size += len(text)
    return [batch for batch in found if batch]


def extract(project_id: str, source: Any, application: dict[str, Any], kind: str, *, store: StackStore,
            model_call: Callable[..., Any] | None = None) -> dict[str, Any]:
    """``{"items", "notes", "incomplete"}`` of the application. ``incomplete`` holds the notes about code that was not read,
    so an item may be missing. Files are relative to the source; unchanged files are not sent again."""
    from guardrails.injection import quote_data

    prefix = f"{application['root']}/" if application["root"] else ""
    listed = [file for file in walk(source) if file.startswith(prefix) and PurePosixPath(file).suffix.lower() not in _NOT_SOURCE]
    incomplete = [f"Only the first {MAX_LISTED} of {len(listed)} source files were considered."] if len(listed) > MAX_LISTED else []
    listed = listed[:MAX_LISTED]
    if not listed:
        nothing = ["The application has no source files DIA may read."]
        return {"items": [], "notes": nothing, "incomplete": nothing}
    about = {"framework": application.get("framework") or "no known framework", "language": application.get("language") or "unknown language"}
    may_ask: list[bool] = []

    def key_of(question: str) -> str:
        return hashlib.sha256(f"{VERSION}\n{question}".encode()).hexdigest()

    def stored(question: str, read: Callable[[dict[str, Any]], Any]) -> Any:
        key = key_of(question)
        found = store.extract(project_id, key)
        if found is None:
            if not may_ask:
                require_model(project_id, model_call)
                may_ask.append(True)
            found = read(ask(question, model_call, max_tokens=8_000)[0])
            store.save_extract(project_id, key, found)
        return found

    def named(answer: dict[str, Any], key: str) -> list[Any]:
        if not isinstance(answer.get(key), list):       # never read as "none": it would be stored as such
            raise AnswerUnreadable
        return answer[key]

    known = set(listed)
    picked = stored(f"{_PICK.format(what=_WHAT[kind][0], limit=MAX_PICKED, **about)}\n\n{quote_data(chr(10).join(listed), 'source files')}",
                    lambda answer: [file for file in named(answer, "files") if isinstance(file, str) and file in known][:MAX_PICKED])
    texts = {file: text for file in sorted(set(picked)) if (text := read_clean(source, file)) and len(text) <= MAX_FILE_CHARS}
    if len(picked) == MAX_PICKED < len(listed):
        incomplete.append(f"Only the {MAX_PICKED} most likely of {len(listed)} source files were read.")
    if len(texts) < len(set(picked)):
        incomplete.append(f"{len(set(picked)) - len(texts)} file(s) were too large or could not be checked for secrets, so they were not read.")
    if not texts:
        return {"items": [], "incomplete": incomplete, "notes": [*incomplete, f"No file was found that would {_WHAT[kind][0].split(' (')[0].split(',')[0]}."]}

    def read_batch(batch: dict[str, str], splits: int = 0) -> list[dict[str, Any]]:
        lines = {file: text.splitlines() for file, text in batch.items()}
        shown = "\n\n".join(quote_data("\n".join(f"{number} {line}" for number, line in enumerate(rows, 1)), file) for file, rows in lines.items())

        def keep(answer: dict[str, Any]) -> dict[str, Any]:
            found = named(answer, "items")
            good = [checked for item in found if (checked := _checked(item, lines))]
            return {"items": good, "dropped": len(found) - len(good)}

        question = f"{_FIND.format(what=_WHAT[kind][1], **about)}\n\n{shown}"
        try:
            found = stored(question, keep)
        except AnswerUnreadable as exc:
            if len(batch) == 1 or splits == MAX_SPLITS:
                return [{"items": [], "dropped": 0, "failed": str(exc), "files": len(batch)}]
            store.save_extract(project_id, key_of(question), {"split": True})      # from now on the halves are asked at once
            found = {"split": True}
        except StackUnavailable as exc:
            return [{"items": [], "dropped": 0, "failed": str(exc), "files": len(batch)}]
        if not found.get("split"):
            return [found]
        files, half = list(batch), (len(batch) + 1) // 2
        return [result for part in (files[:half], files[half:]) for result in read_batch({file: batch[file] for file in part}, splits + 1)]

    batches = _batches(texts)
    with ThreadPoolExecutor(WORKERS) as pool:
        results = [result for part in pool.map(read_batch, batches) for result in part]
    failed = [result for result in results if result.get("failed")]
    if len(failed) == len(results):
        raise StackUnavailable(failed[0]["failed"])
    if failed:
        incomplete.append(f"{sum(result['files'] for result in failed)} file(s) could not be read this time: {failed[0]['failed']}")
    unique = {(item["method"], item["path"], item["file"], item["line"]): item for result in results for item in result["items"]}
    if dropped := sum(result["dropped"] for result in results):
        incomplete.append(f"{dropped} {'result was' if dropped == 1 else 'results were'} dropped, because the cited lines do not show the address.")
    if len(unique) > MAX_ITEMS:
        incomplete.append(f"Only the first {MAX_ITEMS} of {len(unique)} results were kept.")
    return {"items": sorted(unique.values(), key=lambda item: (item["file"], item["line"], item["path"], item["method"]))[:MAX_ITEMS],
            "notes": incomplete, "incomplete": incomplete}
