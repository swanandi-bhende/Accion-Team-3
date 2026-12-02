# Team 3C — Final Integration Manual (Team 3A live marketplace + UI)

Version 1.0 · 16 November 2026 · Branch `final-integration`
Lead: Ishan Patankar · Written for 4 teammates **and the AI assistants they use**

> **STATUS (16 Nov, evening): Streams A, B, C and D are already implemented,
> tested and delivered as patches.** Nobody needs to write the code below —
> this manual now explains *how the system is built* (for reviews and for
> AIs). To install, configure, run and demo it, follow
> **`docs/FINAL_RUNBOOK.md`**. Two things changed while building:
> (1) the offline fallback is **Team 3A's own contracts on a local Hardhat
> node** (`npm run node` + `npm run deploy:local`), not a separate
> simulation mode — `TEAM3C_MARKET_MODE` was removed; (2) the API task summary
> also returns `funded_units`, and routine bookkeeping events are hidden from
> activity feeds (`/api/events?include_routine=true` shows them).

> **This manual is the single source of truth for the final integration.**
> If this manual and your memory or another document disagree, follow this
> manual and tell the lead. If something here looks wrong, **stop and ask the
> lead** — do not guess. A guess on a blockchain costs real gas and can
> create records that cannot be deleted.

---

## 0. How to use this manual

**People:** read Sections 1–6 completely (30 minutes). Then do only your own
stream section (7, 8, 9 or 10), step by step, in order. Each step says
**what** to do, **why**, **how**, and **done when** (the check that proves
it). Do not start a step before the previous step's "done when" is true.

**AI assistants (Copilot, Claude, ChatGPT …):** paste the box below into
your AI chat first, then paste Sections 1–6 and your stream section.

```text
CONTEXT FOR THE AI ASSISTANT
You are helping one member of Team 3C (Accion Labs live project) implement
ONE stream of docs/FINAL_INTEGRATION_MANUAL.md in the repository
accion-proj-team-3c, folder agentlifecycle/ (Python 3.11, run everything
from agentlifecycle/) or src/ (Next.js UI).
Hard rules:
1. Implement ONLY the files listed for this stream. Never edit files owned by
   another stream or by Phase 0 (chain/, wallet/, market/metadata.py,
   interfaces/*.py, tests/local_chain.py) — ask the human instead.
2. Use the exact class names, method names, signatures and JSON shapes in the
   manual. Other streams code against them in parallel.
3. Never invent data: no fake history, fake bids, fake balances, fake
   success. Simulated things must be labelled "simulation".
4. Never print, log, return or commit private keys or API keys.
5. Every change must keep ALL tests passing:  python -m pytest tests -q
6. Write the tests listed under "Acceptance tests" for this stream, using
   tests/local_chain.py (Team 3A's real contracts on an in-process chain).
7. Team 3B (verifiable execution) is OUT OF SCOPE today. Do not touch
   wp4/team3b.py or wp4/orchestration.py.
8. When unsure, stop and ask the human; do not guess blockchain behaviour.
```

---

## 1. Context (what exists, who owns what)

### 1.1 The project in one paragraph

Accion Labs' "Autonomous Web3 Research & On-Chain Settlement Agents" has three
teams. **Team 3A** built the smart contracts (tasks, bids, escrow,
settlement) and deployed them on the **0G Galileo testnet**. **Team 3B**
builds verifiable AI execution (TEE/zkML) — **not part of today's work**.
**Team 3C (us)** builds the autonomous agents and the marketplace UI: agents
discover tasks, decide with an LLM whether they can do them, bid on chain,
do the work with real capabilities when they win, and get paid by Team 3A's
settlement contract. Humans use our UI to create, fund and award tasks.

### 1.2 What Team 3C has already built (all on this branch)

| Part | What it does | Main files |
|---|---|---|
| WP1 Runtime | Agent lifecycle (register → initialize → activate → pause/resume → shutdown), decision cycle, capability registry | `runtime/runtime.py`, `runtime/capability_registry.py`, `registry/` (Redis) |
| WP2 Decision Engine | LLM reads a task description → capability IDs (shared Task Reader), code checks the agent's manifest, private LLM judgement, hard rules | `decision_engine/` |
| WP3 Bidding | Deterministic bid price (80% of bounty, bounds 50–95%), submission, reconciliation, pending-bid limit (3). Negotiation/auction/settlement = simulation only | `bidding/` |
| WP4 History | Durable SQLite event store + execution ledger + metrics | `wp4/event_store.py`, `wp4/metrics.py` |
| **LLM fallback table** (new) | If the primary LLM model is busy (503/429/timeout) the next model answers | `decision_engine/model/fallback.py`, setting `DECISION_LLM_FALLBACK_MODELS` |
| **Phase 0 foundation** (new) | Team 3A chain client, wallets, task-details store, frozen interfaces, local test chain | see Section 4 |

### 1.3 Team 3A facts we rely on (verified in their code, branch `team3a`, commit `06c314b`, tag `v0.1.0`)

* Network **0G Galileo testnet**, chain ID **16602**, RPC `https://evmrpc-testnet.0g.ai`, explorer `https://chainscan-galileo.0g.ai`.
* Contracts: TaskManager `0xA55f34e4137aD55f48aB268d4361F2225C4B5078`, EscrowContract `0x5B685Ca03A8072FB3f9721Dd7017Ed0D8C719217`, SettlementContract `0x45D1a7AF404D2EDf5E5c23C7c0b6338227b9BC4E`, TEST token `0x22374BC6FF12FF2Bf407Da332F16Ee65D52CE0EC` (18 decimals). Pinned in `agentlifecycle/chain/abi/galileo.json` — **never type addresses by hand**.
* Lifecycle (Team 3A HANDOFF §6):
  `createTask` (creator) → `placeBid` (agents, while Open, **one bid per wallet per task**) → `approve` + `deposit` (creator funds) → `acceptBid(taskId, bidder)` (creator; task becomes **InProgress**, emits `BidAccepted`) → work → `markComplete` (creator) **or** Team 3B `submitProofs` → task **Completed** → `settleTask(taskId)` (**anyone**) → pays **81%** of the escrowed amount to the worker, 9% stakers, 10% treasury (**if nobody has staked, the 9% goes to the treasury**). A second `settleTask` reverts.
* `settleTask` needs: status Completed, escrow ≥ bounty, a worker set.
* The **bid price does not change the payout** (payout = 81% of escrow). It is information for the creator.
* There is **no** bid withdraw/amend/negotiation and **no** on-chain auction: the creator simply calls `acceptBid`. So WP3 negotiation/auction stay **simulation only**.
* `recordArtifact(taskId, contentHash)` may be called by the accepted worker: we use it to anchor the hash of our delivered result.
* The RPC wrapper of Team 3A never holds keys; we do not need it — we call the contracts directly with web3.py.

### 1.4 Decisions made by the lead (do not change without asking)

| # | Decision | Why |
|---|---|---|
| D1 | Main demo = **live on Galileo** with real bids; fallback = the same contracts on a local Hardhat node (runbook §10) | Team 3A funds are ready; proves real integration |
| D2 | **Task details live in Team 3C's backend.** `descriptionHash = 0x + sha256(canonical JSON of the details)`. The agent re-hashes the details and rejects them if they do not match the chain | Agreed with Team 3A on 16 Nov: the contract does not care what the hash is over; we own the marketplace |
| D3 | Creator actions (create, fund, accept, mark complete) in the **UI via MetaMask (wagmi/viem)** — Requirements 7–9 of our spec. A command-line `creator_cli.py` does the same for testing and as a fallback | Spec + testability |
| D4 | Work is done by the **agent's own real local capabilities** after `BidAccepted`; the result hash is anchored with `recordArtifact`. Labelled "local execution (not verifiable)". Team 3B verifiable execution = next week | Team 3B out of scope today; never fake verification |
| D5 | The **agent wallet calls `settleTask`** once the creator marks the task complete | Team 3A: settlement is permissionless and Team 3C should trigger it |
| D6 | Bid price = WP3 rule (80% of bounty, bounds 50–95%, Requirement 2.3), currency TEST | Follow the main doc |
| D7 | LLM fallback table on (Gemini free tier = demo stand-in, provider-neutral code) | Company request after the 503 failure |

### 1.5 Non-negotiable rules (from the main manual, still valid)

