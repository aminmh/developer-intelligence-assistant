#!/usr/bin/env python3
"""Compare Developer Assistant's calls with Graphify's on one folder, for its maintainers.

    just graph-gaps <folder> [--language python] [--max 20] [--json report.json]
    just graph-gaps --verdict <id> dia_gap|graphify_wrong|by_design [note]
    just graph-gaps --samples [--only flask] [--accept]

Spec: .archcore/graph-gaps/graph-gaps.spec.md, part C. Graphify is a second opinion, not the truth: a share is "of Graphify's
calls", never accuracy, and calls that neither tool finds do not show here. Both tools run in containers without a
network, on a copy of the folder, so the code of a private project stays on this computer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
GRAPHIFY_VERSION = "0.9.139"
GRAPHIFY_IMAGE = f"dia-graph-gaps-graphify:{GRAPHIFY_VERSION}"
API_IMAGE = os.environ.get("DIA_API_IMAGE", "api-python-api:latest")
SAMPLES = ROOT / "scripts/graph-gaps.samples.json"
REVIEW = ROOT / "scripts/graph-gaps.review.json"
CACHE = Path(os.environ.get("DIA_GRAPH_GAPS_CACHE") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "dia-graph-gaps")
VERDICTS = ("dia_gap", "graphify_wrong", "by_design")
CALL_KINDS = ("method_call", "static_call", "function_call", "new")
SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "coverage", "__pycache__", ".venv", "graphify-out"}
# Languages whose files call each other are one group.
LANGUAGES = {"php": "php", "py": "python", "java": "java", "go": "go", "rb": "ruby", "rs": "rust", "cs": "csharp",
             "cpp": "cpp", "cc": "cpp", "hpp": "cpp", "c": "c", "h": "c",
             **dict.fromkeys(("js", "jsx", "mjs", "cjs", "ts", "tsx", "vue"), "javascript/typescript")}
CONSTRUCTORS = {"__construct", "__init__", "initialize", "constructor"}
TEST_DIRS = {"tests", "test", "spec", "__tests__", "__mocks__", "mocks", "e2e", "fixtures"}
TEST_FILE = re.compile(r"(Tests?\.(php|java|cs)|_test\.go|_test\.py|_spec\.rb|\.(spec|test|mock)\.[cm]?[jt]sx?)$|^test_[^/]*\.py$|^conftest\.py$")

EXPORT = r'''
import json, sys
from index.producer_pass import run_producers
from lsp.jobs import index_directory, languages_in
from index.llamaindex_layer import _flatten_call_values
root = "/project"
result, errors = run_producers(root), []
definitions, references = list(result.definitions), list(result.references)
for language in languages_in(root):
    export = index_directory(root, [language])
    if export["status"] == "unavailable":
        errors.append(f"{language}: {export['languages'][language].get('reason')}")
        continue
    definitions += export["definitions"]; references += export["references"]
keep = lambda row, names: {name: row.get(name) for name in names}
json.dump({"definitions": [keep(d, ("fqn", "file", "name", "owner")) for d in definitions],
           "references": [keep(r, ("kind", "file", "line", "to_fqn", "to_member")) for r in references],
           "chunks": [{"fq_symbol_name": c.get("fq_symbol_name") or c.get("class_fqn"), "file": c.get("file_path") or c.get("file"),
                       "name": c.get("method_name") or c.get("name"), "class": c.get("class") or c.get("class_fqn"),
                       "calls": _flatten_call_values(c.get("calls"))} for c in result.chunks],
           "languages": result.languages, "errors": errors}, open("/out/dia.json", "w"), default=str)
'''


class Stop(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"graph-gaps: {message}")


# ── running both tools ───────────────────────────────────────────────────────

def copy_source(folder: Path, target: Path) -> None:
    """The project's own files: what Git tracks or would add, else everything outside dependency folders. No links."""
    listed = subprocess.run(["git", "-C", str(folder), "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True)
    if listed.returncode == 0:
        names = [name for name in listed.stdout.decode("utf-8", "surrogateescape").split("\0") if name]
    else:
        names = [str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file()]
    for name in names:
        source = folder / name
        if SKIP_DIRS.intersection(Path(name).parts[:-1]) or source.is_symlink() or not source.is_file():
            continue
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target / name)


def _docker(*args: str, what: str) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(["docker", *args], capture_output=True, text=True)
    except FileNotFoundError:
        raise Stop("Docker is not installed or not on the PATH.") from None
    if done.returncode:
        raise Stop(f"{what} failed.\n{(done.stderr or done.stdout).strip()[-1500:]}")
    return done


def _isolated(*mounts: tuple[Path, str, str], own_user: bool = True) -> list[str]:
    volumes = [part for source, target, mode in mounts for part in ("--volume", f"{source}:{target}:{mode}")]
    user = ["--user", f"{os.getuid()}:{os.getgid()}", "--env", "HOME=/tmp"] if own_user else []
    return ["run", "--rm", "--network", "none", *user, *volumes]


def run_dia(source: Path, out: Path) -> dict:
    """The calls that this checkout's producers and language servers find, from the API image."""
    service = ROOT / "api/Python-Service"
    if subprocess.run(["docker", "image", "inspect", API_IMAGE], capture_output=True).returncode:
        raise Stop(f"The image {API_IMAGE} does not exist. Build it with `docker compose build python-api` in api/, or set DIA_API_IMAGE.")
    _docker(*_isolated((source, "/project", "ro"), (out, "/out", "rw"), (service / "app", "/dia", "ro"), (service / "php/src", "/opt/php-cli/src", "ro"),
                       (service / "node/ts-facts/src", "/opt/ts-facts/src", "ro"), own_user=False),   # the parsers are in the image user's home
            "--env", "PYTHONPATH=/dia", "--env", "TELEMETRY_SNAPSHOT_ROOT=/tmp/snapshots", "--env", "REPO_MAP_DIR=/tmp/maps", "--env", "LOG_DIR=/tmp/logs", "--tmpfs", "/app/data:mode=1777",
            "--workdir", "/tmp", "--entrypoint", "python", API_IMAGE, "-c", EXPORT, what="Developer Assistant's index")
    return json.loads((out / "dia.json").read_text())


def run_graphify(source: Path) -> dict:
    """Graphify's code graph. Its container has no network and gets no environment, so it can call no model."""
    how = f"It is built from scripts/graph-gaps.Dockerfile, which installs graphifyy=={GRAPHIFY_VERSION} from PyPI."
    if subprocess.run(["docker", "image", "inspect", GRAPHIFY_IMAGE], capture_output=True).returncode:
        print(f"Building {GRAPHIFY_IMAGE} once …", file=sys.stderr)
        _docker("build", "--quiet", "--build-arg", f"VERSION={GRAPHIFY_VERSION}", "--tag", GRAPHIFY_IMAGE, "--file",
                str(ROOT / "scripts/graph-gaps.Dockerfile"), str(ROOT / "scripts"), what=f"Building Graphify's image. {how} The build")
    version = _docker(*_isolated(), "--entrypoint", "python", GRAPHIFY_IMAGE, "-c", "from importlib.metadata import version; print(version('graphifyy'))",
                      what=f"Graphify. {how} It").stdout.strip()
    if version != GRAPHIFY_VERSION:
        raise Stop(f"Graphify {version} is installed, but {GRAPHIFY_VERSION} is pinned. Run `docker rmi {GRAPHIFY_IMAGE}` and try again. {how}")
    _docker(*_isolated((source, "/project", "rw")), "--workdir", "/project", GRAPHIFY_IMAGE, "update", ".", what="Graphify")
    found = source / "graphify-out/graph.json"
    if not found.is_file():
        raise Stop("Graphify wrote no graph.")
    return json.loads(found.read_text())


# ── one shape for both ───────────────────────────────────────────────────────

def language_of(path: str | None) -> str | None:
    return LANGUAGES.get(PurePosixPath(path or "").suffix.lower().lstrip("."))


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(TEST_DIRS.intersection(part.lower() for part in parts[:-1])) or bool(TEST_FILE.search(parts[-1])) or "mock" in parts[-1].lower()


def short(name: str) -> str:
    """A name without its namespace, class and arguments, in lower case: PHP ignores case."""
    return re.split(r"::|\.|\\|#", name.strip().lstrip(".").split("(")[0])[-1].lower()


def _pair(caller: str | None, callee: str | None) -> bool:
    return bool(caller and callee) and language_of(caller) is not None and language_of(caller) == language_of(callee)


def graphify_calls(graph: dict) -> dict[tuple[str, str, str], dict]:
    """(caller file, callee file, callee name) -> how Graphify found it. A constructor counts as its class."""
    nodes = {node["id"]: node for node in graph["nodes"]}
    links = graph.get("links") or graph.get("edges") or []
    owners = {link["target"]: nodes[link["source"]]["label"] for link in links if link["relation"] == "method" and link["source"] in nodes}
    found: dict[tuple[str, str, str], dict] = {}
    for link in links:
        if link["relation"] not in ("calls", "indirect_call") or link["source"] not in nodes or link["target"] not in nodes:
            continue
        source, target = nodes[link["source"]], nodes[link["target"]]
        if not _pair(source.get("source_file"), target.get("source_file")):
            continue
        name = short(target["label"])
        constructor = bool(target.get("_callable_class")) or name in CONSTRUCTORS
        if name in CONSTRUCTORS and link["target"] in owners:
            name = short(owners[link["target"]])
        line = str(link.get("source_location") or "").lstrip("L").split("-")[0]
        found.setdefault((source["source_file"], target["source_file"], name), {
            "line": int(line) if line.isdigit() else None, "confidence": link.get("confidence"), "by_name": link["relation"] == "indirect_call",
            "constructor": constructor, "outside": not source.get("_callable") and "." in source["label"]})
    return found


def dia_calls(export: dict) -> set[tuple[str, str, str]]:
    """The same three parts from Developer Assistant's symbol graph and from the calls of its code chunks."""
    clean = lambda path: str(path or "").removeprefix("/project/")  # noqa: E731
    defined: dict[str, dict] = {}
    for record in export["definitions"]:
        defined.setdefault(record["fqn"].lstrip("\\"), record)
    chunks = {chunk["fq_symbol_name"]: chunk for chunk in export["chunks"] if chunk.get("fq_symbol_name")}
    found = set()

    def add(caller: str, target: dict, owner: str | None) -> None:
        name = short(target.get("name") or "")
        name = short(owner or "") if name in CONSTRUCTORS else name
        if _pair(clean(caller), clean(target.get("file"))):
            found.add((clean(caller), clean(target["file"]), name))

    for ref in export["references"]:
        if ref["kind"] in CALL_KINDS and ref.get("to_fqn"):
            owner = ref["to_fqn"].lstrip("\\")
            target = defined.get(f"{owner}::{ref['to_member']}" if ref.get("to_member") else owner)
            if target:
                add(ref["file"], target, target.get("owner") or target["fqn"].split("::")[0])
    for chunk in export["chunks"]:
        for call in chunk.get("calls") or []:
            if call in chunks:
                add(chunk["file"], chunks[call], chunks[call].get("class"))
    return found


# ── comparing ────────────────────────────────────────────────────────────────

SHAPES = {"by_name": "callback passed by name", "constructor": "constructor", "outside": "call outside a function",
          "receiver": "call on a typed variable or property", "imported": "imported function", "same_file": "bare call in the same file", "other": "other"}


def shape_of(key: tuple[str, str, str], how: dict, text: str) -> str:
    name = re.escape(key[2])
    if how["by_name"]:
        return "by_name"
    if how["constructor"] or re.search(rf"\bnew\s+[\w\\.]*{name}\b", text, re.I):
        return "constructor"
    if how["outside"]:
        return "outside"
    if re.search(rf"(\.|->|::)\s*{name}\b", text, re.I):
        return "receiver"
    if re.search(rf"\b{name}\s*[(!<]", text, re.I):
        return "imported" if key[0] != key[1] else "same_file"
    return "other"


def call_id(project: str, key: tuple[str, str, str]) -> str:
    return hashlib.sha256("\0".join((project, *key)).encode()).hexdigest()[:10]


def _line(source: Path, file: str, number: int | None) -> str:
    try:
        return (source / file).read_text(errors="replace").splitlines()[(number or 0) - 1].strip()[:160] if number else ""
    except (OSError, IndexError):
        return ""


def compare(project: str, source: Path, graph: dict, export: dict, reviewed: dict[str, str]) -> dict:
    """Counts per language, and what only Graphify has, by shape. Calls from production code to a test are only suspects."""
    graphify, dia = graphify_calls(graph), dia_calls(export)
    languages = {}
    for language in sorted({language_of(key[0]) for key in [*graphify, *dia]}):
        theirs = {key for key in graphify if language_of(key[0]) == language}
        suspect = {key for key in theirs if not is_test(key[0]) and is_test(key[1])}
        theirs -= suspect
        ours = {key for key in dia if language_of(key[0]) == language}
        missing = []
        for key in sorted(theirs - ours):
            text = _line(source, key[0], graphify[key]["line"])
            missing.append({"id": call_id(project, key), "caller_file": key[0], "line": graphify[key]["line"], "callee_file": key[1], "name": key[2],
                            "shape": shape_of(key, graphify[key], text), "text": text, "confidence": graphify[key]["confidence"]})
        cross = lambda keys: sum(key[0] != key[1] for key in keys)  # noqa: E731
        languages[language] = {
            "graphify": len(theirs), "graphify_cross_file": cross(theirs), "both": len(theirs & ours), "both_cross_file": cross(theirs & ours),
            "dia_only": len(ours - theirs), "dia_only_cross_file": cross(ours - theirs), "graphify_only": len(missing),
            "share": round(len(theirs & ours) / len(theirs), 3) if theirs else None, "graphify_suspect": len(suspect),
            "reviewed": dict(Counter(reviewed[row["id"]] for row in missing if row["id"] in reviewed)),
            "missing": [row for row in missing if row["id"] not in reviewed], "both_ids": sorted(call_id(project, key) for key in theirs & ours),
            "all_missing": missing}
    unread = sorted(name for name, row in export["languages"].items() if row.get("files") and not row.get("chunked"))
    return {"project": project, "languages": languages, "language_not_read": unread, "errors": export.get("errors") or []}


def show(report: dict, most: int = 20, only: str | None = None) -> str:
    out = [f"language_not_read: {', '.join(report['language_not_read'])}"] if report["language_not_read"] else []
    out += [f"No language server: {error}" for error in report["errors"]]
    for language, row in report["languages"].items():
        if only and only not in language.split("/"):
            continue
        share = "no calls to compare" if row["share"] is None else f"{row['share']:.0%} of Graphify's calls that DIA has"
        out += ["", f"== {language}: {share}",
                f"   both {row['both']} ({row['both_cross_file']} between files) · Graphify only {row['graphify_only']} · DIA only {row['dia_only']} "
                f"({row['dia_only_cross_file']} between files) · suspect {row['graphify_suspect']}"
                + (f" · reviewed {', '.join(f'{name} {count}' for name, count in sorted(row['reviewed'].items()))}" if row["reviewed"] else "")]
        groups = Counter(item["shape"] for item in row["missing"])
        for shape, count in groups.most_common():
            out.append(f"\n   {SHAPES[shape]}: {count}")
            for item in [item for item in row["missing"] if item["shape"] == shape][:most]:
                out.append(f"     [{item['id']}] {item['caller_file']}:{item['line']} → {item['callee_file']} {item['name']}\n        {item['text']}")
    return "\n".join(out)


# ── verdicts ─────────────────────────────────────────────────────────────────

def _read(path: Path, default):
    return json.loads(path.read_text()) if path.is_file() else default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def _samples() -> dict:
    return _read(SAMPLES, {"projects": {}})


def review_file(project: str) -> Path:
    """Verdicts on the public samples are shared; those on any other project name its files, so they stay on this computer."""
    return REVIEW if project in _samples()["projects"] else CACHE / "review.json"


def verdicts(project: str) -> dict[str, str]:
    return {row["id"]: row["verdict"] for row in _read(review_file(project), []) if row["project"] == project}


def record_verdict(identity: str, verdict: str, note: str) -> dict:
    if verdict not in VERDICTS:
        raise Stop(f"A verdict is one of {', '.join(VERDICTS)}.")
    for file in sorted((CACHE / "reports").glob("*.json"), key=lambda path: -path.stat().st_mtime):
        report = json.loads(file.read_text())
        for language, row in report["languages"].items():
            for item in row["all_missing"]:
                if item["id"] == identity:
                    path = review_file(report["project"])
                    entry = {"id": identity, "project": report["project"], "commit": report.get("commit"), "language": language, "verdict": verdict,
                             "shape": item["shape"], "caller_file": item["caller_file"], "line": item["line"], "callee_file": item["callee_file"],
                             "name": item["name"], **({"note": note} if note else {}), "date": date.today().isoformat()}
                    rows = [old for old in _read(path, []) if old["id"] != identity]
                    _write(path, sorted([*rows, entry], key=lambda old: (old["project"], old["language"], old["caller_file"], old["line"] or 0, old["id"])))
                    return entry
    raise Stop(f"No call {identity} in the last reports. Run the comparison of its project first.")


# ── samples ──────────────────────────────────────────────────────────────────

COUNTS = ("graphify", "both", "graphify_only", "dia_only", "share")


def lost_calls(report: dict, accepted: dict) -> list[str]:
    """Calls that DIA had when the sample was accepted and that it has no more, by name."""
    lost = []
    for language, earlier in accepted.items():
        row = report["languages"].get(language)
        if row is None:
            lost.append(f"{language}: every call")
            continue
        had = set(earlier["both_ids"])
        lost += [f"{language}: {item['caller_file']}:{item['line']} → {item['callee_file']} {item['name']}" for item in row["all_missing"] if item["id"] in had]
    return lost


def fetch_sample(name: str, sample: dict) -> Path:
    folder = CACHE / "samples" / name
    if not (folder / ".git").is_dir():
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(folder), "init", "--quiet"], check=True)
    if subprocess.run(["git", "-C", str(folder), "cat-file", "-e", f"{sample['commit']}^{{commit}}"], capture_output=True).returncode:
        got = subprocess.run(["git", "-C", str(folder), "fetch", "--quiet", "--depth", "1", sample["url"], sample["commit"]])
        if got.returncode:
            raise Stop(f"{name} could not be downloaded from {sample['url']}.")
    subprocess.run(["git", "-C", str(folder), "checkout", "--quiet", "--force", sample["commit"]], check=True)
    return folder


