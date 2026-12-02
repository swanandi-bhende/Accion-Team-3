"""WP3 orchestration for simulated negotiation and in-place amendments."""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Protocol

from .models import (
    AmendmentLookupResult,
    AmendmentLookupStatus,
    BidAmendmentIssue,
    BidAmendmentReason,
    BidAmendmentReceipt,
    BidAmendmentRequest,
    BidAmendmentResult,
    BidAmendmentStatus,
    BidSubmissionReceipt,
    CounterOffer,
    NegotiationAmendmentOutcome,
    NegotiationDecision,
    NegotiationStatus,
)
from .negotiation import NegotiationEngine


class AmendmentMarketplaceAdapter(Protocol):
    async def amend_bid(
        self,
        request: BidAmendmentRequest,
    ) -> BidAmendmentResult:
        ...

    async def find_amendment(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
        counter_offer_id: str,
    ) -> AmendmentLookupResult:
        ...


@dataclass
class _AmendmentAttempt:
    counter_offer: CounterOffer
    decision: NegotiationDecision
    request: BidAmendmentRequest
    task: asyncio.Task[BidAmendmentResult]


class NegotiationAmendmentService:
    """Evaluate offers and amend accepted simulation bids exactly once.

    This service never creates or replaces a submission. Its in-memory
    amount, replay, and unresolved state is not durable across restarts.
    """

    def __init__(
        self,
        negotiation_engine: NegotiationEngine,
        marketplace: AmendmentMarketplaceAdapter,
        *,
        timeout_seconds: float = 2.0,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.negotiation_engine = negotiation_engine
        self.marketplace = marketplace
        self._timeout = timeout_seconds
        self._current_amounts: dict[tuple[str, str], Decimal] = {}
        self._current_revisions: dict[tuple[str, str], int] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._unresolved: dict[tuple[str, str], _AmendmentAttempt] = {}
        self._completed: dict[
            tuple[str, str, str],
            tuple[str, NegotiationAmendmentOutcome],
        ] = {}

    def register_submission(
        self,
        receipt: BidSubmissionReceipt,
        *,
        bounty_amount: Decimal,
        current_bid_amount: Decimal,
        currency: str,
        task_deadline: int | None = None,
    ) -> None:
        """Register an active accepted receipt and its current bid terms."""
        if (
            not isinstance(bounty_amount, Decimal)
            or not bounty_amount.is_finite()
            or bounty_amount <= 0
        ):
            raise ValueError("bounty_amount must be finite and positive")
        if (
            not isinstance(current_bid_amount, Decimal)
            or not current_bid_amount.is_finite()
            or current_bid_amount <= 0
            or current_bid_amount > bounty_amount
        ):
            raise ValueError("current_bid_amount must be positive and within bounty")
        if currency != self.negotiation_engine.config.currency:
            raise ValueError("currency must match negotiation policy")
        active_amount = getattr(self.marketplace, "active_bid_amount", None)
        if callable(active_amount):
            stored_amount = active_amount(
                receipt.agent_id,
                receipt.task_id,
                receipt.submission_id,
            )
            if stored_amount != current_bid_amount:
                raise ValueError("receipt is not active with the supplied bid amount")
        self.negotiation_engine.register_submission(
            receipt,
            bounty_amount=bounty_amount,
            currency=currency,
            task_deadline=task_deadline,
        )
        key = (receipt.agent_id, receipt.submission_id)
        existing = self._current_amounts.get(key)
        if existing is not None and existing != current_bid_amount:
            raise ValueError("submission is already registered with another amount")
        self._current_amounts[key] = current_bid_amount
        self._current_revisions.setdefault(key, 0)

    async def process_counter_offer(
        self,
        counter_offer: CounterOffer,
    ) -> NegotiationAmendmentOutcome:
        """Evaluate a counter-offer and amend the active bid if accepted."""
        session_key = (counter_offer.agent_id, counter_offer.submission_id)
        lock = self._locks.setdefault(session_key, asyncio.Lock())
        async with lock:
            offer_key = (
                counter_offer.agent_id,
                counter_offer.submission_id,
                counter_offer.counter_offer_id,
            )
            fingerprint = self._offer_fingerprint(counter_offer)
            completed = self._completed.get(offer_key)
            if completed is not None and completed[0] == fingerprint:
                return completed[1]

            prior = self._unresolved.get(session_key)
            if prior is not None:
                resolved = await self._settle_attempt(session_key, prior)
                if resolved.amendment_result is None or (
                    resolved.amendment_result.status
                    == BidAmendmentStatus.UNRESOLVED
                ):
                    return resolved
                if (
                    prior.counter_offer.counter_offer_id
                    == counter_offer.counter_offer_id
                    and self._offer_fingerprint(prior.counter_offer)
                    == fingerprint
                ):
                    return resolved

            decision = await self.negotiation_engine.evaluate_counter_offer(
                counter_offer
            )
            if decision.status != NegotiationStatus.ACCEPTED:
                return NegotiationAmendmentOutcome(
                    negotiation_decision=decision,
                )

            current_amount = self._current_amounts.get(session_key)
            if current_amount is None:
                result = self._result(
                    counter_offer,
                    BidAmendmentStatus.FAILED,
                    BidAmendmentReason.ACTIVE_SUBMISSION_NOT_FOUND,
                    "No current bid amount is registered for this submission.",
                )
                return NegotiationAmendmentOutcome(
                    negotiation_decision=decision,
                    amendment_result=result,
                )

            request = BidAmendmentRequest(
                agent_id=counter_offer.agent_id,
                task_id=counter_offer.task_id,
                submission_id=counter_offer.submission_id,
                counter_offer_id=counter_offer.counter_offer_id,
                expected_previous_amount=current_amount,
                expected_revision=self._current_revisions[session_key],
                proposed_amount=self._round_amount(
                    counter_offer.proposed_amount
                ),
                currency=counter_offer.currency,
                environment=counter_offer.environment,
            )
            task = asyncio.create_task(self.marketplace.amend_bid(request))
            attempt = _AmendmentAttempt(
                counter_offer=counter_offer,
                decision=decision,
                request=request,
                task=task,
            )
            task.add_done_callback(self._consume_task_exception)
            self._unresolved[session_key] = attempt
            try:
                done, _ = await asyncio.wait(
                    {task},
                    timeout=self._timeout,
                )
            except asyncio.CancelledError:
                raise
            if done:
                outcome = self._task_result(task)
                if outcome is not None:
                    processed = self._process_adapter_result(attempt, outcome)
                    if processed is not None:
                        self._unresolved.pop(session_key, None)
                        wrapper = NegotiationAmendmentOutcome(
                            negotiation_decision=decision,
                            amendment_result=processed,
                        )
                        if processed.status in (
                            BidAmendmentStatus.AMENDED,
                            BidAmendmentStatus.ALREADY_APPLIED,
                        ):
                            self._completed[offer_key] = (fingerprint, wrapper)
                        return wrapper
            return await self._settle_attempt(session_key, attempt)

    async def reconcile_unresolved(
        self,
        agent_id: str,
        submission_id: str,
    ) -> NegotiationAmendmentOutcome | None:
        """Perform bounded reconciliation for an uncertain amendment."""
        session_key = (agent_id, submission_id)
        lock = self._locks.setdefault(session_key, asyncio.Lock())
        async with lock:
            attempt = self._unresolved.get(session_key)
            if attempt is None:
                return None
            return await self._settle_attempt(session_key, attempt)

    async def end_session(
        self,
        agent_id: str,
        submission_id: str,
    ) -> bool:
        """Close negotiation state after the owner confirms a terminal event."""
        key = (agent_id, submission_id)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key in self._unresolved:
                raise RuntimeError(
                    "cannot end a negotiation session with an unresolved amendment"
                )
            self._current_amounts.pop(key, None)
            self._current_revisions.pop(key, None)
            return await self.negotiation_engine.end_session(
                agent_id,
                submission_id,
            )

    async def _settle_attempt(
        self,
        session_key: tuple[str, str],
        attempt: _AmendmentAttempt,
    ) -> NegotiationAmendmentOutcome:
        task = attempt.task
        if task.done():
            result = self._task_result(task)
            if result is not None:
                processed = self._process_adapter_result(attempt, result)
                if processed is not None:
                    self._unresolved.pop(session_key, None)
                    wrapper = NegotiationAmendmentOutcome(
                        negotiation_decision=attempt.decision,
                        amendment_result=processed,
                    )
                    if processed.status in (
                        BidAmendmentStatus.AMENDED,
                        BidAmendmentStatus.ALREADY_APPLIED,
                    ):
                        self._completed[
                            (
                                attempt.counter_offer.agent_id,
                                attempt.counter_offer.submission_id,
                                attempt.counter_offer.counter_offer_id,
                            )
                        ] = (
                            self._offer_fingerprint(attempt.counter_offer),
                            wrapper,
                        )
                    return wrapper

        lookup_task = asyncio.create_task(
            self.marketplace.find_amendment(
                attempt.request.agent_id,
                attempt.request.task_id,
                attempt.request.submission_id,
                attempt.request.counter_offer_id,
            )
        )
        lookup_task.add_done_callback(self._consume_task_exception)
        done, _ = await asyncio.wait(
            {lookup_task},
            timeout=self._timeout,
        )
        if not done:
            return self._unresolved_outcome(
                attempt,
                "Amendment lookup timed out; the original request is retained.",
            )
        try:
            lookup = lookup_task.result()
        except asyncio.CancelledError:
            return self._unresolved_outcome(
                attempt,
                "Amendment lookup was cancelled; the original request is retained.",
            )
        except Exception as error:
            return self._unresolved_outcome(
                attempt,
                f"Amendment lookup failed: {error}",
            )
        if not isinstance(lookup, AmendmentLookupResult) or not (
            lookup.agent_id == attempt.request.agent_id
            and lookup.task_id == attempt.request.task_id
            and lookup.submission_id == attempt.request.submission_id
            and lookup.counter_offer_id == attempt.request.counter_offer_id
        ):
            return self._unresolved_outcome(
                attempt,
                "Amendment lookup returned an invalid or mismatched response.",
            )
        if lookup.status == AmendmentLookupStatus.FOUND:
            receipt = lookup.receipt
            if not self._receipt_matches(receipt, attempt.request):
                return self._unresolved_outcome(
                    attempt,
                    "Amendment lookup receipt did not match the original request.",
                )
            result = self._confirmed_result(
                attempt.request,
                BidAmendmentStatus.ALREADY_APPLIED,
                receipt,
            )
            self._update_current_amount(session_key, receipt)
            self._unresolved.pop(session_key, None)
            wrapper = NegotiationAmendmentOutcome(
                negotiation_decision=attempt.decision,
                amendment_result=result,
            )
            self._completed[
                (
                    attempt.counter_offer.agent_id,
                    attempt.counter_offer.submission_id,
                    attempt.counter_offer.counter_offer_id,
                )
            ] = (
                self._offer_fingerprint(attempt.counter_offer),
                wrapper,
            )
            return wrapper
        if lookup.status == AmendmentLookupStatus.UNKNOWN or not task.done():
            return self._unresolved_outcome(
                attempt,
                "Amendment outcome remains unknown; the attempt is retained.",
            )

        self._unresolved.pop(session_key, None)
        reason = (
            task.exception()
            if not task.cancelled()
            else None
        )
        result = self._result(
            attempt.counter_offer,
            BidAmendmentStatus.FAILED,
            BidAmendmentReason.ADAPTER_FAILURE,
            (
                f"Marketplace confirmed no amendment was applied; adapter error: {reason}"
                if reason is not None
                else "Marketplace confirmed no amendment was applied."
            ),
        )
        return NegotiationAmendmentOutcome(
            negotiation_decision=attempt.decision,
            amendment_result=result,
        )

    def _process_adapter_result(
        self,
        attempt: _AmendmentAttempt,
        result: BidAmendmentResult,
    ) -> BidAmendmentResult | None:
        request = attempt.request
        if not (
            result.agent_id == request.agent_id
            and result.task_id == request.task_id
            and result.submission_id == request.submission_id
            and result.counter_offer_id == request.counter_offer_id
        ):
            return None
        if result.status == BidAmendmentStatus.REJECTED:
            return result
        if result.status in (
            BidAmendmentStatus.AMENDED,
            BidAmendmentStatus.ALREADY_APPLIED,
        ) and self._receipt_matches(result.receipt, request):
            self._update_current_amount(
                (request.agent_id, request.submission_id),
                result.receipt,
            )
            return result
        return None

    def _update_current_amount(
        self,
        key: tuple[str, str],
        receipt: BidAmendmentReceipt,
    ) -> None:
        current = self._current_amounts.get(key)
        revision = self._current_revisions.get(key, 0)
        if receipt.revision == revision + 1 and current == receipt.previous_amount:
            self._current_amounts[key] = receipt.updated_amount
            self._current_revisions[key] = receipt.revision
        elif receipt.revision == revision and current == receipt.updated_amount:
            return

    @staticmethod
    def _receipt_matches(
        receipt: BidAmendmentReceipt | None,
        request: BidAmendmentRequest,
    ) -> bool:
        return bool(
            receipt is not None
            and receipt.status == "amended"
            and receipt.environment == "simulation"
            and receipt.agent_id == request.agent_id
            and receipt.task_id == request.task_id
            and receipt.submission_id == request.submission_id
            and receipt.counter_offer_id == request.counter_offer_id
            and receipt.previous_amount == request.expected_previous_amount
            and receipt.updated_amount == request.proposed_amount
            and receipt.currency == request.currency
        )

    def _unresolved_outcome(
        self,
        attempt: _AmendmentAttempt,
        message: str,
    ) -> NegotiationAmendmentOutcome:
        return NegotiationAmendmentOutcome(
            negotiation_decision=attempt.decision,
            amendment_result=self._result(
                attempt.counter_offer,
                BidAmendmentStatus.UNRESOLVED,
                BidAmendmentReason.AMENDMENT_OUTCOME_UNKNOWN,
                message,
            ),
        )

    @staticmethod
    def _confirmed_result(
        request: BidAmendmentRequest,
        status: BidAmendmentStatus,
        receipt: BidAmendmentReceipt,
    ) -> BidAmendmentResult:
        return BidAmendmentResult(
            status=status,
            agent_id=request.agent_id,
            task_id=request.task_id,
            submission_id=request.submission_id,
            counter_offer_id=request.counter_offer_id,
            receipt=receipt,
        )

    @staticmethod
    def _result(
        counter_offer: CounterOffer,
        status: BidAmendmentStatus,
        reason: BidAmendmentReason,
        message: str,
    ) -> BidAmendmentResult:
        return BidAmendmentResult(
            status=status,
            agent_id=counter_offer.agent_id,
            task_id=counter_offer.task_id,
            submission_id=counter_offer.submission_id,
            counter_offer_id=counter_offer.counter_offer_id,
            issue=BidAmendmentIssue(reason=reason, message=message),
        )

    @staticmethod
    def _offer_fingerprint(counter_offer: CounterOffer) -> str:
        payload = counter_offer.model_dump(mode="json")
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _round_amount(self, amount: Decimal) -> Decimal:
        quantum = Decimal(1).scaleb(
            -self.negotiation_engine.config.decimal_precision
        )
        precision = max(
            28,
            len(amount.as_tuple().digits)
            + abs(amount.as_tuple().exponent)
            + self.negotiation_engine.config.decimal_precision
            + 8,
        )
        with localcontext() as context:
            context.prec = precision
            return amount.quantize(quantum, rounding=ROUND_HALF_UP)

    @staticmethod
    def _task_result(
        task: asyncio.Task[BidAmendmentResult],
    ) -> BidAmendmentResult | None:
        if task.cancelled():
            return None
        try:
            value = task.result()
        except BaseException:
            return None
        return value if isinstance(value, BidAmendmentResult) else None

    @staticmethod
    def _consume_task_exception(task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()
