"""The choices of the user at a fixed time, with fictional models and readings."""

import copy
import io
import itertools
import json
import os
from unittest import mock

from modelier import cli, hook, mcp, status
from modelier.choices import apply_choices, avoided_by, load_choices, matches, parse_choices
from modelier.failover import select_failover
from modelier.leader import select_leader
from modelier.policy import DOMAINS, TIERS, PolicyError, load_policy, parse_policy
from modelier.route import _cell, select_route
from test_cli import BOTH, EXAMPLE, MARKER, NOW, CliCase
from test_route import RouteCase, build, expiring, reading


def choices(**lists):
    """Parse the lists, with a short ID for each item that has none."""
    letters = {"pins": "p", "avoid": "a", "limits": "l", "notes": "n"}
    return parse_choices({"schema": 1, **{
        name: [{"id": f"{letters[name]}{number}", **item} for number, item in enumerate(items, 1)]
        for name, items in lists.items()}})


def limit(pool, stop_at, window="weekly"):
    return {"pool": pool, "window": window, "stop_at": stop_at}


class ParseTests(CliCase):
    def test_complete_example_and_defaults(self):
        result = parse_choices({
            "schema": 1,
            "pins": [{"id": "p1", "route": "bistro/petit", "tiers": ["standard"], "domains": ["coding"],
                      "effort": "high", "note": "Good results", "date": "2030-01-01"}],
            "avoid": [{"id": "a1", "vendor": "cafe"}],
            "limits": [{"id": "l1", "pool": "bistro", "window": "weekly", "stop_at": 80}],
            "notes": [{"id": "n1", "text": "Ask first", "date": "2030-01-01"}]})
        self.assertEqual(result["pins"], [{
            "id": "p1", "route": "bistro/petit", "tiers": ["standard"], "domains": ["coding"],
            "effort": "high", "note": "Good results", "date": "2030-01-01"}])
        self.assertEqual(result["avoid"], [{
            "id": "a1", "note": None, "date": None, "target": "vendor", "name": "cafe",
            "tiers": list(TIERS), "domains": list(DOMAINS), "leaders": True}])
        self.assertEqual(parse_choices({"schema": 1}), {"pins": [], "avoid": [], "limits": [], "notes": []})
        self.assertEqual(parse_choices({"schema": 1, "pins": []}), parse_choices({"schema": 1}))

    def test_invalid_priority(self):
        for value in (None, True, 1, {}, [], "", "Saving", "speed"):
            with self.subTest(value=value), self.assertRaisesRegex(PolicyError, "choices.priority"):
                parse_choices({"schema": 1, "priority": value})

    def test_errors_name_the_field(self):
        pin, avoid = {"id": "x", "route": "cook"}, {"id": "x", "vendor": "cafe"}
        stop = {"id": "x", **limit("cafe", 80)}
        for data, message in (
                ([], "choices: must be an object"), ({}, "choices.schema: is a required field"),
                ({"schema": True}, "choices.schema: must be 1"), ({"schema": 2}, "choices.schema: must be 1"),
                ({"schema": 1, "mode": {}}, "choices.mode: is an unknown field"),
                ({"schema": 1, "pins": {}}, "choices.pins: must be a list")):
            with self.subTest(message=message), self.assertRaises(PolicyError) as caught:
                parse_choices(data)
            self.assertEqual(str(caught.exception), message)
        for name, item, message in (
                ("pins", {"route": "cook"}, ".id: is a required field"),
                ("pins", dict(pin, id="a b"), ".id: must have 1 to 64 ASCII letters, digits, _ or -"),
                ("pins", dict(pin, id="x" * 65), ".id: must have 1 to 64 ASCII letters, digits, _ or -"),
                ("pins", dict(pin, id=1), ".id: must be a string that is not empty"),
                ("pins", {"id": "x"}, ".route: is a required field"),
                ("pins", dict(pin, vendor="cafe"), ".vendor: is an unknown field"),
                ("pins", dict(pin, tiers=[]), ".tiers: must not be empty"),
                ("pins", dict(pin, tiers=["slow"]), ".tiers[0]: is an unknown tier"),
                ("pins", dict(pin, domains=["*"]), ".domains[0]: is an unknown domain"),
                ("pins", dict(pin, effort=""), ".effort: must be a string that is not empty"),
                ("pins", dict(pin, note=1), ".note: must be a string that is not empty"),
                ("pins", dict(pin, date="2030-1-1"), ".date: must have the form YYYY-MM-DD"),
                ("pins", dict(pin, date="2030-02-30"), ".date: is not a date"),
                ("pins", dict(pin, date=None), ".date: must be a string that is not empty"),
                ("avoid", dict(avoid, date=None), ".date: must be a string that is not empty"),
                ("limits", dict(stop, date=None), ".date: must be a string that is not empty"),
                ("notes", {"id": "x", "text": "a", "date": None}, ".date: must be a string that is not empty"),
                ("pins", dict(pin, route="cook\n"), ".route: must not have control characters"),
                ("pins", dict(pin, effort="low\x1b"), ".effort: must not have control characters"),
                ("pins", dict(pin, tiers=["fast\n"]), ".tiers[0]: is an unknown tier"),
                ("pins", dict(pin, domains=["coding\x00"]), ".domains[0]: is an unknown domain"),
                ("avoid", {"id": "x", "route": "cook\n"}, ".route: must not have control characters"),
                ("avoid", {"id": "x", "vendor": "ca\tfe"}, ".vendor: must not have control characters"),
                ("avoid", {"id": "x", "pool": "cafe\x7f"}, ".pool: must not have control characters"),
                ("limits", dict(stop, pool="cafe\r"), ".pool: must not have control characters"),
                ("limits", dict(stop, window="weekly\n"), ".window: must be a valid window name"),
                ("avoid", {"id": "x"}, ": must have exactly one of route, vendor and pool"),
                ("avoid", dict(avoid, pool="cafe"), ": must have exactly one of route, vendor and pool"),
                ("avoid", dict(avoid, effort="low"), ".effort: is an unknown field"),
                ("avoid", dict(avoid, vendor=" "), ".vendor: must be a string that is not empty"),
                ("limits", dict(stop, stop_at=101), ".stop_at: must be from 0 to 100"),
                ("limits", dict(stop, stop_at=True), ".stop_at: must be a finite number"),
                ("limits", dict(stop, stop_at=float("nan")), ".stop_at: must be a finite number"),
                ("limits", dict(stop, window="a/b"), ".window: must be a valid window name"),
                ("limits", dict(stop, window="balance"), ".window: a balance has no percentage"),
                ("limits", dict(stop, tiers=["fast"]), ".tiers: is an unknown field"),
                ("notes", {"id": "x", "text": ""}, ".text: must be a string that is not empty"),
                ("notes", {"id": "x", "text": "a", "note": "b"}, ".note: is an unknown field")):
            with self.subTest(name=name, message=message), self.assertRaises(PolicyError) as caught:
                parse_choices({"schema": 1, name: [item]})
            self.assertEqual(str(caught.exception), f"choices.{name}[0]{message}")
        with self.assertRaises(PolicyError) as caught:
            parse_choices({"schema": 1, "pins": [pin], "notes": [{"id": "x", "text": "a"}]})
        self.assertEqual(str(caught.exception), "choices.notes[0].id: is a duplicate")

    def test_free_text_can_have_control_characters(self):
        text = "a\n\x1b\u200bb"
        result = parse_choices({"schema": 1, "pins": [{"id": "p", "route": "cook", "note": text}],
                                "notes": [{"id": "n", "text": text}]})
        self.assertEqual((result["pins"][0]["note"], result["notes"][0]["text"]), (text, text))

    def test_maximum_sizes(self):
        def item(name, number, text):
            fields = {"pins": {"route": "cook", "note": text}, "avoid": {"vendor": "cafe", "note": text},
                      "limits": {**limit("cafe", 80), "note": text}, "notes": {"text": text}}
            return {"id": f"{name}{number}", **fields[name]}

        names = ("pins", "avoid", "limits", "notes")
        # An emoji is the longest character in the output: 12 bytes.
        full = {name: [item(name, number, "\U0001f600" * 500) for number in range(50)] for name in names}
        field = matches(apply_choices(load_policy(EXAMPLE), parse_choices({"schema": 1, **full})), [], [])
        self.assertEqual(len(field["choices"]["notes"]), 50)
        self.assertLess(len(json.dumps(field)), 400000)
        for name in names:
            text = "text" if name == "notes" else "note"
            for items, message in (
                    ([item(name, number, "a") for number in range(51)],
                     f"choices.{name}: must have a maximum of 50 items"),
                    ([item(name, 0, "a"), item(name, 1, "a" * 501)],
                     f"choices.{name}[1].{text}: must have a maximum of 500 characters")):
                with self.subTest(message=message), self.assertRaises(PolicyError) as caught:
                    parse_choices({"schema": 1, name: items})
                self.assertEqual(str(caught.exception), message)

    def test_files(self):
        path = self.folder / "none.json"
        self.assertIsNone(load_choices(path, optional=True))
        for content, message in ((None, "choices: cannot read the file: "), (b"\xff", "choices: is not valid UTF-8"),
                                 ("{", "choices: is not valid JSON: "),
                                 ("[" * 200000, "choices: has too many levels"),
                                 ('{"schema": 1, "schema": 1}', "schema: is a duplicate key"),
                                 ('{"schema": 1, "avoid": [{"id": "a", "id": "b"}]}',
                                  "choices.avoid[0].id: is a duplicate key")):
            path = self.folder / "none.json" if content is None else self.file(content, "bad.json")
            with self.subTest(message=message), self.assertRaises(PolicyError) as caught:
                load_choices(path)
            self.assertIn(message, str(caught.exception))
        link = self.folder / "link.json"
        link.symlink_to(self.folder / "none.json")
        with self.assertRaises(PolicyError):  # a broken link is not an absent file
            load_choices(link, optional=True)


