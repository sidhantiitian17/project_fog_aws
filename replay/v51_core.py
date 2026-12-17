"""Decision core reused from fog-mode-v5.1 (src/core.py).

Only change: detail() and assess() take a stale_after argument (seconds) so the
replay can set its own staleness limit. The default of 300 keeps v5.1 behaviour.
"""
import re
from datetime import datetime, date, timezone


def check(ok, message):
    if not ok:
        raise ValueError(message)


def stamp(s):
    check(isinstance(s, str) and "T" in s, "Use ISO time with timezone")
    t = datetime.fromisoformat(s)
    check(t.tzinfo is not None, "Timezone required")
    return int(t.timestamp())


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def code(s):
    check(
        isinstance(s, str) and re.fullmatch("[A-Z0-9]{2,8}", s), "Invalid station code"
    )
    return s


def run(n, d):
    check(
        isinstance(n, str) and re.fullmatch("[0-9]{5,6}", n),
        "Train number must be a string of 5-6 digits",
    )
    check(
        isinstance(d, str) and date.fromisoformat(d).isoformat() == d,
        "Use origin date YYYY-MM-DD",
    )
    return "RUN#" + n + "#" + d


def validate_trip(b):
    check(
        isinstance(b, dict)
        and set(b)
        == {
            "first",
            "second",
            "walkMin",
            "walkMax",
            "station",
            "destination",
            "alternatives",
        },
        "Check trip fields",
    )
    code(b["station"])
    code(b["destination"])
    check(b["station"] != b["destination"], "Invalid destination")
    lo, hi = b["walkMin"], b["walkMax"]
    check(type(lo) == type(hi) == int and 1 <= lo <= hi <= 120, "Invalid walking range")
    check(
        isinstance(b["alternatives"], list) and len(b["alternatives"]) <= 8,
        "Supply up to 8 alternatives",
    )
    seen = set()
    for leg in [b["first"], b["second"]] + b["alternatives"]:
        check(
            isinstance(leg, dict) and set(leg) <= {"date", "number", "scheduled", "to"},
            "Invalid leg",
        )
        k = run(leg["number"], leg["date"])
        check(k not in seen, "Duplicate service")
        seen.add(k)
        check(leg["scheduled"][:10] >= leg["date"], "Stop cannot precede origin date")
        stamp(leg["scheduled"])
        if leg is not b["first"]:
            check(leg["to"] == b["destination"], "Wrong destination")
    check(
        0 < stamp(b["second"]["scheduled"]) - stamp(b["first"]["scheduled"]) <= 86400,
        "Check connection times",
    )


def validate_update(b, now):
    code(b["station"])
    check(
        b["kind"] in ("ETA", "ETD", "ARRIVED", "DEPARTED", "CANCELLED"), "Invalid event"
    )
    obs = stamp(b["observedAt"])
    check(now - 86400 <= obs <= now + 5, "Observation outside allowed window")
    if b["kind"] != "CANCELLED":
        t = stamp(b["time"])
        if b["kind"] in ("ARRIVED", "DEPARTED"):
            check(t <= obs + 5, "Actual event cannot be in future")
        else:
            check(t >= obs - 60, "Prediction already expired")
    if "platform" in b:
        check(
            isinstance(b["platform"], str)
            and re.fullmatch("[A-Za-z0-9-]{1,8}", b["platform"]),
            "Invalid platform",
        )


def detail(u, now, stale_after=300):
    if not u:
        return {"quality": "MISSING", "ageSeconds": None}
    age = max(0, now - stamp(u["observedAt"]))
    quality = (
        "CONFIRMED"
        if u["kind"] in ("CANCELLED", "ARRIVED", "DEPARTED")
        else ("FRESH" if age <= stale_after and stamp(u["time"]) >= now else "STALE")
    )
    return {**u, "quality": quality, "ageSeconds": age}


