import http.client
import json
import threading
import unittest

from replay.local_server import ROUTE, local_writer, make_server


class RecorderHttp(unittest.TestCase):
    def setUp(self):
        self.seen = []
        self.fail = False

        def writer(decision):
            if self.fail:
                raise OSError("test storage failure")
            created = decision not in self.seen
            self.seen.append(decision)
            return {**decision, "created": created, "notification": "simulated" if created else "none"}

        self.server = make_server(0, writer=writer)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.host = f"127.0.0.1:{self.server.server_port}"

    def close_server(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def request(self, data, *, origin=None, content_type="application/json"):
        conn = http.client.HTTPConnection(self.host, timeout=3)
        try:
            conn.request("POST", ROUTE, json.dumps(data), {
                "Origin": origin or "http://" + self.host, "Content-Type": content_type,
            })
            response = conn.getresponse()
            return response.status, json.load(response)
        finally:
            conn.close()

    def test_canonical_step_and_retry(self):
        step = {"scenarioId": "ndls-chandigarh", "stepId": "step-002"}
        status, created = self.request(step)
        self.assertEqual(status, 201)
        self.assertEqual(created["status"], "AT_RISK")
        self.assertEqual(self.seen[0]["status"], "AT_RISK")
        status, duplicate = self.request(step)
        self.assertEqual(status, 200)
        self.assertFalse(duplicate["created"])

    def test_client_cannot_supply_decision_or_cross_origin(self):
        step = {"scenarioId": "ndls-chandigarh", "stepId": "step-002"}
        self.assertEqual(self.request({**step, "status": "SAFE"})[0], 400)
        self.assertEqual(self.request(step, origin="https://example.com")[0], 403)
        self.assertEqual(self.request(step, content_type="text/plain")[0], 415)
        self.assertEqual(self.request({**step, "stepId": "step-999"})[0], 404)
        self.assertEqual(self.seen, [])

    def test_storage_error_does_not_report_success(self):
        self.fail = True
        status, result = self.request({"scenarioId": "ndls-chandigarh", "stepId": "step-002"})
        self.assertEqual(status, 503)
        self.assertNotIn("created", result)
        self.assertEqual(self.seen, [])

    def test_cloud_endpoint_is_rejected(self):
        with self.assertRaises(ValueError):
            local_writer("https://dynamodb.ap-south-1.amazonaws.com", "fog-demo")
