# Fog Mode | Platform 404

Replay-first winter rail connection assistance. Team work begins with the labelled historical replay. Live polling stays off pending provider permission.

## Replay engine (labelled replay, not live data)

The replay engine steps through a saved scenario and, at each step, decides whether the connection is **SAFE**, **AT_RISK** or **UNKNOWN**. It uses only the updates that were published by that step's time, and it never calls a train data provider. Stale or missing data always gives UNKNOWN, never SAFE.

Scenarios live in `replay/fixtures/`:

- `ndls-chandigarh`: historical replay of 15 Dec 2026. 12391 Shramjeevi Express (due at New Delhi 04:40) leaves Moradabad at 04:23; 12011 Kalka Shatabdi leaves New Delhi at 07:40. The engine warns at 04:25 and offers 12925 Paschim Express as a **Scheduled Alternative** (seats not checked). The real arrival time is held back for scoring only.
- `safe-connection` and `stale-feed`: constructed examples, labelled as such.

Publication times are assumed, not verified. The Moradabad to New Delhi run time comes from an archive timetable that may be out of date.

```sh
python3 -m replay list
python3 -m replay run ndls-chandigarh             # one recorder payload per line
python3 -m replay run ndls-chandigarh --evidence  # with the numbers behind each decision
python3 -m replay score ndls-chandigarh           # compare with the held-back outcome
python3 -m replay serve                          # passenger UI on http://127.0.0.1:8080
python3 -m unittest discover -s tests -v
```

The UI in `ui/` is a static page (no build step) that reads `ui/replay-data.json`. Refresh that file with `python3 -m replay export` after changing a fixture; a test fails if it is out of date. It can be hosted as static files, for example on S3.

Each payload matches the recorder contract in `infra/REPLAY_INTEGRATION.md`:
`{"mode":"replay","scenarioId":...,"stepId":...,"status":"SAFE|AT_RISK|UNKNOWN","reason":...}`.
The end-to-end test feeds every step into the recorder's `record()`; point `FOG_RECORDER_PATH` at the folder holding `replay_sink/handler.py` if it isn't in this repo's `infra/`.