def run_samples(only: str | None, accept: bool) -> int:
    data, failed = _samples(), False
    if only and only not in data["projects"]:
        raise Stop(f"No sample {only}. There are: {', '.join(data['projects'])}.")
    for name, sample in data["projects"].items():
        if only and name != only:
            continue
        report = analyse(fetch_sample(name, sample), name)
        report["languages"] = {language: row for language, row in report["languages"].items() if language in sample["languages"]}
        lost = lost_calls(report, sample.get("accepted") or {})
        if report["language_not_read"]:
            print(f"{name}: language_not_read: {', '.join(report['language_not_read'])}")
        for language, row in report["languages"].items():
            before = (sample.get("accepted") or {}).get(language, {}).get("both")
            print(f"{name} {language}: {row['both']} of {row['graphify']} ({row['share'] or 0:.0%})" + (f", accepted {before}" if before is not None else ""), flush=True)
        if accept:
            sample["accepted"] = {language: {**{key: row[key] for key in COUNTS}, "both_ids": row["both_ids"]} for language, row in report["languages"].items()}
            _write_samples(data)
        elif lost:
            failed = True
            print(f"  LOST {len(lost)} calls:", *lost[:50], sep="\n    ")
        elif not sample.get("accepted"):
            failed = True
            print("  Nothing is accepted yet. Read the report, then run it with --accept.")
    return 1 if failed else 0


