"""Laravel route table from PHP facts + project-profile tests.

Routes are read by ``routes_from_facts`` over the ``php-facts-5`` export (the
regex route parser is gone; spec: language-fact-producers, rule 1).
"""

import json
import shutil
from pathlib import Path

import pytest

from agent.plugins.frameworks.laravel import LaravelFrameworkPlugin


def _php_cli_available() -> bool:
    from infra.settings import settings

    return shutil.which("php") is not None and Path(settings.php_cli_root, "bin", "project-inspect").is_file()


needs_php = pytest.mark.skipif(not _php_cli_available(), reason="PHP CLI tools are not installed here")


def parse_routes(tmp_path, source: str, name: str = "web.php") -> list[dict]:
    """``route:list`` rows for one route file, through the facts export."""
    from agent.core.facts import PhpFacts
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.routes_from_facts import provide_routes, route_table
    from infra.php_cli import PhpCli

    (tmp_path / "routes").mkdir(parents=True, exist_ok=True)
    (tmp_path / "routes" / name).write_text(source, encoding="utf-8")
    (tmp_path / "composer.json").write_text(json.dumps({"require": {"laravel/framework": "^12.0"}}), encoding="utf-8")
    facts = PhpFacts(PhpCli().inspect_facts(str(tmp_path)))
    return route_table(provide_routes(RevisionContext.from_directory(tmp_path), facts))

_AUTH_FILE = """<?php
use App\\Http\\Controllers\\Auth\\AuthenticationController;
use Illuminate\\Support\\Facades\\Route;

Route::middleware('guest')->group(function () {
    Route::get('/register', [AuthenticationController::class, 'showRegisterForm'])->name('register');
    Route::post('/register', [AuthenticationController::class, 'register']);
});

Route::post('/logout', [AuthenticationController::class, 'logout'])->middleware('auth')->name('logout');
Route::get('/dashboard', [AuthenticationController::class, 'dashboard'])->middleware('auth')->name('dashboard');
"""

_COMPLEX_FILE = """<?php
use Illuminate\\Support\\Facades\\Route;

Route::prefix('api')->middleware('auth:sanctum')->group(function () {
    Route::post('/payments', [PaymentController::class, 'charge'])->name('payments.charge');
    Route::prefix('v1')->group(function () {
        Route::get('/users/{id}', [UserController::class, 'show']);
    });
});

Route::resource('users', UserController::class);
Route::apiResource('posts', 'App\\Http\\Controllers\\PostController');
Route::view('/about', 'pages.about')->name('about');
Route::redirect('/old', '/new');
Route::match(['get', 'post'], '/multi', [XController::class, 'handle']);
Route::get('/closure', function () { return view('x'); });
Route::delete('/items/{id}', [ItemController::class, 'destroy'])->middleware(['auth', 'admin']);
"""


@needs_php
class TestParseAuthFile:
    @pytest.fixture(autouse=True)
    def _routes(self, tmp_path):
        self.routes = parse_routes(tmp_path, _AUTH_FILE)

    def test_counts_all_routes(self):
        assert len(self.routes) == 4

    def test_uri_and_action(self):
        by_uri = {}
        for r in self.routes:
            by_uri.setdefault(r["uri"], []).append(r)
        assert by_uri["/register"][0]["method"] == "GET"
        assert "AuthenticationController@showRegisterForm" in by_uri["/register"][0]["action"]
        assert by_uri["/register"][1]["method"] == "POST"

    def test_names_parsed(self):
        register = [r for r in self.routes if r["uri"] == "/register" and r["method"] == "GET"]
        assert register and register[0]["name"] == "register"
        logout = [r for r in self.routes if r["uri"] == "/logout"]
        assert logout and logout[0]["name"] == "logout"

    def test_middleware_parsed(self):
        mw = {r["uri"]: r["middleware"] for r in self.routes}
        # routes/web.php loads under the "web" group; group middleware now applies too
        assert mw["/logout"] == ["web", "auth"]
        assert mw["/register"] == ["web", "guest"]


