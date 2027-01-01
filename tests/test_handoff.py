"""Exercise the CLI in a temporary Git worktree. Only the fictional Orca below can run."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


ORCA = r'''
import json
import os
from pathlib import Path
import signal
import sys
import time

argv = sys.argv[1:]
action = argv[1] if argv[0] in ("agent", "orchestration", "account") else argv[0]
fault = os.environ.get("FAULT", "")
caller = os.environ["ORCA_AGENT_SESSION_ID"]
root = os.environ["PROJECT"]
with open(Path(root) / "calls", "a") as log:
    print(json.dumps(argv), file=log)
def arg(name):
    return argv[argv.index(name)+1]
def respond(**data):
    print(json.dumps({"ok": True, "result": data}))
    sys.exit(0)
def error(code="failed", **data):
    print(json.dumps({"ok": False, "error": {"code": code, "data": data, "message": "PRIVATE ERROR"}}))
    sys.exit(1)

if action == "list":
    def usage(name, used):
        if used is None:
            return dict(provider=name, status="unavailable")
        return dict(provider=name, status="ok", updatedAt=time.time()*1000, weekly=dict(usedPercent=used),
                    session=dict(usedPercent=used, windowMinutes=300) if name=="bistro" else None)
    respond(rateLimits={name:usage(name, value) for name, value in json.loads(os.environ["USAGE"]).items()},
            accountId="PRIVATE ACCOUNT")
assert arg("--environment") == "local"
worktree = "repo::" + root + os.environ.get("FAKE_WORKTREE_SUFFIX", "")
if action == "worktree":
    assert argv == ["worktree", "current", "--environment", "local", "--json"]
    if fault=="ambiguous-tree" and os.environ.get("ORCA_WORKTREE_ID") != worktree:
        error(code="selector_ambiguous")
    if fault=="unknown-tree":
        error(code="selector_not_found")
    if fault=="empty-tree":
        respond(worktree=None)
    if fault=="missing-id":
        respond(worktree=dict(path=root))
    respond(worktree=dict(id="repo::/" if fault=="wrong-id" else worktree,
                          path="/" if fault=="wrong-path" else root))
owner = Path(root) / "owner"
holder = owner.read_text()
run = dict(id="run_sample", coordinator_handle="orca_session_id:" + holder,
           consumer_generation=1 if holder=="old" else 2)
if fault in ("hidden", "no-holder"):
    run["coordinator_handle"] = None
if action == "status":
    respond(caller=dict(live=True, orcaSessionId="orca_session_id:" + caller, worker=fault=="worker"))
if action == "show":
    who = argv[2].split(":")[-1]
    if fault=="lost-show" and who=="new":
        error()
    kind = "terminal" if fault=="terminal-caller" else "chat"
    agent = "ash" if who=="old" else ("elm" if who=="third" else "fir")
    if fault=="bistro":
        agent = "bistro-cli" if who=="old" else "cellar-cli"
    place = dict(orcaSessionId=who, kind=kind, agent=agent, worktreeId=worktree,
                 state="working" if who!="old" or fault=="busy" else "done")
    if fault=="wrong-show-model" and who=="new":
        place["model"] = "fir-two"
    if fault=="wrong-old-model" and who=="old":
        place["model"] = "ash-two"
    if fault=="other-workspace" and who=="new":
        place["worktreeId"] = "repo::" + root
    if who=="old" and os.environ.get("OUTSIDE_LEADER"):
        place["worktreeId"] = "folder::" + os.environ["HOME"]
    if fault=="wrong-session":
        place["orcaSessionId"] = "other"
    if fault=="wrong-tree" and who=="new":
        place["worktreeId"] = "repo::/"
    if fault=="busy-main":
        place["mainAgentState"] = "working"
    respond(kind=kind, places=[place])
if action == "run-current":
    if fault=="wrong-owner":
        respond(run=dict(run, coordinator_handle="other"))
    if fault=="lost-current" and holder=="new":
        error()
    if fault=="already":
        respond(run=dict(run,id="other"))
    respond(run=run if holder==caller and fault!="wrong-current" else None)
if action == "run-show":
    assert arg("--id")=="run_sample"
    if fault=="changed":
        run["consumer_generation"] = 3
    respond(run=run)
if action in ("launch","run-use"):
    journal, = Path(os.environ["XDG_STATE_HOME"]).glob("modelier/handoff/*.json")
    data = json.loads(journal.read_bytes())
    assert data["state"]=="uncertain" and data["step"]==action
    if fault=="slow":
        time.sleep(0.3)
    if fault=="die-"+action:
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(0)
    if action=="run-use":
        assert arg("--id")=="run_sample"
        owner.write_text(caller)
    if fault=="lost-"+action:
        error()
    if fault=="unsafe":
        error(retrySafe=False,operationId="do-not-retry")
    if fault=="broken-"+action:
        print("PRIVATE ERROR")
        sys.exit(0)
    if fault in ("retry-"+action, "twice-"+action):
        flag = "--retry-launch" if action=="launch" else "--retry-request"
        if flag not in argv or fault.startswith("twice"):
            error(**{"operationId" if action=="launch" else "orchestrationRequestId": "same-id"})
        assert arg(flag)=="same-id" and data["retry"]=="same-id"
    if action=="launch":
        assert arg("--surface")=="chat" and arg("--worktree")=="id:"+worktree
        outcome = dict(kind="terminal" if fault=="terminal" else "structured",
                       sessionId="third" if arg("--agent")=="elm" else "new")
        if fault=="wrong-model":
            outcome["model"]="other"
        if fault=="wrong-effort":
            outcome["effort"]="minimal"
        if fault=="receipt-model":
            outcome["effective"]={"model":arg("--model")}
        if fault=="other-workspace":
            worktree = "repo::" + root
        respond(outcome=outcome, worktreeId="repo::/" if fault=="launch-tree" else worktree,
                receipt={"mode":"structured","preferred":"chat","reason":"requested","detail":"chat"},
                prompt={"outcome":"failed" if fault=="delivery" else "journaled"})
    respond(run=dict(run, consumer_generation=2, coordinator_handle=caller),
            previousCoordinator=dict(address="orca_session_id:" + ("other" if fault=="previous" else "old"),
                                     consumerGeneration=1))
if action=="task-list":
    if fault=="lost-tasks":
        error()
    respond(runId="run_sample",tasks=[dict(id="t1",status="dispatched",parent_id=None,
             created_by_run_generation=0 if fault=="no-holder" else 1, spec="PRIVATE SPEC"),
             dict(id="t2",status="completed",parent_id=None,created_by_run_generation=0)])
if action=="dispatch-show":
    respond(dispatch=dict(run_id="run_sample",task_id="t1",depth=1,creator_dispatch_id=None,
                          creator_orca_session_id="old"))
if action=="worker-list":
    assert "--include-remote" in argv
    if fault=="lost-workers":
        error()
    more = "--cursor" not in argv
    row = dict(dispatchId="d1" if more else "d2",runId="run_sample",taskId="t1",
               dispatchStatus="dispatched",workerState="ready",terminalState="retained")
    respond(workers=[row,dict(row, dispatchStatus="completed", terminalState="active")],
            page=dict(hasMore=more, nextCursor="page" if more else None))
error()
'''


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tree = self.root / "work"
        self.tree.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.tree, check=True)
        self.state = self.root / "state"
        self.config = self.root / "config" / "modelier"
        self.config.mkdir(parents=True)
        (self.config / "config.json").write_text('{"schema":1,"policy":"policy.json"}')
        self.policy = {
            "schema": 1, "settings": {"pools": {"ash": {}, "fir": {"overflow": True}, "elm": {}}},
            "routes": {n: dict(agent=n, model=n+"-one", pool=n, vendor=n) for n in ("ash", "fir", "elm")},
            "cells": {"fast": {"*": [{"route": "ash", "rank": 1}]}},
            "leaders": [{"route": "ash"}, {"route": "fir", "effort": "high"}, {"route": "elm"}],
        }
        self.save_policy()
        self.usage = {"ash": 96, "fir": 10, "elm": 10}
        self.owner = self.tree / "owner"
        self.owner.write_text("old")
        self.brief = self.tree / "brief file.md"
        self.brief.write_text("PRIVATE BRIEF")
        self.base = ["--run", "run_sample", "--current", "ash"]
        self.start = [*self.base, "--brief-file", self.brief.name]
        self.rescue = ["--rescue", *self.base]
        binary = self.root / "orca"
        binary.write_text("#!" + sys.executable + " -S\n" + ORCA)
        binary.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.root), PROJECT=str(self.tree),
                        XDG_CONFIG_HOME=str(self.config.parent),
                        XDG_STATE_HOME=str(self.state), ORCA_CLI_COMMAND=str(binary), ORCA_TERMINAL_HANDLE="",
                        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))

    def save_policy(self):
        (self.config / "policy.json").write_text(json.dumps(self.policy))

    def spawn(self, *args, caller="old", fault="", machine=True, cwd=None):
        env = dict(self.env, ORCA_AGENT_SESSION_ID=caller, FAULT=fault, USAGE=json.dumps(self.usage))
        return subprocess.Popen([sys.executable, "-B", "-m", "modelier", "handoff", *args,
                                 *(["--json"] if machine else [])], cwd=cwd or self.tree, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def call(self, *args, code=0, **kwargs):
        process = self.spawn(*args, **kwargs)
        out, err = process.communicate(timeout=30)
        self.assertEqual((process.returncode, err), (code, ""), out)
        self.assertNotIn("PRIVATE", out)
        if code:
            self.assertNotIn("run_sample", out)
            self.assertNotIn("orca_session_id:", out)
        return json.loads(out)

    def calls(self):
        log = self.tree / "calls"
        return [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []

    def changes(self):
        return [row for row in self.calls() if row[0]=="agent" and row[1]!="show"
                or row[0]=="orchestration" and row[1] not in
                ("task-list", "worker-list", "dispatch-show", "run-current", "run-show")]

    def journal(self):
        path, = self.state.glob("modelier/handoff/*.json")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        text = path.read_text()
        for private in ("PRIVATE", "Coordinate only", self.brief.name, str(self.root)):
            self.assertNotIn(private, text)
        return json.loads(text)

    def invite(self, **kwargs):
        result = self.call(*self.start, "--apply", **kwargs)
        self.assertEqual(result["result"], "invited")
        return result["key"]

    def accept(self, key, **kwargs):
        return self.call("--accept", key, "--apply", caller="new", **kwargs)

    def test_folder_workspace_plan(self):
        plain = self.call(*self.start)
        self.assertEqual(plain["result"], "plan")
        self.env["FAKE_WORKTREE_SUFFIX"] = "::workspace:" + "ab-012" * 6
        self.assertEqual(self.call(*self.start, fault="ambiguous-tree"), plain)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.changes())
        key = self.invite(fault="ambiguous-tree")
        self.assertFalse(any(row[:2] == ["worktree", "current"] for row in self.calls()))
        launch, = self.changes()
        self.assertEqual(launch[launch.index("--worktree") + 1],
                         "id:repo::" + str(self.tree) + self.env["FAKE_WORKTREE_SUFFIX"])
        self.assertEqual(self.accept(key)["result"], "moved")

    def test_outside_leader_resolves_ambiguous_workspace_with_full_id(self):
        self.env["OUTSIDE_LEADER"] = "yes"
        self.env["FAKE_WORKTREE_SUFFIX"] = "::workspace:" + "ab-012" * 6
        self.env.pop("ORCA_WORKTREE_ID", None)
        for flags in ([], ["--apply"]):
            result = self.call(*self.start, *flags, fault="ambiguous-tree", code=3)
            self.assertEqual(result["result"], "blocked")
            self.assertIn("Set ORCA_WORKTREE_ID to the full workspace ID and run the command again.",
                          result["message"])
            self.assertNotIn(str(self.root), result["message"])
        self.assertEqual(sum(row[:2] == ["worktree", "current"] for row in self.calls()), 2)
        self.assertFalse(self.changes())
        self.assertFalse(list(self.state.glob("modelier/handoff/*.json")))
        workspace = "repo::" + str(self.tree) + self.env["FAKE_WORKTREE_SUFFIX"]
        self.env["ORCA_WORKTREE_ID"] = workspace
        self.invite(fault="ambiguous-tree")
        launch, = self.changes()
        self.assertEqual(launch[launch.index("--worktree") + 1], "id:" + workspace)

    def test_invite_from_outside_leader_in_project_subdirectory(self):
        self.env["OUTSIDE_LEADER"] = "yes"
        self.env["FAKE_WORKTREE_SUFFIX"] = "::workspace:" + "ab-012" * 6
        subdir = self.tree / "subdir"
        subdir.mkdir()
        args = [*self.base, "--brief-file", "../" + self.brief.name]
        self.assertEqual(self.call(*args, cwd=subdir)["result"], "plan")
        self.assertFalse(self.state.exists())
        self.assertFalse(self.changes())
        result = self.call(*args, "--apply", cwd=subdir)
        self.assertEqual(result["result"], "invited")
        launch, = self.changes()
        self.assertEqual(launch[launch.index("--worktree")+1],
                         "id:repo::" + str(self.tree) + self.env["FAKE_WORKTREE_SUFFIX"])
        self.assertIn('"./brief file.md"', launch[launch.index("--prompt")+1])
        self.assertEqual(self.journal()["state"], "invited")
        self.assertEqual(self.accept(result["key"])["result"], "moved")

    def test_unidentified_destination_blocks_plan_and_launch(self):
        self.env["OUTSIDE_LEADER"] = "yes"
        for fault in ("unknown-tree", "empty-tree", "missing-id", "wrong-id", "wrong-path"):
            for flags in ([], ["--apply"]):
                with self.subTest(fault=fault, flags=flags):
                    result = self.call(*self.start, *flags, fault=fault, code=3)
                    self.assertEqual(result["result"], "blocked")
                    self.assertIn("orca worktree current", result["message"])
                    self.assertNotIn(str(self.root), result["message"])
        self.assertFalse(self.changes())
        self.assertFalse(list(self.state.glob("modelier/handoff/*.json")))

    def test_accept_checks_invited_workspace_and_git_root(self):
        self.env["FAKE_WORKTREE_SUFFIX"] = "::workspace:" + "ab-012" * 6
        key = self.invite()
        for fault in ("wrong-tree", "other-workspace"):
            self.call("--accept", key, caller="new", fault=fault, code=3)
            self.accept(key, fault=fault, code=3)
        other = self.root / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        self.accept(key, cwd=other, code=3)
        self.assertEqual(self.journal()["state"], "invited")
        self.assertEqual(len(self.changes()), 1)
        self.assertEqual(self.accept(key)["result"], "moved")

    def test_legacy_invitation_without_destination_can_only_be_cancelled(self):
        key = self.invite()
        data = self.journal()
        del data["worktree_hash"]
        path, = self.state.glob("modelier/handoff/*.json")
        path.write_text(json.dumps(data))
        self.accept(key, code=3)
        self.call(*self.start, "--apply", code=4)
        self.assertEqual(self.call("--cancel", key)["result"], "cancelled")
        self.assertEqual(len(self.changes()), 1)

    def test_launch_into_other_workspace_at_same_path(self):
        self.env["FAKE_WORKTREE_SUFFIX"] = "::workspace:" + "ab-012" * 6
        result = self.call(*self.start, "--apply", fault="other-workspace", code=4)
        self.assertEqual(result["result"], "uncertain")
        self.accept(result["key"], code=3)
        self.assertEqual(len(self.changes()), 1)

    def test_invalid_folder_workspace_suffix(self):
        suffix = "::workspace:" + "ab-012" * 6
        for value in (suffix[:-1], suffix + "a", suffix.replace("workspace", "folder"),
                      suffix + "/child", suffix[:-1] + "A", suffix + "\n"):
            with self.subTest(suffix=value):
                self.env["FAKE_WORKTREE_SUFFIX"] = value
                result = self.call(*self.start, code=3)
                self.assertEqual(result["result"], "blocked")
                self.assertIn("orca worktree current", result["message"])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.changes())

    def test_plan_and_transfer(self):
        plan = self.call(*self.start)
        self.assertEqual(plan["next"]["model"], "fir-one")
        self.assertEqual(plan["result"], "plan")
        self.assertFalse(self.state.exists())
        self.assertFalse(self.changes())
        invitation = self.call(*self.start, "--apply", fault="hidden")
        self.assertEqual(invitation["result"], "invited")
        self.assertIn("model", invitation["warning"])
        key = invitation["key"]
        launch, = self.changes()
        for flag, value in [("--model", "fir-one"), ("--effort", "high"), ("--agent", "fir")]:
            self.assertEqual(launch[launch.index(flag)+1], value)
        prompt = launch[launch.index("--prompt")+1]
        self.assertIn(self.brief.name, prompt)
        self.assertIn("--accept " + key + " --apply", prompt)
        self.assertNotIn("PRIVATE", prompt)
        self.assertEqual(self.journal()["state"], "invited")
        self.assertEqual(self.call("--accept", key, caller="new")["result"], "plan")
        self.assertEqual(len(self.changes()), 1)
        result = self.accept(key, fault="hidden")
        self.assertEqual(result["result"], "moved")
        self.assertEqual(result["tasks"], [{"id": "t1", "status": "dispatched"}])
        self.assertEqual([item["dispatch"] for item in result["workers"]], ["d1", "d2"])
        self.assertIn(self.brief.name, result["git"])
        self.assertEqual(self.journal()["state"], "moved")
        self.accept(key, code=3)
        self.assertEqual([x[1] for x in self.changes()], ["launch", "run-use"])

    def test_owner_override(self):
        for used, action in ((5, "continue"), (70, "warn"), (None, "unknown")):
            self.usage["ash"] = used
            self.assertEqual(self.call(*self.start, "--apply", code=3)["action"], action)
            self.assertEqual(self.call(*self.start, "--owner-request")["result"], "plan")
        self.assertFalse(self.changes())

    def test_choices_exclusions_and_paid_overflow(self):
        self.assertEqual(self.call(*self.start, "--exclude", "fir")["next"]["route"], "elm")
        self.usage["fir"] = 100
        self.assertEqual(self.call(*self.start)["next"]["route"], "elm")
        (self.config / "choices.json").write_text('{"schema":1,"avoid":[{"id":"a1","route":"elm"}]}')
        self.call(*self.start, "--apply", code=3)
        self.assertFalse(self.changes())

    def test_eliminated_first_choice_and_default_effort(self):
        key = self.call(*self.start, "--exclude", "fir", "--apply")["key"]
        self.assertNotIn("--effort", self.changes()[0])
        result = self.call("--accept", key, "--apply", caller="third")
        self.assertEqual(result["next"]["route"], "elm")

    def test_model_from_receipt_and_explicit_current(self):
        self.policy["routes"]["shade"] = dict(agent="ash", model="ash-two", pool="ash", vendor="ash")
        self.save_policy()
        invitation = self.call(*self.start, "--apply", fault="receipt-model")
        self.assertNotIn("warning", invitation)
        self.assertEqual(self.accept(invitation["key"])["result"], "moved")

    def test_accept_rechecks_quota_and_policy(self):
        key = self.invite()
        self.usage["fir"] = 100
        self.accept(key, code=3)
        self.usage["fir"] = 10
        self.policy["leaders"][1]["effort"] = "medium"
        self.save_policy()
        self.accept(key, code=3)
        self.assertEqual(len(self.changes()), 1)

    def test_conflict_first_reported_by_invited_chat(self):
        key = self.invite()
        self.call("--accept", key, caller="new", fault="wrong-show-model", code=3)
        self.assertEqual(self.journal()["state"], "invited")
        result = self.accept(key, fault="wrong-show-model", code=4)
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(self.journal()["state"], "uncertain")
        self.accept(key, code=3)
        self.assertEqual(len(self.changes()), 1)

    def test_identity_and_cancel(self):
        self.env["OUTSIDE_LEADER"] = "yes"
        for fault in ("terminal-caller", "wrong-session", "wrong-current", "wrong-owner", "worker", "wrong-old-model"):
            self.call(*self.start, "--apply", fault=fault, code=3)
        key = self.invite()
        self.call("--accept", key, "--apply", caller="wrong", code=3)
        self.call("--cancel", "a"*64, code=3)
        self.accept(key, fault="already", code=3)
        self.accept(key, fault="changed", code=3)
        self.owner.write_text("other")
        self.accept(key, code=3)
        self.assertEqual(self.journal()["state"], "invited")
        count = len(self.calls())
        result = self.call("--cancel", key)
        self.assertEqual(result["inspect"], "orca_session_id:new")
        self.assertEqual(len(self.calls()), count)
        self.assertEqual(self.journal()["state"], "cancelled")
        self.accept(key, code=3)
        self.assertEqual(len(self.changes()), 1)

    def test_uncertain_launch(self):
        for fault in ("terminal", "wrong-model", "wrong-show-model", "wrong-effort",
                      "delivery", "lost-launch", "broken-launch", "twice-launch", "lost-show",
                      "launch-tree", "unsafe"):
            with self.subTest(fault=fault):
                before = len(self.changes())
                result = self.call(*self.start, "--apply", fault=fault, code=4)
                self.assertIn("Inspect", result["message"])
                self.assertEqual(len(self.changes())-before, 2 if fault=="twice-launch" else 1)
                self.assertEqual(self.journal()["state"], "uncertain")
                count = len(self.changes())
                self.call(*self.start, "--apply", code=4)
                self.accept(result["key"], code=3)
                self.call(*self.rescue, "--apply", caller="new", code=4)
                self.assertEqual(len(self.changes()), count)
                self.call("--cancel", result["key"])

    def test_uncertain_accept(self):
        for fault in ("lost-run-use", "broken-run-use", "twice-run-use", "previous",
                      "lost-current", "lost-tasks", "lost-workers"):
            with self.subTest(fault=fault):
                self.owner.write_text("old")
                key = self.invite()
                self.assertEqual(self.accept(key, fault=fault, code=4)["result"], "uncertain")
                self.assertEqual(self.journal()["state"], "uncertain")
                count = len(self.changes())
                self.accept(key, code=3)
                self.assertEqual(len(self.changes()), count)
                self.call("--cancel", key)

    def test_keyed_retries_only(self):
        key = self.invite(fault="retry-launch")
        self.accept(key, fault="retry-run-use")
        launch, replay, use, retry = self.changes()
        self.assertEqual(replay, launch + ["--retry-launch", "same-id"])
        self.assertEqual(retry, use + ["--retry-request", "same-id"])

    def test_rescue(self):
        self.env["OUTSIDE_LEADER"] = "yes"
        for fault in ("worker", "busy", "busy-main", "no-holder", "already", "wrong-old-model",
                      "wrong-show-model", "wrong-tree"):
            self.call(*self.rescue, "--apply", caller="new", fault=fault, code=3)
        self.env["ORCA_TERMINAL_HANDLE"] = "structworker_fake"
        self.call(*self.rescue, "--apply", caller="new", code=3)
        self.env["ORCA_TERMINAL_HANDLE"] = ""
        result = self.call(*self.rescue, caller="new")
        self.assertIn("reset", result["warning"])
        self.assertFalse(self.changes())
        result = self.call(*self.rescue, "--apply", caller="new", fault="hidden")
        self.assertEqual(result["result"], "moved")
        self.assertIn("Stop the old chat", result["warning"])
        self.assertEqual([x[1] for x in self.changes()], ["run-use"])

    def test_rescue_uses_explicit_current_and_selected_leader_for_shared_agents(self):
        example = Path(__file__).resolve().parents[1] / "examples" / "policy.json"
        self.policy = json.loads(example.read_text())
        self.usage = dict(bistro=96, cellar=10, market=10, market_direct=10)
        args = ["--rescue", "--run", "run_sample", "--current", "chef"]
        for extra in (False, True):
            if extra:
                self.policy["routes"]["server"] = dict(self.policy["routes"]["sommelier"], model="cellar-two")
                self.policy["leaders"].append({"route": "server"})
            self.save_policy()
            result = self.call(*args, caller="new", fault="bistro")
            self.assertEqual(result["result"], "plan")
            self.assertEqual(result["next"]["route"], "sommelier")
        self.assertFalse(self.state.exists())
        self.assertFalse(self.changes())

    def test_rescue_cannot_substitute_an_alternative_for_the_selected_leader(self):
        self.call(*self.rescue, "--apply", caller="third", code=3)
        self.assertFalse(self.changes())

    def test_rescue_proof(self):
        self.policy["leaders"][0]["stop_from"] = {"weekly": 30}
        self.save_policy()
        for used in (None, 15, 45, 70):
            self.usage["ash"] = used
            self.call(*self.rescue, "--apply", caller="new", code=3)
        self.assertFalse(self.changes())
        self.call(*self.rescue, "--apply", "--limit-reached", caller="new", fault="lost-run-use", code=4)
        self.assertEqual(self.journal()["state"], "uncertain")

    def test_rescue_respects_veto_and_eligible_models(self):
        self.usage["ash"] = 10
        self.policy["settings"]["pools"]["fir"]["vetoed_by"] = "ash"
        self.save_policy()
        self.call(*self.rescue, "--apply", "--limit-reached", caller="new", code=3)
        self.policy["settings"]["pools"]["ash"]["vetoed_by"] = "elm"
        self.usage["elm"] = 100
        self.save_policy()
        self.call(*self.rescue, "--apply", caller="third", code=3)
        self.assertFalse(self.changes())
        self.assertEqual(self.call(*self.rescue, "--apply", caller="new")["result"], "moved")

    def test_linked_or_public_state_blocks_both_changes(self):
        folder = self.state / "modelier" / "handoff"
        folder.mkdir(parents=True)
        folder.chmod(0o755)
        self.call(*self.start, "--apply", code=3)
        self.assertFalse(self.changes())
        folder.chmod(0o700)
        key = self.invite()
        path, = folder.glob("*.json")
        other = path.rename(folder / "other")
        path.symlink_to(other)
        self.accept(key, code=3)
        self.assertEqual(len(self.changes()), 1)

    def test_simultaneous_processes(self):
        pair = [self.spawn(*self.start, "--apply", fault="slow") for _ in range(2)]
        replies = [json.loads(p.communicate(timeout=30)[0])["result"] for p in pair]
        self.assertEqual(sorted(p.returncode for p in pair), [0, 4], replies)
        self.assertEqual(len(self.changes()), 1)
        key = self.journal()["key"]
        pair = [self.spawn("--accept", key, "--apply", caller="new", fault="slow") for _ in range(2)]
        replies = [json.loads(p.communicate(timeout=30)[0])["result"] for p in pair]
        self.assertEqual(sorted(p.returncode for p in pair), [0, 3], replies)
        self.assertEqual(len(self.changes()), 2)

    @unittest.skipIf(os.name=="nt", "SIGKILL test")
    def test_stopped_process(self):
        for action in ("launch", "run-use"):
            if action=="launch":
                process = self.spawn(*self.start, "--apply", fault="die-launch")
            else:
                process = self.spawn("--accept", self.invite(), "--apply", caller="new", fault="die-run-use")
            process.communicate(timeout=30)
            self.assertLess(process.returncode, 0)
            row = self.journal()
            self.assertEqual((row["state"], row["step"]), ("uncertain", action))
            count = len(self.changes())
            self.call(*self.start, "--apply", code=4)
            self.assertEqual(len(self.changes()), count)
            self.call("--cancel", row["key"])

    def test_invalid_brief_and_options(self):
        outside = self.root / "outside"
        outside.write_text("PRIVATE")
        link = self.tree / "link"
        link.symlink_to(outside)
        self.brief.write_bytes(b"x"*65537)
        for file in (outside, link, "../outside"):
            result = self.call(*self.base, "--brief-file", str(file), "--apply", code=2)
            self.assertEqual(result["result"], "invalid")
            self.assertEqual(result["message"], "Use a brief file inside the current Git worktree.")
        for file in (self.tree, self.brief, "missing", "bad\nname"):
            self.call(*self.base, "--brief-file", str(file), "--apply", code=2)
        for args in ([], self.base, [*self.start, "--limit-reached"], [*self.rescue, "--owner-request"],
                     [*self.start, "--app"], [*self.start, "--allow-overflow", "fir"],
                     ["--cancel","bad"], ["--accept","bad","--rescue"], ["--accept","a"*64,"--run","r"]):
            self.call(*args, code=2)
        self.assertFalse(self.calls())

    def test_text_and_damaged_journal(self):
        p = self.spawn(*self.start, machine=False)
        self.assertIn("fir-one", p.communicate(timeout=30)[0])
        self.invite()
        path, = self.state.glob("modelier/handoff/*.json")
        path.write_text("{")
        self.call(*self.start, "--apply", code=2)
        self.assertEqual(path.read_text(), "{")
        self.assertEqual(len(self.changes()), 1)