def assess(b, read, now, stale_after=300):
    station = b["station"]

    def stop(leg, incoming=False):
        r = read(run(leg["number"], leg["date"])) or {}
        at = r.get("stops", {}).get(station, {})
        u = at.get("cancel") or at.get("arrival" if incoming else "departure")
        if incoming and not u and at.get("departure", {}).get("kind") == "DEPARTED":
            u = at["departure"]
        info = detail(u, now, stale_after)
        t = stamp((u or {}).get("time", leg["scheduled"]))
        delay = (t - stamp(leg["scheduled"])) // 60 if u and "time" in u else None
        return {
            **leg,
            "report": info,
            "reportedDelayMinutes": delay,
            "timeUsed": iso(t),
        }, t

    a, arr = stop(b["first"], True)
    z, dep = stop(b["second"])
    ai, zi = a["report"], z["report"]
    if zi["quality"] == "STALE":
        dep = min(dep, stamp(z["scheduled"]))
    if ai["quality"] == "STALE":
        arr = max(arr, stamp(a["scheduled"]))
    # Before actual arrival, a past forecast cannot imply a completed transfer.
    if ai.get("kind") not in ("ARRIVED", "DEPARTED"):
        arr = max(now, arr)
    uncertain = any(x["quality"] in ("MISSING", "STALE") for x in (ai, zi))
    pad = 10 if uncertain else 0
    margin = (dep - arr) // 60 - b["walkMax"] - pad
    if "CANCELLED" in (ai.get("kind"), zi.get("kind")):
        status = "CANCELLED"
    elif zi.get("kind") == "DEPARTED":
        status = "DEPARTED"
    elif dep <= now:
        status = "VERIFY_DEPARTURE"
    elif dep - arr < b["walkMin"] * 60:
        status = "HIGH_RISK"
    elif margin < 0:
        status = "AT_RISK"
    elif uncertain:
        status = "UNCERTAIN"
    elif margin < 5:
        status = "TIGHT"
    else:
        status = "ON_TRACK"
    earliest = max(now, arr + 60 * (b["walkMax"] + pad))
    options = []
    if ai.get("kind") != "CANCELLED":
        for leg in b["alternatives"]:
            opt, t = stop(leg)
            if opt["report"].get("kind") in ("DEPARTED", "CANCELLED"):
                continue
            if opt["report"]["quality"] == "STALE":
                t = min(t, stamp(leg["scheduled"]))
            if (
                t >= earliest
                and t > max(now, dep)
                and stamp(leg["scheduled"]) > stamp(z["scheduled"])
            ):
                opt["timeUsed"] = iso(t)
                options.append((t, opt))
    a["timeUsed"] = iso(arr)
    z["timeUsed"] = iso(dep)
    return dict(
        status=status,
        station=station,
        destination=b["destination"],
        first=a,
        second=z,
        walkMin=b["walkMin"],
        walkMax=b["walkMax"],
        bufferMinutes=pad,
        marginMinutes=margin,
        nextService=min(options, key=lambda x: x[0])[1] if options else None,
        evaluatedAt=iso(now),
    )


def transition(b, result, now):
    state = b.get("_alert", {})
    status = result["status"]
    level = {
        "CANCELLED": 3,
        "DEPARTED": 3,
        "HIGH_RISK": 2,
        "VERIFY_DEPARTURE": 2,
        "AT_RISK": 1,
        "TIGHT": 1,
    }.get(status, 0)
    if status == "UNCERTAIN" and stamp(result["second"]["timeUsed"]) - now <= 1800:
        level = 1
    if status == "ON_TRACK":
        start = state.get("safeSince", now)
        return ({} if now - start >= 300 else {**state, "safeSince": start}), False
    state = {k: v for k, v in state.items() if k != "safeSince"}
    if not level:
        return {k: v for k, v in state.items() if k != "pending"}, False
    if level == 1 and stamp(result["first"]["timeUsed"]) - now > 5400:
        return state, False
    if level <= state.get("sent", 0):
        return state, False
    if level == 1 and stamp(result["second"]["timeUsed"]) - now > 900:
        state.setdefault("pending", now)
        if now - state["pending"] < 120:
            return state, False
    return {"sent": level}, True
