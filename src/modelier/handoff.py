"""Transfer one local Orca Run between chats. See docs/CONTRACT.md."""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time

from . import choice_commands, failover, status
from .leader import select_leader


_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}")
_KEY = re.compile(r"[a-f0-9]{64}")
_INSPECT = "Inspect the new chat or terminal in the worktree and check the Run owner. Do not relaunch."
_WARNING = "Stop the old chat. It can resume after its quota resets. Modelier does not cancel its turn."


def add_parser(commands):
    parser = commands.add_parser("handoff", allow_abbrev=False, exit_on_error=False,
                                 help="plan or transfer an existing Orca Run")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--accept", metavar="K", help="take the Run in the invited chat")
    mode.add_argument("--cancel", metavar="K", help="close the journal only, immediately")
    mode.add_argument("--rescue", action="store_true", help="take over from a stopped leader")
    parser.add_argument("--run")
    parser.add_argument("--current", metavar="ROUTE")
    parser.add_argument("--brief-file")
    parser.add_argument("--exclude", action="append", default=[], metavar="ROUTE")
    parser.add_argument("--owner-request", action="store_true", help="the owner requested a handoff")
    parser.add_argument("--limit-reached", action="store_true",
                        help="the provider explicitly reported a usage limit, not just a 429")
    parser.add_argument("--apply", action="store_true", help="act on the plan")
    parser.add_argument("--json", action="store_true")


def _emit(machine, code, result, message, **fields):
    data = dict(schema=1, result=result, message=message, **fields)
    if machine:
        print(json.dumps(data))
    else:
        print(result, message)
        for name, value in fields.items():
            print(name, json.dumps(value))
    return code


def invalid(machine):
    return _emit(machine, 2, "invalid", "Check the handoff options, policy, choices and brief file.")


class Stop(Exception):
    """Only fixed messages may reach the caller."""


class AmbiguousWorktree(Exception):
    """Several Orca workspaces match the current directory."""


def _check(condition, message):
    if not condition:
        raise Stop(message)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], timeout=15,
                                   stderr=subprocess.DEVNULL).decode("utf-8").rstrip("\n")


def _orca(*args, journal=None):
    binary = os.environ.get("ORCA_CLI_COMMAND") or ("orca-ide" if sys.platform.startswith("linux") else "orca")
    command = [binary, *args, "--environment", "local", "--json"]
    if args[0] == "orchestration":
        command.append("--full")
    for attempt in range(2):
        try:
            reply = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, timeout=60)
            data = json.loads(reply.stdout or reply.stderr, object_pairs_hook=_unique)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            raise Stop("Check Orca. No valid reply arrived.") from None
        if not reply.returncode and data["ok"] is True:
            return data["result"]
        if args == ("worktree", "current") and data.get("error", {}).get("code") == "selector_ambiguous":
            raise AmbiguousWorktree
        if not journal or attempt:
            break
        error = data["error"]["data"]
        launch = args[0] == "agent"
        request = error.get("operationId" if launch else "orchestrationRequestId")
        if (not request or not _ID.fullmatch(request) or error.get("retrySafe") is False
                or error.get("recovery", error).get("recoveryBlocked") or error.get("effectsApplied") is False):
            break
        journal.save("uncertain", retry=request)
        command.extend(["--retry-launch" if launch else "--retry-request", request])
    raise Stop("Orca could not confirm the operation.")


def _session(value):
    value = value.removeprefix("orca_session_id:")
    _check(_ID.fullmatch(value), "Check the chat identity.")
    return value


def _in_worktree(worktree_id, root):
    if not isinstance(worktree_id, str) or not worktree_id.isprintable():
        return False
    path = worktree_id.split("::", 1)[-1]
    tree = Path(re.sub(r"::workspace:[0-9a-f-]{36}\Z", "", path))
    return tree.is_absolute() and tree.resolve() == root


def _destination(root, chat_worktree_id):
    try:
        if _in_worktree(chat_worktree_id, root):
            return chat_worktree_id
        tree = _orca("worktree", "current")["worktree"]
        path, worktree_id = Path(tree["path"]), tree["id"]
        if path.is_absolute() and path.resolve(strict=True) == root and _in_worktree(worktree_id, root):
            return worktree_id
    except AmbiguousWorktree:
        raise Stop("Several Orca workspaces share this path. Set ORCA_WORKTREE_ID to the full workspace ID "
                   "and run the command again.") from None
    except (Stop, KeyError, TypeError, AttributeError, ValueError, OSError, RuntimeError):
        pass
    raise Stop("Orca could not identify this Git worktree. Check 'orca worktree current'.")


def _chat(session):
    result = _orca("agent", "show", "orca_session_id:" + session)
    place, = result["places"]
    _check(result["kind"] == place["kind"] == "chat" and place.get("agent")
           and _session(place["orcaSessionId"]) == session, "Use a single Orca chat.")
    return place


