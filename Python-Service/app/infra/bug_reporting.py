"""Consent, release-safe evidence and durable delivery of product failures."""
from __future__ import annotations

import fcntl
import http.client
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parents[1]
KINDS = frozenset("RuntimeError TypeError ValueError KeyError IndexError AttributeError AssertionError ReferenceError RangeError SyntaxError Error UnexpectedError UncleanExit".split())
PROGRAM_ERRORS = (TypeError, KeyError, IndexError, AttributeError, AssertionError, NameError, UnboundLocalError)
OPERATIONS = frozenset("request background render interaction startup stream index process".split())
STEPS = frozenset("indexing.started indexing.processing query.started query.streaming settings.opened settings.saved ui.render ui.interaction request.started job.started".split())
PRODUCT_PACKAGES = frozenset("agent agent_tools analysis api_contracts code_quality data_admin evaluator http index infra inspection knowledge lsp pipelines rag regression routers runtime telemetry".split())
MAX_PENDING = 256
SHA = re.compile(r"[0-9a-f]{40}")
ASSET = re.compile(r"assets/[A-Za-z0-9_-]{1,160}\.js")
SERVER = re.compile(r"web/(?:server\.ts|src/server/(?:[\w-]+/)*[\w-]+\.ts)")


def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def python_frames(exc):
    frames = []
    trace = exc.__traceback__
    while trace:
        filename = Path(trace.tb_frame.f_code.co_filename)
        if filename.is_absolute() and filename.suffix == ".py":
            try:
                path = filename.resolve().relative_to(APP)
            except ValueError:
                pass
            else:
                if (path.as_posix() == "main.py" or path.parts[0] in PRODUCT_PACKAGES) and filename.is_file():
                    frames.append({"path": "api/Python-Service/app/" + path.as_posix(), "line": trace.tb_lineno})
        trace = trace.tb_next
    return frames[-8:][::-1]


def external_event(data):
    required = {"component", "operation", "kind", "frames"}
    if not isinstance(data, dict) or not required <= set(data) <= required | {"steps"}:
        raise ValueError("Invalid event")
    component, operation, kind = (data[key] for key in ("component", "operation", "kind"))
    if component not in ("ui", "web") or not isinstance(operation, str) or operation not in OPERATIONS or not isinstance(kind, str) or kind not in KINDS:
        raise ValueError("Invalid classification")
    steps = data.get("steps", [])
    if not isinstance(steps, list) or len(steps) > 5 or any(not isinstance(step, str) or step not in STEPS for step in steps):
        raise ValueError("Invalid steps")
    frames = data["frames"]
    if not isinstance(frames, list) or len(frames) > 8:
        raise ValueError("Invalid frames")
    for frame in frames:
        if not isinstance(frame, dict) or set(frame) not in ({"path", "line"}, {"path", "line", "column"}):
            raise ValueError("Invalid frame")
        pattern = ASSET if component == "ui" else SERVER
        if not isinstance(frame["path"], str) or len(frame["path"]) > 240 or not pattern.fullmatch(frame["path"]):
            raise ValueError("Invalid frame path")
        for field in set(frame) - {"path"}:
            if type(frame[field]) is not int or not 1 <= frame[field] <= 10_000_000:
                raise ValueError("Invalid position")
    return data


class DeliveryFailure(Exception):
    def __init__(self, status):
        self.status = status


def post_event(endpoint, event):
    url = urlsplit(endpoint)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment or url.query:
        raise ValueError("Invalid reporter endpoint")
    conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=4)
    try:
        conn.request("POST", url.path, json.dumps(event), {"Content-Type": "application/json"})
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise DeliveryFailure(response.status)
        issue = json.loads(response.read(2049))["issue"]
        if type(issue) is not int or issue < 1:
            raise ValueError("Invalid receipt")
        return issue
    finally:
        conn.close()


