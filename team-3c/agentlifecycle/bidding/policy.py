"""Pure deterministic bid calculation for the simulated marketplace."""

from __future__ import annotations

import hashlib
import json
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from .models import (
    BidPolicyConfig,
    BidProposal,
    BidRejection,
    BidRejectionReason,
    BidRequest,
    BidResult,
    NoBidResult,
)


def _no_bid(
    request: BidRequest,
    reasons: list[BidRejection],
) -> NoBidResult:
    return NoBidResult(
        agent_id=request.agent_id,
        task_id=request.task.task_id,
        rejection_reasons=reasons,
    )


def _proposal_id(
    *,
    agent_id: str,
    task_id: str,
    bid_amount: Decimal,
    bounty_amount: Decimal,
    currency: str,
    environment: str = "simulation",
) -> str:
    identity = {
        "agent_id": agent_id,
        "task_id": task_id,
        "bid_amount": format(bid_amount, "f"),
        "bounty_amount": format(bounty_amount, "f"),
        "currency": currency,
        "environment": environment,
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    prefix = "sim" if environment == "simulation" else environment
    return f"{prefix}-bid-{hashlib.sha256(encoded.encode('utf-8')).hexdigest()}"


def calculate_bid(
    request: BidRequest,
    config: BidPolicyConfig,
    *,
    now: float | None = None,
) -> BidResult:
    """Return a simulated bid proposal or explicit no-bid result.

    The amount is ``bounty * bid_ratio``, rounded to the configured number
    of decimal places using ``ROUND_HALF_UP``. Supplying ``now`` makes
    deadline evaluation reproducible in tests and callers.
    """
    task = request.task
    reasons: list[BidRejection] = []

    if not request.decision.suitable:
        reasons.append(BidRejection(
            reason=BidRejectionReason.DECISION_NOT_SUITABLE,
            message="The Decision Engine did not approve this task.",
        ))

    try:
        bounty = Decimal(str(task.bounty_amount))
    except (InvalidOperation, ValueError):
        bounty = Decimal("NaN")

    if not bounty.is_finite() or bounty <= 0:
        reasons.append(BidRejection(
            reason=BidRejectionReason.INVALID_BOUNTY,
            message="Bounty must be a finite positive amount.",
        ))

    if (task.status or "").strip().lower() != "open":
        reasons.append(BidRejection(
            reason=BidRejectionReason.TASK_NOT_OPEN,
            message="Task status must be open to place a bid.",
        ))

    current_time = time.time() if now is None else now
    if task.deadline is not None and task.deadline <= current_time:
        reasons.append(BidRejection(
            reason=BidRejectionReason.DEADLINE_EXPIRED,
            message="Task deadline has passed.",
        ))

    if not (
        config.min_bid_ratio
        <= config.bid_ratio
        <= config.max_bid_ratio
    ):
        reasons.append(BidRejection(
            reason=BidRejectionReason.BID_RATIO_OUT_OF_BOUNDS,
            message="Configured bid ratio is outside the permitted ratio bounds.",
        ))

    if reasons:
        return _no_bid(request, reasons)

    quantum = Decimal(1).scaleb(-config.decimal_precision)
    precision = max(
        28,
        max(1, bounty.adjusted() + 1)
        + max(
            len(config.bid_ratio.as_tuple().digits),
            len(config.min_bid_ratio.as_tuple().digits),
            len(config.max_bid_ratio.as_tuple().digits),
        )
        + config.decimal_precision
        + 4,
    )
    with localcontext() as context:
        context.prec = precision
        rounded_bid = (bounty * config.bid_ratio).quantize(
            quantum,
            rounding=ROUND_HALF_UP,
        )
        minimum_bid = bounty * config.min_bid_ratio
        maximum_bid = bounty * config.max_bid_ratio

    if rounded_bid <= 0:
        reasons.append(BidRejection(
            reason=BidRejectionReason.BID_ROUNDS_TO_ZERO,
            message=(
                "The calculated bid rounds to zero at the configured "
                "decimal precision."
            ),
        ))
    if rounded_bid < minimum_bid:
        reasons.append(BidRejection(
            reason=BidRejectionReason.ROUNDED_BID_BELOW_MINIMUM,
            message="Rounded bid is below the configured minimum bid ratio.",
        ))
    if rounded_bid > maximum_bid or rounded_bid > bounty:
        reasons.append(BidRejection(
            reason=BidRejectionReason.ROUNDED_BID_EXCEEDS_MAXIMUM,
            message=(
                "Rounded bid exceeds the configured maximum ratio or bounty."
            ),
        ))

    if reasons:
        return _no_bid(request, reasons)

    return BidProposal(
        agent_id=request.agent_id,
        task_id=task.task_id,
        bid_amount=rounded_bid,
        bounty_amount=bounty,
        currency=config.currency,
        environment=config.environment,
        proposal_id=_proposal_id(
            agent_id=request.agent_id,
            task_id=task.task_id,
            bid_amount=rounded_bid,
            bounty_amount=bounty,
            currency=config.currency,
            environment=config.environment,
        ),
    )
