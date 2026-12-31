"""Index-time symbol driver: a language server feeds the symbol graph.

Decision: @.archcore/agent-tools/language-servers-feed-the-symbol-graph-at-index-time.adr.md.
Contract: external-analyzer spec clauses 32-37 and failure clause 8.

`index_workspace` walks one extracted revision, asks the language server for each
file's `documentSymbol`, then for each definition's `references` (and, for classes
and interfaces, `implementation`), and returns the inspector export shape the
symbol graph already loads (`definitions`, `references`; see
`code_quality/scip_index.convert`) with origin ``lsp``.

Call edges come from each reference and the method or function that encloses it,
as the SCIP conversion does, because not every server offers call hierarchy
(phpactor 2025.12 does not). A call or ``new`` outside every method and function (a route
file, a config file, a Pest test) has the file as its caller, ``file:<path>``. Other
references there (imports, class names, constants) have no source node and are dropped.

Isolation: the server runs with its own empty HOME and XDG directories, so neither
the operator's nor the project's configuration is loaded (phpactor reads a
project's `.phpactor.json` only for trusted folders, and trust lives in XDG data),
and the adapter's settings turn off every feature that runs project code. The
caller provides the no-network boundary (the analyzer worker).

Never raises: failures come back as ``status: unavailable`` with a reason.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from lsp.client import LspClient, LspConnectionError, LspTimeoutError
from lsp.file_symbols import FILE_CALL_KINDS, file_symbol

ORIGIN = "lsp"

# LSP SymbolKind → graph kind.
_CLASS_KINDS = {5: "class", 10: "enum", 11: "interface", 23: "class"}
_MEMBER_KINDS = {6: "method", 9: "method", 7: "property", 8: "property", 14: "class_const", 22: "class_const"}
_FUNCTION_KIND = 12
_TOP_CONST_KIND = 14
_SCOPE_KINDS = {"method", "function"}
_DEFAULT_SKIP_DIRS = frozenset({"vendor", "node_modules", ".git", ".svn", ".hg", ".idea", ".vscode"})


_MIB = 1024 ** 2
# The API container's memory with one server, and what each more needs (staged-indexing spec, constraints).
_ONE_SERVER_MEMORY, _SERVER_MEMORY = 1536 * _MIB, 450 * _MIB
_MOST_SERVERS = 3  # more are not faster (config/lsps.yml)


def auto_servers(limit_file: str = "/sys/fs/cgroup/memory.max") -> int:
    """How many language servers this container has room for; 1 when it has no memory limit to go by."""
    try:
        spare = int(Path(limit_file).read_text().strip()) - _ONE_SERVER_MEMORY
    except (OSError, ValueError):
        return 1
    return max(1, min(_MOST_SERVERS, (os.cpu_count() or 2) // 2, 1 + spare // _SERVER_MEMORY))


@dataclass(frozen=True)
class IndexLimits:
    request_timeout: float = 1.0
    # A `references` request that exceeds request_timeout is retried after all others with this longer
    # timeout, while run time remains (spec clause 37a); 0 or not above request_timeout turns retries off.
    retry_timeout: float = 0.0
    # Share of the references time held back for those retries while any are waiting, at most what they
    # need (one retry_timeout per waiting definition per server). Without it the first pass of a large
    # project uses the whole run and no retry ever starts (skiplanner, 2026-12-07: 110-420 lost).
    retry_share: float = 0.25
    # Language-server processes sharing the references queue (spec clause 37b): as many as the host's memory
    # allows, 1 within the 8 GB budget.
    servers: int = 1
    run_timeout: float = 900.0
    prepare_timeout: float = 300.0
    max_files: int = 5000
    max_definitions: int = 20000
    max_references: int = 100000
    skip_reference_names: frozenset = frozenset()
    # Requests in a row without an answer after which the server counts as failed; 0 never gives up on it.
    max_failures: int = 0

    @classmethod
    def from_config(cls, cfg: Dict[str, Any]) -> "IndexLimits":
        def num(key: str, default: float) -> float:
            try:
                return float(cfg.get(key, default))
            except (TypeError, ValueError):
                return default

        return cls(
            request_timeout=num("request_timeout", cls.request_timeout),
            retry_timeout=num("retry_timeout", cls.retry_timeout),
            retry_share=min(0.9, max(0.0, num("retry_share", cls.retry_share))),
            servers=auto_servers() if cfg.get("servers") == "auto" else max(1, int(num("servers", cls.servers))),
            run_timeout=num("run_timeout", cls.run_timeout),
            prepare_timeout=num("prepare_timeout", cls.prepare_timeout),
            max_files=int(num("max_files", cls.max_files)),
            max_definitions=int(num("max_definitions", cls.max_definitions)),
            max_references=int(num("max_references", cls.max_references)),
            skip_reference_names=frozenset(str(n) for n in cfg.get("skip_reference_names") or []),
            max_failures=int(num("max_failures", cls.max_failures)),
        )


@dataclass
class _Symbol:
    kind: str           # graph kind
    name: str           # graph name
    fqn: str
    owner: Optional[str]
    file: str           # path relative to the revision root
    line: int           # 1-based selection line
    character: int      # 0-based selection column
    start: int          # 1-based first line of the full range
    end: int            # 1-based last line of the full range


MIN_RUN_SECONDS = 30.0  # with less time left, a run that was stopped is not continued


@dataclass
class _Run:
    root: Path
    limits: IndexLimits
    deadline: float
    stats: Dict[str, Any] = field(default_factory=lambda: {
        "files": 0, "definitions": 0, "reference_requests": 0, "implementation_requests": 0,
        "request_timeouts": 0, "request_errors": 0, "skipped_by_name": 0, "outside_root": 0,
        "unscoped": 0, "name_mismatch": 0, "short_timeouts": 0, "retried": 0, "retry_recovered": 0,
        "definition_requests": 0, "call_site_edges": 0,
    })
    retry: List["_Symbol"] = field(default_factory=list)
    lock: Any = field(default_factory=threading.Lock)
    queried: Set[str] = field(default_factory=set)  # definition keys answered (or skipped by name) this run
    slow: Set[str] = field(default_factory=set)     # definition keys that timed out in this run or an earlier one
    window: float = 0.0  # seconds left when reference collection started
    servers: int = 1
    lines: Dict[str, List[str]] = field(default_factory=dict)
    # Told how many definitions are answered and how many there are; False asks the run to stop.
    control: Optional[Callable[[int, int], bool]] = None
    stopped: bool = False
    failures: int = 0          # requests in a row without an answer
    failed: bool = False       # the server gave no answer for too long (IndexLimits.max_failures)
    symbols_cut: bool = False  # the run ended before every file's symbols were read
    cut_files: Set[str] = field(default_factory=set)  # changed files whose use sites were not all looked up
    total: int = 0             # definitions of the revision
    reused: int = 0            # those answered by an earlier run

    def token(self, relpath: str, rng: Dict[str, Any]) -> str:
        """Source text at a single-line LSP range ('' when the range spans lines)."""
        if relpath not in self.lines:
            self.lines[relpath] = (self.root / relpath).read_text(encoding="utf-8", errors="replace").splitlines()
        start, end = rng.get("start") or {}, rng.get("end") or {}
        row = int(start.get("line", -1))
        if row != int(end.get("line", -2)) or not 0 <= row < len(self.lines[relpath]):
            return ""
        return self.lines[relpath][row][int(start.get("character", 0)):int(end.get("character", 0))]
    reasons: List[str] = field(default_factory=list)

    def out_of_time(self) -> bool:
        """The run must end: its time is over, or ``control`` asked for it. Checked before every request."""
        if self.control is not None and not self.stopped:
            self.stopped = not self.control(min(self.total, self.reused + len(self.queried)), self.total)
        return self.stopped or self.failed or time.monotonic() >= self.deadline

    def heard(self, answered: bool) -> None:
        """Count requests in a row that the server did not answer."""
        self.failures = 0 if answered else self.failures + 1
        if 0 < self.limits.max_failures <= self.failures:
            self.failed = True

    def retry_reserve(self) -> float:
        """Seconds before the deadline kept for the waiting retries."""
        if not self.retry:
            return 0.0
        rounds = -(-len(self.retry) // max(1, self.servers))
        return min(self.limits.retry_share * self.window, rounds * self.limits.retry_timeout)

    def first_pass_over(self) -> bool:
        return time.monotonic() >= self.deadline - self.retry_reserve()

    def limit(self, reason: str) -> None:
        if self.stopped and reason == "run_timeout":
            reason = "stopped"
        if reason not in self.reasons:
            self.reasons.append(reason)


def source_files(root: Path, extensions: Iterable[str], max_files: int,
                 skip_dirs: frozenset = _DEFAULT_SKIP_DIRS) -> Tuple[List[Path], bool]:
    """Sorted source files under root, skipping dependency trees; (files, truncated)."""
    wanted = {e.lower() for e in extensions}
    skip = {d.lower() for d in skip_dirs}
    found: List[Path] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in skip)
        for name in sorted(filenames):
            path = Path(directory, name)
            if path.suffix.lower() in wanted and not path.is_symlink():
                found.append(path)
    found.sort()
    return found[:max_files], len(found) > max_files


def isolated_env(home: str) -> Dict[str, str]:
    """Minimal environment: no inherited secrets, own HOME and XDG directories."""
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": home, "LANG": "C.UTF-8"}
    for var, sub in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
        path = os.path.join(home, sub)
        os.makedirs(path, exist_ok=True)
        env[var] = path
    return env


def _line(position: Dict[str, Any]) -> int:
    return int(position.get("line", 0)) + 1


_ANONYMOUS = "class@anonymous"  # phrost's name for every PHP class without one: not a name the graph can hold


def _symbols_of(items: List[Dict[str, Any]], adapter: Any, relpath: str, namespace: str,
                owner: Optional[str] = None, lines: Optional[List[str]] = None) -> List[_Symbol]:
    """Flatten hierarchical DocumentSymbols into graph symbols with qualified names."""
    found: List[_Symbol] = []
    refine = getattr(adapter, "declaration_kind", None)
    for item in items or []:
        kind_id = int(item.get("kind") or 0)
        full = item.get("range") or (item.get("location") or {}).get("range") or {}
        selection = item.get("selectionRange") or full
        if not full or not selection:
            continue
        raw_name = str(item.get("name") or "")
        if raw_name.startswith(_ANONYMOUS):
            continue  # with its members; a use inside it belongs to the function around it
        start = selection.get("start") or {}
        common = dict(file=relpath, line=_line(start), character=int(start.get("character", 0)),
                      start=_line(full.get("start") or {}), end=_line(full.get("end") or {}))
        children_owner = owner
        if owner is None and kind_id in _CLASS_KINDS:
            fqn = adapter.qualify(namespace, raw_name)
            kind = _CLASS_KINDS[kind_id]
            row = common["line"] - 1
            if refine and lines is not None and 0 <= row < len(lines):
                kind = refine(kind, lines[row], raw_name) or kind  # e.g. a PHP trait reported as a class
            found.append(_Symbol(kind=kind, name=raw_name, fqn=fqn, owner=None, **common))
            children_owner = fqn
        elif owner is None and kind_id == _FUNCTION_KIND:
            fqn = adapter.qualify(namespace, raw_name)
            found.append(_Symbol(kind="function", name=fqn, fqn=fqn, owner=None, **common))
        elif owner is None and kind_id == _TOP_CONST_KIND:
            fqn = adapter.qualify(namespace, raw_name)
            found.append(_Symbol(kind="const", name=raw_name, fqn=fqn, owner=None, **common))
        elif owner is not None and kind_id in _MEMBER_KINDS:
            kind = _MEMBER_KINDS[kind_id]
            name = "__construct" if kind_id == 9 else adapter.member_name(kind, raw_name)
            found.append(_Symbol(kind=kind, name=name, fqn=f"{owner}::{name}", owner=owner, **common))
        found.extend(_symbols_of(item.get("children") or [], adapter, relpath, namespace, children_owner, lines))
    return found


def _definition(symbol: _Symbol) -> Dict[str, Any]:
    record = {"kind": symbol.kind, "name": symbol.name, "fqn": symbol.fqn, "file": symbol.file,
              "line": symbol.line, "end_line": symbol.end, "origin": ORIGIN}
    if symbol.owner:
        record["owner"] = symbol.owner
    return record


def _reference(target: _Symbol, scope: Optional[_Symbol], file: str, line: int) -> Optional[Dict[str, Any]]:
    if target.kind == "method" and target.name == "__construct":
        kind, to_fqn, member = "new", target.owner, None
    elif target.kind == "method":
        kind, to_fqn, member = "method_call", target.owner, target.name
    elif target.kind == "class_const":
        kind, to_fqn, member = "class_const", target.owner, target.name
    elif target.kind == "property":
        kind, to_fqn, member = "property_fetch", target.owner, target.name
    elif target.kind == "function":
        kind, to_fqn, member = "function_call", target.fqn, None
    elif target.kind in ("class", "interface", "enum", "trait", "const"):
        kind, to_fqn, member = "class_reference", target.fqn, None
    else:
        return None
    if scope is None and kind not in FILE_CALL_KINDS:
        return None
    return {"scope": scope.fqn if scope else file_symbol(file), "kind": kind, "to_fqn": to_fqn, "to_member": member,
            "file": file, "line": line, "origin": ORIGIN}


def _is_import(run: _Run, file: str, line: int) -> bool:
    """True for a line of `use` statements: it names a class or function without calling it."""
    lines = run.lines.get(file) or []
    return 0 < line <= len(lines) and lines[line - 1].lstrip().startswith("use ")


def _names_target(token: str, target: _Symbol) -> bool:
    """True when the use site spells the target itself.

    Deep reference search also returns uses of subclasses and of classes that use
    a trait (phpactor: `OrderItem::create()` for the `HasUlid` trait); those name
    another symbol and are dropped.
    """
    token = token.lstrip("\\$").rsplit("\\", 1)[-1]
    if target.kind == "method" and target.name == "__construct":
        owner = (target.owner or "").rsplit("\\", 1)[-1]
        return token in ("__construct", owner, "parent", "self", "static")
    return token == target.name.lstrip("$").rsplit("\\", 1)[-1]


def _relative(uri: str, root: Path) -> Optional[str]:
    if not uri.startswith("file://"):
        return None
    try:
        from urllib.parse import unquote

        path = Path(unquote(uri[len("file://"):])).resolve()
        return path.relative_to(root).as_posix()
    except (ValueError, OSError):
        return None


def _enclosing(scopes: List[_Symbol], line: int) -> Optional[_Symbol]:
    inside = [s for s in scopes if s.start <= line <= s.end]
    return min(inside, key=lambda s: s.end - s.start) if inside else None


def _prepare(adapter: Any, argv: List[str], settings: Dict[str, Any], root: Path,
             env: Dict[str, str], timeout: float, ended: Callable[[], bool] = lambda: False) -> Optional[str]:
    """Run the adapter's prepare command until it is done or the run has ``ended``; returns an error text or None."""
    command = adapter.prepare_argv(argv, settings) if hasattr(adapter, "prepare_argv") else None
    if not command:
        return None
    try:
        proc = subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return f"prepare step could not start: {exc}"
    deadline = time.monotonic() + timeout
    with proc:
        while True:
            try:
                output, errors = proc.communicate(timeout=1)
                break
            except subprocess.TimeoutExpired:
                late = time.monotonic() >= deadline
                if late or ended():
                    proc.kill()
                    return f"prepare step timed out after {timeout:g}s" if late else "The run ended in its prepare step."
    if proc.returncode != 0:
        return f"prepare step exited {proc.returncode}: {(errors or output).strip()[:300]}"
    return None


