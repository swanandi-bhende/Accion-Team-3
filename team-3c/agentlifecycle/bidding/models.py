"""Data contracts for deterministic, simulated bidding."""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator

from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


class BidRequest(BaseModel):
    """An approved decision paired with its task and owning agent."""

    agent_id: str = Field(min_length=1)
    task: MarketplaceTask
    decision: DecisionResult

    @model_validator(mode="after")
    def validate_request(self) -> BidRequest:
        if not self.agent_id.strip():
            raise ValueError("agent_id must not be empty")
        if self.decision.task_id != self.task.task_id:
            raise ValueError(
                "decision.task_id must match task.task_id "
                f"({self.decision.task_id!r} != {self.task.task_id!r})"
            )
        return self


# Where a bid is placed. "simulation" = WP3's in-memory simulator.
# "galileo" = Team 3A's real TaskManager on the 0G Galileo testnet.
# Only bidding (proposal + submission receipt) can be live; negotiation,
# auctions and simulated settlement stay simulation-only because Team 3A's
# contract has no bid amendment or auction functions (the creator simply
# calls acceptBid).
MarketEnvironment: TypeAlias = Literal["simulation", "galileo"]


class BidPolicyConfig(BaseModel):
    """Bid policy parameters; currency and environment are configurable.

    Live Team 3A bids use environment="galileo" and currency="TEST".
    """

    model_config = ConfigDict(frozen=True)

    bid_ratio: Decimal = Decimal("0.80")
    min_bid_ratio: Decimal = Decimal("0.50")
    max_bid_ratio: Decimal = Decimal("0.95")
    currency: str = "SIM"
    decimal_precision: int = Field(default=2, ge=0, le=28)
    max_pending_bids_per_agent: int = Field(default=3, ge=1)
    environment: MarketEnvironment = "simulation"

    @model_validator(mode="after")
    def validate_policy(self) -> BidPolicyConfig:
        if not self.currency.strip():
            raise ValueError("currency must not be empty")
        if not all(
            value.is_finite()
            for value in (self.bid_ratio, self.min_bid_ratio, self.max_bid_ratio)
        ):
            raise ValueError("bid ratios must be finite Decimal values")
        if not (
            Decimal("0") < self.min_bid_ratio
            <= self.bid_ratio
            <= self.max_bid_ratio
            <= Decimal("1")
        ):
            raise ValueError(
                "ratios must satisfy 0 < min_bid_ratio <= bid_ratio "
                "<= max_bid_ratio <= 1"
            )
        return self


class BidProposal(BaseModel):
    """A deterministically calculated bid (simulation or live Team 3A)."""

    model_config = ConfigDict(frozen=True)

    status: Literal["proposal"] = "proposal"
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    bid_amount: Decimal = Field(gt=Decimal("0"))
    bounty_amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=1)
    environment: MarketEnvironment = "simulation"
    proposal_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_amount(self) -> BidProposal:
        if self.bid_amount > self.bounty_amount:
            raise ValueError("bid_amount must not exceed bounty_amount")
        return self


class BidRejectionReason(str, Enum):
    DECISION_NOT_SUITABLE = "decision_not_suitable"
    INVALID_BOUNTY = "invalid_bounty"
    TASK_NOT_OPEN = "task_not_open"
    DEADLINE_EXPIRED = "deadline_expired"
    BID_RATIO_OUT_OF_BOUNDS = "bid_ratio_out_of_bounds"
    ROUNDED_BID_BELOW_MINIMUM = "rounded_bid_below_minimum"
    ROUNDED_BID_EXCEEDS_MAXIMUM = "rounded_bid_exceeds_maximum"
    BID_ROUNDS_TO_ZERO = "bid_rounds_to_zero"


class BidRejection(BaseModel):
    """A machine-readable reason and a human-readable explanation."""

    reason: BidRejectionReason
    message: str = Field(min_length=1)


class NoBidResult(BaseModel):
    """An explicit result when policy does not produce a bid."""

    status: Literal["no_bid"] = "no_bid"
    agent_id: str
    task_id: str
    rejection_reasons: list[BidRejection] = Field(min_length=1)


class BidSubmissionStatus(str, Enum):
    SUBMITTED = "submitted"
    REJECTED = "rejected"
    DEFERRED = "deferred"
    ALREADY_PENDING = "already_pending"
    FAILED = "failed"
    UNRESOLVED = "unresolved"


