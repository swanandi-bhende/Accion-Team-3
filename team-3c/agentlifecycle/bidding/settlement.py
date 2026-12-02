"""In-memory terminal settlement for finalized simulated auctions."""

from __future__ import annotations

import asyncio

from .auction import AuctionEngine
from .engine import BiddingEngine
from .models import (
    AuctionParticipantOutcome,
    AuctionParticipantResult,
    AuctionSettlement,
    AuctionSettlementStatus,
    NegotiationTerminalStatus,
    ParticipantReleaseStatus,
    SettlementResult,
)
from .negotiation import NegotiationEngine
from .negotiation_service import NegotiationAmendmentService


class AuctionSettlementService:
    """Release exact finalized submissions without selecting a winner again."""

    def __init__(
        self,
        auction_engine: AuctionEngine,
        bidding_engine: BiddingEngine,
        *,
        negotiation: NegotiationEngine | NegotiationAmendmentService | None = None,
    ) -> None:
        self.auction_engine = auction_engine
        self.bidding_engine = bidding_engine
        self.negotiation = negotiation
        self._settlements: dict[str, AuctionSettlement] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def get_settlement(self, task_id: str) -> AuctionSettlement | None:
        """Return the retained in-memory settlement state, if started."""
        return self._settlements.get(task_id)

    async def settle(self, task_id: str) -> SettlementResult:
        """Settle an already-finalized auction and retry only uncertain work."""
        lock = self._locks.setdefault(task_id, asyncio.Lock())
        async with lock:
            auction = self.auction_engine.get_auction_state(task_id)
            if auction is None or auction.result is None:
                raise ValueError("settlement requires a finalized auction")

            settlement = self._settlements.get(task_id)
            if settlement is None:
                settlement = self._new_settlement(auction.result)
            elif settlement.auction_result != auction.result:
                raise RuntimeError(
                    "finalized auction result changed after settlement began"
                )

            settlement = settlement.model_copy(
                update={"status": AuctionSettlementStatus.IN_PROGRESS}
            )
            self._settlements[task_id] = settlement

            for index, outcome in enumerate(settlement.participants):
                if outcome.negotiation_status in (
                    NegotiationTerminalStatus.PENDING,
                    NegotiationTerminalStatus.UNRESOLVED,
                ):
                    outcome = await self._close_negotiation(
                        settlement,
                        index,
                        outcome,
                    )
                    settlement = self._settlements[task_id]

                if (
                    outcome.negotiation_status
                    in (
                        NegotiationTerminalStatus.PENDING,
                        NegotiationTerminalStatus.UNRESOLVED,
                    )
                    or outcome.release_status
                    == ParticipantReleaseStatus.RELEASED
                ):
                    continue

                try:
                    released = await self.bidding_engine.release_pending_bid(
                        outcome.agent_id,
                        outcome.task_id,
                        outcome.submission_id,
                    )
                except asyncio.CancelledError:
                    self._save_outcome(
                        settlement,
                        index,
                        outcome.model_copy(
                            update={
                                "release_status": ParticipantReleaseStatus.UNRESOLVED,
                                "reason": "Release was cancelled; outcome is unknown.",
                            }
                        ),
                        AuctionSettlementStatus.UNRESOLVED,
                    )
                    raise
                except Exception as exc:
                    outcome = outcome.model_copy(
                        update={
                            "release_status": ParticipantReleaseStatus.UNRESOLVED,
                            "reason": f"Release outcome is unknown: {exc}",
                        }
                    )
                else:
                    if released is True:
                        outcome = outcome.model_copy(
                            update={
                                "release_status": ParticipantReleaseStatus.RELEASED,
                                "reason": None,
                            }
                        )
                    else:
                        outcome = outcome.model_copy(
                            update={
                                "release_status": ParticipantReleaseStatus.UNRESOLVED,
                                "reason": (
                                    "Release was not confirmed for this exact submission."
                                ),
                            }
                        )

                settlement = self._save_outcome(
                    settlement,
                    index,
                    outcome,
                    AuctionSettlementStatus.IN_PROGRESS,
                )

            settlement = self._settlements[task_id]
            status = self._aggregate_status(settlement)
            settlement = settlement.model_copy(update={"status": status})
            self._settlements[task_id] = settlement
            return SettlementResult(status=status, settlement=settlement)

    async def _close_negotiation(
        self,
        settlement: AuctionSettlement,
        index: int,
        outcome: AuctionParticipantOutcome,
    ) -> AuctionParticipantOutcome:
        if self.negotiation is None:
            closed = outcome.model_copy(
                update={
                    "negotiation_status": NegotiationTerminalStatus.NOT_REQUIRED
                }
            )
            self._save_outcome(
                settlement,
                index,
                closed,
                AuctionSettlementStatus.IN_PROGRESS,
            )
            return closed

        try:
            if isinstance(self.negotiation, NegotiationAmendmentService):
                unresolved = await self.negotiation.reconcile_unresolved(
                    outcome.agent_id,
                    outcome.submission_id,
                )
                amendment = (
                    None
                    if unresolved is None
                    else unresolved.amendment_result
                )
                if amendment is not None and amendment.status.value == "unresolved":
                    raise RuntimeError(
                        "negotiation amendment remains unresolved"
                    )
            await self.negotiation.end_session(
                outcome.agent_id,
                outcome.submission_id,
            )
        except asyncio.CancelledError:
            unresolved_outcome = outcome.model_copy(
                update={
                    "negotiation_status": NegotiationTerminalStatus.UNRESOLVED,
                    "reason": "Negotiation closure was cancelled; outcome is unknown.",
                }
            )
            self._save_outcome(
                settlement,
                index,
                unresolved_outcome,
                AuctionSettlementStatus.UNRESOLVED,
            )
            raise
        except Exception as exc:
            unresolved_outcome = outcome.model_copy(
                update={
                    "negotiation_status": NegotiationTerminalStatus.UNRESOLVED,
                    "reason": f"Negotiation closure is unresolved: {exc}",
                }
            )
            self._save_outcome(
                settlement,
                index,
                unresolved_outcome,
                AuctionSettlementStatus.IN_PROGRESS,
            )
            return unresolved_outcome

        closed_outcome = outcome.model_copy(
            update={
                "negotiation_status": NegotiationTerminalStatus.CLOSED,
                "reason": None,
            }
        )
        self._save_outcome(
            settlement,
            index,
            closed_outcome,
            AuctionSettlementStatus.IN_PROGRESS,
        )
        return closed_outcome

    def _new_settlement(self, result) -> AuctionSettlement:
        winner_key = (
            None
            if result.winner is None
            else (result.winner.agent_id, result.winner.submission_id)
        )
        outcomes: dict[tuple[str, str], AuctionParticipantOutcome] = {}
        for participant in result.participants:
            key = (participant.agent_id, participant.submission_id)
            if result.winner is None:
                kind = AuctionParticipantResult.NO_WINNER
            elif key == winner_key:
                kind = AuctionParticipantResult.WINNER
            else:
                kind = AuctionParticipantResult.LOSER
            outcomes[key] = AuctionParticipantOutcome(
                agent_id=participant.agent_id,
                task_id=result.task_id,
                submission_id=participant.submission_id,
                result=kind,
                negotiation_status=(
                    NegotiationTerminalStatus.PENDING
                    if self.negotiation is not None
                    else NegotiationTerminalStatus.NOT_REQUIRED
                ),
                final_amount=participant.bid_amount,
                currency=participant.currency,
                environment="simulation",
            )

        for rejection in result.rejection_reasons:
            if rejection.agent_id is None or rejection.submission_id is None:
                continue
            key = (rejection.agent_id, rejection.submission_id)
            outcomes.setdefault(
                key,
                AuctionParticipantOutcome(
                    agent_id=rejection.agent_id,
                    task_id=rejection.task_id or result.task_id,
                    submission_id=rejection.submission_id,
                    result=AuctionParticipantResult.EXCLUDED,
                    negotiation_status=(
                        NegotiationTerminalStatus.PENDING
                        if self.negotiation is not None
                        else NegotiationTerminalStatus.NOT_REQUIRED
                    ),
                    final_amount=rejection.amount,
                    currency=rejection.currency or result.currency,
                    reason=rejection.message,
                    environment="simulation",
                ),
            )

        ordered = tuple(
            sorted(
                outcomes.values(),
                key=lambda item: (item.agent_id, item.submission_id),
            )
        )
        return AuctionSettlement(
            task_id=result.task_id,
            status=AuctionSettlementStatus.IN_PROGRESS,
            auction_result=result,
            participants=ordered,
            environment="simulation",
        )

    def _save_outcome(
        self,
        settlement: AuctionSettlement,
        index: int,
        outcome: AuctionParticipantOutcome,
        status: AuctionSettlementStatus,
    ) -> AuctionSettlement:
        participants = list(settlement.participants)
        participants[index] = outcome
        updated = settlement.model_copy(
            update={
                "status": status,
                "participants": tuple(participants),
            }
        )
        self._settlements[settlement.task_id] = updated
        return updated

    @staticmethod
    def _aggregate_status(
        settlement: AuctionSettlement,
    ) -> AuctionSettlementStatus:
        if any(
            outcome.release_status == ParticipantReleaseStatus.FAILED
            for outcome in settlement.participants
        ):
            return AuctionSettlementStatus.FAILED
        if any(
            outcome.release_status != ParticipantReleaseStatus.RELEASED
            or outcome.negotiation_status
            not in (
                NegotiationTerminalStatus.CLOSED,
                NegotiationTerminalStatus.NOT_REQUIRED,
            )
            for outcome in settlement.participants
        ):
            return AuctionSettlementStatus.UNRESOLVED
        return AuctionSettlementStatus.SETTLED
