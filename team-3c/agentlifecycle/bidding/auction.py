"""Independent lowest-valid-bid auction simulation."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Protocol

from .engine import BiddingEngine
from .models import (
    AuctionConfig,
    AuctionNoWinnerReason,
    AuctionParticipantSnapshot,
    AuctionRejection,
    AuctionRejectionReason,
    AuctionResult,
    AuctionState,
    AuctionStatus,
    AuctionWinner,
)


class AuctionMarketplaceAdapter(Protocol):
    async def open_auction(self, task_id: str, deadline: int) -> bool:
        ...

    async def close_auction(self, task_id: str) -> bool:
        ...

    async def snapshot_active_submissions(
        self,
        task_id: str,
        confirmed_submission_ids: set[str],
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        ...

    async def finalize_auction(
        self,
        task_id: str,
        confirmed_submission_ids: set[str],
    ) -> tuple[AuctionParticipantSnapshot, ...] | None:
        ...


class AuctionEngine:
    """Manage explicit auction transitions and deterministic finalization.

    Lowest bid wins in this simulation. Equal bids are ordered by agent ID,
    then submission ID, both lexicographically. No real marketplace contract
    or settlement rule is implied.
    """

    def __init__(
        self,
        bidding_engine: BiddingEngine,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.bidding_engine = bidding_engine
        self.marketplace = bidding_engine.marketplace
        self._clock = clock
        self._auctions: dict[str, AuctionState] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def open_auction(self, config: AuctionConfig) -> AuctionState:
        """Register and explicitly open one auction for a task."""
        lock = self._locks.setdefault(config.task_id, asyncio.Lock())
        async with lock:
            existing = self._auctions.get(config.task_id)
            if existing is not None:
                if existing.config != config:
                    raise ValueError("auction already exists with different terms")
                return existing
            opened = await self.marketplace.open_auction(
                config.task_id,
                config.deadline,
            )
            if not opened:
                raise ValueError("marketplace task already has a closed auction")
            state = AuctionState(
                config=config,
                status=AuctionStatus.OPEN,
            )
            self._auctions[config.task_id] = state
            return state

    def get_auction_state(self, task_id: str) -> AuctionState | None:
        """Return the current immutable auction snapshot."""
        return self._auctions.get(task_id)

    async def collect_bids(
        self,
        task_id: str,
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        """Refresh eligible participants using confirmed engine receipts."""
        lock = self._locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            state = self._require_auction(task_id)
            if state.status != AuctionStatus.OPEN:
                raise RuntimeError("bids can only be collected for an open auction")
            snapshots = await self._marketplace_snapshot(task_id)
            eligible = self._eligible_snapshots(state, snapshots)
            state = self._auctions[task_id]
            unique = self._unique_participants(
                state,
                eligible,
            )
            state = self._auctions[task_id]
            updated = state.model_copy(
                update={
                    "participants": unique,
                }
            )
            self._auctions[task_id] = updated
            return updated.participants

    async def close_auction(self, task_id: str) -> AuctionState:
        """Explicitly close an auction; elapsed deadlines do not auto-close."""
        lock = self._locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            state = self._require_auction(task_id)
            if state.status == AuctionStatus.FINALIZED:
                return state
            if state.status == AuctionStatus.CLOSED:
                return state
            if not await self.marketplace.close_auction(task_id):
                raise RuntimeError("marketplace refused to close the auction")
            closed = state.model_copy(
                update={"status": AuctionStatus.CLOSED}
            )
            self._auctions[task_id] = closed
            return closed

    async def finalize_auction(self, task_id: str) -> AuctionResult:
        """Finalize a closed auction from one consistent active-bid snapshot."""
        lock = self._locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            state = self._require_auction(task_id)
            if state.status == AuctionStatus.FINALIZED:
                if state.result is None:
                    raise RuntimeError("finalized auction has no stored result")
                return state.result
            if state.status != AuctionStatus.CLOSED:
                raise RuntimeError("auction must be closed before finalization")

            confirmed = await self.bidding_engine.confirmed_bids_for_task(task_id)
            confirmed_ids = {receipt.submission_id for receipt in confirmed}
            snapshots = await self.marketplace.finalize_auction(
                task_id,
                confirmed_ids,
            )
            if snapshots is None:
                raise RuntimeError("marketplace could not finalize the closed auction")

            eligible = self._eligible_snapshots(state, snapshots)
            state = self._auctions[task_id]
            eligible = self._unique_participants(state, eligible)
            state = self._auctions[task_id]
            rejections = list(state.rejections)
            if not eligible and self._clock() >= state.config.deadline:
                winner = None
                no_winner_reason = AuctionNoWinnerReason.AUCTION_DEADLINE_EXPIRED
            elif not eligible:
                winner = None
                no_winner_reason = AuctionNoWinnerReason.NO_VALID_BIDS
            else:
                selected = min(
                    eligible,
                    key=lambda item: (
                        item.bid_amount,
                        item.agent_id,
                        item.submission_id,
                    ),
                )
                winner = AuctionWinner(
                    agent_id=selected.agent_id,
                    submission_id=selected.submission_id,
                    winning_amount=selected.bid_amount,
                    currency=selected.currency,
                    selection_reason=(
                        "lowest_valid_bid; ties are broken by agent_id, "
                        "then submission_id in ascending lexicographic order"
                    ),
                )
                no_winner_reason = None
            result = AuctionResult(
                task_id=task_id,
                bounty_amount=state.config.bounty_amount,
                currency=state.config.currency,
                winner=winner,
                no_winner_reason=no_winner_reason,
                participants=tuple(eligible),
                rejection_reasons=tuple(rejections),
            )
            self._auctions[task_id] = state.model_copy(
                update={
                    "status": AuctionStatus.FINALIZED,
                    "participants": tuple(eligible),
                    "result": result,
                }
            )
            return result

    async def _marketplace_snapshot(
        self,
        task_id: str,
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        confirmed = await self.bidding_engine.confirmed_bids_for_task(task_id)
        ids = {receipt.submission_id for receipt in confirmed}
        return await self.marketplace.snapshot_active_submissions(task_id, ids)

    def _eligible_snapshots(
        self,
        state: AuctionState,
        snapshots: tuple[AuctionParticipantSnapshot, ...],
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        eligible: list[AuctionParticipantSnapshot] = []
        for participant in snapshots:
            reason: AuctionRejectionReason | None = None
            message = ""
            if participant.task_id != state.config.task_id:
                reason = AuctionRejectionReason.TASK_MISMATCH
                message = "Submission task ID does not match the auction."
            elif participant.currency != state.config.currency:
                reason = AuctionRejectionReason.CURRENCY_MISMATCH
                message = "Submission currency does not match the auction."
            elif participant.bounty_amount != state.config.bounty_amount:
                reason = AuctionRejectionReason.BOUNTY_MISMATCH
                message = "Submission bounty does not match the auction."
            elif participant.revision < 0:
                reason = AuctionRejectionReason.SUBMISSION_NOT_ACTIVE
                message = "Submission revision is invalid."
            elif (
                participant.bid_amount <= 0
                or participant.bid_amount > state.config.bounty_amount
            ):
                reason = AuctionRejectionReason.SUBMISSION_NOT_ACTIVE
                message = "Submission amount is outside valid auction limits."
            elif participant.submitted_at >= state.config.deadline:
                reason = AuctionRejectionReason.AUCTION_DEADLINE_EXPIRED
                message = "Submission was accepted after the auction deadline."
            elif participant.environment != "simulation":
                reason = AuctionRejectionReason.SUBMISSION_NOT_ACTIVE
                message = "Only simulation submissions are eligible."

            if reason is None:
                eligible.append(participant)
            else:
                self._record_rejection(
                    state,
                    AuctionRejection(
                        reason=reason,
                        agent_id=participant.agent_id,
                        submission_id=participant.submission_id,
                        task_id=participant.task_id,
                        amount=participant.bid_amount,
                        currency=participant.currency,
                        message=message,
                    ),
                )
        return tuple(eligible)

    def _unique_participants(
        self,
        state: AuctionState,
        participants: tuple[AuctionParticipantSnapshot, ...],
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        unique: dict[str, AuctionParticipantSnapshot] = {}
        for participant in participants:
            if participant.agent_id in unique:
                self._record_rejection(
                    state,
                    AuctionRejection(
                        reason=AuctionRejectionReason.DUPLICATE_PARTICIPANT,
                        agent_id=participant.agent_id,
                        submission_id=participant.submission_id,
                        task_id=participant.task_id,
                        amount=participant.bid_amount,
                        currency=participant.currency,
                        message="Duplicate participant entry was ignored.",
                    ),
                )
                continue
            unique[participant.agent_id] = participant
        return tuple(
            sorted(
                unique.values(),
                key=lambda item: (item.agent_id, item.submission_id),
            )
        )

    def _record_rejection(
        self,
        state: AuctionState,
        rejection: AuctionRejection,
    ) -> None:
        current = self._auctions.get(state.config.task_id, state)
        if rejection not in current.rejections:
            self._auctions[state.config.task_id] = current.model_copy(
                update={"rejections": (*current.rejections, rejection)}
            )

    def _require_auction(self, task_id: str) -> AuctionState:
        state = self._auctions.get(task_id)
        if state is None:
            raise KeyError(
                AuctionRejectionReason.AUCTION_NOT_FOUND.value
            )
        return state