def _wait_until_ready(client: Any, adapter: Any, path: Path, run: _Run) -> None:
    """Wait while the server refuses to answer because it still reads the project (the adapter's ``busy_message``)."""
    busy = getattr(adapter, "busy_message", None)
    if not busy:
        return
    client.open_document(path.as_uri(), path.read_text(encoding="utf-8", errors="replace"))
    give_up = time.monotonic() + run.limits.prepare_timeout
    try:
        while not run.out_of_time() and time.monotonic() < give_up:
            try:
                client.document_symbols(path.as_uri(), timeout=5.0)
                return
            except LspTimeoutError:
                continue
            except LspConnectionError as exc:
                if busy not in str(exc):
                    return
            time.sleep(0.1)
    finally:
        client.close_document(path.as_uri())


def index_workspace(
    root: str,
    adapter: Any,
    server_argv: List[str],
    language_id: str,
    limits: Optional[IndexLimits] = None,
    client_factory: Any = LspClient,
    previous: Optional[Dict[str, Any]] = None,
    spent: float = 0.0,
    control: Optional[Callable[[int, int], bool]] = None,
) -> Dict[str, Any]:
    """Index one extracted revision with a language server. Never raises.

    ``spent`` seconds of the run time are already used by earlier runs on this revision. ``control`` can stop
    the run; what it found until then is returned, and the next run continues from its ``reuse`` state.

    ``server_argv`` is the full server command (interpreter, binary, args). ``previous`` is
    an earlier run's ``reuse`` state: its answers for unchanged files are kept, and only the
    changed set and the definitions no run asked yet are queried (clauses 37d-37g).
    Returns ``{name, origin, language, status, reason?, definitions, references,
    truncated, stats, limits_reached, reuse}`` where status is complete, partial or unavailable;
    ``reuse`` is the state the next run builds on (``lsp.export_store``).
    """
    limits = limits or IndexLimits()
    limits = replace(limits, run_timeout=max(0.0, limits.run_timeout - spent))
    root_path = Path(root).resolve()
    result: Dict[str, Any] = {"name": "lsp", "origin": ORIGIN, "language": language_id, "status": "unavailable",
                              "definitions": [], "references": [], "truncated": False, "stats": {},
                              "limits_reached": [], "max_references": limits.max_references}
    if spent and limits.run_timeout < MIN_RUN_SECONDS:
        # Preparing the server would use all of it.
        result.update(status="partial", truncated=True, limits_reached=["run_timeout"])
        return result
    if not root_path.is_dir():
        result["reason"] = "Revision root is not a directory."
        return result
    if not hasattr(adapter, "index_settings"):
        result["reason"] = f"The {language_id} adapter does not support indexing."
        return result

    home = tempfile.mkdtemp(prefix=f"lsp-index-{language_id}-")
    client = None
    started = time.monotonic()
    run = _Run(root=root_path, limits=limits, deadline=started + limits.run_timeout, control=control)
    try:
        env = isolated_env(home)
        settings = adapter.index_settings()
        files, files_truncated = source_files(root_path, getattr(adapter, "extensions", []), limits.max_files)
        if files_truncated:
            run.limit("max_files")
        if not files:
            result.update(status="complete", reason="No source files for this language.")
            return result

        error = _prepare(adapter, server_argv, settings, root_path, env, limits.prepare_timeout, run.out_of_time)
        if error:
            result["reason"] = error
            return result
        prepared = time.monotonic()

        client = client_factory(
            binary=server_argv[0], args=server_argv[1:], language_id=language_id,
            timeout=max(limits.request_timeout, 5.0), root_uri=root_path.as_uri(),
            initialization_options=settings, env=env, cwd=str(root_path),
        )
        try:
            client.start()
        except (LspConnectionError, OSError) as exc:
            result["reason"] = f"Language server could not start: {exc}"[:300]
            return result
        if not client.supports("documentSymbol") or not client.supports("references"):
            result["reason"] = "Language server lacks documentSymbol or references support."
            return result

        _wait_until_ready(client, adapter, files[0], run)
        mark = time.monotonic()
        symbols, scopes = _collect_symbols(client, adapter, files, run)
        definitions = _limit_definitions(symbols, run)
        order, reuse = _plan_reuse(definitions, previous, files, root_path, run,
                                   by_call_site=client.supports("definition"))
        run.total, run.reused = len(definitions), len(reuse.reused)
        run.stats["symbols_s"], mark = round(time.monotonic() - mark, 2), time.monotonic()
        extra = _start_extra_servers(limits.servers - 1, adapter, server_argv, language_id, settings, root_path,
                                     limits, client_factory) if limits.servers > 1 else []
        run.stats["servers"] = 1 + len(extra)
        run.stats["extra_servers_s"], mark = round(time.monotonic() - mark, 2), time.monotonic()
        try:
            clients = [client, *(c for c, _ in extra)]
            found = _collect_call_sites(clients, reuse.sites, definitions, scopes, run)
            run.stats["call_sites_s"], mark = round(time.monotonic() - mark, 2), time.monotonic()
            references = _collect_references(clients, order, scopes, run, found)
        finally:
            for other, other_home in extra:
                try:
                    other.shutdown()
                except Exception:
                    pass
                shutil.rmtree(other_home, ignore_errors=True)
        references = _keep_reused(references, reuse, definitions, run)
        run.stats["references_s"], mark = round(time.monotonic() - mark, 2), time.monotonic()
        relations = _collect_implementations(client, definitions, run)
        run.stats["implementations_s"] = round(time.monotonic() - mark, 2)
        if run.failed:
            result["reason"] = f"The language server did not answer {run.failures} requests in a row."
            return result

        records = []
        for symbol in definitions:
            record = _definition(symbol)
            if symbol.fqn in relations:
                record["relations"] = relations[symbol.fqn]
            records.append(record)
        result["definitions"] = records
        result["references"] = [{k: v for k, v in r.items() if k != "_target"} for r in references]
        covered = (run.queried | reuse.reused) & {_key(symbol) for symbol in definitions}
        if len(covered) < len(definitions):
            run.limit("not_queried")  # clause 37g: complete only when every definition is queried or reused
        if not (run.symbols_cut and previous):
            # Without all definitions, references an earlier run found look as if their target were gone.
            # A cut file is left out, so the next run sees it as changed and looks up all of its use sites.
            result["reuse"] = {"files": {path: digest for path, digest in reuse.files.items() if path not in run.cut_files},
                               "queried": sorted(covered),
                               "slow": sorted(run.slow - covered),
                               "references": [{**{k: v for k, v in r.items() if k != "_target"}, "target": r["_target"]}
                                              for r in references if r.get("_target")]}
        run.stats["definitions"] = len(records)
        run.stats["references"] = len(references)
        run.stats["prepare_s"] = round(prepared - started, 2)
        run.stats["total_s"] = round(time.monotonic() - started, 2)
        if run.stats["request_timeouts"]:
            run.limit("request_timeout")
        if run.stats["request_errors"]:
            run.limit("request_errors")
        result["limits_reached"] = run.reasons
        result["truncated"] = bool(run.reasons)
        result["status"] = "partial" if run.reasons else "complete"
        return result
    except Exception as exc:  # noqa: BLE001 - never raise into indexing
        result["reason"] = f"LSP indexing failed: {exc}"[:300]
        return result
    finally:
        result["stats"] = run.stats
        result["stopped"] = run.stopped
        if client is not None:
            try:
                client.shutdown()
            except Exception:
                pass
        shutil.rmtree(home, ignore_errors=True)