class ChoicesCase(RouteCase):
    def names(self, result):
        return [item["route"] for item in
                ([result["primary"]] if result["primary"] else []) + result["alternatives"]]

    def apply(self, policy, **lists):
        """Apply the choices, and make sure that the policy and the choices do not change."""
        parsed = choices(**lists)
        before = copy.deepcopy((policy, parsed))
        result = apply_choices(policy, parsed)
        self.assertEqual((policy, parsed), before)
        return result

    def order(self, policy, *readings, **options):
        return self.names(self.select(policy, *readings, **options) if readings
                          else self.fresh(policy, **options))


class PriorityTests(ChoicesCase):
    def test_performance_uses_adjusted_rank_only(self):
        policy = build(("ash", 30), ("elm", 10), ("oak", 20),
                       adjust=[{"route": "ash", "add": -25}],
                       order=[dict(route="oak", after=[], before="*", when_grade=["GREEN"])],
                       prefer=[dict(groups=[["elm"]])])
        rows = [reading("ash", 70), reading("elm", 0), reading("oak", 0)]
        self.assert_routes(self.select(policy, *rows), "elm", "oak", "ash")
        changed = apply_choices(policy, dict(choices(), priority="performance"))
        result = self.select(changed, *rows, sessions={"ash": 10})
        self.assert_routes(result, ("ash", 5), ("elm", 10), ("oak", 20))
        self.assertEqual(result["primary"]["grade"], "AMBER")

    def test_saving_keeps_the_order_within_each_group(self):
        policy = build(("ash", 1), ("elm", 10), ("oak", 20),
                       pools={"elm": {"unmetered": True}, "oak": {"unmetered": True}},
                       prefer=[dict(groups=[["ash"], ["oak"]])])
        changed = apply_choices(policy, dict(choices(), priority="saving"))
        self.assert_routes(self.fresh(changed), "oak", "elm", "ash")

    def test_non_blind_emergency_precedes_blind_routes(self):
        policy = build(("ash", 1, {"emergency": True}), ("fern", 2), ("elm", 3), ("oak", 4),
                       pools={"fern": {"blind": True}}, agents={"elm": "tree", "oak": "tree"})
        for priority in ("balance", "performance", "saving"):
            with self.subTest(priority=priority):
                changed = apply_choices(policy, dict(choices(), priority=priority))
                self.assert_routes(self.select(changed, reading("ash", 0)), "ash", "fern")
                rows = [reading(name, 0) for name in ("ash", "elm", "oak")]
                # The second pass also takes the other usual route of the same agent.
                rest = ("ash", "oak") if priority == "balance" else ("oak", "ash")
                self.assert_routes(self.select(changed, *rows), "elm", *rest)

    def test_saving_checks_every_extra_pool(self):
        policy = build(("ash", 1), ("elm", 5), ("oak", 20),
                       pools={"elm": {"unmetered": True}, "oak": {"unmetered": True},
                              "garden": {"unmetered": True}, "orchard": {}})
        policy["routes"]["elm"]["extra_pools"] = ["garden", "orchard"]
        policy["routes"]["oak"]["extra_pools"] = ["garden"]
        changed = apply_choices(policy, dict(choices(), priority="saving"))
        result = self.select(changed, reading("ash", 0), reading("orchard", 0))
        self.assert_routes(result, "oak", "ash", "elm")

    def test_pins_emergencies_and_overflow(self):
        policy = build(("ash", 1, {"emergency": True}), ("elm", 2), ("oak", 3), ("fir", 4),
                       pools={"ash": {"unmetered": True}, "elm": {"overflow": True}})
        rows = [reading("elm", 95), reading("oak", 10), reading("fir", 70)]
        for priority in ("performance", "saving"):
            parsed = choices(pins=[{"route": "elm"}, {"route": "fir"}])
            changed = apply_choices(policy, dict(parsed, priority=priority))
            result = self.select(changed, *rows)
            self.assert_rejected(result, ("elm", "overflow_not_permitted"))
            self.assert_routes(result, "fir", "oak", "ash")
            result = self.select(changed, *rows, allow_overflow=["elm"])
            self.assert_routes(result, "fir", "oak", "elm")
            self.assertTrue(result["alternatives"][-1]["overflow"])

    def test_priority_cannot_restore_an_unavailable_route(self):
        pools = {"ash": {"unmetered": True, "vetoed_by": "fir"}, "elm": {"unmetered": True}}
        policy = build(("ash", 1), ("elm", 2), ("oak", 3), ("fir", 4), ("ivy", 5), ("yew", 6),
                       ("bay", 7), pools=pools)
        policy["routes"]["elm"]["extra_pools"] = ["ivy"]
        parsed = choices(avoid=[{"route": "bay"}], limits=[limit("oak", 40)])
        for priority in ("performance", "saving"):
            changed = apply_choices(policy, dict(parsed, priority=priority))
            result = self.select(changed, reading("fir", 99), reading("oak", 40), exclude_vendors=["yew"])
            self.assert_routes(result)
            self.assert_rejected(result, ("ash", "vetoed_by_fir"), ("elm", "limited_by_ivy"),
                                 ("oak", "pool_RED"), ("fir", "pool_RED"), ("ivy", "pool_UNKNOWN"),
                                 ("yew", "excluded_vendor"))


