"""Persist one evaluated replay decision; never fetch train data."""
import hashlib
import json
import os
import re


def record(event, client, table):
    if not isinstance(event, dict):
        raise ValueError("Expected a replay decision object")
    if event.get("mode") != "replay":
        raise ValueError("Only replay decisions are accepted")
    scenario, step, status = (event.get(k) for k in ("scenarioId", "stepId", "status"))
    for value in (scenario, step):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
            raise ValueError("Invalid scenarioId or stepId")
    if status not in ("SAFE", "AT_RISK", "UNKNOWN"):
        raise ValueError("Invalid replay decision status")
    reason = event.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 512:
        raise ValueError("A reason of 1–512 characters is required")
    payload = dict(mode="replay", scenarioId=scenario, stepId=step, status=status, reason=reason)
    # Same decision at the same replay step is idempotent even when the caller retries.
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    key = "REPLAY#" + hashlib.sha256(encoded.encode()).hexdigest()
    notification = "simulated" if status == "AT_RISK" else "none"
    try:
        client.put_item(
            TableName=table,
            Item={"pk": {"S": key}, "decision": {"S": encoded}, "notification": {"S": notification}},
            ConditionExpression="attribute_not_exists(pk)",
        )
    except client.exceptions.ConditionalCheckFailedException:
        return {"id": key, "created": False, "notification": "none", **payload}
    return {"id": key, "created": True, "notification": notification, **payload}


def lambda_handler(event, _context):
    # Reserved infrastructure is inert. A scheduler tick cannot trigger an API call.
    if isinstance(event, dict) and event.get("mode") == "scheduler-disabled":
        return {"mode": "replay", "polled": False}
    import boto3

    return record(event, boto3.client("dynamodb"), os.environ["REPLAY_TABLE"])
