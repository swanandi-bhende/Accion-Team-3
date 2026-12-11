# Team 3C — Final Runbook (set up, run, demo)

16 November 2026 · branch `final-integration` · Windows PowerShell

**Everything is already coded and tested** (Streams A–D of
`FINAL_INTEGRATION_MANUAL.md`). Nobody needs to write code. This runbook is
how the team installs, configures, checks and demonstrates it. Follow the
steps in order; each ends with a **Check** — do not continue until it is true.

> Paths with spaces need quotes in PowerShell. `<repo>` below means your
> `accion-proj-team-3c` folder. Run Python commands from `<repo>\agentlifecycle`
> with the virtual environment active (`.venv\Scripts\Activate.ps1`).

---

## 0. What runs where

| Piece | Command | Port |
|---|---|---|
| Redis (agent registry) | Docker / your existing Redis | 6379 |
| Team 3C service + API (all 4 parts, 3 agents) | `python -m uvicorn app.api:app --port 8000` | 8000 |
| UI | `npm run dev` (repo root) | 3000 |
| Team 3A contracts | already deployed on 0G Galileo by Team 3A | — |
| LLM | Gemini free tier (demo stand-in) with fallback table | — |

---

## 1. Get the code (one person, then everyone pulls)

```powershell
cd "<repo>"
git status                                   # must be clean
git config core.autocrlf true
git switch wp4-final-integration
git pull
git switch -c final-integration
git am (Get-ChildItem "C:\path\to\patches\*.patch" | Sort-Object Name | ForEach-Object { $_.FullName })
git log --oneline -12                        # 11 new commits on top of d6787bb
git push -u origin final-integration
```

Everyone else: `git fetch` then `git switch final-integration`.

**Check:** `git log --oneline -1` shows "Docs: final runbook…" (the newest patch).

## 2. Install (every person who runs something)

```powershell
cd "<repo>\agentlifecycle"
.venv\Scripts\Activate.ps1          # create first if missing: python -m venv .venv
pip install -r requirements-dev.txt
python -m pytest tests -q
cd ..
npm install
```