1. History starts empty; never seed fake decisions, bids, outcomes, balances.
2. Record events when they happen, with their real type (decision, bid submitted, award, execution started/succeeded/failed, settlement).
3. Every event says where it came from: `environment` = `galileo` (real chain), `simulation`, or `local` (our local execution).
4. Decision Engine (suitability) and Bidding Engine (price) stay separate.
5. LLM output is a proposal; code rules decide.
6. An agent only advertises capabilities that have a real handler.
7. No blockchain side effects in unit tests — use `tests/local_chain.py`.
8. Keys only in `agentlifecycle/.env` (git-ignored) or the terminal. Never in code, logs, events, commits, screenshots.
9. Only demo data goes to the free-tier LLM.

---

## 2. Goal and definition of done (what must be true at the end)

By the end, **all** of these are true and shown in the demo:

1. **Team 3A integration (real marketplace):** a task created in our UI exists on Galileo (visible on chainscan), is funded in escrow, receives **real bids placed autonomously by our agents** (each from its own wallet), the creator accepts one bid in the UI, the winning agent **does the work** and anchors the result hash on chain, the creator marks it complete, the agent **settles** and receives TEST tokens. Every step has a transaction hash.
2. **Team 3C's 4 parts complete** and connected in one running service (`app/`): WP1 runtime runs 3 agents; WP2 reads descriptions and decides (with the **LLM fallback table**); WP3 prices and places live bids (pending-bid slots are released when tasks leave Open); WP4 stores every event durably and computes metrics.
3. **Three real agents with real capabilities** (Section 8): Text Analyst (`analyze_text`, `extract_keywords`), Summarizer (`summarize_text`, `analyze_text`), Data Analyst (`csv_statistics`).
4. **UI connected:** every page reads the backend API or the chain; no page imports `mockData.ts`; MetaMask creates/funds/accepts/completes tasks; simulated/local/real labels are visible.
5. **Proof:** all tests pass (`python -m pytest tests -q`), the local-chain end-to-end test passes, `check_galileo.py` passes, `smoke_test_llm.py --each-model` shows at least one PASS, and the live demo run (Section 11) is recorded with its transaction hashes in `docs/DEMO_RUN_LOG.md`.

Out of scope today (say so honestly if asked): Team 3B TEE/zkML execution and proofs, encrypted key storage (Requirement 3.7), WalletConnect/Coinbase connectors, on-chain negotiation.

---

## 3. The final flow (who does what)

```
 CREATOR (UI + MetaMask)            TEAM 3C SERVICE (agentlifecycle/app)          TEAM 3A CONTRACTS (Galileo)
 ─────────────────────────          ───────────────────────────────────          ───────────────────────────
 1 fill form (title, description,
   input text/CSV, bounty, deadline)
   POST /api/task-details  ───────▶  store details, return descriptionHash
 2 createTask(hash, deadline, bounty) ─────────────────────────────────────────▶ TaskCreated(taskId,…)
 3 approve(escrow, bounty); deposit ──────────────────────────────────────────▶ TaskFunded
                                    4 ChainMarketIndexer reads events (A)  ◀───
                                    5 LiveTaskFeed: Open task + details,
                                      hash check (A)
                                    6 WP2: LLM reads description → capability
                                      IDs → manifest check → judgement (LLM
                                      fallback table)
                                    7 WP3 prices bid (80%) → LiveTeamABidAdapter
                                      placeBid from the AGENT's wallet (A) ─────▶ BidPlaced
 8 sees bids (GET /api/tasks/{id}),
   acceptBid(taskId, bidder) ─────────────────────────────────────────────────▶ BidAccepted → InProgress
                                    9 AwardWatcher: our wallet won (B) ◀────────
                                   10 LocalCapabilityExecutor runs the agent's
                                      real handlers on the input (B)
                                   11 recordArtifact(taskId, resultHash) ──────▶ ArtifactRecorded
12 sees result, markComplete ─────────────────────────────────────────────────▶ TaskCompleted
                                   13 SettlementWatcher: settleTask (B) ────────▶ TaskSettled (81/9/10)
14 UI shows payout + tx links       BidSlotReleaser frees the bid slot (A)
```

Every arrow writes an event into the WP4 event store, so the UI can show the
full story of a task.

---

## 4. What Phase 0 already gives you (built and tested by the lead)

Phase 0 is **finished**. Use it; do not rewrite it. If you think it has a bug,
tell the lead with the failing command and output.

| File | Use it for |
|---|---|
| `chain/abi/*.json`, `chain/abi/README.md` | Team 3A ABIs + `galileo.json` (addresses, chain ID 16602, start block, 18 decimals), pinned to v0.1.0 |
| `chain/settings.py` | `load_chain_settings()` → `ChainSettings`; `load_local_env()` loads `agentlifecycle/.env` |
| `chain/client.py` | `TeamAChainClient` — every call to Team 3A (see 4.1) |
| `chain/errors.py` | `ChainRevertError(error_name)`, `ChainTransactionTimeout` (outcome unknown!), `ChainConnectionError` (safe to retry) |
| `wallet/local_wallet.py` | `LocalWallet` (sign tx, EIP-191 sign), `EnvWalletManager` (`wallet_for(agent_id)`), `env_var_for_agent`, `CREATOR_KEY_ENV`, `wallet_from_env` |
| `market/metadata.py` | `TaskDetails`, `TaskInput`, `TaskResult`, `content_hash`, `verify_details`, `SQLiteTaskDetailsStore` |
| `interfaces/market_index.py` | **Frozen** `MarketIndexReader` protocol, `IndexedTask`, `IndexedBid`, `IndexedAward`, `InMemoryMarketIndex` (test double) |
| `interfaces/task_executor.py` | **Frozen** `TaskExecutor` protocol, `ExecutionOutcome` |
| `bidding/models.py` | `BidPolicyConfig(environment="galileo", currency="TEST")` makes live proposals; receipts may be `environment="galileo"` |
| `runtime/runtime.py` | Accepts a receipt only from the task's own environment (`task.market_context["environment"]`); `cycle_interval_seconds`; decision events carry top-level `task_id` + `environment` |
| `check_galileo.py` | Read-only connection/wallet/log-range check; `--send-test-tx` |
| `smoke_test_llm.py` | Real LLM test; `--each-model` = pass/fail table of the fallback list |
| `tests/local_chain.py` | `LocalTeamAChain()` — Team 3A's real contracts on an in-process chain for tests (no gas, offline) |

### 4.1 `TeamAChainClient` cheat sheet

```python
from chain.client import TeamAChainClient
from chain.settings import load_chain_settings
client = TeamAChainClient.from_settings(load_chain_settings())

# reads (sync)                        # async: await client.aio.<same name>(...)
client.get_task(task_id)      -> ChainTask | None   # .status "Open"|"InProgress"|"Completed"|"Settled"
client.get_bid(task_id, addr) -> ChainBid | None
client.task_worker(task_id)   -> address | None
client.escrow_balance(task_id), client.token_balance(addr), client.native_balance(addr)
client.get_market_events(from_block, to_block) -> list[ChainEvent]  # ALL market events, one pass
client.safe_head()            -> latest block minus CHAIN_CONFIRMATIONS
client.to_units(Decimal("8")) / client.from_units(units)            # TEST has 18 decimals

# writes (each returns TxResult(tx_hash, block_number, events); raises ChainRevertError etc.)
client.create_task(wallet, description_hash, deadline, bounty_units) -> (TxResult, task_id)
client.approve_escrow(wallet, amount_units); client.deposit(wallet, task_id, amount_units)
client.place_bid(wallet, task_id, price_units, eta_seconds)
client.accept_bid(wallet, task_id, bidder); client.record_artifact(wallet, task_id, content_hash)
client.mark_complete(wallet, task_id); client.settle_task(wallet, task_id)
```

Errors you will meet, by `ChainRevertError.error_name`: `BidAlreadyExists`,
`InvalidStatusTransition` (task not Open), `NotTaskCreator`, `BidNotFound`,
`NoWorkerAssigned`, `TaskNotCompleted`, `InsufficientFunds`,
`NotAuthorizedRecorder`, `TransactionRejected` (node refused: usually **no
gas** in the wallet), `Reverted` (a `require` message). All were tested on
Team 3A's real contract code.

### 4.2 Event types (write exactly these `event_type` strings)

