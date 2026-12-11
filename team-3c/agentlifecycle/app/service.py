"""Team3CService: ONE object that wires all four Team 3C parts to Team 3A.

Stream C, manual C1. ``await Team3CService.build()`` reads agentlifecycle/.env
and builds, in order:

  chain client (Team 3A Galileo) -> wallets -> WP4 event store -> task
  details store -> market indexer -> capability registry (3 agents' real
  handlers) -> Redis agent registry -> WP2 Decision Engine factory (LLM
  fallback table) -> live bid adapter -> WP3 Bidding Engine (environment
  "galileo", currency TEST) -> WP1 AgentRuntime with the live task feed ->
  executor + award watcher + settlement watcher + bid-slot releaser.

``start()`` resets stored agent states (a new process has no agent objects),
initializes + activates every agent that has a wallet key, and runs one
background loop: index -> release bid slots -> awarded work -> settlement.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from agents.models import AgentState
from agents.team3c_agents import TEAM3C_CAPABILITY_CATALOGUE, register_team3c_capabilities
from bidding.engine import BiddingEngine
from bidding.live_adapter import LiveTeamABidAdapter
from bidding.models import BidPolicyConfig
from bidding.runtime_adapter import BiddingEngineBidManager
from chain.client import TeamAChainClient
from chain.settings import load_chain_settings, load_local_env
from decision_engine.factory import DecisionEngineFactory
from execution.active_tasks import make_active_task_counter
from execution.award_watcher import AwardWatcher
from execution.local_executor import LocalCapabilityExecutor
from execution.settlement_watcher import SettlementWatcher
from market.bid_slots import BidSlotReleaser
from market.indexer import ChainMarketIndexer
from market.live_feed import LiveTaskFeed
from market.metadata import SQLiteTaskDetailsStore
from runtime.capability_registry import InMemoryCapabilityRegistry
from runtime.runtime import AgentRuntime
from wallet.local_wallet import EnvWalletManager, WalletConfigurationError
from wp4.event_store import SQLiteEventStore
from wp4.metrics import OutcomeMetrics
from wp4.team3b import Team3BConfig, Team3BExecutionDispatcher

logger = logging.getLogger("team3c.service")


class AwardWatcherOnlyDispatcher:
    """WP1 requires an ExecutionDispatcher. Work does NOT start from the
    runtime: it starts only after Team 3A's BidAccepted, in AwardWatcher."""

    async def dispatch(self, task: Any) -> Any:
        raise RuntimeError("Work runs through AwardWatcher after BidAccepted")