def _write_samples(data: dict) -> None:
    """Indented, with the ids of one language on one line."""
    text = json.dumps(data, indent=1, ensure_ascii=False)
    text = re.sub(r'"both_ids": \[([^\]]*)\]', lambda match: '"both_ids": [' + re.sub(r"\s+", "", match.group(1)) + "]", text)
    SAMPLES.write_text(text + "\n")


# ── command ──────────────────────────────────────────────────────────────────

def analyse(folder: Path, project: str) -> dict:
    commit = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True)
    with tempfile.TemporaryDirectory(prefix="graph-gaps-") as temporary:
        source, out = Path(temporary, "project"), Path(temporary, "out")
        source.mkdir()
        out.mkdir()
        copy_source(folder, source)
        export = run_dia(source, out)
        report = compare(project, source, run_graphify(source), export, verdicts(project))
    report["commit"] = commit.stdout.strip() or None if commit.returncode == 0 else None
    _write(CACHE / "reports" / f"{re.sub(r'[^A-Za-z0-9._-]', '_', project)}.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="just graph-gaps", description="Compare Developer Assistant's calls with Graphify's.")
    parser.add_argument("folder", nargs="?", help="the project to compare")
    parser.add_argument("--language", help="show one language only")
    parser.add_argument("--max", type=int, default=20, help="calls shown per group (default 20)")
    parser.add_argument("--json", type=Path, help="also write the whole report to this file")
    parser.add_argument("--samples", action="store_true", help="compare the pinned public projects with their accepted counts")
    parser.add_argument("--only", help="with --samples: one project")
    parser.add_argument("--accept", action="store_true", help="with --samples: accept the counts of this run")
    parser.add_argument("--verdict", nargs="+", metavar=("ID", "VERDICT"), help="record what a person found about one call")
    args = parser.parse_args(argv)
    if args.verdict:
        if len(args.verdict) < 2:
            parser.error("--verdict needs an id and a verdict")
        entry = record_verdict(args.verdict[0], args.verdict[1], " ".join(args.verdict[2:]))
        print(f"{entry['verdict']}: {entry['caller_file']}:{entry['line']} → {entry['name']} ({review_file(entry['project'])})")
        return 0
    if args.samples:
        return run_samples(args.only, args.accept)
    if not args.folder:
        parser.error("name a folder, or use --samples or --verdict")
    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        raise Stop(f"{folder} is not a folder.")
    report = analyse(folder, folder.name)
    print(show(report, args.max, args.language))
    if args.json:
        _write(args.json, report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
