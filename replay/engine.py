"""Fog Mode replay engine.

Steps through a labelled replay scenario and, at each step, decides whether the
connection is SAFE, AT_RISK or UNKNOWN. The rules are written for the replay
and live in :func:`judge`. Each step gives two outputs:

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
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
UI_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
UI_DATA = os.path.join(UI_DIR, "replay-data.json")

# An update older than this cannot be trusted. Exactly 15 minutes old is still
# fresh; one second more is stale.
STALE_AFTER_SECONDS = 15 * 60

# Extra minutes added to the transfer when the connecting train's departure has
# no fresh update, because it then rests on the timetable alone.
UNCONFIRMED_BUFFER_MINUTES = 10

# A transfer with fewer spare minutes than this counts as at risk.
TIGHT_SPARE_MINUTES = 5

ALTERNATIVE_LABEL = "Scheduled Alternative"
STATUSES = ("SAFE", "AT_RISK", "UNKNOWN")
EVENT_KINDS = ("ETA", "ETD", "ARRIVED", "DEPARTED", "CANCELLED")

# Which rule decided, and the recorder status it gives.
RULES = {
    "CANCELLED": "AT_RISK",
    "CONNECTION_TIME_PASSED": "UNKNOWN",
    "NO_INBOUND_UPDATE": "UNKNOWN",
    "INBOUND_STALE": "UNKNOWN",
    "INBOUND_ETA_PASSED": "UNKNOWN",
    "TRANSFER_TOO_SHORT": "AT_RISK",
    "DEPARTURE_UNCONFIRMED": "UNKNOWN",
    "TRANSFER_FITS": "SAFE",
}

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
STATION_RE = re.compile(r"[A-Z0-9]{2,8}")
TRAIN_RE = re.compile(r"[0-9]{5}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def seconds(text):
    """ISO time with a UTC offset to Unix seconds."""
    require(isinstance(text, str) and "T" in text, "Times must be ISO with an offset")
    t = datetime.fromisoformat(text)
    require(t.tzinfo is not None, "Times must carry an offset")
    return int(t.timestamp())


def clock(t):
    """Unix seconds to a readable IST time, e.g. 07:46."""
    return datetime.fromtimestamp(t, IST).strftime("%H:%M")


def ist(t):
    return datetime.fromtimestamp(t, IST).isoformat()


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


def validate_leg(leg, destination=None):
    require(isinstance(leg, dict) and {"number", "date", "scheduled"} <= set(leg), "Invalid leg")
    require(isinstance(leg["number"], str) and TRAIN_RE.fullmatch(leg["number"]), "Invalid train number")
    require(date.fromisoformat(leg["date"]).isoformat() == leg["date"], "Invalid origin date")
    seconds(leg["scheduled"])
    if destination is not None:
        require(leg.get("to") == destination, "Leg goes to the wrong destination")


def validate(s):
    require(ID_RE.fullmatch(s.get("scenarioId", "")), "Invalid scenarioId")
    require("not live" in s.get("label", ""), "Scenario must be labelled as not live")
    trip = s["trip"]
    for key in ("station", "destination"):
        require(isinstance(trip.get(key), str) and STATION_RE.fullmatch(trip[key]), "Invalid station code")
    require(trip["station"] != trip["destination"], "Station and destination must differ")
    lo, hi = trip.get("walkMin"), trip.get("walkMax")
    require(type(lo) is int and type(hi) is int and 1 <= lo <= hi <= 120, "Invalid transfer range")
    validate_leg(trip["first"])
    validate_leg(trip["second"], trip["destination"])
    require(isinstance(trip.get("alternatives"), list) and len(trip["alternatives"]) <= 8, "Up to 8 alternatives")
    for leg in trip["alternatives"]:
        validate_leg(leg, trip["destination"])
    gap = seconds(trip["second"]["scheduled"]) - seconds(trip["first"]["scheduled"])
    require(0 < gap <= 86400, "The connection must leave within a day after the arrival")

    trains = (trip["first"]["number"], trip["second"]["number"])
    seen = set()
    for e in s["events"]:
        require(ID_RE.fullmatch(e.get("id", "")) and e["id"] not in seen, "Event ids must be unique")
        seen.add(e["id"])
        require(e.get("publication") == "assumed", "Publication times must be marked assumed")
        require(e.get("kind") in EVENT_KINDS, "Invalid event kind")
        require(e.get("train") in trains, "Event for an unknown train")
        require(isinstance(e.get("station"), str) and STATION_RE.fullmatch(e["station"]), "Invalid station code")
        seconds(e["time"])
        seconds(e["publishedAt"])
    steps = set()
    for st in s["steps"]:
        require(ID_RE.fullmatch(st.get("stepId", "")) and st["stepId"] not in steps, "Invalid stepId")
        steps.add(st["stepId"])
        seconds(st["evaluateAt"])


def visible(events, now):
    """Only events published at or before the evaluation time (no future leakage)."""
    return [e for e in events if seconds(e["publishedAt"]) <= now]


def latest(events):
    return max(events, key=lambda e: (seconds(e["publishedAt"]), seconds(e["time"]))) if events else None


def inbound_reading(s, events):
    """What the replay knows about the inbound train at the transfer station.

    Returns a dict with ``kind`` (ETA, ARRIVED or CANCELLED), ``time`` (Unix
    seconds, None for a cancellation), ``publishedAt`` and the source event, or
    None when nothing usable has been published.
    """
    trip, run = s["trip"], s.get("assumedRun")
    station = trip["station"]
    e = latest([x for x in events if x["train"] == trip["first"]["number"]])
    if not e:
        return None
    if e["kind"] == "CANCELLED":
        return {"kind": "CANCELLED", "time": None, "publishedAt": seconds(e["publishedAt"]), "event": e}
    if e["station"] == station and e["kind"] in ("ETA", "ARRIVED"):
        return {"kind": e["kind"], "time": seconds(e["time"]), "publishedAt": seconds(e["publishedAt"]), "event": e}
    # A departure from the previous stop is carried forward by the scheduled
    # running time between the two stops.
    if (
        run
        and e["kind"] == "DEPARTED"
        and e["station"] == run["from"]
        and run["to"] == station
        and run["train"] == trip["first"]["number"]
    ):
        eta = seconds(e["time"]) + 60 * int(run["minutes"])
        return {"kind": "ETA", "time": eta, "publishedAt": seconds(e["publishedAt"]), "event": e}
    return None


def outbound_reading(s, events):
    """Latest update on the connecting train at the transfer station, or None."""
    trip = s["trip"]
    e = latest([
        x for x in events
        if x["train"] == trip["second"]["number"] and x["station"] == trip["station"]
        and x["kind"] in ("ETD", "DEPARTED", "CANCELLED")
    ])
    if not e:
        return None
    t = None if e["kind"] == "CANCELLED" else seconds(e["time"])
    return {"kind": e["kind"], "time": t, "publishedAt": seconds(e["publishedAt"]), "event": e}


def fresh(reading, now):
    return reading is not None and now - reading["publishedAt"] <= STALE_AFTER_SECONDS


def judge(trip, inbound, outbound, now):
    """Apply the replay's rules in order. Returns (rule, numbers).

    The first rule that matches decides; ``RULES[rule]`` gives the status.
    SAFE needs both a fresh inbound estimate and a fresh connecting departure.
    """
    walk_max = trip["walkMax"]
    numbers = {"arrival": None, "departure": seconds(trip["second"]["scheduled"]), "buffer": 0, "spare": None}

    if (inbound and inbound["kind"] == "CANCELLED") or (outbound and outbound["kind"] == "CANCELLED"):
        return "CANCELLED", numbers

    departure_confirmed = outbound is not None and outbound["kind"] == "ETD" and fresh(outbound, now)
    if departure_confirmed:
        numbers["departure"] = outbound["time"]
    if (outbound and outbound["kind"] == "DEPARTED") or numbers["departure"] <= now:
        return "CONNECTION_TIME_PASSED", numbers

    if inbound is None:
        return "NO_INBOUND_UPDATE", numbers
    if inbound["kind"] == "ETA" and not fresh(inbound, now):
        return "INBOUND_STALE", numbers
    if inbound["kind"] == "ETA" and inbound["time"] < now:
        return "INBOUND_ETA_PASSED", numbers

    numbers["arrival"] = inbound["time"]
    numbers["buffer"] = 0 if departure_confirmed else UNCONFIRMED_BUFFER_MINUTES
    gap = (numbers["departure"] - numbers["arrival"]) // 60
    numbers["spare"] = gap - walk_max - numbers["buffer"]
    if numbers["spare"] < TIGHT_SPARE_MINUTES:
        return "TRANSFER_TOO_SHORT", numbers
    if not departure_confirmed:
        return "DEPARTURE_UNCONFIRMED", numbers
    return "TRANSFER_FITS", numbers


def pick_alternative(s, arrival, departure, now):
    """First scheduled train after the connection that the traveller could reach."""
    trip, names = s["trip"], s.get("names", {})
    earliest = max(now, (arrival or now) + 60 * (trip["walkMax"] + UNCONFIRMED_BUFFER_MINUTES))
    options = [
        leg for leg in trip["alternatives"]
        if seconds(leg["scheduled"]) > max(departure, now) and seconds(leg["scheduled"]) >= earliest
    ]
    if not options:
        return None
    leg = min(options, key=lambda x: seconds(x["scheduled"]))
    return {
        "train": leg["number"],
        "name": names.get(leg["number"]),
        "scheduledDeparture": leg["scheduled"],
        "label": ALTERNATIVE_LABEL,
        "seats": "Not checked",
    }


def explain(rule, trip, first_name, second_name, inbound, numbers, now, alternative):
    arrival, departure = numbers["arrival"], numbers["departure"]
    if rule == "CONNECTION_TIME_PASSED":
        return f"The departure time of {second_name} has passed, so check its status with the railway."
    if rule == "NO_INBOUND_UPDATE":
        return f"No usable update on {first_name} yet, so the connection can't be judged."
    if rule == "INBOUND_STALE":
        age = (now - inbound["publishedAt"]) // 60
        return (
            f"The latest update on {first_name} is {age} minutes old "
            f"(limit {STALE_AFTER_SECONDS // 60}), so the connection can't be judged."
        )
    if rule == "INBOUND_ETA_PASSED":
        return (
            f"The estimated arrival time of {first_name} has passed with no arrival report, "
            "so the connection can't be judged."
        )
    if rule == "DEPARTURE_UNCONFIRMED":
        return f"There isn't enough current information on {second_name} to judge the connection."
    if rule == "TRANSFER_FITS":
        return (
            f"Estimated arrival of {first_name} is {clock(arrival)}, "
            f"{(departure - arrival) // 60} minutes before {second_name} leaves at {clock(departure)}."
        )
    if rule == "CANCELLED":
        text = "A cancellation was reported for this connection."
    elif departure <= arrival:
        text = (
            f"Estimated arrival of {first_name} is {clock(arrival)}, "
            f"after {second_name} leaves at {clock(departure)}, so the connection is at risk."
        )
    else:
        text = (
            f"Estimated arrival of {first_name} is {clock(arrival)}, leaving {(departure - arrival) // 60} "
            f"minutes before {second_name} leaves at {clock(departure)}; the transfer needs up to "
            f"{trip['walkMax']} minutes, so the connection is at risk."
        )
    if alternative:
        name = f"{alternative['train']} {alternative['name'] or ''}".rstrip()
        text += (
            f" {ALTERNATIVE_LABEL}: {name} at {clock(seconds(alternative['scheduledDeparture']))}, "
            "seats not checked."
        )
    return text


def decide(s, step):
    """Evaluate one step. Reads only events published by the step's evaluation time."""
    now = seconds(step["evaluateAt"])
    trip, names = s["trip"], s.get("names", {})
    first, second = trip["first"]["number"], trip["second"]["number"]
    first_name = f"{first} {names.get(first, '')}".strip()
    second_name = f"{second} {names.get(second, '')}".strip()

    seen = visible(s["events"], now)
    inbound = inbound_reading(s, seen)
    outbound = outbound_reading(s, seen)
    rule, numbers = judge(trip, inbound, outbound, now)
    status = RULES[rule]

    alternative = None
    if status == "AT_RISK" and not (inbound and inbound["kind"] == "CANCELLED"):
        alternative = pick_alternative(s, numbers["arrival"], numbers["departure"], now)
    reason = explain(rule, trip, first_name, second_name, inbound, numbers, now, alternative)

    if inbound is None:
        freshness = "MISSING"
    elif inbound["kind"] in ("ARRIVED", "CANCELLED"):
        freshness = "CONFIRMED"
    else:
        freshness = "FRESH" if fresh(inbound, now) else "STALE"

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
        "rule": rule,
        "inputEventIds": sorted(r["event"]["id"] for r in (inbound, outbound) if r),
        "publicationTime": "assumed",
        "freshness": freshness,
        "inboundAgeMinutes": None if inbound is None else (now - inbound["publishedAt"]) // 60,
        "staleAfterMinutes": STALE_AFTER_SECONDS // 60,
        "estimatedArrival": None if numbers["arrival"] is None else ist(numbers["arrival"]),
        "connectingDeparture": ist(numbers["departure"]),
        "transferMinutes": {"min": trip["walkMin"], "max": trip["walkMax"]},
        "unconfirmedBufferMinutes": numbers["buffer"],
        "spareMinutes": numbers["spare"],
        "assumedRun": s.get("assumedRun"),
        "alternative": alternative,
    }
    return {"decision": decision, "evidence": evidence}


