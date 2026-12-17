"""Fog Mode replay engine.

Steps through a labelled replay scenario and, at each step, decides whether the
connection is SAFE, AT_RISK or UNKNOWN using the fog-mode-v5.1 decision core.
Each step gives two outputs:

* ``decision``: the exact five-field payload Dot's recorder accepts.
* ``evidence``: the inputs and numbers behind the decision, kept apart so the
  recorder contract stays unchanged.

The actual outcome (for example the real arrival time) lives only in the
fixture's ``scoring`` section and is read by :func:`score`, never by
:func:`decide`. No network calls are made anywhere in this package.
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone

from . import v51_core as core

IST = timezone(timedelta(hours=5, minutes=30))
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
UI_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
UI_DATA = os.path.join(UI_DIR, "replay-data.json")

# An inbound update older than this cannot be trusted. Exactly 15 minutes old is
# still fresh; one second more is stale.
STALE_AFTER_SECONDS = 15 * 60

ALTERNATIVE_LABEL = "Scheduled Alternative"
STATUSES = ("SAFE", "AT_RISK", "UNKNOWN")

# v5.1 core statuses mapped to the three recorder states.
STATUS_MAP = {
    "ON_TRACK": "SAFE",
    "TIGHT": "AT_RISK",
    "AT_RISK": "AT_RISK",
    "HIGH_RISK": "AT_RISK",
    "CANCELLED": "AT_RISK",
    "UNCERTAIN": "UNKNOWN",
    "VERIFY_DEPARTURE": "UNKNOWN",
    "DEPARTED": "UNKNOWN",
}

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def map_status(core_status):
    """Map a v5.1 status to SAFE, AT_RISK or UNKNOWN. Anything unknown is UNKNOWN."""
    return STATUS_MAP.get(core_status, "UNKNOWN")


def scenario_ids():
    return sorted(f[:-5] for f in os.listdir(FIXTURES) if f.endswith(".json"))


def load(scenario_id):
    if not isinstance(scenario_id, str) or not ID_RE.fullmatch(scenario_id):
        raise ValueError("Invalid scenarioId")
    path = os.path.join(FIXTURES, scenario_id + ".json")
    if not os.path.exists(path):
        raise ValueError("Unknown scenario: " + scenario_id)
    with open(path, encoding="utf-8") as f:
        scenario = json.load(f)
    validate(scenario)
    return scenario


def validate(s):
    core.check(ID_RE.fullmatch(s.get("scenarioId", "")), "Invalid scenarioId")
    core.check("not live" in s.get("label", ""), "Scenario must be labelled as not live")
    core.validate_trip(s["trip"])
    seen = set()
    for e in s["events"]:
        core.check(ID_RE.fullmatch(e["id"]) and e["id"] not in seen, "Event ids must be unique")
        seen.add(e["id"])
        core.check(e.get("publication") == "assumed", "Publication times must be marked assumed")
        core.stamp(e["time"])
        core.stamp(e["publishedAt"])
        core.code(e["station"])
        core.check(e["kind"] in ("ETA", "ETD", "ARRIVED", "DEPARTED", "CANCELLED"), "Invalid event kind")
        core.check(e["train"] in (s["trip"]["first"]["number"], s["trip"]["second"]["number"]), "Event for an unknown train")
    steps = set()
    for st in s["steps"]:
        core.check(ID_RE.fullmatch(st["stepId"]) and st["stepId"] not in steps, "Invalid stepId")
        steps.add(st["stepId"])
        core.stamp(st["evaluateAt"])


def clock(t):
    """Unix seconds to a readable IST time, e.g. 07:48."""
    return datetime.fromtimestamp(t, IST).strftime("%H:%M")


def ist(t):
    return datetime.fromtimestamp(t, IST).isoformat()


def visible(events, now):
    """Only events published at or before the evaluation time (no future leakage)."""
    return [e for e in events if core.stamp(e["publishedAt"]) <= now]


def inbound_estimate(s, events):
    """Latest usable estimate of the inbound train at the transfer station.

    Returns (update, source_event) where update is a v5.1-style update at the
    transfer station, or (None, None) when there is nothing usable.
    """
    trip, run = s["trip"], s.get("assumedRun")
    first = trip["first"]["number"]
    station = trip["station"]
    mine = [e for e in events if e["train"] == first]
    if not mine:
        return None, None
    latest = max(mine, key=lambda e: (core.stamp(e["publishedAt"]), core.stamp(e["time"])))
    if latest["station"] == station and latest["kind"] in ("ETA", "ARRIVED", "CANCELLED"):
        update = {k: latest[k] for k in ("station", "kind", "time") if k in latest}
        return {**update, "observedAt": latest["publishedAt"]}, latest
    if (
        run
        and latest["kind"] == "DEPARTED"
        and latest["station"] == run["from"]
        and run["to"] == station
        and run["train"] == first
    ):
        eta = core.stamp(latest["time"]) + 60 * int(run["minutes"])
        update = {"station": station, "kind": "ETA", "time": ist(eta), "observedAt": latest["publishedAt"]}
        return update, latest
    return None, None


def outbound_updates(s, events):
    """Latest update on the connecting train at the transfer station, if any."""
    trip = s["trip"]
    second, station = trip["second"]["number"], trip["station"]
    mine = [
        e for e in events
        if e["train"] == second and e["station"] == station and e["kind"] in ("ETD", "DEPARTED", "CANCELLED")
    ]
    if not mine:
        return None, None
    latest = max(mine, key=lambda e: core.stamp(e["publishedAt"]))
    update = {k: latest[k] for k in ("station", "kind", "time") if k in latest}
    return {**update, "observedAt": latest["publishedAt"]}, latest


def decide(s, step):
    """Evaluate one step. Reads only events published by the step's evaluation time."""
    now = core.stamp(step["evaluateAt"])
    trip = s["trip"]
    names = s.get("names", {})
    first, second = trip["first"]["number"], trip["second"]["number"]
    first_name = f"{first} {names.get(first, '')}".strip()
    second_name = f"{second} {names.get(second, '')}".strip()
    seen = visible(s["events"], now)
    inbound, inbound_src = inbound_estimate(s, seen)
    outbound, outbound_src = outbound_updates(s, seen)

    stops = {}
    if inbound:
        field = "cancel" if inbound["kind"] == "CANCELLED" else "arrival"
        stops.setdefault(core.run(first, trip["first"]["date"]), {}).setdefault(trip["station"], {})[field] = inbound
    if outbound:
        field = "cancel" if outbound["kind"] == "CANCELLED" else "departure"
        stops.setdefault(core.run(second, trip["second"]["date"]), {}).setdefault(trip["station"], {})[field] = outbound

    def read(key):
        return {"stops": stops[key]} if key in stops else None

    result = core.assess(
        {**trip, "alternatives": trip["alternatives"]}, read, now, STALE_AFTER_SECONDS
    )
    inbound_quality = result["first"]["report"]["quality"]
    age = result["first"]["report"]["ageSeconds"]
    arrival = core.stamp(result["first"]["timeUsed"])
    departure = core.stamp(result["second"]["timeUsed"])

    alt = result.get("nextService")
    alternative = None
    if alt:
        alternative = {
            "train": alt["number"],
            "name": names.get(alt["number"]),
            "scheduledDeparture": alt["scheduled"],
            "label": ALTERNATIVE_LABEL,
            "seats": "Not checked",
        }

    if inbound_quality == "MISSING":
        status = "UNKNOWN"
        reason = f"No usable update on {first_name} yet, so the connection can't be judged."
    elif inbound_quality == "STALE" and core.stamp(inbound["time"]) < now and age <= STALE_AFTER_SECONDS:
        status = "UNKNOWN"
        reason = (
            f"The estimated arrival time of {first_name} has passed with no arrival report, "
            "so the connection can't be judged."
        )
    elif inbound_quality == "STALE":
        status = "UNKNOWN"
        reason = (
            f"The latest update on {first_name} is {age // 60} minutes old "
            f"(limit {STALE_AFTER_SECONDS // 60}), so the connection can't be judged."
        )
    else:
        status = map_status(result["status"])
        gap = (departure - arrival) // 60
        if status == "SAFE":
            reason = (
                f"Estimated arrival of {first_name} is {clock(arrival)}, "
                f"{gap} minutes before {second_name} leaves at {clock(departure)}."
            )
        elif status == "AT_RISK":
            if result["status"] == "CANCELLED":
                reason = "A cancellation was reported for this connection."
            elif departure <= arrival:
                reason = (
                    f"Estimated arrival of {first_name} is {clock(arrival)}, "
                    f"after {second_name} leaves at {clock(departure)}, so the connection is at risk."
                )
            else:
                reason = (
                    f"Estimated arrival of {first_name} is {clock(arrival)}, leaving {gap} minutes "
                    f"before {second_name} leaves at {clock(departure)}; the transfer needs up to "
                    f"{trip['walkMax']} minutes, so the connection is at risk."
                )
            if alternative:
                reason += (
                    f" {ALTERNATIVE_LABEL}: {alternative['train']} {alternative['name'] or ''}".rstrip()
                    + f" at {clock(core.stamp(alternative['scheduledDeparture']))}, seats not checked."
                )
        elif result["status"] in ("VERIFY_DEPARTURE", "DEPARTED"):
            reason = (
                f"The departure time of {second_name} has passed, so check its status with the railway."
            )
        else:
            reason = (
                f"There isn't enough current information on {second_name} to judge the connection."
            )

    decision = {
        "mode": "replay",
        "scenarioId": s["scenarioId"],
        "stepId": step["stepId"],
        "status": status,
        "reason": reason[:512],
    }
    evidence = {
        "label": s["label"],
        "evaluatedAt": ist(now),
        "coreStatus": result["status"],
        "inputEventIds": sorted(e["id"] for e in (inbound_src, outbound_src) if e),
        "publicationTime": "assumed",
        "freshness": inbound_quality,
        "inboundAgeMinutes": None if age is None else age // 60,
        "staleAfterMinutes": STALE_AFTER_SECONDS // 60,
        "estimatedArrival": ist(arrival) if inbound_quality not in ("MISSING",) else None,
        "connectingDeparture": ist(departure),
        "transferMinutes": {"min": trip["walkMin"], "max": trip["walkMax"]},
        "safetyMarginMinutes": result["bufferMinutes"],
        "bufferMinutes": result["marginMinutes"],
        "assumedRun": s.get("assumedRun"),
        "alternative": alternative,
    }
    return {"decision": decision, "evidence": evidence}


