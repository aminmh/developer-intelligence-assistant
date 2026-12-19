"""Live check of the JavaScript characterization template and the Playwright page tests
(plan @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md).

For Express, NestJS and Next.js: write a sample orders API, install the framework version asked for with npm,
start the app for real (the developer's role; the Developer Assistant itself never runs project code), record a
baseline with the regression check's own replay runner, build the bundle with the plugin's template, run the
generated node:test file on the base version (it must pass), then add 1 to order totals, restart, and run it
again (it must fail). For a Vite React app, the Playwright page tests record snapshots on the base version, pass
on a second base run, and fail after a page's text changes.

Run from api/Python-Service with the service's dependencies; Node 18+ and npm must be on the PATH:

    python scripts/javascript_templates_live_check.py --only express --express 4.21.2
    python scripts/javascript_templates_live_check.py --only pages     # needs a Playwright browser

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
_args.add_argument("--only", default="express,nestjs,nextjs", help="express, nestjs, nextjs and/or pages")
_args.add_argument("--express", default="4", help="express version or range for npm")
_args.add_argument("--nest", default="10", help="@nestjs/core version or range for npm")
_args.add_argument("--next", default="14", help="next version or range for npm")
_args.add_argument("--playwright", default="1", help="@playwright/test version or range for npm")
_args.add_argument("--quiet", action="store_true", help="do not print the generated test files")
ARGS = _args.parse_args()
ONLY = ARGS.only.split(",")

ORDER = '''{ data: { id: 1, total: 12 + FEE, note: "O'Brien \\\\ said \\"hi\\"", paid: true, coupon: null,
    items: [{ sku: 'cola', price: 3 }], tags: [], 'dotted.key': 1, updated_at: new Date().toISOString() },
    request_id: Math.random().toString(16).slice(2) }'''

EXPRESS = {
    "package.json": json.dumps({"name": "shop", "private": True, "scripts": {"start": "node src/server.js"},
                                "dependencies": {"express": ARGS.express}}),
    "src/server.js": "const app = require('./app');\nconst PORT = process.env.PORT || 3000;\napp.listen(PORT);\n",
    "src/app.js": """const express = require('express');
const orders = require('./routes/orders');
const app = express();
app.use(express.json());
app.get('/', (req, res) => res.send('<html><body><h1>Pizza shop</h1><p>2 orders</p></body></html>'));
app.get('/old', (req, res) => res.redirect('/'));
app.get('/boom', () => { throw new Error('boom'); });
app.use('/api/orders', orders);
module.exports = app;
""",
    "src/routes/orders.js": f"""const {{ Router }} = require('express');
const router = Router();
const FEE = 0;
router.get('/:id', (req, res) => {{
  if (req.params.id !== '1') return res.status(404).json({{ message: 'Order not found' }});
  res.json({ORDER});
}});
router.post('/', (req, res) => {{
  res.status(201).json({{ data: {{ id: 3, total: req.body.items.reduce((s, i) => s + i.price, 0) + FEE }} }});
}});
module.exports = router;
""",
}

NEST = {
    "package.json": json.dumps({"name": "api", "private": True, "scripts": {"build": "tsc -p .", "start": "node dist/main.js"},
                                "dependencies": {"@nestjs/core": ARGS.nest, "@nestjs/common": ARGS.nest,
                                                 "@nestjs/platform-express": ARGS.nest, "reflect-metadata": "^0.2.0",
                                                 "rxjs": "^7.8.0"},
                                "devDependencies": {"typescript": "^5.4.0", "@types/node": "^20.0.0"}}),
    "tsconfig.json": json.dumps({"compilerOptions": {"module": "commonjs", "target": "ES2021", "outDir": "dist",
                                                     "experimentalDecorators": True, "emitDecoratorMetadata": True,
                                                     "esModuleInterop": True, "skipLibCheck": True, "strict": False},
                                 "include": ["src"]}),
    "src/main.ts": """import 'reflect-metadata';
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';
async function bootstrap() {
  const app = await NestFactory.create(AppModule, { logger: false });
  app.setGlobalPrefix('api');
  await app.listen(process.env.PORT || 3000);
}
bootstrap();
""",
    "src/app.module.ts": """import { Module } from '@nestjs/common';