**Check:** pytest prints `… passed` with **0 failed** (about 300 tests,
including `test_e2e_local_chain.py`, which runs the whole system against
Team 3A's real contract code on a private test chain). `npm install` ends
without errors.

## 3. Wallets and `.env` (lead, once)

```powershell
cd "<repo>\agentlifecycle"
python -c "from eth_account import Account; [print(n, a.address, a.key.hex()) for n,a in [(n, Account.create()) for n in ['CREATOR','TEXT_ANALYST','SUMMARIZER','DATA_ANALYST']]]"
copy .env.example .env
notepad .env
```

In `.env` fill: `CREATOR_WALLET_KEY`, `AGENT_WALLET_KEY_TEXT_ANALYST`,
`AGENT_WALLET_KEY_SUMMARIZER`, `AGENT_WALLET_KEY_DATA_ANALYST` (the keys
printed above) and `GOOGLE_API_KEY`. Close and reopen the terminal (the keys
were on screen). `git status` must **not** list `.env`.

Send **only the 4 addresses** to Team 3A: "Please send 0G gas to all four and
TEST tokens (e.g. 200) to the creator." Share `.env` privately with the
teammates who run the backend — never in the repo or a group chat screenshot.

**Check:** `git status` is clean; Team 3A confirmed the transfer.

## 4. Check Galileo, wallets and the LLM

```powershell
python check_galileo.py
```

1. Copy the suggested `CHAIN_LOG_CHUNK_BLOCKS` into `.env` (if it suggests one).
2. Note the printed **latest block** and set `CHAIN_INDEX_START_BLOCK` in
   `.env` to that number minus 1000 (the indexer then does not scan from
   Team 3A's deployment block).
3. When all 4 wallets show 0G gas: `python check_galileo.py --send-test-tx`.

```powershell
python smoke_test_llm.py --each-model     # table: PASS/FAIL per model
python smoke_test_llm.py                  # full two-step LLM test
```

Keep only PASS models in `DECISION_LLM_FALLBACK_MODELS` and set
`DECISION_LLM_MAX_RETRIES=0`.

**Check:** `ALL REQUIRED CHECKS PASSED` (with `--send-test-tx`) and
`SMOKE TEST PASSED`. Paste both outputs into `docs/DEMO_RUN_LOG.md`.

## 5. Register the agents

Start Redis, then:

```powershell
python seed_agents.py
```

**Check:** three lines `registered text-analyst / summarizer / data-analyst`
with their wallet addresses (same as in step 3).

## 6. Start the service (terminal 1)

```powershell
cd "<repo>\agentlifecycle"
.venv\Scripts\Activate.ps1
python -m uvicorn app.api:app --port 8000
```

Open http://localhost:8000/api/health in a browser.

**Check:** `"agents_active": 3` and `indexed_block` close to `latest_block`.
If an agent is not active, http://localhost:8000/api/agents shows its
`start_error`.

## 7. Start the UI (terminal 2)

```powershell
cd "<repo>"
copy .env.local.example .env.local      # defaults point to Galileo + localhost:8000
npm run dev
```

MetaMask: import `CREATOR_WALLET_KEY` as an account (Import account → paste
the key). Open http://localhost:3000, click **Connect Wallet**, then
**Switch** if asked (or add the network by hand: name "0G Galileo Testnet",
RPC `https://evmrpc-testnet.0g.ai`, chain ID 16602, symbol 0G, explorer
`https://chainscan-galileo.0g.ai`).

**Check:** home page shows 3 ACTIVE agents; Wallet page shows your TEST balance.

## 8. The live demo (about 10 minutes)

1. **Post a Task** → click the **Word count** example → bounty 10 → *Create &
   fund task*. MetaMask asks 3 times: createTask, approve, deposit. You land
   on the task page.
2. Within ~30 s **two bids** appear (Text Analyst and Summarizer, 8 TEST
   each); "Why each agent did or did not bid" shows the Data Analyst passed
   (`capability_missing`). Click a bid's tx link → chainscan shows the real
   `placeBid`.
3. Click **Accept** on the Text Analyst bid (MetaMask once).
4. The result appears (word and character count), labelled *executed locally ·
   not verifiable* and *hash anchored on chain*.
5. Click **Mark complete** (MetaMask once). Within ~30 s: **Settled on chain**
   — the agent received **8.1 TEST** (81%; with nobody staking, the 9%
   staker share goes to the treasury: 1.9).
6. Optional: post the **CSV statistics** example (Data Analyst bids) and a
   task "Translate the attached text into French" (nobody bids —
   decisions show why).
7. Restart test: stop uvicorn (Ctrl+C), start again — no duplicate bids
   appear on chainscan; agents come back ACTIVE.

Copy every transaction hash into `docs/DEMO_RUN_LOG.md`.

### What to say (truth table)

| Shown | Real or not |
|---|---|
| Task, escrow, bids, acceptance, result hash, completion, payment | **Real** Team 3A contracts on 0G Galileo |
| Agent decision | **Real** LLM reading + code rules (fallback table) |
| Bid price | **Real** WP3 rule: 80% of bounty |
| The work (counts, keywords, summary, CSV stats) | **Real** local capabilities — **not verifiable** yet |
| Completion | Creator's `markComplete` after reviewing (Team 3A's fallback); Team 3B proofs next week |
| Negotiation / auctions | Simulation only (no contract functions for them) |

## 9. Work split for tomorrow (4 people, mostly parallel)

| Person | Job | Done when |
|---|---|---|
| P1 — Chain & wallets | Steps 3–4 (wallets, Team 3A funding, `check_galileo.py`), watches chainscan during the demo | Galileo checks pass, all wallets funded |
| P2 — Agents & LLM | Steps 4 (LLM part), 5, 6; watches `/api/agents` and the uvicorn log; restart test | 3 agents ACTIVE, smoke test passed |
| P3 — UI (+ MetaMask) | Step 7; drives the demo clicks (step 8) | Full demo once without help |
| P4 — Demo owner | Writes `docs/DEMO_RUN_LOG.md`, rehearses the truth table, prepares the **fallback** (section 10) | Log complete, fallback tested |

P1, P2 and P4 (fallback) can start at the same time after step 2. P3 starts
the UI as soon as P2's service is up.

## 10. Fallback: Team 3A's contracts on a local chain

If Galileo or the RPC is down, run the **same** system on Team 3A's own local
deployment (identical contracts; only the network changes):

```powershell
cd "<Team 3A repo>\team-3a"
npm install
npm run node                          # terminal A: local chain, chain ID 31337
npm run deploy:local                  # terminal B: writes deployments\localhost.json
```

In `agentlifecycle\.env` set:
`TEAM3A_DEPLOYMENT_FILE=<Team 3A repo>\team-3a\deployments\localhost.json`,
`TEAM3A_RPC_URL=http://127.0.0.1:8545`, `CHAIN_CONFIRMATIONS=0`,
`CHAIN_INDEX_START_BLOCK=` (empty). Use Hardhat's printed test accounts:
account #0 key as `CREATOR_WALLET_KEY` (Team 3A's deploy script mints the
local **MOCK** token to account #0; the UI then shows amounts in MOCK) and
accounts #1–#3 keys as the three agent keys (they hold local ETH for gas).
These keys are public — **local only**. Use **new database files** (set `WP4_EVENT_DATABASE`, `TEAM3C_MARKET_DATABASE`
and `TEAM3C_INDEX_DATABASE` to e.g. `data/local-events.sqlite3`,
`data/local-market.sqlite3`, `data/local-index.sqlite3`), then steps 5–8.
`CHAIN_CONFIRMATIONS=0` matters: a local node only makes a new block when a
transaction arrives, so with 2 confirmations the agents would wait forever.
In `.env.local` set `NEXT_PUBLIC_CHAIN_ID=31337` and
`NEXT_PUBLIC_RPC_URL=http://127.0.0.1:8545`; add that network to MetaMask and
import account #0. Say clearly in the demo: "local copy of Team 3A's
contracts".

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| `TransactionRejected … funds` | wallet has no 0G gas → ask Team 3A (address from `check_galileo.py`) |
| No bids | LLM key/quota (`/api/events?event_type=decision_cycle_skipped`), task has no details (created outside UI/CLI), or wallets without gas |
| `settlement_blocked` | escrow < bounty → creator presses **Fund Bounty** on the task page |
| Agent not ACTIVE | `/api/agents` → `start_error` (missing key, model not configured) |
| `Redis not reachable` | start Redis, rerun `seed_agents.py` |
| UI "Backend not reachable" | uvicorn not running on 8000, or `.env.local` API URL wrong |
| UI "Wrong network" | click Switch / add the network in MetaMask |
| eth_getLogs errors / slow start | lower `CHAIN_LOG_CHUNK_BLOCKS`; set `CHAIN_INDEX_START_BLOCK` near the latest block |
| LLM 503/429 | fallback table switches automatically; check `smoke_test_llm.py --each-model` |
| Need to start fresh | stop uvicorn, delete `agentlifecycle\data\*.sqlite3*`, rerun `seed_agents.py` |

**Creator command line (same actions as the UI):**
`python creator_cli.py create --title … --description … --input-file x.txt --bounty 10`,
`bids TASK_ID`, `accept TASK_ID BIDDER`, `complete TASK_ID`, `show TASK_ID`.
Do not use it and MetaMask with the creator at the same moment.

## 12. Adding a real capability later

1. Pure handler in `runtime/team3c_capabilities.py` + tests.
2. Add it to `TEAM3C_HANDLERS` in `agents/team3c_agents.py`.
3. Add ID + one-sentence description to `TEAM3C_CAPABILITY_CATALOGUE`.
4. Add the ID to an agent's manifest in `TEAM3C_AGENT_SPECS`.
5. `python seed_agents.py`, restart uvicorn. A typo fails loudly at start.
