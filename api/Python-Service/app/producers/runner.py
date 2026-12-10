"""Shared runner for native-process producers and analyzers.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 10-11. Generalized from the
Semgrep sandbox in ``static_rules/engine.py``. Every process started here gets:

- fixed, application-owned arguments (the caller builds the command; nothing comes from the project);
- an environment built from scratch: ``PATH``, locale, and an empty ``HOME`` and XDG folders under a
  private temporary directory, so no host secret or user configuration reaches the child;
- CPU, address-space, file-size and open-file limits, and a wall-clock kill of its whole process group;
- stdout written to a capped file and read back only within the cap.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
from typing import Callable, Mapping, Sequence

DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
STDERR_BYTES = 64_000


class RunnerError(RuntimeError):
    """The process could not start or did not finish within its limits.

    ``kind`` is ``start``, ``timeout`` or ``output_limit``.
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Limits:
    timeout_seconds: float
    output_bytes: int
    cpu_seconds: int | None = None
    memory_bytes: int | None = None
    open_files: int = 256

    def preexec(self) -> Callable[[], None]:
        cpu = self.cpu_seconds if self.cpu_seconds is not None else int(self.timeout_seconds) + 5
        memory = self.memory_bytes
        output = self.output_bytes
        files = self.open_files

        def apply() -> None:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
            if memory is not None:
                resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
            resource.setrlimit(resource.RLIMIT_FSIZE, (output, output))
            resource.setrlimit(resource.RLIMIT_NOFILE, (files, files))

        return apply


@dataclass(frozen=True)
class RunResult:
    command: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: bytes


def clean_env(home: Path, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """An environment with nothing inherited from the host except ``PATH``."""
    home.mkdir(parents=True, exist_ok=True)
    env = {"PATH": os.environ.get("PATH") or DEFAULT_PATH, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "HOME": str(home), "TMPDIR": str(home)}
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        folder = home / name.lower()
        folder.mkdir(exist_ok=True)
        env[name] = str(folder)
    env.update(extra or {})
    return env


def run_to_file(command: Sequence[str], *, cwd: Path | str | None, env: Mapping[str, str], stdout_path: Path,
                limits: Limits, stderr_path: Path | None = None) -> int:
    """Start ``command`` under ``limits`` with stdout in ``stdout_path``; return its exit code.

    Raises ``RunnerError`` when the process cannot start or exceeds its time limit (its process
    group is killed). The file-size limit stops a process that writes more than ``output_bytes``.
    """
    posix = os.name == "posix"
    try:
        with stdout_path.open("wb") as stdout:
            stderr = stderr_path.open("wb") if stderr_path is not None else subprocess.DEVNULL
            try:
                process = subprocess.Popen(
                    list(command), cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                    start_new_session=posix, preexec_fn=limits.preexec() if posix else None,
                )
                try:
                    return process.wait(timeout=limits.timeout_seconds)
                except subprocess.TimeoutExpired as exc:
                    if posix:
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
                    raise RunnerError("timeout", f"exceeded its {limits.timeout_seconds:g} second time limit") from exc
            finally:
                if stderr_path is not None:
                    stderr.close()
    except OSError as exc:
        raise RunnerError("start", f"could not start: {exc}") from exc


def run_native(command: Sequence[str], *, limits: Limits, cwd: Path | str | None = None,
               env_extra: Mapping[str, str] | None = None) -> RunResult:
    """Run ``command`` sandboxed and return its captured output.

    Raises ``RunnerError`` on start failure, timeout, or when stdout reached the output limit.
    """
    with tempfile.TemporaryDirectory(prefix="producer-") as scratch:
        root = Path(scratch)
        stdout_path = root / "stdout"
        stderr_path = root / "stderr"
        returncode = run_to_file(command, cwd=cwd, env=clean_env(root / "home", env_extra),
                                 stdout_path=stdout_path, stderr_path=stderr_path, limits=limits)
        size = stdout_path.stat().st_size if stdout_path.exists() else 0
        if size >= limits.output_bytes or returncode == -getattr(signal, "SIGXFSZ", -1):
            raise RunnerError("output_limit", f"output reached its {limits.output_bytes} byte limit")
        stdout = stdout_path.read_bytes() if stdout_path.exists() else b""
        with stderr_path.open("rb") if stderr_path.exists() else open(os.devnull, "rb") as handle:
            stderr = handle.read(STDERR_BYTES)
    return RunResult(command=tuple(command), returncode=returncode, stdout=stdout, stderr=stderr)
