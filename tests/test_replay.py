import copy
import io
import json
import os
import re
import unittest
from contextlib import redirect_stdout, redirect_stderr

from replay import engine
from replay.__main__ import main

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def step(s, at, step_id="probe"):
    return engine.decide(s, {"stepId": step_id, "evaluateAt": at})


class Rules(unittest.TestCase):
    def test_only_one_rule_is_safe(self):
        self.assertEqual([k for k, v in engine.RULES.items() if v == "SAFE"], ["TRANSFER_FITS"])
        self.assertTrue(set(engine.RULES.values()) <= set(engine.STATUSES))

    def test_every_step_names_a_known_rule(self):
        for sid in engine.scenario_ids():
            for out in engine.replay(sid):
                rule = out["evidence"]["rule"]
                self.assertEqual(engine.RULES[rule], out["decision"]["status"])

    def test_no_connecting_update_is_never_safe(self):
        s = copy.deepcopy(engine.load("safe-connection"))
        s["events"] = [e for e in s["events"] if e["train"] != "12011"]
        out = step(s, "2026-12-15T01:30:00+05:30")
        self.assertEqual(out["decision"]["status"], "UNKNOWN")
        self.assertEqual(out["evidence"]["rule"], "DEPARTURE_UNCONFIRMED")


class PayloadContract(unittest.TestCase):
    def test_every_step_matches_recorder_contract(self):
        for sid in engine.scenario_ids():
            for out in engine.replay(sid):
                d = out["decision"]
                self.assertEqual(set(d), {"mode", "scenarioId", "stepId", "status", "reason"})
                self.assertEqual(d["mode"], "replay")
                self.assertIn(d["status"], engine.STATUSES)
                self.assertTrue(ID_RE.fullmatch(d["scenarioId"]))
                self.assertTrue(ID_RE.fullmatch(d["stepId"]))
                self.assertTrue(d["reason"].strip())
                self.assertLessEqual(len(d["reason"]), 512)

    def test_never_says_missed(self):
        for sid in engine.scenario_ids():
            text = json.dumps(engine.replay(sid)) + json.dumps(engine.score(sid))
            self.assertNotRegex(text.lower(), r"\bmissed\b")
        for f in os.listdir(engine.FIXTURES):
            with open(os.path.join(engine.FIXTURES, f), encoding="utf-8") as fh:
                self.assertNotRegex(fh.read().lower(), r"\bmissed\b")

    def test_fixtures_are_labelled_and_offset(self):
        for sid in engine.scenario_ids():
            s = engine.load(sid)
            self.assertIn("not live", s["label"])
            for e in s["events"]:
                self.assertEqual(e["publication"], "assumed")
                self.assertTrue(e["time"].endswith("+05:30"))
                self.assertTrue(e["publishedAt"].endswith("+05:30"))
            for st in s["steps"]:
                self.assertTrue(st["evaluateAt"].endswith("+05:30"))

    def test_rejects_bad_ids_and_unknown_scenarios(self):
        for bad in ("../etc", "", "x" * 65, "has space"):
            with self.assertRaises(ValueError):
                engine.load(bad)
        with self.assertRaises(ValueError):
            engine.load("no-such-scenario")


class NdlsChandigarh(unittest.TestCase):
    def setUp(self):
        self.s = engine.load("ndls-chandigarh")
        self.steps = engine.replay("ndls-chandigarh")

    def test_statuses(self):
        self.assertEqual([x["decision"]["status"] for x in self.steps], ["UNKNOWN", "AT_RISK"])

    def test_warning_before_connecting_departure(self):
        warn = next(x for x in self.steps if x["decision"]["status"] == "AT_RISK")
        self.assertLess(engine.seconds(warn["evidence"]["evaluatedAt"]), engine.seconds("2026-12-15T07:40:00+05:30"))
        self.assertEqual(warn["evidence"]["estimatedArrival"], "2026-12-15T07:46:00+05:30")
        self.assertEqual(warn["evidence"]["inputEventIds"], ["evt-12391-mb-departed"])

    def test_alternative_is_scheduled_not_a_seat(self):
        alt = self.steps[1]["evidence"]["alternative"]
        self.assertEqual(alt["train"], "12925")
        self.assertEqual(alt["label"], "Scheduled Alternative")
        self.assertEqual(alt["seats"], "Not checked")
        self.assertIn("Scheduled Alternative", self.steps[1]["decision"]["reason"])
        self.assertNotRegex(self.steps[1]["decision"]["reason"].lower(), r"confirm")

    def test_actual_arrival_never_reaches_decisions(self):
        without = copy.deepcopy(self.s)
        without["scoring"] = None
        changed = copy.deepcopy(self.s)
        changed["scoring"]["actualArrival"]["time"] = "2026-12-15T05:00:00+05:30"
        for st in self.s["steps"]:
            base = engine.decide(self.s, st)
            self.assertEqual(engine.decide(without, st), base)
            self.assertEqual(engine.decide(changed, st), base)
        self.assertNotIn("08:43", json.dumps(self.steps))

    def test_score(self):
        sc = engine.score("ndls-chandigarh")["scoring"]
        self.assertTrue(sc["actualArrivalAfterDeparture"])
        self.assertEqual(sc["firstWarning"]["minutesBeforeConnectingDeparture"], 195)
        self.assertEqual(sc["firstWarning"]["estimateErrorMinutes"], 57)
        self.assertEqual(sc["alternativeDeparted"]["label"], "Scheduled Alternative")


