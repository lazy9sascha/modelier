"""Check Claude Code Bash events without executing or expanding shell input."""

import json
import os
import re
import time
from pathlib import Path
from typing import NamedTuple

from .policy import DOMAINS, TIERS, _pairs, load_policy
from .route import _cell, _grade, select_route
from .usage_orca import read_usage


class _Word(NamedTuple):
    text: str
    dynamic: bool = False
    quoted: bool = False


class _Reader:
    """Read simple commands. Each substitution has its own quotes and pending documents."""

    def __init__(self, text):
        self.text = text
        self.pos = 0
        self.starts = []

    def read(self, end=""):
        text = self.text
        words, documents = [], []
        while self.pos < len(text):
            c = text[self.pos]
            if c in " \t":
                self.pos += 1
            elif text.startswith("\\\n", self.pos):
                self.pos += 2
            elif c == "#":
                self.pos = self._line_end()
            elif c == end or c in ";&|\n()":
                start = _start(words)
                if start is not None:
                    self.starts.append(start)
                words = []
                self.pos += 1
                if c == end:
                    if documents:
                        raise ValueError
                    return
                if c == "(":
                    self.read(")")
                if c == "\n":
                    for delimiter, strip in documents:
                        self._skip_document(delimiter, strip)
                    documents.clear()
            elif text.startswith("<<<", self.pos):
                self.pos += 3
            elif text.startswith("<<", self.pos):
                self.pos += 2
                strip = text.startswith("-", self.pos)
                self.pos += int(strip)
                while self.pos < len(text) and text[self.pos] in " \t":
                    self.pos += 1
                documents.append((self._word(end, delimiter=True).text, strip))
            else:
                words.append(self._word(end))
        if end or documents:
            raise ValueError
        start = _start(words)
        if start is not None:
            self.starts.append(start)
        return self.starts

    def _line_end(self):
        index = self.text.find("\n", self.pos)
        return len(self.text) if index < 0 else index

    def _skip_document(self, delimiter, strip):
        while self.pos < len(self.text):
            end = self._line_end()
            line = self.text[self.pos:end]
            self.pos = end + 1
            if (line.lstrip("\t") if strip else line) == delimiter:
                return
        raise ValueError

    def _word(self, end, delimiter=False):
        text, start = self.text, self.pos
        parts, quote = [], ""
        dynamic = quoted = False
        while self.pos < len(text):
            c = text[self.pos]
            if not quote and (c in " \t\n;&|()" or c == end or text.startswith("<<", self.pos)):
                break
            self.pos += 1
            if c == quote:
                quote = ""
            elif not quote and c in "'\"":
                quote, quoted = c, True
            elif quote == "'":
                parts.append(c)
            elif c == "\\":
                if self.pos == len(text):
                    raise ValueError
                nxt = text[self.pos]
                self.pos += 1
                if nxt != "\n":
                    quoted = True
                    if quote and nxt not in '\\"$`':
                        parts.append("\\")
                    parts.append(nxt)
            elif not delimiter and c in "$`":
                dynamic = True
                parts.append(c)
                if c == "`":
                    self.read("`")
                elif text.startswith("(", self.pos):
                    self.pos += 1
                    self.read(")")
            else:
                parts.append(c)
        if quote or self.pos == start:
            raise ValueError
        return _Word("".join(parts), dynamic, quoted)


_ASSIGNMENT = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*=")
_KEYWORDS = {"do", "then", "if", "elif", "else", "while", "until", "!", "{"}
_WRAPPERS = {"env", "command", "exec", "time", "nohup"}
_OPTIONS = {"--agent", "--model", "--effort"}


def _start(words):
    values = {}
    i = 0
    while i < len(words):
        word = words[i]
        if _ASSIGNMENT.match(word.text):
            name, _, value = word.text.partition("=")
            if name in ("MODELIER_TASK", "MODELIER_AUTHOR"):
                values[name] = _Word(value, word.dynamic)
        elif (i + 2 < len(words) and words[i + 1].text == "orchestration"
              and words[i + 2].text == "worker-start"):
            break
        elif word.text in _WRAPPERS:
            wrapper = word.text
            i += 1
            while i < len(words) and words[i].text.startswith("-"):
                flag = words[i].text
                i += 1
                if flag == "--":
                    break
                if wrapper == "env" and flag in ("-u", "--unset", "-C", "--chdir"):
                    i += 1
                if wrapper == "exec" and flag == "-a":
                    i += 1
            continue
        elif word.quoted or word.text not in _KEYWORDS:
            return None
        i += 1
    else:
        return None
    i += 3
    while i < len(words):
        word = words[i]
        name, equal, value = word.text.partition("=")
        i += 1
        if name == "--":
            break
        if name in ("--terminal", "--help"):
            return None
        if name in _OPTIONS:
            if equal:
                values[name] = _Word(value, word.dynamic)
            elif i < len(words) and not words[i].text.startswith("--"):
                values[name] = words[i]
                i += 1
            else:
                values[name] = _Word("")
    return values