class AvoidTests(ChoicesCase):
    def test_no_choices_return_the_same_policy(self):
        policy = load_policy(EXAMPLE)
        self.assertIs(apply_choices(policy, None), policy)
        self.assertEqual(matches(policy, [("fast", "coding")], ["bistro"]), {})
        empty = self.apply(policy)
        for tier, domain in itertools.product(TIERS, DOMAINS):
            for used in (10, 70, 95, None):
                rows = [reading(pool, used) for pool in ("bistro", "cellar", "market", "market_direct")]
                self.assertEqual(json.dumps(select_route(empty, tier, domain, rows, NOW)),
                                 json.dumps(select_route(policy, tier, domain, rows, NOW)))
        self.assertEqual({key: empty[key] for key in policy}, policy)

    def test_route_vendor_and_each_pool(self):
        policy = build(("ash", 1), ("elm", 2), ("oak", 3), vendors={"ash": "Wood", "elm": "wood "})
        policy["routes"]["oak"]["extra_pools"] = ["ash"]
        for item, expected in (({"route": "ash"}, ["elm", "oak"]), ({"vendor": " WOOD"}, ["oak"]),
                               ({"pool": "ash"}, ["elm"]), ({"pool": "elm"}, ["ash", "oak"])):
            with self.subTest(item=item):
                result = self.fresh(self.apply(policy, avoid=[item]))
                self.assertEqual(self.names(result), expected)
                self.assertEqual(result["rejected"], [])

    def test_all_tiers_and_domains(self):
        slots = [{"route": "ash", "rank": 1}, {"route": "elm", "rank": 2}]
        base = build(("ash", 1), ("elm", 2))
        cells = {tier: {"*": slots, "coding": slots} for tier in TIERS}
        policy = dict(base, cells=parse_policy({
            "schema": 1, "settings": {"pools": {"ash": {}, "elm": {}}}, "routes": base["routes"],
            "cells": cells})["cells"])
        for scope in ({}, {"tiers": ["fast"]}, {"domains": ["coding"]}, {"domains": ["review", "visual"]},
                      {"tiers": ["fast", "frontier"], "domains": ["coding", "general"]},
                      {"domains": [domain for domain in DOMAINS if domain != "coding"]}):
            for lists, inside in (({"avoid": [{"route": "ash", **scope}]}, ["elm"]),
                                  ({"pins": [{"route": "elm", **scope}]}, ["elm", "ash"])):
                changed = self.apply(policy, **lists)
                for tier, domain in itertools.product(TIERS, DOMAINS):
                    with self.subTest(scope=scope, tier=tier, domain=domain):
                        hit = tier in scope.get("tiers", TIERS) and domain in scope.get("domains", DOMAINS)
                        self.assertEqual(self.order(changed, tier=tier, domain=domain),
                                         inside if hit else ["ash", "elm"])
                        ids = matches(changed, [(tier, domain)], [])["choices"]["applied"]
                        self.assertEqual(len(ids), int(hit))

    def test_an_empty_cell_does_not_use_the_fallback(self):
        policy = build(("ash", 1), ("elm", 2))
        policy["cells"]["fast"]["coding"] = [policy["cells"]["fast"]["*"][0]]
        changed = self.apply(policy, avoid=[{"route": "ash"}])
        self.assertEqual(changed["cells"]["fast"], {"*": [policy["cells"]["fast"]["*"][1]], "coding": []})
        result = self.fresh(changed)
        self.assertEqual((result["primary"], result["alternatives"], result["rejected"]), (None, [], []))
        self.assertEqual(self.order(changed, domain="review"), ["elm"])
        # Also when the cell got its routes from the fallback.
        changed = self.apply(policy, avoid=[{"vendor": "ash"}, {"vendor": "elm", "domains": ["review"]}])
        self.assertEqual(self.order(changed, domain="review"), [])
        self.assertEqual(self.order(changed, domain="visual"), ["elm"])

    def test_cells_from_the_fallback(self):
        policy = build(("ash", 1), ("elm", 2))

        def cells(**lists):
            return list(self.apply(policy, **lists)["cells"]["fast"])
        self.assertEqual(cells(avoid=[{"route": "ash"}]), ["*"])
        self.assertEqual(cells(avoid=[{"route": "ash", "domains": ["review", "coding"]}]), ["*", "coding", "review"])
        self.assertEqual(cells(avoid=[{"route": "ash", "domains": list(DOMAINS)}]), ["*"])
        # No task uses the fallback after two halves, so status must not show it with the avoided route.
        halves = [{"route": "ash", "domains": list(DOMAINS[:5])}, {"route": "ash", "domains": list(DOMAINS[5:])}]
        self.assertEqual(cells(avoid=halves), list(DOMAINS))
        # A tier or a cell that the policy does not have stays absent.
        changed = self.apply(policy, pins=[{"route": "elm"}])
        self.assertEqual(list(changed["cells"]), ["fast"])
        self.assertEqual(self.order(changed, tier="standard"), [])

    def test_leaders(self):
        policy = dict(build(("ash", 1), ("elm", 2)), leaders=parse_policy({
            "schema": 1, "settings": {"pools": {"ash": {}, "elm": {}}},
            "routes": build(("ash", 1), ("elm", 2))["routes"],
            "cells": {"fast": {"*": [{"route": "ash", "rank": 1}]}},
            "leaders": [{"route": "ash"}, {"route": "elm"}]})["leaders"])
        rows = [reading("ash", 1), reading("elm", 1)]
        for item, expected in (({"route": "ash"}, "elm"), ({"route": "ash", "tiers": list(TIERS)}, "ash"),
                               ({"route": "ash", "domains": ["planning"]}, "ash")):
            self.assertEqual(select_leader(self.apply(policy, avoid=[item]), None, rows, NOW)["next"]["route"],
                             expected)
        # A pin has no effect on leaders.
        self.assertEqual(select_leader(self.apply(policy, pins=[{"route": "elm"}]), None, rows, NOW),
                         select_leader(policy, None, rows, NOW))
        changed = self.apply(policy, avoid=[{"vendor": "ash"}, {"pool": "elm"}])
        result = select_leader(changed, "ash", rows, NOW)
        self.assertEqual((result["current"]["action"], result["next"], result["alternatives"], result["rejected"]),
                         ("warn", None, [], []))
        # A policy that never had leaders keeps its error.
        with self.assertRaisesRegex(PolicyError, "^leaders: "):
            select_leader(self.apply(dict(policy, leaders=[]), avoid=[{"vendor": "ash"}]), None, rows, NOW)


    def test_the_current_leader(self):
        """An avoid gives at least a warning, but never a handoff."""
        policy = parse_policy(dict(
            schema=1, settings={"pools": {"ash": {}, "elm": {}, "oak": {}}},
            routes=build(("ash", 1), ("elm", 2), ("oak", 3))["routes"],
            cells={"fast": {"*": [{"route": "ash", "rank": 1}]}},
            leaders=[{"route": "ash"}, {"route": "elm"}]))
        rows = [reading("elm", 1), reading("oak", 1)]
        changed = self.apply(policy, avoid=[{"vendor": "ash"}, {"route": "ash", "tiers": ["fast"]},
                                            {"pool": "ash"}, {"route": "oak"}])
        for used, action, grade in ((5, "warn", "GREEN"), (70, "warn", "AMBER"), (None, "unknown", "UNKNOWN"),
                                    (95, "handoff", "RED")):
            with self.subTest(used=used):
                before = select_leader(policy, "ash", [*rows, reading("ash", used)], NOW)["current"]
                result = select_leader(changed, "ash", [*rows, reading("ash", used)], NOW)
                reason = before["reason"] + "; avoided by choice a1; avoided by choice a3"
                self.assertEqual(result["current"],
                                 {"route": "ash", "grade": grade, "action": action, "reason": reason})
                self.assertEqual(result["next"]["route"], "elm")
        # The current leader can be a route that is not in the list.
        self.assertEqual(select_leader(changed, "oak", rows, NOW)["current"]["action"], "warn")
        self.assertEqual(status.leader_choices(changed, "oak")["choices"]["applied"], ["a1", "a3", "a4"])
        self.assertEqual(status.leader_choices(changed, None)["choices"]["applied"], ["a1", "a3"])
        # An avoid for some tasks does not apply to leaders.
        changed = self.apply(policy, avoid=[{"route": "elm", "domains": ["review"]}])
        self.assertEqual(select_leader(changed, "elm", rows, NOW)["current"]["action"], "continue")


    def test_the_limits_of_an_avoided_current_leader(self):
        """An avoid never makes the action weaker, and the route still cannot lead next."""
        policy = load_policy(EXAMPLE)
        others = [reading("cellar", 1), reading("market", 1), reading("market_direct", 1)]
        for item in ({"route": "chef"}, {"vendor": "bistro"}, {"pool": "bistro"}):
            changed = self.apply(policy, avoid=[item])
            self.assertEqual(status._leader_windows(changed, "chef"), status._leader_windows(policy, "chef"))
            self.assertNotIn("bistro", status._leader_windows(changed, None))
            for short, weekly in itertools.product((10, 79, 80, 99, None), (10, 70, 85, 99, None)):
                rows = [*others, reading("bistro", short, "5h"), reading("bistro", weekly)]
                with self.subTest(item=item, short=short, weekly=weekly):
                    before = select_leader(policy, "chef", rows, NOW)["current"]
                    after = select_leader(changed, "chef", rows, NOW)
                    action = "warn" if before["action"] == "continue" else before["action"]
                    self.assertEqual(after["current"], dict(
                        before, action=action, reason=before["reason"] + "; avoided by choice a1"))
                    self.assertNotIn("chef", self.leader_names(after))
                    self.assertNotIn("chef", self.leader_names(select_leader(changed, "grocer", rows, NOW)))

    def leader_names(self, result):
        return [item["route"] for item in [result["next"], *result["alternatives"]] if item]


