# Fog Mode replay infrastructure

This slice records decision output from the replay engine. It does not calculate
connection risk or consume external data. The smoke fixture is synthetic and
does not prove the 12391→12011 historical replay.

Send the recorder a JSON object:
```json
{"mode":"replay","scenarioId":"ndls-chandigarh","stepId":"risk","status":"AT_RISK","reason":"The estimated arrival is after the connecting departure."}
```
Status is `SAFE`, `AT_RISK`, or `UNKNOWN`. HTTP/UI or a replay job can call
the Python adapter directly with a DynamoDB client or invoke its Lambda handler.
An exact decision replay is persisted once. The notification marker is explicitly
simulated and sends no email.

With [DynamoDB Local](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/DynamoDBLocal.DownloadingAndRunning.html)
running in-memory at loopback port 8000 and Python 3.12 with boto3 installed:

```sh
FOG_DDB_LOCAL=http://127.0.0.1:8000 python -m unittest discover -s infra/tests -v
```

The tests create and delete uniquely named tables against the loopback instance.
No AWS credentials or real records are required.

## AWS deployment gate

SAM template includes the DynamoDB table, private Lambda, SNS topic without
subscriptions and a disabled EventBridge Scheduler schedule. It contains no key,
and neither the handler nor the template polls RailRadar. A scheduler tick is inert.
SNS delivery, SSM and the zero-spend AWS Budget are intentionally not provisioned
or verified by the local run. Do not claim cloud deployment or email delivery yet.

Only after confirming an authorized AWS **Free plan** account, review the SAM
change set for `ap-south-1`, confirm that all requested actions are available,
and configure the zero-spend budget before deployment. Do not upgrade the
account or add a payment method. Keep any later provider secret in Standard SSM
SecureString, not in SAM parameters or this repository. Leave real polling off
until the provider grants written permission.
