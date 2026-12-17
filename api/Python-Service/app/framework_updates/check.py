"""Framework release check: new releases of the frameworks the plugins support, and the upgrade notes that matter.

Decision: @.archcore/framework-version-up-to-date/framework-plugins-declare-verified-version-ranges.adr.md
(decision 6). Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rules 17, 19).

For every package a framework ``knowledge.yml`` lists, the newest stable release on Packagist (names with
``/`` and no ``@``) or npm (the rest) is compared with the newest release a committed fixture verifies
(``verified``) and with the verified range. For a newer release, the upgrade notes between the two, read
through the knowledge service, are kept when they name a value of the plugin's lists. The check reports;
it never edits a range or a knowledge file. Building a fixture at a new release is the developer watch's
job (``just framework-watch``), which reuses the lookup and the notes filter here.

Python 3.9 and the standard library at import time: the developer watch runs it on the host too.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Optional

FetchJson = Callable[[str], Any]
FetchText = Callable[[str], Optional[str]]

STABLE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
MAX_SECTIONS = 8
# The product asks with no upload, so the knowledge service's note about a missing installed copy says nothing.
SKIPPED_REASON = "The upload does not include the installed copy"
# Lists that say where to read, not what the plugin relies on: their values are not searched for.
NOT_SEARCHED = frozenset({"upgrade_note_packages", "doc_sources"})
_GITHUB = re.compile(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_BLOB = re.compile(r"^https://github\.com/([^/]+/[^/]+)/blob/([^/]+)/(.+)$")


# -- versions and registries -------------------------------------------------------------------------

def stable(text: str) -> Optional[tuple]:
    match = STABLE.match(text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def text_of(version: tuple) -> str:
    return ".".join(str(part) for part in version)


def registry_of(package: str) -> str:
    return "packagist" if "/" in package and not package.startswith("@") else "npm"


def _repository(url: Any) -> Optional[str]:
    match = _GITHUB.search(str(url or ""))
    return f"{match.group(1)}/{match.group(2)}" if match else None


def newest_stable(registry: str, package: str, fetch_json: FetchJson) -> tuple[str, Optional[str]]:
    """``(newest stable release, GitHub "owner/repo" or None)``; raises with the reason when the registry cannot say."""
    if registry == "packagist":
        data = fetch_json(f"https://repo.packagist.org/p2/{package}.json")
        rows = [(stable(row.get("version", "")), row) for row in (data.get("packages") or {}).get(package) or []]
        rows = [(version, row) for version, row in rows if version]
        if not rows:
            raise LookupError(f"packagist lists no stable release of {package}")
        version, row = max(rows, key=lambda item: item[0])
        source = row.get("source") if isinstance(row.get("source"), dict) else {}
        return text_of(version), _repository(source.get("url"))
    data = fetch_json(f"https://registry.npmjs.org/{package.replace('/', '%2F')}")
    versions = [version for version in map(stable, (data.get("versions") or {}).keys()) if version]
    if not versions:
        raise LookupError(f"npm lists no stable release of {package}")
    repository = data.get("repository")
    return text_of(max(versions)), _repository(repository.get("url") if isinstance(repository, dict) else repository)


def default_fetch_json(url: str) -> Any:
    import json
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "developer-assistant-framework-check"})
    with urllib.request.urlopen(request, timeout=30) as response:   # noqa: S310 — fixed registry hosts
        return json.load(response)


# -- what the plugins rely on --------------------------------------------------------------------------

def mentionable(value: Any) -> bool:
    """List values that read as names: a class, file, key or identifier, not an English word.

    Plain lowercase words (``update``, ``response``, ``attributes``) match ordinary prose in upgrade guides,
    so a value counts only with punctuation (``\\ / $ . _ @ -``) or an inner capital (``isGranted``).
    """
    return isinstance(value, str) and len(value) >= 4 and bool(re.search(r"[\\/$._@-]|.[A-Z]", value))


def searched_values(knowledge: Any) -> list[str]:
    """The values of a plugin's lists worth searching upgrade notes for."""
    skipped = NOT_SEARCHED | set(knowledge.package_names)
    return sorted({value for name in knowledge.lists if name not in NOT_SEARCHED
                   for value in knowledge.values(name) if mentionable(value) and value not in skipped})


