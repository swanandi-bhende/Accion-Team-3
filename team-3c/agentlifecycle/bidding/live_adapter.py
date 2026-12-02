"""LiveTeamABidAdapter: WP3 bids placed on Team 3A's real TaskManager.

Implements ``bidding.engine.SubmissionMarketplaceAdapter`` (Stream A,
manual A3). Behaviour (prototyped against the real Bidding Engine and Team
3A's contract code):

- submit_bid  -> placeBid(taskId, price, eta, bytes32(0)) from the AGENT's
                 own wallet. Team 3A allows one bid per wallet per task.
    * BidAlreadyExists        -> SUBMITTED (this wallet already bid; e.g.
                                 after a restart). No gas: it reverts at the
                                 gas estimate, before sending.
    * InvalidStatusTransition / TaskNotFound -> REJECTED (task not Open).
    * ChainTransactionTimeout -> UNRESOLVED (the engine then looks it up).
    * anything else (no gas, RPC down) -> FAILED.
- find_submission -> getBid(taskId, wallet): the chain is the authority.
- release_submission -> True (nothing to release on chain).
- auctions -> not supported: the creator's acceptBid decides on chain.
"""

from __future__ import annotations

import logging
from typing import Any

from chain.client import TeamAChainClient
from chain.errors import ChainError, ChainRevertError, ChainTransactionTimeout
from wallet.local_wallet import EnvWalletManager

from .models import (
    BidProposal,
    BidSubmissionIssue,
    BidSubmissionReason,
    BidSubmissionReceipt,
    BidSubmissionResult,
    BidSubmissionStatus,
    SubmissionLookupResult,
    SubmissionLookupStatus,
)

logger = logging.getLogger("team3c.bidding.live")

_AUCTIONS_NOT_ON_CHAIN = (
    "Auctions are decided on chain by the creator's acceptBid (Team 3A); "
    "WP3 auctions are simulation-only"
)


class LiveTeamABidAdapter:
    def __init__(
        self,
        client: TeamAChainClient,
        wallets: EnvWalletManager,
        *,
        history_writer: Any = None,
        eta_seconds: int = 3600,
    ) -> None:
        self.client = client
        self.wallets = wallets
        self.history_writer = history_writer
        self.eta_seconds = int(eta_seconds)

    def _receipt(self, proposal_id: str, agent_id: str, task_id: str, wallet) -> BidSubmissionReceipt:
        return BidSubmissionReceipt(
            proposal_id=proposal_id,
            agent_id=agent_id,
            task_id=task_id,
            submission_id=f"galileo:{task_id}:{wallet.address.lower()}",
            environment="galileo",
        )

    @staticmethod
    def _issue_result(proposal: BidProposal, status, reason, message) -> BidSubmissionResult:
        return BidSubmissionResult(
            status=status,
            agent_id=proposal.agent_id,
            task_id=proposal.task_id,
            issue=BidSubmissionIssue(reason=reason, message=message),
        )

    async def _event(self, event: dict) -> None:
        if self.history_writer is None:
            return
        try:
            await self.history_writer.write_event(event)
        except Exception:  # history problems must not hide a real bid
            logger.exception("could not record bid event")

    async def submit_bid(self, proposal: BidProposal) -> BidSubmissionResult:
        wallet = self.wallets.wallet_for(proposal.agent_id)
        submitted = BidSubmissionResult(
            status=BidSubmissionStatus.SUBMITTED,
            agent_id=proposal.agent_id,
            task_id=proposal.task_id,
            receipt=self._receipt(
                proposal.proposal_id, proposal.agent_id, proposal.task_id, wallet
            ),
        )
        price_units = self.client.to_units(proposal.bid_amount)
        try:
            result = await self.client.aio.place_bid(
                wallet, proposal.task_id, price_units, self.eta_seconds
            )
        except ChainRevertError as exc:
            if exc.error_name == "BidAlreadyExists":
                await self._event({
                    "event_type": "bid_transaction",
                    "agent_id": proposal.agent_id,
                    "task_id": proposal.task_id,
                    "status": "already_on_chain",
                    "environment": "galileo",
                })
                return submitted
            if exc.error_name in ("InvalidStatusTransition", "TaskNotFound"):
                return self._issue_result(
                    proposal, BidSubmissionStatus.REJECTED,
                    BidSubmissionReason.MARKETPLACE_REJECTED, exc.error_name,
                )
            return self._issue_result(
                proposal, BidSubmissionStatus.FAILED,
                BidSubmissionReason.ADAPTER_FAILURE, f"{exc.error_name}: {exc}"[:300],
            )
        except ChainTransactionTimeout as exc:
            return self._issue_result(
                proposal, BidSubmissionStatus.UNRESOLVED,
                BidSubmissionReason.SUBMISSION_OUTCOME_UNKNOWN,
                f"Bid transaction not confirmed in time ({exc.tx_hash})",
            )
        except ChainError as exc:
            return self._issue_result(
                proposal, BidSubmissionStatus.FAILED,
                BidSubmissionReason.ADAPTER_FAILURE, f"{type(exc).__name__}: {exc}"[:300],
            )
        await self._event({
            "event_type": "bid_transaction",
            "agent_id": proposal.agent_id,
            "task_id": proposal.task_id,
            "status": "placed",
            "tx_hash": result.tx_hash,
            "block_number": result.block_number,
            "price_units": str(price_units),
            "price": str(proposal.bid_amount),
            "currency": proposal.currency,
            "environment": "galileo",
        })
        return submitted

    async def find_submission(
        self, agent_id: str, task_id: str, proposal_id: str
    ) -> SubmissionLookupResult:
        wallet = self.wallets.wallet_for(agent_id)
        try:
            bid = await self.client.aio.get_bid(task_id, wallet.address)
        except ChainError as exc:
            return SubmissionLookupResult(
                status=SubmissionLookupStatus.UNKNOWN,
                agent_id=agent_id, task_id=task_id, proposal_id=proposal_id,
                issue=BidSubmissionIssue(
                    reason=BidSubmissionReason.SUBMISSION_OUTCOME_UNKNOWN,
                    message=f"getBid failed: {type(exc).__name__}",
                ),
            )
        if bid is None:
            return SubmissionLookupResult(
                status=SubmissionLookupStatus.NOT_FOUND,
                agent_id=agent_id, task_id=task_id, proposal_id=proposal_id,
            )
        return SubmissionLookupResult(
            status=SubmissionLookupStatus.FOUND,
            agent_id=agent_id, task_id=task_id, proposal_id=proposal_id,
            receipt=self._receipt(proposal_id, agent_id, task_id, wallet),
        )

    async def release_submission(self, agent_id: str, task_id: str, submission_id: str) -> bool:
        return True

    async def open_auction(self, task_id: str, deadline: int) -> bool:
        raise NotImplementedError(_AUCTIONS_NOT_ON_CHAIN)

    async def close_auction(self, task_id: str) -> bool:
        raise NotImplementedError(_AUCTIONS_NOT_ON_CHAIN)

    async def snapshot_active_submissions(self, task_id, confirmed_submission_ids):
        raise NotImplementedError(_AUCTIONS_NOT_ON_CHAIN)

    async def finalize_auction(self, task_id, confirmed_submission_ids):
        raise NotImplementedError(_AUCTIONS_NOT_ON_CHAIN)
