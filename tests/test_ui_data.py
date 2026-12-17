import json
import os
import re
import tempfile
import unittest

from replay import engine


class UiData(unittest.TestCase):
    def test_export_matches_committed_ui_data(self):
        with tempfile.TemporaryDirectory() as d:
            path = engine.export(os.path.join(d, "data.json"))
            with open(path, encoding="utf-8") as f:
                fresh = json.load(f)
        with open(engine.UI_DATA, encoding="utf-8") as f:
            committed = json.load(f)
        self.assertEqual(fresh, committed, "Run `python3 -m replay export` to refresh ui/replay-data.json")

    def test_ui_data_is_replay_only(self):
        with open(engine.UI_DATA, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        self.assertEqual(data["mode"], "replay")
        self.assertNotRegex(text.lower(), r"\bmissed\b")
        for s in data["scenarios"]:
            self.assertIn("not live", s["label"])
            for st in s["steps"]:
                self.assertNotIn("08:43", json.dumps(st))

    def test_ui_never_fetches_providers(self):
        with open(os.path.join(engine.UI_DIR, "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertEqual(js.count("fetch("), 3)
        self.assertEqual(re.findall(r'fetch\("([^"]+)"', js),
                         ["/api/local-recorder", "/api/local-recorder", "replay-data.json"])