import { OrdersController } from './orders.controller';
@Module({ controllers: [OrdersController] })
export class AppModule {}
""",
    "src/orders.controller.ts": f"""import {{ Body, Controller, Get, HttpCode, NotFoundException, Param, Post }} from '@nestjs/common';
const FEE = 0;
@Controller('orders')
export class OrdersController {{
  @Get(':id')
  find(@Param('id') id: string) {{
    if (id !== '1') throw new NotFoundException('Order not found');
    return {ORDER};
  }}
  @Post()
  @HttpCode(201)
  create(@Body() body: any) {{
    return {{ data: {{ id: 3, total: body.items.reduce((s: number, i: any) => s + i.price, 0) + FEE }} }};
  }}
  @Get('boom/now')
  boom() {{ throw new Error('boom'); }}
}}
""",
}

NEXT = {
    "package.json": json.dumps({"name": "web", "private": True,
                                "scripts": {"build": "next build", "start": "next start"},
                                "dependencies": {"next": ARGS.next, "react": "^18.3.1", "react-dom": "^18.3.1"}}),
    "next.config.js": "module.exports = { eslint: { ignoreDuringBuilds: true } };\n",
    "app/layout.js": "export default function Layout({ children }) { return <html><body>{children}</body></html>; }\n",
    "app/page.js": "export default function Home() { return <main><h1>Pizza shop</h1></main>; }\n",
    "app/api/orders/[id]/route.js": f"""export const dynamic = 'force-dynamic';
const FEE = 0;
export async function GET(request, {{ params }}) {{
  const {{ id }} = await params;
  if (id !== '1') return Response.json({{ message: 'Order not found' }}, {{ status: 404 }});
  return Response.json({ORDER});
}}
""",
    "app/api/orders/route.js": """const FEE = 0;
export async function POST(request) {
  const body = await request.json();
  return Response.json({ data: { id: 3, total: body.items.reduce((s, i) => s + i.price, 0) + FEE } }, { status: 201 });
}
""",
    "app/api/old/route.js": "import { redirect } from 'next/navigation';\nexport function GET() { redirect('/'); }\n",
    "app/api/boom/route.js": "export const dynamic = 'force-dynamic';\nexport function GET() { throw new Error('boom'); }\n",
}

PAGES = {
    "package.json": json.dumps({"name": "spa", "private": True, "type": "module",
                                "scripts": {"build": "vite build", "preview": "vite preview --port 5173 --strictPort"},
                                "dependencies": {"react": "^18.3.1", "react-dom": "^18.3.1", "react-router-dom": "^6.26.0"},
                                "devDependencies": {"vite": "^5.4.0", "@vitejs/plugin-react": "^4.3.0",
                                                    "@playwright/test": ARGS.playwright}}),
    "vite.config.js": "import { defineConfig } from 'vite';\nimport react from '@vitejs/plugin-react';\nexport default defineConfig({ plugins: [react()] });\n",
    "playwright.config.js": "export default { use: { browserName: 'chromium' }, snapshotPathTemplate: '{testDir}/__snapshots__/{arg}{ext}' };\n",
    "index.html": '<!doctype html><html><body><div id="root"></div><script type="module" src="/src/main.jsx"></script></body></html>',
    "src/main.jsx": """import React from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, RouterProvider } from 'react-router-dom';