def _collect_symbols(client: Any, adapter: Any, files: List[Path], run: _Run):
    symbols: List[_Symbol] = []
    scopes: Dict[str, List[_Symbol]] = {}
    for path in files:
        if run.out_of_time():
            run.limit("run_timeout")
            run.symbols_cut = True
            break
        relpath = path.relative_to(run.root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        uri = path.as_uri()
        client.open_document(uri, text)
        try:
            items = client.document_symbols(uri, timeout=max(run.limits.request_timeout, 5.0))
            run.heard(True)
        except LspTimeoutError:
            run.heard(False)
            run.stats["request_timeouts"] += 1
            continue
        except LspConnectionError:
            run.heard(False)
            run.stats["request_errors"] += 1
            continue
        finally:
            client.close_document(uri)
        found = _symbols_of(items, adapter, relpath, adapter.namespace_of(text), lines=text.splitlines())
        symbols.extend(found)
        scopes[relpath] = [s for s in found if s.kind in _SCOPE_KINDS]
        run.stats["files"] += 1
    return symbols, scopes


def _key(symbol: _Symbol) -> str:
    return f"{symbol.kind} {symbol.fqn}"


def _spelled(symbol: _Symbol) -> str:
    """How a use site spells the symbol (a constructor by its class's short name)."""
    if symbol.kind == "method" and symbol.name == "__construct":
        return (symbol.owner or "").rsplit("\\", 1)[-1]
    return symbol.name.lstrip("$").rsplit("\\", 1)[-1]


_IDENTIFIER = re.compile(r"[A-Za-z_\x80-\uffff][A-Za-z0-9_\x80-\uffff]*")


@dataclass
class _Reuse:
    files: Dict[str, str]                     # content hash per source file this run
    changed: Set[str]                         # new or edited since the previous run
    reused: Set[str]                          # definition keys answered by the previous run, not asked again
    references: List[Dict[str, Any]]          # the previous run's references, each with its target key
    sites: List["_Site"] = field(default_factory=list)  # use sites in changed files to resolve by go-to-definition


@dataclass
class _Site:
    file: str        # changed file, relative to the root
    line: int        # 0-based
    character: int   # 0-based
    token: str
    after_new: bool  # spelled right after `new`: also a constructor call


def _plan_reuse(definitions: List[_Symbol], previous: Optional[Dict[str, Any]], files: List[Path], root: Path,
                run: _Run, by_call_site: bool = False) -> Tuple[List[_Symbol], _Reuse]:
    """The definitions to ask, in order, and what the previous run answers (clauses 37d-37f).

    With ``by_call_site`` (the server has go-to-definition), every identifier in a changed file that
    spells a definition becomes a use site to resolve, and only definitions no run answered are asked,
    those in changed files first. Without it, asked first are the definitions in changed files and every
    definition whose name a changed file spells (a new caller may use it). Then the backlog no run has
    asked, with those that timed out in an earlier run last: asked in their usual order, they would take the start
    of every run. The rest is reused.
    """
    from lsp.export_store import changed_files, file_hashes

    current = file_hashes(root, files)
    earlier_files = (previous or {}).get("files")
    if not isinstance(earlier_files, dict):
        return definitions, _Reuse(current, set(current), set(), [])
    changed, removed = changed_files(earlier_files, current)
    answered = set(previous.get("queried") or [])
    run.slow = _slow_before(definitions, previous, answered)
    references = [r for r in previous.get("references") or [] if isinstance(r, dict) and r.get("target")]
    if by_call_site:
        first = [d for d in definitions if d.file in changed and _key(d) not in answered]
        first_keys = {_key(d) for d in first}
        reused = {_key(d) for d in definitions if _key(d) in answered}
        backlog = _slow_last([d for d in definitions if _key(d) not in first_keys and _key(d) not in reused], run)
        sites = _use_sites(sorted(changed), definitions, root, run)
        run.stats.update(changed_files=len(changed), removed_files=len(removed), reused_definitions=len(reused),
                         changed_set=len(first), backlog=len(backlog), call_sites=len(sites))
        return first + backlog, _Reuse(current, changed, reused, references, sites)
    spelled: Set[str] = set()
    for relpath in changed:
        try:
            spelled.update(_IDENTIFIER.findall((root / relpath).read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    first = [d for d in definitions if d.file in changed or _spelled(d) in spelled]
    first_keys = {_key(d) for d in first}
    reused = {_key(d) for d in definitions if _key(d) not in first_keys and _key(d) in answered}
    backlog = _slow_last([d for d in definitions if _key(d) not in first_keys and _key(d) not in reused], run)
    run.stats.update(changed_files=len(changed), removed_files=len(removed), reused_definitions=len(reused),
                     changed_set=len(first), backlog=len(backlog))
    return first + backlog, _Reuse(current, changed, reused, references)


def _slow_before(definitions: List[_Symbol], previous: Dict[str, Any], answered: Set[str]) -> Set[str]:
    """The definitions that timed out in an earlier run.

    Exports stored before 2026-12-30 do not name them. Those runs asked in order, so what is unanswered before the
    last answered definition had its turn.
    """
    keys = [_key(d) for d in definitions]
    if "slow" in previous:
        return set(keys).intersection(previous["slow"] or []) - answered
    last = max((i for i, key in enumerate(keys) if key in answered), default=0)
    return set(keys[:last]) - answered


def _slow_last(definitions: List[_Symbol], run: _Run) -> List[_Symbol]:
    return sorted(definitions, key=lambda d: _key(d) in run.slow)


_NEW_BEFORE = re.compile(r"\bnew\s+\\?$")


def _use_sites(changed: List[str], definitions: List[_Symbol], root: Path, run: _Run) -> List[_Site]:
    """Identifiers in the changed files that spell a project definition, other than the declarations."""
    names = {_spelled(d) for d in definitions} - set(run.limits.skip_reference_names)
    declared = {(d.file, d.line - 1, d.character) for d in definitions}
    sites: List[_Site] = []
    for relpath in changed:
        try:
            text = (root / relpath).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for row, line in enumerate(text.splitlines()):
            for match in _IDENTIFIER.finditer(line):
                token = match.group(0)
                if token not in names or (relpath, row, match.start()) in declared:
                    continue
                sites.append(_Site(relpath, row, match.start(), token,
                                   bool(_NEW_BEFORE.search(line[:match.start()]))))
    return sites


def _collect_call_sites(clients: List[Any], sites: List[_Site], definitions: List[_Symbol],
                        scopes: Dict[str, List[_Symbol]], run: _Run) -> Dict[Tuple, Dict[str, Any]]:
    """Resolve each use site in a changed file to its definition: one reference per answer (clause 37e).

    Each lookup touches one file, so it stays fast where a project-wide `references` query on a
    common name would not. A site that times out or resolves outside the project adds nothing.
    """
    references: Dict[Tuple, Dict[str, Any]] = {}
    if not sites:
        return references
    at: Dict[Tuple[str, int], List[_Symbol]] = {}
    for symbol in definitions:
        at.setdefault((symbol.file, symbol.line), []).append(symbol)
    constructors = {d.owner: d for d in definitions if d.kind == "method" and d.name == "__construct"}
    looked_up: Set[int] = set()

    def handle(client: Any, opened: "_OpenFile", site: _Site) -> Optional[str]:
        if run.out_of_time():
            run.limit("run_timeout")
            return "stop"
        with run.lock:
            looked_up.add(id(site))
            run.stats["definition_requests"] += 1
        try:
            locations = client.definition(opened.uri(site.file), site.line, site.character,
                                          timeout=run.limits.request_timeout)
        except LspTimeoutError:
            with run.lock:
                run.heard(False)
                run.stats["request_timeouts"] += 1
                run.stats.setdefault("timed_out_sites", []).append(f"{site.file}:{site.line + 1}")
            return None
        except LspConnectionError:
            with run.lock:
                run.heard(False)
                run.stats["request_errors"] += 1
            return None
        with run.lock:
            run.heard(True)
            for location in locations:
                relpath = _relative(str(location.get("targetUri") or location.get("uri") or ""), run.root)
                rng = location.get("targetSelectionRange") or location.get("range") or {}
                candidates = at.get((relpath, _line(rng.get("start") or {}))) if relpath else None
                if not candidates:
                    continue
                named = [c for c in candidates if _spelled(c) == site.token]
                target = named[0] if named else (candidates[0] if len(candidates) == 1 else None)
                if target is None:
                    continue
                line = site.line + 1
                scope = _enclosing(scopes.get(site.file, []), line)
                if scope is None:
                    run.stats["unscoped"] += 1
                    run.token(site.file, {})                         # reads the file's lines
                    if _is_import(run, site.file, line):
                        continue
                targets = [target]
                if site.after_new and target.fqn in constructors:
                    targets.append(constructors[target.fqn])
                for one in targets:
                    record = _reference(one, scope, site.file, line)
                    if record is None:
                        continue
                    record["_target"] = _key(one)
                    key = (record["scope"], record["kind"], record["to_fqn"], record["to_member"], line)
                    if key in references:
                        continue
                    if len(references) >= run.limits.max_references:
                        run.limit("max_references")
                        return "stop"
                    references[key] = record
                    run.stats["call_site_edges"] += 1
        return None

    _drain(clients, sites, run, handle)
    run.cut_files = {site.file for site in sites if id(site) not in looked_up}
    return references


def _keep_reused(fresh: List[Dict[str, Any]], reuse: _Reuse, definitions: List[_Symbol],
                 run: _Run) -> List[Dict[str, Any]]:
    """Add the previous run's references that still hold (clause 37d).

    One holds when its source file is unchanged, its target is still defined, and this run
    did not answer for that target (a fresh answer replaces the old one; a failed one keeps it).
    """
    defined = {_key(d) for d in definitions}
    seen = {(r["scope"], r["kind"], r["to_fqn"], r["to_member"], r["line"]) for r in fresh}
    kept = []
    for record in reuse.references:
        target, source = record["target"], record.get("file")
        if source not in reuse.files or source in reuse.changed or target not in defined or target in run.queried:
            continue
        key = (record.get("scope"), record.get("kind"), record.get("to_fqn"), record.get("to_member"),
               record.get("line"))
        if key in seen:
            continue
        if len(fresh) + len(kept) >= run.limits.max_references:
            run.limit("max_references")
            break
        seen.add(key)
        kept.append({**{k: v for k, v in record.items() if k != "target"}, "_target": target})
    run.stats["reused_references"] = len(kept)
    if not kept:
        return fresh
    return sorted([*fresh, *kept], key=lambda r: (r["file"], r["line"], r["scope"], r["to_fqn"] or "",
                                                  r["to_member"] or ""))


def _limit_definitions(symbols: List[_Symbol], run: _Run) -> List[_Symbol]:
    seen, kept = set(), []
    for symbol in symbols:
        key = (symbol.kind, symbol.fqn)
        if key in seen:
            continue
        if len(kept) >= run.limits.max_definitions:
            run.limit("max_definitions")
            break
        seen.add(key)
        kept.append(symbol)
    return kept


class _OpenFile:
    """Keeps one document open at a time: servers such as phpactor answer only for open documents."""

    def __init__(self, client: Any, root: Path) -> None:
        self._client, self._root, self._uri = client, root, None

    def uri(self, relpath: str) -> str:
        uri = (self._root / relpath).as_uri()
        if uri != self._uri:
            self.close()
            text = (self._root / relpath).read_text(encoding="utf-8", errors="replace")
            self._client.open_document(uri, text)
            self._uri = uri
        return uri

    def close(self) -> None:
        if self._uri is not None:
            self._client.close_document(self._uri)
            self._uri = None


def _collect_references(clients: List[Any], definitions: List[_Symbol], scopes: Dict[str, List[_Symbol]],
                        run: _Run, found: Optional[Dict[Tuple, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """References for every definition, over one or more servers sharing one queue (clauses 37a-37b).

    ``found`` holds edges already made from call sites in changed files; answers here add to them.
    """
    references: Dict[Tuple, Dict[str, Any]] = dict(found or {})
    run.window, run.servers = max(0.0, run.deadline - time.monotonic()), len(clients)
    pending = list(definitions)
    while True:
        # The first pass stops where the retry reserve begins; the retries run; a reserve they did not use
        # goes back to the definitions not asked yet.
        pending = _reference_loop(clients, pending, scopes, run, references)
        _retry_loop(clients, scopes, run, references)
        if not pending or run.out_of_time() or len(references) >= run.limits.max_references:
            break
    return sorted(references.values(), key=lambda r: (r["file"], r["line"], r["scope"], r["to_fqn"] or "",
                                                       r["to_member"] or ""))


def _drain(clients: List[Any], targets: List[_Symbol], run: _Run, handle: Any) -> List[_Symbol]:
    """Give each target to the next free server; ``handle`` returning ``stop`` ends the queue for all.

    ``defer`` also ends it, and keeps that target for later. Returns the targets not handled, in order.
    Every server keeps its own open document; the shared run state is updated under ``run.lock``.
    """
    queue = iter(targets)
    taking, stop = threading.Lock(), threading.Event()
    deferred: List[_Symbol] = []

    def work(client: Any) -> None:
        opened = _OpenFile(client, run.root)
        try:
            while not stop.is_set():
                with taking:
                    target = next(queue, None)
                if target is None:
                    return
                outcome = handle(client, opened, target)
                if outcome == "defer":
                    with taking:
                        deferred.append(target)
                if outcome in ("stop", "defer"):
                    stop.set()
        finally:
            opened.close()

    if len(clients) == 1:
        work(clients[0])
        return deferred + list(queue)
    threads = [threading.Thread(target=work, args=(client,), daemon=True, name=f"lsp-references-{n}")
               for n, client in enumerate(clients)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    order = {id(target): n for n, target in enumerate(targets)}
    return sorted(deferred, key=lambda target: order[id(target)]) + list(queue)


def _retries_on(run: _Run) -> bool:
    return run.limits.retry_timeout > run.limits.request_timeout


def _timed_out(run: _Run, target: _Symbol) -> None:
    run.stats["request_timeouts"] += 1
    run.stats.setdefault("timed_out", []).append(target.fqn)


def _reference_loop(clients: List[Any], definitions: List[_Symbol], scopes: Dict[str, List[_Symbol]], run: _Run,
                    references: Dict[Tuple, Dict[str, Any]]) -> List[_Symbol]:
    """First pass: every definition with the short timeout. A slow one waits for the retry pass (clause 37a).

    Stops where the time reserved for waiting retries begins; returns the definitions not asked yet.
    """
    def handle(client: Any, opened: "_OpenFile", target: _Symbol) -> Optional[str]:
        if target.name in run.limits.skip_reference_names:
            with run.lock:
                run.stats["skipped_by_name"] += 1
                run.queried.add(_key(target))
            return None
        if run.out_of_time():
            run.limit("run_timeout")
            return "defer"
        if len(references) >= run.limits.max_references:
            run.limit("max_references")
            return "stop"
        with run.lock:
            reserved = run.first_pass_over()
        if reserved:
            return "defer"
        outcome = _query_references(client, target, scopes, run, references, opened, run.limits.request_timeout)
        with run.lock:
            if outcome == "timeout":
                if _retries_on(run):
                    run.stats["short_timeouts"] += 1
                    run.retry.append(target)
                else:
                    _timed_out(run, target)
        return "stop" if outcome == "full" else None

    return _drain(clients, definitions, run, handle)


def _retry_loop(clients: List[Any], scopes: Dict[str, List[_Symbol]], run: _Run,
                references: Dict[Tuple, Dict[str, Any]]) -> None:
    """Second pass: the definitions that timed out, once more with the long timeout, while time remains.

    They are often base-class and interface members, whose many callers make them slow and valuable.
    """
    attempted: set = set()

    def handle(client: Any, opened: "_OpenFile", target: _Symbol) -> Optional[str]:
        if run.out_of_time() or len(references) >= run.limits.max_references:
            run.limit("run_timeout" if run.out_of_time() else "max_references")
            return "stop"
        with run.lock:
            attempted.add(id(target))
            run.stats["retried"] += 1
        outcome = _query_references(client, target, scopes, run, references, opened, run.limits.retry_timeout)
        with run.lock:
            if outcome == "timeout":
                _timed_out(run, target)
            elif outcome == "ok":
                run.stats["retry_recovered"] += 1
        return "stop" if outcome == "full" else None

    waiting, run.retry = list(run.retry), []
    _drain(clients, waiting, run, handle)
    for target in waiting:  # never retried: the run ended first
        if id(target) not in attempted:
            _timed_out(run, target)


def _query_references(client: Any, target: _Symbol, scopes: Dict[str, List[_Symbol]], run: _Run,
                      references: Dict[Tuple, Dict[str, Any]], opened: "_OpenFile", timeout: float) -> str:
    """One `references` request turned into call edges: ``ok``, ``timeout``, ``error`` or ``full``.

    The request runs outside the lock so servers work in parallel; turning locations into edges runs under it.
    """
    with run.lock:
        run.stats["reference_requests"] += 1
    try:
        locations = client.references(opened.uri(target.file), target.line - 1, target.character, timeout=timeout)
    except LspTimeoutError:
        with run.lock:
            run.heard(False)
            run.slow.add(_key(target))
        return "timeout"
    except LspConnectionError:
        with run.lock:
            run.heard(False)
            run.stats["request_errors"] += 1
        return "error"
    with run.lock:
        run.heard(True)
        for location in locations:
            relpath = _relative(str(location.get("uri") or ""), run.root)
            if relpath is None:
                run.stats["outside_root"] += 1
                continue
            rng = location.get("range") or {}
            line = _line(rng.get("start") or {})
            if relpath == target.file and line == target.line:
                continue  # the declaration itself
            if not _names_target(run.token(relpath, rng), target):
                run.stats["name_mismatch"] += 1
                continue
            scope = _enclosing(scopes.get(relpath, []), line)
            if scope is None:
                run.stats["unscoped"] += 1
                if _is_import(run, relpath, line):
                    continue
            record = _reference(target, scope, relpath, line)
            if record is None:
                continue
            record["_target"] = _key(target)
            key = (record["scope"], record["kind"], record["to_fqn"], record["to_member"], line)
            if key not in references:
                if len(references) >= run.limits.max_references:
                    run.limit("max_references")
                    return "full"
                references[key] = record
        run.queried.add(_key(target))
    return "ok"


def _start_extra_servers(count: int, adapter: Any, server_argv: List[str], language_id: str, settings: Dict[str, Any],
                         root_path: Path, limits: IndexLimits, client_factory: Any) -> List[Tuple[Any, str]]:
    """Up to ``count`` more servers, each with its own home and prepare step; ones that fail are left out."""
    started: List[Tuple[Any, str]] = []
    lock = threading.Lock()

    def one(n: int) -> None:
        home = tempfile.mkdtemp(prefix=f"lsp-index-{language_id}-{n}-")
        try:
            env = isolated_env(home)
            if _prepare(adapter, server_argv, settings, root_path, env, limits.prepare_timeout):
                raise RuntimeError("prepare failed")
            client = client_factory(
                binary=server_argv[0], args=server_argv[1:], language_id=language_id,
                timeout=max(limits.request_timeout, 5.0), root_uri=root_path.as_uri(),
                initialization_options=settings, env=env, cwd=str(root_path),
            )
            client.start()
        except Exception:  # noqa: BLE001 - an extra server is an optimisation; the run goes on without it
            shutil.rmtree(home, ignore_errors=True)
            return
        with lock:
            started.append((client, home))

    threads = [threading.Thread(target=one, args=(n,), daemon=True) for n in range(1, count + 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return started


def _collect_implementations(client: Any, definitions: List[_Symbol], run: _Run) -> Dict[str, List[Dict[str, str]]]:
    """`implementation` on classes and interfaces → extends/implements relations on the implementors."""
    if not client.supports("implementation"):
        return {}
    by_location = {(s.file, s.line): s for s in definitions if s.kind in ("class", "interface", "enum", "trait")}
    relations: Dict[str, List[Dict[str, str]]] = {}
    opened = _OpenFile(client, run.root)
    try:
        _implementation_loop(client, definitions, run, by_location, relations, opened)
    finally:
        opened.close()
    return relations


def _implementation_loop(client: Any, definitions: List[_Symbol], run: _Run, by_location: Dict,
                         relations: Dict[str, List[Dict[str, str]]], opened: "_OpenFile") -> None:
    for target in definitions:
        if target.kind not in ("class", "interface", "trait"):
            continue
        if run.out_of_time():
            run.limit("run_timeout")
            break
        run.stats["implementation_requests"] += 1
        try:
            # Few and often slow (interfaces with many implementors): the long timeout, as before clause 37a.
            locations = client.implementations(opened.uri(target.file), target.line - 1, target.character,
                                               timeout=max(run.limits.request_timeout, run.limits.retry_timeout))
        except LspTimeoutError:
            run.stats["request_timeouts"] += 1
            continue
        except LspConnectionError:
            run.stats["request_errors"] += 1
            continue
        for location in locations:
            relpath = _relative(str(location.get("uri") or location.get("targetUri") or ""), run.root)
            rng = location.get("range") or location.get("targetSelectionRange") or {}
            implementor = by_location.get((relpath, _line(rng.get("start") or {}))) if relpath else None
            if implementor is None or implementor.fqn == target.fqn:
                continue
            kind = {"interface": "implements", "trait": "uses_trait"}.get(target.kind, "extends")
            entry = {"kind": kind, "target": target.fqn}
            bucket = relations.setdefault(implementor.fqn, [])
            if entry not in bucket:
                bucket.append(entry)
