"""WP3 Bidding Engine handoff tests for the WP1 runtime."""

import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.models import AgentDefinition
from bidding.models import (
    BidRequest,
    BidSubmissionIssue,
    BidSubmissionReason,
    BidSubmissionReceipt,
    BidSubmissionResult,
    BidSubmissionStatus,
)
from bidding.runtime_adapter import BiddingEngineBidManager
from decision_engine.models.decision import DecisionResult
from decision_engine.models.task import MarketplaceTask
from interfaces.bid_manager import BidManager
from interfaces.runtime_services import (
    CapabilityRegistry,
    ExecutionDispatcher,
    HistoryEventWriter,
)
from registry.interface import AgentRegistry
from runtime.runtime import MarketAgent


def _result(
    agent_id: str,
    task_id: str,
    status: BidSubmissionStatus,
) -> BidSubmissionResult:
    if status == BidSubmissionStatus.SUBMITTED:
        return BidSubmissionResult(
            status=status,
            agent_id=agent_id,
            task_id=task_id,
            receipt=BidSubmissionReceipt(
                proposal_id=f"proposal-{task_id}",
                agent_id=agent_id,
                task_id=task_id,
                submission_id=f"submission-{task_id}",
            ),
        )
    return BidSubmissionResult(
        status=status,
        agent_id=agent_id,
        task_id=task_id,
        issue=BidSubmissionIssue(
            reason=(
                BidSubmissionReason.PENDING_LIMIT_REACHED
                if status == BidSubmissionStatus.DEFERRED
                else BidSubmissionReason.SUBMISSION_OUTCOME_UNKNOWN
            ),
            message=f"controlled {status.value} result",
        ),
    )


class ScriptedDecisionEngine:
    ready = True

    def __init__(self, decision_batches):
        self.decision_batches = list(decision_batches)
        self.calls = 0

    async def evaluate_tasks(self, tasks):
        self.calls += 1
        return self.decision_batches.pop(0)


class ScriptedBidManager(BidManager):
    def __init__(self, results=(), reconciliations=()):
        self.results = list(results)
        self.reconciliations = list(reconciliations)
        self.requests: list[BidRequest] = []
        self.reconciliation_calls: list[tuple[str, str]] = []

    async def submit_decision(self, request: BidRequest) -> BidSubmissionResult:
        self.requests.append(request)
        return self.results.pop(0)

    async def reconcile_unresolved(
        self,
        agent_id: str,
        task_id: str,
    ) -> BidSubmissionResult:
        self.reconciliation_calls.append((agent_id, task_id))
        return self.reconciliations.pop(0)


def _task(
    task_id="task-1",
    *,
    bounty=100.0,
    requirements=("text",),
    description="current task",
    status="open",
    deadline=None,
):
    return MarketplaceTask(
        task_id=task_id,
        description=description,
        required_capabilities=list(requirements),
        bounty_amount=bounty,
        status=status,
        deadline=deadline,
        market_context={"environment": "simulation"},
    )


def _decision(task_id="task-1", *, suitable=True, match_score=0.9):
    return DecisionResult(
        task_id=task_id,
        suitable=suitable,
        match_score=match_score,
        reasoning="test decision",
    )


def _agent(
    agent_id,
    task_batches,
    decision_batches,
    bidding,
):
    registry = AsyncMock(spec=AgentRegistry)
    marketplace = Mock()
    marketplace.get_available_tasks = AsyncMock(
        side_effect=list(task_batches)
    )
    decision_engine = ScriptedDecisionEngine(decision_batches)
    capability_registry = AsyncMock(spec=CapabilityRegistry)
    capability_registry.is_capability_available.return_value = True
    history = AsyncMock(spec=HistoryEventWriter)
    dispatcher = Mock(spec=ExecutionDispatcher)
    agent = MarketAgent(
        AgentDefinition(
            agent_id=agent_id,
            name=agent_id,
            capability_manifest=[],
        ),
        registry,
        marketplace=marketplace,
        decision_engine=decision_engine,
        bidding_engine=bidding,
        capability_registry=capability_registry,
        history_writer=history,
        execution_dispatcher=dispatcher,
    )
    return agent, history, decision_engine


async def _run_cycles(agent: MarketAgent, count: int):
    cycles = 0
    real_sleep = asyncio.sleep

    async def stop_after_count(_seconds):
        nonlocal cycles
        cycles += 1
        if cycles == count:
            agent._stop_event.set()
        await real_sleep(0)

    # Patch the runtime's sleep only; yielding here keeps cycle tasks scheduled.
    with patch("runtime.runtime.asyncio.sleep", new=stop_after_count):
        await agent._decision_cycle()


class RuntimeBiddingIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_suitable_decision_sends_matching_bid_request(self):
        task = _task()
        decision = _decision()
        manager = ScriptedBidManager(
            [_result("agent-1", task.task_id, BidSubmissionStatus.SUBMITTED)]
        )
        agent, history, _ = _agent(
            "agent-1",
            [[task]],
            [[decision]],
            manager,
        )

        await _run_cycles(agent, 1)

        self.assertEqual(len(manager.requests), 1)
        request = manager.requests[0]
        self.assertEqual(request.agent_id, "agent-1")
        self.assertEqual(request.task, task)
        self.assertEqual(request.decision, decision)
        self.assertEqual(
            manager.requests[0].task.task_id,
            "task-1",
        )
        completed = [
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "decision_cycle_completed"
        ]
        self.assertEqual(completed[0]["bids_submitted"], 1)

    async def test_adapter_forwards_submission_and_reconciliation(self):
        task = _task()
        request = BidRequest(
            agent_id="agent-1",
            task=task,
            decision=_decision(),
        )
        result = _result(
            "agent-1",
            task.task_id,
            BidSubmissionStatus.SUBMITTED,
        )
        engine = Mock()
        engine.submit_bid = AsyncMock(return_value=result)
        engine.reconcile_unresolved = AsyncMock(return_value=result)
        manager = BiddingEngineBidManager(engine)

        self.assertIs(await manager.submit_decision(request), result)
        self.assertIs(
            await manager.reconcile_unresolved("agent-1", "task-1"),
            result,
        )
        engine.submit_bid.assert_awaited_once_with(request)
        engine.reconcile_unresolved.assert_awaited_once_with(
            "agent-1",
            "task-1",
        )

    async def test_mismatched_receipt_is_unresolved_not_success(self):
        task = _task()
        mismatched_receipt = BidSubmissionReceipt(
            proposal_id="proposal-other-task",
            agent_id="agent-1",
            task_id="other-task",
            submission_id="submission-other-task",
        )
        malformed_result = BidSubmissionResult.model_construct(
            status=BidSubmissionStatus.SUBMITTED,
            agent_id="agent-1",
            task_id=task.task_id,
            receipt=mismatched_receipt,
            issue=None,
        )
        manager = ScriptedBidManager([malformed_result])
        agent, history, _ = _agent(
            "agent-1",
            [[task]],
            [[_decision()]],
            manager,
        )

        await _run_cycles(agent, 1)

        self.assertEqual(agent._unresolved_bid_requests.keys(), {"task-1"})
        cycle = next(
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "decision_cycle_completed"
        )
        outcome = next(
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "bid_submission_outcome"
        )
        self.assertEqual(cycle["bids_submitted"], 0)
        self.assertEqual(outcome["status"], "unresolved")

    async def test_unsuitable_decision_never_reaches_bidding(self):
        manager = ScriptedBidManager()
        agent, _, _ = _agent(
            "agent-1",
            [[_task()]],
            [[_decision(suitable=False)]],
            manager,
        )

        await _run_cycles(agent, 1)

        self.assertEqual(manager.requests, [])

    async def test_missing_task_reference_raises_integration_error(self):
        manager = ScriptedBidManager()
        agent, _, _ = _agent(
            "agent-1",
            [[_task(task_id="different-task")]],
            [[_decision(task_id="missing-task")]],
            manager,
        )

        with self.assertRaisesRegex(RuntimeError, "missing marketplace task"):
            await _run_cycles(agent, 1)
        self.assertEqual(manager.requests, [])

    async def test_only_valid_success_receipt_increments_count(self):
        for status in (
            BidSubmissionStatus.REJECTED,
            BidSubmissionStatus.DEFERRED,
            BidSubmissionStatus.ALREADY_PENDING,
            BidSubmissionStatus.FAILED,
            BidSubmissionStatus.UNRESOLVED,
        ):
            with self.subTest(status=status.value):
                task = _task()
                agent_id = f"agent-{status.value}"
                manager = ScriptedBidManager(
                    [_result(agent_id, task.task_id, status)]
                )
                agent, history, _ = _agent(
                    agent_id,
                    [[task]],
                    [[_decision()]],
                    manager,
                )
                await _run_cycles(agent, 1)
                cycles = [
                    call.args[0]
                    for call in history.write_event.await_args_list
                    if call.args[0]["event_type"] == "decision_cycle_completed"
                ]
                self.assertEqual(cycles[0]["bids_submitted"], 0)
                outcomes = [
                    call.args[0]
                    for call in history.write_event.await_args_list
                    if call.args[0]["event_type"] == "bid_submission_outcome"
                ]
                self.assertEqual(outcomes[0]["status"], status.value)

    async def test_none_return_is_failed_not_success(self):
        manager = ScriptedBidManager([None])
        agent, history, _ = _agent(
            "agent-1",
            [[_task()]],
            [[_decision()]],
            manager,
        )

        await _run_cycles(agent, 1)

        outcomes = [
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "bid_submission_outcome"
        ]
        self.assertEqual(outcomes[0]["status"], "failed")
        self.assertEqual(
            outcomes[0]["reason"],
            "invalid_bid_manager_result",
        )

    async def test_deferred_request_retries_without_new_wp2_approval(self):
        task = _task()
        manager = ScriptedBidManager([
            _result("agent-1", task.task_id, BidSubmissionStatus.DEFERRED),
            _result("agent-1", task.task_id, BidSubmissionStatus.SUBMITTED),
        ])
        agent, history, decision_engine = _agent(
            "agent-1",
            [[task], [task]],
            [[_decision()], []],
            manager,
        )

        await _run_cycles(agent, 2)

        self.assertEqual(decision_engine.calls, 2)
        self.assertEqual(len(manager.requests), 2)
        self.assertEqual(
            [request.task.task_id for request in manager.requests],
            ["task-1", "task-1"],
        )
        self.assertEqual(agent._deferred_bid_requests, {})
        cycle_events = [
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "decision_cycle_completed"
        ]
        self.assertEqual([event["bids_submitted"] for event in cycle_events], [0, 1])

    async def test_changed_requirements_invalidate_old_deferred_approval(self):
        first_task = _task(requirements=("text",))
        changed_task = _task(requirements=("image",))
        old_decision = _decision(match_score=0.9)
        new_decision = _decision(match_score=0.95)
        manager = ScriptedBidManager([
            _result("agent-1", "task-1", BidSubmissionStatus.DEFERRED),
            _result("agent-1", "task-1", BidSubmissionStatus.SUBMITTED),
        ])
        agent, _, _ = _agent(
            "agent-1",
            [[first_task], [changed_task]],
            [[old_decision], [new_decision]],
            manager,
        )

        await _run_cycles(agent, 2)

        self.assertEqual(len(manager.requests), 2)
        self.assertEqual(manager.requests[0].decision, old_decision)
        self.assertEqual(manager.requests[1].decision, new_decision)
        self.assertEqual(
            manager.requests[1].task.required_capabilities,
            ["image"],
        )

    async def test_unresolved_request_is_reconciled_without_market_listing(self):
        task = _task()
        manager = ScriptedBidManager(
            [_result("agent-1", task.task_id, BidSubmissionStatus.UNRESOLVED)],
            [
                _result(
                    "agent-1",
                    task.task_id,
                    BidSubmissionStatus.SUBMITTED,
                )
            ],
        )
        agent, history, _ = _agent(
            "agent-1",
            [[task], []],
            [[_decision()], []],
            manager,
        )

        await _run_cycles(agent, 2)

        self.assertEqual(manager.reconciliation_calls, [("agent-1", "task-1")])
        self.assertEqual(agent._unresolved_bid_requests, {})
        outcomes = [
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "bid_submission_outcome"
        ]
        self.assertEqual(
            [event["status"] for event in outcomes],
            ["unresolved", "submitted"],
        )
        cycles = [
            call.args[0]
            for call in history.write_event.await_args_list
            if call.args[0]["event_type"] == "decision_cycle_completed"
        ]
        self.assertEqual([event["bids_submitted"] for event in cycles], [0, 1])

    async def test_multiple_agents_keep_deferred_requests_isolated(self):
        agent_one = "agent-one"
        agent_two = "agent-two"
        manager_one = ScriptedBidManager([
            _result(agent_one, "task-one", BidSubmissionStatus.DEFERRED),
            _result(agent_one, "task-one", BidSubmissionStatus.SUBMITTED),
        ])
        manager_two = ScriptedBidManager([
            _result(agent_two, "task-two", BidSubmissionStatus.DEFERRED),
            _result(agent_two, "task-two", BidSubmissionStatus.SUBMITTED),
        ])
        first, _, _ = _agent(
            agent_one,
            [[_task("task-one")], [_task("task-one")]],
            [[_decision("task-one")], []],
            manager_one,
        )
        second, _, _ = _agent(
            agent_two,
            [[_task("task-two")], [_task("task-two")]],
            [[_decision("task-two")], []],
            manager_two,
        )

        await _run_cycles(first, 2)
        await _run_cycles(second, 2)

        self.assertEqual(first._deferred_bid_requests, {})
        self.assertEqual(second._deferred_bid_requests, {})
        self.assertCountEqual(
            [request.agent_id for request in manager_one.requests + manager_two.requests],
            [agent_one, agent_two, agent_one, agent_two],
        )


if __name__ == "__main__":
    unittest.main()
