"""Recorder acceptance checks against the same disposable DynamoDB Local setup."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from botocore.exceptions import EndpointConnectionError, ReadTimeoutError

from infra.replay_sink.handler import record
from test_local_dynamo import ReplayStorageSmoke as _Fixture


class RecorderAcceptance(_Fixture):
    # Inherit the setup, not a second execution of the original smoke tests.
    test_persist_and_read_with_fresh_client = None
    test_retry_does_not_duplicate_alert = None
    test_live_inputs_and_scheduler_tick_are_inert = None

    def _saved(self, key):
        item = self.ddb.get_item(TableName=self.table, Key={"pk": {"S": key}},
                                 ConsistentRead=True)["Item"]
        return json.loads(item["decision"]["S"])

    def test_changed_status_and_reason_preserve_all_evidence(self):
        original = record(self.event, self.ddb, self.table)
        corrected = {**self.event, "reason": "Corrected transfer buffer explanation"}
        revised = {**corrected, "status": "UNKNOWN"}
        for event in [corrected, revised]:
            stored = record(event, self.ddb, self.table)
            self.assertTrue(stored["created"])
            self.assertEqual(self._saved(stored["id"]), event)
            self.assertEqual(stored["notification"], "simulated" if event["status"] == "AT_RISK" else "none")
            retry = record(event, self.ddb, self.table)
            self.assertFalse(retry["created"])
            self.assertEqual(retry["notification"], "none")
        self.assertEqual(self._saved(original["id"]), self.event)
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 3)

    def test_out_of_order_steps_preserve_evidence_without_a_latest_claim(self):
        later = {**self.event, "stepId": "step-002", "status": "UNKNOWN"}
        earlier = {**self.event, "stepId": "step-001"}
        later_result = record(later, self.ddb, self.table)
        earlier_result = record(earlier, self.ddb, self.table)
        self.assertEqual(self._saved(later_result["id"]), later)
        self.assertEqual(self._saved(earlier_result["id"]), earlier)
        self.assertEqual(record(later, self.ddb, self.table)["notification"], "none")

    def test_concurrent_exact_retries_make_one_record_and_marker(self):
        start = Barrier(8, timeout=10)

        def write(_):
            start.wait()
            return record(self.event, self.ddb, self.table)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(write, range(8)))
        self.assertEqual(len({r["id"] for r in results}), 1)
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(sum(r["notification"] == "simulated" for r in results), 1)
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 1)

    def test_failure_before_write_surfaces_and_exact_retry_can_succeed(self):
        class Down:
            exceptions = self.ddb.exceptions

            def put_item(self, **_):
                raise EndpointConnectionError(endpoint_url="http://127.0.0.1")

        with self.assertRaises(EndpointConnectionError):
            record(self.event, Down(), self.table)
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 0)
        result = record(self.event, self.ddb, self.table)
        self.assertTrue(result["created"])
        self.assertEqual(self._saved(result["id"]), self.event)

    def test_lost_response_after_commit_retries_without_duplicate(self):
        class LostResponse:
            exceptions = self.ddb.exceptions

            def put_item(_, **kwargs):
                self.ddb.put_item(**kwargs)
                raise ReadTimeoutError(endpoint_url="http://127.0.0.1")

        with self.assertRaises(ReadTimeoutError):
            record(self.event, LostResponse(), self.table)
        result = record(self.event, self.ddb, self.table)
        self.assertFalse(result["created"])
        self.assertEqual(result["notification"], "none")
        self.assertEqual(self._saved(result["id"]), self.event)
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 1)

    def test_invalid_state_or_missing_reason_never_persists(self):
        for overrides in [{"status": "MISSED"}, {"reason": ""}, {"stepId": None}]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                record({**self.event, **overrides}, self.ddb, self.table)
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 0)


# unittest otherwise discovers the imported class a second time in this module.
del _Fixture