def _caller():
    caller = _orca("status")["caller"]
    session = _session(caller["orcaSessionId"])
    handle = os.environ.get("ORCA_TERMINAL_HANDLE", "")
    _check(caller["live"] is True and not caller.get("worker") and not handle.startswith("structworker_")
           and session == _session(os.environ["ORCA_AGENT_SESSION_ID"]), "Use a live non-worker chat.")
    return session, _chat(session)


def _owner(run):
    value = run.get("coordinator_orca_session_id") or run.get("coordinator_handle")
    return _session(value) if value else None


def _run(run_id, *args):
    run = _orca("orchestration", *args)["run"]
    _check(run and run["id"] == run_id and not run.get("legacy")
           and type(run["consumer_generation"]) is int, "Check the Run and its current coordinator.")
    return run


def _tasks(run):
    result = _orca("orchestration", "task-list", "--run", run)
    _check(result["runId"] == run, "Check the Run task list.")
    return result["tasks"]


def _old_chat(run):
    if _owner(run):
        return _owner(run)
    # Orca can omit a chat handle. Only a root dispatch from this generation can identify it.
    candidates = set()
    for task in _tasks(run["id"]):
        if (task["created_by_run_generation"] == run["consumer_generation"] and not task["parent_id"]
                and task["status"] == "dispatched"):
            item = _orca("orchestration", "dispatch-show", "--task", task["id"])["dispatch"]
            if (item["run_id"] == run["id"] and item["task_id"] == task["id"] and item["depth"] == 1
                    and not item["creator_dispatch_id"] and item["creator_orca_session_id"]):
                candidates.add(_session(item["creator_orca_session_id"]))
    _check(len(candidates) == 1, "Orca did not identify a single old chat. Check the Run owner.")
    return candidates.pop()


def _workers(run):
    args = ["orchestration", "worker-list", "--run", run, "--include-remote"]
    seen = set()
    page_args = []
    while True:
        result = _orca(*args, *page_args)
        for item in result["workers"]:
            _check(item["runId"] == run, "Check the Run worker list.")
            if item["dispatchStatus"] == "dispatched":
                yield {"dispatch": item["dispatchId"], "task": item["taskId"], "state": item["workerState"]}
        page = result["page"]
        if not page["hasMore"]:
            return
        cursor = page["nextCursor"]
        _check(cursor and cursor not in seen, "Check the worker list cursor.")
        seen.add(cursor)
        page_args = ["--cursor", cursor]


def _snapshot(run):
    tasks = [{"id": item["id"], "status": item["status"]} for item in _tasks(run)
             if item["status"] not in ("completed", "failed", "cancelled", "canceled")]
    return dict(tasks=tasks, workers=list(_workers(run)), git=_git("status", "--short", "--branch"))


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _index(run):
    return _digest(run)[:32]


