"""Deterministic, in-memory counter-offer evaluation for simulation."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from .models import (
    BidSubmissionReceipt,
    CounterOffer,
    NegotiationDecision,
    NegotiationPolicyConfig,
    NegotiationRejectionReason,
    NegotiationStatus,
)


@dataclass
class _NegotiationSession:
    agent_id: str
    task_id: str
    submission_id: str
    bounty_amount: Decimal
    currency: str
    task_deadline: int | None
    active: bool = True
    rounds_used: int = 0
    outcomes: dict[
        str,
        tuple[str, NegotiationDecision],
    ] = field(default_factory=dict)


class NegotiationEngine:
    """Evaluate counter-offers without changing marketplace submissions.

    Sessions and replay records are in-memory only. Callers must register
    accepted active receipts and end sessions when submissions become terminal.
    """

    def __init__(
        self,
        config: NegotiationPolicyConfig,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self._clock = clock
        self._sessions: dict[tuple[str, str], _NegotiationSession] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    def register_submission(
        self,
        receipt: BidSubmissionReceipt,
        *,
        bounty_amount: Decimal,
        currency: str,
        task_deadline: int | None = None,
    ) -> None:
        """Register an accepted active receipt before evaluating its offers."""
        if receipt.status != "accepted" or receipt.environment != "simulation":
            raise ValueError("negotiation requires a simulation acceptance receipt")
        if (
            not isinstance(bounty_amount, Decimal)
            or not bounty_amount.is_finite()
            or bounty_amount <= 0
        ):
            raise ValueError("bounty_amount must be finite and positive")
        if currency != self.config.currency:
            raise ValueError("submission currency must match negotiation policy")
        key = (receipt.agent_id, receipt.submission_id)
        existing = self._sessions.get(key)
        if existing is not None:
            if (
                existing.task_id != receipt.task_id
                or existing.bounty_amount != bounty_amount
                or existing.currency != currency
                or existing.task_deadline != task_deadline
            ):
                raise ValueError(
                    "submission is already registered with different terms"
                )
            if existing.active:
                return
            raise ValueError("terminal negotiation session cannot be reopened")
        session = _NegotiationSession(
            agent_id=receipt.agent_id,
            task_id=receipt.task_id,
            submission_id=receipt.submission_id,
            bounty_amount=bounty_amount,
            currency=currency,
            task_deadline=task_deadline,
        )
        self._sessions[key] = session

    async def evaluate_counter_offer(
        self,
        counter_offer: CounterOffer,
    ) -> NegotiationDecision:
        """Return one deterministic decision, replaying duplicate offer IDs."""
        key = (counter_offer.agent_id, counter_offer.submission_id)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            session = self._sessions.get(key)
            if session is None:
                wrong_agent_session = next(
                    (
                        candidate
                        for candidate in self._sessions.values()
                        if candidate.submission_id
                        == counter_offer.submission_id
                        and candidate.task_id == counter_offer.task_id
                    ),
                    None,
                )
                reason = (
                    NegotiationRejectionReason.AGENT_MISMATCH
                    if wrong_agent_session is not None
                    else NegotiationRejectionReason.SUBMISSION_NOT_ACTIVE
                )
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    reason,
                    "No active negotiation session matches this agent and submission.",
                    rounds_used=0,
                )

            fingerprint = self._offer_fingerprint(counter_offer)
            prior = session.outcomes.get(counter_offer.counter_offer_id)
            if prior is not None:
                prior_fingerprint, decision = prior
                if prior_fingerprint == fingerprint:
                    return decision
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.COUNTER_OFFER_ID_REUSED,
                    "Counter-offer ID was already used with different terms.",
                    rounds_used=session.rounds_used,
                )

            if counter_offer.task_id != session.task_id:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.TASK_MISMATCH,
                    "Counter-offer task does not match the accepted submission.",
                    rounds_used=session.rounds_used,
                )
            if not session.active:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.SUBMISSION_NOT_ACTIVE,
                    "The accepted submission is no longer active.",
                    rounds_used=session.rounds_used,
                )

            now = self._clock()
            if (
                session.task_deadline is not None
                and session.task_deadline <= now
            ):
                return self._decision(
                    counter_offer,
                    NegotiationStatus.EXPIRED,
                    NegotiationRejectionReason.TASK_DEADLINE_EXPIRED,
                    "The task deadline has passed.",
                    rounds_used=session.rounds_used,
                )
            if counter_offer.negotiation_deadline is None:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.NEGOTIATION_DEADLINE_MISSING,
                    "Counter-offer must include a negotiation deadline.",
                    rounds_used=session.rounds_used,
                )
            if counter_offer.negotiation_deadline <= now:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.EXPIRED,
                    NegotiationRejectionReason.COUNTER_OFFER_EXPIRED,
                    "The counter-offer negotiation deadline has passed.",
                    rounds_used=session.rounds_used,
                )
            if counter_offer.currency != session.currency:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.CURRENCY_MISMATCH,
                    "Counter-offer currency does not match the active submission.",
                    rounds_used=session.rounds_used,
                )
            if (
                not counter_offer.proposed_amount.is_finite()
                or counter_offer.proposed_amount <= 0
            ):
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.INVALID_AMOUNT,
                    "Counter-offer amount must be finite and positive.",
                    rounds_used=session.rounds_used,
                )

            try:
                normalized_amount = self._round_amount(
                    counter_offer.proposed_amount
                )
            except InvalidOperation:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.INVALID_AMOUNT,
                    "Counter-offer amount cannot be represented at configured precision.",
                    rounds_used=session.rounds_used,
                )

            if normalized_amount > session.bounty_amount:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.INVALID,
                    NegotiationRejectionReason.AMOUNT_EXCEEDS_BOUNTY,
                    "Counter-offer amount must not exceed the task bounty.",
                    rounds_used=session.rounds_used,
                )
            if session.rounds_used >= self.config.max_negotiation_rounds:
                return self._decision(
                    counter_offer,
                    NegotiationStatus.REJECTED,
                    NegotiationRejectionReason.MAX_ROUNDS_REACHED,
                    "Maximum negotiation rounds have been reached.",
                    rounds_used=session.rounds_used,
                )

            minimum, maximum = self._acceptable_range(session.bounty_amount)
            session.rounds_used += 1
            if normalized_amount < minimum:
                decision = self._decision(
                    counter_offer,
                    NegotiationStatus.REJECTED,
                    NegotiationRejectionReason.BELOW_MINIMUM_RATIO,
                    "Counter-offer is below the minimum acceptable bid ratio.",
                    rounds_used=session.rounds_used,
                )
            elif normalized_amount > maximum:
                decision = self._decision(
                    counter_offer,
                    NegotiationStatus.REJECTED,
                    NegotiationRejectionReason.ABOVE_MAXIMUM_RATIO,
                    "Counter-offer is above the maximum acceptable bid ratio.",
                    rounds_used=session.rounds_used,
                )
            else:
                decision = self._decision(
                    counter_offer,
                    NegotiationStatus.ACCEPTED,
                    None,
                    "Counter-offer is within the configured acceptable range.",
                    rounds_used=session.rounds_used,
                )
            session.outcomes[counter_offer.counter_offer_id] = (
                fingerprint,
                decision,
            )
            return decision

    async def end_session(
        self,
        agent_id: str,
        submission_id: str,
    ) -> bool:
        """Mark a registered session inactive after an external terminal event."""
        key = (agent_id, submission_id)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            session = self._sessions.get(key)
            if session is None or not session.active:
                return False
            session.active = False
            return True

    @staticmethod
    def _offer_fingerprint(counter_offer: CounterOffer) -> str:
        payload = counter_offer.model_dump(mode="json")
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _round_amount(self, amount: Decimal) -> Decimal:
        quantum = Decimal(1).scaleb(-self.config.decimal_precision)
        precision = max(
            28,
            len(amount.as_tuple().digits)
            + abs(amount.as_tuple().exponent)
            + self.config.decimal_precision
            + 8,
        )
        with localcontext() as context:
            context.prec = precision
            return amount.quantize(quantum, rounding=ROUND_HALF_UP)

    def _acceptable_range(
        self,
        bounty_amount: Decimal,
    ) -> tuple[Decimal, Decimal]:
        precision = max(
            28,
            len(bounty_amount.as_tuple().digits)
            + abs(bounty_amount.as_tuple().exponent)
            + max(
                len(self.config.min_acceptable_bid_ratio.as_tuple().digits),
                len(self.config.max_acceptable_bid_ratio.as_tuple().digits),
            )
            + self.config.decimal_precision
            + 8,
        )
        with localcontext() as context:
            context.prec = precision
            minimum = self._round_amount(
                bounty_amount * self.config.min_acceptable_bid_ratio
            )
            maximum = self._round_amount(
                bounty_amount * self.config.max_acceptable_bid_ratio
            )
        return minimum, min(maximum, bounty_amount)

    @staticmethod
    def _decision(
        counter_offer: CounterOffer,
        status: NegotiationStatus,
        reason: NegotiationRejectionReason | None,
        message: str,
        *,
        rounds_used: int,
    ) -> NegotiationDecision:
        return NegotiationDecision(
            status=status,
            counter_offer_id=counter_offer.counter_offer_id,
            agent_id=counter_offer.agent_id,
            task_id=counter_offer.task_id,
            submission_id=counter_offer.submission_id,
            environment="simulation",
            rounds_used=rounds_used,
            rejection_reason=reason,
            message=message,
        )
