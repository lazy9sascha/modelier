"""The command line. docs/CONTRACT.md has the options, the output and the exit codes."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from datetime import datetime

from . import choice_commands, handoff, hook, mcp, reservations, status
from .choices import add_choices, apply_choices, load_choices
from .failover import select_failover
from .leader import select_leader
from .plan import lines as plan_lines, plan, write_policy
from .policy import DOMAINS, TIERS, PolicyError, _time, load_policy
from .scan import ScanError, scan, write_scan
from .score import ScoreError, lines as score_lines, score, write_scores
from .status import _failover_pools, _leader_windows, _metered_pools, _required
from .usage_command import read_command
from .usage_orca import _NAME, _permitted, read_usage
from .usage_provider import child_options, read_live


_ORCA = "orca"
_UNKNOWN_ARGUMENT = "unknown option or extra argument"


class _InputError(Exception):
    """An option or the usage file is not valid. The message never has a value from the usage data."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse prints the usage too, but an error is one line
        raise _InputError(message)


def main(argv=None) -> int:
    """Run the command and return its exit code."""
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        args = _parse_args(argv)
        if args.command == "handoff":
            return handoff.command(args)
        if args.command == "mcp":
            return mcp.run(args.config)
        if args.command == "status":
            return _status(args)
        if args.command == "leader":
            return _leader(args)
        if args.command == "failover":
            return _failover(args)
        if args.command == "hook":
            output = hook.run(sys.stdin, args.config, _metered_pools)
            if output:
                print(json.dumps(output))
            return 0
        if args.command == "scan":
            return _scan(args)
        if args.command == "score":
            return _score(args)
        if args.command == "plan":
            return _plan(args)
        if args.command == "choices":
            return _choices(args)
        if args.command in ("reservations", "release"):
            result = reservations.show() if args.command == "reservations" else reservations.release(args.id)
            if args.json:
                print(json.dumps(result))
            else:
                for line in reservations.lines(result):
                    _print(line, sys.stdout)
            return 0
        result = _route(args)
    except (_InputError, PolicyError, ScanError, ScoreError, status.InputError,
            choice_commands.EditError, reservations.ReservationError) as error:
        if argv[:1] == ["handoff"]:
            return handoff.invalid("--json" in argv)
        if argv[:2] == ["hook", "claude-code"]:
            print(json.dumps(hook._output(["not checked: invalid hook options"])))
            return 0
        _print(f"modelier: error: {error}", sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result))
    else:
        for line in _lines(result):
            _print(line, sys.stdout)
    return 0 if result["primary"] else 3


def _parse_args(argv):
    # parse_args would include every leftover argument in the error.
    try:
        args, extra = _parser().parse_known_args(argv)
    except argparse.ArgumentError as error:
        # A misplaced option's value can become the command. Flags can also
        # echo an unexpected attached value, for example --json=TEXT.
        if error.argument_name in ("command", "action", "host", "--json", "--refresh", "--limit-reached",
                                   "--reserve", "-h/--help"):
            raise _InputError(_UNKNOWN_ARGUMENT) from None
        raise _InputError(str(error)) from None
    if extra:
        raise _InputError(_UNKNOWN_ARGUMENT)
    return args