class PinTests(ChoicesCase):
    def test_first_also_when_amber(self):
        policy = self.apply(build(("ash", 1), ("elm", 2), ("oak", 900)), pins=[{"route": "oak"}])
        result = self.select(policy, reading("ash", 1), reading("elm", 1), reading("oak", 80))
        self.assertEqual((self.names(result), result["primary"]["grade"]), (["oak", "ash", "elm"], "AMBER"))
        for used, reason in ((95, "pool_RED"), (None, "pool_UNKNOWN")):
            result = self.select(policy, reading("ash", 1), reading("elm", 1), reading("oak", used))
            self.assertEqual(self.names(result), ["ash", "elm"])
            self.assert_rejected(result, ("oak", reason))

    def test_effort_and_a_route_that_is_not_in_the_cell(self):
        policy = build(("ash", 1), ("elm", 2, {"effort": "low", "rank_when_expiring": 5, "emergency": True}),
                       ("oak", 3))
        for pin, effort in (({}, "low"), ({"effort": "high"}, "high")):
            slot = self.apply(policy, pins=[{"route": "elm", **pin}])["cells"]["fast"]["*"][1]
            self.assertEqual(slot, dict(policy["cells"]["fast"]["*"][1], effort=effort, pin=0))
        policy["cells"]["fast"]["*"].pop()
        for pin, effort in (({}, None), ({"effort": "high"}, "high")):
            result = self.fresh(self.apply(policy, pins=[{"route": "oak", **pin}]))
            self.assertEqual((self.names(result), result["primary"]["effort"]), (["oak", "ash", "elm"], effort))

    def test_two_pins(self):
        policy = build(("ash", 1), ("elm", 2), ("oak", 3), ("fir", 4), agents={"oak": "one", "fir": "one"})
        both = [{"route": "fir"}, {"route": "oak", "domains": ["coding"]}]
        self.assertEqual(self.order(self.apply(policy, pins=both)), ["fir", "oak", "ash"])
        self.assertEqual(self.order(self.apply(policy, pins=both[::-1])), ["oak", "fir", "ash"])
        self.assertEqual(self.order(self.apply(policy, pins=both), domain="review"), ["fir", "ash", "elm"])
        # The second pin of one route changes nothing in the same cell.
        changed = self.apply(policy, pins=[{"route": "fir", "effort": "low"}, {"route": "fir", "effort": "high"}])
        self.assertEqual(self.fresh(changed)["primary"]["effort"], "low")
        self.assertEqual(changed["choices"]["unused"], ["p2"])
        # Four pins still give three routes.
        every = [{"route": name} for name in ("fir", "oak", "elm", "ash")]
        self.assertEqual(self.order(self.apply(policy, pins=every)), ["fir", "oak", "elm"])

    def test_the_other_agents_come_before_a_second_route_of_the_agent(self):
        policy = build(("ash", 1), ("elm", 2), ("oak", 3), agents={"ash": "one", "oak": "one"})
        self.assertEqual(self.order(self.apply(policy, pins=[{"route": "oak"}])), ["oak", "elm", "ash"])

    def test_no_score_rule_moves_a_pin(self):
        rules = {
            "order": [{"route": "ash", "after": [], "before": "*", "when_grade": ["GREEN"]},
                      {"route": "oak", "after": ["ash", "elm"], "before": [], "when_grade": ["GREEN", "AMBER"]}],
            "adjust": [{"route": "oak", "add": 500}, {"route": "ash", "add": -500}],
            "prefer": [{"groups": [["ash"], ["elm"], ["oak"]]}]}
        for size in range(4):
            for names in itertools.combinations(rules, size):
                policy = self.apply(build(("ash", 1), ("elm", 2), ("oak", 3),
                                          **{name: rules[name] for name in names}), pins=[{"route": "oak"}])
                for used in (0, 70):
                    result = self.select(policy, reading("ash", 0), reading("elm", 0), reading("oak", used),
                                         sessions={"oak": 9})
                    self.assertEqual(self.names(result), ["oak", "ash", "elm"], names)
        # A pin with a low score must not change the scores of the other routes.
        policy = build(("ash", 5), ("elm", 6), ("oak", 0), prefer=[{"groups": [["elm"]]}])
        scores = {item["route"]: item["score"] for item in
                  self.fresh(self.apply(policy, pins=[{"route": "oak"}]))["alternatives"]}
        self.assertEqual(scores, {"elm": 4.99, "ash": 5.0})

    def test_emergency_and_expiring(self):
        policy = self.apply(build(("ash", 1), ("elm", 300, {"emergency": True})), pins=[{"route": "elm"}])
        self.assertEqual(self.order(policy), ["elm", "ash"])
        self.assertEqual(self.order(policy, expiring("ash"), reading("elm", 0)), ["elm", "ash"])

    def test_blind_pool(self):
        policy = self.apply(build(("ash", 1), ("elm", 2), pools={"elm": {"blind": True}}), pins=[{"route": "elm"}])
        result = self.select(policy, reading("ash", 0))
        self.assertEqual((self.names(result), result["primary"]["blind"]), (["elm", "ash"], True))
        self.assertEqual(self.order(policy, reading("ash", 0), withheld=["elm"]), ["ash"])

    def test_a_pin_never_gives_or_prefers_paid_usage(self):
        policy = self.apply(build(("ash", 1), ("elm", 2), pools={"elm": {"overflow": True}}),
                            pins=[{"route": "elm"}])
        rows = [reading("ash", 0), reading("elm", 95)]
        result = self.select(policy, *rows)
        self.assertEqual(self.names(result), ["ash"])
        self.assert_rejected(result, ("elm", "overflow_not_permitted"))
        self.assertEqual(self.order(policy, *rows, allow_overflow=["elm"]), ["ash", "elm"])

    def test_a_route_that_only_the_pin_adds_uses_the_given_permissions(self):
        pools = {"elm": {"blind": True}, "oak": {"overflow": True}}
        policy = build(("ash", 1), ("elm", 2), ("oak", 3), pools=pools)
        del policy["cells"]["fast"]["*"][1:]
        for name, rows, options in (("elm", [], {}), ("oak", [reading("oak", 99)], {"allow_overflow": ["oak"]})):
            with self.subTest(name=name):
                changed = self.apply(policy, pins=[{"route": name}])
                self.assertEqual(self.names(self.select(policy, *rows, **options)), [])
                primary = self.select(changed, *rows, **options)["primary"]
                self.assertEqual((primary["route"], primary["blind"], primary["overflow"]),
                                 (name, name == "elm", name == "oak"))
        self.assertEqual(self.names(self.select(changed, *rows)), [])  # no permission from the caller
        self.assertEqual(self.names(self.select(self.apply(build(("ash", 1), ("elm", 2)),
                                                           pins=[{"route": "elm"}]))), [])

    def test_authors_and_excluded_vendors(self):
        policy = self.apply(build(("ash", 1), ("elm", 2)), pins=[{"route": "elm"}])
        for options in ({"authors": ["elm"]}, {"exclude_vendors": ["ELM"]}):
            result = self.fresh(policy, **options)
            self.assertEqual(self.names(result), ["ash"])
            self.assert_rejected(result, ("elm", "excluded_vendor"))

    def test_avoid_is_stronger(self):
        policy = build(("ash", 1), ("elm", 2))
        for item in ({"route": "elm"}, {"vendor": "elm"}, {"pool": "elm"}):
            changed = self.apply(policy, pins=[{"route": "elm"}], avoid=[item])
            self.assertEqual(self.order(changed), ["ash"])
            self.assertEqual(matches(changed, [("fast", "coding")], [])["choices"],
                             {"applied": ["a1"], "unused": ["p1"], "notes": []})
        changed = self.apply(policy, pins=[{"route": "elm"}], avoid=[{"route": "elm", "domains": ["review"]}])
        self.assertEqual((self.order(changed), self.order(changed, domain="review")), (["elm", "ash"], ["ash"]))
        # Avoid also stops a pinned route that is not in the cell.
        policy["cells"]["fast"]["*"].pop()
        changed = self.apply(policy, pins=[{"route": "elm"}], avoid=[{"vendor": "elm"}])
        self.assertEqual(changed["cells"], policy["cells"])
        self.assertEqual(matches(changed, [("fast", "coding")], [])["choices"]["applied"], ["a1"])


