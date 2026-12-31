"""Run a user-selected usage program with bounded output and a shared deadline."""

import os
import selectors
import shlex
import signal
import subprocess
import time


TIMEOUT = 30
MAX_OUTPUT = 1024 * 1024


def read_command(text, *, env=None):
    """Return stdout bytes on success or None without exposing command details."""
    try:
        argv = shlex.split(text)
        if not argv or not hasattr(os, "killpg"):
            return None
        deadline = time.monotonic() + TIMEOUT
        with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=True, env=env) as process:
            try:
                content = _read_output(process.stdout, deadline)
                if process.wait(timeout=deadline - time.monotonic()) == 0:
                    return content
            finally:
                # A child can close stdout and outlive the group leader.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    # macOS can report EPERM when no process can receive the signal.
                    pass
    except (OSError, ValueError, OverflowError, subprocess.SubprocessError):
        pass
    return None


def _read_output(stream, deadline):
    output = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError
            chunk = os.read(stream.fileno(), min(65536, MAX_OUTPUT + 1 - len(output)))
            if not chunk:
                return bytes(output)
            output.extend(chunk)
            if len(output) > MAX_OUTPUT:
                raise ValueError