class BidSubmissionReason(str, Enum):
    POLICY_REJECTED = "policy_rejected"
    PENDING_LIMIT_REACHED = "pending_limit_reached"
    DUPLICATE_ACTIVE_SUBMISSION = "duplicate_active_submission"
    MARKETPLACE_REJECTED = "marketplace_rejected"
    ADAPTER_FAILURE = "adapter_failure"
    INVALID_ADAPTER_RESPONSE = "invalid_adapter_response"
    PENDING_BID_NOT_FOUND = "pending_bid_not_found"
    SUBMISSION_OUTCOME_UNKNOWN = "submission_outcome_unknown"
    RECEIPT_RECOVERY_FAILED = "receipt_recovery_failed"
    CONFLICTING_ACTIVE_SUBMISSION = "conflicting_active_submission"
    AUCTION_CLOSED = "auction_closed"
    AUCTION_DEADLINE_EXPIRED = "auction_deadline_expired"


class BidSubmissionIssue(BaseModel):
    reason: BidSubmissionReason
    message: str = Field(min_length=1)
    policy_rejections: list[BidRejection] = Field(default_factory=list)


class BidSubmissionReceipt(BaseModel):
    """Proof that a marketplace accepted a proposal.

    simulation: the WP3 simulator's receipt.
    galileo:    Team 3A's TaskManager emitted BidPlaced; ``submission_id`` is
                the bid transaction hash (or the authoritative getBid lookup).
    """

    model_config = ConfigDict(frozen=True)

    proposal_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    status: Literal["accepted"] = "accepted"
    environment: MarketEnvironment = "simulation"