class LimitTests(ChoicesCase):
    def test_from_the_limit(self):
        policy = self.apply(build(("ash", 1), ("elm", 20)), limits=[limit("ash", 40)])
        self.assertEqual(self.order(policy, reading("ash", 39.9), reading("elm", 0)), ["ash", "elm"])
        for used in (40, 55, 99):
            result = self.select(policy, reading("ash", used), reading("elm", 0))
            self.assertEqual(self.names(result), ["elm"])
            self.assert_rejected(result, ("ash", "pool_RED"))
        # A limit above the thresholds of the policy never makes a grade better.
        policy = self.apply(build(("ash", 1)), limits=[limit("ash", 100)])
        self.assertEqual(self.select(policy, reading("ash", 70))["primary"]["grade"], "AMBER")
        self.assert_rejected(self.select(policy, reading("ash", 90)), ("ash", "pool_RED"))

    def test_expiring_window(self):
        policy = build(("ash", 1), ("elm", 2))
        self.assertEqual(self.order(policy, expiring("ash", 95), reading("elm", 0)), ["ash", "elm"])
        changed = self.apply(policy, limits=[limit("ash", 80)])
        self.assertEqual(self.order(changed, expiring("ash", 95), reading("elm", 0)), ["elm"])
        self.assertEqual(self.order(changed, expiring("ash", 79), reading("elm", 0)), ["ash", "elm"])
        # A pin does not make the pool available again.
        changed = self.apply(policy, limits=[limit("ash", 80)], pins=[{"route": "ash"}])
        self.assertEqual(self.order(changed, expiring("ash", 95), reading("elm", 0)), ["elm"])

    def test_unknown_percentage(self):
        policy = self.apply(build(("ash", 1), pools={"ash": {"blind": True}}), limits=[limit("ash", 80, "5h")])
        self.assertEqual(policy["settings"]["pools"]["ash"]["required_windows"], ["5h"])
        for rows in ([], [reading("ash", 1)], [reading("ash", 1), reading("ash", None, "5h")]):
            self.assert_rejected(self.select(policy, *rows), ("ash", "pool_UNKNOWN"))
        self.assert_rejected(self.select(policy, reading("ash", 95)), ("ash", "pool_RED"))
        self.assertEqual(self.order(policy, reading("ash", 1), reading("ash", 1, "5h")), ["ash"])

    def test_two_limits_of_one_window(self):
        for items in ([limit("ash", 40), limit("ash", 60)], [limit("ash", 60), limit("ash", 40)]):
            changed = self.apply(build(("ash", 1)), limits=[*items, limit("ash", 5, "5h")])
            self.assertEqual(changed["settings"]["pools"]["ash"]["stop_at"], {"weekly": 40, "5h": 5})
            self.assertEqual(matches(changed, [], ["ash"])["choices"]["applied"], ["l1", "l2", "l3"])

    def test_extra_and_veto_pools(self):
        policy = build(("ash", 1), ("elm", 2), pools={"root": {}, "elm": {"vetoed_by": "root"}})
        policy["routes"]["ash"]["extra_pools"] = ["root"]
        result = self.select(self.apply(policy, limits=[limit("root", 30)]),
                             *(reading(pool, 30) for pool in ("ash", "elm", "root")))
        self.assert_rejected(result, ("ash", "limited_by_root"), ("elm", "vetoed_by_root"))

    def test_no_paid_usage_from_the_limit(self):
        policy = build(("ash", 1), pools={"ash": {"overflow": True}})
        changed = self.apply(policy, limits=[limit("ash", 40)])
        for used in (40, 95):
            for allow in ([], ["ash"]):
                self.assert_rejected(self.select(changed, reading("ash", used), allow_overflow=allow),
                                     ("ash", "pool_RED"))
        # Below the limit, the permission of the caller for a different window still counts.
        rows = [reading("ash", 39), reading("ash", 100, "5h")]
        self.assert_rejected(self.select(changed, *rows), ("ash", "overflow_not_permitted"))
        self.assertTrue(self.select(changed, *rows, allow_overflow=["ash"])["primary"]["overflow"])

    def test_leaders(self):
        policy = parse_policy(dict(
            schema=1, settings={"pools": {"ash": {"overflow": True}, "elm": {}}},
            routes=build(("ash", 1), ("elm", 2))["routes"],
            cells={"fast": {"*": [{"route": "ash", "rank": 1}]}},
            leaders=[{"route": "ash"}, {"route": "elm"}]))
        changed = self.apply(policy, limits=[limit("ash", 40)])
        result = select_leader(changed, "ash", [expiring("ash", 40), reading("elm", 1)], NOW)
        self.assertEqual(result["current"], {"route": "ash", "grade": "RED", "action": "handoff",
                                             "reason": "weekly 40% RED by limit 40%"})
        result = select_leader(changed, None, [reading("ash", 50), reading("elm", 1)], NOW)
        self.assertEqual((result["next"]["route"], result["rejected"][0]["reason"]), ("elm", "pool_RED"))
        self.assertEqual(select_leader(changed, "ash", [reading("ash", 1, "5h")], NOW)["current"]["action"],
                         "unknown")
        self.assertEqual(status._leader_windows(changed, None), {"ash": ["weekly"], "elm": []})


class FailoverTests(ChoicesCase):
    def test_choices_and_the_failed_route(self):
        policy = build(("ash", 1), ("elm", 2), ("oak", 3))
        rows = [reading(pool, 50) for pool in ("ash", "elm", "oak")]

        def failover(changed):
            return select_failover(changed, "fast", "coding", "ash", rows, NOW)

        self.assertEqual(self.names(failover(self.apply(policy, pins=[{"route": "oak"}]))), ["oak", "elm"])
        # A pin of the failed route has no effect, and an avoided route is not a replacement.
        changed = self.apply(policy, pins=[{"route": "ash"}], avoid=[{"route": "elm"}])
        self.assertEqual(self.names(failover(changed)), ["oak"])
        # The failed route can be an avoided route.
        result = failover(self.apply(policy, avoid=[{"route": "ash"}]))
        self.assertEqual((result["failed"]["action"], self.names(result), result["rejected"]),
                         ("not_quota", ["elm", "oak"], []))
        result = failover(self.apply(policy, limits=[limit("ash", 50)]))
        self.assertEqual((result["failed"]["action"], result["failed"]["reason"]),
                         ("replace", "weekly 50% RED by limit 50%"))