def _parser():
    # Without allow_abbrev=False, a short form could permit paid extra usage.
    parser = _Parser(prog="modelier", allow_abbrev=False, exit_on_error=False,
                     description="Select the agent, model and effort for one task.")
    commands = parser.add_subparsers(dest="command", required=True)
    route = commands.add_parser("route", allow_abbrev=False, exit_on_error=False,
                                help="select a route for one task")
    route.add_argument("--policy", required=True, metavar="FILE", help="the policy file")
    _add_choices_option(route)
    _add_task_options(route)
    route.add_argument("--allow-overflow", action="append", default=[], metavar="POOL",
                       help="permit paid extra usage for one pool; can be given more than one time")
    _add_usage_options(route)
    route.add_argument("--reserve", action="store_true", help="reserve quota for the primary route")
    for name, help_text in (("reservations", "list open reservations"), ("release", "end a reservation")):
        command = commands.add_parser(name, allow_abbrev=False, exit_on_error=False, help=help_text)
        command.add_argument("--json", action="store_true", help="write one JSON object")
        if name == "release":
            command.add_argument("id", metavar="ID")
    leader = commands.add_parser("leader", allow_abbrev=False, exit_on_error=False,
                                 help="tell if a leader must hand off, and to which route")
    leader.add_argument("--policy", metavar="FILE",
                        help="the policy file (default: the policy of the hook configuration)")
    _add_choices_option(leader)
    leader.add_argument("--current", metavar="ROUTE", help="the route of the current leader")
    leader.add_argument("--exclude", action="append", default=[], metavar="ROUTE",
                        help="a route that must not lead next; can be given more than one time")
    _add_usage_options(leader)
    handoff.add_parser(commands)
    failover = commands.add_parser("failover", allow_abbrev=False, exit_on_error=False,
                                   help="select a new route for a stopped worker")
    failover.add_argument("--policy", metavar="FILE",
                          help="the policy file (default: the policy of the hook configuration)")
    _add_choices_option(failover)
    _add_task_options(failover)
    failover.add_argument("--failed", required=True, metavar="ROUTE", help="the route of the stopped worker")
    failover.add_argument("--limit-reached", action="store_true",
                          help="the provider showed a clear usage limit message; a 429 response, "
                               "a timeout, a login error or a lost process is not such a message")
    _add_usage_options(failover)
    catalog = commands.add_parser("scan", allow_abbrev=False, exit_on_error=False,
                                  help="list installed Orca agents and models")
    catalog.add_argument("--agent", action="append", default=[], metavar="ID",
                         help="show models and efforts for this agent (repeatable)")
    catalog.add_argument("--out", metavar="FILE", help="save the scan as JSON")
    catalog.add_argument("--json", action="store_true", help="write one JSON object")
    scores = commands.add_parser("score", allow_abbrev=False, exit_on_error=False,
                                 help="look up benchmark scores for approved models")
    scores.add_argument("--models", required=True, metavar="FILE", help="approved agent and model pairs")
    scores.add_argument("--scan", metavar="FILE", help="check versions and warn about missing models")
    scores.add_argument("--out", metavar="FILE", help="save the scores as JSON")
    scores.add_argument("--refresh", action="store_true", help="request new score data")
    scores.add_argument("--json", action="store_true", help="write one JSON object")
    planner = commands.add_parser("plan", allow_abbrev=False, exit_on_error=False,
                                  help="put approved models in tiers and write a policy")
    planner.add_argument("--models", required=True, metavar="FILE", help="approved agent and model pairs")
    planner.add_argument("--scores", required=True, metavar="FILE", help="a file from score --out")
    planner.add_argument("--scan", metavar="FILE", help="limit the efforts and warn about missing models")
    planner.add_argument("--out", metavar="FILE", help="save the policy as a new file")
    planner.add_argument("--json", action="store_true", help="write one JSON object")
    summary = commands.add_parser("status", allow_abbrev=False, exit_on_error=False,
                                  help="show quota and routes for all policy cells")
    source = summary.add_mutually_exclusive_group()
    source.add_argument("--config", metavar="FILE", help="the hook configuration file")
    source.add_argument("--policy", metavar="FILE", help="the policy file instead of the configuration")
    _add_choices_option(summary)
    summary.add_argument("--json", action="store_true", help="write one JSON object")
    _add_choices_commands(commands)
    server = commands.add_parser("mcp", allow_abbrev=False, exit_on_error=False,
                                 help="serve route, status, leader and failover tools over standard streams")
    server.add_argument("--config", metavar="FILE", help="the hook configuration file")
    guard = commands.add_parser("hook", allow_abbrev=False, exit_on_error=False,
                                help="check a worker start before a tool runs")
    guard.add_argument("host", choices=["claude-code"])
    guard.add_argument("--config", metavar="FILE", help="the hook configuration file")
    return parser