class Journal:
    def __init__(self, index):
        home = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
        _check(Path(home).is_absolute(), "Use an absolute state directory.")
        self.path = Path(home) / "modelier" / "handoff" / (index + ".json")
        self.data = {}
        self.pending = False

    @contextlib.contextmanager
    def open(self, write):
        folder = self.path.parent
        if write:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.exists():
            info = folder.lstat()
            _check(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o077, "Check the handoff directory.")
        _check(not self.path.is_symlink(), "Check the handoff journal.")
        with choice_commands._locked(str(self.path), {}) if write else contextlib.nullcontext():
            try:
                info = self.path.lstat()
            except FileNotFoundError:
                pass
            else:
                _check(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
                       and info.st_nlink == 1 and info.st_size < 16384, "Check the handoff journal.")
                data = json.loads(self.path.read_bytes(), object_pairs_hook=_unique)
                _check(data["state"] in ("uncertain", "invited", "moved", "cancelled")
                       and _KEY.fullmatch(data["key"]) and _ID.fullmatch(data["run"])
                       and type(data["generation"]) is int and _ID.fullmatch(data["old"])
                       and (data["state"] not in ("invited", "moved") or _ID.fullmatch(data["new"]))
                       and data["key"][:32] == self.path.stem == _index(data["run"]),
                       "Check the handoff journal.")
                self.data = data
            yield self.data

    def save(self, state, **fields):
        data = dict(self.data, state=state, **fields)
        payload = json.dumps(data).encode()
        _check(b"@" not in payload and len(payload) < 16384, "Check journal identifiers and size.")
        choice_commands._replace(str(self.path), payload, 0o600)
        self.data = data
        if state == "uncertain":
            self.pending = True
        if hasattr(os, "O_DIRECTORY"):
            fd = os.open(self.path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        self.pending = state == "uncertain"


def _selection(policy, current, exclude, rescue, limit):
    required = status._leader_windows(policy, current)
    usage = status._usage(policy, required)
    rows, now = usage["readings"], time.time()
    if rescue:
        proof = failover._state(current, policy["routes"][current], policy["settings"], rows,
                                now, limit, status._MAX_AGE)
        _check(proof["action"] == "replace", "Rescue needs RED quota or an explicit usage limit message.")
    result = select_leader(policy, current, rows, now, exclude=exclude, max_age=status._MAX_AGE)
    choices = [item for item in [result["next"], *result["alternatives"]] if item]
    if limit:
        failed = policy["routes"][current]
        pools = [failed["pool"], *failed["extra_pools"]]
        choices = [item for item in choices if policy["settings"]["pools"][item["pool"]]["vetoed_by"]
                   not in pools]
    return result["current"]["action"], choices


def _matches(item, *sources):
    for source in sources:
        for name in ("agent", "model", "effort"):
            if item.get(name) is not None and name in source and source[name] != item[name]:
                return False
    return True


class OutsideBrief(ValueError):
    """The resolved brief path leaves the project."""


def _brief(path, root):
    file = Path(path)
    resolved = file.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise OutsideBrief
    name = resolved.relative_to(root).as_posix()
    if (file.is_symlink() or not file.is_file() or file.stat().st_size > 65536
            or not re.fullmatch(r"[\w./ -]{1,512}", name)):
        raise ValueError
    return name


def _launch(journal, worktree_id, brief, item):
    """Invite the selected leader and return whether Orca reported its model."""
    prompt = (f'Read the brief file "./{brief}". Run modelier handoff --accept {journal.data["key"]} '
              '--apply --json. Coordinate only if it succeeds with result moved.')
    args = ["agent", "launch", "--agent", item["agent"], "--model", item["model"],
            "--surface", "chat", "--worktree", "id:" + worktree_id, "--prompt", prompt]
    if item["effort"] is not None:
        args.extend(["--effort", item["effort"]])
    journal.save("uncertain", step="launch", worktree_hash=_digest(worktree_id))
    result = _orca(*args, journal=journal)
    outcome = result["outcome"]
    _check(outcome["kind"] == "structured", "Orca did not open a chat. Inspect the terminal.")
    new = _session(outcome["sessionId"])
    _check(new != journal.data["old"], "Orca returned the old leader.")
    journal.save("uncertain", new=new)
    place = _chat(new)
    _check(result.get("worktreeId", worktree_id) == place["worktreeId"] == worktree_id,
           "Orca reported a different worktree.")
    receipt = result.get("receipt", {})
    sources = [place, outcome, result, receipt, receipt.get("effective", {}), result.get("effective", {}),
               outcome.get("effective", {})]
    _check(_matches(item, *sources), "Orca returned a different agent, model or effort.")
    _check(result["prompt"]["outcome"] == "journaled", "Orca did not confirm the prompt.")
    journal.save("invited")
    return any(source.get("model") for source in sources)


def _take(journal):
    data = journal.data
    run, new = data["run"], data["new"]
    journal.save("uncertain", step="run-use", retry=None)
    receipt = _orca("orchestration", "run-use", "--id", run, journal=journal)
    actual = _run(run, "run-current")
    previous = receipt["previousCoordinator"]
    bound = receipt["run"]
    _check(bound["id"] == run and _session(previous["address"]) == data["old"]
           and previous["consumerGeneration"] == data["generation"] < actual["consumer_generation"]
           and bound["consumer_generation"] == actual["consumer_generation"] and _owner(bound) in (None, new)
           and _owner(actual) in (None, new), "Unexpected coordinator. Check both chats and the Run owner.")
    snapshot = _snapshot(run)
    journal.save("moved", generation=actual["consumer_generation"])
    return snapshot


def _prepare(args, journal, info):
    data = journal.data
    root = Path(_git("rev-parse", "--show-toplevel")).resolve(strict=True)
    caller, place = _caller()
    if args.accept or args.rescue:
        _check(_in_worktree(place["worktreeId"], root), "Use a chat in this Git worktree.")
    current = data["current"] if args.accept else args.current
    policy = status.read_policy()
    route = policy["routes"][current]
    if args.accept:
        _check(data["state"] == "invited" and caller == data["new"], "Only the invited chat can accept.")
        _check(data.get("worktree_hash") == _digest(place["worktreeId"]),
               "Use the Orca worktree recorded in the invitation.")
        if not _matches(data["pin"], place):
            if args.apply:
                journal.save("uncertain")
            raise Stop("Orca returned a different agent, model or effort.")
    exclude = data["exclude"] if args.accept else args.exclude
    action, choices = _selection(policy, current, exclude, args.rescue, args.limit_reached)
    info["action"] = action
    if args.rescue or args.accept:
        _check(_orca("orchestration", "run-current")["run"] is None, "Use an unbound chat.")
        run_id = data["run"] if args.accept else args.run
        run = _run(run_id, "run-show", "--id", run_id)
        if args.accept:
            old = data["old"]
            _check(run["consumer_generation"] == data["generation"] and _owner(run) in (None, old),
                   "The Run owner changed. Check both chats.")
            choices = [item for item in choices
                       if all(item[name] == data["pin"][name] for name in ("route", "agent", "model", "effort"))]
        else:
            info["warning"] = _WARNING
            if (not _owner(run) and data.get("state") == "moved"
                    and data["generation"] == run["consumer_generation"]):
                old = data["new"]
            else:
                old = _old_chat(run)
            chat = _chat(old)
            _check(_matches(route, chat), "Check the route of the old chat.")
            _check(old != caller and chat["state"] in ("done", "idle")
                   and chat.get("mainAgentState", chat["state"]) in ("done", "idle"),
                   "The old chat must match the route and have no active turn.")
            _check(choices and _matches(choices[0], place), "Use a chat for the selected next leader.")
    else:
        old = caller
        run = _run(args.run, "run-current")
        _check(_owner(run) in (None, caller) and _matches(route, place), "Check the current leader.")
        if action != "handoff" and not args.owner_request:
            return 3, "stopped", "The current leader has no handoff instruction."
        worktree_id = _destination(root, place.get("worktreeId"))
    _check(choices, "No eligible next leader. Check quota and choices.")
    pin = {name: choices[0][name] for name in ("route", "agent", "model", "effort")}
    if any(value and (value.startswith("-") or not value.isprintable() or "@" in value)
           for value in pin.values()):
        raise ValueError
    if any("@" in name for name in [current, *exclude]):
        raise ValueError
    info["next"] = pin
    if not args.apply:
        return 0, "plan", "Take the Run." if args.accept or args.rescue else "Invite the next leader."
    if not args.accept:
        key = journal.path.stem + secrets.token_hex(16)
        journal.data = dict(key=key, run=args.run, generation=run["consumer_generation"], old=old,
                            current=current, exclude=exclude, pin=pin)
        if len(json.dumps(journal.data)) > 15000:
            raise ValueError
        info["key"] = key
        if not args.rescue:
            reported = _launch(journal, worktree_id, _brief(args.brief_file, root), pin)
            if not reported:
                info["warning"] = "Orca did not report the model. Check the model in the invited chat."
            return 0, "invited", "Stop coordinating. Only the invited chat can accept."
        journal.data["new"] = caller
    info.update(_take(journal))
    return 0, "moved", "The new chat coordinates the Run."


def _execute(args, journal, key, info):
    with journal.open(args.apply or args.cancel) as data:
        opened = data and data["state"] in ("uncertain", "invited")
        if key:
            _check(opened and data["key"] == key, "Check the key of the open handoff.")
            if args.cancel:
                journal.save("cancelled")
                info["next"] = data["pin"]
                if data.get("new"):
                    info["inspect"] = "orca_session_id:" + data["new"]
                return 0, "cancelled", "Only the journal closed. " + _INSPECT
        elif opened:
            info["key"] = data["key"]
            return 4, data["state"], "A handoff is open. " + _INSPECT
        return _prepare(args, journal, info)


def command(args):
    key = args.accept if args.accept is not None else args.cancel
    info = {}
    journal = None
    try:
        if key is not None:
            if (not _KEY.fullmatch(key) or args.run is not None or args.current is not None or args.exclude
                    or args.brief_file is not None or args.owner_request or args.limit_reached
                    or (args.cancel and args.apply)):
                return invalid(args.json)
        else:
            if not args.run or not _ID.fullmatch(args.run) or not args.current:
                return invalid(args.json)
            if args.rescue:
                if args.brief_file is not None or args.exclude or args.owner_request:
                    return invalid(args.json)
            elif not args.brief_file or args.limit_reached:
                return invalid(args.json)
            else:
                _brief(args.brief_file, Path(_git("rev-parse", "--show-toplevel")).resolve())
        journal = Journal(key[:32] if key else _index(args.run))
        code, result, message = _execute(args, journal, key, info)
    except OutsideBrief:
        return _emit(args.json, 2, "invalid", "Use a brief file inside the current Git worktree.")
    except Exception as error:
        if journal and journal.pending:
            code, result = 4, "uncertain"
            message = (str(error) + " " if isinstance(error, Stop) else "") + _INSPECT
        elif isinstance(error, Stop):
            code, result, message = 3, "blocked", str(error)
        elif isinstance(error, (choice_commands.EditError, OSError, json.JSONDecodeError)):
            code, result, message = 2, "invalid", "Check the brief, state directory, journal and lock."
        else:
            return invalid(args.json)
    return _emit(args.json, code, result, message, **info)