def replay(scenario_id):
    s = load(scenario_id)
    return [decide(s, step) for step in sorted(s["steps"], key=lambda x: core.stamp(x["evaluateAt"]))]


def score(scenario_id):
    """Compare the replay's decisions with the held-back outcome."""
    s = load(scenario_id)
    steps = replay(scenario_id)
    sc = s.get("scoring")
    out = {"scenarioId": s["scenarioId"], "label": s["label"], "scoring": None}
    if not sc:
        return out
    trip = s["trip"]
    actual = core.stamp(sc["actualArrival"]["time"])
    departure = core.stamp(trip["second"]["scheduled"])
    warn = next((x for x in steps if x["decision"]["status"] == "AT_RISK"), None)
    result = {
        "actualArrival": sc["actualArrival"]["time"],
        "connectingDeparture": trip["second"]["scheduled"],
        "actualArrivalAfterDeparture": actual > departure,
        "firstWarning": None,
    }
    if warn:
        warned = core.stamp(warn["evidence"]["evaluatedAt"])
        est = core.stamp(warn["evidence"]["estimatedArrival"])
        result["firstWarning"] = {
            "stepId": warn["decision"]["stepId"],
            "at": warn["evidence"]["evaluatedAt"],
            "minutesBeforeConnectingDeparture": (departure - warned) // 60,
            "estimatedArrival": warn["evidence"]["estimatedArrival"],
            "estimateErrorMinutes": (actual - est) // 60,
        }
    if sc.get("alternativeDeparted"):
        result["alternativeDeparted"] = {**sc["alternativeDeparted"], "label": ALTERNATIVE_LABEL}
    out["scoring"] = result
    return out


def export(path=UI_DATA):
    """Write every scenario's trip, steps and scoring to one JSON file for the UI."""
    data = []
    for sid in scenario_ids():
        s = load(sid)
        data.append({
            "scenarioId": sid,
            "label": s["label"],
            "source": s["source"],
            "names": s.get("names", {}),
            "trip": s["trip"],
            "steps": replay(sid),
            "score": score(sid)["scoring"],
        })
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"mode": "replay", "scenarios": data}, f, ensure_ascii=False, indent=1)
    return path