def _add_choices_option(command):
    command.add_argument("--choices", metavar="FILE",
                         help="the choices of the user for --policy (default: no choices)")


def _add_choices_commands(commands):
    edit = commands.add_parser("choices", allow_abbrev=False, exit_on_error=False,
                               help="show or change the choices of the user")
    _add_edit_options(edit, None)
    actions = edit.add_subparsers(dest="action")

    def action(name, text):
        command = actions.add_parser(name, allow_abbrev=False, exit_on_error=False, help=text)
        # SUPPRESS keeps a value that comes before the name of the action.
        _add_edit_options(command, argparse.SUPPRESS)
        return command

    pin = action("pin", "prefer a route")
    pin.add_argument("route", metavar="ROUTE")
    avoid = action("avoid", "forbid a route, a vendor or a pool")
    target = avoid.add_mutually_exclusive_group(required=True)
    target.add_argument("--route", action="append", metavar="ROUTE")
    target.add_argument("--vendor", action="append", metavar="NAME")
    target.add_argument("--pool", action="append", metavar="ID")
    limit = action("limit", "keep some quota of a pool")
    limit.add_argument("pool", metavar="POOL")
    limit.add_argument("--window", required=True, metavar="W", help="for example weekly or 5h")
    limit.add_argument("--stop-at", required=True, type=_percentage, metavar="N",
                       help="the percentage from which the pool is not available")
    for command in (pin, avoid):
        for option, values in (("--tier", TIERS), ("--domain", DOMAINS)):
            command.add_argument(option, action="extend", nargs="+", choices=values, default=[],
                                 help="can be given more than one time (default: all)")
    pin.add_argument("--effort", metavar="E", help="the effort instead of the one of the policy")
    for command in (pin, avoid, limit):
        command.add_argument("--note", metavar="TEXT", help="your reason")
    action("note", "tell something to the agent").add_argument("text", metavar="TEXT")
    action("remove", "remove one item").add_argument("id", metavar="ID")


def _add_edit_options(command, default):
    command.add_argument("--policy", default=default, metavar="FILE",
                         help="the policy file (default: the policy of the hook configuration)")
    command.add_argument("--choices", default=default, metavar="FILE",
                         help="the choices file for --policy")
    command.add_argument("--json", action="store_true", default=False if default is None else default,
                         help="write one JSON object")


def _add_task_options(command):
    command.add_argument("--tier", required=True, choices=TIERS)
    command.add_argument("--domain", required=True, choices=DOMAINS)
    command.add_argument("--author", action="append", default=[], metavar="ROUTE",
                         help="exclude the vendor of an author route; can be given more than one time")
    command.add_argument("--exclude-vendor", action="append", default=[], metavar="NAME",
                         help="a vendor to exclude; can be given more than one time")


def _add_usage_options(command):
    command.add_argument("--usage", action="append", default=[], metavar="SOURCE",
                         help="orca, a file, or - for standard input (repeatable, default: orca)")
    command.add_argument("--usage-command", action="append", default=[], metavar="TEXT",
                         help="run a program that prints usage JSON (repeatable, no shell)")
    command.add_argument("--max-age", type=_seconds, default=1800, metavar="SECONDS",
                         help="the maximum age of a reading (default: 1800)")
    command.add_argument("--now", metavar="TIME",
                         help="the clock for tests, for example 2030-01-01T00:00:00Z")
    command.add_argument("--json", action="store_true", help="write one JSON object")