def note_packages(knowledge: Any) -> list[str]:
    """The plugin's ``upgrade_note_packages`` list, else its own packages."""
    if "upgrade_note_packages" in knowledge.lists:
        return list(knowledge.values("upgrade_note_packages"))
    return list(knowledge.package_names)


def mentions(text: str, values: list[str]) -> list[str]:
    """Values a text names: whole names, and the last two segments of a class name (``Annotation\\Route``)."""
    found = []
    for value in values:
        needles = {value}
        if "\\" in value.strip("\\"):
            needles.add("\\".join(value.strip("\\").split("\\")[-2:]))
        if any(re.search(rf"(?<![\w\\]){re.escape(needle)}(?![\w])", text) for needle in needles):
            found.append(value)
    return found


# -- upgrade notes ------------------------------------------------------------------------------------

def default_fetch_text(url: str) -> Optional[str]:
    from knowledge.http import Fetcher

    body = Fetcher().get(url, accept="text/plain")
    return None if body is None else body.decode("utf-8", errors="replace")


def full_text(excerpt: dict, fetch_text: FetchText, documents: dict) -> str:
    """An excerpt's whole section. The knowledge service caps excerpts for a model's context, so a mention late
    in a long changelog section is cut off; the cited document is fetched once and split the same way."""
    text = excerpt.get("text") or ""
    match = _BLOB.match(excerpt.get("path_or_url") or "")
    if not excerpt.get("truncated") or not match:
        return text
    repository, ref, path = match.groups()
    raw = f"https://raw.githubusercontent.com/{repository}/{ref}/{path}"
    if raw not in documents:
        try:
            documents[raw] = fetch_text(raw)
        except Exception:  # noqa: BLE001 — the capped excerpt still counts
            documents[raw] = None
    if not documents[raw]:
        return text
    from knowledge.providers.vendor import sections

    for section in sections(path, documents[raw]):
        if section.line == excerpt.get("line"):
            return f"{section.heading}\n\n{section.text}"
    return text


