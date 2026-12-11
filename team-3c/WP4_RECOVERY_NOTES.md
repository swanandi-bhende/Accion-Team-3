# WP4 recovery patch notes

This patch coordinates `event_store.py`, `orchestration.py`, and `team3b.py`.

## Recovery behaviour

- The Team 3B adapter reports a submitted job ID to the orchestration layer immediately, before polling.
- The orchestration layer persists `job_id` and `input_hash` in the SQLite execution ledger.
- If a later invocation finds a stored job ID, it calls `resume()` rather than submitting another job.
- A task in `submission_uncertain` or `dispatching` without a known job ID is not automatically resubmitted. It returns `reconciliation_required`.
- Only a `dispatch_failed` record explicitly marked `safe_to_retry: true` can be claimed again.
- A monitoring timeout returns `monitoring_timeout` and retains the job ID for later polling.

## Configuration

`Team3BConfig.proof_policy` accepts:
- `at_least_one` (default): require at least one available proof to verify.
- `tee`: require a verified TEE attestation.
- `zkml`: require a verified zkML proof.

The default is a conservative implementation choice, **not a confirmed Team 3B policy**. Confirm with Team 3B before live use.

## API assumptions still requiring Team 3B confirmation

The current adapter preserves the existing challenge-per-poll and `/verify` payload shapes from the previous implementation. The following are not established by the handoff and must be validated against Team 3B's deployed API or an official sample:
1. Whether `GET /jobs/{job_id}` requires a fresh signed challenge on every poll.
2. The exact `/verify` schema and proof-byte encoding.
3. Whether a TEE proof, zkML proof, or both are required for each supported model.
4. The canonical `input_hash` algorithm/byte representation.

Do not enable live cross-team execution until these contracts are confirmed and a staging E2E run succeeds.

## Retry safety

A network error after `POST /jobs` is treated as uncertain. It is not retried automatically. This avoids duplicate work where Team 3B may have accepted the job but the response was lost. A future reconciliation endpoint or idempotency lookup from Team 3B is needed to resolve that state automatically.