def _config(path):
    if path is None:
        home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        path = Path(home) / "modelier" / "config.json"
    path = Path(path).expanduser()
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_pairs)
    if (not isinstance(data, dict) or set(data) - {"schema", "policy", "mode"}
            or type(data.get("schema")) is not int or data["schema"] != 1
            or not isinstance(data.get("policy"), str) or not data["policy"].strip()
            or data.get("mode", "warn") not in ("warn", "block")):
        raise ValueError
    return path.parent / Path(data["policy"]).expanduser(), data.get("mode", "warn")


class _Check(NamedTuple):
    policy: dict
    tier: str
    domain: str
    authors: list
    slot: dict


def _prepare(values, policy, warnings, violations):
    unknown = [name for name, word in values.items() if word.dynamic]
    missing = [name for name in ("--agent", "--model") if not values.get(name, _Word("")).text]
    if unknown or missing:
        warnings.append("not checked: " + ", ".join(unknown + missing))
        return
    name = next((key for key, route in policy["routes"].items()
                 if route["agent"] == values["--agent"].text
                 and route["model"] == values["--model"].text), None)
    if name is None:
        violations.append("no policy route for this agent and model")
        return
    authors = values["MODELIER_AUTHOR"].text.split(",") if "MODELIER_AUTHOR" in values else []
    if any(author not in policy["routes"] for author in authors):
        violations.append("invalid MODELIER_AUTHOR")
        return
    if "MODELIER_TASK" not in values:
        warnings.append("set MODELIER_TASK=standard/coding before the program, checking quota only")
        slot = dict(route=name, rank=0, emergency=False, rank_when_expiring=None, effort=None)
        single = dict(policy, cells={"standard": {"coding": [slot]}})
        return _Check(single, "standard", "coding", [], slot)

    tier, _, domain = values["MODELIER_TASK"].text.partition("/")
    if tier not in TIERS or domain not in DOMAINS:
        violations.append("invalid MODELIER_TASK")
        return
    if domain == "review" and not authors:
        warnings.append("missing MODELIER_AUTHOR for review")
    slot = next((s for s in _cell(policy, tier, domain) if s["route"] == name), None)
    if slot is None:
        violations.append("route outside the task cell")
        return
    if slot["effort"] != (values["--effort"].text if "--effort" in values else None):
        warnings.append("use --effort " + slot["effort"] if slot["effort"] else "omit --effort")
    return _Check(policy, tier, domain, authors, slot)


def _check(check, usage, now, warnings, violations):
    policy, tier, domain, authors, slot = check
    result = select_route(policy, tier, domain, usage["readings"], now, max_age=1800,
                          withheld=usage.get("withheld", ()), authors=authors)
    for rejected in result["rejected"]:
        if rejected["route"] != slot["route"]:
            continue
        reason = rejected["reason"]
        pool = policy["routes"][slot["route"]]["pool"]
        for prefix in ("limited_by_", "vetoed_by_"):
            if reason.startswith(prefix):
                pool = reason[len(prefix):]
        grade = _grade(pool, usage["readings"], policy["settings"], now, 1800)
        detail = "no reading" if grade["blind"] and pool in usage.get("withheld", ()) else grade["reason"]
        violations.append(f"{reason} ({detail})")
        return
    primary = result["primary"]
    if primary["route"] != slot["route"]:
        effort = primary["effort"] or "none"
        warnings.append(f"primary agent {primary['agent']}, model {primary['model']}, effort {effort}")


def _output(messages, deny=False):
    if not messages:
        return None
    text = "modelier: " + "; ".join(messages)
    text = "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii")
                   for c in text[:2000])[:2000]
    output = {"hookEventName": "PreToolUse"}
    if deny:
        output.update(permissionDecision="deny", permissionDecisionReason=text)
    else:
        output.update(additionalContext=text)
    return {"hookSpecificOutput": output}


def run(stream, config, metered_pools):
    """Keep private input and exceptions out of both output streams."""
    stage = "event"
    try:
        event = json.load(stream)
        if event.get("tool_name") != "Bash":
            return None
        command = event["tool_input"]["command"]
        if not isinstance(command, str):
            raise ValueError
        try:
            starts = _Reader(command).read()
        except (ValueError, RecursionError):
            if "orchestration" in command and "worker-start" in command:
                return _output(["not checked: cannot read shell command"])
            return None
        if not starts:
            return None
        stage = "configuration"
        path, mode = _config(config)
        stage = "policy"
        policy = load_policy(path)
        stage = "worker start"
        warnings, violations, checks, pools = [], [], [], set()
        for values in starts:
            check = _prepare(values, policy, warnings, violations)
            if check:
                checks.append(check)
                pools.update(metered_pools(check.policy, check.tier, check.domain))
        usage = read_usage(sorted(pools), max_age=1800) if pools else {"readings": []}
        now = time.time()
        for check in checks:
            _check(check, usage, now, warnings, violations)
        return _output(violations + warnings, mode == "block" and bool(violations))
    except Exception:
        return _output([f"not checked: cannot process {stage}"])
