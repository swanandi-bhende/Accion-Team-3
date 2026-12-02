# WP4 Integration Runbook

## Scope and safety

WP4 adds durable event history, outcome-derived metrics, and an award-triggered
adapter for Team 3B. WP1-WP3 remain the owners of agent runtime, decision-making,
and simulated bidding/negotiation/auction/settlement respectively. A simulated
WP3 bid or settlement is not a real on-chain transaction or payout.

Execution must begin only after Team 3A's `BidAccepted` event. Team 3B checks
`taskWorker(task_id)` against the signing wallet, so the configured agent wallet
must be the same wallet accepted as the worker. Do not dispatch on `TaskCreated`,
`TaskFunded`, or bid submission.

## Durable history

`agentlifecycle.wp4.event_store.SQLiteEventStore` implements the existing
`HistoryEventWriter.write_event(event)` protocol. Default database:
`data/wp4-events.sqlite3`. Override with `WP4_EVENT_DATABASE`. SQLite WAL mode
is enabled; events are append-only and indexed by agent, task, type and time.
The database directory is created automatically. Back it up with the service
stopped or using SQLite's online backup API.

Example:

```python
from wp4.event_store import SQLiteEventStore
history = SQLiteEventStore("data/wp4-events.sqlite3")
await history.write_event({"event_type": "service_started", "environment": "local"})
```

## Metrics

`OutcomeMetrics(history).snapshot()` reports counts and rates from recorded
events only. A rate is `null` when its denominator is zero. Missing outcomes
are not treated as failures. Each response identifies `persisted_event_history`
as its source and includes sample sizes.

## Team 3B configuration

Set these environment variables only when Team 3B supplies a reachable staging
or local endpoint:

- `TEAM3B_INFERENCE_URL`
- `TEAM3B_VERIFICATION_URL`
- `TEAM3B_AGENT_WALLET_ADDRESS`
- `TEAM3B_POLL_INTERVAL_SECONDS` (default 5)
- `TEAM3B_JOB_TIMEOUT_SECONDS` (default 150; capped at 150)

Inject a wallet signer implementing `wallet_address` and `sign_message(message)`.
The signer must use EIP-191 `personal_sign`. Keep private keys in the existing
wallet/KMS boundary; never put them in `.env.example`, event payloads, logs, or
source control. The signer's address must match the accepted task worker.

Task `market_context` must contain `input_data_base64` (a base64 `.npy` tensor)
and exactly one of `model_id` or `model_cid`. `input_hash` is calculated as
SHA-256 over the decoded `.npy` bytes. The adapter rejects non-NPY inputs and
mismatched supplied hashes. Team 3B's model signature determines tensor shape
and dtype; agree those with Team 3B before sending real tasks.

Construct `Team3BExecutionDispatcher`, then pass it to
`AcceptedTaskExecutionService`. Call `on_bid_accepted(task)` only after a
confirmed `BidAccepted` event and after loading the accepted task's status and
worker identity. Each `GET /jobs/{job_id}` poll obtains a fresh one-time
challenge. Completed jobs are checked against the input hash. Available TEE and zkML proofs are submitted to /verify according to the current adapter policy. The verification request format and proof requirements remain subject to confirmation from Team 3B. A job is not returned as successful unless
all included proof checks pass.

## Retry and failure policy

- Do not retry authentication failures (401/403), task-worker mismatch, model
  mismatch (409), or unchanged invalid input (422) without correcting cause.
- Team 3B deduplicates `(task_id, input_hash)` and returns the same job for a
  safe resubmission. Persist the task/job correlation before adding any custom
  retry layer.
- Poll queued/running jobs every five seconds, respecting Team 3B's
  `Retry-After` guidance. The adapter uses a 150-second maximum budget.
- A `failed` job is terminal for that job. Do not assume resubmitting the same
  key after terminal failure creates a fresh job; Team 3B has not confirmed
  that behavior.
- Settlement status in a job receipt is not proof of payout. Read Team 3A's
  `TaskSettled` event for final settlement outcome.

## Verification and tests

Install backend dependencies from `agentlifecycle/requirements-dev.txt`, then
run from `agentlifecycle`:

```powershell
python -m pytest tests -q
```

The Team 3B adapter accepts an injected `httpx.AsyncClient` and signer so it
can be tested against mocked HTTP responses without a funded wallet or live
chain. Live Galileo tests require the current Team 3A deployment/ABIs, TEST
funding, native 0G gas and Team 3B endpoint availability. Never run a script
with `--execute` against testnet unless the team has explicitly approved the
wallets and transaction plan.

## Known integration boundary

The current WP1-WP3 runtime defines `ExecutionDispatcher` but does not itself
subscribe to Team 3A's `BidAccepted` event. The application/event-listener layer
must call `AcceptedTaskExecutionService.on_bid_accepted` with the accepted task.
The current WP3 marketplace is a simulation; its accepted auction result is
not equivalent to Team 3A's on-chain `BidAccepted` event. Do not connect the
simulated auction directly to live Team 3B execution.

The agent runtime currently writes to `HistoryEventWriter`; inject
`SQLiteEventStore` in the composition root to make those events durable. This
module does not silently replace the runtime's existing dependency wiring.