import Home from './Home';
import Orders from './Orders';
import Order from './Order';
const router = createBrowserRouter([
  { path: '/', element: <Home /> },
  { path: '/orders', element: <Orders /> },
  { path: '/orders/:id', element: <Order /> },
]);
createRoot(document.getElementById('root')).render(<RouterProvider router={router} />);
""",
    "src/Home.jsx": "export default function Home() { return <main><h1>Pizza shop</h1><a href=\"/orders\">Orders</a></main>; }\n",
    "src/Orders.jsx": "const FEE = 0;\nexport default function Orders() { return <main><h1>Orders</h1><ul><li>Order 1: {12 + FEE} EUR</li></ul></main>; }\n",
    "src/Order.jsx": "export default function Order() { return <main><h1>Order</h1></main>; }\n",
}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def sh(command, cwd, timeout=600, env=None):
    run = subprocess.run(command, cwd=cwd, shell=True, capture_output=True, text=True, timeout=timeout,
                         env={**os.environ, **(env or {})})
    if run.returncode != 0:
        raise RuntimeError(f"{command} failed:\n{run.stdout[-2000:]}\n{run.stderr[-2000:]}")
    return run.stdout


def start(command, cwd, port):
    proc = subprocess.Popen(command, cwd=cwd, shell=True, env={**os.environ, "PORT": str(port)},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(300):
        if proc.poll() is not None:
            raise RuntimeError(proc.stdout.read().decode())
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            time.sleep(0.5)
            return proc
        except OSError:
            time.sleep(0.2)
    stop(proc)  # never leave a server behind
    raise RuntimeError("the app did not start")


def stop(proc):
    import signal
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    proc.wait(timeout=20)


def probes(prefix):
    body = json.dumps({"items": [{"sku": "cola", "price": 3}, {"sku": "pie", "price": 9}]})
    rows = [("GET", f"{prefix}/orders/1", None), ("GET", f"{prefix}/orders/99", None), ("POST", f"{prefix}/orders", body)]
    return [{"probe_id": f"p{i}", "order": i, "method": m, "path": p, "template": p,
             "headers": {"content-type": "application/json"} if b else {}, "body": b} for i, (m, p, b) in enumerate(rows)]


def extra(label):
    if label == "express":
        return [("GET", "/old"), ("GET", "/boom"), ("GET", "/")]
    if label == "nestjs":
        return [("GET", "/api/orders/boom/now")]
    return [("GET", "/api/old"), ("GET", "/api/boom")]


def check_api(label, files, prefix, start_command, change, build=None):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"js-live-{label}-"))
    write(root, files)
    sh("npm install --no-audit --no-fund --silent", root)
    if build:
        sh(build, root)
    installed = json.loads(sh("npm ls --json --depth=0", root)).get("dependencies", {})
    versions = {name: meta.get("version") for name, meta in installed.items()}
    rows = probes(prefix)
    rows += [{"probe_id": f"x{i}", "order": 10 + i, "method": m, "path": p, "template": p, "headers": {}, "body": None}
             for i, (m, p) in enumerate(extra(label))]
    port = free_port()
    proc = start(start_command, root, port)
    origin = f"http://127.0.0.1:{port}"
    try:
        replay.prepare_target = lambda target: (origin, None)   # egress rules are not under test here
        recordings = Recordings(root.parent / f"rec-{root.name}")
        summary = replay.execute({"kind": "baseline", "check_id": "c1", "run_id": "run-b"}, {"origin": origin}, rows,
                                 settings={"disposable": True}, token=None, recordings=recordings, project_id="p1")
    finally:
        stop(proc)
    context = RevisionContext.from_directory(root)
    templates = default_registry().collect(Capability.CHARACTERIZATION_TESTS, context).records
    assert templates and templates[0].framework == label, f"{label}: template {templates}"
    check = {"check_id": "rc_live000000001", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, rows, {"run_id": "run-b", "summary": summary},
                          lambda run_id, pid: recordings.load("p1", "c1", run_id, pid, 1), {}, list(templates))
    tests = next(f for f in bundle["files"] if f["kind"] == "route_tests")
    (root / tests["path"]).parent.mkdir(parents=True, exist_ok=True)
    (root / tests["path"]).write_text(tests["content"])
    if not ARGS.quiet:
        print(tests["content"])
    junit = root / "junit.xml"

    def run_tests():
        proc = start(start_command, root, port)
        try:
            return subprocess.run(f"node --test --test-reporter=spec --test-reporter-destination=stdout "
                                  f"--test-reporter=junit --test-reporter-destination={junit} {tests['path']}",
                                  cwd=root, shell=True, capture_output=True, text=True,
                                  env={**os.environ, "BASE_URL": f"http://127.0.0.1:{port}"}, timeout=120)
        finally:
            stop(proc)

    base = run_tests()
    base_junit = junit.read_text() if junit.exists() else ""
    file, old, new = change
    (root / file).write_text((root / file).read_text().replace(old, new))
    if build:
        sh(build, root)
    candidate = run_tests()
    failed = [line.strip() for line in candidate.stdout.splitlines() if line.strip().startswith("✖")]
    print(f"--- {label} {versions}: {tests['tests']} tests; base exit {base.returncode}; candidate exit "
          f"{candidate.returncode}; failing on candidate: {failed[:6]}")
    if base.returncode != 0:
        print(base.stdout[-3000:], base.stderr[-2000:])
    return base.returncode == 0 and candidate.returncode != 0, base_junit


def check_pages():
    root = pathlib.Path(tempfile.mkdtemp(prefix="js-live-pages-"))
    write(root, PAGES)
    sh("npm install --no-audit --no-fund --silent", root)
    sh("npm run build --silent", root)
    context = RevisionContext.from_directory(root)
    pages = default_registry().collect(Capability.PAGE_ROUTES, context).records
    from regression.pages import page_tests
    file, skipped = page_tests(list(pages), "RegressionCheckLive0001", "http://127.0.0.1:5173")
    (root / file["path"]).parent.mkdir(parents=True, exist_ok=True)
    (root / file["path"]).write_text(file["content"])
    if not ARGS.quiet:
        print(file["content"])
    version = json.loads(sh("npm ls --json --depth=0", root))["dependencies"]["@playwright/test"]["version"]

    def run(update=False):
        proc = start("npx vite preview --host 127.0.0.1 --port 5173 --strictPort", root, 5173)  # localhost may be ::1
        try:
            return subprocess.run(f"npx playwright test {file['path']} --reporter=line{' --update-snapshots' if update else ''}",
                                  cwd=root, shell=True, capture_output=True, text=True, timeout=300,
                                  env={**os.environ, "BASE_URL": "http://127.0.0.1:5173"})
        finally:
            stop(proc)

    record, again = run(update=True), run()
    (root / "src/Orders.jsx").write_text((root / "src/Orders.jsx").read_text().replace("FEE = 0", "FEE = 1"))
    sh("npm run build --silent", root)
    changed = run()
    print(f"--- pages @playwright/test {version}: {file['tests']} tests, skipped {[s['probe'] for s in skipped]}; record "
          f"exit {record.returncode}; second base run exit {again.returncode}; after the change exit {changed.returncode}")
    for name, result in (("record", record), ("again", again)):
        if result.returncode:
            print(name, result.stdout[-2500:], result.stderr[-1500:])
    return record.returncode == 0 and again.returncode == 0 and changed.returncode != 0


def main() -> int:
    results = {}
    if "express" in ONLY:
        results["express"] = check_api("express", EXPRESS, "/api", "node src/server.js",
                                       ("src/routes/orders.js", "const FEE = 0", "const FEE = 1"))[0]
    if "nestjs" in ONLY:
        results["nestjs"] = check_api("nestjs", NEST, "/api", "node dist/main.js",
                                      ("src/orders.controller.ts", "const FEE = 0", "const FEE = 1"), build="npm run build --silent")[0]
    if "nextjs" in ONLY:
        results["nextjs"] = check_api("nextjs", NEXT, "/api", "npx next start -p $PORT",
                                      ("app/api/orders/[id]/route.js", "const FEE = 0", "const FEE = 1"),
                                      build="npx next build > /dev/null")[0]
    if "pages" in ONLY:
        results["pages"] = check_pages()
    print("\nRESULTS (base passes and candidate fails):", results)
    return 0 if results and all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