class Team3CService:
    def __init__(self, **parts: Any) -> None:
        self.mode = "live"
        self.client: TeamAChainClient = parts["client"]
        self.wallets = parts["wallets"]
        self.events: SQLiteEventStore = parts["events"]
        self.details: SQLiteTaskDetailsStore = parts["details"]
        self.index: ChainMarketIndexer = parts["index"]
        self.registry = parts["registry"]
        self.capabilities: InMemoryCapabilityRegistry = parts["capabilities"]
        self.factory: DecisionEngineFactory = parts["factory"]
        self.bidding_engine: BiddingEngine = parts["bidding_engine"]
        self.runtime: AgentRuntime = parts["runtime"]
        self.catalogue = TEAM3C_CAPABILITY_CATALOGUE
        self.metrics = OutcomeMetrics(self.events)
        self.loop_seconds = float(parts.get("loop_seconds", 5.0))
        self.agent_ids: list[str] = []
        self.start_errors: dict[str, str] = {}
        self.awards: AwardWatcher | None = None
        self.settlement: SettlementWatcher | None = None
        self.slots = BidSlotReleaser(self.bidding_engine, self.index, self.events)
        self.active_task_counter = parts["active_task_counter"]
        self._stop = asyncio.Event()
        self._loop_task: asyncio.Task | None = None

    # ------------------------------------------------------------------ build
    @classmethod
    async def build(cls, *, model: Any = None, **overrides: Any) -> "Team3CService":
        """Build from agentlifecycle/.env. ``overrides`` (tests only) may
        replace: client, wallets, events, details, index_database, registry,
        cycle_interval_seconds, loop_seconds, adapter_timeout_seconds."""
        load_local_env()
        client = overrides.get("client") or TeamAChainClient.from_settings(load_chain_settings())
        wallets = overrides.get("wallets") or EnvWalletManager()
        events = overrides.get("events") or SQLiteEventStore(
            os.getenv("WP4_EVENT_DATABASE", "").strip() or "data/wp4-events.sqlite3"
        )
        details = overrides.get("details") or SQLiteTaskDetailsStore(
            os.getenv("TEAM3C_MARKET_DATABASE", "").strip() or "data/team3c-market.sqlite3"
        )
        index = ChainMarketIndexer(
            client,
            overrides.get("index_database")
            or os.getenv("TEAM3C_INDEX_DATABASE", "").strip()
            or "data/team3c-market-index.sqlite3",
        )
        capabilities = InMemoryCapabilityRegistry()
        register_team3c_capabilities(capabilities)

        registry = overrides.get("registry")
        if registry is None:
            import redis.asyncio as redis
            from registry.redis_registry import RedisAgentRegistry

            redis_client = redis.from_url(
                os.getenv("REDIS_URL", "redis://localhost:6379"), decode_responses=True
            )
            await redis_client.ping()
            registry = RedisAgentRegistry(redis_client)

        active_task_counter = make_active_task_counter(index, wallets)
        factory_kwargs = dict(
            capability_catalogue=TEAM3C_CAPABILITY_CATALOGUE,
            active_task_counter=active_task_counter,
        )
        factory = (
            DecisionEngineFactory(model, **factory_kwargs)
            if model is not None
            else DecisionEngineFactory.from_configuration(**factory_kwargs)
        )

        adapter = LiveTeamABidAdapter(client, wallets, history_writer=events)
        bidding_engine = BiddingEngine(
            BidPolicyConfig(currency=client.settings.token_symbol, environment="galileo"),
            adapter,
            adapter_timeout_seconds=float(overrides.get("adapter_timeout_seconds", 45)),
        )
        cycle = float(
            overrides.get("cycle_interval_seconds")
            or os.getenv("AGENT_CYCLE_SECONDS", "").strip() or 10
        )
        runtime = AgentRuntime(
            registry,
            marketplace=LiveTaskFeed(index, details, client),
            decision_engine_factory=factory,
            bidding_engine=BiddingEngineBidManager(bidding_engine),
            capability_registry=capabilities,
            history_writer=events,
            execution_dispatcher=AwardWatcherOnlyDispatcher(),
            cycle_interval_seconds=cycle,
        )
        return cls(
            client=client, wallets=wallets, events=events, details=details, index=index,
            registry=registry, capabilities=capabilities, factory=factory,
            bidding_engine=bidding_engine, runtime=runtime,
            active_task_counter=active_task_counter,
            loop_seconds=overrides.get("loop_seconds", 5.0),
        )

    # ------------------------------------------------------------- lifecycle
    def _has_wallet(self, agent_id: str) -> bool:
        try:
            self.wallets.wallet_for(agent_id)
            return True
        except (WalletConfigurationError, KeyError):
            return False

    def _build_team3b_factory(self):
        inference_url = os.getenv("TEAM3B_INFERENCE_URL", "").strip()
        verification_url = os.getenv("TEAM3B_VERIFICATION_URL", "").strip()
        if not inference_url or not verification_url:
            return None
        poll_interval = float(os.getenv("TEAM3B_POLL_INTERVAL_SECONDS", "5"))
        job_timeout = min(float(os.getenv("TEAM3B_JOB_TIMEOUT_SECONDS", "150")), 150.0)
        proof_policy = os.getenv("TEAM3B_PROOF_POLICY", "at_least_one").strip() or "at_least_one"

        def factory(_agent_id: str, wallet: Any) -> Team3BExecutionDispatcher:
            config = Team3BConfig(
                inference_url=inference_url,
                verification_url=verification_url,
                wallet_address=wallet.address,
                poll_interval_seconds=poll_interval,
                job_timeout_seconds=job_timeout,
                proof_policy=proof_policy,
            )
            return Team3BExecutionDispatcher(config, wallet, self.events)

        return factory

    async def start(self) -> None:
        definitions = [d for d in await self.registry.list() if self._has_wallet(d.agent_id)]
        self.agent_ids = [d.agent_id for d in definitions]
        manifests = {d.agent_id: list(d.capability_manifest) for d in definitions}
        executor = LocalCapabilityExecutor(self.capabilities, self.details, manifests)
        team3b_factory = self._build_team3b_factory()
        self.awards = AwardWatcher(
            client=self.client, index=self.index, wallets=self.wallets,
            agent_ids=self.agent_ids, event_store=self.events,
            details_store=self.details, executor=executor,
            team3b_dispatcher_factory=team3b_factory,
        )
        self.settlement = SettlementWatcher(
            client=self.client, index=self.index, wallets=self.wallets,
            agent_ids=self.agent_ids, event_store=self.events,
        )

        # First catch up with the chain so agents see current tasks.
        await self._loop_step()

        for definition in definitions:
            agent_id = definition.agent_id
            try:
                if definition.state != AgentState.REGISTERED:
                    # A new process has no agent objects; the stored state
                    # belongs to the previous run (initialize needs REGISTERED).
                    definition.state = AgentState.REGISTERED
                    await self.registry.update(definition)
                await self.runtime.initialize_agent(agent_id)
                await self.runtime.activate_agent(agent_id)
            except Exception as exc:  # keep the API up; show the reason
                self.start_errors[agent_id] = f"{type(exc).__name__}: {exc}"[:300]
                logger.error("agent %s did not start: %s", agent_id, exc)
        self._stop.clear()
        self._loop_task = asyncio.create_task(self._loop())

    async def _loop_step(self) -> None:
        steps = [("index", self.index.sync_once)]
        if self.agent_ids:
            steps += [
                ("bid slots", lambda: self.slots.release_finished(self.agent_ids)),
                ("awards", self.awards.check_once),
                ("settlement", self.settlement.check_once),
            ]
        for name, step in steps:
            try:
                await step()
            except Exception as exc:
                logger.warning("service loop step %s failed: %s", name, exc)

    async def _loop(self) -> None:
        while not self._stop.is_set():
            await self._loop_step()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.loop_seconds)
            except asyncio.TimeoutError:
                pass

    async def stop(self) -> None:
        self._stop.set()
        if self._loop_task is not None:
            await self._loop_task
            self._loop_task = None
        for agent_id, agent in list(self.runtime.agents.items()):
            if agent.state in (AgentState.ACTIVE, AgentState.PAUSED):
                try:
                    await agent.shutdown()
                except Exception as exc:
                    logger.warning("shutdown of %s failed: %s", agent_id, exc)

    # --------------------------------------------------------------- helpers
    def agent_by_address(self) -> dict[str, str]:
        mapping = {}
        for agent_id in self.agent_ids:
            try:
                mapping[self.wallets.wallet_for(agent_id).address.lower()] = agent_id
            except (WalletConfigurationError, KeyError):
                continue
        return mapping
