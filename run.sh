#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$ROOT_DIR/.run_logs"
mkdir -p "$LOG_DIR"

FUND_WALLET="${FUND_WALLET:-0xcd2E494F60B92e1A8B72D271657eF0C92e291224}"
PIDS=()

cleanup() {
  echo ""
  echo "=> Stopping services..."
  for pid in "${PIDS[@]:-}"; do
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
    fi
  done
  wait 2>/dev/null || true
  echo "=> All local processes stopped."
}
trap cleanup INT TERM EXIT

echo "=> [1/6] Starting Redis..."
(cd "$ROOT_DIR/team-3b" && docker compose up -d redis)

echo "=> [2/6] Starting Team 3A Hardhat node on :8545..."
(
  cd "$ROOT_DIR/team-3a"
  CHOKIDAR_USEPOLLING=1 CHOKIDAR_INTERVAL=2000 npx hardhat node --port 8545
) >"$LOG_DIR/hardhat.log" 2>&1 &
PIDS+=($!)

for _ in $(seq 1 30); do
  if curl --noproxy '*' -sf -X POST http://127.0.0.1:8545 \
    -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1}' >/dev/null; then
    break
  fi
  sleep 1
done

echo "=> [3/6] Deploying Team 3A contracts, seeding agents, and funding $FUND_WALLET..."
(cd "$ROOT_DIR/team-3a" && npm run deploy:local) >"$LOG_DIR/deploy.log" 2>&1
(cd "$ROOT_DIR/team-3c/agentlifecycle" && ./.venv/bin/python seed_agents.py)

NO_PROXY=127.0.0.1,localhost "$ROOT_DIR/team-3a/.venv/bin/python" - <<PY
from web3 import Web3
w3 = Web3(Web3.HTTPProvider("http://127.0.0.1:8545"))
sender = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
key = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
target = Web3.to_checksum_address("$FUND_WALLET")
tok_addr = Web3.to_checksum_address("0x5FbDB2315678afecb367f032d93F642f64180aa3")
nonce = w3.eth.get_transaction_count(sender)
s1 = w3.eth.account.sign_transaction({"to":target,"value":w3.to_wei(10,"ether"),"gas":21000,"gasPrice":w3.eth.gas_price,"nonce":nonce,"chainId":31337}, key)
w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(s1.raw_transaction))
abi = [{"inputs":[{"name":"to","type":"address"},{"name":"amount","type":"uint256"}],"name":"transfer","outputs":[{"name":"","type":"bool"}],"stateMutability":"nonpayable","type":"function"}]
tok = w3.eth.contract(address=tok_addr, abi=abi)
tx = tok.functions.transfer(target, w3.to_wei(10000,"ether")).build_transaction({"from":sender,"nonce":nonce+1,"gas":100000,"gasPrice":w3.eth.gas_price,"chainId":31337})
s2 = w3.eth.account.sign_transaction(tx, key)
w3.eth.wait_for_transaction_receipt(w3.eth.send_raw_transaction(s2.raw_transaction))
print(f"Funded {target}: 10 ETH + 10000 MOCK")
PY

echo "=> [4/6] Starting Team 3B Verification (:8001) & Inference (:8002)..."
(
  cd "$ROOT_DIR/team-3b"
  PYTHONPATH=src ./venv/bin/uvicorn verification.app:create_default_app --factory --host 127.0.0.1 --port 8001
) >"$LOG_DIR/team3b-verify.log" 2>&1 &
PIDS+=($!)

(
  cd "$ROOT_DIR/team-3b"
  PYTHONPATH=src ./venv/bin/uvicorn inference.app:app --host 127.0.0.1 --port 8002
) >"$LOG_DIR/team3b-inference.log" 2>&1 &
PIDS+=($!)

echo "=> [5/6] Starting Team 3C Backend (:8000)..."
(
  cd "$ROOT_DIR/team-3c/agentlifecycle"
  NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./.venv/bin/python -m uvicorn app.api:app --host 127.0.0.1 --port 8000
) >"$LOG_DIR/team3c-api.log" 2>&1 &
PIDS+=($!)

echo "=> [6/6] Starting Team 3C Frontend (:3000)..."
if [ ! -d "$ROOT_DIR/team-3c/.next" ] || [ "${REBUILD_UI:-0}" = "1" ]; then
  (cd "$ROOT_DIR/team-3c" && npm run build) >"$LOG_DIR/team3c-ui-build.log" 2>&1
fi
(
  cd "$ROOT_DIR/team-3c"
  npm run start -- --port 3000
) >"$LOG_DIR/team3c-ui.log" 2>&1 &
PIDS+=($!)

echo ""
echo "========================================="
echo " All services launched! Logs in .run_logs/"
echo "  - Frontend UI:         http://localhost:3000"
echo "  - Team 3C Backend:     http://127.0.0.1:8000"
echo "  - Team 3B Verify API:  http://127.0.0.1:8001"
echo "  - Team 3B Infer API:   http://127.0.0.1:8002"
echo "  - Team 3A Hardhat RPC: http://127.0.0.1:8545"
echo " Press Ctrl+C to stop all processes."
echo "========================================="

wait
