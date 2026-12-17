"""CLI: python -m replay list | run <id> [--evidence] | score <id> | export [path] | serve [--port N]"""
import argparse
import json
import sys

from . import engine


def serve(port):
    import functools
    import http.server

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=engine.UI_DIR)
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Fog Mode replay UI on http://127.0.0.1:{port} (Ctrl+C to stop)")
        httpd.serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m replay", description="Fog Mode labelled replay (not live data)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list scenarios")
    r = sub.add_parser("run", help="print each step's recorder payload as one JSON line")
    r.add_argument("scenario")
    r.add_argument("--evidence", action="store_true", help="print the evidence behind each decision too")
    s = sub.add_parser("score", help="compare decisions with the held-back outcome")
    s.add_argument("scenario")
    x = sub.add_parser("export", help="write every scenario's steps and scoring as JSON for the UI")
    x.add_argument("path", nargs="?", default=engine.UI_DATA)
    v = sub.add_parser("serve", help="export, then serve the UI on 127.0.0.1")
    v.add_argument("--port", type=int, default=8080)
    a = p.parse_args(argv)
    try:
        if a.cmd == "list":
            for sid in engine.scenario_ids():
                print(sid)
        elif a.cmd == "run":
            for step in engine.replay(a.scenario):
                print(json.dumps(step if a.evidence else step["decision"], ensure_ascii=False))
        elif a.cmd == "score":
            print(json.dumps(engine.score(a.scenario), ensure_ascii=False, indent=2))
        elif a.cmd == "export":
            print(engine.export(a.path))
        else:
            engine.export(engine.UI_DATA)
            serve(a.port)
    except ValueError as e:
        print("error: " + str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