class ReportTests(ChoicesCase):
    def test_unused(self):
        policy = build(("ash", 1), ("elm", 2), pools={"free": {"unmetered": True}})
        changed = self.apply(
            policy,
            pins=[{"route": "lost"}, {"route": "ash", "tiers": ["standard"]}, {"route": "ash"}],
            avoid=[{"route": "lost"}, {"vendor": "lost"}, {"pool": "lost"}, {"vendor": "elm", "tiers": ["standard"]}],
            limits=[limit("lost", 1), limit("free", 1), limit("ash", 90)], notes=[{"text": "Ask first"}])
        self.assertEqual(matches(changed, [("fast", "coding")], ["ash", "elm"]), {"choices": {
            "applied": ["p3", "l3"], "unused": ["p1", "p2", "a1", "a2", "a3", "l1", "l2"],
            "notes": [{"id": "n1", "text": "Ask first"}]}})
        self.assertEqual(self.order(changed), ["ash", "elm"])

    def test_avoided_by(self):
        policy = build(("ash", 1), ("elm", 2))
        self.assertEqual(avoided_by(policy, "ash", TIERS, DOMAINS), [])
        changed = self.apply(policy, avoid=[{"route": "ash", "domains": ["review"]}, {"vendor": "ash"}])
        self.assertEqual(avoided_by(changed, "ash", ["fast"], ["review"]), ["a1", "a2"])
        self.assertEqual(avoided_by(changed, "ash", TIERS, DOMAINS), ["a2"])


def orca_length(text):
    """Characters as JSON.stringify of the Orca plugin writes them, in UTF-16 units."""
    size = {'"': 2, "\\": 2, "\b": 2, "\t": 2, "\n": 2, "\f": 2, "\r": 2}
    return sum(size.get(c) or (6 if c < " " or "\ud800" <= c <= "\udfff" else 1 + (c > "\uffff")) for c in text)


def reasons(value):
    """Each field reason in a result."""
    if isinstance(value, dict):
        found = [value["reason"]] if isinstance(value.get("reason"), str) else []
        return found + [text for item in value.values() for text in reasons(item)]
    return [text for item in value for text in reasons(item)] if isinstance(value, list) else []


