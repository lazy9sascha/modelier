"""Hook events with fictional routes and one fake quota source."""

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from modelier import cli, hook, usage_command


TASK = "MODELIER_TASK=standard/coding "
PROGRAM = "tool orchestration worker-start"
START = PROGRAM + " --agent orchard --model pear --effort high"
GOOD = TASK + START
BAD = GOOD.replace("pear", "PRIVATE")
NOW = 1893456000


def reading(pool, used=10):
    return dict(pool=pool, window="weekly", used_pct=used, observed_ts=NOW - 20)


class HookCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = self.root / "config.json"
        self.policy = self.root / "policy.json"
        self.settings = dict(schema=1, policy="policy.json", mode="block")
        self.config.write_text(json.dumps(self.settings))
        routes = {fruit: dict(agent="orchard", model=fruit, vendor=fruit, pool="trees")
                  for fruit in ("pear", "lime", "plum", "apple", "fig")}
        routes["fig"]["vendor"] = "pear"
        slots = [dict(route=name, rank=i, effort="high")
                 for i, name in enumerate(routes) if name != "fig"]
        self.data = dict(schema=1, settings={"pools": {"trees": {"overflow": True}}},
                         routes=routes, cells={"standard": {"*": slots}})
        self.save()
        self.usage = dict(readings=[reading("trees")], problems=[], withheld=[])
        for patch in (mock.patch("modelier.hook.time.time", return_value=NOW),
                      mock.patch("modelier.hook.read_usage", return_value=self.usage)):
            self.orca = patch.start()
            self.addCleanup(patch.stop)

    def save(self):
        self.policy.write_text(json.dumps(self.data))

    def event(self, command, *, default=False, tool="Bash"):
        event = {"tool_name": tool, "tool_input": {"command": command}, "other": "PRIVATE"}
        result = hook.run(io.StringIO(json.dumps(event)), None if default else self.config,
                          cli._metered_pools)
        if result is None:
            return None
        self.assertNotIn("PRIVATE", str(result))
        self.assertNotIn(str(self.root), str(result))
        self.assertEqual(set(result), {"hookSpecificOutput"})
        output = result["hookSpecificOutput"]
        self.assertEqual(output.pop("hookEventName"), "PreToolUse")
        deny = "permissionDecision" in output
        if deny:
            self.assertEqual(output.pop("permissionDecision"), "deny")
        text = output.pop("permissionDecisionReason" if deny else "additionalContext")
        self.assertEqual(output, {})
        self.assertTrue(text.startswith("modelier: ") and text.isprintable())
        self.assertLessEqual(len(text), 2000)
        return deny, text

    def check(self, command, *parts, deny=False, **options):
        result = self.event(command, **options)
        self.assertIsNotNone(result, command[:120])
        decision, text = result
        self.assertEqual(decision, deny, text)
        for part in parts:
            self.assertIn(part, text)

    def test_skip_before_config(self):
        self.config.unlink()
        self.assertIsNone(self.event(BAD, tool="Edit"))
        for command in ("", "date", "echo " + BAD, "grep " + BAD, "git commit -m '" + BAD + "'",
                        "echo \"" + BAD + "\"", "# " + BAD, "date # " + BAD,
                        "echo '$(" + BAD + ")'", "echo \\ \\; " + BAD,
                        "cat <<'END'\n" + BAD + "\nEND", "cat <<-EOF\n\t" + BAD + "\n\tEOF",
                        "cat <<A <<B\n" + BAD + "\nA\n" + BAD + "\nB\n",
                        BAD + " --help", BAD + " --terminal=local", BAD + " --terminal",
                        BAD + " --help=true", "echo '"):
            with self.subTest(command=command):
                self.assertIsNone(self.event(command))
        self.orca.assert_not_called()

    def test_shell(self):
        for command in (["cd other " + sep + " " + BAD for sep in (";", "&", "&&", "|", "||", "\n")]
                        + ["for i in a b; do " + BAD + "; done", "if true; then " + BAD + "; fi",
                           "(" + BAD + ")", "echo $(" + BAD + ")", 'echo "$(' + BAD + ')"',
                           "echo `" + BAD + "`", 'echo "`' + BAD + '`"', "echo $(echo $(" + BAD + "))",
                           "cat <<END\n" + GOOD + "\nEND\n" + BAD, "echo x # text\n" + BAD,
                           BAD.replace("tool", '"$program"'), BAD.replace("tool", "/dir/a\\ b"),
                           BAD.replace("worker-", "wor\\\nker-"), BAD.replace("tool", "t'oo'l"),
                           "env -i " + BAD, "X=a " + BAD]
                        + [BAD.replace("tool", prefix + " tool")
                           for prefix in ("env", "command --", "time -p", "exec", "nohup")]):
            with self.subTest(command=command):
                self.check(command, "no policy route", deny=True)

    def test_unknown_values(self):
        for command, name in ((GOOD.replace("orchard", "$x"), "--agent"),
                              (GOOD.replace("pear", '"$value"'), "--model"),
                              (GOOD.replace("high", "`date`"), "--effort"),
                              (GOOD.replace("high", "$(date)"), "--effort"),
                              (GOOD.replace("standard", "$tier"), "MODELIER_TASK"),
                              ("MODELIER_AUTHOR=$x " + GOOD, "MODELIER_AUTHOR"),
                              (TASK + PROGRAM, "--agent"), (TASK + PROGRAM + " --agent a", "--model")):
            self.check(command, "not checked", name)
        self.check(BAD + " 'PRIVATE", "not checked")
        self.check(BAD + " $(echo", "not checked")
        self.check(GOOD.replace("pear", "'$value'"), "no policy route", deny=True)
        self.orca.assert_not_called()

    def test_primary_and_effort(self):
        self.assertIsNone(self.event(GOOD))
        self.assertIsNone(self.event(GOOD.replace("--agent ", "--agent=").replace(
            "--model ", "--model=").replace("--effort ", "--effort=")))
        self.assertIsNone(self.event(GOOD + " --spec '" + BAD + "'"))
        self.check(GOOD.replace("pear", "apple"), "primary", "orchard", "pear", "high")
        self.check(GOOD.replace(" high", " low"), "--effort high")
        self.check(GOOD.split(" --effort")[0], "--effort high")
        del self.data["cells"]["standard"]["*"][0]["effort"]
        self.save()
        self.check(GOOD, "omit --effort")

    def test_task_and_authors(self):
        self.check(GOOD.replace("pear", "fig"), "outside", deny=True)
        self.check(GOOD.replace("standard", "fast"), "outside", deny=True)
        for value in ("fast", "slow/coding", "fast/unknown", "fast/coding/x", ""):
            self.check("MODELIER_TASK=" + value + " " + START, "invalid MODELIER_TASK", deny=True)
        self.check("MODELIER_AUTHOR=lime,PRIVATE " + GOOD, "invalid MODELIER_AUTHOR", deny=True)
        review = GOOD.replace("coding", "review")
        self.check(review, "missing MODELIER_AUTHOR")
        self.assertIsNone(self.event("MODELIER_AUTHOR=lime " + review))
        self.check("MODELIER_AUTHOR=lime,fig " + review, "excluded_vendor", deny=True)

    def test_pool_only(self):
        self.check("export " + TASK + "; " + START, "MODELIER_TASK=standard/coding")
        self.check(START.replace("pear", "fig"), "quota only")
        self.usage["readings"] = [reading("trees", 95)]
        self.check(START, "MODELIER_TASK", "overflow_not_permitted", "weekly 95%", deny=True)

    def test_quota(self):
        self.usage["readings"] = []
        self.check(GOOD, "pool_UNKNOWN", "no reading", deny=True)
        self.usage["readings"] = [dict(reading("trees"), observed_ts=NOW - 1801)]
        self.check(GOOD, "pool_UNKNOWN", deny=True)
        self.data["settings"]["pools"]["trees"] = {"blind": True}
        self.save()
        self.usage["readings"] = []
        self.assertIsNone(self.event(GOOD))
        self.usage["withheld"] = ["trees"]
        self.check(GOOD, "pool_UNKNOWN", "no reading", deny=True)

    def test_batch(self):
        self.data["settings"]["pools"].update(other={}, veto={}, fruit={}, free={"unmetered": True})
        self.data["settings"]["pools"]["trees"]["vetoed_by"] = "veto"
        self.data["settings"]["pools"]["veto"]["required_windows"] = ["weekly"]
        self.data["routes"]["lime"]["extra_pools"] = ["other"]
        self.data["routes"]["apple"]["pool"] = "free"
        self.data["routes"]["fig"]["pool"] = "fruit"
        self.save()
        self.usage["readings"].extend([reading("veto"), reading("other", 91), reading("fruit")])
        self.check(GOOD.replace("pear", "lime") + " && " + START.replace("pear", "fig"),
                   "limited_by_other", "weekly 91%", "quota only", deny=True)
        required = {"fruit": [], "other": [], "trees": [], "veto": ["weekly"]}
        self.orca.assert_called_once_with(["fruit", "other", "trees", "veto"], max_age=1800,
                                          required_windows=required)
        self.usage["readings"].append(reading("veto", 92))
        self.check(GOOD, "vetoed_by_veto", "weekly 92%", deny=True)

    def test_failed_check_warns_even_in_block_mode(self):
        self.orca.side_effect = RuntimeError("PRIVATE")
        self.check(GOOD, "not checked")

    def test_usage_command_config_validation(self):
        first = ["/bin/PRIVATE"]
        for items in (None, [], "PRIVATE", [first] * 2, [first, []], [first, "PRIVATE"],
                      [first, ["PRIVATE"]], [first, ["./PRIVATE"]], [first, ["~/PRIVATE", 1]],
                      [first, ["/bin/PRIVATE", "bad\0"]], [[*first, str(i)] for i in range(9)]):
            self.config.write_text(json.dumps(dict(self.settings, usage_commands=items)))
            self.check(GOOD, "command 2" if isinstance(items, list) and len(items) == 2 else "usage_commands")
        self.orca.assert_not_called()

    @unittest.skipUnless(hasattr(os, "killpg"), "usage programs require process groups")
    def test_block_full_pool_from_configured_program(self):
        (self.root / "python test").symlink_to(sys.executable)
        program = ["~/python test", "-S", "-c",
                   "import sys; assert sys.argv[1:] == ['a b', '$HOME', '~/', '*', '']; print(%r)"
                   % json.dumps([reading("trees", 100)]), "a b", "$HOME", "~/", "*", ""]
        self.config.write_text(json.dumps(dict(self.settings, usage_commands=[program])))
        with mock.patch.dict(os.environ, HOME=str(self.root)):
            self.check(GOOD, "overflow_not_permitted", "weekly 100%", deny=True)
        self.orca.assert_not_called()

    @unittest.skipUnless(hasattr(os, "killpg"), "usage programs require process groups")
    def test_programs_run_together_under_one_hook_deadline(self):
        barrier = threading.Barrier(2, timeout=3)
        deadlines = []
        read = usage_command._read_output

        def together(stream, deadline):
            deadlines.append(deadline)
            barrier.wait()
            return read(stream, deadline)

        programs = [[sys.executable, "-S", "-c", "print('[]')", str(i)] for i in range(2)]
        self.config.write_text(json.dumps(dict(self.settings, usage_commands=programs)))
        with mock.patch.object(usage_command, "_read_output", side_effect=together):
            self.assertIsNone(self.event(GOOD))
        self.assertEqual(len(deadlines), 2)
        self.assertEqual(deadlines[0], deadlines[1])
        self.assertLessEqual(deadlines[0] - time.monotonic(), 10)

    @unittest.skipUnless(hasattr(os, "killpg"), "usage programs require process groups")
    def test_shared_deadline_and_failure_blocks_blind(self):
        self.data["settings"]["pools"]["trees"] = {"blind": True}
        self.save()
        self.usage["readings"] = []
        programs = [[sys.executable, "-S", "-c", "import time; time.sleep(5)", str(i)] for i in range(8)]
        self.config.write_text(json.dumps(dict(self.settings, usage_commands=programs)))
        with mock.patch.object(usage_command, "TIMEOUT", 0.4):
            start = time.monotonic()
            self.check(GOOD, "command 1", "command 8", "command_failed", "pool_UNKNOWN", deny=True)
            self.assertLess(time.monotonic() - start, 2)

    def test_unmetered_and_mixed(self):
        self.data["settings"]["pools"]["trees"] = {"unmetered": True}
        self.save()
        self.assertIsNone(self.event(GOOD))
        self.check(GOOD + " && " + BAD, "no policy route", deny=True)
        self.check('echo "$(' + BAD + ')" && ' + GOOD + " --help", "no policy route", deny=True)
        self.orca.assert_not_called()

    def test_config(self):
        self.config.unlink()
        self.check(GOOD, "configuration")
        for data in ([], {}, dict(self.settings, schema=True), dict(self.settings, schema=2),
                     dict(self.settings, mode="deny"), dict(self.settings, extra=1),
                     dict(self.settings, policy=None)):
            self.config.write_text(json.dumps(data))
            self.check(BAD, "configuration")
        for raw in ("PRIVATE", '{"schema":1,"policy":"policy.json","mode":"warn","mode":"block"}'):
            self.config.write_text(raw)
            self.check(BAD, "configuration")
        self.config.write_text(json.dumps(self.settings))
        self.policy.unlink()
        self.check(BAD, "policy")
        self.policy.write_text("PRIVATE")
        self.check(BAD, "policy")
        self.orca.assert_not_called()

    def test_default_path_and_mode(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.root)}):
            for xdg in ("", str(self.root / "xdg")):
                directory = (Path(xdg) if xdg else self.root / ".config") / "modelier"
                directory.mkdir(parents=True)
                path = directory / "config.json"
                with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": xdg}):
                    for mode in ({}, {"mode": "warn"}):
                        path.write_text(json.dumps(dict(schema=1, policy="~/policy.json", **mode)))
                        self.check(BAD, "no policy route", default=True)

    def test_long_and_private(self):
        self.check("echo " + "x" * 250000 + "; " + BAD, "no policy route", deny=True)
        self.check((GOOD.replace("high", "low") + ";") * 150 + BAD, "no policy route", deny=True)
        self.data["routes"]["pear"]["agent"] = "orch\nard"
        self.save()
        self.check(GOOD.replace("pear", "lime"), "orch\\nard")
        self.check(["PRIVATE"], "not checked")

    def test_review_commands(self):
        start = START.replace("tool", "orca")
        good = TASK + start
        bad = good.replace("pear", "BADMODEL")
        invalid = "orca orchestration worker-start --agent zz --model bad"
        args = " --agent orchard --model BADMODEL"
        valid = TASK + "orca orchestration worker-start --effort high --agent orchard --model pear"
        cases = {
            "deny": [
                invalid, "</dev/null " + bad, "2>/dev/null " + bad, "2>/dev/null " + invalid,
                "orca 2>/dev/null orchestration worker-start" + args,
                TASK + "orca orchestration worker-start>/tmp/out" + args,
                "cd x && " + bad, "for i in a b; do " + bad + "; done", "echo $(" + bad + ")",
                bad + " 2>&1 | tail", bad + " > out.json", "cat <<EOF\ntext\nEOF\n" + bad,
                bad + ' --spec "--help"', bad + ' --spec "--terminal"',
                TASK + PROGRAM + ' --spec "--"' + args, bad + " --unknown text",
                "MODELIER_AUTHOR=fig " + start,
                "MODELIER_AUTHOR=fig,lime " + good.replace("coding", "review"),
            ],
            "silent": [
                valid + ">/dev/null", valid + ">&2", valid + ">out.json", good + ">out.json",
                good + " --json>out.json", good.replace("--effort", "2>&1 --effort"),
                good + ' --spec "--effort"', good + ' --comment "--model"',
                "MODELIER_AUTHOR=fig MODELIER_AUTHOR=lime " + good.replace("coding", "review"),
                "bash -c '" + invalid + "'", "eval '" + invalid + "'", "trap '" + invalid + "' EXIT",
                "bash <<'EOF'\n" + invalid + "\nEOF", "grep -n worker-start README.md", "ls",
                "timeout 60 orca 'orchestration' worker-start", "echo $'it\\'s ok'",
                "case x in a) date;; esac", "echo worker-start $((1<<2)) orchestration",
            ] + [program + " orchestration worker-start" + args
                 for program in ("echo", "printf", "grep", "rg", "git")],
            "not checked": [
                "timeout 60 " + invalid, "nice " + invalid, "xargs " + invalid,
                "orca --json orchestration worker-start" + args,
                "orca orchestration --json worker-start" + args,
                "orca --environment local orchestration worker-start" + args,
                "function f { " + invalid + "; }; f", "function run_w { " + bad + "; }",
            ],
            "cannot read shell command": [
                "printf $'Don\\'t\\n'\n" + invalid + " # it's",
                invalid + " --spec $'Don\\'t edit'",
                r'x="`orca orchestration worker-start --agent \"a\" --model main`"',
                r'echo "`MODELIER_TASK=standard/coding orca orchestration worker-start '
                r'--agent \"orchard\" --model \"pear\" --effort high`"',
                'echo "${foo:-"; ' + invalid + '"}"',
                'echo "${foo:-"it\'s"}" # orchestration worker-start',
                "echo $'it\\'s' && echo '; " + invalid + "' # '",
                "echo $'it\\'s' && " + bad + " # don't", "echo $'it\\'s ok' # orchestration worker-start",
                'echo "$(case "$x" in\n a) ' + bad + ' ;;\nesac)"',
                'n=$((1 << 4)); echo "see orchestration worker-start"',
                "n=$((1 << 4)); " + bad, "((1<<2)); " + bad, "echo $((1<<2)); " + invalid,
            ],
        }
        for expected, commands in cases.items():
            for command in commands:
                with self.subTest(command=command):
                    if expected == "deny":
                        self.check(command, deny=True)
                    elif expected == "silent":
                        self.assertIsNone(self.event(command))
                    elif expected == "not checked":
                        self.check(command, expected)
                    else:
                        self.assertEqual(self.event(command), (False, "modelier: not checked: " + expected))

    def test_redirection_targets(self):
        for op in ("<", ">", ">>", ">|", "<>", ">&", "<&", "&>", "&>>"):
            for number in ("",) if op.startswith("&") else ("", "2"):
                for space in ("", " "):
                    redirect = number + op + space + '"--help"'
                    with self.subTest(redirect=redirect):
                        self.check(redirect + " " + BAD, deny=True)
                        self.assertIsNone(self.event(GOOD.replace("tool", "tool " + redirect)))
        self.check("cat >$(" + BAD + ")", deny=True)
        # "&>" takes no number before it, so the digits stay a word.
        for op in ("&>", "&>>"):
            self.assertIsNone(self.event(GOOD.replace("--effort", "--timeout-ms 5000" + op + "out --effort")))

    def test_escapes_in_backquotes(self):
        for command in ("`" + GOOD.replace("tool", r"\$TOOL", 1) + "`", r"`echo \`" + BAD + r"\``",
                        "`" + GOOD + r" --spec $(echo \$x)`", "`" + BAD + r" --spec $(echo \$x)`",
                        "`" + BAD + r" --spec '\$x'`"):
            with self.subTest(command=command):
                self.check(command, "cannot read shell command")

    def test_primary_without_effort(self):
        self.data["cells"]["standard"]["*"] = [
            dict(route="apple", rank=0), dict(route="pear", rank=1, effort="high")]
        self.save()
        self.check(GOOD, "model apple, no effort")