| event_type | Written by | Key fields |
|---|---|---|
| `decision_evaluated` | WP1 runtime (exists) | `agent_id, task_id, environment, decision{…required_capabilities…}` |
| `bid_submission_outcome`, `bid_submission_completed` | WP1 runtime (exists) | `agent_id, task_id, status, environment, receipt` |
| `bid_transaction` | Stream A bid adapter | `agent_id, task_id, tx_hash, price_units, environment="galileo"` |
| `bid_slot_released` | Stream A | `agent_id, task_id, task_status` |
| `award_received` | Stream B | `agent_id, task_id, worker, environment="galileo"` |
| `execution_started` / `execution_succeeded` / `execution_failed` | Stream B | `agent_id, task_id, capabilities, result_hash / error, environment="local"` |
| `artifact_recorded` | Stream B | `agent_id, task_id, result_hash, tx_hash, environment="galileo"` |
| `settlement_submitted` | Stream B | `agent_id, task_id, tx_hash, worker_amount_units, staker_amount_units, treasury_amount_units, environment="galileo"` |
| `settlement_blocked` | Stream B | `agent_id, task_id, reason` |

All events go through `SQLiteEventStore.write_event(dict)` (WP4).

---

## 5. Lead setup (do this BEFORE the streams start — about 1 hour)

### 5.1 Apply the patches

The lead received five patch files in one folder (`0001`–`0005`: LLM
fallback, Phase 0 foundation, Phase 0 event reader, Phase 0 refusal fix, this
manual). On Windows PowerShell:

```powershell
cd "<your accion-proj-team-3c folder>"     # quotes needed: paths have spaces
git status                      # must be clean
git switch wp4-final-integration
git pull
git switch -c final-integration
git config core.autocrlf true
# PowerShell does not expand *.patch for git, so list the files explicitly:
git am (Get-ChildItem "C:\path\to\patch-folder\*.patch" | Sort-Object Name | ForEach-Object { $_.FullName })
git log --oneline -6             # top 5 = the patches, then d6787bb (WP4)
cd agentlifecycle
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m pytest tests -q        # expect: all passed (281+)
git push -u origin final-integration
```

