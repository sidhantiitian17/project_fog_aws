"""End to end: every replay step goes into Dot's real recorder.

Set FOG_RECORDER_PATH to the folder that holds replay_sink/handler.py (Dot's
infra/ folder). By default the repo's own infra/ is used once Dot's branch is
merged. A fake DynamoDB client stands in for the table; no AWS is used.
"""
import importlib.util
import os
import unittest

from replay import engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(os.environ.get("FOG_RECORDER_PATH", os.path.join(ROOT, "infra")), "replay_sink", "handler.py")


def load_record():
    spec = importlib.util.spec_from_file_location("dot_recorder_handler", RECORDER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.record


class ConditionalCheckFailedException(Exception):
    pass


class FakeDynamo:
    """Honours ConditionExpression="attribute_not_exists(pk)" like DynamoDB."""

    class exceptions:
        ConditionalCheckFailedException = ConditionalCheckFailedException

    def __init__(self):
        self.items = {}

    def put_item(self, TableName, Item, ConditionExpression=None):
        key = (TableName, Item["pk"]["S"])
        if ConditionExpression == "attribute_not_exists(pk)" and key in self.items:
            raise ConditionalCheckFailedException()
        if ConditionExpression not in (None, "attribute_not_exists(pk)"):
            raise AssertionError("unexpected condition " + ConditionExpression)
        self.items[key] = Item


@unittest.skipUnless(os.path.exists(RECORDER), "Dot's recorder not found; set FOG_RECORDER_PATH")
class RecorderEndToEnd(unittest.TestCase):
    def setUp(self):
        self.record = load_record()
        self.db = FakeDynamo()

    def test_every_step_is_accepted(self):
        count = 0
        for sid in engine.scenario_ids():
            for out in engine.replay(sid):
                res = self.record(out["decision"], self.db, "replay-test")
                self.assertTrue(res["created"])
                self.assertEqual(res["status"], out["decision"]["status"])
                count += 1
        self.assertEqual(len(self.db.items), count)

    def test_at_risk_step_twice_stores_one_item_and_one_marker(self):
        at_risk = engine.replay("ndls-chandigarh")[1]["decision"]
        self.assertEqual(at_risk["status"], "AT_RISK")
        first = self.record(at_risk, self.db, "replay-test")
        second = self.record(dict(at_risk), self.db, "replay-test")
        self.assertEqual((first["created"], first["notification"]), (True, "simulated"))
        self.assertEqual((second["created"], second["notification"]), (False, "none"))
        self.assertEqual(len(self.db.items), 1)
        item = next(iter(self.db.items.values()))
        self.assertEqual(item["notification"]["S"], "simulated")

    def test_unknown_and_safe_get_no_marker(self):
        for sid, i in (("stale-feed", 0), ("safe-connection", 0)):
            d = engine.replay(sid)[i]["decision"]
            self.assertEqual(self.record(d, self.db, "replay-test")["notification"], "none")


if __name__ == "__main__":
    unittest.main()
