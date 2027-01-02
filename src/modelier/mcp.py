"""MCP stdio server for clients that negotiate a session with initialize."""

import json
import sys
from contextlib import suppress

from . import reservations, status
from .policy import DOMAINS, TIERS, PolicyError


_MAX_LINE = 1024 * 1024
_VERSIONS = ("2025-11-25", "2025-06-18")
_INSTRUCTIONS = ("Call route before starting a worker. If the policy has reservations, set "
                 "reserve to true for a real start. For a review, pass the route IDs of "
                 "all authors in author to exclude their vendors. If primary is null, "
                 "no route is available. Call status to inspect quota and all policy cells. "
                 "Call leader to see if a leader must hand off. Call failover when a worker "
                 "stopped. These two only recommend. If a result has choices.notes, read and obey "
                 "them. They are rules of the user that modelier cannot calculate.")
_TOOLS = [
    {
        "name": "route", "description": "Select a model and effort for one task.",
        "inputSchema": {
            "type": "object", "additionalProperties": False, "required": ["tier", "domain"],
            "properties": {
                "tier": {"type": "string", "enum": TIERS},
                "domain": {"type": "string", "enum": DOMAINS},
                "reserve": {"type": "boolean", "default": False,
                            "description": "Reserve quota for the primary route. End with modelier release ID."},
                "author": {"type": "array", "items": {"type": "string"},
                           "description": "Author route IDs to exclude by vendor."},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "status", "description": "Show quota and all policy cells.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "leader",
        "description": ("Tell if the current leader must hand off, and which route can lead next. "
                        "This tool recommends only. It never starts, stops or renames an agent. "
                        "The action unknown is not a reason to hand off."),
        "inputSchema": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "current": {"type": "string", "description": "The route ID of the current leader."},
                "exclude": {"type": "array", "items": {"type": "string"},
                            "description": "Route IDs that must not lead next."},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "failover",
        "description": ("Tell if quota stopped a worker, and which route can continue its task. "
                        "This tool recommends only. It never starts or stops an agent. With the action "
                        "not_quota or unknown, find the cause before you start the task again. Set "
                        "limit_reached only if you saw a clear usage limit message from the provider. "
                        "A 429 response, a timeout, a login error or a lost process is not such a message."),
        "inputSchema": {
            "type": "object", "additionalProperties": False, "required": ["tier", "domain", "failed"],
            "properties": {
                "tier": {"type": "string", "enum": TIERS},
                "domain": {"type": "string", "enum": DOMAINS},
                "failed": {"type": "string", "description": "The route ID of the stopped worker."},
                "limit_reached": {"type": "boolean",
                                  "description": "The provider showed a clear usage limit message."},
                "author": {"type": "array", "items": {"type": "string"},
                           "description": "Author route IDs to exclude by vendor."},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
]


def _tool_error(text):
    return {"isError": True, "content": [{"type": "text", "text": text}]}


def _call(config, name, args):
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return _tool_error("Give tool arguments as a JSON object.")
    try:
        if name == "status":
            if args:
                return _tool_error("Call status with no arguments.")
            result = status.status(status.read_policy(config))
        elif name == "leader":
            exclude = args.get("exclude", [])
            if (args.keys() - {"current", "exclude"} or not isinstance(args.get("current", ""), str)
                    or not isinstance(exclude, list) or not all(isinstance(r, str) for r in exclude)):
                return _tool_error("Optionally use a route ID in current and an array of route IDs in exclude.")
            result = status.leader(status.read_policy(config), args.get("current"), exclude)
        elif name == "failover":
            tier, domain, failed = args.get("tier"), args.get("domain"), args.get("failed")
            limit_reached, authors = args.get("limit_reached", False), args.get("author", [])
            if (args.keys() - {"tier", "domain", "failed", "limit_reached", "author"}
                    or tier not in TIERS or domain not in DOMAINS or not isinstance(failed, str)
                    or not isinstance(limit_reached, bool)
                    or not isinstance(authors, list) or not all(isinstance(a, str) for a in authors)):
                return _tool_error("Use a tier and domain from tools/list, a route ID in failed and "
                                   "optionally a boolean limit_reached and an author array of route IDs.")
            result = status.failover(status.read_policy(config), tier, domain, failed,
                                     limit_reached, authors)
        else:
            tier, domain = args.get("tier"), args.get("domain")
            authors = args.get("author", [])
            reserve = args.get("reserve", False)
            if (args.keys() - {"tier", "domain", "author", "reserve"}
                    or tier not in TIERS or domain not in DOMAINS or not isinstance(reserve, bool)
                    or not isinstance(authors, list) or not all(isinstance(a, str) for a in authors)):
                return _tool_error("Use a tier and domain from tools/list and optionally "
                                   "an author array of route IDs and a boolean reserve.")
            result = status.route(status.read_policy(config), tier, domain, authors, reserve=reserve)
        return {"isError": False, "structuredContent": result,
                "content": [{"type": "text", "text": json.dumps(result)}]}
    except (status.InputError, PolicyError, reservations.ReservationError) as error:
        return _tool_error(str(error))
    except Exception:
        return _tool_error("Check the policy and Orca usage, then retry the call.")


def _error(code, message, request_id=None):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _invalid_constant(value):
    raise ValueError


class _Session:
    def __init__(self, config):
        self.config = config
        self.initialized = False

    def reply(self, line):
        try:
            request = json.loads(line.decode("utf-8"), parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            return _error(-32700, "Parse error")
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
                or not isinstance(request.get("method"), str)):
            return _error(-32600, "Invalid Request")
        if "id" not in request:  # Notifications never run tools or initialize a session.
            return None
        request_id = request["id"]
        if type(request_id) not in (str, int):
            return _error(-32600, "Invalid Request")
        method = request["method"]
        params = request.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(-32602, "Invalid params", request_id)
        if method == "initialize":
            version = params.get("protocolVersion")
            client = params.get("clientInfo")
            if self.initialized:
                return _error(-32600, "Already initialized", request_id)
            if (not isinstance(version, str) or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(client, dict) or not isinstance(client.get("name"), str)
                    or not isinstance(client.get("version"), str)):
                return _error(-32602, "Invalid initialize params", request_id)
            self.initialized = True
            result = {
                "protocolVersion": version if version in _VERSIONS else _VERSIONS[0],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "modelier", "version": "0.5.0"},
                "instructions": _INSTRUCTIONS,
            }
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return _error(-32002, "Server not initialized", request_id)
        elif method == "tools/list":
            if params.get("cursor") is not None:
                return _error(-32602, "Invalid cursor", request_id)
            result = {"tools": _TOOLS}
        elif method == "tools/call":
            name = params.get("name")
            if name not in ("route", "status", "leader", "failover"):
                return _error(-32602, "Use route, status, leader or failover.", request_id)
            result = _call(self.config, name, params.get("arguments"))
        else:
            return _error(-32601, "Method not found", request_id)
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _serve(config, source, output):
    session = _Session(config)
    while line := source.readline(_MAX_LINE + 1):
        if len(line) > _MAX_LINE:
            # Discard the rest in bounded chunks so it cannot become another request.
            while line and not line.endswith(b"\n"):
                line = source.readline(_MAX_LINE)
            reply = _error(-32700, "Input line too long")
        else:
            reply = session.reply(line)
        if reply is not None:
            output.write((json.dumps(reply) + "\n").encode("utf-8"))
            output.flush()


def run(config):
    if sys.stdin is None or sys.stdout is None:
        return 0
    try:
        _serve(config, sys.stdin.buffer, sys.stdout.buffer)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError):
        # A broken pipe can fail again when Python flushes stdout on exit.
        with suppress(OSError, ValueError):
            sys.stdout.close()
    return 0