def replay(scenario_id):
    s = load(scenario_id)
    return [decide(s, step) for step in sorted(s["steps"], key=lambda x: seconds(x["evaluateAt"]))]


def score(scenario_id):
    """Compare the replay's decisions with the held-back outcome."""
    s = load(scenario_id)
    steps = replay(scenario_id)
    sc = s.get("scoring")
    out = {"scenarioId": s["scenarioId"], "label": s["label"], "scoring": None}
    if not sc:
        return out
    trip = s["trip"]
    actual = seconds(sc["actualArrival"]["time"])
    departure = seconds(trip["second"]["scheduled"])
    warn = next((x for x in steps if x["decision"]["status"] == "AT_RISK"), None)
    result = {
        "actualArrival": sc["actualArrival"]["time"],
        "connectingDeparture": trip["second"]["scheduled"],
        "actualArrivalAfterDeparture": actual > departure,
        "firstWarning": None,
    }
    if warn:
        warned = seconds(warn["evidence"]["evaluatedAt"])
        est = warn["evidence"]["estimatedArrival"]
        result["firstWarning"] = {
            "stepId": warn["decision"]["stepId"],
            "at": warn["evidence"]["evaluatedAt"],
            "minutesBeforeConnectingDeparture": (departure - warned) // 60,
            "estimatedArrival": est,
            "estimateErrorMinutes": None if est is None else (actual - seconds(est)) // 60,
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
