"""Live check of the Python characterization templates (plan @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md, T5).

For Django, Flask and FastAPI: write a sample orders app, start it for real with the developer's Python (the
developer's role; the Developer Assistant itself never runs project code), record a baseline with the regression
check's own replay runner, build the test bundle with the plugin's template, run the generated tests with pytest on
the base version (they must pass), then add 1 to order totals and run them again (they must fail).

Run from api/Python-Service with the service's dependencies, pointing --python at an environment that has the
framework, pytest and (for Django) pytest-django installed:

    python scripts/python_templates_live_check.py --python /path/to/venv/bin/python --only django

Use it before widening a template's VERIFIED_RANGE.
"""
import argparse
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
from agent import default_registry  # noqa: E402
from agent.core.capability import Capability  # noqa: E402
from agent.core.revision import RevisionContext  # noqa: E402
from regression import replay  # noqa: E402
from regression.characterize import build_bundle  # noqa: E402
from regression.recordings import Recordings  # noqa: E402

_args = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
_args.add_argument("--python", required=True, help="the developer's Python, with the framework and pytest installed")
_args.add_argument("--only", default="fastapi,flask,django", help="comma-separated frameworks to check")
_args.add_argument("--quiet", action="store_true", help="do not print the generated test files")
ARGS = _args.parse_args()
DEV, ONLY, QUIET = ARGS.python, ARGS.only.split(","), ARGS.quiet
# The candidate edit keeps the file's size and often its mtime second, so a cached .pyc would hide it.
NO_PYC = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

# --- sample apps: BASE as recorded; the check changes FEE = 0 to FEE = 1 for the candidate ----------------------
FASTAPI = {
    "requirements.txt": "fastapi\nuvicorn\nhttpx\n",
    "app/__init__.py": "",
    "app/main.py": '''from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

from app.routers import orders

app = FastAPI()
app.include_router(orders.router, prefix="/api")


@app.get("/")
def home():
    return HTMLResponse("<html><head><script>x()</script></head><body><h1>Pizza shop</h1><p>2 orders</p></body></html>")


@app.get("/old")
def old():
    return RedirectResponse("/")


@app.get("/boom")
def boom():
    raise RuntimeError("boom")
''',
    "app/routers/__init__.py": "",
    "app/routers/orders.py": '''import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

router = APIRouter(prefix="/orders")
FEE = 0


class Item(BaseModel):
    sku: str
    price: int


class OrderIn(BaseModel):
    items: list[Item]


@router.get("/{order_id}")
def get_order(order_id: int):
    if order_id != 1:
        raise HTTPException(status_code=404, detail="Order not found")
    return {"data": {"id": 1, "total": 12 + FEE, "note": "O'Brien \\\\ said \\"hi\\"", "paid": True, "coupon": None,
                     "items": [{"sku": "cola", "price": 3}], "tags": [], "dotted.key": 1,
                     "updated_at": datetime.now(timezone.utc).isoformat()},
            "request_id": uuid.uuid4().hex}


@router.post("/")
def create_order(order: OrderIn):
    return JSONResponse(status_code=201, content={"data": {"id": 3, "total": sum(i.price for i in order.items) + FEE}})
''',
}

FLASK = {
    "requirements.txt": "flask\n",
    "shop/__init__.py": '''from flask import Flask, redirect


def create_app():
    app = Flask(__name__)
    from .orders import orders
    app.register_blueprint(orders, url_prefix="/api/orders")

    @app.route("/")
    def home():
        return "<html><body><h1>Pizza shop</h1><p>2 orders</p></body></html>"

    @app.route("/old")
    def old():
        return redirect("/")

    @app.route("/boom")
    def boom():
        raise RuntimeError("boom")

    return app
''',
    "shop/orders.py": '''import uuid
from datetime import datetime, timezone

from flask import Blueprint, abort, request

orders = Blueprint("orders", __name__)
FEE = 0


@orders.get("/<int:order_id>")
def get_order(order_id):
    if order_id != 1:
        abort(404)
    return {"data": {"id": 1, "total": 12 + FEE, "note": "O'Brien \\\\ said \\"hi\\"", "paid": True, "coupon": None,
                     "items": [{"sku": "cola", "price": 3}], "tags": [], "dotted.key": 1,
                     "updated_at": datetime.now(timezone.utc).isoformat()},
            "request_id": uuid.uuid4().hex}


@orders.post("/")
def create_order():
    items = request.get_json()["items"]
    return {"data": {"id": 3, "total": sum(i["price"] for i in items) + FEE}}, 201
''',
}

