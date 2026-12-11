"""A wallet whose private key is read from the environment.

Rules (Team 3C requirements, Requirement 3; manual Rule 10):
- The private key is never logged, printed, returned or written to a file.
  ``repr()`` shows only the address.
- One wallet signs for one identity. The same agent wallet must place the bid
  AND later sign anything for that task (Team 3A records it as the worker).
- ``nonce_lock`` lets the chain client send one transaction at a time per
  wallet, so two transactions never get the same nonce.

For the demo the key lives in agentlifecycle/.env (git-ignored). An
encrypted key store (AES-256-GCM, Requirement 3.7) is future work.
"""

from __future__ import annotations

import os
import re
import threading

from eth_account import Account
from eth_account.messages import encode_defunct

from interfaces.wallet import WalletManager

_KEY_RE = re.compile(r"^(0x)?[0-9a-fA-F]{64}$")


class WalletConfigurationError(ValueError):
    """Raised when a wallet key is missing or malformed (key never shown)."""


def _hex0x(value) -> str:
    raw = bytes(value)
    return "0x" + raw.hex()


class LocalWallet:
    def __init__(self, private_key: str, *, label: str = "wallet") -> None:
        key = (private_key or "").strip()
        if not _KEY_RE.match(key):
            raise WalletConfigurationError(
                f"{label}: private key must be 64 hex characters (optionally 0x-prefixed)"
            )
        self._account = Account.from_key(key)
        self.label = label
        self.nonce_lock = threading.Lock()

    @property
    def address(self) -> str:
        """Checksummed 0x address (safe to show and share)."""
        return self._account.address

    # Team 3B's MessageSigner protocol uses this attribute name.
    @property
    def wallet_address(self) -> str:
        return self.address

    def sign_transaction(self, transaction: dict) -> bytes:
        """Sign a fully built transaction dict; returns raw signed bytes."""
        signed = self._account.sign_transaction(transaction)
        raw = getattr(signed, "raw_transaction", None) or getattr(signed, "rawTransaction")
        return bytes(raw)

    def sign_message(self, message: str) -> str:
        """EIP-191 personal_sign of a text message; returns 0x signature."""
        signed = self._account.sign_message(encode_defunct(text=message))
        return _hex0x(signed.signature)

    def __repr__(self) -> str:  # never the key
        return f"LocalWallet({self.label}, {self.address})"

    __str__ = __repr__


def env_var_for_agent(agent_id: str) -> str:
    """Environment variable that holds an agent's key.

    Rule: AGENT_WALLET_KEY_ + agent ID in upper case, every character that is
    not a letter or digit replaced by "_".  Example: agent "text-analyst"
    -> AGENT_WALLET_KEY_TEXT_ANALYST
    """
    cleaned = re.sub(r"[^A-Za-z0-9]", "_", agent_id.strip()).upper()
    if not cleaned:
        raise WalletConfigurationError("agent_id must not be empty")
    return f"AGENT_WALLET_KEY_{cleaned}"


CREATOR_KEY_ENV = "CREATOR_WALLET_KEY"


def wallet_from_env(variable: str, *, label: str | None = None) -> LocalWallet:
    value = os.getenv(variable, "").strip()
    if not value:
        raise WalletConfigurationError(
            f"{variable} is not set. Put the key in agentlifecycle/.env "
            "(never commit it)."
        )
    return LocalWallet(value, label=label or variable)


class EnvWalletManager(WalletManager):
    """Find each agent's wallet from environment variables (one per agent).

    Implements the existing ``interfaces.wallet.WalletManager`` method
    ``get_wallet_address(agent_id)`` and adds ``wallet_for(agent_id)``.
    """

    def __init__(self) -> None:
        self._cache: dict[str, LocalWallet] = {}

    def wallet_for(self, agent_id: str) -> LocalWallet:
        if agent_id not in self._cache:
            self._cache[agent_id] = wallet_from_env(
                env_var_for_agent(agent_id), label=f"agent {agent_id}"
            )
        return self._cache[agent_id]

    def has_wallet(self, agent_id: str) -> bool:
        return bool(os.getenv(env_var_for_agent(agent_id), "").strip())

    async def get_wallet_address(self, agent_id: str) -> str | None:
        if not self.has_wallet(agent_id):
            return None
        return self.wallet_for(agent_id).address
