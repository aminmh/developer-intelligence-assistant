"""Live check of the Symfony WebTestCase characterization template
(plan @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md).

Takes a Composer project folder that already has symfony/framework-bundle, symfony/runtime, symfony/yaml,
symfony/dotenv, symfony/browser-kit, symfony/string and phpunit/phpunit installed (Flex is not needed, but without it
pin every symfony/* package to the minor under test, or Composer mixes in 8.x components), writes a small orders app
into it, serves it with `php -S` (the developer's role; the Developer Assistant never runs project code), records
a baseline with the regression check's replay runner, builds the bundle with the Symfony template, runs it with
PHPUnit on the base version (it must pass), then adds 1 to order totals and runs it again (it must fail).

    python scripts/symfony_template_live_check.py --app /path/to/composer/project
"""
import argparse
import json
import os
import pathlib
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

FILES = {
    ".env": "APP_ENV=dev\nAPP_SECRET=not-secret\n",
    ".env.test": "APP_ENV=test\nKERNEL_CLASS=App\\\\Kernel\n",
    "phpunit.xml.dist": """<?xml version="1.0"?>
<phpunit bootstrap="tests/bootstrap.php" colors="false">
  <php><server name="KERNEL_CLASS" value="App\\Kernel" force="true"/><server name="APP_ENV" value="test" force="true"/></php>
  <testsuites><testsuite name="all"><directory>tests</directory></testsuite></testsuites>
</phpunit>
""",
    "tests/bootstrap.php": "<?php\nrequire dirname(__DIR__).'/vendor/autoload.php';\n"
                           "(new Symfony\\Component\\Dotenv\\Dotenv())->bootEnv(dirname(__DIR__).'/.env');\n",
    "config/packages/framework.yaml": "framework:\n  secret: '%env(APP_SECRET)%'\n  test: '%kernel.debug%'\n  http_method_override: false\n",
    "config/routes.yaml": "controllers:\n  resource: '../src/Controller/'\n  type: attribute\n",
    "config/services.yaml": "services:\n  _defaults: { autowire: true, autoconfigure: true }\n  App\\:\n    resource: '../src/'\n    exclude: '../src/Kernel.php'\n",
    "src/Kernel.php": """<?php
namespace App;
use Symfony\\Bundle\\FrameworkBundle\\Kernel\\MicroKernelTrait;
use Symfony\\Component\\HttpKernel\\Kernel as BaseKernel;
class Kernel extends BaseKernel { use MicroKernelTrait;
  public function registerBundles(): iterable { yield new \\Symfony\\Bundle\\FrameworkBundle\\FrameworkBundle(); } }
""",
    "public/index.php": """<?php
use App\\Kernel;
use Symfony\\Component\\HttpFoundation\\Request;
require dirname(__DIR__).'/vendor/autoload.php';
(new Symfony\\Component\\Dotenv\\Dotenv())->bootEnv(dirname(__DIR__).'/.env');
$kernel = new Kernel($_SERVER['APP_ENV'], false);
$request = Request::createFromGlobals();
$response = $kernel->handle($request);
$response->send();
$kernel->terminate($request, $response);
""",
    "src/Controller/OrderController.php": """<?php
namespace App\\Controller;
use Symfony\\Component\\HttpFoundation\\JsonResponse;
use Symfony\\Component\\HttpFoundation\\RedirectResponse;
use Symfony\\Component\\HttpFoundation\\Request;
use Symfony\\Component\\Routing\\Attribute\\Route;
class OrderController {
  private const FEE = 0;
  #[Route('/api/orders/{id}', methods: ['GET'])]
  public function show(string $id): JsonResponse {
    if ($id !== '1') { return new JsonResponse(['message' => 'Order not found'], 404); }
    return new JsonResponse(['data' => ['id' => 1, 'total' => 12 + self::FEE, 'note' => "O'Brien \\\\ said \\"hi\\"",
      'paid' => true, 'coupon' => null, 'items' => [['sku' => 'cola', 'price' => 3]], 'tags' => [], 'dotted.key' => 1,
      'updated_at' => date(DATE_ATOM)], 'request_id' => bin2hex(random_bytes(8))]);
  }
  #[Route('/api/orders', methods: ['POST'])]
  public function create(Request $request): JsonResponse {
    $items = json_decode($request->getContent(), true)['items'];
    return new JsonResponse(['data' => ['id' => 3, 'total' => array_sum(array_column($items, 'price')) + self::FEE]], 201);
  }
  #[Route('/old', methods: ['GET'])]
  public function old(): RedirectResponse { return new RedirectResponse('/api/orders/1'); }
}
""",
}


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    args.add_argument("--app", required=True)
    root = pathlib.Path(args.parse_args().app).resolve()
    for name, text in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    composer = json.loads((root / "composer.json").read_text())
    composer["autoload"] = {"psr-4": {"App\\": "src/"}}
    (root / "composer.json").write_text(json.dumps(composer, indent=2))
    subprocess.run(["composer", "dump-autoload", "--no-plugins", "-q"], cwd=root, check=True)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # PHP notices go to the log, as on a production server: under a newer PHP, older Symfony minors print
    # "Deprecated" notices into the page, which the baseline would record and the in-kernel test never sees.
    server = subprocess.Popen(["php", "-d", "display_errors=stderr", "-S", f"127.0.0.1:{port}", "-t", "public"], cwd=root,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    origin = f"http://127.0.0.1:{port}"
    body = json.dumps({"items": [{"sku": "cola", "price": 3}, {"sku": "pie", "price": 9}]})
    rows = [("GET", "/api/orders/1", None), ("GET", "/api/orders/99", None), ("POST", "/api/orders", body), ("GET", "/old", None)]
    probes = [{"probe_id": f"p{i}", "order": i, "method": m, "path": p, "template": p,
               "headers": {"content-type": "application/json"} if b else {}, "body": b} for i, (m, p, b) in enumerate(rows)]
    try:
        replay.prepare_target = lambda target: (origin, None)
        recordings = Recordings(root.parent / "symfony-recordings")
        summary = replay.execute({"kind": "baseline", "check_id": "c1", "run_id": "run-b"}, {"origin": origin}, probes,
                                 settings={"disposable": True}, token=None, recordings=recordings, project_id="p1")
    finally:
        server.terminate()
    templates = default_registry().collect(Capability.CHARACTERIZATION_TESTS, RevisionContext.from_directory(root)).records
    symfony = [t for t in templates if t.framework == "symfony"]
    check = {"check_id": "rc_live000000001", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, probes, {"run_id": "run-b", "summary": summary},
                          lambda run_id, pid: recordings.load("p1", "c1", run_id, pid, 1), {}, symfony)
    tests = next(f for f in bundle["files"] if f["kind"] == "route_tests")
    (root / tests["path"]).parent.mkdir(parents=True, exist_ok=True)
    (root / tests["path"]).write_text(tests["content"])
    run = lambda: subprocess.run(["php", "vendor/bin/phpunit", "tests/Characterization"], cwd=root, capture_output=True, text=True)
    base = run()
    controller = root / "src/Controller/OrderController.php"
    controller.write_text(controller.read_text().replace("FEE = 0", "FEE = 1"))
    candidate = run()
    controller.write_text(controller.read_text().replace("FEE = 1", "FEE = 0"))
    lock = json.loads((root / "composer.lock").read_text())
    versions = {p["name"]: p["version"] for p in lock["packages"] + lock.get("packages-dev", [])
                if p["name"] in ("symfony/framework-bundle", "phpunit/phpunit")}
    print(f"--- symfony {versions}: {tests['tests']} tests; base exit {base.returncode}; candidate exit {candidate.returncode}")
    if base.returncode:
        print(base.stdout[-3000:])
    print("candidate:", "\n".join(line for line in candidate.stdout.splitlines() if "Failed" in line or "Tests:" in line))
    ok = base.returncode == 0 and candidate.returncode != 0
    print("\nRESULTS (base passes and candidate fails):", {"symfony": ok})
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
