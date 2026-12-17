# Replay-to-recorder integration contract

## Verified contract

Call `record(event, dynamodb_client, table_name)` with this exact projection:

```json
{"mode":"replay","scenarioId":"ndls-chandigarh","stepId":"step-001","status":"AT_RISK","reason":"Estimated arrival leaves too little transfer time."}
```

- `scenarioId` and `stepId`: 1–64 letters, digits, underscores or hyphens. Keep IDs stable across retries. `reason`: nonblank, at most 512 characters. Supported states: `SAFE`, `AT_RISK`, `UNKNOWN`. Additional engine states need explicit agreement before changing the recorder; unsupported values fail validation.
- Table item: string `pk` prefixed with `REPLAY#` followed by SHA-256 of the canonical JSON projection, string `decision` with that JSON, and string `notification` containing `simulated` or `none`. Conditional insertion means exact retries, including concurrent ones, are a no-op. Non-projected fields are not stored or hashed.
- Changing either status or reason at the same step preserves both versions under different keys. The recorder does not identify the latest version, sort by time, or enforce per-step alert limits. A different at-risk decision can create a new simulated marker. The UI must not present arrival order as replay order or claim alert suppression across revisions.
- Validation errors are permanent: don't retry unchanged invalid input. Retry a transient or ambiguous persistence failure with the exact same payload and bounded backoff at the caller. Only a conditional duplicate is swallowed. After a lost success response, the retry says `created: false` and returns no new notification even though the durable item contains its original marker. Do not interpret this as guaranteed notification delivery; no delivery occurs.

## Provisional engine evidence (confirm against Claude's ref)

Require ISO 8601 with an explicit offset for evaluation time, observation time, publication time, and ingestion time. Keep stable input event IDs, a publication-time provenance flag (verified or assumed), estimated inbound arrival, connecting departure, transfer minutes, safety-margin minutes, resulting buffer and freshness state in the engine output. Keep actual arrival in a separate scoring output. The current recorder projection does **not** persist these fields, so agree how to version durable evidence before showing the recorder as a full audit trail.

## End-to-end acceptance cases (pending replay ref)

1. **Future leakage:** run at time T with known data, then again with a decisive update published at T+1 minute. Decision, buffer, explanation and input IDs at T must remain unchanged. Repeat with a late ingestion if ingestion is modeled as the availability gate. Hold the actual outcome out of both runs and reveal it only in evaluation.
2. **Stale or insufficient:** run with an update older than the configured threshold, and separately with no usable update. Require `UNKNOWN` in the engine, recorder and UI; never `SAFE`. Record the threshold and exact boundary used.
3. **Repeat:** feed the real at-risk output twice to a disposable DynamoDB Local table. Assert a single logical item and first-call-only simulated marker, then reload the dashboard and verify the same decision timestamp. Recorder-only tests cover exact retries today, not the engine/UI portion.
4. In the historical scenario, assert the warning occurs before 07:40 and that train 12925 is labeled **Scheduled Alternative**, not a seat confirmation. Do not treat assumed publication times as verified.

Run the recorder suite after starting official DynamoDB Local in-memory on loopback:

```sh
FOG_DDB_LOCAL=http://127.0.0.1:8000 python -m unittest discover -s infra/tests -v
```

No provider key, AWS account, or external alert is required.