def upgrade_notes(values: list[str], packages: list[str], lookup_package: Callable[[str], dict],
                  fetch_text: Optional[FetchText] = None) -> dict:
    """Upgrade-note sections of ``packages`` (``lookup_package`` gives the knowledge service's answer for one)
    that name one of ``values``; lookups that fail become reasons."""
    fetch_text = fetch_text or default_fetch_text
    sections, reasons, read, documents = [], [], 0, {}
    for package in packages:
        try:
            found = lookup_package(package)
        except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
            reasons.append(f"{package}: knowledge lookup failed: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        reasons += [f"{package}: {reason}" for reason in found.get("reasons") or [] if not str(reason).startswith(SKIPPED_REASON)]
        for excerpt in found.get("excerpts") or []:
            read += 1
            named = mentions(full_text(excerpt, fetch_text, documents), values)
            if named:
                url, line = excerpt.get("path_or_url") or "", excerpt.get("line")
                sections.append({"package": package, "section": excerpt.get("section") or "", "mentions": named,
                                 "citation": f"{url}#L{line}" if line and url.startswith("http") else url,
                                 "version_or_ref": excerpt.get("version_or_ref") or ""})
    return {"sections": sections[:MAX_SECTIONS], "omitted": max(0, len(sections) - MAX_SECTIONS),
            "excerpts_read": read, "reasons": reasons}


def _empty_zip() -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    zipfile.ZipFile(buffer, "w").close()
    return buffer.getvalue()


def _record(package: str, version: str, repository: Optional[str]) -> Any:
    from agent.core.records import PackageRecord

    composer = registry_of(package) == "packagist"
    return PackageRecord(ecosystem="composer" if composer else "npm", name=package, version=version, tag=f"v{version}"
                         if composer else version, lockfile="composer.lock" if composer else "package-lock.json",
                         path=f"vendor/{package}" if composer else f"node_modules/{package}", repository=repository)


def knowledge_lookup(package: str, verified: str, target: str, repository: Optional[str], sources: list) -> dict:
    """The knowledge service's upgrade notes for ``package`` from ``verified`` to ``target`` (remote sources)."""
    from knowledge.service import lookup

    return lookup(_empty_zip(), package, target_version=target, remote_allowed=True,
                  packages=lambda archive: ([_record(package, verified, repository)], []),
                  sources=lambda archive: [source for source in sources if source.package == package])


# -- the check -----------------------------------------------------------------------------------------

def run_check(registry: Any = None, fetch_json: Optional[FetchJson] = None,
              lookup: Optional[Callable[..., dict]] = None, fetch_text: Optional[FetchText] = None) -> dict:
    """One report: a row per declared package, and for each framework with a newer release its upgrade notes.

    Row ``status``: ``verified`` (the newest release is the verified one), ``newer`` (inside the range, not yet
    verified), ``outside_range``, ``no_verified_release`` (the plugin verifies no line yet) or ``not_checked``
    (the registry did not answer; never reported as current).
    """
    from datetime import datetime, timezone

    from agent.core.capability import Capability

    if registry is None:
        from agent import default_registry

        registry = default_registry()
    fetch_json = fetch_json or default_fetch_json
    lookup = lookup or knowledge_lookup
    rows, frameworks = [], []
    for name, plugin in sorted(registry.frameworks.items()):
        knowledge = registry.knowledge(name)
        if knowledge is None:
            continue
        verified = next((package.verified for package in knowledge.packages if package.verified), None)
        newest_of_framework = None
        for package in knowledge.packages:
            row = {"framework": name, "package": package.name, "registry": registry_of(package.name),
                   "supported": package.text, "verified": verified, "newest": None, "status": "not_checked",
                   "reason": None}
            try:
                row["newest"], _repository = newest_stable(row["registry"], package.name, fetch_json)
            except Exception as exc:  # noqa: BLE001 — HTTP errors, rate limits, bad JSON: "not checked"
                row["reason"] = f"{row['registry']} lookup failed: {type(exc).__name__}: {str(exc)[:200]}"
                rows.append(row)
                continue
            in_range = package.supported is not None and package.supported.contains(row["newest"])
            if verified is None:
                row["status"] = "no_verified_release"
            elif not in_range:
                row["status"] = "outside_range"
            elif stable(row["newest"]) > stable(verified):
                row["status"] = "newer"
            else:
                row["status"] = "verified"
            if row["status"] in ("newer", "outside_range") and (newest_of_framework is None
                                                                or stable(row["newest"]) > stable(newest_of_framework)):
                newest_of_framework = row["newest"]
            rows.append(row)
        if newest_of_framework and verified:
            try:
                sources = list(plugin.provide(Capability.DOC_SOURCES, None) or []) if hasattr(plugin, "provide") else []
            except Exception:  # noqa: BLE001 — no guides only means fewer notes
                sources = []
            repositories: dict = {}

            def lookup_package(package: str, _verified=verified, _target=newest_of_framework, _sources=sources) -> dict:
                if package not in repositories:
                    try:
                        repositories[package] = newest_stable(registry_of(package), package, fetch_json)[1]
                    except Exception:  # noqa: BLE001 — without a repository only guides can answer
                        repositories[package] = None
                return lookup(package, _verified, _target, repositories[package], _sources)

            notes = upgrade_notes(searched_values(knowledge), note_packages(knowledge), lookup_package, fetch_text)
            frameworks.append({"framework": name, "from": verified, "to": newest_of_framework, "notes": notes})
    return {"schema": "framework-check-1", "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "packages": rows, "frameworks": frameworks}