def _status(args):
    _check_choices(args)
    result = status.status(status.read_policy(args.config, args.policy, args.choices))
    if args.json:
        print(json.dumps(result))
    else:
        for line in status.lines(result):
            _print(line, sys.stdout)
    return 0 if any(cell["primary"] for cell in result["cells"]) else 3


def _choices(args):
    _check_choices(args)
    if args.policy is not None and args.choices is None:
        raise _InputError("--choices: is necessary with --policy")
    if args.policy is None:
        try:
            config = hook._config(None)
        except Exception:
            raise _InputError("Check the hook configuration or give --policy and --choices.") from None
        path, optional = config.choices, config.default_choices
        others = {"policy": config.policy, "configuration": config.path}
    else:
        path, optional = args.choices, False
        others = {"policy": args.policy}
    if args.action is None:
        result = choice_commands.show(path, optional=optional)
    else:
        policy = (load_policy(args.policy) if args.policy is not None
                  else status.read_policy(policy=config.policy))
        if args.action == "remove":
            result = choice_commands.remove(policy, path, args.id, others=others)
        else:
            result = choice_commands.add(policy, path, *_new_item(args, policy), others=others)
    if args.json:
        print(json.dumps(result))
    else:
        for line in choice_commands.lines(result):
            _print(line, sys.stdout)
    return 0


def _new_item(args, policy):
    """Return the list and the new item of an action, after the check against the policy."""
    if args.action == "note":
        return choice_commands.new_note(args.text)
    if args.action == "limit":
        return choice_commands.new_limit(policy, args.pool, args.window, args.stop_at, args.note)
    if args.action == "pin":
        return choice_commands.new_pin(policy, args.route, args.tier, args.domain, args.effort, args.note)
    target, names = next((key, value) for key, value in
                         (("route", args.route), ("vendor", args.vendor), ("pool", args.pool)) if value)
    if len(names) > 1:
        raise _InputError(f"--{target}: give it one time")
    return choice_commands.new_avoid(policy, target, names[0], args.tier, args.domain, args.note)


def _percentage(text):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError("must be a number from 0 to 100")
    return int(value) if value.is_integer() else value


def _score(args):
    def warn(message):
        _print(f"modelier: warning: {message}", sys.stderr)

    result = score(args.models, args.scan, args.refresh, warn)
    if args.out is not None:
        write_scores(args.out, result)
    if args.json:
        print(json.dumps(result))
    else:
        for line in score_lines(result):
            _print(line, sys.stdout)
    return 0 if any(entry["status"] == "rated" for entry in result["models"]) else 3


def _plan(args):
    result = plan(args.models, args.scores, args.scan)
    if args.out is not None:
        write_policy(args.out, result["policy"])
    if args.json:
        print(json.dumps(result))
    else:
        for line in plan_lines(result):
            _print(line, sys.stdout)
        if args.out is None:
            _print("add --out FILE to save the policy", sys.stdout)
    return 0


def _scan(args):
    result = scan(args.agent)
    if args.out is not None:
        write_scan(args.out, result)
    if args.json:
        print(json.dumps(result))
    else:
        for row in result["agents"]:
            models = row["models"]
            prefixes = Counter(m["id"].split("/", 1)[0] for m in models
                               if "/" in m["id"] and not m["id"].startswith("/"))
            counts = "".join(f", {key}={count}" for key, count in prefixes.items())
            _print(f"{row['agent']}: {row['status']}, {len(models)} models, "
                   f"{row['ignored']} ignored{counts}", sys.stdout)
            if args.agent:
                for model in models:
                    values = model["efforts"]
                    efforts = "unknown" if values is None else ", ".join(values) or "none"
                    _print(f"  {model['id']}: {efforts}", sys.stdout)
    return 0 if any(row["models"] for row in result["agents"]) else 3


def _seconds(text):
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not 0 <= value < math.inf:
        raise argparse.ArgumentTypeError("must be a finite number of 0 or more")
    return value


