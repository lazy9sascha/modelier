"""Run a user-selected usage program with bounded output and a shared deadline."""

import json
import os
import selectors
import shlex
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from .usage_orca import _NAME, _permitted
from .usage_provider import child_options, read_live


TIMEOUT = 30
MAX_OUTPUT = 1024 * 1024


class UsageError(Exception):
    """An input error that can be shown without revealing a program or its output."""


def configured_commands(items):
    """Validate argument vectors from the configuration. Only expand the executable."""
    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        raise UsageError("usage_commands must contain 1 to 8 programs.")
    commands = []
    for index, item in enumerate(items, 1):
        if (not isinstance(item, list) or not item
                or not all(isinstance(arg, str) and "\0" not in arg for arg in item)
                or not (os.path.isabs(item[0]) or item[0].startswith("~/"))):
            raise UsageError(f"usage_commands: invalid command {index}.")
        command = (os.path.expanduser(item[0]), *item[1:])
        if not os.path.isabs(command[0]):
            raise UsageError(f"usage_commands: invalid path for command {index}.")
        if command in commands:
            raise UsageError(f"usage_commands: repeated command {index}.")
        commands.append(command)
    return tuple(commands)


def read_command(text, *, env=None, deadline=None):
    """Return stdout bytes on success or None without exposing command details."""
    try:
        argv = shlex.split(text) if isinstance(text, str) else text
        if not argv or not hasattr(os, "killpg"):
            return None
        if deadline is None:
            deadline = time.monotonic() + TIMEOUT
        elif time.monotonic() >= deadline:
            return None
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True, env=env)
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
            process.stdout.close()
            # Popen.__exit__ would wait indefinitely for the killed process.
            if process.returncode is None:
                process.wait(timeout=0.15)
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


def _outputs(commands, pools, run, timeout):
    """Keep source order even if later programs finish first."""
    if not commands:
        return []
    options = child_options(pools)
    if len(commands) == 1 and timeout is None:
        return [run(commands[0], **options)]
    deadline = time.monotonic() + (TIMEOUT if timeout is None else min(TIMEOUT, timeout))
    with ThreadPoolExecutor(max_workers=len(commands)) as workers:
        jobs = [workers.submit(run, command, deadline=deadline, **options) for command in commands]
        return [job.result() for job in jobs]


def read_sources(pools, required, *, commands, orca, max_age, files=(), run=read_command, timeout=None):
    """Merge files and programs before asking providers and Orca for remaining pools."""
    readings, problems = [], []
    covered, withheld = set(), set()
    sources = {}
    providers = {name for name, pool in pools.items() if "reader" in pool}

    def add(batch, source="--usage"):
        # Multiple windows in one source are valid. Even an old reading owns its pool.
        found = {row["pool"] for row in batch if isinstance(row.get("pool"), str)}
        overlap = (covered | providers) & found
        if overlap:
            known = sorted(overlap.intersection(pools))
            detail = f" {known[0]!r}" if known else ""
            raise UsageError(f"{source}: multiple sources for pool{detail}")
        covered.update(found)
        readings.extend(batch)
        return found

    for batch in files:
        add(batch)
    for index, content in enumerate(_outputs(commands, pools, run, timeout), 1):
        source = f"command {index}"
        if content is not None:
            try:
                batch = decode_usage(content)
            except UsageError:
                pass
            else:
                found = add(batch, source)
                sources.update(dict.fromkeys(found.intersection(required), "program"))
                continue
        problems.append({"source": source, "reason": "command_failed"})
        withheld.update(pools)

    remaining = {p: required[p] for p in required if p not in covered}
    # read_live merges only readings and problems. Keep Orca's display metadata separately.
    plans = {}

    def read_orca(*args, **kwargs):
        result = orca(*args, **kwargs)
        plans.update(result.get("plans", {}))
        return result

    usage = read_live(pools, remaining, orca=read_orca if orca else None, max_age=max_age)
    for row in usage["readings"]:
        name = row["pool"]
        if name in remaining:
            sources[name] = pools[name]["reader"]["provider"] if name in providers else "orca"
    readings.extend(usage["readings"])
    problems.extend(usage["problems"])
    withheld.update(usage["withheld"])
    return {"readings": readings, "problems": problems, "withheld": withheld, "plans": plans, "sources": sources}


def decode_usage(content):
    def constant(value):
        raise UsageError("--usage: is not valid JSON: NaN and Infinity are not permitted") from None

    try:
        # float() has no digit limit, and grade.py changes each number to a float.
        data = json.loads(content.decode("utf-8"), parse_int=float, parse_constant=constant)
    except UnicodeDecodeError:
        raise UsageError("--usage: is not valid UTF-8") from None
    except json.JSONDecodeError as error:  # its message can contain a character of the file
        raise UsageError("--usage: is not valid JSON at "
                         f"line {error.lineno} column {error.colno}") from None
    except RecursionError:
        raise UsageError("--usage: has too many levels of lists or objects") from None

    readings = data.get("readings") if isinstance(data, dict) else data
    if not isinstance(readings, list):
        raise UsageError("--usage: must be a list of readings, or an object with this list in readings")
    for index, reading in enumerate(readings):
        if not isinstance(reading, dict):
            raise UsageError(f"--usage: readings[{index}] must be an object")
        if not _permitted(_NAME, reading.get("window")):  # its text goes into the output
            raise UsageError(f"--usage: readings[{index}].window must have 1 to 64 ASCII letters, "
                             "digits, spaces, - or _, and not only spaces")
    return readings
