"""The command line. docs/CONTRACT.md has the options, the output and the exit codes."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime

from .policy import DOMAINS, TIERS, PolicyError, _time, load_policy
from .route import _cell, select_route
from .usage_orca import _NAME, _permitted, read_usage


_ORCA = "orca"


class _InputError(Exception):
    """An option or the usage file is not valid. The message never has a value from the usage data."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse prints the usage too, but an error is one line
        raise _InputError(message)


def main(argv=None) -> int:
    """Run the command and return its exit code."""
    try:
        args = _parser().parse_args(argv)
        result = _route(args)
    except (_InputError, PolicyError) as error:
        _print(f"modelier: error: {error}", sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result))
    else:
        for line in _lines(result):
            _print(line, sys.stdout)
    return 0 if result["primary"] else 3


def _parser():
    # Without allow_abbrev=False, a short form could permit paid extra usage.
    parser = _Parser(prog="modelier", allow_abbrev=False,
                     description="Select the agent, model and effort for one task.")
    commands = parser.add_subparsers(dest="command", required=True)
    route = commands.add_parser("route", allow_abbrev=False, help="select a route for one task")
    route.add_argument("--policy", required=True, metavar="FILE", help="the policy file")
    route.add_argument("--tier", required=True, choices=TIERS)
    route.add_argument("--domain", required=True, choices=DOMAINS)
    route.add_argument("--exclude-vendor", action="append", default=[], metavar="NAME",
                       help="a vendor to exclude; can be given more than one time")
    route.add_argument("--allow-overflow", action="append", default=[], metavar="POOL",
                       help="permit paid extra usage for one pool; can be given more than one time")
    route.add_argument("--usage", default=_ORCA, metavar="SOURCE",
                       help="orca (the default), a file, or - for standard input")
    route.add_argument("--max-age", type=_seconds, default=1800, metavar="SECONDS",
                       help="the maximum age of a reading (default: 1800)")
    route.add_argument("--now", metavar="TIME",
                       help="the clock for tests, for example 2030-01-01T00:00:00Z")
    route.add_argument("--json", action="store_true", help="write one JSON object")
    return parser


def _seconds(text):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not 0 <= value < math.inf:
        raise argparse.ArgumentTypeError("must be a finite number of 0 or more")
    return value


def _route(args) -> dict:
    now = None
    if args.now is not None:
        if args.usage == _ORCA:
            raise _InputError("--now: is not valid with --usage orca")
        now = datetime.fromisoformat(_time(args.now, "--now")).timestamp()
    policy = load_policy(args.policy)
    for pool in args.allow_overflow:
        if pool not in policy["settings"]["pools"]:
            raise _InputError(f"--allow-overflow: {pool!r} is an unknown pool")

    if args.usage == _ORCA:
        pools = _metered_pools(policy, args.tier, args.domain)
        # Without a pool there is nothing to read, and a failed command would only cost time.
        usage = (read_usage(pools, max_age=args.max_age) if pools
                 else {"readings": [], "problems": []})
    else:
        usage = {"readings": _read_file(args.usage), "problems": []}

    try:
        result = select_route(policy, args.tier, args.domain, usage["readings"],
                              time.time() if now is None else now,
                              withheld=usage.get("withheld", ()), exclude_vendors=args.exclude_vendor,
                              allow_overflow=args.allow_overflow, max_age=args.max_age)
    except (OverflowError, ValueError):
        if now is None:
            raise
        # In a time zone of the policy, the first or last day can be outside the calendar.
        raise _InputError("--now: is out of range in a time zone of the policy") from None
    return {**result, "usage_problems": usage["problems"]}


def _metered_pools(policy, tier, domain) -> list:
    """Return the pools that can change the result and that have quota."""
    settings = policy["settings"]["pools"]
    routes = [policy["routes"][slot["route"]] for slot in _cell(policy, tier, domain)]
    names = {route["pool"] for route in routes}
    names |= {settings[name]["vetoed_by"] for name in names} - {None}
    names.update(name for route in routes for name in route["extra_pools"])
    return sorted(name for name in names if not settings[name]["unmetered"])


def _read_file(source) -> list:
    """Return the readings of a usage file. An error never repeats a part of the file."""
    try:
        if source != "-":
            with open(source, "rb") as file:
                content = file.read()
        elif sys.stdin is None:
            raise _InputError("--usage: standard input is not open")
        else:
            try:
                content = sys.stdin.buffer.read()
            except (AttributeError, ValueError):
                raise _InputError("--usage: standard input is not open") from None
    except (OSError, ValueError) as error:
        reason = getattr(error, "strerror", None) or "the path is not valid"
        raise _InputError(f"--usage: cannot read the source: {reason}") from None

    def constant(value):
        raise _InputError("--usage: is not valid JSON: NaN and Infinity are not permitted") from None

    try:
        # float() has no digit limit, and grade.py changes each number to a float.
        data = json.loads(content.decode("utf-8"), parse_int=float, parse_constant=constant)
    except UnicodeDecodeError:
        raise _InputError("--usage: is not valid UTF-8") from None
    except json.JSONDecodeError as error:  # its message can contain a character of the file
        raise _InputError("--usage: is not valid JSON at "
                          f"line {error.lineno} column {error.colno}") from None
    except RecursionError:
        raise _InputError("--usage: has too many levels of lists or objects") from None

    readings = data.get("readings") if isinstance(data, dict) else data
    if not isinstance(readings, list):
        raise _InputError("--usage: must be a list of readings, or an object with this list in readings")
    for index, reading in enumerate(readings):
        if not isinstance(reading, dict):
            raise _InputError(f"--usage: readings[{index}] must be an object")
        if not _permitted(_NAME, reading.get("window")):  # its text goes into the output
            raise _InputError(f"--usage: readings[{index}].window must have 1 to 64 ASCII letters, "
                              "digits, spaces, - or _, and not only spaces")
    return readings


def _lines(result):
    """Yield the text output, with one line for each item."""
    if result["primary"]:
        selected = [("primary", result["primary"])]
    else:
        selected = []
        yield "no route is available"
    selected += [("alternative", route) for route in result["alternatives"]]
    for label, route in selected:
        effort = f", effort {route['effort']}" if route["effort"] else ""
        blind = ", blind" if route["blind"] else ""
        overflow = ", paid extra usage" if route["overflow"] else ""
        yield (f"{label}: {route['route']}: {route['agent']} {route['model']}{effort}, "
               f"vendor {route['vendor']}, pool {route['pool']} {route['grade']}{overflow}{blind}, "
               f"score {route['score']} ({route['reason']})")
    for route in result["rejected"]:
        yield f"rejected: {route['route']}: {route['agent']} {route['model']} ({route['reason']})"
    for warning in result["warnings"]:
        yield f"warning: {warning}"
    for problem in result["usage_problems"]:
        yield f"usage problem: {problem['pool']}: {problem['reason']}"


def _print(text, stream):
    """Print one line. A name can have a line break or a character that the stream cannot write."""
    text = "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii")
                   for c in text)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    print(text.encode(encoding, "backslashreplace").decode(encoding), file=stream)
