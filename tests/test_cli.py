"""Command line behavior with fictional data. No test starts a command."""

import functools
import io
import json
import pathlib
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from modelier import cli
from modelier.policy import load_policy
from modelier.route import select_route
from modelier.usage_orca import read_usage


ROOT = pathlib.Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "policy.json"
NOW = 1893456000
TIME = "2030-01-01T00:00:00Z"
MARKER = "MARKER-TEXT"


def reading(pool, used, window="weekly", observed=NOW - 60, **fields):
    return {"pool": pool, "window": window, "used_pct": used, "observed_ts": observed, **fields}


BOTH = [reading("bistro", 14), reading("cellar", 20)]


class CommandCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        # A test that forgets its fake reader must fail and not start a command.
        for target in ("subprocess.run", "subprocess.Popen"):
            patch = mock.patch(target, side_effect=AssertionError("a test started a command"))
            patch.start()
            self.addCleanup(patch.stop)

    def file(self, content, name="usage.json"):
        path = self.folder / name
        if not isinstance(content, (str, bytes)):
            content = json.dumps(content)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return str(path)

    def policy(self, change):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        change(data)
        return self.file(data, "policy.json")

    def main(self, *arguments):
        """Return the exit code, the output and the error of the command."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(arguments))
        return code, out.getvalue(), err.getvalue()

    def route(self, *arguments, policy=EXAMPLE, tier="standard", domain="coding"):
        return self.main("route", "--policy", str(policy), "--tier", tier, "--domain", domain,
                         *arguments)

    def with_file(self, usage, *arguments, **options):
        return self.route("--usage", self.file(usage), "--now", TIME, *arguments, **options)

    def result(self, usage, *arguments, code=0, **options):
        """Return the JSON result of a usage file."""
        actual, out, err = self.with_file(usage, "--json", *arguments, **options)
        self.assertEqual((actual, err), (code, ""))
        return json.loads(out)

    def assert_error(self, answer, text):
        code, out, err = answer
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err.count("\n"), 1)
        self.assertTrue(err.startswith("modelier: error: "), err)
        self.assertIn(text, err)
        self.assertNotIn(MARKER, err)


class OptionTests(CommandCase):
    def test_result_is_the_result_of_select_route(self):
        expected = select_route(load_policy(EXAMPLE), "standard", "coding", BOTH, NOW, max_age=1800)
        self.assertEqual(self.result(BOTH), {**expected, "usage_problems": []})

    def test_necessary_options(self):
        options = {"--policy": str(EXAMPLE), "--tier": "standard", "--domain": "coding"}
        for missing in options:
            rest = [part for item in options.items() if item[0] != missing for part in item]
            with self.subTest(missing):
                self.assert_error(self.main("route", *rest), missing)

    def test_unknown_values_and_options(self):
        self.assert_error(self.main(), "command")
        self.assert_error(self.main("cook"), "invalid choice")
        self.assert_error(self.route(tier="large"), "--tier")
        self.assert_error(self.route(domain="*"), "--domain")
        self.assert_error(self.route("--wine"), "--wine")
        self.assert_error(self.route("--wine\nred"), "--wine\\nred")

    def test_short_form_does_not_permit_overflow(self):
        self.assert_error(self.route("--allow", "bistro"), "--allow")

    def test_tier_and_domain_select_the_cell(self):
        result = self.result(BOTH, tier="frontier", domain="review")
        self.assertEqual((result["tier"], result["domain"]), ("frontier", "review"))
        self.assertEqual(result["primary"]["route"], "chef")

    def test_exclude_vendor_more_than_one_time(self):
        result = self.result(BOTH, "--exclude-vendor", "GARDEN", "--exclude-vendor", "bistro",
                             "--exclude-vendor", "nobody")
        self.assertEqual(result["primary"]["route"], "sommelier")
        self.assertEqual([item["reason"] for item in result["rejected"]], ["excluded_vendor"] * 2)
        self.assertEqual(len(result["warnings"]), 1)

    def test_allow_overflow(self):
        full = [reading("bistro", 95), reading("cellar", 95)]
        denied = self.result(full)
        self.assertEqual([item["reason"] for item in denied["rejected"]],
                         ["overflow_not_permitted", "pool_RED"])
        permitted = self.result(full, "--allow-overflow", "cellar", "--allow-overflow", "bistro")
        self.assertEqual([(r["route"], r["overflow"]) for r in permitted["alternatives"]],
                         [("cook", True)])
        self.assertEqual([item["reason"] for item in permitted["rejected"]], ["pool_RED"])

    def test_unknown_overflow_pool_stops_before_the_usage(self):
        with mock.patch.object(cli, "read_usage") as read:
            self.assert_error(self.route("--allow-overflow", "attic"), "--allow-overflow")
        read.assert_not_called()

    def test_max_age(self):
        old = [reading("bistro", 14, observed=NOW - 1800), reading("cellar", 20, observed=NOW - 1801)]
        self.assertEqual([r["route"] for r in self.result(old)["rejected"]], ["sommelier"])
        self.assertEqual(self.result(old, "--max-age", "1801")["rejected"], [])
        self.assertEqual(len(self.result(old, "--max-age", "0.5")["rejected"]), 2)
        for value in ("-1", "nan", "inf", "1e999", "soon", ""):
            with self.subTest(value):
                self.assert_error(self.route("--max-age", value), "--max-age")

    def test_now(self):
        usage = self.file(BOTH)
        for value in (TIME, "2030-01-01T09:00:00+09:00"):
            code, out, _ = self.route("--usage", usage, "--now", value, "--json")
            self.assertEqual((code, json.loads(out)["rejected"]), (0, []))
        for value in ("2030-01-01", "2030-01-01T00:00:00", "2030-01-01T00:00:00.5Z", str(NOW),
                      "2030-02-30T00:00:00Z", "0001-01-01T00:00:00+09:00", ""):
            with self.subTest(value):
                self.assert_error(self.route("--usage", usage, "--now", value), "--now")

    def test_now_outside_the_calendar_of_a_policy_zone(self):
        def change(data):
            data["adjust"][1]["route"] = "gardener"
            data["adjust"][1]["hours"]["timezone"] = "Asia/Seoul"

        answer = self.route("--usage", self.file(BOTH), "--now", "9999-12-31T23:59:59Z",
                            policy=self.policy(change))
        self.assert_error(answer, "--now")

    def test_now_is_not_valid_with_orca(self):
        with mock.patch.object(cli, "read_usage") as read:
            self.assert_error(self.route("--now", TIME), "--now")
            self.assert_error(self.route("--now", TIME, "--usage", "orca"), "--now")
        read.assert_not_called()

    def test_bad_policy(self):
        self.assert_error(self.route(policy=self.folder / "none.json"), "policy: cannot read")
        self.assert_error(self.route(policy=self.file("{", "policy.json")), "policy: ")
        self.assert_error(self.route(policy=self.policy(lambda data: data["routes"].clear())),
                          "cells.trivial.*[0].route")
        self.assert_error(self.route(policy=self.policy(lambda data: data.update({"a\nb": 1}))),
                          '"a\\nb"')


class OrcaTests(CommandCase):
    def test_blind_requires_no_orca_usage_data(self):
        full = {"provider": "cellar", "status": "ok", "updatedAt": NOW * 1000,
                "weekly": {"usedPercent": 100}}
        error = {"provider": "cellar", "status": "error"}
        cases = [
            ([{**full, "buckets": [{"name": "weekly", "usedPercent": 100}, None]}], 3),
            ([full, error], 3),
            ([full, {**error, "status": "fetching"}], 3),
            ([{"provider": "cellar", "status": "ok", "buckets": "bad"}], 3),
            ([error], 0),
        ]
        for extra in (False, True):
            def change(data):
                data["settings"]["pools"]["cellar"]["blind"] = True
                route = "gardener" if extra else "sommelier"
                if extra:
                    data["routes"][route]["extra_pools"] = ["cellar"]
                data["cells"]["standard"]["coding"] = [{"route": route, "rank": 1}]

            policy = self.policy(change)
            for entries, expected in cases:
                with self.subTest(extra=extra, entries=entries):
                    raw = json.dumps({"result": {"rateLimits": dict(enumerate(entries))}})
                    reader = functools.partial(read_usage, run=lambda args: raw, wait=lambda secs: None)
                    with mock.patch.object(cli, "read_usage", reader):
                        code, out, err = self.route("--json", policy=policy)
                    self.assertEqual((code, err), (expected, ""))
                    result = json.loads(out)
                    self.assertNotIn("withheld", result)
                    if expected == 3:
                        self.assertIsNone(result["primary"])
                        reason = "limited_by_cellar" if extra else "pool_UNKNOWN"
                        self.assertEqual(result["rejected"][0]["reason"], reason)
                    else:
                        self.assertTrue(result["primary"]["blind"])

    def test_blind_route_after_command_failure(self):
        policy = self.policy(lambda data: data["settings"]["pools"]["cellar"].update(blind=True))
        usage = {"readings": [], "problems": [{"pool": "cellar", "reason": "command_failed"}]}
        with mock.patch.object(cli, "read_usage", return_value=usage):
            code, out, err = self.route(policy=policy, domain="general")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("primary: sommelier:", out)
        self.assertIn("pool cellar UNKNOWN, blind,", out)
        self.assertIn("usage problem: cellar: command_failed", out)


    def orca(self, *arguments, usage=None, **options):
        """Run with a fake reader and return the answer and the reader."""
        usage = usage or {"readings": BOTH, "problems": []}
        with mock.patch.object(cli, "read_usage", return_value=usage) as read, \
                mock.patch.object(cli.time, "time", return_value=NOW):
            return self.route(*arguments, **options), read

    def test_default_source(self):
        for arguments in ((), ("--usage", "orca")):
            (code, out, _), read = self.orca("--json", *arguments)
            self.assertEqual((code, json.loads(out)["rejected"]), (0, []))
            read.assert_called_once_with(["bistro", "cellar"], max_age=1800)

    def test_max_age_goes_to_the_reader(self):
        _, read = self.orca("--max-age", "60")
        self.assertEqual(read.call_args[1], {"max_age": 60})

    def test_pools_of_the_cell_and_their_vetoes_without_unmetered_pools(self):
        _, read = self.orca(tier="fast")
        self.assertEqual(read.call_args[0][0], ["bistro", "market", "market_direct"])

    def test_metered_extra_pool_is_read_without_its_veto(self):
        def change(data):
            data["routes"]["cook"]["extra_pools"] = ["market", "garden"]

        (code, out, _), read = self.orca("--json", policy=self.policy(change))
        self.assertEqual(code, 0)
        self.assertEqual(read.call_args[0][0], ["bistro", "cellar", "market"])
        self.assertIn("limited_by_market", [row["reason"] for row in json.loads(out)["rejected"]])

    def test_only_a_direct_veto_counts_also_for_an_unmetered_pool(self):
        def change(data):
            pools = data["settings"]["pools"]
            pools["garden"]["vetoed_by"] = "market"
            pools["cellar"]["vetoed_by"] = "attic"
            pools["attic"] = {"unmetered": True}

        _, read = self.orca(policy=self.policy(change))
        self.assertEqual(read.call_args[0][0], ["bistro", "cellar", "market"])

    def test_no_read_without_a_metered_pool(self):
        def change(data):
            data["cells"]["standard"]["coding"] = [{"route": "gardener", "rank": 1}]

        (code, _, _), read = self.orca(policy=self.policy(change))
        self.assertEqual(code, 0)
        read.assert_not_called()

    def test_usage_problems(self):
        problems = [{"pool": "bistro", "reason": "too_old"}, {"pool": "cellar", "reason": "missing"}]
        usage = {"readings": [], "problems": problems}
        (code, out, _), _ = self.orca("--json", usage=usage)
        self.assertEqual((code, json.loads(out)["usage_problems"]), (0, problems))
        (_, out, _), _ = self.orca(usage=usage)
        self.assertEqual(out.splitlines()[-2:],
                         ["usage problem: bistro: too_old", "usage problem: cellar: missing"])

    def test_clock_starts_after_the_read(self):
        clock = mock.Mock(return_value=NOW - 100)

        def read(pools, max_age):
            clock.return_value = NOW
            return {"readings": BOTH, "problems": []}

        with mock.patch.object(cli, "read_usage", read), mock.patch.object(cli.time, "time", clock):
            _, out, _ = self.route("--json")
        self.assertEqual(json.loads(out)["rejected"], [])  # an earlier clock ignores the readings

    def test_real_reader_with_a_failed_command_hides_its_error(self):
        def run(arguments):
            raise OSError(MARKER)

        reader = functools.partial(read_usage, run=run, wait=lambda seconds: None)
        with mock.patch.object(cli, "read_usage", reader):
            code, out, err = self.route("--exclude-vendor", "garden", "--json")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual({p["reason"] for p in json.loads(out)["usage_problems"]}, {"command_failed"})
        self.assertNotIn(MARKER, out)


class UsageFileTests(CommandCase):
    def test_list_and_object(self):
        self.assertEqual(self.result(BOTH), self.result({"readings": BOTH, "problems": [1]}))

    def test_standard_input(self):
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(BOTH).encode()))):
            code, out, _ = self.route("--usage", "-", "--now", TIME, "--json")
        self.assertEqual((code, json.loads(out)), (0, self.result(BOTH)))
        with mock.patch.object(sys, "stdin", None):
            self.assert_error(self.route("--usage", "-"), "--usage")

    def assert_stdin_not_open(self, stdin):
        with mock.patch.object(sys, "stdin", stdin):
            self.assertEqual(self.route("--usage", "-"),
                             (2, "", "modelier: error: --usage: standard input is not open\n"))

    def test_standard_input_without_a_buffer(self):
        detached = io.TextIOWrapper(io.BytesIO())
        detached.detach()
        for stdin in (io.StringIO(""), detached):
            with self.subTest(stdin=type(stdin).__name__):
                self.assert_stdin_not_open(stdin)

    def test_closed_standard_input(self):
        stream = io.TextIOWrapper(io.BytesIO())
        stream.close()
        self.assert_stdin_not_open(stream)

    def test_current_time_without_now(self):
        usage = self.file(BOTH)
        with mock.patch.object(cli.time, "time", return_value=NOW):
            _, out, _ = self.route("--usage", usage, "--json")
        self.assertEqual(json.loads(out), self.result(BOTH))

    def test_number_with_many_digits(self):
        for digits in (30, 400, 5000):
            text = json.dumps(BOTH).replace("14", "9" * digits)
            with self.subTest(digits):
                self.assertEqual(self.result(text)["rejected"][0]["route"], "cook")

    def test_source_that_cannot_be_read(self):
        for source in (str(self.folder / "none"), str(self.folder), "a\0b", ""):
            with self.subTest(source):
                self.assert_error(self.route("--usage", source), "--usage: cannot read")

    def test_nan_and_infinity_are_not_valid_json(self):
        expected = (2, "", "modelier: error: --usage: is not valid JSON: "
                          "NaN and Infinity are not permitted\n")
        for token in ("NaN", "Infinity", "-Infinity"):
            content = json.dumps(BOTH).replace("14", token, 1)
            for arguments in ((), ("--json",)):
                with self.subTest(token, arguments=arguments):
                    self.assertEqual(self.with_file(content, *arguments), expected)

    def test_bad_file_does_not_show_its_content(self):
        cases = {
            "text": MARKER,
            "cut": f'[{{"pool": "{MARKER}"',
            "escape": f'["\\{MARKER}"]',
            "encoding": MARKER.encode() + b"\xff",
            "levels": f'["{MARKER}",' + "[" * 100000,
            "string": json.dumps(MARKER),
            "no readings": {MARKER: []},
            "readings type": {"readings": {MARKER: MARKER}},
            "item": BOTH + [MARKER],
            "null": "null",
            "empty": "",
        }
        for name, content in cases.items():
            for arguments in ((), ("--json",)):
                with self.subTest(name, arguments=arguments):
                    self.assert_error(self.with_file(content, *arguments), "--usage: ")
        self.assert_error(self.with_file(BOTH + [MARKER]), "readings[2]")

    def test_bad_values_do_not_show(self):
        for field in ("used_pct", "window_minutes", "reset_ts", "observed_ts", "pool", "account"):
            usage = [{**reading("bistro", 14), field: MARKER}, reading("cellar", 20)]
            for arguments in ((), ("--json",)):
                with self.subTest(field, arguments=arguments):
                    code, out, err = self.with_file(usage, *arguments)
                    self.assertEqual((code, err), (0, ""))
                    self.assertNotIn(MARKER, out)

    def test_window_is_a_permitted_name(self):
        for window in ("weekly", "5h", "Deep_red-7 day", "a" * 64):
            with self.subTest(window):
                self.result([reading("bistro", 14, window)])
        for window in (None, 7, True, [MARKER], {MARKER: 1}, "", "  ", "a" * 65, MARKER + "\n",
                       MARKER + "@example.com", MARKER + "\u00e9"):
            for pool in ("bistro", "market", "attic", None):  # also a pool that the cell does not use
                with self.subTest(window, pool=pool):
                    self.assert_error(self.with_file(BOTH + [reading(pool, 14, window)]),
                                      "readings[2].window")
        self.assert_error(self.with_file([{"pool": "bistro", "used_pct": MARKER}]),
                          "readings[0].window")


class OutputTests(CommandCase):
    def test_text_has_one_line_for_each_item(self):
        usage = [reading("bistro", 95), reading("cellar", 95)]
        code, out, err = self.with_file(usage, "--exclude-vendor", "nobody",
                                        "--allow-overflow", "bistro")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            "primary: gardener: garden-cli garden-sprout, vendor garden, pool garden GREEN, "
            "score 8.0 (unmetered)",
            "alternative: cook: bistro-cli bistro-petit, effort high, vendor bistro, "
            "pool bistro RED, paid extra usage, score 224.25 (weekly 95%)",
            "rejected: sommelier: cellar-cli cellar-reserve (pool_RED)",
            "warning: excluded vendor 'nobody' has no route in the policy",
        ])

    def test_no_route(self):
        code, out, err = self.with_file([], "--exclude-vendor", "garden")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual([line.split(":")[0] for line in out.splitlines()],
                         ["no route is available"] + ["rejected"] * 3)
        result = self.result([], "--exclude-vendor", "garden", code=3)
        self.assertEqual((result["primary"], result["alternatives"]), (None, []))
        self.assertEqual(set(result), set(self.result(BOTH)))

    def test_no_cell(self):
        policy = self.policy(lambda data: data["cells"].pop("fast"))
        result = self.result([], tier="fast", policy=policy, code=3)
        self.assertEqual((result["primary"], result["rejected"]), (None, []))
        code, out, err = self.with_file([], tier="fast", policy=policy)
        self.assertEqual((code, out, err), (3, "no route is available\n", ""))

    def test_names_cannot_break_the_text(self):
        def change(data):
            data["routes"]["gardener"].update(agent="line\nbreak", model="\ud800 caf\u00e9")

        policy = self.policy(change)
        stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        with redirect_stdout(stream):
            code = cli.main(["route", "--policy", policy, "--tier", "standard", "--domain", "coding",
                             "--usage", self.file(BOTH), "--now", TIME])
        stream.seek(0)
        lines = stream.read().splitlines()
        self.assertEqual((code, len(lines)), (0, 3))
        self.assertIn("line\\nbreak \\ud800 caf\\xe9", lines[0])

    def test_module_returns_the_exit_code(self):
        with mock.patch.object(sys, "argv", ["modelier", "route"]), \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            runpy.run_module("modelier", run_name="__main__")
        self.assertEqual(stop.exception.code, 2)

    def test_entry_point(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('[project.scripts]\nmodelier = "modelier.cli:main"\n', text)


if __name__ == "__main__":
    unittest.main()
