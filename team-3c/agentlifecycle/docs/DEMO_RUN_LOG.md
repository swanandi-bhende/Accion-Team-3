# Team 3C — Demo Run Log

Fill this in **during** the live run (`FINAL_RUNBOOK.md` steps 4–8). Paste
real outputs and real transaction hashes only — never type a value you did
not see. **Never paste a private key.** Addresses are fine.

| Field | Value |
|---|---|
| Date / time | |
| Network | 0G Galileo (16602) / local Hardhat fallback (31337) — circle one |
| Branch + commit (`git log --oneline -1`) | |
| Person running backend / UI / chainscan / log | |

## 1. Pre-checks

**`python check_galileo.py --send-test-tx`** (paste the full output):

```text

```

**`python smoke_test_llm.py --each-model`** (paste the table):

```text

```

**`python smoke_test_llm.py`** (last 5 lines):

```text

```

**`python -m pytest tests -q`** (last line): ``

**`python seed_agents.py`** (paste):

```text

```

**`/api/health`** (paste JSON): ``

## 2. Wallets (addresses only)

| Role | Address | 0G gas before | Token before | Token after |
|---|---|---|---|---|
| Creator | | | | |
| text-analyst | | | | |
| summarizer | | | | |
| data-analyst | | | | |

## 3. Tasks

Repeat this block for each task (Word count, CSV statistics, the "no bid" task).

### Task: ____________

| Step | Who | Tx hash (chainscan link) | Block | Note |
|---|---|---|---|---|
| createTask | creator | | | task ID: |
| approve | creator | | | |
| deposit | creator | | | amount: |
| placeBid | | | | price: |
| placeBid | | | | price: |
| acceptBid | creator | | | winner: |
| recordArtifact | winner | | | result hash: |
| markComplete | creator | | | |
| settleTask | winner agent | | | worker got: |

Decisions shown in the UI (agent → bid / no bid, reason, model that answered):

-
-
-

Result shown (short):

## 4. Restart test

| Check | Result |
|---|---|
| Stopped uvicorn at (time) | |
| Agents ACTIVE again after restart | yes / no |
| Any duplicate `placeBid` on chainscan | yes / no |
| Unfinished work continued | yes / no / nothing was pending |

## 5. Problems seen and what we did

| Time | Symptom | Fix (runbook §11 row) | Worked? |
|---|---|---|---|
| | | | |

## 6. Honest limits stated in the demo (tick)

- [ ] Work runs locally on the agent's machine — **not verifiable** yet (Team 3B next week)
- [ ] Completion is the creator's `markComplete` after review (Team 3A's fallback)
- [ ] Negotiation / auctions are simulation-only (no contract functions for them)
- [ ] The LLM is a free-tier demo stand-in with a fallback table
- [ ] If the local fallback was used: "local copy of Team 3A's contracts"
