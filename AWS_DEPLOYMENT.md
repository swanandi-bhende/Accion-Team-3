# AWS Deployment & Operations Guide (`Accion-Team-3`)

## 1. Provisioned AWS Resources (`ap-south-1`)

| Resource | ID / Name | Notes |
| :--- | :--- | :--- |
| **EC2 Instance** | `i-07d69aeae6e5b6e3d` (`m7i-flex.large`, 2 vCPU, 8 GB RAM + 4 GB swap, 30 GB gp3) | Tagged `Name=accion-team3-node`, `Project=Accion-Team-3`, `Environment=staging` |
| **Security Group** | `sg-094f03bad82912361` (`accion-team3-sg`) | Inbound TCP: `22` (SSH), `3000` (UI), `8000` (Team 3C API), `8001` (Team 3B Verify), `8002` (Team 3B Infer), `8545` (Hardhat RPC) |
| **SSH Key Pair** | `accion-team3-key` | Local private key: `~/.ssh/accion-team3-key.pem` |
| **Ollama Model** | `qwen2.5:1.5b` | Runs locally on `http://127.0.0.1:11434/v1` (non-thinking, ~3–15s on 2 vCPU) |

---

## 2. Turn Off / Turn On / Monitor

### Check status & current Public IP
```bash
aws ec2 describe-instances \
  --filters "Name=tag:Project,Values=Accion-Team-3" \
  --query "Reservations[*].Instances[*].[InstanceId,InstanceType,State.Name,PublicIpAddress]" \
  --output table
```

### Turn OFF overnight (stops compute billing; EBS data & on-chain Galileo state are preserved)
```bash
aws ec2 stop-instances --instance-ids i-07d69aeae6e5b6e3d
```

### Turn ON
```bash
aws ec2 start-instances --instance-ids i-07d69aeae6e5b6e3d
aws ec2 wait instance-running --instance-ids i-07d69aeae6e5b6e3d
aws ec2 describe-instances --instance-ids i-07d69aeae6e5b6e3d --query "Reservations[0].Instances[0].PublicIpAddress" --output text
```

### SSH into the server
```bash
ssh -i ~/.ssh/accion-team3-key.pem ubuntu@<PUBLIC_IP>
```

---

## 3. Restart Services After Stopping & Starting EC2

> **Note:** Unless an Elastic IP is attached, stopping and starting EC2 assigns a new `<PUBLIC_IP>`. Update `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_RPC_URL` in `team-3c/.env.local` (and rebuild `npm run build`) and `CORS_ALLOW_ORIGINS` in `team-3c/agentlifecycle/.env` if the IP changes.

```bash
cd ~/Accion-Team-3
mkdir -p .run_logs

# 1. Redis + Ollama
(cd team-3b && sudo docker compose up -d redis)
sudo systemctl start ollama

# 2. Team 3A Hardhat (for local chain testing)
nohup bash -c 'cd ~/Accion-Team-3/team-3a && CHOKIDAR_USEPOLLING=1 CHOKIDAR_INTERVAL=2000 npx hardhat node --hostname 0.0.0.0 --port 8545' > .run_logs/hardhat.log 2>&1 < /dev/null &
sleep 3
(cd team-3a && npm run deploy:local)
(cd team-3c/agentlifecycle && ./.venv/bin/python seed_agents.py)

# 3. Team 3B (8001, 8002) + Team 3C API (8000) + Next.js UI (3000)
nohup bash -c 'cd ~/Accion-Team-3/team-3b && PYTHONPATH=src ./venv/bin/uvicorn verification.app:create_default_app --factory --host 0.0.0.0 --port 8001' > .run_logs/team3b-verify.log 2>&1 < /dev/null &
nohup bash -c 'cd ~/Accion-Team-3/team-3b && PYTHONPATH=src ./venv/bin/uvicorn inference.app:app --host 0.0.0.0 --port 8002' > .run_logs/team3b-inference.log 2>&1 < /dev/null &
nohup bash -c 'cd ~/Accion-Team-3/team-3c/agentlifecycle && ./.venv/bin/python -m uvicorn app.api:app --host 0.0.0.0 --port 8000' > .run_logs/team3c-api.log 2>&1 < /dev/null &
nohup bash -c 'cd ~/Accion-Team-3/team-3c && npm run start -- --port 3000' > .run_logs/team3c-ui.log 2>&1 < /dev/null &
```

### Check logs & health
```bash
curl -s http://127.0.0.1:8000/api/health
curl -s http://127.0.0.1:8001/health
curl -s http://127.0.0.1:8002/health
tail -f ~/Accion-Team-3/.run_logs/team3c-api.log
```

---

## 4. Switching from Local Hardhat (`31337`) to 0G Galileo Testnet (`16602`)

1. **`team-3c/agentlifecycle/.env`:**
   - Set `TEAM3A_RPC_URL=https://evmrpc-testnet.0g.ai`
   - Remove/comment `TEAM3A_DEPLOYMENT_FILE` (defaults to `chain/abi/galileo.json`)
   - Set `CHAIN_CONFIRMATIONS=2` and `CHAIN_INDEX_START_BLOCK=61149114` (or a recent block)
   - Set your Galileo-funded `CREATOR_WALLET_KEY` and `AGENT_WALLET_KEY_*` keys
2. **`team-3c/.env.local`:**
   - Set `NEXT_PUBLIC_CHAIN_ID=16602`
   - Set `NEXT_PUBLIC_RPC_URL=https://evmrpc-testnet.0g.ai`
   - Set `NEXT_PUBLIC_EXPLORER_URL=https://chainscan-galileo.0g.ai`
   - Rebuild UI: `cd ~/Accion-Team-3/team-3c && npm run build`
3. **`team-3b/.env`:**
   - Point `WEB3_RPC_URL=https://evmrpc-testnet.0g.ai`, `CHAIN_ID=16602`, and contract addresses from `team-3b/deployments/galileo.json`.