class Reporter:
    def __init__(self, db_path, build, endpoint, send=post_event):
        self.path = Path(db_path)
        self.build = build if SHA.fullmatch(build) else ""
        self.endpoint = endpoint
        self.send = send
        self.delivery = threading.Lock()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.lease = None
        self.active = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS preference (id INTEGER PRIMARY KEY CHECK(id=1), active INTEGER NOT NULL, issue INTEGER, session TEXT)")
            if 'generation' not in {column[1] for column in db.execute('PRAGMA table_info(preference)')}:
                db.execute('ALTER TABLE preference ADD COLUMN generation INTEGER NOT NULL DEFAULT 0')
            db.execute("INSERT OR IGNORE INTO preference(id,active) VALUES (1,0)")
            db.execute("CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, payload TEXT NOT NULL, next_try REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, problem TEXT)")
            self.active = bool(db.execute("SELECT active FROM preference").fetchone()[0])

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=0.1)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def configure(self, active):
        with self.delivery, self.db() as db:
            db.execute("UPDATE preference SET generation=generation+(active!=?), active=?, session=? WHERE id=1", (active, active, self.build if active and self.lease else None))
            if not active:
                db.execute("DELETE FROM pending")
            db.commit()
            self.active = active
        self.wake.set()
        return self.status()

    def status(self):
        with self.db() as db:
            active, issue, generation = db.execute("SELECT active,issue,generation FROM preference").fetchone()
            pending = db.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
            problem = db.execute("SELECT problem FROM pending WHERE problem IS NOT NULL ORDER BY rowid DESC LIMIT 1").fetchone()
        problem = problem[0] if problem else None
        if active and not self.build:
            problem = "This installation has no published build identity; reports stay local."
        elif active and not self.endpoint:
            problem = "The reporting service is not configured; reports stay local."
        return {"active": bool(active), "pending": pending, "lastIssue": issue, "problem": problem, "generation": generation}

    def _insert(self, db, event, build):
        event = dict(event, schema=1, id=str(uuid.uuid4()), build=build, occurred=now_iso())
        db.execute("INSERT INTO pending(id,payload) VALUES(?,?)", (event["id"], json.dumps(event)))
        db.execute("DELETE FROM pending WHERE rowid IN (SELECT rowid FROM pending ORDER BY rowid DESC LIMIT -1 OFFSET ?)", (MAX_PENDING,))

    def capture(self, event, generation=None):
        if not self.active:
            return
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            active, current = db.execute("SELECT active,generation FROM preference").fetchone()
            if active and (generation is None or generation == current):
                self._insert(db, event, self.build)
        self.wake.set()

    def deliver_one(self):
        if not self.active or not self.endpoint:
            return False
        with self.delivery:
            with self.db() as db:
                row = db.execute("SELECT id,payload,attempts FROM pending WHERE next_try<=? AND (SELECT active FROM preference)=1 ORDER BY rowid LIMIT 1", (time.time(),)).fetchone()
            if not row:
                return False
            event_id, payload, attempts = row
            event = json.loads(payload)
            issue = None
            try:
                if not event["build"]:
                    raise DeliveryFailure(422)
                issue = self.send(self.endpoint, event)
            except Exception as exc:
                status = exc.status if isinstance(exc, DeliveryFailure) else None
                if status in (400, 422):
                    problem = "The reporting service does not recognize this build or its evidence. Report kept locally."
                    delay = 86400
                else:
                    problem = "The reporting service is unavailable. Delivery will be retried."
                    delay = min(3600, 10 * 2 ** min(attempts, 9))
            with self.db() as db:
                if issue is not None:
                    db.execute("DELETE FROM pending WHERE id=?", (event_id,))
                    db.execute("UPDATE preference SET issue=?", (issue,))
                else:
                    db.execute("UPDATE pending SET attempts=attempts+1, next_try=?, problem=? WHERE id=?", (time.time()+delay, problem, event_id))
            return True

    def _run(self):
        while not self.stop.is_set():
            try:
                if self.deliver_one():
                    continue
            except Exception:
                pass
            self.wake.wait(5)
            self.wake.clear()

    def start(self):
        if self.lease is not None:
            return
        lease = self.path.with_suffix(".lock").open("a")
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lease.close()
            return
        try:
            with self.db() as db:
                active, previous = db.execute("SELECT active,session FROM preference").fetchone()
                if active and previous is not None:
                    self._insert(db, {"component":"api", "operation":"process", "kind":"UncleanExit", "frames":[]}, previous)
                db.execute("UPDATE preference SET session=?", (self.build if active else None,))
            self.lease = lease
            self.stop.clear()
            self.thread = threading.Thread(target=self._run, name="bug-report-delivery", daemon=True)
            self.thread.start()
        except Exception:
            self.lease = None
            lease.close()
            raise

    def close(self):
        if self.lease is None:
            return
        self.stop.set()
        self.wake.set()
        self.thread.join(5)
        try:
            with self.db() as db:
                db.execute("UPDATE preference SET session=NULL")
        finally:
            self.lease.close()
            self.lease = None


@lru_cache(maxsize=1)
def reporter():
    db = Path(os.getenv("SETTINGS_DB_PATH", "/app/data/settings.db")).with_name("bug-reports.db")
    return Reporter(db, os.getenv("BUG_REPORT_BUILD", ""), os.getenv("BUG_REPORT_RELAY_URL", ""))


def capture_exception(exc, component, operation, *, handled=False):
    try:
        if not isinstance(exc, Exception) or (handled and not isinstance(exc, PROGRAM_ERRORS)):
            return
        if isinstance(exc, (OSError, TimeoutError)) or hasattr(exc, "status_code"):
            return
        module = type(exc).__module__.split(".")[0]
        if module in {"httpx", "httpcore", "requests", "urllib3", "botocore", "neo4j", "qdrant_client", "pydantic", "subprocess"}:
            return
        target = reporter()
        if target.active:
            kind = type(exc).__name__
            event = {"component": component, "operation": operation, "kind": kind if kind in KINDS else "UnexpectedError", "frames": python_frames(exc)}
            observed = {"index": "indexing.started", "stream": "query.streaming", "request": "request.started", "background": "job.started"}.get(operation)
            if observed:
                event["steps"] = [observed]
            target.capture(event)
    except Exception:
        pass
