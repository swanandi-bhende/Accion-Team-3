"""In-memory stateful Bidding Engine for simulated submissions."""

from __future__ import annotations

import asyncio
import time
from contextlib import AsyncExitStack
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .models import (
    AuctionParticipantSnapshot,
    AuctionStatus,
    BidPolicyConfig,
    BidProposal,
    BidRequest,
    BidSubmissionIssue,
    BidSubmissionReason,
    BidSubmissionReceipt,
    BidSubmissionResult,
    BidSubmissionStatus,
    NoBidResult,
    SubmissionLookupResult,
    SubmissionLookupStatus,
)
from .policy import calculate_bid


class SubmissionMarketplaceAdapter(Protocol):
    """Adapter contract for idempotent submission and receipt recovery.

    A future Team 3A adapter must provide authoritative lookup and
    idempotency semantics; this protocol does not assert that the real
    marketplace currently supports either capability.
    """

    async def submit_bid(
        self,
        proposal: BidProposal,
    ) -> BidSubmissionResult:
        """Submit a proposal and return its explicit simulator outcome."""
        ...

    async def find_submission(
        self,
        agent_id: str,
        task_id: str,
        proposal_id: str,
    ) -> SubmissionLookupResult:
        """Find the active accepted submission for this stable identity."""
        ...

    async def release_submission(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
    ) -> bool:
        """Release only the exact active submission after terminal outcome."""
        ...

    async def open_auction(
        self,
        task_id: str,
        deadline: int,
    ) -> bool:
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


@dataclass
class _UnresolvedAttempt:
    request: BidRequest
    proposal: BidProposal
    submission_task: asyncio.Task[BidSubmissionResult] | None = None


