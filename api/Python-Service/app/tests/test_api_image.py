"""The API image starts without a checkout, and the Compose mounts hide nothing the image installs.

These read the build files only; they do not build the image.
"""
from __future__ import annotations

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
