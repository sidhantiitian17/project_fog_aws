"""Loopback-only browser bridge to DynamoDB Local. No cloud client or polling."""
import functools
import http.server
import json
import os
import re
from urllib.parse import urlsplit

from . import engine

ROUTE = "/api/local-recorder"
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
TABLE = re.compile(r"[A-Za-z0-9_.-]{3,255}")


def local_writer(endpoint, table):
    if not endpoint or not table or not TABLE.fullmatch(table):
        raise ValueError("Set FOG_DDB_LOCAL and a valid FOG_REPLAY_TABLE together.")
    url = urlsplit(endpoint)
    if (url.scheme != "http" or url.hostname != "127.0.0.1"
            or not url.port or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("FOG_DDB_LOCAL must be http://127.0.0.1:<port>.")
    import boto3
    from botocore.config import Config
    from infra.replay_sink.handler import record

    client = boto3.client("dynamodb", endpoint_url=endpoint, region_name="ap-south-1",
                          aws_access_key_id="local", aws_secret_access_key="local",
                          config=Config(connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1}))
    return functools.partial(record, client=client, table=table)


def make_server(port, *, writer=None):
    if writer is None:
        local_url = os.getenv("FOG_DDB_LOCAL")
        table = os.getenv("FOG_REPLAY_TABLE")
        if local_url or table:
            writer = local_writer(local_url, table)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=engine.UI_DIR, **kwargs)

        def json_reply(self, status, data):
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == ROUTE:
                self.json_reply(200, {"enabled": writer is not None})
            else:
                super().do_GET()

        def do_POST(self):
            if self.path != ROUTE:
                return self.json_reply(404, {"error": "Not found."})
            host = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host:
                return self.json_reply(403, {"error": "Use the same local replay page."})
            if writer is None:
                return self.json_reply(503, {"error": "Local recorder is not configured."})
            if self.headers.get_content_type() != "application/json":
                return self.json_reply(415, {"error": "Expected JSON."})
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 1 <= size <= 1024:
                    raise ValueError()
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict) or set(body) != {"scenarioId", "stepId"}:
                    raise ValueError()
                if any(not isinstance(v, str) or not ID.fullmatch(v) for v in body.values()):
                    raise ValueError()
            except (ValueError, UnicodeDecodeError):
                return self.json_reply(400, {"error": "Send a valid scenarioId and stepId."})
            try:
                decision = next(s["decision"] for s in engine.replay(body["scenarioId"])
                                if s["decision"]["stepId"] == body["stepId"])
            except (ValueError, StopIteration):
                return self.json_reply(404, {"error": "Replay step not found."})
            try:
                result = writer(decision)
            except Exception as exc:
                self.log_error("Local persistence failed: %s", type(exc).__name__)
                return self.json_reply(503, {"error": "Local storage did not confirm the save. Retry this step."})
            self.json_reply(201 if result["created"] else 200, result)

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