**Done when:** tests all pass and `final-integration` is on GitHub.
(If `git am` fails: `git am --abort` and send the error to the lead's chat.)

### 5.2 Create the wallets (4 keys)

```powershell
cd agentlifecycle
python -c "from eth_account import Account; [print(n, a.address, a.key.hex()) for n,a in [(n, Account.create()) for n in ['CREATOR','TEXT_ANALYST','SUMMARIZER','DATA_ANALYST']]]"
```

1. Copy `.env.example` to `.env` (same folder). Put the 4 keys into
   `CREATOR_WALLET_KEY`, `AGENT_WALLET_KEY_TEXT_ANALYST`,
   `AGENT_WALLET_KEY_SUMMARIZER`, `AGENT_WALLET_KEY_DATA_ANALYST`. Close the
   terminal afterwards (the keys were printed on screen).
2. **Never** commit `.env` (`git status` must not show it).
3. Send **only the 4 addresses** to Team 3A in the shared channel: "creator:
   0x…, agent text-analyst: 0x…, agent summarizer: 0x…, agent data-analyst:
   0x…. Please send 0G gas to all four and TEST tokens to the creator (e.g.
   200 TEST)."
4. Share the `.env` file with the 3 backend teammates **privately** (not in
   the repo, not in a group screenshot). Each needs the same keys.

### 5.3 Check Galileo and the LLM

```powershell
python check_galileo.py                 # read-only
python check_galileo.py --send-test-tx  # after Team 3A funded the creator
$env:GOOGLE_API_KEY = "<key>"           # or put it in .env
python smoke_test_llm.py --each-model   # pass/fail per model in the fallback table
python smoke_test_llm.py                # full two-step test with fallback
```

* Put the `CHAIN_LOG_CHUNK_BLOCKS` value that `check_galileo.py` suggests into `.env`.
* Put `CHAIN_INDEX_START_BLOCK` = (latest block printed) − 1000 into `.env`
  (so the indexer does not scan from Team 3A's deployment block).
* In `.env`, keep only models that showed PASS in `DECISION_LLM_FALLBACK_MODELS`
  and set `DECISION_LLM_MAX_RETRIES=0` (switch to the next model faster).

**Done when:** `check_galileo.py --send-test-tx` prints `ALL REQUIRED CHECKS
PASSED` and `smoke_test_llm.py` prints `SMOKE TEST PASSED` (record the output
in `docs/DEMO_RUN_LOG.md`).

### 5.4 Start Redis and create the stream branches

```powershell
docker start <your-redis-container>     # or however the team runs Redis
git switch final-integration
git switch -c stream-a-chain-market   ; git push -u origin stream-a-chain-market
git switch final-integration
git switch -c stream-b-work-settlement; git push -u origin stream-b-work-settlement
git switch final-integration
git switch -c stream-c-service-api    ; git push -u origin stream-c-service-api
git switch final-integration
git switch -c stream-d-ui             ; git push -u origin stream-d-ui
```

---

## 6. Work split (3 backend people in parallel, 1 UI person)

| Person | Stream | Owns ONLY these files | Uses (read-only) | Delivers |
|---|---|---|---|---|
| P1 | **A — Chain market** | `market/indexer.py`, `market/live_feed.py`, `market/bid_slots.py`, `bidding/live_adapter.py`, `tests/test_stream_a_*.py` | Phase 0, WP3 `bidding/engine.py` | Real task feed, real bids, freed bid slots |
| P2 | **B — Agents, work & settlement** | `runtime/team3c_capabilities.py`, `agents/team3c_agents.py`, `execution/*.py`, `seed_agents.py`, `tests/test_stream_b_*.py` | Phase 0, WP1 capability registry, WP4 event store | 3 real agents, awarded work done, result anchored, settlement |
| P3 | **C — Service & API** | `app/*.py`, `creator_cli.py`, `tests/test_stream_c_*.py`, `tests/test_e2e_local_chain.py`, `docs/FINAL_RUNBOOK.md`, `docs/DEMO_RUN_LOG.md` | everything (wires it) | One running service, HTTP API, creator CLI, E2E test; then helps P4 |
| P4 | **D — UI** | `src/**`, `package.json`, `package-lock.json`, `tsconfig.json`, `.env.local.example` | API contract (Section 9.3) | UI on real data + MetaMask creator actions |

**Why this is parallel:** the boundaries are frozen in Phase 0
(`interfaces/market_index.py`, `interfaces/task_executor.py`,
`market/metadata.py`) and in the API contract (Section 9.3). Stream B tests
with `InMemoryMarketIndex` until Stream A is merged. Stream C codes against
the class names in Sections 7–8 and uses fakes until A/B are merged. Stream D
uses the sample JSON in Section 9.3 until C runs.

**Git rules (everyone):**
1. Commit small and often on your own stream branch; message says **why**.
2. Before every push: `python -m pytest tests -q` — all must pass.
3. Never edit another stream's files. Need a change? Ask its owner.
4. Merge order into `final-integration` (lead does it, via pull requests):
   **A → B → C → D**. After each merge, all tests must pass.
5. Windows: `git config core.autocrlf true` once.

**Rough timeline:** Lead setup 1 h → Streams 4–6 h in parallel → Integration
on local chain 1 h → Live Galileo run + rehearsal 1–2 h.

---

## 7. Stream A — Chain market (Person 1)

**Goal:** the agents see real Team 3A tasks with their details, place real
bids from their own wallets, and free bid slots when tasks close.

### A1. `market/indexer.py` — `ChainMarketIndexer` (implements `MarketIndexReader`)

**Why:** reading the chain on every request is slow; one indexer reads new
events every few seconds into SQLite, and everyone reads from it.

```python
class ChainMarketIndexer:
    def __init__(self, client: TeamAChainClient,
                 database: str | Path = "data/team3c-market-index.sqlite3") -> None
    async def sync_once(self) -> int          # applies new events; returns how many
    async def run_forever(self, interval_seconds: float = 5.0,
                          stop_event: asyncio.Event | None = None) -> None
    # MarketIndexReader (exact signatures in interfaces/market_index.py):
    async def list_tasks(self, *, status=None, limit=100, offset=0) -> list[IndexedTask]
    async def get_task(self, task_id) -> IndexedTask | None
    async def list_bids(self, task_id) -> list[IndexedBid]
    async def awards_for(self, workers: list[str]) -> list[IndexedAward]
```

**How:**
1. SQLite tables: `cursor(id INTEGER PRIMARY KEY CHECK(id=1), last_block INTEGER)`,
   `seen_events(event_key TEXT PRIMARY KEY)`, `tasks(...)` with every
   `IndexedTask` field (`settlement` as JSON text), `bids(...)`, `awards(...)`.
   Copy the connection pattern of `market/metadata.py` (`:memory:` support,
   WAL, `asyncio.to_thread`).
2. `sync_once`: `head = client.safe_head()`. First run (no cursor): start at
   `settings.index_start_block` (`"latest"` → `head`; `None` →
   `settings.start_block`). Otherwise start at `last_block + 1`. If
   `start > head` return 0.
3. `events = client.get_market_events(start, head)` (one pass, chunked). For
   each event **in order**, skip if `event.key` is in `seen_events`, else apply
   and insert the key — **in one SQLite transaction per sync**, then save
   `last_block = head`.
4. Apply rules (task IDs lowercase, addresses checksummed — the client already
   normalises them):
   * `TaskCreated` → insert task: `creator, description_hash=args["descriptionHash"], deadline, bounty_units=args["bountyAmount"], status="Open", created_block=block`.
   * `TaskFunded` → `funded_units += args["amount"]` (per deposit, **not** cumulative).
   * `BidPlaced` → insert bid (`price`, `etaSeconds`, block, tx); `bid_count += 1`.
   * `BidAccepted` → `worker = args["worker"]`, `status = "InProgress"`; insert award `(task_id, worker, block, event.key)`.
   * `ArtifactRecorded` → `artifact_hash = args["contentHash"]`.
   * `TaskCompleted` → `status = "Completed"`.
   * `TaskSettled` → `status = "Settled"`, `settlement = {"worker", "workerAmount", "stakerAmount", "treasuryAmount"}` (amounts as **strings**).
   * `ProofSubmitted` → ignore today (Team 3B).
   * An event for a task you never saw created (e.g. created before your start block) → fetch `client.get_task(task_id)` once and insert it with the chain's current status.
5. `run_forever`: loop `sync_once`, catch `ChainConnectionError` (log, keep going), sleep `interval_seconds`, stop when `stop_event` is set.

**Acceptance tests** (`tests/test_stream_a_indexer.py`, using `LocalTeamAChain`):
fresh index is empty; after create+fund+2 bids+accept+complete+settle the
index shows each status in turn, `funded_units`, `bid_count == 2`, the award,
and the settlement amounts; running `sync_once` twice does not double-count;
a second indexer object on the same file continues from the cursor (no
duplicates); `start_block="latest"` ignores older tasks.

**Done when:** tests pass; on Galileo `sync_once()` returns without error and
`list_tasks()` shows a task created with `creator_cli.py` (Section 9.4).

### A2. `market/live_feed.py` — `LiveTaskFeed(TaskMarketplaceService)`

```python
class LiveTaskFeed(TaskMarketplaceService):
    def __init__(self, index: MarketIndexReader, details_store: SQLiteTaskDetailsStore,
                 client: TeamAChainClient) -> None
    async def get_available_tasks(self, agent_id: str) -> list[MarketplaceTask]
```

**How:** for every `index.list_tasks(status="Open", limit=200)`:
1. `details = await details_store.get_details(task.description_hash)`;
   `ValueError` (tampered) → skip the task and log a warning.
2. Build `MarketplaceTask(task_id=task.task_id, creator=task.creator,
   description_hash=task.description_hash, description=(details.description
   if details else None), deadline=task.deadline,
   bounty_amount=float(client.from_units(task.bounty_units)), status="open",
   funding_status=("funded" if task.fully_funded else "unfunded"),
   market_context={"environment": "galileo", "chain_id": client.settings.chain_id,
   "title": details.title if details else None, "bounty_units": str(task.bounty_units),
   "funded_units": str(task.funded_units), "currency": client.settings.token_symbol,
   "input_type": details.input.type if details and details.input else None})`.
3. **Never** put `details.input.content` into the task or `market_context`
   (the LLM sees `market_context`; input data is private and can be large).
4. Tasks without details stay in the list with `description=None` — WP2 then
   rejects them honestly with `requirements_unspecified`.

**Acceptance tests:** details found → description set, env `galileo`;
details missing → `description is None`; tampered details row → task skipped;
input content never appears in `model_dump_json()`; only Open tasks.

### A3. `bidding/live_adapter.py` — `LiveTeamABidAdapter` (implements `bidding.engine.SubmissionMarketplaceAdapter`)

```python
class LiveTeamABidAdapter:
    def __init__(self, client: TeamAChainClient, wallets: EnvWalletManager, *,
                 history_writer=None, eta_seconds: int = 3600) -> None
    async def submit_bid(self, proposal: BidProposal) -> BidSubmissionResult
    async def find_submission(self, agent_id, task_id, proposal_id) -> SubmissionLookupResult
    async def release_submission(self, agent_id, task_id, submission_id) -> bool   # return True
    # open_auction / close_auction / snapshot_active_submissions / finalize_auction:
    #   raise NotImplementedError("Auctions are decided on chain by the creator's acceptBid (Team 3A); WP3 auctions are simulation-only")
```

**Rules (read `bidding/engine.py` `submit_bid`/`_reconcile_attempt` first):**
* `wallet = wallets.wallet_for(proposal.agent_id)`; `price_units = client.to_units(proposal.bid_amount)`.
* Stable receipt for submit **and** lookup:
  `BidSubmissionReceipt(proposal_id=proposal.proposal_id, agent_id=…, task_id=…, submission_id=f"galileo:{task_id}:{wallet.address.lower()}", environment="galileo")`.
* `await client.aio.place_bid(wallet, task_id, price_units, eta_seconds)` →
  success → `SUBMITTED` + receipt; write `bid_transaction` event (tx hash).
* `ChainRevertError("BidAlreadyExists")` → this wallet already bid (e.g. after
  a restart): return `SUBMITTED` with the same receipt (no gas was spent: the
  revert happens at gas estimation).
* `InvalidStatusTransition` / `TaskNotFound` → `REJECTED`, reason
  `MARKETPLACE_REJECTED`, message = error name.
* `ChainTransactionTimeout` → `UNRESOLVED`, reason `SUBMISSION_OUTCOME_UNKNOWN`
  (the engine then calls `find_submission`).
* `ChainConnectionError`, `TransactionRejected` (no gas) or any other
  `ChainError` → `FAILED`, reason `ADAPTER_FAILURE`, message names the error.
* `find_submission`: `client.get_bid(task_id, wallet.address)` → bid exists →
  `FOUND` + the stable receipt; none → `NOT_FOUND`; `ChainError` → `UNKNOWN`
  with an issue.
* Composition (Stream C) creates the engine with
  `BiddingEngine(BidPolicyConfig(currency="TEST", environment="galileo"), adapter, adapter_timeout_seconds=45)`.
  Slower transactions are still safe: the engine reconciles with `getBid`.

**Acceptance tests** (`tests/test_stream_a_bid_adapter.py`, `LocalTeamAChain`,
a real `BiddingEngine` with `environment="galileo"`, `MarketplaceTask` with
`market_context={"environment":"galileo"}`): first bid → `SUBMITTED` and
`client.get_bid` shows it with price = 80% of bounty; second submit for the
same agent/task → `ALREADY_PENDING` from the engine; a **new engine** (restart)
submitting again → `SUBMITTED` via `BidAlreadyExists` with **no second
on-chain bid**; bid on an accepted task → `REJECTED`; no gas →
`FAILED` (the local test chain does not charge gas, so simulate it with
`unittest.mock.patch.object(client, "place_bid", side_effect=ChainRevertError("TransactionRejected", "insufficient funds"))`);
transaction timeout that really placed the bid → the adapter returns
`UNRESOLVED`, the engine immediately calls `find_submission` (FOUND) and the
engine's final answer is `SUBMITTED` (patch `place_bid` with a function that
calls the real one, then raises `ChainTransactionTimeout("0xabc")`);
`find_submission` FOUND/NOT_FOUND. (All of these were prototyped by the lead
against the real Bidding Engine and Team 3A's contracts — they behave exactly
like this.)

### A4. `market/bid_slots.py` — `BidSlotReleaser`

**Why (important):** WP3 limits each agent to 3 pending bids. On the real
chain nothing ever "finishes" a bid, so without this an agent stops bidding
after 3 tasks.

```python
class BidSlotReleaser:
    def __init__(self, bidding_engine: BiddingEngine, index: MarketIndexReader,
                 history_writer=None) -> None
    async def release_finished(self, agent_ids: list[str]) -> int
```

For each agent and each `receipt in bidding_engine.pending_bids(agent_id)`:
if `index.get_task(receipt.task_id)` exists and its status is **not** `Open`
(someone was accepted, or later states) →
`await bidding_engine.release_pending_bid(agent_id, receipt.task_id, receipt.submission_id)`
and write a `bid_slot_released` event. Return the number released.

**Acceptance test:** 3 bids fill the limit (4th → `DEFERRED`); creator accepts
one task; `release_finished` → 1; next bid → `SUBMITTED`.

**Stream A done when:** all A tests + all existing tests pass; on Galileo the
lead can run `creator_cli.py create` and see (via Stream C's service) a real
`BidPlaced` from an agent wallet on chainscan.

---

## 8. Stream B — Agents, work and settlement (Person 2)

**Goal:** three agents with real capabilities; when an agent wins, it does
the work, anchors the result, and collects payment.

### B1. Real capabilities — `runtime/team3c_capabilities.py`

Each handler: `async def name(payload: object) -> dict`, `payload` must be a
`str` (else `TypeError`), empty/blank → `ValueError("input is empty")`, pure
(no network, no files, no LLM), deterministic, standard library only.

| Capability ID | Real work (exact spec) | Output |
|---|---|---|
| `analyze_text` | already exists in `runtime/capabilities.py` (WP1) — import it, do not copy | `{"character_count", "word_count"}` |
| `extract_keywords` | lower-case; tokens = `re.findall(r"[a-z0-9']+", text)`; drop tokens shorter than 3 chars and English stop words (put a fixed list of ~100 common words in the module); count; sort by count desc then word asc; top 10 | `{"keywords": [{"word": str, "count": int}], "total_tokens": int, "method": "frequency"}` |
| `summarize_text` | sentences = `re.split(r"(?<=[.!?])\s+", text.strip())` (drop empty); word frequencies over non-stop-words (normalised by max); sentence score = sum of its word scores / number of its words; pick `k = min(3, max(1, ceil(0.3 * n)))` best, **keep original order** | `{"summary": str, "sentence_count": n, "sentences_selected": k, "method": "frequency-extractive"}` |
| `csv_statistics` | `csv.DictReader(io.StringIO(text))`; must have a header and ≥1 row (else `ValueError`); a column is numeric when every non-empty value parses as `float`; per numeric column: `count, mean, min, max, stdev` (`statistics.stdev` if count ≥ 2 else `0.0`), rounded to 6 decimals | `{"rows": int, "columns": [..], "numeric": {col: {...}}, "non_numeric": [..]}` |

**Acceptance tests** (`tests/test_stream_b_capabilities.py`): known inputs →
exact outputs (write them by hand), wrong type → `TypeError`, empty →
`ValueError`, CSV with a text column lists it in `non_numeric`, summary keeps
sentence order.

### B2. Agents and catalogue — `agents/team3c_agents.py`

```python
TEAM3C_CAPABILITY_CATALOGUE: CapabilityCatalogue   # decision_engine.task_reading.catalogue
TEAM3C_HANDLERS: dict[str, CapabilityHandler]      # id -> handler (4 entries)
def register_team3c_capabilities(registry: InMemoryCapabilityRegistry) -> None
def team3c_agent_definitions(wallets: EnvWalletManager) -> list[AgentDefinition]
```

Catalogue descriptions (the Task Reader LLM maps descriptions onto these —
use this exact wording):

* `analyze_text`: "Count the words and characters of a supplied plain-text input and return the totals."
* `extract_keywords`: "Find the most frequent meaningful keywords in a supplied plain-text input."
* `summarize_text`: "Produce a short extractive summary (the most important sentences) of a supplied plain-text input."
* `csv_statistics`: "Compute descriptive statistics (count, mean, min, max, standard deviation) for every numeric column of supplied CSV data."

Agents (`configuration={"max_concurrent_tasks": 2}`,
`wallet_address = wallets.wallet_for(agent_id).address`):

| agent_id | name | capability_manifest |
|---|---|---|
| `text-analyst` | Text Analyst Agent | `["analyze_text", "extract_keywords"]` |
| `summarizer` | Summarizer Agent | `["summarize_text", "analyze_text"]` |
| `data-analyst` | Data Analyst Agent | `["csv_statistics"]` |

(`text-analyst` and `summarizer` both have `analyze_text` on purpose: a
word-count task gets **two competing real bids**.)

**How to give an agent a NEW real capability later** (put this in the runbook):
(1) write a pure handler in `runtime/team3c_capabilities.py` + tests;
(2) add it to `TEAM3C_HANDLERS`; (3) add its ID + one-sentence description to
`TEAM3C_CAPABILITY_CATALOGUE`; (4) add the ID to the agent's manifest;
(5) restart the service — `initialize()` refuses a manifest entry without a
handler, so a typo fails loudly.

### B3. `seed_agents.py` (run from `agentlifecycle/`)

Loads `.env` (`load_local_env()`), connects to Redis
(`redis.asyncio.from_url("redis://localhost:6379", decode_responses=True)`),
and for each definition: if `registry.get(id)` is `None` → `register`;
otherwise `update` its `name`, `capability_manifest`, `configuration`,
`wallet_address` (keep other fields). Prints each agent's ID, manifest and
wallet **address**. Never prints keys.

### B4. `execution/local_executor.py` — `LocalCapabilityExecutor` (implements `TaskExecutor`)

```python
class LocalCapabilityExecutor:
    def __init__(self, capability_registry, details_store: SQLiteTaskDetailsStore,
                 manifests: Mapping[str, list[str]], *, clock=time.time) -> None
    async def execute(self, *, agent_id, worker_address, task_id,
                      required_capabilities, details) -> ExecutionOutcome
```

Steps: fail (`status="failed"`, short `error`) when: no required
capabilities; any required capability not in the agent's manifest or not
available in the registry; `details.input is None`. Otherwise run each
required capability **in the given order** on `details.input.content`,
collect `outputs[cap]`; any handler exception → failed with
`f"{cap}: {type(e).__name__}: {str(e)[:200]}"`. On success build
`TaskResult(task_id, agent_id, worker_address, capabilities, outputs,
produced_at=clock())`, `result_hash = await details_store.put_result(result)`,
return `ExecutionOutcome("succeeded", capabilities, result_hash)`.

### B5. `execution/award_watcher.py` — `AwardWatcher`

```python
class AwardWatcher:
    def __init__(self, *, client: TeamAChainClient, index: MarketIndexReader,
                 wallets: EnvWalletManager, agent_ids: list[str],
                 event_store: SQLiteEventStore, details_store: SQLiteTaskDetailsStore,
                 executor: TaskExecutor) -> None
    async def check_once(self) -> int        # number of tasks worked on
    async def run_forever(self, interval_seconds=5.0, stop_event=None) -> None
```

`check_once`, for each `award in await index.awards_for([our wallet addresses])`:
1. `agent_id` = the agent whose wallet is `award.worker`.
2. `ledger = await event_store.get_execution(task_id)`: status `completed` or
   `execution_failed` → skip; `artifact_pending` → only retry step 8; status
   `dispatching` and not in this object's in-memory "running" set → the
   process was interrupted → re-run from step 6 (handlers are pure, nothing
   was anchored yet).
3. **Check the chain, not only the index:** `task = await client.aio.get_task(task_id)`
   must be `InProgress`, and `await client.aio.task_worker(task_id)` must equal
   the agent's wallet. Otherwise skip.
4. **Funding rule (Team 3A HANDOFF §6):** `escrow_balance(task_id) >= task.bounty_units`,
   else write one `execution_waiting_for_funding` event (first time only) and skip.
5. `await event_store.claim_execution(task_id, agent_id)` must return True
   (else another loop has it). Write `award_received` and `execution_started`.
6. `details = await details_store.get_details(task.description_hash)` (None → fail).
   `required` = `decision["required_capabilities"]` of the **latest
   `decision_evaluated` event with `suitable == True`** for this agent and task
   (`event_store.list_events(agent_id=…, task_id=…, event_type="decision_evaluated")`).
   None found → fail "no recorded decision".
7. `outcome = await executor.execute(...)`. Failed → `execution_failed` event,
   `update_execution(task_id, status="execution_failed", detail={"error": …})`.
8. Succeeded → `await client.aio.record_artifact(wallet, task_id, outcome.result_hash)`
   → `artifact_recorded` + `execution_succeeded` events,
   `update_execution(status="completed", detail={"result_hash", "artifact_tx"})`.
   If `record_artifact` raises a `ChainError` → `update_execution(status="artifact_pending",
   detail={"result_hash": …})` and retry next round.

### B6. `execution/settlement_watcher.py` — `SettlementWatcher`

```python
class SettlementWatcher:
    def __init__(self, *, client, index, wallets, agent_ids, event_store) -> None
    async def check_once(self) -> int        # settlements sent
    async def run_forever(self, interval_seconds=5.0, stop_event=None) -> None
```

For tasks `await index.list_tasks(status="Completed", limit=500)` whose
`worker` is one of our wallets and `settlement is None`: confirm on chain
(`get_task(...).status == "Completed"`), then
`result = await client.aio.settle_task(worker_wallet, task_id)`; read the
`TaskSettled` event from `result.events` → `settlement_submitted` event with
the three amounts (strings). `ChainRevertError`: `TaskNotCompleted` → already
settled, skip; `InsufficientFunds` → `settlement_blocked` (at most once per
10 minutes per task); other → log and retry next round.

### B7. `execution/active_tasks.py`

```python
def make_active_task_counter(index: MarketIndexReader, wallets: EnvWalletManager):
    async def count(agent_id: str) -> int:   # tasks InProgress whose worker is this agent's wallet
```

Stream C passes it to `DecisionEngineFactory(..., active_task_counter=...)` so
WP2's `capacity_full` rule uses real awarded tasks (main manual Task 5.1).

**Acceptance tests** (`tests/test_stream_b_*.py`, `LocalTeamAChain` for the
chain + `InMemoryMarketIndex` for the index + `SQLiteEventStore(":memory:")` +
`SQLiteTaskDetailsStore(":memory:")`): award for our wallet → executes,
result stored, `artifact_hash` on chain equals the result hash, ledger
`completed`; same award again → no second execution; award for another wallet
→ ignored; unfunded task → waits; missing decision → `execution_failed`;
creator `mark_complete` → settlement watcher settles once and the agent's
TEST balance grows by 81% of the bounty; second check → nothing; counter
returns 1 while InProgress and 0 after completion.

**Stream B done when:** all B tests + existing tests pass; `python seed_agents.py`
registers 3 agents in Redis.

---

## 9. Stream C — Service, API and creator CLI (Person 3)

**Goal:** one command starts everything; the UI talks to one HTTP API; the
team can run the whole flow from a terminal.

### C1. `app/service.py` — `Team3CService`

```python
class Team3CService:
    @classmethod
    async def build(cls, *, model=None, **overrides) -> "Team3CService"  # always live (as built)
    async def start(self) -> None   # initialize + activate all agents, start background loop
    async def stop(self) -> None    # shutdown agents, stop loop
    # public attributes used by the API:
    # runtime, registry, client, wallets, events (SQLiteEventStore), details,
    # index, metrics (OutcomeMetrics), catalogue, agent_ids, mode
```

`build("live")` wires, in this order: `load_local_env()`;
`load_chain_settings()` + `TeamAChainClient.from_settings`; `EnvWalletManager()`;
`SQLiteEventStore(wp4_database_from_env())`; `SQLiteTaskDetailsStore(TEAM3C_MARKET_DATABASE)`;
`ChainMarketIndexer(client, TEAM3C_INDEX_DATABASE or "data/team3c-market-index.sqlite3")`;
`InMemoryCapabilityRegistry()` + `register_team3c_capabilities`; Redis
`RedisAgentRegistry`; agents = registered agents **that have a wallet key**;
`DecisionEngineFactory.from_configuration(capability_catalogue=TEAM3C_CAPABILITY_CATALOGUE, active_task_counter=make_active_task_counter(index, wallets))`;
`LiveTeamABidAdapter(client, wallets, history_writer=events)`;
`BiddingEngine(BidPolicyConfig(currency=settings.token_symbol, environment="galileo"), adapter, adapter_timeout_seconds=45)`;
`AgentRuntime(registry, marketplace=LiveTaskFeed(index, details, client), decision_engine_factory=factory, bidding_engine=BiddingEngineBidManager(engine), capability_registry=capabilities, history_writer=events, execution_dispatcher=<object whose async dispatch() raises RuntimeError("Work runs through AwardWatcher after BidAccepted")>, cycle_interval_seconds=float(AGENT_CYCLE_SECONDS or 10))`;
`LocalCapabilityExecutor`, `AwardWatcher`, `SettlementWatcher`, `BidSlotReleaser`.

`start()`: **(important)** a new process has no agent objects, so first set
every agent whose stored state is not `REGISTERED` back to `REGISTERED`
(`registry.update`) — `initialize()` requires REGISTERED and `activate()`
requires INACTIVE. Then `initialize_agent` + `activate_agent` for each. Then
one background loop every 5 s, **sequentially**: `index.sync_once()` →
`slots.release_finished(agent_ids)` → `award.check_once()` →
`settlement.check_once()`; catch and log each error, never crash the loop.

*(As built: there is no `build("simulation")`. The offline fallback is the
same live service pointed at Team 3A's contracts on a local Hardhat node —
see `FINAL_RUNBOOK.md` §10.)*

### C2. `app/api.py` — FastAPI (`uvicorn app.api:app --port 8000`, from `agentlifecycle/`)

FastAPI `lifespan`: `service = await Team3CService.build(); await service.start()`;
on exit `await service.stop()`. CORS allow `http://localhost:3000`. All
errors as `{"code": str, "message": str}` (same style as Team 3A's wrapper).
Amounts are **strings** in human units ("8.00") plus `*_units` strings.
`RuntimeError` from a lifecycle action → **409** `InvalidTransition`; unknown
agent/task → **404**.

### C3. API contract (FROZEN — the UI is built against this)

| Method & path | Response (JSON) |
|---|---|
| `GET /api/health` | `{"status":"ok","mode":"live","chain_id":16602,"latest_block":123,"indexed_block":120,"agents_active":3}` |
| `GET /api/config` | `{"mode","chain_id","rpc_url","explorer_url":"https://chainscan-galileo.0g.ai","contracts":{"TaskManager","EscrowContract","SettlementContract","Token"},"token":{"symbol":"TEST","decimals":18}}` |
| `GET /api/capabilities` | `{"capabilities":[{"id","description"}]}` |
| `POST /api/task-details` body = `TaskDetails` JSON | `{"description_hash":"0x…","details":{…}}` (400 if invalid) |
| `GET /api/task-details/{description_hash}` | `TaskDetails` JSON or 404 |
| `GET /api/tasks?status=Open&creator=0x…&limit=50&offset=0` | `{"tasks":[TaskSummary]}` newest first |
| `GET /api/tasks/{task_id}` | `{"task":TaskSummary,"details":TaskDetails\|null,"bids":[Bid],"decisions":[Decision],"execution":Ledger\|null,"results":[Result],"settlement":Settlement\|null,"events":[Event]}` |
| `GET /api/agents` | `{"agents":[AgentView]}` |
| `GET /api/agents/{agent_id}` | `AgentView` + `"metrics": <OutcomeMetrics.snapshot>, "recent_events":[Event]` |
| `POST /api/agents/{agent_id}/{action}` action ∈ initialize, activate, pause, resume, shutdown | `{"agent_id","state"}` |
| `GET /api/events?agent_id=&task_id=&event_type=&limit=100` | `{"events":[Event]}` newest first |
| `GET /api/metrics?agent_id=` | `OutcomeMetrics.snapshot()` |

Shapes (`null` allowed where marked):

```json
TaskSummary = {"task_id":"0x…64","title":"Word count"|null,"description":"…"|null,"has_details":true,
  "creator":"0x…","description_hash":"0x…","deadline":1794846499,"bounty":"10","bounty_units":"10000000000000000000",
  "funded":"10","fully_funded":true,"status":"Open|InProgress|Completed|Settled","worker":"0x…"|null,
  "worker_agent_id":"summarizer"|null,"bid_count":2,"artifact_hash":"0x…"|null,"created_block":123,"environment":"galileo"}
Bid = {"bidder":"0x…","agent_id":"text-analyst"|null,"price":"8","price_units":"…","eta_seconds":3600,"tx_hash":"0x…","block_number":124}
Decision = {"agent_id","suitable":true,"match_score":0.9,"rejection_reasons":[],"required_capabilities":["analyze_text"],"reasoning":"…","model":"gemini:gemini-3.8-flash"|null}
Result = {"result_hash":"0x…","agent_id","capabilities":[…],"outputs":{…},"executed_by":"local","produced_at":1794846000.0}
Settlement = {"worker":"0x…","worker_amount":"8.1","staker_amount":"0","treasury_amount":"1.9"}
AgentView = {"agent_id","name","state","capability_manifest":[…],"wallet_address":"0x…",
  "balances":{"native":"0.5","token":"12.4"}|null,"active_tasks":1}
Event = the stored event dict (has "event_type","agent_id","task_id","environment",…, "occurred_at")
Ledger = SQLiteEventStore.get_execution(...) result
```

`decisions` come from `decision_evaluated` events of that task (the event's
`decision` dict). `model`: the event does not contain it; take it from
`service.runtime.agents[agent_id].decision_engine.history.recent()` — the
`DecisionRecord` with this `task_id` has `metadata["model"]` (the model that
actually answered, thanks to the fallback table). If the agent was restarted
since (history is in memory), return `null`. `results` from
`details.results_for_task`. `worker_agent_id`/`agent_id` = the agent whose
`wallet_address` matches (case-insensitive).

### C4. `creator_cli.py` (test tool, uses `CREATOR_WALLET_KEY`)

```
python creator_cli.py create --title "Word count" --description "Count the words…" --input-file sample.txt --input-type text --bounty 10 --deadline-minutes 120
python creator_cli.py fund TASK_ID --amount 10          # approve + deposit
python creator_cli.py bids TASK_ID                      # from the chain (get_events BidPlaced)
python creator_cli.py accept TASK_ID BIDDER_ADDRESS
python creator_cli.py complete TASK_ID                  # markComplete
python creator_cli.py show TASK_ID                      # get_task, escrow, worker, artifact
```

`create` stores details in the **same** `SQLiteTaskDetailsStore` file the
service uses (or calls `POST /api/task-details` when `--api http://…` is
given), then `create_task`; prints task ID + tx hash + chainscan link
(`{explorer}/tx/{hash}`). Every command prints tx hashes.

### C5. Tests

* `tests/test_stream_c_api.py` — FastAPI `TestClient` with a service built on
  fakes (`InMemoryMarketIndex`, `:memory:` stores): every endpoint's shape,
  404/409 errors, `POST /api/task-details` hash equals `content_hash`.
* `tests/test_e2e_local_chain.py` — **the integration proof** (write it as
  soon as A and B are merged): `LocalTeamAChain`, real `ChainMarketIndexer`,
  `LiveTaskFeed`, `LiveTeamABidAdapter`, `BiddingEngine`, `AgentRuntime` with
  the 3 agents (in-memory registry like `demo_decision_engine.py`), a
  scripted fake LLM (`tests/fake_models.py`) that reads "count the words" as
  `analyze_text`, `AwardWatcher`, `SettlementWatcher`. Flow: creator creates +
  funds a word-count task → run cycles → **two** `BidPlaced` on chain
  (text-analyst, summarizer) → creator accepts text-analyst → watcher executes,
  `artifactHash` on chain = stored result hash, result `word_count` correct →
  creator `mark_complete` → settled, agent balance +81% → bid slots released.

### C6. Docs

`docs/FINAL_RUNBOOK.md`: install, `.env`, Redis, `seed_agents.py`,
`uvicorn app.api:app --port 8000`, `npm run dev`, CLI commands, the
"add a capability" recipe (Section 8 B2), troubleshooting (Section 13).
`docs/DEMO_RUN_LOG.md`: the live run's outputs and transaction hashes.

**Stream C done when:** `uvicorn app.api:app` starts in live mode with 3 ACTIVE
agents; all endpoints answer; E2E test passes. **Then help Stream D**
(wagmi creator actions, Section 10 D4), since that is the largest UI part.

---

## 10. Stream D — UI (Person 4, helped by Person 3 after C is done)

**Goal:** the existing Next.js UI shows real data and lets a creator use
MetaMask on Galileo. Work in `src/`. Keep the existing look (Tailwind,
`components/ui.tsx`).

### D1. Setup

```powershell
cd <repo root>
npm install wagmi@3 viem@2 @tanstack/react-query@5
```

1. In `tsconfig.json` change `"target": "ES2017"` to `"target": "ES2020"`
   (**required**: token amounts use `BigInt` literals like `0n`; ES2017 fails
   with TS2737 — verified).
2. Create `.env.local` (git-ignored) from a new `.env.local.example`:
   `NEXT_PUBLIC_API_URL=http://localhost:8000`.
3. Contract addresses: read them once from `GET /api/config` (preferred), or
   copy from `agentlifecycle/chain/abi/galileo.json` into `src/config/contracts.ts`.
   ABIs: copy only the functions/events you use (`createTask`, `acceptBid`,
   `markComplete`, `TaskCreated`, ERC-20 `approve`/`balanceOf`, Escrow
   `deposit`) as `as const` arrays in `src/config/abi.ts`.

### D2. wagmi (verified to type-check with wagmi 3.7 / viem 2.57 / React 19)

`src/config/wagmi.ts`:

```ts
import { http, createConfig } from "wagmi";
import { injected } from "wagmi/connectors";
import { defineChain } from "viem";
export const galileo = defineChain({
  id: 16602, name: "0G Galileo Testnet",
  nativeCurrency: { name: "0G", symbol: "0G", decimals: 18 },
  rpcUrls: { default: { http: ["https://evmrpc-testnet.0g.ai"] } },
  blockExplorers: { default: { name: "Chainscan", url: "https://chainscan-galileo.0g.ai" } },
  testnet: true,
});
export const config = createConfig({
  chains: [galileo], connectors: [injected()], transports: { [galileo.id]: http() }, ssr: true,
});
declare module "wagmi" { interface Register { config: typeof config } }
```

`src/components/Providers.tsx` (`"use client"`): `WagmiProvider` +
`QueryClientProvider` (create the `QueryClient` with `useState`). Wrap
`<Shell>` with it in `src/app/layout.tsx`.

Hooks to use (wagmi v3 names): `useConnection` (address, chainId,
isConnected), `useConnect` + `useConnectors`, `useDisconnect`,
`useSwitchChain`, `useWriteContract` (`writeContractAsync`),
`useReadContract`, `useBalance`; from `wagmi/actions`:
`waitForTransactionReceipt(config, { hash })`; from `viem`: `parseUnits`,
`formatUnits`, `parseEventLogs`. `injected()` works with the MetaMask browser
extension. If MetaMask does not know Galileo, add it manually: network name
"0G Galileo Testnet", RPC `https://evmrpc-testnet.0g.ai`, chain ID 16602,
symbol 0G, explorer `https://chainscan-galileo.0g.ai`.

### D3. Replace mock data page by page (`src/lib/api.ts` = typed fetch helpers for Section 9.3)

| Page | Data source | Notes |
|---|---|---|
| `components/Shell.tsx` | wagmi | real Connect/Disconnect button, network badge "0G Galileo" (red "Wrong network → Switch" when chainId ≠ 16602), short address |
| `/` (`app/page.tsx`) | `/api/tasks`, `/api/agents`, `/api/events?limit=10`, `/api/metrics` | stats computed from real lists; activity = recent events in plain words |
| `/marketplace` | `/api/tasks` | status filter = Open/InProgress/Completed/Settled; search title/description; bounty shown as "10 TEST"; remove fake categories |
| `/tasks/[id]` | `/api/tasks/{id}` (poll every 5 s) | details + input preview (first 300 chars); timeline: Open → Bids → Accepted → Work delivered (local, not verifiable) → Completed → Settled; bids with agent names + tx links; **decisions** ("why each agent did or did not bid": reasons, capabilities, model); result outputs; settlement amounts; creator buttons (D4) |
| `/my-tasks` | `/api/tasks?creator=<connected address>` | "Create task" button → `/tasks/new` |
| `/tasks/new` (new) | form | D4 create flow |
| `/agents`, `/agents/[id]` | `/api/agents`, `/api/agents/{id}` | manifest as badges, wallet + balances, state, lifecycle buttons (POST actions), metrics ("No outcome data yet" when a rate is `null`), recent events |
| `/wallet` | wagmi `useBalance` + TEST `balanceOf` for the connected address | link to chainscan address page |
| `/analytics` | `/api/metrics` | numbers with sample size; never show 0% for `null` |
| `/settings` | `/api/config` | contracts, chain, mode |

At the end `src/data/mockData.ts` must not be imported anywhere
(`git grep mockData src` → nothing); then delete it.

### D4. Creator actions (MetaMask) — exact order

**Create** (`/tasks/new`): form → `POST /api/task-details` with
`{"title","description","input":{"type":"text"|"csv","content"},"created_by":address}`
→ `description_hash` → `writeContractAsync(createTask[hash, deadline, parseUnits(bounty,18)])`
→ `waitForTransactionReceipt` → `parseEventLogs({abi, eventName:"TaskCreated", logs})[0].args.taskId`
→ `approve(EscrowContract, amount)` → wait → `deposit(taskId, amount)` → wait →
go to `/tasks/{taskId}`. Show each tx hash as a chainscan link; show the
TEST balance before submitting (Requirement 7.4: block if too low).
**Accept** (task page, creator only, status Open): button per bid →
`acceptBid(taskId, bidder)`. **Mark complete** (creator only, status
InProgress, at least one result shown): `markComplete(taskId)`. Settlement
then happens automatically (agent's watcher); show it when `settlement` appears.
Errors: show the wallet/contract message and a Retry button (Requirement 7.7).
The UI never asks for or stores a private key.

**Stream D done when:** a full create → fund → (agents bid) → accept → (work)
→ complete → (settled) run works from the browser on Galileo, every page uses
real data, `npm run build` and `npm run lint` pass.

---

## 11. Integration and the live run (everyone, lead coordinates)

1. Lead merges A → B → C → D into `final-integration` (pull requests), runs
   `python -m pytest tests -q` after each merge (all pass) and
   `python -m pytest tests/test_e2e_local_chain.py -v` after C.
2. Live preparation: Team 3A funded the 4 wallets (`check_galileo.py` shows
   0G on all, TEST on the creator); `.env` has `CHAIN_INDEX_START_BLOCK`;
   Redis running; `python seed_agents.py`.
3. Start: terminal 1 `uvicorn app.api:app --port 8000` (from
   `agentlifecycle`), terminal 2 `npm run dev` (repo root). Open
   `http://localhost:3000`, connect MetaMask with the **creator** account
   (import `CREATOR_WALLET_KEY` into MetaMask; do not use the CLI with the
   creator at the same time — nonce clash).
4. Demo tasks (bounty 10 TEST each, deadline 2 h):
   * **T1 word count** — "Count the words and characters in the attached text and report the totals." input: a paragraph → expect bids from **text-analyst and summarizer**.
   * **T2 summary** — "Write a short extractive summary (the most important 2–3 sentences) of the attached meeting notes." → **summarizer**.
   * **T3 CSV stats** — "Compute descriptive statistics (count, mean, min, max, standard deviation) for each numeric column of the attached CSV sales data." input CSV → **data-analyst**.
   * **T4 out of scope** — "Translate the attached text into French." → **no bids** (decisions show `capability_missing`).
5. For T1: accept text-analyst's bid → result appears (word count) → mark
   complete → settlement appears; check the agent's TEST balance rose by 8.1
   (81% of 10). Copy every tx hash into `docs/DEMO_RUN_LOG.md`.
6. Restart test: stop uvicorn mid-way, start again → no duplicate bids
   (chainscan), work continues.

**Fallbacks:** chain/RPC down → Team 3A's contracts on a local Hardhat node
(`FINAL_RUNBOOK.md` §10; clearly say "local copy of Team 3A's contracts"); LLM down → fallback table; all LLMs down → agents stay ACTIVE
and retry (WP1 backoff), say so honestly.

---

## 12. Demo truth table (say exactly this)

| Thing shown | Real or simulated |
|---|---|
| Task, escrow, bids, acceptance, artifact hash, completion, settlement | **Real** Team 3A contracts on 0G Galileo (tx hashes) |
| Agent decision (description reading + judgement) | **Real** LLM (fallback table), code rules |
| Bid price | **Real** deterministic WP3 policy (80% of bounty) |
| The work (word count, keywords, summary, CSV stats) | **Real** local capability handlers — **not verifiable** (no TEE/zkML yet) |
| Completion | Creator's manual `markComplete` after reviewing the result (Team 3A's fallback); Team 3B proofs = next week |
| Negotiation / auctions | Simulation only (Team 3A has no such contract functions) |

---

## 13. Troubleshooting

| Symptom | Cause → fix |
|---|---|
| `TransactionRejected … insufficient funds` | wallet has no 0G gas → ask Team 3A to fund the address from `check_galileo.py` |
| `InsufficientFunds` on settle | escrow < bounty → creator must `deposit` the full bounty |
| `BidAlreadyExists` in logs | normal after a restart; the adapter treats it as already bid |
| No bids at all | details missing (`has_details=false`) → task created outside our UI/CLI; or LLM down (check events `decision_cycle_skipped`); or agent capacity full |
| Agent stopped bidding after 3 tasks | BidSlotReleaser not running (Stream A4 / service loop) |
| `Cannot initialize agent in state …` | service start must reset stored states to REGISTERED (Stream C1) |
| UI: TS2737 BigInt error | `tsconfig.json` target must be ES2020 |
| UI shows wrong network | MetaMask on another chain → Switch button / add Galileo manually |
| eth_getLogs errors | lower `CHAIN_LOG_CHUNK_BLOCKS` (value from `check_galileo.py`) |
| Indexer very slow at first start | set `CHAIN_INDEX_START_BLOCK` near the current block |
| LLM 503 / 429 | fallback table switches models; check `smoke_test_llm.py --each-model` |

---

## Appendix A. Environment variables (agentlifecycle/.env)

See `agentlifecycle/.env.example` — every variable is explained there:
LLM (`DECISION_LLM_*`, `GOOGLE_API_KEY`, `DECISION_LLM_FALLBACK_MODELS`),
chain (`TEAM3A_RPC_URL`, `CHAIN_CONFIRMATIONS`, `CHAIN_LOG_CHUNK_BLOCKS`,
`CHAIN_TX_TIMEOUT_SECONDS`, `CHAIN_INDEX_START_BLOCK`), wallets
(`CREATOR_WALLET_KEY`, `AGENT_WALLET_KEY_*`), service (`AGENT_CYCLE_SECONDS`,
`TEAM3C_MARKET_DATABASE`, `TEAM3C_INDEX_DATABASE`, `WP4_EVENT_DATABASE`,
`REDIS_URL`). UI: `.env.local` from `.env.local.example` (`NEXT_PUBLIC_*`).

## Appendix B. Verification already done for Phase 0 (16 Nov 2026)

* Team 3A contracts compiled from their source (solc 0.8.20, optimizer 200,
  shanghai) — ABI identical to Team 3A's `exports/`.
* Full lifecycle via `TeamAChainClient` on an in-process chain **and** over
  HTTP on a Hardhat node: create, approve, deposit, placeBid, duplicate bid
  refused, acceptBid, recordArtifact, markComplete, settleTask (worker 81,
  treasury 19 with an empty staking pool), second settle refused; chunked
  event reading; EIP-1559 fees filled automatically; EIP-191 signatures
  recover to the wallet.
* `check_galileo.py --send-test-tx` against a Hardhat deployment: all checks pass.
* LLM fallback: 12 tests (busy primary → backup, 429/404 switch, bad key and
  schema errors do not switch, all busy → retryable error) + `--each-model` table.
* wagmi 3.7 / viem 2.57 sample (connect, switch chain, createTask, parse
  TaskCreated, approve, deposit, acceptBid) type-checks with TypeScript 5;
  fails with ES2017 target (hence D1).
* 281 tests pass on Python 3.11 and 3.13; Redis scripts pass.
* **Not yet verified (needs the team's funded wallets):** transactions on
  the real Galileo network. `check_galileo.py --send-test-tx` is the first
  real-network check — run it in Section 5.3.
