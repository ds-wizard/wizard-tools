"""Running an external tool (Pandoc, Graphviz, d2, rsvg-convert) on bytes in, bytes out."""
from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import threading
import typing

from . import consts


#: how much of the end of stderr goes into the error message
STDERR_LIMIT = 64 * 1024
#: how long to wait for the pipes to close once the process has ended
_DRAIN_TIMEOUT = 5
_CHUNK_SIZE = 64 * 1024


class ProcessError(Exception):

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def find_tool(name: str, env: dict[str, str] | None = None) -> str:
    """Full path of a tool given by its name, searched only in absolute folders of PATH.

    The search of the system may start in the current folder, which can be a template project.
    """
    if pathlib.Path(name).name != name:
        return name
    for folder in map(pathlib.Path, os.get_exec_path(env)):
        if folder.is_absolute() and (path := shutil.which(str(folder / name))):
            return path
    raise FileNotFoundError(name)


def run_process(args: list[str], *, workdir: str, input_data: bytes,
                timeout: float | None = None, max_output: int | None = None,
                env: dict[str, str] | None = None) -> bytes:
    """Feed `input_data` to the process and return its stdout.

    The process runs in its own process group (POSIX), so a timeout or an output over
    `max_output` bytes (stdout or stderr) stops also whatever it started.
    """
    try:
        proc = subprocess.Popen([find_tool(args[0], env), *args[1:]], cwd=workdir, env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except FileNotFoundError as e:
        raise ProcessError(f'Executable "{args[0]}" not found, is it installed?') from e
    stdout = _Reader(proc, typing.cast('typing.IO[bytes]', proc.stdout), max_output)
    stderr = _Reader(proc, typing.cast('typing.IO[bytes]', proc.stderr), max_output,
                     keep_tail=STDERR_LIMIT)
    # a separate thread, so a process that never reads its stdin cannot outlive the timeout
    writer = threading.Thread(target=_write, args=(proc, input_data), daemon=True)
    writer.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as e:
        _kill(proc)
        raise ProcessError(f'Exceeded the time limit of {timeout} seconds and was stopped') from e
    except BaseException:
        _kill(proc)
        raise
    finally:
        for thread in (writer, stdout.thread, stderr.thread):
            thread.join(_DRAIN_TIMEOUT)
    if stdout.overflow or stderr.overflow:
        raise ProcessError(f'Produced more than {max_output} bytes of output and was stopped')
    if proc.returncode != consts.EXIT_SUCCESS:
        message = bytes(stderr.data).decode(consts.DEFAULT_ENCODING, 'replace').strip()
        raise ProcessError(f'Failed to execute (exit code: {proc.returncode}): {message}')
    return bytes(stdout.data)


class _Reader:
    """Drains one pipe in a thread, stopping the process when it writes too much."""

    def __init__(self, proc: subprocess.Popen, stream: typing.IO[bytes],
                 limit: int | None, keep_tail: int | None = None):
        self.proc = proc
        self.stream = stream
        self.limit = limit
        self.keep_tail = keep_tail
        self.data = bytearray()
        self.overflow = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        total = 0
        with self.stream:
            while chunk := self.stream.read1(_CHUNK_SIZE):  # ty: ignore[missing-attribute]
                total += len(chunk)
                if self.limit is not None and total > self.limit:
                    if not self.overflow:
                        self.overflow = True
                        _signal_kill(self.proc)
                    continue  # keep draining until the pipe closes
                self.data.extend(chunk)
                if self.keep_tail is not None and len(self.data) > self.keep_tail:
                    del self.data[:-self.keep_tail]


def _write(proc: subprocess.Popen, data: bytes):
    stdin = typing.cast('typing.IO[bytes]', proc.stdin)
    # the process may end (or be killed) without reading everything
    with contextlib.suppress(OSError), stdin:
        stdin.write(data)


def _signal_kill(proc: subprocess.Popen):
    if sys.platform == 'win32':
        with contextlib.suppress(OSError):
            proc.kill()
    else:
        # the group is still there, the leader has not been reaped yet
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def _kill(proc: subprocess.Popen):
    """Kill the process with everything it started, and reap it."""
    _signal_kill(proc)
    proc.wait()