def _load(args):
    """Return the policy with the choices. A direct policy never gets the choices of this computer."""
    if args.policy is None:
        _check_choices(args)
        return status.read_policy(option="--policy")
    policy = load_policy(args.policy)
    return policy if args.choices is None else apply_choices(policy, load_choices(args.choices))


def _check_choices(args):
    if args.choices is not None and args.policy is None:
        raise _InputError("--choices: is valid only with --policy")


def _leader(args):
    now = _usage_clock(args)
    policy = _load(args)
    if args.current is not None and args.current not in policy["routes"]:
        raise _InputError("--current: unknown route")
    if any(name not in policy["routes"] for name in args.exclude):
        raise _InputError("--exclude: unknown route")
    usage = _read_sources(args, policy, _leader_windows(policy, args.current))
    result = _select(now, lambda clock: select_leader(
        policy, args.current, usage["readings"], clock, exclude=args.exclude,
        max_age=args.max_age, withheld=usage["withheld"]))
    result["usage_problems"] = usage["problems"]
    result = add_choices(result, status.leader_choices(policy, args.current))
    if args.json:
        print(json.dumps(result))
    else:
        for line in _leader_lines(result):
            _print(line, sys.stdout)
    return 0 if result["next"] else 3


def _usage_clock(args):
    """Check the usage options. Return the time of --now, or None for the clock of the system."""
    if not args.usage and not args.usage_command:
        args.usage = [_ORCA]
    if len(set(args.usage)) != len(args.usage):
        raise _InputError("--usage: repeated source")
    if len(set(args.usage_command)) != len(args.usage_command):
        raise _InputError("--usage-command: repeated source")
    if args.now is None:
        return None
    if args.usage_command:
        raise _InputError("--now: is not valid with --usage-command")
    if _ORCA in args.usage:
        raise _InputError("--now: is not valid with --usage orca")
    return datetime.fromisoformat(_time(args.now, "--now")).timestamp()


def _select(now, select, *, defer_clock=False):
    """Pass the test time or sample the live clock. Route defers it until after usage and locking."""
    try:
        return select(time.time() if now is None and not defer_clock else now)
    except (OverflowError, ValueError):
        if now is None:
            raise
        # In a time zone of the policy, the first or last day can be outside the calendar.
        raise _InputError("--now: is out of range in a time zone of the policy") from None


def _route(args) -> dict:
    now = _usage_clock(args)
    policy = _load(args)
    if any(name not in policy["routes"] for name in args.author):
        raise _InputError("--author: unknown route")
    for pool in args.allow_overflow:
        if pool not in policy["settings"]["pools"]:
            raise _InputError(f"--allow-overflow: {pool!r} is an unknown pool")

    def read():
        return _read_sources(args, policy, _required(
            policy, _metered_pools(policy, args.tier, args.domain)))

    result = _select(now, lambda clock: reservations.route(
        policy, args.tier, args.domain, read, clock, reserve=args.reserve, exclude_vendors=args.exclude_vendor,
        authors=args.author, allow_overflow=args.allow_overflow, max_age=args.max_age), defer_clock=True)
    return add_choices(result, status.cell_choices(policy, args.tier, args.domain))


def _failover(args):
    now = _usage_clock(args)
    policy = _load(args)
    if args.failed not in policy["routes"]:
        raise _InputError("--failed: unknown route")
    if any(name not in policy["routes"] for name in args.author):
        raise _InputError("--author: unknown route")
    usage = _read_sources(args, policy, _required(
        policy, _failover_pools(policy, args.tier, args.domain, args.failed)))
    result = _select(now, lambda clock: select_failover(
        policy, args.tier, args.domain, args.failed, usage["readings"], clock,
        limit_reached=args.limit_reached, authors=args.author, exclude_vendors=args.exclude_vendor,
        max_age=args.max_age, withheld=usage["withheld"]))
    result["usage_problems"] = usage["problems"]
    result = add_choices(result, status.cell_choices(policy, args.tier, args.domain, args.failed))
    if args.json:
        print(json.dumps(result))
    else:
        for line in _failover_lines(result):
            _print(line, sys.stdout)
    return 0 if result["primary"] else 3