@needs_php
class TestParseComplexFile:
    @pytest.fixture(autouse=True)
    def _routes(self, tmp_path):
        self.routes = parse_routes(tmp_path, _COMPLEX_FILE)

    def test_prefix_group_applied(self):
        by_uri = {r["uri"]: r for r in self.routes}
        assert "/api/payments" in by_uri
        assert by_uri["/api/payments"]["method"] == "POST"
        assert "PaymentController@charge" in by_uri["/api/payments"]["action"]
        # nested v1 prefix
        assert "/api/v1/users/{id}" in by_uri

    def test_resource_expansion(self):
        uris = {r["uri"] for r in self.routes}
        assert "/users" in uris
        assert "/users/{user}" in uris  # Laravel names the parameter after the singular resource
        assert "/posts" in uris

    def test_view_redirect_match(self):
        # Route::view / Route::redirect serve no handler code: GET routes without an action
        by_uri = {r["uri"]: r for r in self.routes}
        assert by_uri["/about"]["method"] == "GET" and by_uri["/about"]["name"] == "about"
        assert by_uri["/old"]["method"] == "GET" and by_uri["/old"]["action"] == "closure"

    def test_match_expands_methods(self):
        multi = [r for r in self.routes if r["uri"] == "/multi"]
        assert {r["method"] for r in multi} == {"GET", "POST"}

    def test_closure(self):
        closure = [r for r in self.routes if r["uri"] == "/closure"]
        assert closure and closure[0]["action"] == "closure"

    def test_no_duplicate_routes(self):
        assert len(self.routes) == len({(r["method"], r["uri"]) for r in self.routes})


class TestLaravelPluginAnalyze:
    @needs_php
    def test_analyze_routes_data(self, tmp_path):
        (tmp_path / "routes").mkdir(parents=True)
        (tmp_path / "routes" / "web.php").write_text(_AUTH_FILE, encoding="utf-8")
        (tmp_path / "composer.json").write_text(
            json.dumps({"require": {"laravel/framework": "^12.0"}}), encoding="utf-8"
        )
        plugin = LaravelFrameworkPlugin()
        from agent.core.workspace import Workspace

        result = plugin.analyze(Workspace(tmp_path))
        assert result.data["routes"]
        assert len(result.data["routes"]) == 4
        assert result.to_dict()["data"]["routes"]

    @needs_php
    def test_offline_analyze_still_reads_routes_from_facts(self, tmp_path):
        (tmp_path / "routes").mkdir(parents=True)
        (tmp_path / "routes" / "web.php").write_text(_AUTH_FILE, encoding="utf-8")
        (tmp_path / "composer.json").write_text(
            json.dumps({"require": {"laravel/framework": "^12.0"}}), encoding="utf-8"
        )
        from agent.core.workspace import Workspace

        result = LaravelFrameworkPlugin().analyze(Workspace(tmp_path), runtime_routes=False)
        assert {r["source"] for r in result.data["routes"]} == {"facts"}
        assert len(result.data["routes"]) == 4

    def test_without_facts_the_slices_are_empty_and_a_warning_says_why(self, tmp_path, monkeypatch):
        (tmp_path / "routes").mkdir(parents=True)
        (tmp_path / "routes" / "web.php").write_text(_AUTH_FILE, encoding="utf-8")
        (tmp_path / "composer.json").write_text(
            json.dumps({"require": {"laravel/framework": "^12.0"}}), encoding="utf-8"
        )
        import agent.core.facts as facts_module
        from agent.core.workspace import Workspace

        monkeypatch.setattr(facts_module, "facts_for_workspace", lambda *_args, **_kw: None)
        result = LaravelFrameworkPlugin().analyze(Workspace(tmp_path), runtime_routes=False)
        assert result.data["routes"] == [] and result.data["models"] == [] and result.data["controllers"] == []
        assert any(f.kind == "warning" and "PHP facts are unavailable" in f.message for f in result.findings)

    def test_detect_nested_root(self, tmp_path):
        inner = tmp_path / "Archive"
        inner.mkdir()
        (inner / "composer.json").write_text(
            json.dumps({"require": {"laravel/framework": "^11.0"}}), encoding="utf-8"
        )
        (inner / "artisan").write_text("<?php\n", encoding="utf-8")
        plugin = LaravelFrameworkPlugin()
        from agent.core.types import Project

        det = plugin.detect(Project.from_path(tmp_path))
        assert det.name == "laravel"
        assert det.version == "11.0.0"          # lowest version ^11.0 allows; no composer.lock
        assert det.confidence == 0.99


@needs_php
class TestParseDirectory:
    def test_files_tagged(self, tmp_path):
        r = parse_routes(tmp_path, _AUTH_FILE)
        assert all(x["file"] == "routes/web.php" for x in r)


# A project that builds the route file's path in a helper, as koel does (spec graph-gaps, clauses 6-7).
_HELPER_PROVIDER = """<?php
namespace App\\Providers;
use Illuminate\\Support\\Facades\\Route;
class RouteServiceProvider {
    public static function load(string $type): void {
        Route::group([], base_path(sprintf('routes/%s.base.php', $type)));
        Route::middleware('api')->group(base_path('routes/hooks.php'));
    }
}
"""


