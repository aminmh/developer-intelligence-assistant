"""The API image starts without a checkout, and the Compose mounts hide nothing the image installs.

These read the build files only; they do not build the image.
"""
from __future__ import annotations

import json
import re

import pytest
import yaml

from tests.test_modules_registry import APP

SERVICE = APP.parent
COMPOSE = SERVICE.parent / "docker-compose.yml"

pytestmark = pytest.mark.skipif(
    not (SERVICE / "Dockerfile").is_file(), reason="only app/ is in the container, without the build files")


def _dockerfile() -> str:
    return (SERVICE / "Dockerfile").read_text(encoding="utf-8")


def _mounts() -> dict[str, str]:
    volumes = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["python-api"]["volumes"]
    return {target.rstrip("/"): source.rstrip("/") for source, target in (v.split(":")[:2] for v in volumes)}


def test_image_has_the_app_where_compose_mounts_it():
    text = _dockerfile()

    assert _mounts()["/app"] == "./Python-Service/app"
    assert re.findall(r"^WORKDIR (\S+)$", text, re.M) == ["/app"]
    assert re.search(r"^COPY app/ \./$", text, re.M)
    assert not re.search(r"^COPY \. ", text, re.M)
    assert '"uvicorn", "main:app"' in text and (APP / "main.py").is_file()


def test_php_mounts_leave_the_installed_dependencies_visible():
    assert "cd /opt/php-cli && composer install" in _dockerfile()
    under_php_cli = {target for target in _mounts() if target.startswith("/opt/php-cli")}

    assert under_php_cli == {"/opt/php-cli/bin", "/opt/php-cli/src"}


def test_pytorch_is_the_cpu_build_and_is_installed_before_the_requirements():
    text = _dockerfile()
    cpu = text.index("--index-url https://download.pytorch.org/whl/cpu")

    assert cpu < text.index("pip install -r requirements.txt") < text.index("assert torch.version.cuda is None")


def test_local_run_data_stays_out_of_the_image():
    ignored = (SERVICE / ".dockerignore").read_text(encoding="utf-8").splitlines()

    for path in ("app/data/", "app/downloads/", "app/logs/", "app/snapshots/", "app/tmp/", "app/workspaces/",
                 "**/.env", "**/.env.*"):
        assert path in ignored, path
    # On Linux root owns part of that data. With a wildcard in an exception, Docker reads the ignored folders too.
    assert [line for line in ignored if line.startswith("!") and "*" in line] == []


def test_our_own_code_comes_after_every_download():
    """Docker repeats every step below a changed file, and some hosts are slow or refuse a region."""
    steps = re.split(r"^(?=[A-Z]+ )", re.sub(r"\\\n", " ", _dockerfile()), flags=re.M)
    own = [number for number, step in enumerate(steps) if re.match(r"COPY (app/|php/) ", step)]
    downloads = [number for number, step in enumerate(steps)
                 if re.match(r"RUN ", step) and re.search(r"\b(curl|pip install|npm ci|composer install|apt-get|download\()", step)]

    assert len(own) == 2 and max(downloads) < min(own)


def test_no_php_package_comes_from_a_host_that_refuses_regions():
    lock = json.loads((SERVICE / "php/lsp/composer.lock").read_text(encoding="utf-8"))
    packages = {package["name"]: package for package in lock["packages"]}

    assert "gitlab.com" not in json.dumps([[package.get("source"), package["dist"]] for package in packages.values()])
    local = packages["dantleech/argument-resolver"]["dist"]
    assert local["type"] == "path" and (SERVICE / "php/lsp" / local["url"] / "lib/ArgumentResolver.php").is_file()
    worker = (SERVICE.parent / "analyzer-worker/Dockerfile").read_text(encoding="utf-8")
    assert "COPY Python-Service/php/lsp/packages/ /opt/php-lsp/packages/" in worker
