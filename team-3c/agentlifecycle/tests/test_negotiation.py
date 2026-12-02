"""Tests for deterministic simulated counter-offer evaluation."""

import asyncio
import unittest
from decimal import Decimal

from bidding.models import (
    BidSubmissionReceipt,
    CounterOffer,
    NegotiationPolicyConfig,
    NegotiationRejectionReason,
    NegotiationStatus,
)
from bidding.negotiation import NegotiationEngine


class NegotiationEngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1_800_000_000
        self.engine = NegotiationEngine(
            NegotiationPolicyConfig(
                min_acceptable_bid_ratio=Decimal("0.50"),
                max_acceptable_bid_ratio=Decimal("0.95"),
                max_negotiation_rounds=2,
                decimal_precision=2,
            ),
            clock=lambda: self.now,
        )
        self.receipt = BidSubmissionReceipt(
            proposal_id="proposal-1",
            agent_id="agent-1",
            task_id="task-1",
            submission_id="submission-1",
        )
        self.engine.register_submission(
            self.receipt,
            bounty_amount=Decimal("100"),
            currency="SIM",
            task_deadline=self.now + 3600,
        )

    def offer(
        self,
        offer_id="offer-1",
        *,
        agent_id="agent-1",
        task_id="task-1",
        submission_id="submission-1",
        amount="80",
        currency="SIM",
        deadline=None,
    ):
        return CounterOffer(
            counter_offer_id=offer_id,
            agent_id=agent_id,
            task_id=task_id,
            submission_id=submission_id,
            proposed_amount=Decimal(amount),
            currency=currency,
            negotiation_deadline=(
                self.now + 600 if deadline is None else deadline
            ),
        )

    async def test_valid_acceptable_counter_offer_is_accepted(self):
        decision = await self.engine.evaluate_counter_offer(self.offer())

        self.assertEqual(decision.status, NegotiationStatus.ACCEPTED)
        self.assertEqual(decision.rounds_used, 1)
        self.assertIsNone(decision.rejection_reason)
        self.assertEqual(decision.environment, "simulation")

    async def test_counter_offer_below_minimum_is_rejected(self):
        decision = await self.engine.evaluate_counter_offer(
            self.offer(amount="49.99")
        )

        self.assertEqual(decision.status, NegotiationStatus.REJECTED)
        self.assertEqual(
            decision.rejection_reason,
            NegotiationRejectionReason.BELOW_MINIMUM_RATIO,
        )
        self.assertEqual(decision.rounds_used, 1)

    async def test_counter_offer_exceeding_bounty_is_invalid(self):
        decision = await self.engine.evaluate_counter_offer(
            self.offer(amount="100.01")
        )

        self.assertEqual(decision.status, NegotiationStatus.INVALID)
        self.assertEqual(
            decision.rejection_reason,
            NegotiationRejectionReason.AMOUNT_EXCEEDS_BOUNTY,
        )
        self.assertEqual(decision.rounds_used, 0)

    async def test_currency_mismatch_is_invalid_without_using_round(self):
        decision = await self.engine.evaluate_counter_offer(
            self.offer(currency="USD")
        )

        self.assertEqual(decision.status, NegotiationStatus.INVALID)
        self.assertEqual(
            decision.rejection_reason,
            NegotiationRejectionReason.CURRENCY_MISMATCH,
        )
        self.assertEqual(decision.rounds_used, 0)

    async def test_expired_counter_offer_is_expired(self):
        decision = await self.engine.evaluate_counter_offer(
            self.offer(deadline=self.now)
        )

        self.assertEqual(decision.status, NegotiationStatus.EXPIRED)
        self.assertEqual(
            decision.rejection_reason,
            NegotiationRejectionReason.COUNTER_OFFER_EXPIRED,
        )
        self.assertEqual(decision.rounds_used, 0)

    async def test_expired_task_is_not_negotiable(self):
        engine = NegotiationEngine(
            self.engine.config,
            clock=lambda: self.now,
        )
        engine.register_submission(
            self.receipt,
            bounty_amount=Decimal("100"),
            currency="SIM",
            task_deadline=self.now,
        )

        decision = await engine.evaluate_counter_offer(self.offer())

        self.assertEqual(decision.status, NegotiationStatus.EXPIRED)
        self.assertEqual(
            decision.rejection_reason,
            NegotiationRejectionReason.TASK_DEADLINE_EXPIRED,
        )

    async def test_maximum_negotiation_rounds_are_enforced(self):
        first = await self.engine.evaluate_counter_offer(
            self.offer("offer-1", amount="80")
        )
        second = await self.engine.evaluate_counter_offer(
            self.offer("offer-2", amount="82")
        )
        third = await self.engine.evaluate_counter_offer(
            self.offer("offer-3", amount="84")
        )

        self.assertEqual(first.status, NegotiationStatus.ACCEPTED)
        self.assertEqual(second.status, NegotiationStatus.ACCEPTED)
        self.assertEqual(third.status, NegotiationStatus.REJECTED)
        self.assertEqual(
            third.rejection_reason,
            NegotiationRejectionReason.MAX_ROUNDS_REACHED,
        )
        self.assertEqual(third.rounds_used, 2)

    async def test_duplicate_counter_offer_is_replayed_without_new_round(self):
        offer = self.offer()
        first = await self.engine.evaluate_counter_offer(offer)
        replay = await self.engine.evaluate_counter_offer(offer)

        self.assertEqual(first, replay)
        self.assertEqual(first.rounds_used, 1)
        next_offer = await self.engine.evaluate_counter_offer(
            self.offer("offer-2")
        )
        self.assertEqual(next_offer.rounds_used, 2)

    async def test_counter_offer_id_cannot_be_reused_with_different_terms(self):
        await self.engine.evaluate_counter_offer(self.offer())
        changed = await self.engine.evaluate_counter_offer(
            self.offer(amount="81")
        )

        self.assertEqual(changed.status, NegotiationStatus.INVALID)
        self.assertEqual(
            changed.rejection_reason,
            NegotiationRejectionReason.COUNTER_OFFER_ID_REUSED,
        )
        self.assertEqual(changed.rounds_used, 1)

    async def test_wrong_agent_or_submission_is_invalid(self):
        wrong_agent = await self.engine.evaluate_counter_offer(
            self.offer(agent_id="agent-2")
        )
        wrong_submission = await self.engine.evaluate_counter_offer(
            self.offer(submission_id="submission-other")
        )

        self.assertEqual(wrong_agent.status, NegotiationStatus.INVALID)
        self.assertEqual(
            wrong_agent.rejection_reason,
            NegotiationRejectionReason.AGENT_MISMATCH,
        )
        self.assertEqual(wrong_submission.status, NegotiationStatus.INVALID)
        self.assertEqual(
            wrong_submission.rejection_reason,
            NegotiationRejectionReason.SUBMISSION_NOT_ACTIVE,
        )

    async def test_concurrent_counter_offers_observe_one_round_limit(self):
        engine = NegotiationEngine(
            NegotiationPolicyConfig(max_negotiation_rounds=1),
            clock=lambda: self.now,
        )
        engine.register_submission(
            self.receipt,
            bounty_amount=Decimal("100"),
            currency="SIM",
            task_deadline=self.now + 3600,
        )

        first, second = await asyncio.gather(
            engine.evaluate_counter_offer(
                self.offer("concurrent-1", amount="80")
            ),
            engine.evaluate_counter_offer(
                self.offer("concurrent-2", amount="82")
            ),
        )

        self.assertCountEqual(
            [first.status, second.status],
            [NegotiationStatus.ACCEPTED, NegotiationStatus.REJECTED],
        )
        rejected = (
            first
            if first.status == NegotiationStatus.REJECTED
            else second
        )
        self.assertEqual(
            rejected.rejection_reason,
            NegotiationRejectionReason.MAX_ROUNDS_REACHED,
        )
        self.assertEqual(first.rounds_used, 1)
        self.assertEqual(second.rounds_used, 1)

    async def test_negotiation_sessions_are_independent_per_agent(self):
        other_receipt = BidSubmissionReceipt(
            proposal_id="proposal-2",
            agent_id="agent-2",
            task_id="task-1",
            submission_id="submission-1",
        )
        self.engine.register_submission(
            other_receipt,
            bounty_amount=Decimal("100"),
            currency="SIM",
            task_deadline=self.now + 3600,
        )
        first, second = await asyncio.gather(
            self.engine.evaluate_counter_offer(
                self.offer("agent-one-offer", amount="80")
            ),
            self.engine.evaluate_counter_offer(
                self.offer(
                    "agent-two-offer",
                    agent_id="agent-2",
                    submission_id="submission-1",
                    amount="80",
                )
            ),
        )

        self.assertEqual(first.status, NegotiationStatus.ACCEPTED)
        self.assertEqual(second.status, NegotiationStatus.ACCEPTED)
        self.assertEqual(first.agent_id, "agent-1")
        self.assertEqual(second.agent_id, "agent-2")
        self.assertEqual(first.rounds_used, 1)
        self.assertEqual(second.rounds_used, 1)

    async def test_results_are_deterministic_for_same_registered_inputs(self):
        offer = self.offer()
        first = await self.engine.evaluate_counter_offer(offer)

        second_engine = NegotiationEngine(
            self.engine.config,
            clock=lambda: self.now,
        )
        second_engine.register_submission(
            self.receipt,
            bounty_amount=Decimal("100"),
            currency="SIM",
            task_deadline=self.now + 3600,
        )
        second = await second_engine.evaluate_counter_offer(offer)

        self.assertEqual(first, second)

    async def test_terminal_session_cannot_accept_new_offers(self):
        self.assertTrue(
            await self.engine.end_session("agent-1", "submission-1")
        )
        decision = await self.engine.evaluate_counter_offer(
            self.offer("after-terminal")
        )

        self.assertEqual(decision.status, NegotiationStatus.INVALID)
        self.assertEqual(
            decision.rejection_reason,
            NegotiationRejectionReason.SUBMISSION_NOT_ACTIVE,
        )


if __name__ == "__main__":
    unittest.main()
