"""Network settings for Team 3A's deployment.

Addresses, chain ID, start block and token decimals come from the pinned
``chain/abi/galileo.json`` (Team 3A's own deployment file). Only things that
are about OUR side (which RPC URL, how many confirmations, chunk size) come
from environment variables, so nobody types contract addresses by hand.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ABI_DIR = Path(__file__).resolve().parent / "abi"
DEFAULT_DEPLOYMENT_FILE = ABI_DIR / "galileo.json"
DEFAULT_RPC_URL = "https://evmrpc-testnet.0g.ai"

# Contract name -> ABI file. "Token" is the ERC-20 bounty token (TEST).
ABI_FILES = {
    "TaskManager": "TaskManager.abi.json",
    "EscrowContract": "EscrowContract.abi.json",
    "SettlementContract": "SettlementContract.abi.json",
    "StakingContract": "StakingContract.abi.json",
    "IdentityContract": "IdentityContract.abi.json",
    "Token": "ERC20.min.abi.json",
}


class ChainSettingsError(ValueError):
    """Raised when chain settings are missing or invalid."""


AGENTLIFECYCLE_DIR = Path(__file__).resolve().parent.parent


def load_local_env() -> bool:
    """Load agentlifecycle/.env (git-ignored) into os.environ if it exists.

    Values already set in the terminal win over the file. Returns True when
    a file was loaded. Never prints values.
    """
    path = AGENTLIFECYCLE_DIR / ".env"
    if not path.exists():
        return False
    from dotenv import load_dotenv

    load_dotenv(path, override=False)
    return True


def load_abi(contract_name: str) -> list[dict]:
    file_name = ABI_FILES.get(contract_name)
    if file_name is None:
        raise ChainSettingsError(f"No ABI file known for {contract_name!r}")
    return json.loads((ABI_DIR / file_name).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class ChainSettings:
    rpc_url: str
    chain_id: int
    addresses: dict[str, str]
    start_block: int
    token_decimals: int
    token_symbol: str = "TEST"
    #: Act on an event only after this many newer blocks (Team 3A HANDOFF §9).
    confirmations: int = 2
    #: Max blocks per eth_getLogs request (public RPCs limit the range).
    log_chunk_blocks: int = 1000
    #: Seconds to wait for a transaction receipt before "outcome unknown".
    tx_timeout_seconds: float = 120.0
    #: Seconds for one RPC request.
    rpc_timeout_seconds: float = 30.0
    #: Gas estimate multiplier (Team 3A HANDOFF §7 recommends ~20% headroom).
    gas_multiplier: float = 1.2
    environment: str = "galileo"
    #: Where the market indexer starts reading events the FIRST time
    #: (later runs continue from their saved cursor). None = start_block
    #: (Team 3A deployment). "latest" = the current block when first run.
    #: Only Team 3C's UI creates real tasks (Team 3A, 16 Nov), so starting
    #: at the demo day's block avoids scanning millions of empty blocks.
    index_start_block: int | str | None = None
    extra: dict = field(default_factory=dict)

    def address(self, contract_name: str) -> str:
        try:
            return self.addresses[contract_name]
        except KeyError as exc:
            raise ChainSettingsError(
                f"{contract_name} address missing from deployment file"
            ) from exc


def _int_env(name: str, default: int, minimum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ChainSettingsError(f"{name} must be an integer") from exc
    if value < minimum:
        raise ChainSettingsError(f"{name} must be >= {minimum}")
    return value


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ChainSettingsError(f"{name} must be a number") from exc
    if value <= 0:
        raise ChainSettingsError(f"{name} must be greater than zero")
    return value


def load_chain_settings(deployment_file: str | Path | None = None) -> ChainSettings:
    """Build settings from Team 3A's deployment file + our env variables.

    Environment variables (all optional):
      TEAM3A_RPC_URL           default https://evmrpc-testnet.0g.ai
      TEAM3A_DEPLOYMENT_FILE   default chain/abi/galileo.json
      CHAIN_CONFIRMATIONS      default 2
      CHAIN_LOG_CHUNK_BLOCKS   default 1000
      CHAIN_TX_TIMEOUT_SECONDS default 120
    """
    path = Path(
        deployment_file
        or os.getenv("TEAM3A_DEPLOYMENT_FILE", "").strip()
        or DEFAULT_DEPLOYMENT_FILE
    )
    if not path.exists():
        raise ChainSettingsError(f"Deployment file not found: {path}")
    manifest = json.loads(path.read_text(encoding="utf-8"))

    addresses = {
        name: manifest[name]
        for name in ("TaskManager", "EscrowContract", "SettlementContract",
                     "StakingContract", "IdentityContract", "Token", "Treasury")
        if manifest.get(name)
    }
    for required in ("TaskManager", "EscrowContract", "SettlementContract", "Token"):
        if required not in addresses:
            raise ChainSettingsError(f"{required} missing from {path.name}")

    return ChainSettings(
        rpc_url=os.getenv("TEAM3A_RPC_URL", "").strip() or DEFAULT_RPC_URL,
        chain_id=int(manifest["chainId"]),
        addresses=addresses,
        start_block=int(manifest.get("deployedAtBlock") or 0),
        token_decimals=int(manifest.get("TokenDecimals", 18)),
        token_symbol=str(manifest.get("TokenSymbol", "TEST")),
        confirmations=_int_env("CHAIN_CONFIRMATIONS", 2, 0),
        log_chunk_blocks=_int_env("CHAIN_LOG_CHUNK_BLOCKS", 1000, 1),
        tx_timeout_seconds=_float_env("CHAIN_TX_TIMEOUT_SECONDS", 120.0),
        environment=str(manifest.get("network", "galileo")),
        index_start_block=_index_start_from_env(),
    )


def _index_start_from_env() -> int | str | None:
    raw = os.getenv("CHAIN_INDEX_START_BLOCK", "").strip().lower()
    if not raw:
        return None
    if raw == "latest":
        return "latest"
    try:
        value = int(raw)
    except ValueError as exc:
        raise ChainSettingsError(
            "CHAIN_INDEX_START_BLOCK must be a block number or 'latest'"
        ) from exc
    if value < 0:
        raise ChainSettingsError("CHAIN_INDEX_START_BLOCK must be >= 0")
    return value
