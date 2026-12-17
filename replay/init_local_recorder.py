"""Explicitly create the demo's loopback DynamoDB table; never contacts AWS."""
import os
import sys

from .local_server import local_writer


def main():
    table = os.environ.get("FOG_REPLAY_TABLE")
    writer = local_writer(os.environ.get("FOG_DDB_LOCAL"), table)
    client = writer.keywords["client"]
    try:
        client.create_table(
            TableName=table,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
        )
    except client.exceptions.ResourceInUseException:
        pass
    print(f"DynamoDB Local table ready: {table}")


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(str(exc))
