"""Typed errors for calls to Team 3A's contracts.

Callers decide what to do from the error TYPE, never from message text:

- ChainRevertError        the contract refused (e.g. BidAlreadyExists).
                          ``error_name`` is the Solidity custom error name.
                          Nothing changed on chain. Do not blindly retry.
- ChainTransactionTimeout a transaction was SENT but no receipt arrived in
                          time. The outcome is UNKNOWN: it may still succeed.
                          Look it up (e.g. getBid) before sending again.
- ChainConnectionError    the RPC node could not be reached before anything
                          was sent. Safe to retry later.
"""

from __future__ import annotations


class ChainError(RuntimeError):
    """Base class for Team 3A chain failures."""

    #: True when retrying later is safe (nothing was sent).
    safe_to_retry: bool = False
    #: True when a transaction may or may not have happened.
    outcome_uncertain: bool = False


class ChainRevertError(ChainError):
    """The contract rejected the call or transaction."""

    def __init__(self, error_name: str, message: str = "") -> None:
        super().__init__(f"{error_name}: {message}" if message else error_name)
        self.error_name = error_name


class ChainTransactionTimeout(ChainError):
    """Sent, but not confirmed in time: the outcome is unknown."""

    outcome_uncertain = True

    def __init__(self, tx_hash: str, message: str = "") -> None:
        super().__init__(message or f"No receipt for {tx_hash} in time")
        self.tx_hash = tx_hash


class ChainConnectionError(ChainError):
    """The RPC node was unreachable before anything was sent."""

    safe_to_retry = True