class FutureLeakage(unittest.TestCase):
    def test_update_published_one_minute_later_does_not_change_decision(self):
        s = engine.load("ndls-chandigarh")
        t = "2026-12-15T04:25:00+05:30"
        before = step(s, t)
        later = copy.deepcopy(s)
        later["events"].append({
            "id": "evt-late-eta", "train": "12391", "station": "NDLS", "kind": "ETA",
            "time": "2026-12-15T05:00:00+05:30", "publishedAt": "2026-12-15T04:26:00+05:30",
            "publication": "assumed",
        })
        self.assertEqual(step(later, t), before)
        # Once its publication time arrives, the update is used.
        after = step(later, "2026-12-15T04:26:00+05:30")
        self.assertNotEqual(after, before)
        self.assertEqual(after["evidence"]["inputEventIds"], ["evt-late-eta"])
        self.assertEqual(after["evidence"]["estimatedArrival"], "2026-12-15T05:00:00+05:30")


class Staleness(unittest.TestCase):
    def setUp(self):
        self.s = engine.load("safe-connection")  # inbound published 01:20

    def test_exactly_at_threshold_is_fresh(self):
        out = step(self.s, "2026-12-15T01:35:00+05:30")
        self.assertEqual(out["evidence"]["freshness"], "FRESH")
        self.assertEqual(out["decision"]["status"], "SAFE")

    def test_one_second_over_threshold_is_unknown(self):
        out = step(self.s, "2026-12-15T01:35:01+05:30")
        self.assertEqual(out["evidence"]["freshness"], "STALE")
        self.assertEqual(out["decision"]["status"], "UNKNOWN")

    def test_stale_fixture_is_unknown_never_safe(self):
        out = engine.replay("stale-feed")
        self.assertEqual([x["decision"]["status"] for x in out], ["UNKNOWN"])
        self.assertIn("40 minutes old", out[0]["decision"]["reason"])

    def test_no_data_is_unknown(self):
        s = copy.deepcopy(self.s)
        s["events"] = []
        self.assertEqual(step(s, "2026-12-15T01:30:00+05:30")["decision"]["status"], "UNKNOWN")

    def test_safe_fixture(self):
        self.assertEqual([x["decision"]["status"] for x in engine.replay("safe-connection")], ["SAFE"])


class EdgeCases(unittest.TestCase):
    def setUp(self):
        self.s = engine.load("ndls-chandigarh")

    def add(self, **e):
        s = copy.deepcopy(self.s)
        s["events"].append({"publication": "assumed", **e})
        return s

    def test_passed_eta_without_arrival_is_unknown(self):
        s = self.add(id="evt-eta", train="12391", station="NDLS", kind="ETA",
                     time="2026-12-15T05:00:00+05:30", publishedAt="2026-12-15T04:58:00+05:30")
        out = step(s, "2026-12-15T05:05:00+05:30")
        self.assertEqual(out["decision"]["status"], "UNKNOWN")
        self.assertIn("has passed with no arrival report", out["decision"]["reason"])

    def test_inbound_cancellation_is_at_risk(self):
        s = self.add(id="evt-cancel", train="12391", station="NDLS", kind="CANCELLED",
                     time="2026-12-15T04:30:00+05:30", publishedAt="2026-12-15T04:30:00+05:30")
        out = step(s, "2026-12-15T04:31:00+05:30")
        self.assertEqual(out["decision"]["status"], "AT_RISK")

    def test_connection_departed_is_unknown_not_safe(self):
        s = self.add(id="evt-dep", train="12011", station="NDLS", kind="DEPARTED",
                     time="2026-12-15T07:40:00+05:30", publishedAt="2026-12-15T07:41:00+05:30")
        s = copy.deepcopy(s)
        s["events"].append({"id": "evt-arr", "train": "12391", "station": "NDLS", "kind": "ARRIVED",
                            "time": "2026-12-15T07:42:00+05:30", "publishedAt": "2026-12-15T07:42:00+05:30",
                            "publication": "assumed"})
        out = step(s, "2026-12-15T07:43:00+05:30")
        self.assertEqual(out["decision"]["status"], "UNKNOWN")
        self.assertIn("departure time of 12011", out["decision"]["reason"])

    def test_bad_fixture_is_rejected(self):
        for bad in ({"kind": "TELEPORT"}, {"train": "99999"}, {"publication": "verified"}):
            s = copy.deepcopy(self.s)
            s["events"][0].update(bad)
            with self.assertRaises(ValueError):
                engine.validate(s)


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_run_prints_one_payload_per_line(self):
        code, out, _ = self.run_cli("run", "ndls-chandigarh")
        self.assertEqual(code, 0)
        lines = [json.loads(x) for x in out.strip().splitlines()]
        self.assertEqual([x["stepId"] for x in lines], ["step-001", "step-002"])

    def test_list_and_score(self):
        code, out, _ = self.run_cli("list")
        self.assertEqual(out.split(), ["ndls-chandigarh", "safe-connection", "stale-feed"])
        code, out, _ = self.run_cli("score", "ndls-chandigarh")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["scoring"]["actualArrivalAfterDeparture"])

    def test_unknown_scenario(self):
        code, _, err = self.run_cli("run", "nope")
        self.assertEqual(code, 2)
        self.assertIn("Unknown scenario", err)


if __name__ == "__main__":
    unittest.main()
