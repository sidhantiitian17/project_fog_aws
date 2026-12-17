"""Smoke check against a disposable, running DynamoDB Local server."""
import json
import os
import unittest
from uuid import uuid4

import boto3

from infra.replay_sink.handler import lambda_handler, record


@unittest.skipUnless(os.getenv("FOG_DDB_LOCAL"), "set FOG_DDB_LOCAL to a loopback DynamoDB Local URL")
class ReplayStorageSmoke(unittest.TestCase):
    def setUp(self):
        from urllib.parse import urlsplit

        url = urlsplit(os.environ["FOG_DDB_LOCAL"])
        if url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1"):
            raise ValueError("Tests require a loopback HTTP endpoint")
        self.ddb = boto3.client(
            "dynamodb", endpoint_url=url.geturl(), region_name="ap-south-1",
            aws_access_key_id="local", aws_secret_access_key="local",
        )
        self.table = "fog-practice-" + uuid4().hex
        self.ddb.create_table(
            TableName=self.table, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
        )
        self.addCleanup(self.ddb.delete_table, TableName=self.table)
        self.event = dict(mode="replay", scenarioId="ndls-chandigarh", stepId="risk",
                          status="AT_RISK", reason="Synthetic decision output for the AWS smoke check")

    def test_persist_and_read_with_fresh_client(self):
        result = record(self.event, self.ddb, self.table)
        self.assertTrue(result["created"])
        self.assertEqual(result["notification"], "simulated")
        fresh = boto3.client("dynamodb", endpoint_url=self.ddb.meta.endpoint_url,
                             region_name="ap-south-1", aws_access_key_id="local",
                             aws_secret_access_key="local")
        saved = fresh.get_item(TableName=self.table, Key={"pk": {"S": result["id"]}},
                               ConsistentRead=True)["Item"]
        self.assertEqual(json.loads(saved["decision"]["S"]), self.event)

    def test_retry_does_not_duplicate_alert(self):
        one = record(self.event, self.ddb, self.table)
        two = record(self.event, self.ddb, self.table)
        self.assertEqual(one["id"], two["id"])
        self.assertFalse(two["created"])
        self.assertEqual(two["notification"], "none")
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 1)

    def test_live_inputs_and_scheduler_tick_are_inert(self):
        with self.assertRaisesRegex(ValueError, "Only replay"):
            record({**self.event, "mode": "live"}, self.ddb, self.table)
        self.assertEqual(lambda_handler({"mode": "scheduler-disabled"}, None), {"mode": "replay", "polled": False})
        self.assertEqual(self.ddb.scan(TableName=self.table)["Count"], 0)


if __name__ == "__main__":
    unittest.main()
