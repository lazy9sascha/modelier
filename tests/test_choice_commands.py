"""The commands that change the choices file, only in temporary folders with fictional data."""

import datetime
import json
import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

from modelier import choice_commands, mcp
from test_cli import EXAMPLE, MARKER, ROOT, CliCase


TODAY = datetime.date.today().isoformat()
POSIX = os.name == "posix"
# A child changes one function, then runs the command line.
CHILD = """
import os, sys, time
from modelier import choice_commands as commands, cli
read, replace = commands._read, os.replace
{change}
sys.exit(cli.main(sys.argv[1:]))
"""


class EditCase(CliCase):
    def setUp(self):
        super().setUp()
        self.home = self.folder / "home with spaces"
        (self.home / "modelier").mkdir(parents=True)
        self.path = self.home / "modelier" / "choices.json"
        self.configure()
        patch = mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home))
        patch.start()
        self.addCleanup(patch.stop)

    def configure(self, **fields):
        data = {"schema": 1, "policy": str(EXAMPLE), **fields}
        (self.home / "modelier" / "config.json").write_text(json.dumps(data), encoding="utf-8")

    def choices(self, *arguments):
        return self.main("choices", *arguments)

    def change(self, *arguments):
        """Run a command that must succeed. Return its JSON object."""
        code, out, err = self.choices(*arguments, "--json")
        self.assertEqual((code, err, out.count("\n")), (0, "", 1))
        return json.loads(out)

    def data(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def write(self, data):
        self.path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def files(self):
        return sorted(path.name for path in self.path.parent.iterdir())

    def child(self, change, *arguments):
        environment = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        return subprocess.Popen([sys.executable, "-B", "-c", CHILD.format(change=change), *arguments],
                                env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class AddTests(EditCase):
    def test_priority(self):
        self.assertNotIn("priority", self.change())
        self.assertEqual(self.choices("priority", "balance"), (0, "priority: balance\n", ""))
        self.assertEqual(self.data(), {"schema": 1, "priority": "balance"})
        self.assertEqual(self.choices()[1], f"file: {self.path}\npriority: balance\n")
        self.change("note", "Ask first")
        previous = self.path.read_bytes()
        self.assertEqual(self.change("priority", "saving"),
                         {"schema": 1, "action": "priority", "file": str(self.path), "priority": "saving"})
        self.assertEqual(self.change()["priority"], "saving")
        self.assertEqual(self.data(), dict(json.loads(previous), priority="saving"))
        self.change("priority", "saving")
        self.assertEqual(self.path.with_name("choices.json.bak").read_bytes(), previous)
        self.change("priority", "performance")
        self.change("remove", "n1")
        self.assertEqual(self.data()["priority"], "performance")

    def test_each_item(self):
        for arguments, name, item, effect in (
                (("pin", "cook"), "pins", {"id": "p1", "route": "cook"}, {"cells": 44}),
                (("pin", "sommelier", "--tier", "frontier", "standard", "--domain", "coding", "--domain",
                  "review", "--effort", "high", "--note", "Good results"), "pins",
                 {"id": "p2", "route": "sommelier", "tiers": ["standard", "frontier"],
                  "domains": ["coding", "review"], "effort": "high", "note": "Good results"}, {"cells": 4}),
                (("avoid", "--route", "grocer", "--tier", "fast"), "avoid",
                 {"id": "a1", "route": "grocer", "tiers": ["fast"]}, {"cells": 11, "leaders": 0}),
                (("avoid", "--vendor", " Bistro "), "avoid",
                 {"id": "a2", "vendor": " Bistro "}, {"cells": 44, "leaders": 1}),
                (("avoid", "--pool", "garden", "--domain", "coding", "--note", "Slow"), "avoid",
                 {"id": "a3", "pool": "garden", "domains": ["coding"], "note": "Slow"},
                 {"cells": 3, "leaders": 0}),
                (("limit", "bistro", "--window", "weekly", "--stop-at", "80", "--note", "Keep"), "limits",
                 {"id": "l1", "pool": "bistro", "window": "weekly", "stop_at": 80, "note": "Keep"},
                 {"stop_at": 80, "id": "l1"}),
                (("note", "Ask first\nthen go"), "notes", {"id": "n1", "text": "Ask first\nthen go"}, None)):
            with self.subTest(arguments=arguments):
                result = self.change(*arguments)
                item = dict(item, date=TODAY)
                self.assertEqual((result["action"], result["list"], result["item"], result["old"],
                                  result["effect"]), ("added", name, item, [], effect))
                self.assertEqual(self.data()[name][-1], item)
        shown = self.change()
        self.assertEqual(shown, {"schema": 1, "action": "show", "file": str(self.path),
                                 **{key: value for key, value in self.data().items() if key != "schema"}})
        # The routes obey the file that the commands made.
        code, out, err = self.route("--choices", str(self.path), "--usage", self.file([]), "--json")
        self.assertEqual((err, json.loads(out)["choices"]["notes"][0]["id"]), ("", "n1"))

    def test_text_output(self):
        self.assertEqual(self.choices(), (0, f"file: {self.path}\nno choices\n", ""))
        self.assertEqual(self.choices("pin", "cook", "--effort", "high", "--note", "Good")[1].splitlines(), [
            f"added: p1: pin route cook, all tasks, effort high, date {TODAY}, note: Good",
            "effect: 44 of 44 cells match", "warning: the effort was not checked"])
        self.assertEqual(self.choices("avoid", "--vendor", "bistro", "--tier", "fast")[1].splitlines(), [
            f"added: a1: avoid vendor bistro, tiers fast, date {TODAY}", "effect: 11 of 44 cells match"])
        self.assertEqual(self.choices("limit", "cellar", "--window", "5h", "--stop-at", "70.5")[1].splitlines(), [
            f"added: l1: limit pool cellar, window 5h, stop at 70.5%, date {TODAY}",
            "effect: the pool cellar is RED from 70.5% of the window 5h (limit l1)",
            "warning: the window name was not checked; a pool without a reading of its window is not available"])
        self.assertEqual(self.choices("note", "a\x1bb")[1].splitlines(), [
            f"added: n1: note, date {TODAY}, text: a\\x1bb", "effect: each result shows this note"])
        self.assertEqual(self.data()["notes"][0]["text"], "a\x1bb")
        self.assertEqual(self.choices()[1].splitlines()[1:], [
            f"p1: pin route cook, all tasks, effort high, date {TODAY}, note: Good",
            f"a1: avoid vendor bistro, tiers fast, date {TODAY}",
            f"l1: limit pool cellar, window 5h, stop at 70.5%, date {TODAY}",
            f"n1: note, date {TODAY}, text: a\\x1bb"])
        self.assertEqual(self.choices("remove", "a1")[1].splitlines(), [
            f"removed: a1: avoid vendor bistro, tiers fast, date {TODAY}",
            "effect before the removal: 11 of 44 cells match"])

    def test_equal_items(self):
        commands = (("pin", "cook", "--tier", "fast", "--effort", "low"),
                    ("avoid", "--vendor", "cellar", "--note", "Slow"),
                    ("limit", "bistro", "--window", "weekly", "--stop-at", "80"),
                    ("note", "Ask first"))
        for arguments in commands:
            self.change(*arguments)
        before, files = self.path.read_bytes(), self.files()
        backup = self.path.with_name("choices.json.bak").read_bytes()
        for arguments in (*commands, ("avoid", "--vendor", "CELLAR", "--note", "Slow")):
            with self.subTest(arguments=arguments):
                result = self.change(*arguments)
                self.assertEqual((result["action"], result["old"], result["item"]["id"][1:]),
                                 ("unchanged", [], "1"))
        self.assertEqual((self.path.read_bytes(), self.files()), (before, files))
        self.assertEqual(self.path.with_name("choices.json.bak").read_bytes(), backup)
        self.assertTrue(self.choices("note", "Ask first")[1].startswith("unchanged, an equal item exists: n1: "))
        # A different note or a different scope is a different avoid item.
        self.assertEqual(self.change("avoid", "--vendor", "cellar")["item"]["id"], "a2")
        every = self.change("avoid", "--vendor", "cellar", "--tier", "trivial", "fast", "standard", "frontier",
                            "--note", "Slow")
        self.assertEqual((every["item"]["id"], every["effect"]["leaders"]), ("a3", 0))  # not for leaders

    def test_a_new_pin_replaces_the_old_one(self):
        self.write({"schema": 1, "pins": [
            {"id": "mine", "route": "cook", "effort": "low", "note": "Old", "date": "2030-01-01"},
            {"id": "other", "route": "cook", "effort": "max"}]})
        result = self.change("pin", "cook", "--tier", "trivial", "fast", "standard", "frontier")
        new = {"id": "mine", "route": "cook", "tiers": ["trivial", "fast", "standard", "frontier"], "date": TODAY}
        self.assertEqual((result["action"], result["item"], result["old"]), ("replaced", new, [
            {"id": "mine", "route": "cook", "effort": "low", "note": "Old", "date": "2030-01-01"}]))
        self.assertEqual(self.data()["pins"], [new, {"id": "other", "route": "cook", "effort": "max"}])
        self.assertEqual(self.choices("pin", "cook", "--effort", "high")[1].splitlines()[:3], [
            "replaced: mine", f"old: mine: pin route cook, tiers trivial fast standard frontier, date {TODAY}",
            f"new: mine: pin route cook, all tasks, effort high, date {TODAY}"])
        self.assertEqual(self.change("pin", "cook", "--tier", "fast")["action"], "added")

    def test_a_new_limit_replaces_the_old_ones(self):
        limit = {"pool": "bistro", "window": "weekly"}
        self.write({"schema": 1, "limits": [
            {"id": "x", **limit, "stop_at": 90}, {"id": "other", **limit, "window": "5h", "stop_at": 1},
            {"id": "y", **limit, "stop_at": 50}]})
        # The lower limit applies, so an equal value changes nothing.
        self.assertEqual(self.change("limit", "bistro", "--window", "weekly", "--stop-at", "50")["item"]["id"], "y")
        result = self.change("limit", "bistro", "--window", "weekly", "--stop-at", "60")
        new = {"id": "x", **limit, "stop_at": 60, "date": TODAY}
        self.assertEqual((result["action"], [item["id"] for item in result["old"]]), ("replaced", ["x", "y"]))
        self.assertEqual(self.data()["limits"], [new, {"id": "other", **limit, "window": "5h", "stop_at": 1}])

    def two_limits(self):
        limit = {"pool": "bistro", "window": "weekly"}
        self.write({"schema": 1, "limits": [
            {"id": "high", **limit, "stop_at": 90}, {"id": "low", **limit, "stop_at": 50},
            {"id": "other", **limit, "window": "5h", "stop_at": 10}]})

    def test_the_effect_of_two_limits_of_one_window(self):
        for removed, stop_at, left in (("high", 50, "low"), ("low", 90, "high")):
            with self.subTest(removed=removed):
                self.two_limits()
                self.assertEqual(self.change("remove", removed)["effect"], {"stop_at": stop_at, "id": left})
                self.two_limits()
                self.assertEqual(self.choices("remove", removed)[1].splitlines()[1:], [
                    f"effect now: the pool bistro is RED from {stop_at}% of the window weekly (limit {left})"])
                # The other window keeps its own limit and does not count.
                result = self.change("remove", left)
                self.assertEqual(result["effect"], {"stop_at": None, "id": None})
        self.two_limits()
        self.change("remove", "high")
        self.assertEqual(self.choices("remove", "low")[1].splitlines()[1],
                         "effect now: no limit applies to the window weekly of the pool bistro")

    def test_a_third_limit_of_one_window(self):
        for stop_at in (30, 70, 95):
            with self.subTest(stop_at=stop_at):
                self.two_limits()
                result = self.change("limit", "bistro", "--window", "weekly", "--stop-at", str(stop_at))
                self.assertEqual((result["action"], result["effect"]),
                                 ("replaced", {"stop_at": stop_at, "id": "high"}))
        self.two_limits()
        # An equal value of the higher limit is not the one that applies.
        result = self.change("limit", "bistro", "--window", "weekly", "--stop-at", "90")
        self.assertEqual(result["effect"], {"stop_at": 90, "id": "high"})
        self.assertEqual(len(self.data()["limits"]), 2)
        self.two_limits()
        result = self.change("limit", "bistro", "--window", "weekly", "--stop-at", "50")
        self.assertEqual((result["action"], result["effect"]), ("unchanged", {"stop_at": 50, "id": "low"}))

    def test_ids(self):
        self.write({"schema": 1, "notes": [{"id": "p1", "text": "a"}, {"id": "n2", "text": "b"}]})
        self.assertEqual(self.change("pin", "cook")["item"]["id"], "p2")
        self.assertEqual([self.change("note", text)["item"]["id"] for text in "cd"], ["n1", "n3"])
        self.change("remove", "n1")
        self.assertEqual(self.change("note", "e")["item"]["id"], "n1")

    def test_warnings_for_cells_without_a_route(self):
        self.change("avoid", "--vendor", "bistro", "--tier", "frontier")
        result = self.change("avoid", "--vendor", "cellar", "--tier", "frontier", "--domain", "coding", "review")
        self.assertEqual(result["warnings"], ["no route is left for: frontier/coding, frontier/review"])
        self.assertIn("warning: no route is left for: frontier/coding", self.choices("note", "a")[1])
        for vendor in ("bistro", "cellar", "market", "garden"):
            result = self.change("avoid", "--vendor", vendor)
        self.assertIn("no leader is left", result["warnings"])
        # One warning for each tier, so no text is too long.
        self.assertEqual([text.count("/") for text in result["warnings"]], [11, 11, 11, 11, 0])
        self.assertLess(max(map(len, result["warnings"])), 256)
        pin = self.change("pin", "cook")
        self.assertEqual(pin["effect"], {"cells": 0})

    def test_an_unmetered_pool(self):
        result = self.change("limit", "garden", "--window", "weekly", "--stop-at", "1")
        self.assertEqual(result["effect"], {"stop_at": None, "id": None})
        self.assertIn("the limit has no effect", result["warnings"][0])
        self.assertIn("\neffect: no limit applies to the window 5h of the pool garden\n",
                      self.choices("limit", "garden", "--window", "5h", "--stop-at", "1")[1])

    def test_no_quota_is_read(self):
        with mock.patch("modelier.usage_orca.read_usage", side_effect=AssertionError), \
                mock.patch("subprocess.run", side_effect=AssertionError), \
                mock.patch("subprocess.Popen", side_effect=AssertionError):
            self.change("pin", "cook")
            self.change("limit", "bistro", "--window", "weekly", "--stop-at", "0")
            self.change("remove", "p1")

    def test_other_files_stay(self):
        config = self.home / "modelier" / "config.json"
        before = config.read_bytes(), EXAMPLE.read_bytes()
        self.change("pin", "cook")
        self.change("remove", "p1")
        self.assertEqual((config.read_bytes(), EXAMPLE.read_bytes()), before)
        self.assertEqual(self.files(), ["choices.json", "choices.json.bak", "choices.json.lock", "config.json"])

    def test_no_mcp_tool_writes(self):
        self.assertEqual([tool["name"] for tool in mcp._TOOLS], ["route", "status", "leader", "failover"])


class ErrorTests(EditCase):
    def refuse(self, text, *arguments):
        """The command must fail, and must not change or make a file. A lock file is not a change."""
        def state():
            return {path.name: path.is_file() and path.read_bytes()
                    for path in self.path.parent.iterdir() if path.suffix != ".lock"}

        before = state()
        self.assert_error(self.choices(*arguments), text)
        self.assertEqual(state(), before)

    def test_unknown_names(self):
        for arguments, text in (
                (("pin", "coo"), "ROUTE: is an unknown route; similar names: cook"),
                (("pin", MARKER), "ROUTE: is an unknown route; no name is similar"),
                (("pin", "Cook"), "ROUTE: is an unknown route; similar names: "),
                (("avoid", "--route", "shef"), "--route: is an unknown route; similar names: chef"),
                (("avoid", "--vendor", "BISTRA"), "--vendor: is an unknown vendor; similar names: bistro"),
                (("avoid", "--pool", "markt"), "--pool: is an unknown pool; similar names: market, market_direct"),
                (("limit", "celar", "--window", "weekly", "--stop-at", "1"),
                 "POOL: is an unknown pool; similar names: cellar")):
            with self.subTest(arguments=arguments):
                self.refuse(text, *arguments)

    def test_a_maximum_of_five_similar_names(self):
        def more(data):
            for number in range(8):
                data["routes"][f"cook{number}"] = {"agent": "a", "model": f"m{number}", "vendor": "bistro",
                                                   "pool": "bistro"}

        self.configure(policy=self.policy(more))
        code, _, err = self.choices("pin", "coo")
        self.assertEqual((code, len(err.partition("similar names: ")[2].split(", "))), (2, 5))

    def test_bad_values(self):
        limit = ("limit", "bistro", "--window", "weekly", "--stop-at")
        for arguments, text in (
                (("priority", MARKER), "choices.priority: must be performance, balance or saving"),
                ((*limit, "101"), "argument --stop-at: must be a number from 0 to 100"),
                ((*limit, "-1"), "--stop-at"),
                ((*limit, "nan"), "argument --stop-at: must be a number from 0 to 100"),
                ((*limit, "much"), "argument --stop-at: must be a number from 0 to 100"),
                (("limit", "bistro", "--stop-at", "1"), "--window"),
                (("limit", "bistro", "--window", "a/b", "--stop-at", "1"), "--window: must be a valid"),
                (("limit", "bistro", "--window", "balance", "--stop-at", "1"), "--window: a balance has"),
                (("pin", "cook\n"), "ROUTE: must not have control characters"),
                (("pin", "cook", "--effort", "a\x1b"), "--effort: must not have control characters"),
                (("pin", "cook", "--effort", " "), "--effort: must be a string that is not empty"),
                (("pin", "cook", "--note", ""), "--note: must be a string that is not empty"),
                (("pin", "cook", "--note", "a" * 501), "--note: must have a maximum of 500"),
                (("pin", "cook", "--note", "\udcff"), "--note: is not valid Unicode"),
                (("pin", "cook", "--tier", "slow"), "argument --tier: invalid choice"),
                (("pin", "cook", "--domain", "*"), "argument --domain: invalid choice"),
                (("avoid",), "one of the arguments --route --vendor --pool is required"),
                (("avoid", "--route", "cook", "--pool", "bistro"), "not allowed with"),
                (("avoid", "--route", "cook", "--route", "chef"), "--route: give it one time"),
                (("avoid", "--vendor", "a\tb"), "--vendor: must not have control characters"),
                (("avoid", "--pool", "a\x00"), "--pool: must not have control characters"),
                (("limit", "a\r", "--window", "weekly", "--stop-at", "1"), "POOL: must not have control"),
                (("note", ""), "TEXT: must be a string that is not empty"),
                (("note", "a" * 501), "TEXT: must have a maximum of 500"),
                (("note",), "TEXT"),
                (("remove", "a\x1b"), "ID: must not have control characters"),
                (("remove", "p1"), "ID: no item has this ID"),
                (("forget",), "unknown option or extra argument"),
                (("note", "a", MARKER), "unknown option or extra argument"),
                ((f"--json={MARKER}",), "unknown option or extra argument")):
            with self.subTest(arguments=arguments):
                self.refuse(text, *arguments)
        self.change("note", "a")
        self.refuse("ID: no item has this ID", "remove", "p1")

    def test_a_full_list(self):
        self.write({"schema": 1, "notes": [{"id": f"x{number}", "text": str(number)} for number in range(50)]})
        self.refuse("choices.notes: must have a maximum of 50 items", "note", "more")

    def test_a_file_that_is_not_valid(self):
        self.change("note", "a")
        for data, text in (("{", "choices: is not valid JSON"),
                           ({"schema": 1, "avoid": [{"id": "a", "vendor": ""}]}, "choices.avoid[0].vendor: must"),
                           ({"schema": 1, "avoid": [{"id": "a", "route": "cook\n"}]},
                            "choices.avoid[0].route: must not have control characters"),
                           ({"schema": 1, "notes": [{"id": "n1", "text": "a", "date": None}]},
                            "choices.notes[0].date: must be"),
                           ({"schema": 1, "mode": 1}, "choices.mode: is an unknown field"),
                           ('{"schema": 1, "schema": 1}', "schema: is a duplicate key")):
            self.write(data)
            for arguments in ((), ("note", "b"), ("pin", "cook"), ("remove", "n1"), ("priority", "saving")):
                with self.subTest(data=data, arguments=arguments):
                    self.refuse(text, *arguments)
        self.path.unlink()
        self.path.mkdir()
        self.assert_error(self.choices("note", "b"), "choices: is not a regular file")
        self.assert_error(self.choices(), "choices: cannot read the file")

    def test_the_configuration_and_the_policy(self):
        self.configure(policy="none.json")
        self.refuse("Check that the policy file exists", "note", "a")
        self.assertEqual(self.choices()[0], 0)  # show needs no policy
        (self.home / "modelier" / "config.json").write_text("{")
        for arguments in ((), ("note", "a")):
            self.refuse("Check the hook configuration or give --policy and --choices", *arguments)

    def test_write_errors(self):
        self.change("note", "a")
        files, before = self.files(), self.path.read_bytes()
        for name in ("replace", "fsync"):
            with self.subTest(name=name), mock.patch.object(os, name, side_effect=OSError(28, "No space left")):
                self.assert_error(self.choices("note", "b"), "choices: cannot change the file: No space left")
            self.assertEqual((self.files(), self.path.read_bytes()), (files, before))
        with mock.patch.object(os, "replace", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.choices("note", "b")
        self.assertEqual([name for name in self.files() if name.endswith(".tmp")], [])


class FileTests(EditCase):
    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def test_a_new_file_and_folder(self):
        folder = self.folder / "new folder" / "deep"
        path = folder / "my choices.json"
        arguments = ("--policy", str(EXAMPLE), "--choices", str(path))
        self.assert_error(self.choices(*arguments), "choices: cannot read the file")
        self.assert_error(self.choices("remove", "n1", *arguments), "ID: no item has this ID")
        self.assert_error(self.choices("pin", "nobody", *arguments), "unknown route")
        self.assertFalse(folder.exists())
        folder.mkdir(parents=True)
        previous = os.umask(0o277)  # the mode must not come from the umask
        try:
            self.assertEqual(self.choices("note", "a", *arguments)[0], 0)
        finally:
            os.umask(previous)
        if POSIX:
            self.assertEqual((self.mode(path), self.mode(f"{path}.lock")), (0o600, 0o600))
        self.assertEqual(sorted(os.listdir(folder)), ["my choices.json", "my choices.json.lock"])
        self.assertFalse(self.path.exists())
        os.remove(path)
        os.remove(f"{path}.lock")
        os.rmdir(folder)
        self.assertEqual(self.choices(*arguments[:2], "--choices", str(path), "note", "b")[0], 0)
        self.assertTrue(path.is_file())  # the command makes the folder

    def test_options_before_and_after_the_action(self):
        path = self.folder / "mine.json"
        options = ("--policy", str(EXAMPLE), "--choices", str(path))
        for arguments in ((*options, "--json", "note", "a"), ("note", "b", *options, "--json"),
                          (*options, "note", "c", "--json")):
            self.assertEqual(json.loads(self.choices(*arguments)[1])["file"], str(path))
        self.assertEqual(len(self.change(*options)["notes"]), 3)
        self.assert_error(self.choices("--choices", str(path)), "--choices: is valid only with --policy")
        self.assert_error(self.choices("note", "d", "--choices", str(path)), "is valid only with --policy")
        for arguments in ((), ("note", "d")):
            self.assert_error(self.choices(*arguments, "--policy", str(EXAMPLE)),
                              "--choices: is necessary with --policy")
        self.assertFalse(self.path.exists())

    def test_a_named_file_of_the_configuration(self):
        self.configure(choices="my folder/mine.json")
        path = self.home / "modelier" / "my folder" / "mine.json"
        self.assert_error(self.choices(), "choices: cannot read the file")  # a wrong path must show
        self.assertEqual(self.change("note", "a")["file"], str(path))
        self.assertEqual(self.change()["notes"][0]["text"], "a")

    def test_the_backup_and_the_mode(self):
        self.change("note", "a")
        backup = self.path.with_name("choices.json.bak")
        self.assertFalse(backup.exists())
        os.chmod(self.path, 0o640)
        for arguments in (("note", "b"), ("remove", "n1")):
            before = self.path.read_bytes()
            self.change(*arguments)
            self.assertEqual(backup.read_bytes(), before)
            if POSIX:
                self.assertEqual((self.mode(self.path), self.mode(backup)), (0o640, 0o640))

    def test_the_text_of_the_file_stays(self):
        self.write('{"schema": 1, "notes": [{"id": "old", "text": "\\ud800 \\u00e9 \\ud55c"}]}')
        self.change("note", "한글 and   spaces  ")
        self.assertEqual([item["text"] for item in self.data()["notes"]],
                         ["\ud800 é 한", "한글 and   spaces  "])
        self.assertIn("한글".encode(), self.path.read_bytes())

    @unittest.skipUnless(POSIX, "needs symbolic links")
    def test_a_link(self):
        real = self.folder / "real folder" / "real.json"
        real.parent.mkdir()
        real.write_text('{"schema": 1}')
        os.chmod(real, 0o640)
        self.path.symlink_to(real)
        self.change("note", "a")
        self.change("note", "b")
        self.assertTrue(self.path.is_symlink())
        self.assertEqual((len(json.loads(real.read_text())["notes"]), self.mode(real)), (2, 0o640))
        self.assertEqual(sorted(os.listdir(real.parent)), ["real.json", "real.json.bak", "real.json.lock"])
        self.assertEqual(self.files(), ["choices.json", "config.json"])
        real.unlink()
        for arguments in (("note", "c"), ("remove", "n1")):
            self.assert_error(self.choices(*arguments), "choices: the symbolic link has no target file")
        self.assert_error(self.choices(), "choices: cannot read the file")
        self.assertFalse(real.exists())
        self.path.unlink()
        self.path.symlink_to(self.path)
        self.assert_error(self.choices("note", "c"), "choices: the symbolic link has no target file")


@unittest.skipUnless(POSIX, "needs symbolic links")
class SameFileTests(EditCase):
    """The commands never write a file that has a different use."""

    def setUp(self):
        super().setUp()
        self.pick = self.folder / "pick"
        self.pick.write_text('{"schema": 1}')
        self.mine = self.folder / "policy.json"
        self.mine.write_bytes(EXAMPLE.read_bytes())
        os.chmod(self.mine, 0o644)

    def state(self):
        """Each file with its link or its content, its mode and its identity."""
        result = {}
        for path in sorted(self.folder.rglob("*")):
            info = os.lstat(path)
            result[str(path)] = (os.readlink(path) if path.is_symlink() else path.is_file() and path.read_bytes(),
                                 info.st_mode, info.st_ino)
        return result

    def refuse(self, text, *options):
        before = self.state()
        for arguments in (("note", "next"), ("pin", "cook"), ("remove", "n1")):
            with self.subTest(text=text, arguments=arguments):
                self.assert_error(self.choices(*arguments, *options), text)
                self.assertEqual(self.state(), before)

    def direct(self, policy=None, choices=None):
        return "--policy", str(policy or self.mine), "--choices", str(choices or self.pick)

    def test_the_policy_is_a_file_of_the_command(self):
        for name, text in (("pick.bak", "backup"), ("pick.lock", "lock")):
            path = self.folder / name
            path.write_bytes(EXAMPLE.read_bytes())
            link = self.folder / f"{name} link"
            link.symlink_to(path)
            for policy in (path, link, self.folder / "home with spaces" / ".." / name):
                self.refuse(f"choices: the {text} and the policy are the same file", *self.direct(policy))
            path.unlink()
            os.link(self.mine, path)  # a hard link has a different path
            self.refuse(f"choices: the {text} and the policy are the same file", *self.direct())
            path.unlink()
        for choices in (self.mine, self.folder / "alias"):
            if choices != self.mine:
                choices.symlink_to(self.mine)
            self.refuse("choices: the choices file and the policy are the same file", *self.direct(choices=choices))

    def test_the_configuration_is_a_file_of_the_command(self):
        config = self.home / "modelier" / "config.json"
        self.write({"schema": 1})
        for name, text in (("choices.json.bak", "backup"), ("choices.json.lock", "lock")):
            path = self.path.with_name(name)
            os.link(config, path)
            self.refuse(f"choices: the {text} and the configuration are the same file")
            path.unlink()
        self.configure(choices="config.json")
        self.refuse("choices: the choices file and the configuration are the same file")
        self.configure(choices="base", policy="base.bak")
        (config.parent / "base").write_text('{"schema": 1}')
        (config.parent / "base.bak").write_bytes(EXAMPLE.read_bytes())
        self.refuse("choices: the backup and the policy are the same file")

    def test_the_backup_is_a_link(self):
        backup = self.folder / "pick.bak"
        for target in (self.pick, self.mine, self.folder / "none"):
            backup.symlink_to(target)
            self.refuse("choices: the backup is a symbolic link", *self.direct())
            if target == self.pick:
                self.refuse("choices: the backup is a symbolic link", *self.direct(choices=backup))
            backup.unlink()
        os.link(self.pick, backup)
        self.refuse("choices: the choices file and the backup are the same file", *self.direct())

    def test_the_lock_is_a_link(self):
        lock = self.folder / "pick.lock"
        other = self.folder / "other"
        other.write_text("other")
        os.chmod(other, 0o644)
        for target in (self.mine, self.pick, other, self.folder / "none"):
            lock.symlink_to(target)
            self.refuse("choices: the lock is a symbolic link", *self.direct())
            lock.unlink()
        os.link(other, lock)
        self.refuse("choices: the lock has a second name", *self.direct())
        lock.unlink()
        lock.mkdir()
        self.refuse("choices: the lock is not a regular file", *self.direct())
        lock.rmdir()
        os.mkfifo(lock)
        self.refuse("choices: the lock is not a regular file", *self.direct())

    def test_a_link_that_comes_after_the_first_check(self):
        """Also without O_NOFOLLOW, as on Windows."""
        lock = self.folder / "pick.lock"
        real_open = os.open
        for flag, old in ((None, False), (None, True), (0, False), (0, True)):
            patch = mock.patch.object(choice_commands, "_NOFOLLOW",
                                      choice_commands._NOFOLLOW if flag is None else flag)
            for target in (self.mine, self.folder / "none"):
                if old:
                    lock.write_text("")

                def swap(path, *arguments, **options):
                    if str(path) == os.path.realpath(self.folder) + "/pick.lock" and not lock.is_symlink():
                        if lock.exists():
                            lock.unlink()
                        lock.symlink_to(target)
                    return real_open(path, *arguments, **options)

                with self.subTest(flag=flag, old=old, target=target.name), patch, \
                        mock.patch.object(os, "open", swap):
                    self.assert_error(self.choices("note", "a", *self.direct()), "choices: ")
                self.assertEqual((stat.S_IMODE(os.stat(self.mine).st_mode), self.mine.read_bytes()),
                                 (0o644, EXAMPLE.read_bytes()))
                self.assertFalse((self.folder / "none").exists())
                self.assertEqual(self.pick.read_text(), '{"schema": 1}')
                lock.unlink()

    def test_a_present_lock_file(self):
        lock = self.folder / "pick.lock"
        lock.write_text("text")
        os.chmod(lock, 0o644)
        for flag in (choice_commands._NOFOLLOW, 0):
            with mock.patch.object(choice_commands, "_NOFOLLOW", flag):
                self.assertEqual(self.choices("note", f"text {flag}", *self.direct())[0], 0)
        self.assertEqual((stat.S_IMODE(os.stat(lock).st_mode), lock.read_text()), (0o600, "text"))


class ProcessTests(EditCase):
    def finish(self, process, code=0):
        out, err = process.communicate(timeout=60)
        self.assertEqual(process.returncode, code, (out, err))

    def test_two_processes_at_the_same_time(self):
        # Each process waits after its read. Without the lock, the last write would win.
        slow = "commands._read = lambda path: (read(path), time.sleep(0.2))[0]"
        self.change("note", "first")
        processes = [self.child(slow, "choices", "note", f"text {number}") for number in range(6)]
        for process in processes:
            self.finish(process)
        notes = self.data()["notes"]
        self.assertEqual(sorted(item["id"] for item in notes), [f"n{number}" for number in range(1, 8)])
        self.assertEqual({item["text"] for item in notes}, {"first", *(f"text {n}" for n in range(6))})

    def test_a_process_that_stops_during_a_write(self):
        self.change("note", "a")
        self.change("note", "b")
        before = self.path.read_bytes()
        # Stop before the first replace, then between the backup and the file.
        for change in ("os.fsync = lambda descriptor: os._exit(9)",
                       "os.replace = lambda old, new: replace(old, new) if new.endswith('.bak') else os._exit(9)"):
            with self.subTest(change=change):
                self.finish(self.child(change, "choices", "note", "lost"), 9)
                self.assertEqual(self.path.read_bytes(), before)
        with mock.patch.object(choice_commands, "_LOCK_SECONDS", 0):  # the system released the lock
            self.assertEqual(self.change("note", "c")["item"]["id"], "n3")
        self.assertEqual(self.path.with_name("choices.json.bak").read_bytes(), before)

    def test_a_process_that_holds_the_lock(self):
        self.change("note", "a")
        holder = self.child("commands._read = lambda path: (print('locked', flush=True), time.sleep(60))",
                            "choices", "note", "lost")
        try:
            self.assertEqual(holder.stdout.readline().strip(), b"locked")
            with mock.patch.object(choice_commands, "_LOCK_SECONDS", 0.2):
                self.assert_error(self.choices("note", "c"), "choices: a different process has the lock")
        finally:
            holder.kill()
            holder.communicate()
        self.assertEqual(self.change("note", "c")["item"]["id"], "n2")


class LockSystemTests(EditCase):
    def test_no_lock_in_the_system(self):
        with mock.patch.object(choice_commands, "fcntl", None), mock.patch.object(choice_commands, "msvcrt", None):
            self.assert_error(self.choices("note", "a"), "choices: this system has no file lock")
        self.assertEqual(self.files(), ["config.json"])

    def test_the_windows_lock(self):
        fake = mock.Mock(LK_NBLCK=1, LK_UNLCK=2)
        fake.locking.side_effect = [OSError(13, "busy"), None, None]
        with mock.patch.object(choice_commands, "fcntl", None), mock.patch.object(choice_commands, "msvcrt", fake):
            self.change("note", "a")
        self.assertEqual([call[0][1:] for call in fake.locking.call_args_list], [(1, 1), (1, 1), (2, 1)])


if __name__ == "__main__":
    unittest.main()