def _records(tmp_path, files: dict[str, str]) -> dict[str, object]:
    from agent.core.facts import PhpFacts
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.routes_from_facts import provide_routes
    from infra.php_cli import PhpCli

    for name, source in {"composer.json": json.dumps({"require": {"laravel/framework": "^12.0"}}), **files}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source, encoding="utf-8")
    facts = PhpFacts(PhpCli().inspect_facts(str(tmp_path)))
    records = provide_routes(RevisionContext.from_directory(tmp_path), facts)
    return {f"{method} {record.path}": record for record in records for method in record.methods}


def _route_file(*lines: str) -> str:
    return "<?php\nuse Illuminate\\Support\\Facades\\Route;\n" + "\n".join(lines) + "\n"


@needs_php
def test_unreached_route_files_are_assumed(tmp_path):
    found = _records(tmp_path, {
        "app/Providers/RouteServiceProvider.php": _HELPER_PROVIDER,
        "routes/hooks.php": _route_file("Route::post('hooks/paid', 'HookController@paid');"),
        "routes/api.base.php": _route_file(
            "Route::prefix('api')->middleware('auth')->group(function () {",
            "    Route::get('songs', 'SongController@index');",
            "    require __DIR__.'/parts/albums.php';",
            "});",
            "Route::match(['get', 'post'], 'hooks/paid', 'OldHookController@paid');"),
        "routes/parts/albums.php": _route_file("Route::get('albums', 'AlbumController@index');"),
        "routes/console.php": "<?php\nuse Illuminate\\Support\\Facades\\Artisan;\nArtisan::command('hi', function () {});\n",
    })

    assert {name: record.load for name, record in found.items()} == {
        "POST /hooks/paid": "traced", "GET /hooks/paid": "assumed", "GET /api/songs": "assumed", "GET /api/albums": "assumed"}
    assert found["POST /hooks/paid"].handler.endswith("\\HookController::paid")     # a traced route is never replaced
    # Read as written: the attributes of its own file, also for a file it loads.
    assert found["GET /api/songs"].middleware == found["GET /api/albums"].middleware == ("auth",)
    assert found["GET /api/albums"].file == "routes/parts/albums.php"


@needs_php
def test_a_project_loaded_the_usual_way_has_no_assumed_routes(tmp_path):
    found = _records(tmp_path, {
        "routes/web.php": _route_file("Route::get('/', 'HomeController@index');", "require __DIR__.'/auth.php';"),
        "routes/api.php": _route_file("Route::get('songs', 'SongController@index');"),
        "routes/auth.php": _route_file("Route::get('login', 'LoginController@show');"),
    })
    assert set(found) == {"GET /", "GET /login", "GET /api/songs"}
    assert {record.load for record in found.values()} == {"traced"}


@needs_php
def test_a_file_nothing_loads_is_dead_code_when_every_loader_is_followed(tmp_path):
    provider = _HELPER_PROVIDER.replace("sprintf('routes/%s.base.php', $type)", "'routes/pages.php'")
    files = {"app/Providers/RouteServiceProvider.php": provider,
             "routes/pages.php": _route_file("Route::get('home', 'HomeController@index');"),
             "routes/old.php": _route_file("Route::get('old', 'OldController@index');")}
    found = _records(tmp_path, files)
    # `Route::group([], <file>)`: an empty list of attributes is still followed.
    assert {name: record.load for name, record in found.items()} == {"GET /home": "traced"}

    # A loop over the folder may load any of them.
    looped = provider.replace("Route::middleware(", "foreach (glob(base_path('routes/*.php')) as $file) { require $file; }\n        Route::middleware(")
    found = _records(tmp_path, {**files, "app/Providers/RouteServiceProvider.php": looped})
    assert {name: record.load for name, record in found.items()} == {"GET /home": "traced", "GET /old": "assumed"}


@needs_php
def test_route_files_that_load_each_other_are_read_once(tmp_path):
    found = _records(tmp_path, {
        "app/Providers/RouteServiceProvider.php": _HELPER_PROVIDER,
        "routes/hooks.php": _route_file("Route::post('hooks/paid', 'HookController@paid');"),
        "routes/a.php": _route_file("Route::get('a', 'AController@index');", "require __DIR__.'/b.php';"),
        "routes/b.php": _route_file("Route::get('b', 'BController@index');", "require __DIR__.'/a.php';"),
    })
    assert {name for name, record in found.items() if record.load == "assumed"} == {"GET /a", "GET /b"}
