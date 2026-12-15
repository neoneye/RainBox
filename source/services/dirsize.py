"""Run `native/dirsize`, the program that measures what a directory is made of.

It is a process of its own so that it can be killed: reading millions of files
must never be something the user has to wait out. `scan` is a generator of the
program's output lines (its JSON is described in native/dirsize/src/main.rs),
and the process lives no longer than the generator: closing it kills it. A
newer scan also ends the one before it, so there is never more than one.

The program is built on first use, and again when its source has changed.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

_CRATE = Path(__file__).resolve().parent.parent / "native" / "dirsize"
BINARY = _CRATE / "target" / "release" / "dirsize"

_build_lock = threading.Lock()
_current_lock = threading.Lock()
_current: subprocess.Popen | None = None


def _line(kind: str, **fields: str) -> bytes:
    return json.dumps({"type": kind, **fields}).encode() + b"\n"


def _needs_build() -> bool:
    try:
        built = BINARY.stat().st_mtime
    except OSError:
        return True
    sources = [_CRATE / "Cargo.toml", _CRATE / "src" / "main.rs"]
    return any(s.stat().st_mtime > built for s in sources)


def _build() -> Iterator[bytes]:
    """Build the program, saying so several times a second: the lines are also
    how a reader who has left is noticed."""
    cargo = shutil.which("cargo") or os.path.expanduser("~/.cargo/bin/cargo")
    if not os.path.exists(cargo):
        raise RuntimeError("the program that measures directories has to be "
                           "built, and Rust's cargo is not installed")
    # SDKROOT can name another SDK than the linker in use understands.
    env = {k: v for k, v in os.environ.items() if k != "SDKROOT"}
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen([cargo, "build", "--release", "--locked"], cwd=_CRATE,
                                env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            while True:
                try:
                    proc.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    yield _line("building")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if proc.returncode:
            log.seek(0)
            tail = log.read().decode(errors="replace").strip()[-600:]
            raise RuntimeError(f"cargo could not build native/dirsize: {tail}")
    os.utime(BINARY)   # also when cargo found nothing to change


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def scan(path: str) -> Iterator[bytes]:
    """The output lines of one scan of the directory at `path`, an absolute
    path. The last line is a `tree` or an `error`, unless it was stopped."""
    global _current
    try:
        with _build_lock:
            if _needs_build():
                yield from _build()
    except (OSError, RuntimeError) as exc:
        yield _line("error", error=str(exc))
        return
    with _current_lock:
        if _current is not None:
            _stop(_current)
        # At a low priority: everything else on the computer goes first.
        proc = _current = subprocess.Popen(
            ["nice", "-n", "10", str(BINARY), path], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        assert proc.stdout is not None
        last = b""
        for last in proc.stdout:
            yield last
        if not last.startswith((b'{"type":"tree"', b'{"type":"error"')):
            yield _line("error", error="the scan was stopped")
    finally:
        _stop(proc)
        if proc.stdout is not None:
            proc.stdout.close()
        with _current_lock:
            if _current is proc:
                _current = None
