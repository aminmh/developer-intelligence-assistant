"""The model's decision about a repository's applications, and the check every decision passes before it is used."""

from __future__ import annotations

import json
from typing import Any, Callable, Iterable

from projects.stack.evidence import Evidence
from projects.stack.model import StackUnavailable, ask

VERSION = 1                       # raise when the question changes, so stored decisions are asked again
ROLES = ("frontend", "backend", "both")
MAX_APPLICATIONS = 20
ATTEMPTS = 2

_TASK = """List every application in this repository that a user or another program runs: front ends and HTTP back ends.
A library, a package shared by applications, an example, a test project and a build tool are not applications.

For each application give:
- "root": its folder, relative to the repository, or "" for the repository itself. This is the folder of its manifest or its
  start script, not a source folder inside it. When applications share one manifest, it is the folder of each application.
- "role": "frontend" when it shows screens and sends requests, "backend" when it answers HTTP requests, "both" when one
  framework does both here. Judge by the files that are here, never by what the framework could also do.
- "language" and "framework": in your own words; "framework" may be null.
- "routes_reader": the parser for the HTTP routes it answers. Exactly one of {routes}, or null. Null for a front end.
- "requests_reader": the parser for its screens and requests. Exactly one of {requests}, or null. Null for a back end.
- "confidence": 0 to 1.
- "evidence": the files that show it, at most 5, by their full path. A folder may be named beside a file.
- "reason": one short sentence.

Each parser reads one framework only, the one it is named after. When the application uses another framework, however
similar, the parser is null. The two lists differ: copy a name only from the list of its own field.
A back end in one framework and a front end in another, in the same folder, are two entries with the same root.
Return {{"applications": [...]}}. Return an empty list when there is no application."""


class InvalidDecision(ValueError):
    """The decision names something that is not there; the message says what."""


def _text(value: Any, limit: int) -> str | None:
    text = " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) else ""
    return text or None


def check(applications: Any, *, folders: Iterable[str], files: Iterable[str] | None, route_readers: Iterable[str],
          request_readers: Iterable[str]) -> list[dict[str, Any]]:
    """The applications in stored form. ``files`` is None for an operator's choice, which cites none."""
    if not isinstance(applications, list) or len(applications) > MAX_APPLICATIONS:
        raise InvalidDecision(f"\"applications\" must be a list of at most {MAX_APPLICATIONS} entries.")
    folders, seen, result = set(folders), set(), []
    readers = {"routes_reader": set(route_readers), "requests_reader": set(request_readers)}
    for item in applications:
        if not isinstance(item, dict) or not isinstance(item.get("root"), str):
            raise InvalidDecision("Each application needs a \"root\" folder.")
        root = item["root"].strip().removeprefix("./").strip("/")
        root = "" if root == "." else root
        if root not in folders:
            raise InvalidDecision(f"There is no folder {root!r}.")
        role = item.get("role")
        if role not in ROLES:
            raise InvalidDecision(f"The role of {root or 'the repository'} must be one of {', '.join(ROLES)}.")
        for name, serves in (("routes_reader", "backend"), ("requests_reader", "frontend")):
            if item.get(name) is None:
                continue
            if not isinstance(item[name], str) or item[name] not in readers[name]:
                raise InvalidDecision(f"{item[name]!r} is not a {name}.")
            if role not in (serves, "both"):
                raise InvalidDecision(f"A {role} has no {name}.")
        parts = {"frontend", "backend"} if role == "both" else {role}
        if any((root, part) in seen for part in parts):
            raise InvalidDecision(f"{root or 'The repository'} is listed twice for the same role.")
        seen |= {(root, part) for part in parts}
        entry = {"root": root, "role": role, "language": _text(item.get("language"), 40), "framework": _text(item.get("framework"), 60),
                 "routes_reader": item.get("routes_reader"), "requests_reader": item.get("requests_reader"),
                 "reason": _text(item.get("reason"), 300)}
        if files is not None:
            cited = item.get("evidence")
            if not isinstance(cited, list) or not cited or not all(isinstance(file, str) for file in cited):
                raise InvalidDecision(f"Name the files that show the application in {root or 'the repository'}.")
            known, cited = set(files), [file.removeprefix("./").rstrip("/") for file in cited]
            missing = [path for path in cited if path not in known and path not in folders]
            if missing:
                raise InvalidDecision(f"There is no file {missing[0]!r}.")
            if not known.intersection(cited):
                raise InvalidDecision(f"Name at least one file, not only folders, for the application in {root or 'the repository'}.")
            confidence = item.get("confidence")
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
                raise InvalidDecision("\"confidence\" must be a number from 0 to 1.")
            entry |= {"evidence": cited[:5], "confidence": round(float(confidence), 2)}
        result.append(entry)
    return sorted(result, key=lambda item: (item["root"], item["role"]))


def decide(evidence: Evidence, *, route_readers: Iterable[str], request_readers: Iterable[str],
           model_call: Callable[..., Any] | None = None) -> tuple[list[dict[str, Any]], str]:
    """The checked applications and the model that named them. A refused answer is asked again once, with the reason."""
    from guardrails.injection import quote_data

    names = {"routes": json.dumps(list(route_readers)), "requests": json.dumps(list(request_readers))}
    prompt = f"{_TASK.format(**names)}\n\n{evidence.text}"
    problem = ""
    for _attempt in range(ATTEMPTS):
        answer, text, model = ask(prompt + problem, model_call)
        try:
            return check(answer.get("applications"), folders=evidence.folders, files=evidence.files, route_readers=route_readers,
                         request_readers=request_readers), model
        except InvalidDecision as exc:
            problem = "\n\n".join(["", quote_data(text[:6_000], "your previous answer"), quote_data(str(exc)[:500], "why it was refused"),
                                   "Correct that and return the complete answer again."])
    raise StackUnavailable("The external model named folders, files or readers that do not exist, so its answer was refused. "
                           "An operator can choose the stack under Linked repositories.")
