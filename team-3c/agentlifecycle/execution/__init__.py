"""Doing awarded work and collecting payment (Stream B).

- local_executor.LocalCapabilityExecutor: runs an agent's real handlers.
- award_watcher.AwardWatcher: BidAccepted for our wallet -> work -> recordArtifact.
- settlement_watcher.SettlementWatcher: Completed task -> settleTask.
- active_tasks.make_active_task_counter: real awarded-task count for WP2.
"""