class BiddingEngine:
    """Calculate, submit, and track pending bids in process memory.

    Confirmed and unresolved attempts both reserve pending capacity. State is
    not durable across process restarts. Deferred requests are not retried
    automatically; runtime retry integration is a later phase.
    """

    def __init__(
        self,
        config: BidPolicyConfig,
        marketplace: SubmissionMarketplaceAdapter,
        *,
        clock: Callable[[], float] = time.time,
        adapter_timeout_seconds: float = 2.0,
    ) -> None:
        if adapter_timeout_seconds <= 0:
            raise ValueError("adapter_timeout_seconds must be positive")
        self.config = config
        self.marketplace = marketplace
        self._clock = clock
        self._adapter_timeout = adapter_timeout_seconds
        self._pending: dict[str, dict[str, BidSubmissionReceipt]] = {}
        self._unresolved: dict[str, dict[str, _UnresolvedAttempt]] = {}
        self._agent_locks: dict[str, asyncio.Lock] = {}

    def pending_count(self, agent_id: str) -> int:
        """Count accepted and unresolved attempts reserving agent capacity."""
        return (
            len(self._pending.get(agent_id, {}))
            + len(self._unresolved.get(agent_id, {}))
        )

    def pending_bids(
        self,
        agent_id: str,
    ) -> tuple[BidSubmissionReceipt, ...]:
        """Return confirmed active receipts, excluding unresolved attempts."""
        return tuple(self._pending.get(agent_id, {}).values())

    async def confirmed_bids_for_task(
        self,
        task_id: str,
    ) -> tuple[BidSubmissionReceipt, ...]:
        """Return confirmed receipts after in-flight agent submissions settle."""
        async with AsyncExitStack() as stack:
            for agent_id in sorted(self._agent_locks):
                await stack.enter_async_context(self._agent_locks[agent_id])
            return tuple(
                receipts[task_id]
                for receipts in self._pending.values()
                if task_id in receipts
            )

    async def submit_bid(self, request: BidRequest) -> BidSubmissionResult:
        """Calculate, submit, and reconcile a bid using a stable proposal ID."""
        lock = self._agent_locks.setdefault(request.agent_id, asyncio.Lock())
        async with lock:
            pending = self._pending.get(request.agent_id, {})
            if request.task.task_id in pending:
                return self._result(
                    request,
                    BidSubmissionStatus.ALREADY_PENDING,
                    BidSubmissionIssue(
                        reason=BidSubmissionReason.DUPLICATE_ACTIVE_SUBMISSION,
                        message="This agent already has an active bid for the task.",
                    ),
                )

            unresolved = self._unresolved.get(request.agent_id, {})
            if request.task.task_id in unresolved:
                attempt = unresolved[request.task.task_id]
                reconciled = await self._reconcile_attempt(request, attempt)
                if reconciled.status != BidSubmissionStatus.FAILED:
                    return reconciled
                # The adapter authoritatively reports no active acceptance.
                # The same request may now be submitted again using the same
                # deterministic proposal ID.

            calculated = calculate_bid(
                request,
                self.config,
                now=self._clock(),
            )
            if isinstance(calculated, NoBidResult):
                return self._policy_rejection(request, calculated)

            pending = self._pending.get(request.agent_id, {})
            unresolved = self._unresolved.get(request.agent_id, {})
            active_attempt = pending.get(request.task.task_id)
            if active_attempt is not None:
                return self._result(
                    request,
                    BidSubmissionStatus.ALREADY_PENDING,
                    BidSubmissionIssue(
                        reason=BidSubmissionReason.DUPLICATE_ACTIVE_SUBMISSION,
                        message="This agent already has an active bid for the task.",
                    ),
                )
            if request.task.task_id in unresolved:
                return self._unresolved_result(request)
            if len(pending) + len(unresolved) >= (
                self.config.max_pending_bids_per_agent
            ):
                return self._result(
                    request,
                    BidSubmissionStatus.DEFERRED,
                    BidSubmissionIssue(
                        reason=BidSubmissionReason.PENDING_LIMIT_REACHED,
                        message="Agent has reached its pending-bid limit.",
                    ),
                )

            calculated = calculate_bid(
                request,
                self.config,
                now=self._clock(),
            )
            if isinstance(calculated, NoBidResult):
                return self._policy_rejection(request, calculated)

            attempt = _UnresolvedAttempt(request=request, proposal=calculated)
            self._unresolved.setdefault(request.agent_id, {})[
                request.task.task_id
            ] = attempt
            attempt.submission_task = asyncio.create_task(
                self.marketplace.submit_bid(calculated)
            )
            attempt.submission_task.add_done_callback(self._consume_task_exception)

            try:
                done, _ = await asyncio.wait(
                    {attempt.submission_task},
                    timeout=self._adapter_timeout,
                )
            except asyncio.CancelledError:
                await self._reconcile_attempt(request, attempt)
                raise

            if done:
                outcome = self._submission_task_result(attempt.submission_task)
                if outcome is not None:
                    result = self._process_adapter_result(request, attempt, outcome)
                    if result is not None:
                        return result

            return await self._reconcile_attempt(request, attempt)

    async def reconcile_unresolved(
        self,
        agent_id: str,
        task_id: str,
    ) -> BidSubmissionResult:
        """Perform one bounded lookup for a previously uncertain attempt."""
        lock = self._agent_locks.setdefault(agent_id, asyncio.Lock())
        async with lock:
            attempt = self._unresolved.get(agent_id, {}).get(task_id)
            if attempt is None:
                receipt = self._pending.get(agent_id, {}).get(task_id)
                if receipt is not None:
                    return BidSubmissionResult(
                        status=BidSubmissionStatus.ALREADY_PENDING,
                        agent_id=agent_id,
                        task_id=task_id,
                        issue=BidSubmissionIssue(
                            reason=BidSubmissionReason.DUPLICATE_ACTIVE_SUBMISSION,
                            message="This agent already has an active bid for the task.",
                        ),
                    )
                return BidSubmissionResult(
                    status=BidSubmissionStatus.FAILED,
                    agent_id=agent_id,
                    task_id=task_id,
                    issue=BidSubmissionIssue(
                        reason=BidSubmissionReason.PENDING_BID_NOT_FOUND,
                        message="No pending or unresolved attempt exists.",
                    ),
                )
            return await self._reconcile_attempt(attempt.request, attempt)

    async def release_pending_bid(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
    ) -> bool:
        """Release a slot only when the exact confirmed receipt matches."""
        lock = self._agent_locks.setdefault(agent_id, asyncio.Lock())
        async with lock:
            attempt = self._unresolved.get(agent_id, {}).get(task_id)
            if attempt is not None:
                await self._reconcile_attempt(attempt.request, attempt)

            pending = self._pending.get(agent_id, {})
            receipt = pending.get(task_id)
            if receipt is None or receipt.submission_id != submission_id:
                return False
            released = await self._bounded_release(
                agent_id,
                task_id,
                submission_id,
            )
            if not released:
                return False
            del pending[task_id]
            if not pending:
                self._pending.pop(agent_id, None)
            return True

    async def _reconcile_attempt(
        self,
        request: BidRequest,
        attempt: _UnresolvedAttempt,
    ) -> BidSubmissionResult:
        submission_task = attempt.submission_task
        if submission_task is not None and submission_task.done():
            outcome = self._submission_task_result(submission_task)
            if outcome is not None:
                processed = self._process_adapter_result(request, attempt, outcome)
                if processed is not None:
                    return processed

        lookup = await self._bounded_lookup(attempt.proposal)
        if lookup is None:
            return self._unresolved_result(request)
        if (
            lookup.agent_id != attempt.proposal.agent_id
            or lookup.task_id != attempt.proposal.task_id
            or lookup.proposal_id != attempt.proposal.proposal_id
        ):
            return self._unresolved_result(
                request,
                reason=BidSubmissionReason.INVALID_ADAPTER_RESPONSE,
                message="Receipt lookup returned a mismatched identity.",
            )
        if lookup.status == SubmissionLookupStatus.FOUND:
            receipt = lookup.receipt
            if not self._receipt_matches(receipt, attempt.proposal):
                return self._unresolved_result(
                    request,
                    reason=BidSubmissionReason.INVALID_ADAPTER_RESPONSE,
                    message="Receipt lookup returned an invalid acceptance receipt.",
                )
            return self._record_receipt(request, receipt)
        if lookup.status == SubmissionLookupStatus.NOT_FOUND:
            if submission_task is not None and not submission_task.done():
                return self._unresolved_result(request)
            self._remove_unresolved(request.agent_id, request.task.task_id)
            outcome = (
                self._submission_task_result(submission_task)
                if submission_task is not None
                else None
            )
            if (
                outcome is not None
                and outcome.agent_id == attempt.proposal.agent_id
                and outcome.task_id == attempt.proposal.task_id
                and outcome.status == BidSubmissionStatus.FAILED
            ):
                return outcome
            failure_reason = (
                BidSubmissionReason.ADAPTER_FAILURE
                if submission_task is not None
                and not submission_task.cancelled()
                and self._task_raised(submission_task)
                else BidSubmissionReason.RECEIPT_RECOVERY_FAILED
            )
            return self._result(
                request,
                BidSubmissionStatus.FAILED,
                BidSubmissionIssue(
                    reason=failure_reason,
                    message=(
                        "Marketplace confirmed that no active acceptance exists."
                    ),
                ),
            )
        return self._unresolved_result(request)

    def _process_adapter_result(
        self,
        request: BidRequest,
        attempt: _UnresolvedAttempt,
        result: BidSubmissionResult,
    ) -> BidSubmissionResult | None:
        if (
            result.agent_id != attempt.proposal.agent_id
            or result.task_id != attempt.proposal.task_id
        ):
            return None
        if result.status == BidSubmissionStatus.REJECTED:
            self._remove_unresolved(request.agent_id, request.task.task_id)
            return result
        if (
            result.status == BidSubmissionStatus.SUBMITTED
            and self._receipt_matches(result.receipt, attempt.proposal)
        ):
            return self._record_receipt(request, result.receipt)
        # Failed, unresolved, malformed, or mismatched results are not proof
        # of non-acceptance; the authoritative lookup must settle them.
        return None

    def _record_receipt(
        self,
        request: BidRequest,
        receipt: BidSubmissionReceipt,
    ) -> BidSubmissionResult:
        self._remove_unresolved(request.agent_id, request.task.task_id)
        self._pending.setdefault(request.agent_id, {})[
            request.task.task_id
        ] = receipt
        return BidSubmissionResult(
            status=BidSubmissionStatus.SUBMITTED,
            agent_id=request.agent_id,
            task_id=request.task.task_id,
            receipt=receipt,
        )

    async def _bounded_lookup(
        self,
        proposal: BidProposal,
    ) -> SubmissionLookupResult | None:
        lookup_task = asyncio.create_task(
            self.marketplace.find_submission(
                proposal.agent_id,
                proposal.task_id,
                proposal.proposal_id,
            )
        )
        lookup_task.add_done_callback(self._consume_task_exception)
        done, _ = await asyncio.wait({lookup_task}, timeout=self._adapter_timeout)
        if not done:
            return None
        try:
            lookup = lookup_task.result()
        except asyncio.CancelledError:
            return None
        except Exception:
            return None
        if not isinstance(lookup, SubmissionLookupResult):
            return None
        return lookup

    async def _bounded_release(
        self,
        agent_id: str,
        task_id: str,
        submission_id: str,
    ) -> bool:
        release_task = asyncio.create_task(
            self.marketplace.release_submission(
                agent_id,
                task_id,
                submission_id,
            )
        )
        release_task.add_done_callback(self._consume_task_exception)
        try:
            done, _ = await asyncio.wait(
                {release_task},
                timeout=self._adapter_timeout,
            )
        except asyncio.CancelledError:
            release_task.cancel()
            await asyncio.wait({release_task}, timeout=self._adapter_timeout)
            raise
        if not done:
            release_task.cancel()
            done, _ = await asyncio.wait(
                {release_task},
                timeout=self._adapter_timeout,
            )
            if not done:
                return False
        try:
            return release_task.result() is True
        except asyncio.CancelledError:
            return False
        except Exception:
            return False

    def _remove_unresolved(self, agent_id: str, task_id: str) -> None:
        unresolved = self._unresolved.get(agent_id)
        if unresolved is None:
            return
        unresolved.pop(task_id, None)
        if not unresolved:
            self._unresolved.pop(agent_id, None)

    def _unresolved_result(
        self,
        request: BidRequest,
        *,
        reason: BidSubmissionReason = BidSubmissionReason.SUBMISSION_OUTCOME_UNKNOWN,
        message: str = "Submission outcome remains unknown; capacity is reserved.",
    ) -> BidSubmissionResult:
        return self._result(
            request,
            BidSubmissionStatus.UNRESOLVED,
            BidSubmissionIssue(reason=reason, message=message),
        )

    def _policy_rejection(
        self,
        request: BidRequest,
        result: NoBidResult,
    ) -> BidSubmissionResult:
        return self._result(
            request,
            BidSubmissionStatus.REJECTED,
            BidSubmissionIssue(
                reason=BidSubmissionReason.POLICY_REJECTED,
                message="Bid policy did not approve submission.",
                policy_rejections=result.rejection_reasons,
            ),
        )

    @staticmethod
    def _receipt_matches(
        receipt: BidSubmissionReceipt | None,
        proposal: BidProposal,
    ) -> bool:
        return bool(
            receipt is not None
            and receipt.status == "accepted"
            and receipt.environment == proposal.environment
            and receipt.proposal_id == proposal.proposal_id
            and receipt.agent_id == proposal.agent_id
            and receipt.task_id == proposal.task_id
            and receipt.submission_id
        )

    @staticmethod
    def _submission_task_result(
        task: asyncio.Task[BidSubmissionResult],
    ) -> BidSubmissionResult | None:
        if task.cancelled():
            return None
        try:
            result = task.result()
        except BaseException:
            return None
        return result if isinstance(result, BidSubmissionResult) else None

    @staticmethod
    def _task_raised(task: asyncio.Task) -> bool:
        if task.cancelled():
            return False
        try:
            return task.exception() is not None
        except asyncio.CancelledError:
            return False

    @staticmethod
    def _consume_task_exception(task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()

    @staticmethod
    def _result(
        request: BidRequest,
        status: BidSubmissionStatus,
        issue: BidSubmissionIssue,
    ) -> BidSubmissionResult:
        return BidSubmissionResult(
            status=status,
            agent_id=request.agent_id,
            task_id=request.task.task_id,
            issue=issue,
        )