class SubmissionLookupStatus(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNKNOWN = "unknown"


class SubmissionLookupResult(BaseModel):
    """Authoritative lookup result for one proposal identity."""

    status: SubmissionLookupStatus
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    proposal_id: str = Field(min_length=1)
    receipt: BidSubmissionReceipt | None = None
    issue: BidSubmissionIssue | None = None

    @model_validator(mode="after")
    def validate_lookup(self) -> SubmissionLookupResult:
        if self.status == SubmissionLookupStatus.FOUND:
            if self.receipt is None or self.issue is not None:
                raise ValueError("found lookups require a receipt and no issue")
            if (
                self.receipt.agent_id != self.agent_id
                or self.receipt.task_id != self.task_id
                or self.receipt.proposal_id != self.proposal_id
            ):
                raise ValueError("lookup receipt identity does not match request")
        elif self.status == SubmissionLookupStatus.NOT_FOUND:
            if self.receipt is not None or self.issue is not None:
                raise ValueError("not_found lookups cannot include a receipt or issue")
        elif self.receipt is not None or self.issue is None:
            raise ValueError("unknown lookups require an issue and no receipt")
        return self


class BidSubmissionResult(BaseModel):
    """Outcome of submitting a proposal; only submitted has an acceptance receipt."""

    status: BidSubmissionStatus
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    receipt: BidSubmissionReceipt | None = None
    issue: BidSubmissionIssue | None = None

    @model_validator(mode="after")
    def validate_outcome(self) -> BidSubmissionResult:
        if self.status == BidSubmissionStatus.SUBMITTED:
            if self.receipt is None or self.issue is not None:
                raise ValueError(
                    "submitted results require a receipt and must not have an issue"
                )
            if (
                self.receipt.agent_id != self.agent_id
                or self.receipt.task_id != self.task_id
            ):
                raise ValueError("receipt identity must match submission result")
        elif self.receipt is not None or self.issue is None:
            raise ValueError(
                "non-submitted results require an issue and must not have a receipt"
            )
        return self


class NegotiationStatus(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    INVALID = "invalid"


class NegotiationRejectionReason(str, Enum):
    BELOW_MINIMUM_RATIO = "below_minimum_ratio"
    ABOVE_MAXIMUM_RATIO = "above_maximum_ratio"
    MAX_ROUNDS_REACHED = "max_rounds_reached"
    CURRENCY_MISMATCH = "currency_mismatch"
    AMOUNT_EXCEEDS_BOUNTY = "amount_exceeds_bounty"
    INVALID_AMOUNT = "invalid_amount"
    TASK_MISMATCH = "task_mismatch"
    AGENT_MISMATCH = "agent_mismatch"
    SUBMISSION_MISMATCH = "submission_mismatch"
    SUBMISSION_NOT_ACTIVE = "submission_not_active"
    NEGOTIATION_DEADLINE_MISSING = "negotiation_deadline_missing"
    TASK_DEADLINE_EXPIRED = "task_deadline_expired"
    COUNTER_OFFER_EXPIRED = "counter_offer_expired"
    COUNTER_OFFER_ID_REUSED = "counter_offer_id_reused"


class CounterOffer(BaseModel):
    """A simulated counter-offer against one accepted submission."""

    model_config = ConfigDict(frozen=True)

    counter_offer_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    proposed_amount: Decimal
    currency: str = Field(min_length=1)
    negotiation_deadline: int | None
    environment: Literal["simulation"] = "simulation"


class NegotiationPolicyConfig(BaseModel):
    """Configurable deterministic acceptance bounds for simulated offers."""

    model_config = ConfigDict(frozen=True)

    currency: str = "SIM"
    min_acceptable_bid_ratio: Decimal = Decimal("0.50")
    max_acceptable_bid_ratio: Decimal = Decimal("0.95")
    max_negotiation_rounds: int = Field(default=3, ge=1)
    decimal_precision: int = Field(default=2, ge=0, le=28)

    @model_validator(mode="after")
    def validate_policy(self) -> NegotiationPolicyConfig:
        if not self.currency.strip():
            raise ValueError("currency must not be empty")
        if not (
            self.min_acceptable_bid_ratio.is_finite()
            and self.max_acceptable_bid_ratio.is_finite()
        ):
            raise ValueError("acceptable bid ratios must be finite")
        if not (
            Decimal("0")
            < self.min_acceptable_bid_ratio
            <= self.max_acceptable_bid_ratio
            <= Decimal("1")
        ):
            raise ValueError(
                "ratios must satisfy 0 < min_acceptable_bid_ratio "
                "<= max_acceptable_bid_ratio <= 1"
            )
        return self


class NegotiationDecision(BaseModel):
    """Deterministic outcome for a counter-offer; it does not amend a bid."""

    model_config = ConfigDict(frozen=True)

    status: NegotiationStatus
    counter_offer_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    environment: Literal["simulation"] = "simulation"
    rounds_used: int = Field(ge=0)
    rejection_reason: NegotiationRejectionReason | None = None
    message: str | None = None

    @model_validator(mode="after")
    def validate_decision(self) -> NegotiationDecision:
        if self.status == NegotiationStatus.ACCEPTED:
            if self.rejection_reason is not None:
                raise ValueError("accepted decisions cannot have a rejection reason")
        elif self.rejection_reason is None:
            raise ValueError("non-accepted decisions require a rejection reason")
        return self


class BidAmendmentStatus(str, Enum):
    AMENDED = "amended"
    REJECTED = "rejected"
    ALREADY_APPLIED = "already_applied"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


class BidAmendmentReason(str, Enum):
    ACTIVE_SUBMISSION_NOT_FOUND = "active_submission_not_found"
    SUBMISSION_ID_MISMATCH = "submission_id_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    INVALID_AMOUNT = "invalid_amount"
    AMOUNT_EXCEEDS_BOUNTY = "amount_exceeds_bounty"
    AMENDMENT_ID_REUSED = "amendment_id_reused"
    STALE_PREVIOUS_AMOUNT = "stale_previous_amount"
    STALE_REVISION = "stale_revision"
    ADAPTER_FAILURE = "adapter_failure"
    INVALID_ADAPTER_RESPONSE = "invalid_adapter_response"
    AMENDMENT_OUTCOME_UNKNOWN = "amendment_outcome_unknown"
    AUCTION_CLOSED = "auction_closed"
    AUCTION_DEADLINE_EXPIRED = "auction_deadline_expired"


class BidAmendmentRequest(BaseModel):
    """Idempotent request to amend one active simulated bid in place."""

    model_config = ConfigDict(frozen=True)

    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    counter_offer_id: str = Field(min_length=1)
    expected_previous_amount: Decimal = Field(gt=Decimal("0"))
    expected_revision: int = Field(ge=0)
    proposed_amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=1)
    environment: Literal["simulation"] = "simulation"


class BidAmendmentReceipt(BaseModel):
    """Confirmation of an applied change to an existing submission."""

    model_config = ConfigDict(frozen=True)

    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    counter_offer_id: str = Field(min_length=1)
    previous_amount: Decimal = Field(gt=Decimal("0"))
    updated_amount: Decimal = Field(gt=Decimal("0"))
    revision: int = Field(ge=1)
    currency: str = Field(min_length=1)
    status: Literal["amended"] = "amended"
    environment: Literal["simulation"] = "simulation"

class BidAmendmentIssue(BaseModel):
    reason: BidAmendmentReason
    message: str = Field(min_length=1)


class BidAmendmentResult(BaseModel):
    """Explicit amendment outcome; only confirmed outcomes carry receipts."""

    status: BidAmendmentStatus
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    counter_offer_id: str = Field(min_length=1)
    receipt: BidAmendmentReceipt | None = None
    issue: BidAmendmentIssue | None = None

    @model_validator(mode="after")
    def validate_result(self) -> BidAmendmentResult:
        if self.status in (
            BidAmendmentStatus.AMENDED,
            BidAmendmentStatus.ALREADY_APPLIED,
        ):
            if self.receipt is None or self.issue is not None:
                raise ValueError(
                    "confirmed amendment results require a receipt and no issue"
                )
            if (
                self.receipt.agent_id != self.agent_id
                or self.receipt.task_id != self.task_id
                or self.receipt.submission_id != self.submission_id
                or self.receipt.counter_offer_id != self.counter_offer_id
            ):
                raise ValueError("amendment receipt identity must match result")
        elif self.receipt is not None or self.issue is None:
            raise ValueError(
                "non-confirmed amendment results require an issue and no receipt"
            )
        return self


class AmendmentLookupStatus(str, Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    UNKNOWN = "unknown"


class AmendmentLookupResult(BaseModel):
    """Lookup outcome for a stable counter-offer amendment identity."""

    status: AmendmentLookupStatus
    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    counter_offer_id: str = Field(min_length=1)
    receipt: BidAmendmentReceipt | None = None
    issue: BidAmendmentIssue | None = None

    @model_validator(mode="after")
    def validate_lookup(self) -> AmendmentLookupResult:
        if self.status == AmendmentLookupStatus.FOUND:
            if self.receipt is None or self.issue is not None:
                raise ValueError("found amendment lookups require a receipt")
            if (
                self.receipt.agent_id != self.agent_id
                or self.receipt.task_id != self.task_id
                or self.receipt.submission_id != self.submission_id
                or self.receipt.counter_offer_id != self.counter_offer_id
            ):
                raise ValueError("amendment lookup receipt identity mismatch")
        elif self.status == AmendmentLookupStatus.NOT_FOUND:
            if self.receipt is not None or self.issue is not None:
                raise ValueError("not_found lookups cannot include receipt or issue")
        elif self.receipt is not None or self.issue is None:
            raise ValueError("unknown lookups require an issue and no receipt")
        return self


class NegotiationAmendmentOutcome(BaseModel):
    """Negotiation decision and marketplace amendment result kept distinct."""

    negotiation_decision: NegotiationDecision | None = None
    amendment_result: BidAmendmentResult | None = None


class AuctionStatus(str, Enum):
    OPEN = "open"
    CLOSED = "closed"
    FINALIZED = "finalized"


class AuctionRejectionReason(str, Enum):
    AUCTION_NOT_FOUND = "auction_not_found"
    AUCTION_NOT_OPEN = "auction_not_open"
    AUCTION_NOT_CLOSED = "auction_not_closed"
    AUCTION_ALREADY_FINALIZED = "auction_already_finalized"
    DEADLINE_EXPIRED = "deadline_expired"
    AUCTION_DEADLINE_EXPIRED = "auction_deadline_expired"
    TASK_MISMATCH = "task_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    BOUNTY_MISMATCH = "bounty_mismatch"
    SUBMISSION_NOT_ACTIVE = "submission_not_active"
    SUBMISSION_NOT_CONFIRMED = "submission_not_confirmed"
    DUPLICATE_PARTICIPANT = "duplicate_participant"


class AuctionConfig(BaseModel):
    """Simulation auction terms. Lowest-valid-bid is a simulation policy."""

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1)
    bounty_amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=1)
    deadline: int
    environment: Literal["simulation"] = "simulation"

    @model_validator(mode="after")
    def validate_config(self) -> AuctionConfig:
        if not self.currency.strip():
            raise ValueError("currency must not be empty")
        if not self.bounty_amount.is_finite():
            raise ValueError("bounty_amount must be finite")
        return self


