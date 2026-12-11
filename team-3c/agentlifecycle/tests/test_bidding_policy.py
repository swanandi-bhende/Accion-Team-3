"""Unit tests for deterministic WP3 bid calculation."""

import unittest
from decimal import Decimal
from unittest.mock import patch

from bidding.models import (
    BidPolicyConfig,
    BidProposal,
    BidRejectionReason,
    BidRequest,
    NoBidResult,
)
from bidding.policy import calculate_bid
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask


def _request(
    *,
    bounty: float = 100.0,
    suitable: bool = True,
    status: str = "open",
    deadline: int | None = None,
    task_id: str = "task-1",
) -> BidRequest:
    task = MarketplaceTask(
        task_id=task_id,
        bounty_amount=bounty,
        status=status,
        deadline=deadline,
    )
    decision = DecisionResult(task_id=task_id, suitable=suitable)
    return BidRequest(agent_id="agent-1", task=task, decision=decision)


class BidPolicyModelTests(unittest.TestCase):
    def test_request_rejects_mismatched_task_ids(self):
        with self.assertRaisesRegex(ValueError, "must match"):
            BidRequest(
                agent_id="agent-1",
                task=MarketplaceTask(task_id="task-1", bounty_amount=100.0),
                decision=DecisionResult(task_id="task-2", suitable=True),
            )

    def test_request_rejects_empty_agent_id(self):
        with self.assertRaisesRegex(ValueError, "agent_id"):
            BidRequest(
                agent_id="  ",
                task=MarketplaceTask(task_id="task-1", bounty_amount=100.0),
                decision=DecisionResult(task_id="task-1", suitable=True),
            )

    def test_invalid_ratio_configuration_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "ratios must satisfy"):
            BidPolicyConfig(
                bid_ratio=Decimal("0.96"),
                min_bid_ratio=Decimal("0.50"),
                max_bid_ratio=Decimal("0.95"),
            )

    def test_invalid_precision_is_rejected(self):
        with self.assertRaises(ValueError):
            BidPolicyConfig(decimal_precision=-1)

    def test_invalid_currency_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "currency"):
            BidPolicyConfig(currency=" ")


class DeterministicBidPolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = BidPolicyConfig()

    def test_suitable_decision_produces_bid(self):
        result = calculate_bid(_request(), self.config, now=100)

        self.assertIsInstance(result, BidProposal)
        self.assertEqual(result.status, "proposal")
        self.assertEqual(result.environment, "simulation")

    def test_100_sim_bounty_at_default_ratio_produces_80_sim(self):
        result = calculate_bid(_request(bounty=100.0), self.config, now=100)

        self.assertIsInstance(result, BidProposal)
        self.assertEqual(result.bid_amount, Decimal("80.00"))
        self.assertEqual(result.bounty_amount, Decimal("100.0"))
        self.assertEqual(result.currency, "SIM")

    def test_same_inputs_produce_same_proposal_and_identifier(self):
        request = _request()

        first = calculate_bid(request, self.config, now=100)
        second = calculate_bid(request, self.config, now=100)

        self.assertEqual(first, second)
        self.assertEqual(first.proposal_id, second.proposal_id)

    def test_unsuitable_decision_produces_no_bid(self):
        result = calculate_bid(_request(suitable=False), self.config, now=100)

        self.assertIsInstance(result, NoBidResult)
        self.assertEqual(
            result.rejection_reasons[0].reason,
            BidRejectionReason.DECISION_NOT_SUITABLE,
        )

    def test_zero_bounty_is_rejected(self):
        result = calculate_bid(_request(bounty=0.0), self.config, now=100)

        self.assertIsInstance(result, NoBidResult)
        self.assertIn(
            BidRejectionReason.INVALID_BOUNTY,
            {reason.reason for reason in result.rejection_reasons},
        )

    def test_expired_task_is_rejected(self):
        result = calculate_bid(
            _request(deadline=100),
            self.config,
            now=100,
        )

        self.assertIsInstance(result, NoBidResult)
        self.assertIn(
            BidRejectionReason.DEADLINE_EXPIRED,
            {reason.reason for reason in result.rejection_reasons},
        )

    def test_non_open_task_is_rejected(self):
        result = calculate_bid(
            _request(status="closed"),
            self.config,
            now=100,
        )

        self.assertIsInstance(result, NoBidResult)
        self.assertIn(
            BidRejectionReason.TASK_NOT_OPEN,
            {reason.reason for reason in result.rejection_reasons},
        )

    def test_rounding_uses_half_up(self):
        config = BidPolicyConfig(
            bid_ratio=Decimal("0.805"),
            min_bid_ratio=Decimal("0.50"),
            max_bid_ratio=Decimal("0.95"),
        )
        result = calculate_bid(_request(bounty=1.0), config, now=100)

        self.assertIsInstance(result, BidProposal)
        self.assertEqual(result.bid_amount, Decimal("0.81"))

    def test_large_bounty_is_quantized_without_decimal_context_overflow(self):
        result = calculate_bid(
            _request(bounty=1e30),
            self.config,
            now=100,
        )

        self.assertIsInstance(result, BidProposal)
        self.assertEqual(result.bid_amount, Decimal("800000000000000000000000000000.00"))

    def test_match_score_does_not_affect_bid_amount(self):
        low_score = _request()
        high_score = _request()
        low_score.decision.match_score = 0.1
        high_score.decision.match_score = 1.0

        low_bid = calculate_bid(low_score, self.config, now=100)
        high_bid = calculate_bid(high_score, self.config, now=100)

        self.assertEqual(low_bid.bid_amount, high_bid.bid_amount)

    def test_very_small_bounty_that_rounds_to_zero_is_rejected(self):
        result = calculate_bid(_request(bounty=0.001), self.config, now=100)

        self.assertIsInstance(result, NoBidResult)
        self.assertIn(
            BidRejectionReason.BID_ROUNDS_TO_ZERO,
            {reason.reason for reason in result.rejection_reasons},
        )

    def test_rounding_cannot_exceed_maximum_ratio(self):
        config = BidPolicyConfig(
            bid_ratio=Decimal("0.95"),
            min_bid_ratio=Decimal("0.50"),
            max_bid_ratio=Decimal("0.95"),
            decimal_precision=2,
        )
        result = calculate_bid(_request(bounty=0.01), config, now=100)

        self.assertIsInstance(result, NoBidResult)
        self.assertIn(
            BidRejectionReason.ROUNDED_BID_EXCEEDS_MAXIMUM,
            {reason.reason for reason in result.rejection_reasons},
        )

    def test_policy_does_not_invoke_external_services(self):
        with (
            patch("interfaces.marketplace.TaskMarketplaceService.get_available_tasks") as marketplace,
            patch("interfaces.bid_manager.BidManager.submit_decision") as bidding,
            patch("interfaces.wallet.WalletManager.get_wallet_address") as wallet,
        ):
            result = calculate_bid(_request(), self.config, now=100)

        self.assertIsInstance(result, BidProposal)
        marketplace.assert_not_called()
        bidding.assert_not_called()
        wallet.assert_not_called()


if __name__ == "__main__":
    unittest.main()
