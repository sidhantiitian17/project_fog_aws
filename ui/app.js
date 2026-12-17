// Fog Mode replay UI. Reads replay-data.json (made by `python -m replay export`).
// Shows recorded replay decisions only; it never fetches train data.
(function () {
  "use strict";

  const LABELS = { SAFE: "Safe", AT_RISK: "At risk", UNKNOWN: "Unknown" };
  const STATIONS = { NDLS: "New Delhi", CDG: "Chandigarh", MB: "Moradabad" };
  const TITLES = {
    "ndls-chandigarh": "15 Dec: Delhi to Chandigarh",
    "safe-connection": "Comfortable connection",
    "stale-feed": "Old data",
  };
  const place = (code) => STATIONS[code] || code;
  const $ = (id) => document.getElementById(id);
  let data = [];
  let scenario = null;
  let index = 0;
  let saving = false;

  // Times are ISO 8601 with +05:30, so the wall-clock time is characters 11 to 16.
  const hhmm = (iso) => (iso ? iso.slice(11, 16) : "–");
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const trainName = (s, n) => `${n} ${s.names[n] || ""}`.trim();

  function renderTabs() {
    const tabs = $("tabs");
    tabs.replaceChildren();
    data.forEach((s) => {
      const b = el("button", "", TITLES[s.scenarioId] || s.scenarioId);
      b.type = "button";
      b.setAttribute("aria-pressed", String(s === scenario));
      b.addEventListener("click", () => select(s.scenarioId));
      tabs.append(b);
    });
  }

  function renderTrip() {
    const t = scenario.trip;
    const left = el("div", "leg");
    left.append(el("div", "num", trainName(scenario, t.first.number)), el("div", "time", `due ${hhmm(t.first.scheduled)}`));
    const via = el("div", "via");
    via.append(el("strong", "", place(t.station)), document.createTextNode(`change, ${t.walkMin}–${t.walkMax} min`));
    const right = el("div", "leg right");
    right.append(el("div", "num", trainName(scenario, t.second.number)), el("div", "time", `leaves ${hhmm(t.second.scheduled)} for ${place(t.destination)}`));
    $("trip").replaceChildren(left, via, right);
  }

  function renderSteps() {
    const list = $("steps");
    list.replaceChildren();
    scenario.steps.forEach((s, i) => {
      const li = el("li");
      const b = el("button");
      b.type = "button";
      b.append(el("span", `dot ${s.decision.status}`), document.createTextNode(hhmm(s.evidence.evaluatedAt)));
      b.setAttribute("aria-pressed", String(i === index));
      b.setAttribute("aria-label", `Step at ${hhmm(s.evidence.evaluatedAt)}: ${LABELS[s.decision.status]}`);
      b.addEventListener("click", () => show(i));
      li.append(b);
      list.append(li);
    });
    $("prev").disabled = index === 0;
    $("next").disabled = index === scenario.steps.length - 1;
  }

  function fact(label, value) {
    const d = el("div");
    d.append(el("dt", "", label), el("dd", "", value));
    return d;
  }

  function renderStatus() {
    const s = scenario.steps[index];
    const d = s.decision;
    const e = s.evidence;
    const chip = $("chip");
    chip.className = `chip ${d.status}`;
    chip.textContent = LABELS[d.status];
    $("when").textContent = `as of ${hhmm(e.evaluatedAt)}`;
    $("reason").textContent = d.reason;

    const facts = [
      fact("Estimated arrival", e.freshness === "STALE" ? "too old to use" : hhmm(e.estimatedArrival)),
      fact("Connection leaves", hhmm(e.connectingDeparture)),
      fact("Latest update", e.inboundAgeMinutes === null ? "none yet" : `${e.inboundAgeMinutes} min old`),
      fact("Trusted for", `${e.staleAfterMinutes} min`),
    ];
    $("facts").replaceChildren(...facts);

    const alt = $("alt");
    if (d.status === "AT_RISK" && e.alternative) {
      const a = e.alternative;
      alt.replaceChildren(
        el("span", "tag", a.label),
        el("p", "", `${trainName(scenario, a.train)} at ${hhmm(a.scheduledDeparture)}`),
        el("p", "time", "Seats not checked. This is a scheduled train, not a booking.")
      );
      alt.hidden = false;
    } else {
      alt.hidden = true;
    }
  }

  function renderScore() {
    const box = $("score");
    const sc = scenario.score;
    box.hidden = true;
    $("reveal").hidden = false;
    if (!sc) {
      box.replaceChildren(el("p", "", "This is a constructed example, so there's no real outcome to compare."));
      return;
    }
    const ul = el("ul");
    ul.append(el("li", "", `${trainName(scenario, scenario.trip.first.number)} reached ${place(scenario.trip.station)} at ${hhmm(sc.actualArrival)}.`));
    ul.append(el("li", "", `${trainName(scenario, scenario.trip.second.number)} was due to leave at ${hhmm(sc.connectingDeparture)}.`));
    if (sc.firstWarning) {
      const w = sc.firstWarning;
      ul.append(el("li", "", `Fog Mode warned at ${hhmm(w.at)}, ${w.minutesBeforeConnectingDeparture} minutes before the connection left. Its estimated arrival of ${hhmm(w.estimatedArrival)} was ${Math.abs(w.estimateErrorMinutes)} minutes ${w.estimateErrorMinutes >= 0 ? "earlier" : "later"} than the real one.`));
    }
    if (sc.alternativeDeparted) {
      const a = sc.alternativeDeparted;
      ul.append(el("li", "", `${a.label} ${trainName(scenario, a.train)} left at ${hhmm(a.time)}.`));
    }
    box.replaceChildren(el("p", "", "Held back from every decision above:"), ul);
  }

  function show(i) {
    index = Math.max(0, Math.min(i, scenario.steps.length - 1));
    renderSteps();
    renderStatus();
    $("save-status").textContent = "";
  }

  function select(id) {
    scenario = data.find((s) => s.scenarioId === id) || data[0];
    index = 0;
    $("label").textContent = scenario.label;
    $("source").textContent = scenario.source;
    renderTabs();
    renderTrip();
    renderScore();
    show(0);
  }

  $("prev").addEventListener("click", () => show(index - 1));
  $("next").addEventListener("click", () => show(index + 1));
  $("reveal").addEventListener("click", () => {
    $("score").hidden = false;
    $("reveal").hidden = true;
  });

  $("save-decision").addEventListener("click", async () => {
    if (!scenario || saving) return;
    const decision = scenario.steps[index].decision;
    const sameStep = () => scenario.steps[index].decision === decision;
    saving = true;
    $("save-decision").disabled = true;
    $("save-status").textContent = "Saving to DynamoDB Local…";
    try {
      const response = await fetch("/api/local-recorder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scenarioId: decision.scenarioId, stepId: decision.stepId }),
      });
      const saved = await response.json();
      if (!response.ok) throw new Error(saved.error);
      if (!sameStep()) return;
      $("save-status").textContent = saved.created
        ? "Saved to DynamoDB Local." + (saved.notification === "simulated" ? " Simulated warning recorded." : "")
        : "Already saved. No duplicate record or warning.";
    } catch {
      if (sameStep()) $("save-status").textContent = "Save not confirmed. Check DynamoDB Local and retry.";
    } finally {
      saving = false;
      $("save-decision").disabled = false;
    }
  });

  fetch("/api/local-recorder")
    .then((r) => r.ok ? r.json() : null)
    .then((settings) => { if (settings?.enabled) $("local-recorder").hidden = false; })
    .catch(() => {}); // A static viewer has no local recorder.

  fetch("replay-data.json")
    .then((r) => {
      if (!r.ok) throw new Error("no data");
      return r.json();
    })
    .then((json) => {
      if (json.mode !== "replay") throw new Error("not replay data");
      data = json.scenarios;
      select(data[0].scenarioId);
    })
    .catch(() => {
      $("reason").textContent = "Replay data not found. Run `python3 -m replay export` first.";
    });
})();