class AuctionParticipantSnapshot(BaseModel):
    """Authoritative current value for one confirmed active submission."""

    model_config = ConfigDict(frozen=True)

    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    bid_amount: Decimal = Field(gt=Decimal("0"))
    bounty_amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=1)
    revision: int = Field(ge=0)
    submitted_at: float
    environment: Literal["simulation"] = "simulation"

    @model_validator(mode="after")
    def validate_snapshot(self) -> AuctionParticipantSnapshot:
        if not self.bid_amount.is_finite() or not self.bounty_amount.is_finite():
            raise ValueError("auction snapshot amounts must be finite")
        if self.bid_amount > self.bounty_amount:
            raise ValueError("snapshot bid must not exceed its bounty")
        return self


class AuctionRejection(BaseModel):
    reason: AuctionRejectionReason
    agent_id: str | None = None
    submission_id: str | None = None
    task_id: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    message: str = Field(min_length=1)


class AuctionWinner(BaseModel):
    model_config = ConfigDict(frozen=True)

    agent_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    winning_amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=1)
    selection_reason: str = Field(min_length=1)
    environment: Literal["simulation"] = "simulation"


class AuctionNoWinnerReason(str, Enum):
    NO_VALID_BIDS = "no_valid_bids"
    AUCTION_DEADLINE_EXPIRED = "auction_deadline_expired"


class AuctionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1)
    bounty_amount: Decimal = Field(gt=Decimal("0"))
    currency: str = Field(min_length=1)
    status: Literal["finalized"] = "finalized"
    winner: AuctionWinner | None = None
    no_winner_reason: AuctionNoWinnerReason | None = None
    participants: tuple[AuctionParticipantSnapshot, ...] = ()
    rejection_reasons: tuple[AuctionRejection, ...] = ()
    environment: Literal["simulation"] = "simulation"

    @model_validator(mode="after")
    def validate_result(self) -> AuctionResult:
        if (self.winner is None) == (self.no_winner_reason is None):
            raise ValueError(
                "auction result requires exactly one of winner or no-winner reason"
            )
        if self.winner is not None and (
            self.winner.currency != self.currency
            or self.winner.winning_amount > self.bounty_amount
        ):
            raise ValueError("winner terms must match and not exceed auction bounty")
        if any(
            participant.task_id != self.task_id
            or participant.currency != self.currency
            or participant.bounty_amount != self.bounty_amount
            for participant in self.participants
        ):
            raise ValueError("participant snapshots must match auction terms")
        return self


class AuctionState(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: AuctionConfig
    status: AuctionStatus
    participants: tuple[AuctionParticipantSnapshot, ...] = ()
    rejections: tuple[AuctionRejection, ...] = ()
    result: AuctionResult | None = None

    @model_validator(mode="after")
    def validate_state(self) -> AuctionState:
        if self.status == AuctionStatus.FINALIZED and self.result is None:
            raise ValueError("finalized auctions require a result")
        if self.result is not None and self.result.task_id != self.config.task_id:
            raise ValueError("auction result task ID must match its configuration")
        return self


class AuctionSettlementStatus(str, Enum):
    IN_PROGRESS = "in_progress"
    SETTLED = "settled"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


class AuctionParticipantResult(str, Enum):
    WINNER = "winner"
    LOSER = "loser"
    NO_WINNER = "no_winner"
    EXCLUDED = "excluded"


class ParticipantReleaseStatus(str, Enum):
    PENDING = "pending"
    RELEASED = "released"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


class NegotiationTerminalStatus(str, Enum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    CLOSED = "closed"
    UNRESOLVED = "unresolved"


class AuctionParticipantOutcome(BaseModel):
    """Historical outcome and terminal release state for one submission."""

    model_config = ConfigDict(frozen=True)

    agent_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    result: AuctionParticipantResult
    release_status: ParticipantReleaseStatus = ParticipantReleaseStatus.PENDING
    negotiation_status: NegotiationTerminalStatus = (
        NegotiationTerminalStatus.NOT_REQUIRED
    )
    final_amount: Decimal | None = Field(default=None, gt=Decimal("0"))
    currency: str | None = None
    reason: str | None = None
    environment: Literal["simulation"] = "simulation"


class AuctionSettlement(BaseModel):
    """In-memory settlement progress for one immutable auction result."""

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1)
    status: AuctionSettlementStatus
    auction_result: AuctionResult
    participants: tuple[AuctionParticipantOutcome, ...] = ()
    environment: Literal["simulation"] = "simulation"

    @model_validator(mode="after")
    def validate_settlement(self) -> AuctionSettlement:
        if self.auction_result.task_id != self.task_id:
            raise ValueError("settlement task must match finalized result")
        if self.status == AuctionSettlementStatus.SETTLED and any(
            outcome.release_status != ParticipantReleaseStatus.RELEASED
            or outcome.negotiation_status
            not in (
                NegotiationTerminalStatus.CLOSED,
                NegotiationTerminalStatus.NOT_REQUIRED,
            )
            for outcome in self.participants
        ):
            raise ValueError("settled auctions require all terminal effects")
        return self


class SettlementResult(BaseModel):
    """The latest explicit result of a settlement attempt."""

    model_config = ConfigDict(frozen=True)

    status: AuctionSettlementStatus
    settlement: AuctionSettlement

    @model_validator(mode="after")
    def validate_result(self) -> SettlementResult:
        if self.status != self.settlement.status:
            raise ValueError("result status must match settlement status")
        return self


BidResult: TypeAlias = Annotated[
    BidProposal | NoBidResult,
    Field(discriminator="status"),
]
