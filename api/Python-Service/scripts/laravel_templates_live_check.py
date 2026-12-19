"""Live check of the Laravel characterization templates, PHPUnit and Pest
(plan @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md).

Takes a stock `laravel/laravel` project (`composer create-project laravel/laravel:^12 app`; add
`pestphp/pest` as a dev dependency to check the Pest template instead of PHPUnit), writes a small orders API into it,
serves it with `php -S` (the developer's role; the Developer Assistant never runs project code), records a baseline
with the regression check's replay runner, builds the bundle with the template the plugin picks for the project,
runs it on the base version (it must pass), then adds 1 to order totals and runs it again (it must fail).
`--php-image php:8.4-cli` serves and tests in that Docker image instead of the local `php`, for framework lines
older than the local PHP (Laravel 11 and 12 return 500 under PHP 8.6's `spl_object_hash` deprecation).

    python scripts/laravel_templates_live_check.py --app /path/to/laravel/project [--php-image php:8.4-cli]
"""
import argparse
import json
import pathlib
import re
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))
from agent.core.capability import Capability  # noqa: E402
from agent import default_registry  # noqa: E402
from agent.core.revision import RevisionContext  # noqa: E402
from regression import replay  # noqa: E402
from regression.characterize import build_bundle  # noqa: E402
from regression.recordings import Recordings  # noqa: E402

CONTROLLER = """<?php

namespace App\\Http\\Controllers;

use Illuminate\\Http\\JsonResponse;
use Illuminate\\Http\\RedirectResponse;
use Illuminate\\Http\\Request;

class OrderController extends Controller
{
    private const FEE = 0;

    public function show(string $id): JsonResponse
    {
        if ($id !== '1') {
            return response()->json(['message' => 'Order not found'], 404);
        }
        return response()->json(['data' => ['id' => 1, 'total' => 12 + self::FEE, 'note' => "O'Brien \\\\ said \\"hi\\"",
            'paid' => true, 'coupon' => null, 'items' => [['sku' => 'cola', 'price' => 3]], 'tags' => [],
            'dotted.key' => 1, 'updated_at' => now()->toIso8601String()], 'request_id' => bin2hex(random_bytes(8))]);
    }

    public function create(Request $request): JsonResponse
    {
        $items = $request->json('items');
        return response()->json(['data' => ['id' => 3, 'total' => array_sum(array_column($items, 'price')) + self::FEE]], 201);
    }

    public function old(): RedirectResponse
    {
        return redirect('/api/orders/1');
    }
}
"""

ROUTES = """<?php

use App\\Http\\Controllers\\OrderController;
use Illuminate\\Support\\Facades\\Route;

Route::get('/orders/{id}', [OrderController::class, 'show']);
Route::post('/orders', [OrderController::class, 'create']);
Route::get('/old', [OrderController::class, 'old']);
"""


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    args.add_argument("--app", required=True)
    args.add_argument("--php-image", default="", help="Docker image to run php in, such as php:8.4-cli")
    options = args.parse_args()
    root = pathlib.Path(options.app).resolve()
    image = options.php_image
    php = ["docker", "run", "--rm", "-v", f"{root}:{root}", "-w", str(root), image, "php"] if image else ["php"]
    (root / "app/Http/Controllers/OrderController.php").write_text(CONTROLLER)
    (root / "routes/api.php").write_text(ROUTES)
    bootstrap = root / "bootstrap/app.php"
    text = bootstrap.read_text()
    if "routes/api.php" not in text:   # Laravel 11+ skeletons route only web.php until `install:api`
        text = re.sub(r"web: __DIR__\.'/\.\./routes/web\.php',",
                      "web: __DIR__.'/../routes/web.php',\n        api: __DIR__.'/../routes/api.php',", text, count=1)
        bootstrap.write_text(text)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # PHP notices go to the log, as on a production server, so the baseline records only the app's responses.
    name = f"laravel-live-check-{port}"
    serve = (["docker", "run", "--rm", "--name", name, "-v", f"{root}:{root}", "-w", str(root),
              "-p", f"127.0.0.1:{port}:{port}", image, "php"] if image else ["php"]) + \
        ["-d", "display_errors=stderr", "-S", f"{'0.0.0.0' if image else '127.0.0.1'}:{port}", "-t", "public"]
    server = subprocess.Popen(serve, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(4 if image else 1.5)
    origin = f"http://127.0.0.1:{port}"
    body = json.dumps({"items": [{"sku": "cola", "price": 3}, {"sku": "pie", "price": 9}]})
    rows = [("GET", "/api/orders/1", None), ("GET", "/api/orders/99", None), ("POST", "/api/orders", body),
            ("GET", "/api/old", None)]
    probes = [{"probe_id": f"p{i}", "order": i, "method": m, "path": p, "template": p,
               "headers": {"content-type": "application/json", "accept": "application/json"} if b else
               {"accept": "application/json"}, "body": b} for i, (m, p, b) in enumerate(rows)]
    try:
        replay.prepare_target = lambda target: (origin, None)
        recordings = Recordings(root.parent / f"{root.name}-recordings")
        summary = replay.execute({"kind": "baseline", "check_id": "c1", "run_id": "run-b"}, {"origin": origin}, probes,
                                 settings={"disposable": True}, token=None, recordings=recordings, project_id="p1")
    finally:
        if image:
            subprocess.run(["docker", "stop", "-t", "1", name], capture_output=True)
        server.terminate()
    templates = default_registry().collect(Capability.CHARACTERIZATION_TESTS, RevisionContext.from_directory(root)).records
    laravel = [t for t in templates if t.framework == "laravel"]
    check = {"check_id": "rc_live000000001", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, probes, {"run_id": "run-b", "summary": summary},
                          lambda run_id, pid: recordings.load("p1", "c1", run_id, pid, 1), {}, laravel)
    tests = next(f for f in bundle["files"] if f["kind"] == "route_tests")
    (root / tests["path"]).parent.mkdir(parents=True, exist_ok=True)
    (root / tests["path"]).write_text(tests["content"])
    runner = laravel[0].runner
    command = php + ["vendor/bin/pest" if runner == "pest" else "vendor/bin/phpunit", "tests/Characterization"]
    run = lambda: subprocess.run(command, cwd=root, capture_output=True, text=True)
    base = run()
    controller = root / "app/Http/Controllers/OrderController.php"
    controller.write_text(controller.read_text().replace("FEE = 0", "FEE = 1"))
    candidate = run()
    controller.write_text(controller.read_text().replace("FEE = 1", "FEE = 0"))
    lock = json.loads((root / "composer.lock").read_text())
    versions = {p["name"]: p["version"] for p in lock["packages"] + lock.get("packages-dev", [])
                if p["name"] in ("laravel/framework", "phpunit/phpunit", "pestphp/pest")}
    print(f"--- laravel {runner} {versions} on {image or 'local php'}: {tests['tests']} tests; base exit {base.returncode}; "
          f"candidate exit {candidate.returncode}")
    if base.returncode:
        print(base.stdout[-3000:], base.stderr[-2000:])
    print("candidate:", "\n".join(line for line in candidate.stdout.splitlines()
                                  if "Failed" in line or "Tests:" in line))
    ok = base.returncode == 0 and candidate.returncode != 0
    print("\nRESULTS (base passes and candidate fails):", {f"laravel-{runner}": ok})
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