class CommandTests(CliCase):
    """Each command, the MCP tools and the hook, with one fake quota source."""

    CHOICES = {"schema": 1, "avoid": [{"id": "a1", "vendor": "garden"}, {"id": "a2", "route": "lost"}],
               "pins": [{"id": "p1", "route": "sommelier", "tiers": ["standard"], "effort": "high"}],
               "limits": [{"id": "l1", **limit("bistro", 14)}], "notes": [{"id": "n1", "text": "Ask first"}]}
    FIELD = {"applied": ["p1", "a1", "l1"], "unused": ["a2"], "notes": [{"id": "n1", "text": "Ask first"}]}
    COMMANDS = {"status": [], "leader": ["--current", "chef"],
                "failover": ["--tier", "standard", "--domain", "coding", "--failed", "cook"]}

    def setUp(self):
        super().setUp()
        (self.folder / "modelier").mkdir()
        self.config = self.file({"schema": 1, "policy": str(EXAMPLE), "mode": "block"}, "modelier/config.json")
        self.usage = {"readings": BOTH, "problems": [], "withheld": []}
        for target in (mock.patch.object(cli, "read_usage", return_value=self.usage),
                       mock.patch.object(status, "read_usage", return_value=self.usage),
                       mock.patch.object(hook, "read_usage", return_value=self.usage),
                       mock.patch("time.time", return_value=NOW),
                       mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder))):
            target.start()
            self.addCleanup(target.stop)

    def save(self, data=CHOICES, name="modelier/choices.json"):
        return self.file(data, name)

    def tool(self, name, **args):
        return mcp._call(self.config, name, args)

    def hook(self, command):
        event = {"tool_name": "Bash", "tool_input": {"command": command}}
        result = hook.run(io.StringIO(json.dumps(event)), None, cli._metered_pools)
        if result is None:
            return None
        output = result["hookSpecificOutput"]
        return output.get("permissionDecisionReason") or output["additionalContext"]

    def start(self, agent, model, task="standard/coding ", effort=""):
        task = task and f"MODELIER_TASK={task}"
        return self.hook(f"{task} tool orchestration worker-start --agent {agent} --model {model}{effort}")

    def test_no_file_gives_the_same_bytes(self):
        policy = load_policy(EXAMPLE)
        for command, options in self.COMMANDS.items():
            for form in ([], ["--json"]):
                answer = self.main(command, *options, *form)
                if command == "status" and form:
                    data = json.loads(answer[1])
                    self.assertEqual(data["rules"]["mode"], "block")
                    data["rules"]["mode"] = None
                    answer = (answer[0], json.dumps(data) + "\n", answer[2])
                self.assertEqual(answer, self.main(command, "--policy", str(EXAMPLE), *options, *form))
                self.assertNotIn("choices", answer[1])
        expected = dict(select_route(policy, "standard", "coding", BOTH, NOW, max_age=1800), usage_problems=[])
        self.assertEqual(self.route("--json"), (0, json.dumps(expected) + "\n", ""))
        self.assertEqual(self.tool("route", tier="standard", domain="coding")["structuredContent"], expected)
        expected = dict(select_leader(policy, "chef", BOTH, NOW, max_age=1800), usage_problems=[])
        self.assertEqual(self.main("leader", "--current", "chef", "--json")[1], json.dumps(expected) + "\n")

    def test_one_policy_gives_three_primary_routes_across_commands(self):
        def change(data):
            data["cells"]["standard"]["coding"][0]["rank"] = 40
            del data["order"]

        self.file({"schema": 1, "policy": self.policy(change)}, "modelier/config.json")
        self.usage["readings"] = [reading("bistro", 70), reading("cellar", 0)]
        task = ["--tier", "standard", "--domain", "coding"]
        self.save({"schema": 1})
        default = self.main("route", *task, "--json")
        leader = self.main("leader", "--json")
        for priority, expected in (("performance", "cook"), ("balance", "sommelier"), ("saving", "gardener")):
            with self.subTest(priority=priority):
                self.assertEqual(self.main("choices", "priority", priority)[0], 0)
                route = self.main("route", *task, "--json")
                if priority == "balance":
                    self.assertEqual(route, default)
                primary = json.loads(route[1])["primary"]
                self.assertEqual(primary["route"], expected)
                self.assertEqual(self.main("leader", "--json"), leader)
                failover = self.main("failover", *task, "--failed", "grocer", "--json")
                self.assertEqual(json.loads(failover[1])["primary"], primary)
                for name, args in (("route", {}), ("failover", {"failed": "grocer"})):
                    tool = self.tool(name, tier="standard", domain="coding", **args)
                    self.assertEqual(tool["structuredContent"]["primary"], primary)
                for status_result in (json.loads(self.main("status", "--json")[1]),
                                      self.tool("status")["structuredContent"]):
                    cell = next(row for row in status_result["cells"]
                                if (row["tier"], row["domain"]) == ("standard", "coding"))
                    self.assertEqual(cell["primary"], primary)
                warning = self.start("garden-cli", "garden-sprout")
                if expected == "gardener":
                    self.assertIsNone(warning)
                else:
                    self.assertIn(f"model {primary['model']}", warning)

    def test_the_configuration_gives_the_choices(self):
        before = {command: json.loads(self.main(command, *options, "--json")[1])
                  for command, options in self.COMMANDS.items()}
        self.save()
        for command, options in self.COMMANDS.items():
            with self.subTest(command=command):
                code, out, err = self.main(command, *options, "--json")
                result = json.loads(out)
                self.assertEqual((code, err, list(result)), (0, "", [*before[command], "choices"]))
                field = dict(self.FIELD, applied=["l1"]) if command == "leader" else self.FIELD
                self.assertEqual(result["choices"], field)
                text = self.main(command, *options)[1].splitlines()
                self.assertEqual(text[-2:], [f"choices: applied {', '.join(field['applied'])}; unused a2",
                                             "note: n1: Ask first"])
                # A direct policy never gets the choices or hook mode of this computer.
                if command == "status":
                    before[command]["rules"]["mode"] = None
                self.assertEqual(json.loads(self.main(command, "--policy", str(EXAMPLE), *options, "--json")[1]),
                                 before[command])
        self.assertNotIn("choices", self.route("--json")[1])

    def test_direct_choices(self):
        path = self.save(name="mine.json")
        for command, options in {**self.COMMANDS, "route": ["--tier", "standard", "--domain", "coding"]}.items():
            with self.subTest(command=command):
                code, out, err = self.main(command, "--policy", str(EXAMPLE), "--choices", path, *options, "--json")
                self.assertEqual((code, err, json.loads(out)["choices"]["unused"]), (0, "", ["a2"]))
                self.assert_error(self.main(command, "--policy", str(EXAMPLE), "--choices", MARKER, *options),
                                  "hoices")
                if command != "route":
                    self.assert_error(self.main(command, "--choices", path, *options), "--choices: is valid only")
        result = json.loads(self.route("--choices", path, "--json")[1])
        self.assertEqual((result["primary"]["route"], result["primary"]["effort"], result["alternatives"]),
                         ("sommelier", "high", []))
        self.assertEqual([(item["route"], item["reason"]) for item in result["rejected"]], [("cook", "pool_RED")])
        code, out, err = self.route("--choices", self.file({"schema": 1, "pins": 1}, "bad.json"))
        self.assertEqual((code, out, err), (2, "", "modelier: error: choices.pins: must be a list\n"))
        self.assertEqual(self.route("--choices", self.file({"schema": 1}, "e.json"))[1].splitlines()[-1],
                         "choices: applied none")

    def test_a_different_path_in_the_configuration(self):
        self.save()
        self.save({"schema": 1, "notes": [{"id": "other", "text": "Other"}]}, "other.json")
        for path in ("../other.json", str(self.folder / "other.json")):
            self.file({"schema": 1, "policy": str(EXAMPLE), "choices": path}, "modelier/config.json")
            self.assertEqual(json.loads(self.main("status", "--json")[1])["choices"]["notes"][0]["id"], "other")
        # A named file must exist. If not, a wrong path would hide each avoid.
        for path, text in ((MARKER, "Check that the choices file"), ("", "configuration"), (1, "configuration"),
                           (None, "configuration")):
            self.file({"schema": 1, "policy": str(EXAMPLE), "choices": path}, "modelier/config.json")
            self.assert_error(self.main("status"), text)

    def test_a_bad_file_stops_each_command(self):
        for data in ("{", {"schema": 1, MARKER: 1}, {"schema": 1, "avoid": [{"id": "a", "vendor": ""}]}):
            self.save(data)
            for command, options in self.COMMANDS.items():
                self.assert_error(self.main(command, *options), "Check that the choices file")
            for name, args in (("status", {}), ("leader", {}), ("route", {"tier": "fast", "domain": "coding"}),
                               ("failover", {"tier": "fast", "domain": "coding", "failed": "cook"})):
                reply = self.tool(name, **args)
                self.assertTrue(reply["isError"])
                self.assertIn("choices file", reply["content"][0]["text"])
                self.assertNotIn(MARKER, str(reply))
            self.assertEqual(self.start("garden-cli", "garden-sprout"),
                             "modelier: not checked: cannot process choices")

    def test_mcp_tools(self):
        self.save()
        task = {"tier": "standard", "domain": "coding"}
        for name, args in (("status", {}), ("route", task), ("failover", dict(task, failed="cook"))):
            result = self.tool(name, **args)["structuredContent"]
            self.assertEqual(result["choices"], self.FIELD)
        self.assertEqual(self.tool("route", **task)["structuredContent"]["primary"]["route"], "sommelier")
        self.assertEqual(self.tool("leader")["structuredContent"]["next"]["route"], "sommelier")
        self.save({"schema": 1, "avoid": [{"id": f"a{i}", "vendor": vendor}
                                          for i, vendor in enumerate(("bistro", "cellar", "market"))]})
        result = self.tool("leader")["structuredContent"]
        self.assertEqual((result["next"], result["choices"]["applied"]), (None, ["a0", "a1", "a2"]))
        self.assertEqual(self.main("leader")[0], 3)

    def test_an_avoided_current_leader(self):
        """The same limits and windows for leader, the MCP tool and the data of the panel."""
        self.usage["readings"] = [*BOTH[1:], reading("bistro", 81, "5h", observed_ts=NOW - 60),
                                  reading("bistro", 10, observed_ts=NOW - 60)]

        def results():
            with mock.patch.object(cli, "read_usage", return_value=self.usage) as direct, \
                    mock.patch.object(status, "read_usage", return_value=self.usage) as tool:
                leader = json.loads(self.main("leader", "--current", "chef", "--json")[1])
                answers = [leader, self.tool("leader", current="chef")["structuredContent"]]
                windows = [read.call_args[1]["required_windows"] for read in (direct, tool)]
                shown = json.loads(self.main("status", "--json")[1])["pools"]
                # The panel runs status and leader, and it does not know the current leader.
                panel = json.loads(self.main("leader", "--json")[1])
            return answers, windows, {pool["pool"]: pool for pool in shown}["bistro"], panel

        before = results()
        self.assertEqual(before[0][0]["current"]["action"], "handoff")
        self.save({"schema": 1, "avoid": [{"id": "a", "route": "chef"}]})
        answers, windows, pool, panel = results()
        self.assertEqual((windows, pool), before[1:3])
        self.assertEqual(windows[0]["bistro"], ["5h", "weekly"])
        for result in answers:
            self.assertEqual(result["current"]["action"], "handoff")
            self.assertIn("bistro 5h 81% is at or above stop_from 80%; avoided by choice a",
                          result["current"]["reason"])
        for result in (*answers, panel):
            self.assertNotIn("chef", [item["route"] for item in [result["next"], *result["alternatives"]]])
            self.assertEqual(result["choices"]["applied"], ["a"])

    def assert_short(self, result):
        """Orca refuses a complete result if one text is too long."""
        for text in reasons(result):
            self.assertLessEqual(orca_length(text), 256, text)

    def test_many_limits_give_short_reasons(self):
        limits = [{"id": f"l{i}", **limit("bistro", 50, f"window{i}")} for i in range(30)]
        self.save({"schema": 1, "limits": limits})
        self.usage["readings"] = []
        pools = {row["pool"]: row for row in json.loads(self.main("status", "--json")[1])["pools"]}
        text = pools["bistro"]["reason"]
        self.assertTrue(text.startswith("no reading, missing window0, window1, "), text)
        shown = text.count("window") - 1  # the last word is windows
        self.assertTrue(text.endswith(f", {30 - shown} more windows"), text)
        # With readings, the window that stops the pool is the first one.
        for name in ("window", "window with a long name of many letters and digits "):
            self.save({"schema": 1, "limits": [dict(item, window=f"{name}{i}") for i, item in enumerate(limits)]})
            for known in (30, 20):
                self.usage["readings"] = [reading("bistro", 90 if i == 17 else 5, f"{name}{i}", observed_ts=NOW - 60)
                                          for i in range(known)]
                result = json.loads(self.main("status", "--json")[1])
                text = {row["pool"]: row for row in result["pools"]}["bistro"]["reason"]
                self.assertTrue(text.startswith(f"{name}17 90% RED by limit 50%, "), text)
                self.assertRegex(text, r", [0-9]+ more windows")
                self.assertEqual("missing" in text, known == 20)
                self.assert_short(result)

    def test_each_result_has_short_reasons(self):
        long = 'quote " \\ \U0001f600 ' * 4

        def more(data):
            pools, routes = data["settings"]["pools"], data["routes"]
            pools.update({f"{long}{i}": {} for i in range(3)})
            pools["bistro"]["vetoed_by"] = "cellar"
            routes["chef"]["extra_pools"] = [f"{long}{i}" for i in range(3)]
            data["cells"]["standard"]["coding"].append({"route": "chef", "rank": 1})
            data["leaders"][0]["stop_from"] = {f"window{i}": 40 for i in range(9)}

        path = self.policy(more)
        self.file({"schema": 1, "policy": path}, "modelier/config.json")
        pools = ["bistro", "cellar", *(f"{long}{i}" for i in range(3))]
        lists = {"limits": [{"id": f"l{i}", **limit(pools[i % 5], 50, f"window{i // 5}")} for i in range(50)],
                 "avoid": [{"id": f"{'a' * 60}{i}", "route": "chef", "note": str(i)} for i in range(50)]}
        task = ["--tier", "standard", "--domain", "coding"]
        for name, used in itertools.product((("limits",), ("limits", "avoid")), (5, 90, None)):
            self.usage["readings"] = [] if used is None else [
                reading(pool, used, f"window{i}", observed_ts=NOW - 60) for pool in pools for i in range(10)]
            choices_file = self.save({"schema": 1, **{key: lists[key] for key in name}})
            with self.subTest(name=name, used=used):
                for arguments in (["status"], ["leader", "--current", "chef"], ["leader"],
                                  ["failover", *task, "--failed", "chef"],
                                  ["route", *task, "--policy", path, "--choices", choices_file]):
                    result = json.loads(self.main(*arguments, "--json")[1])
                    self.assertTrue(reasons(result))
                    self.assert_short(result)
                for tool, args in (("status", {}), ("leader", {"current": "chef"}),
                                   ("route", {"tier": "standard", "domain": "coding"}),
                                   ("failover", {"tier": "standard", "domain": "coding", "failed": "chef"})):
                    self.assert_short(self.tool(tool, **args)["structuredContent"])
                current = json.loads(self.main("leader", "--current", "chef", "--json")[1])["current"]
                self.assertEqual("avoided by 50 choices" in current["reason"], "avoid" in name)

    def test_mcp_instructions(self):
        request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "orchard", "version": "1"}}}
        reply = mcp._Session(self.config).reply(json.dumps(request).encode())
        self.assertIn("If a result has choices.notes, read and obey them.", reply["result"]["instructions"])

    def test_status_shows_the_cells_of_the_choices(self):
        self.save({"schema": 1, "avoid": [{"id": "a1", "vendor": "garden", "tiers": ["fast"], "domains": ["coding"]}]})
        result = json.loads(self.main("status", "--json")[1])
        rows = {(cell["tier"], cell["domain"]): cell for cell in result["cells"]}
        self.assertEqual(list(rows), [("trivial", "*"), ("fast", "*"), ("fast", "coding"), ("standard", "*"),
                                      ("standard", "coding"), ("frontier", "*")])
        self.assertEqual(rows["fast", "*"]["primary"]["route"], "gardener")
        self.assertEqual(rows["fast", "coding"]["primary"]["route"], "cook")
        self.assertEqual(result["choices"]["applied"], ["a1"])
        self.save({"schema": 1, "limits": [{"id": "l1", **limit("bistro", 10)}]})
        pools = {pool["pool"]: pool for pool in json.loads(self.main("status", "--json")[1])["pools"]}
        self.assertEqual((pools["bistro"]["grade"], pools["bistro"]["reason"]),
                         ("RED", "weekly 14% RED by limit 10%"))

    def test_hook(self):
        self.assertIsNone(self.start("garden-cli", "garden-sprout"))
        self.save()
        avoided = "modelier: route avoided by the choices of the user"
        self.assertEqual(self.start("garden-cli", "garden-sprout"), avoided)
        self.assertEqual(self.start("garden-cli", "garden-sprout", task=""), avoided)
        self.assertIsNone(self.start("cellar-cli", "cellar-reserve", effort=" --effort high"))
        self.assertIn("use --effort high", self.start("cellar-cli", "cellar-reserve"))
        self.assertIn("pool_RED (weekly 14% RED by limit 14%)",
                      self.start("bistro-cli", "bistro-petit", effort=" --effort high"))
        self.assertIn("pool_RED", self.start("bistro-cli", "bistro-petit", task=""))
        self.assertIn("outside the task cell", self.start("market-cli", "market-basket"))

    def test_hook_without_a_task(self):
        """An avoid for some tasks gives a warning. Only an avoid for all tasks denies the start."""
        command = "tool orchestration worker-start --agent garden-cli --model garden-sprout"
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        avoided = "modelier: route avoided by the choices of the user"
        partial = [{"id": "a1", "vendor": "garden", "tiers": ["fast"]},
                   {"id": "a2", "route": "gardener", "domains": ["review"]},
                   {"id": "a3", "vendor": "bistro", "tiers": ["fast"]}]
        for mode in ("warn", "block"):
            with self.subTest(mode=mode):
                self.file({"schema": 1, "policy": str(EXAMPLE), "mode": mode}, "modelier/config.json")

                def output():
                    return hook.run(io.StringIO(event), None, cli._metered_pools)["hookSpecificOutput"]

                self.save({"schema": 1})
                self.assertNotIn("choices", output()["additionalContext"])
                self.save({"schema": 1, "avoid": partial})
                result = output()
                self.assertNotIn("permissionDecision", result)
                self.assertIn("the choices of the user avoid this route for some tasks: a1, a2, "
                              "set MODELIER_TASK to check them", result["additionalContext"])
                self.assertIn("checking quota only", result["additionalContext"])
                # With a task, only the choices for this task count.
                self.assertEqual(self.start("garden-cli", "garden-sprout", task="fast/coding "), avoided)
                self.assertIsNone(self.start("garden-cli", "garden-sprout"))
                self.save({"schema": 1, "avoid": [*partial, {"id": "a4", "pool": "garden"}]})
                result = output()
                self.assertEqual(result.get("permissionDecision"), "deny" if mode == "block" else None)
                self.assertEqual(result.get("permissionDecisionReason", result.get("additionalContext")), avoided)

    def test_hook_combines_the_avoids_of_a_route(self):
        """Avoids that cover all tasks together act as one avoid without a scope."""
        command = "tool orchestration worker-start --agent bistro-cli --model bistro-grand"
        event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})

        def output(items):
            self.save({"schema": 1, "avoid": [{"id": f"a{i}", **item} for i, item in enumerate(items)]})
            return hook.run(io.StringIO(event), None, cli._metered_pools)["hookSpecificOutput"]

        tiers = [{"route": "chef", "tiers": [tier]} for tier in TIERS]
        mixed = [{"vendor": "bistro", "tiers": list(TIERS[:2])},
                 {"route": "chef", "tiers": list(TIERS[2:]), "domains": list(DOMAINS[:6])},
                 {"pool": "bistro", "domains": list(DOMAINS[6:])}]
        for items in (tiers, mixed):
            result = output(items)
            self.assertEqual((result.get("permissionDecision"), result.get("permissionDecisionReason")),
                             ("deny", "modelier: route avoided by the choices of the user"))
            for index in range(len(items)):  # one free task is sufficient for a warning
                result = output(items[:index] + items[index + 1:])
                self.assertNotIn("permissionDecision", result)
                self.assertIn("avoid this route for some tasks", result["additionalContext"])
        result = output([dict(mixed[1], domains=[domain], note=str(i)) for i in range(5) for domain in DOMAINS[:10]])
        text = result["additionalContext"].partition("; set MODELIER_TASK=")[0]
        self.assertLessEqual(orca_length(text), 256)
        self.assertRegex(text, r"some tasks: a0, a1, .*, [0-9]+ more, set MODELIER_TASK to check them$")