DJANGO = {
    "requirements.txt": "django\npytest-django\n",
    "manage.py": '''#!/usr/bin/env python
import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mysite.settings")
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)
''',
    "mysite/__init__.py": "",
    "mysite/settings.py": '''from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = "not-secret"
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "orders"]
MIDDLEWARE = ["django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware"]
ROOT_URLCONF = "mysite.urls"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
''',
    "mysite/urls.py": '''from django.urls import include, path

from orders import views

urlpatterns = [
    path("", views.home),
    path("old/", views.old),
    path("boom/", views.boom),
    path("api/orders/", include("orders.urls")),
]
''',
    "orders/__init__.py": "",
    "orders/models.py": '''from django.db import models


class Order(models.Model):
    note = models.CharField(max_length=100)
    total = models.IntegerField()
    created = models.DateTimeField(auto_now_add=True)
''',
    "orders/migrations/__init__.py": "",
    "orders/migrations/0001_initial.py": '''from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [migrations.CreateModel(name="Order", fields=[
        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        ("note", models.CharField(max_length=100)), ("total", models.IntegerField()),
        ("created", models.DateTimeField(auto_now_add=True))])]
''',
    "orders/fixtures/orders.json": '[{"model": "orders.order", "pk": 1, "fields": {"note": "O\'Brien \\\\\\\\ said \\\\"hi\\\\"", "total": 12, "created": "2026-01-02T03:04:05Z"}}]',
    "orders/urls.py": '''from django.urls import path

from . import views

urlpatterns = [
    path("<int:order_id>/", views.get_order),
    path("", views.create_order),
]
''',
    "orders/views.py": '''import json
import uuid

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import Order

FEE = 0


def home(request):
    return HttpResponse("<html><body><h1>Pizza shop</h1><p>%d orders</p></body></html>" % Order.objects.count())


def old(request):
    return redirect("/")


def boom(request):
    raise RuntimeError("boom")


@require_GET
def get_order(request, order_id):
    order = Order.objects.filter(pk=order_id).first()
    if order is None:
        raise Http404()
    return JsonResponse({"data": {"id": order.pk, "total": order.total + FEE, "note": order.note, "paid": True,
                                  "coupon": None, "items": [{"sku": "cola", "price": 3}], "tags": [], "dotted.key": 1,
                                  "updated_at": order.created.isoformat()},
                         "request_id": uuid.uuid4().hex})


@csrf_exempt
@require_POST
def create_order(request):
    items = json.loads(request.body)["items"]
    order = Order.objects.create(note="new", total=sum(i["price"] for i in items) + FEE)
    return JsonResponse({"data": {"id": order.pk, "total": order.total}}, status=201)


def form_post(request):
    return HttpResponse("ok")
''',
}

# A POST that is not CSRF-exempt: 403 over HTTP, so the test client must enforce CSRF too.
DJANGO["mysite/urls.py"] = DJANGO["mysite/urls.py"].replace(
    '    path("api/orders/", include("orders.urls")),\n',
    '    path("api/orders/", include("orders.urls")),\n    path("form/", views.form_post),\n')


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write(root, files):
    for k, v in files.items():
        p = root / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v)


def wait(port, proc):
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError(proc.stdout.read().decode())
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("server did not start")


def probes(prefix_slash):
    s = "/" if prefix_slash else ""
    body = json.dumps({"items": [{"sku": "cola", "price": 3}, {"sku": "pie", "price": 9}]})
    rows = [("GET", f"/api/orders/1{s}", None), ("GET", f"/api/orders/99{s}", None), ("POST", "/api/orders/", body),
            ("GET", "/", None), ("GET", f"/old{s}", None), ("GET", f"/boom{s}", None)]
    if prefix_slash:
        rows.append(("POST", "/form/", "{}"))
    return [{"probe_id": f"p{i}", "order": i, "method": m, "path": p, "template": p, "headers": {"content-type": "application/json"} if b else {}, "body": b}
            for i, (m, p, b) in enumerate(rows)]


