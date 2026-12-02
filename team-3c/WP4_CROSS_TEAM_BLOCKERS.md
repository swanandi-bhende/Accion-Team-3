# WP4 Cross-Team Integration Status

This document tracks the remaining confirmations required for Team 3C's WP4 integration. Previously confirmed information is recorded below to avoid repeating questions.

## Team 3A — Blockchain Integration

### Already confirmed

- Deployment ABI release: `v0.1.0`.
- Deployment block: `61149114`.
- TaskManager: `0xA55f34e4137aD55f48aB268d4361F2225C4B5078`.
- SettlementContract: `0x45D1a7AF404D2EDf5E5c23C7c0b6338227b9BC4E`.
- `bytes32(0)` is valid for `capabilityProofHash`.
- Lifecycle: create task → place bid → fund escrow → accept bid → submit proof → settle task.
- `settleTask()` is permissionless. Repeated calls do not duplicate payouts.
- Team 3C can call settlement after detecting proof submission or task completion.

### Still required

1. What mechanism should Team 3C use to consume the genuine `BidAccepted` event? Please provide the recommended listener approach and event ABI, including argument names and indexing.
2. Please provide the `TaskSettled` event ABI and a sanitized decoded example, including task ID and payout information.
3. Has Team 3B's proof-submitter address been authorized as a prover on the target deployment?
4. Is settlement enabled in the shared test environment?

## Team 3B — Execution Adapter

### Already confirmed

- `POST /challenges` provides a one-time authentication challenge.
- EIP-191 `personal_sign` is used for signing.
- `POST /jobs` submits asynchronous execution jobs.
- `GET /jobs/{job_id}` retrieves job status.
- Polling interval: 5 seconds.
- Maximum job budget: 150 seconds.
- The job response provides a job ID; the polling response provides the task ID.
- Normal submissions are deduplicated using `(task_id, input_hash)`.
- The same wallet must be the accepted task worker and execution signer.
- Completed jobs require verification of available proofs before being treated as verified.
- Team 3B recommends reading Team 3A's `TaskSettled` event for final payout status.

### Still required

1. Does `GET /jobs/{job_id}` require a fresh `/challenges` request and EIP-191 signature for every poll, or does it use another authentication mechanism?
2. Please provide the exact `POST /verify` request and response schemas, including proof encoding.
3. Please confirm the canonical `input_hash` algorithm and byte representation for the decoded Base64 `.npy` payload.
4. Are TEE attestation and zkML proof both required, optional, or model-dependent?
5. What happens when a job has reached terminal failure and the same `(task_id, input_hash)` is submitted again? Does it return the failed job or create a new job?
6. Please provide the current staging base URL and one sanitized successful job response containing execution output, hashes, proof objects, and settlement status.

## Team 3C — Independent WP4 Work

The following work can proceed without waiting for the above confirmations:

- Durable SQLite event history.
- Persistent execution ledger and duplicate-dispatch protection.
- Outcome-derived metrics.
- Accepted-task execution handler.
- Team 3B adapter structure and recovery handling.
- Deterministic unit tests.
- Integration tests using mocked Team 3A/3B responses.
- Runbook and integration documentation.

## Integration Boundary

The current WP1–WP3 runtime does not subscribe to Team 3A's genuine `BidAccepted` event. The application/event-listener layer must invoke the accepted-task execution handler after validating that event and loading the accepted task.

WP3's simulated auction acceptance must not trigger live Team 3B execution.

Live integration remains subject to confirmation of the outstanding API contracts, blockchain event interfaces, prover authorization, and shared test-environment readiness.