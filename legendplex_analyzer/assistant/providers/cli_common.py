"""Running a command-line model program as a child process: empty working folder, clean environment, cancellation."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from ..usage import OUTSIDE
from .base import Options, ProviderError, clean_environment


def find_program(name: str, configured: str | None = None) -> str | None:
    if configured:
        p = Path(configured).expanduser()
        return str(p) if p.exists() else None
    return shutil.which(name)


def quick_run(args: list[str], timeout: float = 20.0) -> tuple[int, str]:
    """Run a short command (version or sign-in status) and return its exit code and combined output."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=clean_environment(),
                           stdin=subprocess.DEVNULL, cwd=tempfile.gettempdir())
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


class Workspace:
    """An empty temporary folder that is removed afterwards."""

    def __init__(self, prefix: str):
        self.path = Path(tempfile.mkdtemp(prefix=prefix))

    def __enter__(self) -> Path:
        return self.path

    def __exit__(self, *exc) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


def run_child(args: list[str], stdin_text: str, cwd: Path, options: Options, env_extra: dict | None = None,
              label: str = "The program") -> tuple[int, str, str, float]:
    """Run a child process with the prompt on standard input; stop it on cancellation or timeout."""
    env = clean_environment()
    env.update(env_extra or {})
    t0 = time.monotonic()
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=str(cwd), env=env, start_new_session=os.name != "nt")
    except OSError as exc:
        raise ProviderError(f"{label} could not be started.", "not_installed", str(exc)) from None

    def stop(force=False):
        try:
            if os.name == "nt":
                proc.terminate()  # TerminateProcess is also the Windows implementation of kill().
            else:
                os.killpg(proc.pid, signal.SIGKILL if force else signal.SIGTERM)
        except OSError:
            pass

    if options.cancel is not None:
        options.cancel.on_cancel(stop)
    try:
        # Preserve the approved UTF-8 bytes, including all line endings.
        if options.on_request:
            options.on_request(OUTSIDE)
        out, err = proc.communicate(stdin_text.encode("utf-8"), timeout=options.timeout)
    except subprocess.TimeoutExpired:
        stop()
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stop(force=True)
            proc.wait()
        raise ProviderError(f"{label} did not answer within {options.timeout:.0f} seconds.", "timeout") from None
    if options.cancel is not None and options.cancel.cancelled:
        raise ProviderError("The request was cancelled.", "cancelled")
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), time.monotonic() - t0