def run(label, files, server, probe_rows, change, setup=None, db=None):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"e2e-{label}-"))
    write(root, files)
    if setup:
        for cmd in setup:
            subprocess.run([DEV, *cmd], cwd=root, check=True, capture_output=True, env=NO_PYC)
    if db:
        shutil.copy(root / db, root / (db + ".recorded"))
    port = free_port()
    proc = subprocess.Popen([DEV, *server(port)], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=NO_PYC)
    try:
        wait(port, proc)
        origin = f"http://127.0.0.1:{port}"
        replay.prepare_target = lambda target: (origin, None)   # egress rules are not under test here
        recordings = Recordings(root.parent / f"rec-{label}")
        summary = replay.execute({"kind": "baseline", "check_id": "c1", "run_id": "run-b"}, {"origin": origin}, probe_rows,
                                 settings={"disposable": True}, token=None, recordings=recordings, project_id="p1")
    finally:
        proc.terminate()
        proc.wait()
    context = RevisionContext.from_directory(root)
    templates = default_registry().collect(Capability.CHARACTERIZATION_TESTS, context).records
    assert templates, f"{label}: no template"
    check = {"check_id": "rc_e2e0000000001", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, probe_rows, {"run_id": "run-b", "summary": summary},
                          lambda run_id, pid: recordings.load("p1", "c1", run_id, pid, 1), {}, list(templates))
    tests = next(f for f in bundle["files"] if f["kind"] == "route_tests")
    path = root / tests["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tests["content"])
    print(f"\n===== {label}: {tests['path']} ({tests['tests']} tests); skipped: {bundle['skipped']}")
    if not QUIET:
        print(tests["content"])
    command = templates[0].run_command.split()
    if db:
        shutil.copy(root / (db + ".recorded"), root / db)
    base = subprocess.run([DEV if c == "python" else c for c in command] + ["-q", "-p", "no:cacheprovider"], cwd=root, capture_output=True, text=True, env=NO_PYC)
    print(f"--- {label} base run: exit {base.returncode}\n{base.stdout[-1500:]}{base.stderr[-800:]}")
    target, old, new = change
    (root / target).write_text((root / target).read_text().replace(old, new))
    if db:
        shutil.copy(root / (db + ".recorded"), root / db)
    cand = subprocess.run([DEV if c == "python" else c for c in command] + ["-q", "-p", "no:cacheprovider"], cwd=root, capture_output=True, text=True, env=NO_PYC)
    tail = "\n".join(l for l in cand.stdout.splitlines() if l.startswith(("FAILED", "E  ")) or "passed" in l or "failed" in l)
    print(f"--- {label} candidate run (FEE changed): exit {cand.returncode}\n{tail[-1500:]}")
    return base.returncode == 0 and cand.returncode != 0


def main() -> int:
    results = {}
    if "fastapi" in ONLY:
        results["fastapi"] = run("fastapi", FASTAPI, lambda port: ["-m", "uvicorn", "app.main:app", "--port", str(port)],
                                 probes(False), ("app/routers/orders.py", "FEE = 0", "FEE = 1"))
    if "flask" in ONLY:
        results["flask"] = run("flask", FLASK, lambda port: ["-m", "flask", "--app", "shop", "run", "--port", str(port)],
                               probes(False), ("shop/orders.py", "FEE = 0", "FEE = 1"))
    if "django" in ONLY:
        django = dict(DJANGO)
        django["orders/fixtures/orders.json"] = json.dumps([{"model": "orders.order", "pk": 1, "fields": {
            "note": "O'Brien \\ said \"hi\"", "total": 12, "created": "2026-01-02T03:04:05Z"}}])
        results["django"] = run("django", django, lambda port: ["manage.py", "runserver", str(port), "--noreload"],
                                probes(True), ("orders/views.py", "FEE = 0", "FEE = 1"),
                                setup=[["manage.py", "migrate", "-v0"], ["manage.py", "loaddata", "orders", "-v0"]],
                                db="db.sqlite3")
    print("\nRESULTS (base passes and candidate fails):", results)
    return 0 if results and all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
