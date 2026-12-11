"""In-memory submission-only simulated marketplace adapter."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from decimal import Decimal

from .models import (
    AmendmentLookupResult,
    AmendmentLookupStatus,
    AuctionParticipantSnapshot,
    AuctionStatus,
    BidAmendmentIssue,
    BidAmendmentReason,
    BidAmendmentReceipt,
    BidAmendmentRequest,
    BidAmendmentResult,
    BidAmendmentStatus,
    BidProposal,
    BidSubmissionIssue,
    BidSubmissionReason,
    BidSubmissionReceipt,
    BidSubmissionResult,
    BidSubmissionStatus,
    SubmissionLookupResult,
    SubmissionLookupStatus,
)

RejectionCallback = Callable[[BidProposal], str | None]
FailureCallback = Callable[[BidProposal], Exception | None]
LookupFailureCallback = Callable[[str, str, str], Exception | None]
AmendmentFailureCallback = Callable[
    [BidAmendmentRequest],
    Exception | None,
]
AmendmentLookupFailureCallback = Callable[
    [str, str, str, str],
    Exception | None,
]


class SimulatedMarketplaceAdapter:
    """Accept simulated proposals without external calls or task settlement.

    Callback hooks make rejection and exception paths deterministic in tests.
    Accepted receipts and active submissions live only in memory.
    """

    def __init__(
        self,
        *,
        rejection_callback: RejectionCallback | None = None,
        failure_callback: FailureCallback | None = None,
        response_failure_callback: FailureCallback | None = None,
        lookup_failure_callback: LookupFailureCallback | None = None,
        amendment_failure_callback: AmendmentFailureCallback | None = None,
        amendment_response_failure_callback: AmendmentFailureCallback | None = None,
        amendment_lookup_failure_callback: AmendmentLookupFailureCallback | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.rejection_callback = rejection_callback
        self.failure_callback = failure_callback
        self.response_failure_callback = response_failure_callback
        self.lookup_failure_callback = lookup_failure_callback
        self.amendment_failure_callback = amendment_failure_callback
        self.amendment_response_failure_callback = (
            amendment_response_failure_callback
        )
        self.amendment_lookup_failure_callback = (
            amendment_lookup_failure_callback
        )
        self._clock = clock
        self._active: dict[tuple[str, str], BidSubmissionReceipt] = {}
        self._active_proposals: dict[tuple[str, str], BidProposal] = {}
        self._active_amounts: dict[tuple[str, str], Decimal] = {}
        self._active_revisions: dict[tuple[str, str], int] = {}
        self._active_submitted_at: dict[tuple[str, str], float] = {}
        self._amendments: dict[
            tuple[str, str, str, str],
            tuple[str, BidAmendmentReceipt],
        ] = {}
        self._released: set[tuple[str, str, str]] = set()
        self._receipts: list[BidSubmissionReceipt] = []
        self._proposals: list[BidProposal] = []
        self._state_lock = asyncio.Lock()
        self._auction_status: dict[str, AuctionStatus] = {}
        self._auction_deadlines: dict[str, int] = {}
        self._finalized_snapshots: dict[
            str,
            tuple[AuctionParticipantSnapshot, ...],
        ] = {}
        self._submission_sequence = 0

    @property
    def accepted_receipts(self) -> tuple[BidSubmissionReceipt, ...]:
        return tuple(self._receipts)

    @property
    def accepted_proposals(self) -> tuple[BidProposal, ...]:
        return tuple(self._proposals)

    def active_bid_amount(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
    ) -> Decimal | None:
        """Return the current amount only for the matching active submission."""
        key = (agent_id, task_id)
        receipt = self._active.get(key)
        if receipt is None or receipt.submission_id != submission_id:
            return None
        return self._active_amounts[key]

    async def submit_bid(self, proposal: BidProposal) -> BidSubmissionResult:
        """Return a receipt only when this simulator accepts the proposal."""
        async with self._state_lock:
            key = (proposal.agent_id, proposal.task_id)
            if key in self._active:
                active_proposal = self._active_proposals[key]
                if active_proposal == proposal:
                    return BidSubmissionResult(
                        status=BidSubmissionStatus.SUBMITTED,
                        agent_id=proposal.agent_id,
                        task_id=proposal.task_id,
                        receipt=self._active[key],
                    )
                return BidSubmissionResult(
                    status=BidSubmissionStatus.REJECTED,
                    agent_id=proposal.agent_id,
                    task_id=proposal.task_id,
                    issue=BidSubmissionIssue(
                        reason=BidSubmissionReason.CONFLICTING_ACTIVE_SUBMISSION,
                        message=(
                            "A different proposal already has an active "
                            "simulated submission for this agent and task."
                        ),
                    ),
                )

            if self._auction_status.get(proposal.task_id) in (
                AuctionStatus.CLOSED,
                AuctionStatus.FINALIZED,
            ):
                return BidSubmissionResult(
                    status=BidSubmissionStatus.REJECTED,
                    agent_id=proposal.agent_id,
                    task_id=proposal.task_id,
                    issue=BidSubmissionIssue(
                        reason=BidSubmissionReason.AUCTION_CLOSED,
                        message="The task auction is closed to new submissions.",
                    ),
                )
            deadline = self._auction_deadlines.get(proposal.task_id)
            if deadline is not None and self._clock() >= deadline:
                return BidSubmissionResult(
                    status=BidSubmissionStatus.REJECTED,
                    agent_id=proposal.agent_id,
                    task_id=proposal.task_id,
                    issue=BidSubmissionIssue(
                        reason=BidSubmissionReason.AUCTION_DEADLINE_EXPIRED,
                        message="Auction deadline has passed.",
                    ),
                )

            if self.failure_callback is not None:
                failure = self.failure_callback(proposal)
                if failure is not None:
                    raise failure

            if self.rejection_callback is not None:
                message = self.rejection_callback(proposal)
                if message is not None:
                    return BidSubmissionResult(
                        status=BidSubmissionStatus.REJECTED,
                        agent_id=proposal.agent_id,
                        task_id=proposal.task_id,
                        issue=BidSubmissionIssue(
                            reason=BidSubmissionReason.MARKETPLACE_REJECTED,
                            message=message,
                        ),
                    )

            self._submission_sequence += 1
            receipt = BidSubmissionReceipt(
                proposal_id=proposal.proposal_id,
                agent_id=proposal.agent_id,
                task_id=proposal.task_id,
                submission_id=(
                    f"sim-submission-{self._submission_sequence:06d}"
                ),
            )
            self._active[key] = receipt
            self._active_proposals[key] = proposal
            self._active_amounts[key] = proposal.bid_amount
            self._active_revisions[key] = 0
            self._active_submitted_at[key] = self._clock()
            self._receipts.append(receipt)
            self._proposals.append(proposal)
            if self.response_failure_callback is not None:
                failure = self.response_failure_callback(proposal)
                if failure is not None:
                    raise failure
            return BidSubmissionResult(
                status=BidSubmissionStatus.SUBMITTED,
                agent_id=proposal.agent_id,
                task_id=proposal.task_id,
                receipt=receipt,
            )

    async def amend_bid(
        self,
        request: BidAmendmentRequest,
    ) -> BidAmendmentResult:
        """Apply an idempotent amount update without creating a submission."""
        async with self._state_lock:
            identity = (
                request.agent_id,
                request.task_id,
                request.submission_id,
                request.counter_offer_id,
            )
            fingerprint = self._amendment_fingerprint(request)
            prior = self._amendments.get(identity)
            if prior is not None:
                prior_fingerprint, receipt = prior
                if prior_fingerprint != fingerprint:
                    return self._amendment_failure(
                        request,
                        BidAmendmentStatus.REJECTED,
                        BidAmendmentReason.AMENDMENT_ID_REUSED,
                        "Counter-offer ID was already used with different amendment terms.",
                    )
                return BidAmendmentResult(
                    status=BidAmendmentStatus.ALREADY_APPLIED,
                    agent_id=request.agent_id,
                    task_id=request.task_id,
                    submission_id=request.submission_id,
                    counter_offer_id=request.counter_offer_id,
                    receipt=receipt,
                )

            key = (request.agent_id, request.task_id)
            receipt = self._active.get(key)
            if receipt is None:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.ACTIVE_SUBMISSION_NOT_FOUND,
                    "No active simulated submission matches this amendment.",
                )
            if receipt.submission_id != request.submission_id:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.SUBMISSION_ID_MISMATCH,
                    "Amendment submission ID does not match the active submission.",
                )

            if self._auction_status.get(request.task_id) in (
                AuctionStatus.CLOSED,
                AuctionStatus.FINALIZED,
            ):
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.AUCTION_CLOSED,
                    "The task auction is closed to bid amendments.",
                )
            deadline = self._auction_deadlines.get(request.task_id)
            if deadline is not None and self._clock() >= deadline:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.AUCTION_DEADLINE_EXPIRED,
                    "Auction deadline has passed.",
                )

            proposal = self._active_proposals[key]
            current_amount = self._active_amounts[key]
            if request.currency != proposal.currency:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.CURRENCY_MISMATCH,
                    "Amendment currency does not match the accepted bid.",
                )
            if (
                not request.proposed_amount.is_finite()
                or request.proposed_amount <= 0
                or not request.expected_previous_amount.is_finite()
                or request.expected_previous_amount <= 0
            ):
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.INVALID_AMOUNT,
                    "Amendment amounts must be finite and positive.",
                )
            if request.proposed_amount > proposal.bounty_amount:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.AMOUNT_EXCEEDS_BOUNTY,
                    "Amended bid must not exceed the original task bounty.",
                )
            if request.expected_revision != self._active_revisions[key]:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.STALE_REVISION,
                    "A newer amendment has already changed this submission.",
                )
            if request.expected_previous_amount != current_amount:
                return self._amendment_failure(
                    request,
                    BidAmendmentStatus.REJECTED,
                    BidAmendmentReason.STALE_PREVIOUS_AMOUNT,
                    "Active bid amount changed after this amendment was prepared.",
                )
            if self.amendment_failure_callback is not None:
                failure = self.amendment_failure_callback(request)
                if failure is not None:
                    raise failure

            amendment_receipt = BidAmendmentReceipt(
                agent_id=request.agent_id,
                task_id=request.task_id,
                submission_id=request.submission_id,
                counter_offer_id=request.counter_offer_id,
                previous_amount=current_amount,
                updated_amount=request.proposed_amount,
                revision=self._active_revisions[key] + 1,
                currency=request.currency,
            )
            self._active_amounts[key] = request.proposed_amount
            self._active_revisions[key] += 1
            self._amendments[identity] = (fingerprint, amendment_receipt)
            if self.amendment_response_failure_callback is not None:
                failure = self.amendment_response_failure_callback(request)
                if failure is not None:
                    raise failure
            return BidAmendmentResult(
                status=BidAmendmentStatus.AMENDED,
                agent_id=request.agent_id,
                task_id=request.task_id,
                submission_id=request.submission_id,
                counter_offer_id=request.counter_offer_id,
                receipt=amendment_receipt,
            )

    async def find_amendment(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
        counter_offer_id: str,
    ) -> AmendmentLookupResult:
        """Look up a previous amendment by its stable submission identity."""
        async with self._state_lock:
            if self.amendment_lookup_failure_callback is not None:
                failure = self.amendment_lookup_failure_callback(
                    agent_id,
                    task_id,
                    submission_id,
                    counter_offer_id,
                )
                if failure is not None:
                    return AmendmentLookupResult(
                        status=AmendmentLookupStatus.UNKNOWN,
                        agent_id=agent_id,
                        task_id=task_id,
                        submission_id=submission_id,
                        counter_offer_id=counter_offer_id,
                        issue=BidAmendmentIssue(
                            reason=BidAmendmentReason.AMENDMENT_OUTCOME_UNKNOWN,
                            message=str(failure),
                        ),
                    )
            identity = (
                agent_id,
                task_id,
                submission_id,
                counter_offer_id,
            )
            stored = self._amendments.get(identity)
            if stored is None:
                return AmendmentLookupResult(
                    status=AmendmentLookupStatus.NOT_FOUND,
                    agent_id=agent_id,
                    task_id=task_id,
                    submission_id=submission_id,
                    counter_offer_id=counter_offer_id,
                )
            return AmendmentLookupResult(
                status=AmendmentLookupStatus.FOUND,
                agent_id=agent_id,
                task_id=task_id,
                submission_id=submission_id,
                counter_offer_id=counter_offer_id,
                receipt=stored[1],
            )

    async def find_submission(
        self,
        agent_id: str,
        task_id: str,
        proposal_id: str,
    ) -> SubmissionLookupResult:
        """Look up an accepted active proposal by its stable identity."""
        async with self._state_lock:
            if self.lookup_failure_callback is not None:
                failure = self.lookup_failure_callback(
                    agent_id,
                    task_id,
                    proposal_id,
                )
                if failure is not None:
                    raise failure
            key = (agent_id, task_id)
            receipt = self._active.get(key)
            if receipt is not None and receipt.proposal_id == proposal_id:
                return SubmissionLookupResult(
                    status=SubmissionLookupStatus.FOUND,
                    agent_id=agent_id,
                    task_id=task_id,
                    proposal_id=proposal_id,
                    receipt=receipt,
                )
            return SubmissionLookupResult(
                status=SubmissionLookupStatus.NOT_FOUND,
                agent_id=agent_id,
                task_id=task_id,
                proposal_id=proposal_id,
            )

    async def release_submission(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
    ) -> bool:
        """Release only the exact active submission after terminal outcome."""
        async with self._state_lock:
            key = (agent_id, task_id)
            receipt = self._active.get(key)
            release_identity = (agent_id, task_id, submission_id)
            if receipt is None:
                return release_identity in self._released
            if receipt.submission_id != submission_id:
                return False
            del self._active[key]
            self._active_proposals.pop(key, None)
            self._active_amounts.pop(key, None)
            self._active_revisions.pop(key, None)
            self._active_submitted_at.pop(key, None)
            self._released.add(release_identity)
            return True

    async def open_auction(
        self,
        task_id: str,
        deadline: int | None = None,
    ) -> bool:
        """Mark a task auction open; no wall-clock auto-close is performed."""
        async with self._state_lock:
            if task_id in self._auction_status:
                return False
            self._auction_status[task_id] = AuctionStatus.OPEN
            if deadline is not None:
                self._auction_deadlines[task_id] = deadline
            return True

    async def close_auction(self, task_id: str) -> bool:
        """Close a registered auction to submissions and amendments."""
        async with self._state_lock:
            status = self._auction_status.get(task_id)
            if status == AuctionStatus.CLOSED:
                return True
            if status != AuctionStatus.OPEN:
                return False
            self._auction_status[task_id] = AuctionStatus.CLOSED
            return True

    async def snapshot_active_submissions(
        self,
        task_id: str,
        confirmed_submission_ids: set[str],
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        """Read a consistent active-bid snapshot for confirmed submissions."""
        async with self._state_lock:
            if self._auction_status.get(task_id) != AuctionStatus.OPEN:
                return ()
            return self._active_snapshot(task_id, confirmed_submission_ids)

    async def finalize_auction(
        self,
        task_id: str,
        confirmed_submission_ids: set[str],
    ) -> tuple[AuctionParticipantSnapshot, ...] | None:
        """Atomically freeze eligible bid state after explicit closure."""
        async with self._state_lock:
            if self._auction_status.get(task_id) == AuctionStatus.FINALIZED:
                return self._finalized_snapshots[task_id]
            if self._auction_status.get(task_id) != AuctionStatus.CLOSED:
                return None
            snapshot = self._active_snapshot(
                task_id,
                confirmed_submission_ids,
            )
            self._finalized_snapshots[task_id] = snapshot
            self._auction_status[task_id] = AuctionStatus.FINALIZED
            return snapshot

    def _active_snapshot(
        self,
        task_id: str,
        confirmed_submission_ids: set[str],
    ) -> tuple[AuctionParticipantSnapshot, ...]:
        snapshots: list[AuctionParticipantSnapshot] = []
        for key, receipt in self._active.items():
            if key[1] != task_id or receipt.submission_id not in confirmed_submission_ids:
                continue
            proposal = self._active_proposals[key]
            snapshots.append(
                AuctionParticipantSnapshot(
                    agent_id=receipt.agent_id,
                    task_id=receipt.task_id,
                    submission_id=receipt.submission_id,
                    bid_amount=self._active_amounts[key],
                    bounty_amount=proposal.bounty_amount,
                    currency=proposal.currency,
                    revision=self._active_revisions[key],
                    submitted_at=self._active_submitted_at[key],
                    environment="simulation",
                )
            )
        return tuple(sorted(snapshots, key=lambda item: (
            item.agent_id,
            item.submission_id,
        )))

    @staticmethod
    def _amendment_fingerprint(request: BidAmendmentRequest) -> str:
        payload = request.model_dump(mode="json")
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _amendment_failure(
        request: BidAmendmentRequest,
        status: BidAmendmentStatus,
        reason: BidAmendmentReason,
        message: str,
    ) -> BidAmendmentResult:
        return BidAmendmentResult(
            status=status,
            agent_id=request.agent_id,
            task_id=request.task_id,
            submission_id=request.submission_id,
            counter_offer_id=request.counter_offer_id,
            issue=BidAmendmentIssue(reason=reason, message=message),
        )