def _read_sources(args, policy, required):
    """Read the usage options. Orca gives only the pools in required without another source."""
    readings, problems = [], []
    covered, withheld = set(), set()
    pools = policy["settings"]["pools"]
    providers = {name for name, pool in pools.items() if "reader" in pool}
    if args.now is not None and providers.intersection(required):
        raise _InputError("--now: is not valid with a provider reader")

    def add(batch):
        # Multiple windows in one source are valid. Even an old reading owns its pool.
        found = {row["pool"] for row in batch if isinstance(row.get("pool"), str)}
        overlap = (covered | providers) & found
        if overlap:
            known = sorted(overlap.intersection(pools))
            detail = f" {known[0]!r}" if known else ""
            raise _InputError(f"--usage: multiple sources for pool{detail}")
        covered.update(found)
        readings.extend(batch)

    for source in args.usage:
        if source != _ORCA:
            add(_read_file(source))
    for index, text in enumerate(args.usage_command, 1):
        content = read_command(text, **child_options(pools))
        if content is not None:
            try:
                batch = _decode_usage(content)
            except _InputError:
                pass
            else:
                add(batch)
                continue
        problems.append({"source": f"command {index}", "reason": "command_failed"})
        withheld.update(pools)

    remaining = {p: required[p] for p in required if p not in covered}
    usage = read_live(pools, remaining, orca=read_usage if _ORCA in args.usage else None,
                      max_age=args.max_age)
    readings.extend(usage["readings"])
    problems.extend(usage["problems"])
    withheld.update(usage["withheld"])
    return {"readings": readings, "problems": problems, "withheld": withheld}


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

    return _decode_usage(content)


def _decode_usage(content):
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
    if "reservation_id" in result:
        yield f"reservation: {result['reservation_id']}"
    for route in result["rejected"]:
        yield f"rejected: {route['route']}: {route['agent']} {route['model']} ({route['reason']})"
    for warning in result["warnings"]:
        yield f"warning: {warning}"
    yield from status.usage_problem_lines(result["usage_problems"])
    yield from status.choice_lines(result)


def _failover_lines(result):
    failed = result["failed"]
    resets = f", resets {failed['resets_at']}" if failed["resets_at"] else ""
    yield (f"failed: {failed['route']}: {failed['action']}, {failed['grade']}{resets} "
           f"({failed['reason']})")
    if failed["action"] == "not_quota":
        yield "quota did not stop the worker; find the cause first, a different model does not help"
    yield from _lines(result)


def _leader_lines(result):
    current = result["current"]
    if current["route"] is not None:
        yield (f"current: {current['route']}: {current['action']}, {current['grade']} "
               f"({current['reason']})")
    if not result["next"]:
        yield "no next leader is available"
    selected = [("next", result["next"])] if result["next"] else []
    for label, route in selected + [("alternative", route) for route in result["alternatives"]]:
        effort = f", effort {route['effort']}" if route["effort"] else ""
        emergency = ", emergency" if route["emergency"] else ""
        yield (f"{label}: {route['route']}: {route['agent']} {route['model']}{effort}, "
               f"vendor {route['vendor']}, pool {route['pool']} {route['grade']}{emergency} "
               f"({route['reason']})")
    for route in result["rejected"]:
        yield f"rejected: {route['route']}: {route['agent']} {route['model']} ({route['reason']})"
    yield from status.usage_problem_lines(result["usage_problems"])
    yield from status.choice_lines(result)


def _print(text, stream):
    """Print one line. A name can have a line break or a character that the stream cannot write."""
    text = "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii")
                   for c in text)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    print(text.encode(encoding, "backslashreplace").decode(encoding), file=stream)
