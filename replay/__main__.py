"""CLI: python -m replay list | run <scenarioId> [--evidence] | score <scenarioId>"""
import argparse
import json
import sys

from . import engine


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m replay", description="Fog Mode labelled replay (not live data)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list scenarios")
    r = sub.add_parser("run", help="print each step's recorder payload as one JSON line")
    r.add_argument("scenario")
    r.add_argument("--evidence", action="store_true", help="print the evidence behind each decision too")
    s = sub.add_parser("score", help="compare decisions with the held-back outcome")
    s.add_argument("scenario")
    a = p.parse_args(argv)
    try:
        if a.cmd == "list":
            for sid in engine.scenario_ids():
                print(sid)
        elif a.cmd == "run":
            for step in engine.replay(a.scenario):
                print(json.dumps(step if a.evidence else step["decision"], ensure_ascii=False))
        else:
            print(json.dumps(engine.score(a.scenario), ensure_ascii=False, indent=2))
    except ValueError as e:
        print("error: " + str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
