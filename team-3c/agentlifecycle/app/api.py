"""Team 3C HTTP API for the UI (Stream C, manual C2-C3 - the FROZEN contract).

Run from the agentlifecycle folder:

    .venv\\Scripts\\python -m uvicorn app.api:app --port 8000

Amounts are strings in human units ("8.1") plus *_units strings (integers in
the token's smallest unit). Errors are {"code", "message"}.
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any, Awaitable, Callable

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from chain.settings import load_local_env
from market.metadata import TaskDetails

from .service import Team3CService

logger = logging.getLogger("team3c.api")

LIFECYCLE_ACTIONS = ("initialize", "activate", "pause", "resume", "shutdown")
# Routine bookkeeping events hidden from activity feeds (still stored and
# still counted in metrics; ask for them explicitly with event_type=...).
ROUTINE_EVENTS = frozenset({
    "decision_cycle_completed", "bid_submission_outcome", "bid_submission_completed",
})
EXPLORER_URL = "https://chainscan-galileo.0g.ai"


def _human(service: Team3CService, units: int | str | None) -> str | None:
    if units is None or units == "":
        return None
    value: Decimal = service.client.from_units(int(units))
    return format(value.normalize(), "f")


class ApiError(HTTPException):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(status_code=status, detail={"code": code, "message": message})


def create_app(
    service_factory: Callable[[], Awaitable[Team3CService]] | None = None,
    *,
    start_service: bool = True,
) -> FastAPI:
    factory = service_factory or Team3CService.build

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service = await factory()
        app.state.service = service
        if start_service:
            await service.start()
        try:
            yield
        finally:
            if start_service:
                await service.stop()

    app = FastAPI(title="Team 3C Agent Marketplace API", version="1.0", lifespan=lifespan)
    load_local_env()
    raw_origins = os.getenv(
        "CORS_ALLOW_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    )
    allow_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        detail = exc.detail
        if isinstance(detail, dict) and "code" in detail:
            return JSONResponse(status_code=exc.status_code, content=detail)
        return JSONResponse(status_code=exc.status_code,
                            content={"code": f"HTTP{exc.status_code}", "message": str(detail)})

    def svc(request: Request) -> Team3CService:
        return request.app.state.service

    # ------------------------------------------------------------- builders
    async def task_summary(service: Team3CService, task, details) -> dict[str, Any]:
        agents = service.agent_by_address()
        return {
            "task_id": task.task_id,
            "title": details.title if details else None,
            "description": details.description if details else None,
            "has_details": details is not None,
            "creator": task.creator,
            "description_hash": task.description_hash,
            "deadline": task.deadline,
            "bounty": _human(service, task.bounty_units),
            "bounty_units": str(task.bounty_units),
            "funded": _human(service, task.funded_units),
            "funded_units": str(task.funded_units),
            "fully_funded": task.fully_funded,
            "status": task.status,
            "worker": task.worker,
            "worker_agent_id": agents.get((task.worker or "").lower()),
            "bid_count": task.bid_count,
            "artifact_hash": task.artifact_hash,
            "created_block": task.created_block,
            "environment": "galileo",
        }

    async def safe_details(service: Team3CService, description_hash: str):
        try:
            return await service.details.get_details(description_hash)
        except ValueError:
            return None  # stored details do not match the chain: treat as missing

    async def newest_events(service: Team3CService, *, limit: int,
                            exclude: frozenset[str] = frozenset(), **filters) -> list[dict]:
        events = await service.events.list_events(limit=5000, **filters)
        newest = [e for e in reversed(events) if e.get("event_type") not in exclude]
        return newest[:limit]

    async def agent_view(service: Team3CService, definition) -> dict[str, Any]:
        runtime_agent = service.runtime.agents.get(definition.agent_id)
        state = runtime_agent.state.value if runtime_agent else definition.state.value
        balances = None
        if definition.wallet_address:
            try:
                native = await service.client.aio.native_balance(definition.wallet_address)
                token = await service.client.aio.token_balance(definition.wallet_address)
                balances = {
                    "native": format((Decimal(native) / Decimal(10**18)).normalize(), "f"),
                    "token": _human(service, token),
                }
            except Exception:
                balances = None
        try:
            active = await service.active_task_counter(definition.agent_id)
        except Exception:
            active = 0
        return {
            "agent_id": definition.agent_id,
            "name": definition.name,
            "state": state,
            "capability_manifest": list(definition.capability_manifest),
            "wallet_address": definition.wallet_address,
            "balances": balances,
            "active_tasks": active,
            "start_error": service.start_errors.get(definition.agent_id),
        }

    # ------------------------------------------------------------- endpoints
    @app.get("/api/health")
    async def health(request: Request):
        service = svc(request)
        try:
            latest = await service.client.aio.block_number()
        except Exception:
            latest = None
        active = sum(1 for a in service.runtime.agents.values() if a.state.value == "ACTIVE")
        return {
            "status": "ok", "mode": service.mode,
            "chain_id": service.client.settings.chain_id,
            "latest_block": latest, "indexed_block": service.index.last_block,
            "agents_active": active,
        }

    @app.get("/api/config")
    async def config(request: Request):
        settings = svc(request).client.settings
        return {
            "mode": svc(request).mode,
            "chain_id": settings.chain_id,
            "rpc_url": settings.rpc_url,
            "explorer_url": EXPLORER_URL,
            "contracts": {
                name: settings.addresses.get(name)
                for name in ("TaskManager", "EscrowContract", "SettlementContract", "Token")
            },
            "token": {"symbol": settings.token_symbol, "decimals": settings.token_decimals},
        }

    @app.get("/api/capabilities")
    async def capabilities(request: Request):
        catalogue = svc(request).catalogue
        return {"capabilities": [
            {"id": item["id"], "description": item["description"]}
            for item in json.loads(catalogue.for_prompt())
        ]}

    @app.post("/api/task-details")
    async def put_task_details(request: Request):
        try:
            details = TaskDetails.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise ApiError(400, "InvalidTaskDetails", str(exc)[:500])
        digest = await svc(request).details.put_details(details)
        return {"description_hash": digest,
                "details": details.model_dump(mode="json", exclude_none=True)}

    @app.get("/api/task-details/{description_hash}")
    async def get_task_details(request: Request, description_hash: str):
        details = await safe_details(svc(request), description_hash)
        if details is None:
            raise ApiError(404, "TaskDetailsNotFound", description_hash)
        return details.model_dump(mode="json", exclude_none=True)

    @app.get("/api/tasks")
    async def list_tasks(
        request: Request,
        status: str | None = None,
        creator: str | None = None,
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ):
        service = svc(request)
        tasks = await service.index.list_tasks(status=status, limit=1000)
        if creator:
            tasks = [t for t in tasks if t.creator.lower() == creator.lower()]
        tasks = tasks[offset: offset + limit]
        return {"tasks": [
            await task_summary(service, t, await safe_details(service, t.description_hash))
            for t in tasks
        ]}

    @app.get("/api/tasks/{task_id}")
    async def task_detail(request: Request, task_id: str):
        service = svc(request)
        task = await service.index.get_task(task_id.lower())
        if task is None:
            raise ApiError(404, "TaskNotFound", task_id)
        details = await safe_details(service, task.description_hash)
        agents = service.agent_by_address()
        bids = [{
            "bidder": b.bidder, "agent_id": agents.get(b.bidder.lower()),
            "price": _human(service, b.price_units), "price_units": str(b.price_units),
            "eta_seconds": b.eta_seconds, "tx_hash": b.tx_hash, "block_number": b.block_number,
        } for b in await service.index.list_bids(task.task_id)]

        decisions = []
        for event in await service.events.list_events(
            task_id=task.task_id, event_type="decision_evaluated", limit=500
        ):
            decision = event.get("decision") or {}
            agent_id = event.get("agent_id")
            model = None
            agent = service.runtime.agents.get(agent_id)
            if agent is not None:
                for record in reversed(agent.decision_engine.history.recent()):
                    if record.task_id == task.task_id:
                        model = record.metadata.get("model")
                        break
            decisions.append({
                "agent_id": agent_id,
                "suitable": bool(decision.get("suitable")),
                "match_score": decision.get("match_score"),
                "rejection_reasons": decision.get("rejection_reasons") or [],
                "required_capabilities": decision.get("required_capabilities") or [],
                "capability_gap": decision.get("capability_gap") or [],
                "reasoning": decision.get("reasoning"),
                "model": model,
            })

        results = [{
            "result_hash": result_hash,
            "agent_id": result.agent_id,
            "capabilities": result.capabilities,
            "outputs": result.outputs,
            "executed_by": result.executed_by,
            "produced_at": result.produced_at,
        } for result_hash, result in await service.details.results_for_task(task.task_id)]

        settlement = None
        if task.settlement:
            settlement = {
                "worker": task.settlement.get("worker"),
                "worker_amount": _human(service, task.settlement.get("workerAmount")),
                "staker_amount": _human(service, task.settlement.get("stakerAmount")),
                "treasury_amount": _human(service, task.settlement.get("treasuryAmount")),
                "tx_hash": task.settlement.get("tx_hash"),
            }
        return {
            "task": await task_summary(service, task, details),
            "details": details.model_dump(mode="json", exclude_none=True) if details else None,
            "bids": bids,
            "decisions": decisions,
            "execution": await service.events.get_execution(task.task_id),
            "results": results,
            "settlement": settlement,
            "events": await newest_events(service, limit=100, exclude=ROUTINE_EVENTS,
                                          task_id=task.task_id),
        }

    @app.get("/api/agents")
    async def list_agents(request: Request):
        service = svc(request)
        return {"agents": [await agent_view(service, d) for d in await service.registry.list()]}

    @app.get("/api/agents/{agent_id}")
    async def get_agent(request: Request, agent_id: str):
        service = svc(request)
        definition = await service.registry.get(agent_id)
        if definition is None:
            raise ApiError(404, "AgentNotFound", agent_id)
        view = await agent_view(service, definition)
        view["metrics"] = await service.metrics.snapshot(agent_id=agent_id)
        view["recent_events"] = await newest_events(
            service, limit=50, exclude=ROUTINE_EVENTS, agent_id=agent_id
        )
        return view

    @app.post("/api/agents/{agent_id}/{action}")
    async def agent_action(request: Request, agent_id: str, action: str):
        service = svc(request)
        if action not in LIFECYCLE_ACTIONS:
            raise ApiError(404, "UnknownAction", action)
        if await service.registry.get(agent_id) is None:
            raise ApiError(404, "AgentNotFound", agent_id)
        try:
            await getattr(service.runtime, f"{action}_agent")(agent_id)
        except RuntimeError as exc:
            raise ApiError(409, "InvalidTransition", str(exc))
        except ValueError as exc:
            raise ApiError(404, "AgentNotLoaded", str(exc))
        agent = service.runtime.agents.get(agent_id)
        return {"agent_id": agent_id, "state": agent.state.value if agent else None}

    @app.get("/api/events")
    async def events(
        request: Request,
        agent_id: str | None = None,
        task_id: str | None = None,
        event_type: str | None = None,
        limit: int = Query(100, ge=1, le=1000),
        include_routine: bool = False,
    ):
        """Newest first. Routine bookkeeping events are hidden unless
        include_routine=true or event_type names one explicitly."""
        filters = {k: v for k, v in
                   {"agent_id": agent_id, "task_id": task_id, "event_type": event_type}.items()
                   if v is not None}
        exclude = frozenset() if include_routine or event_type else ROUTINE_EVENTS
        return {"events": await newest_events(svc(request), limit=limit, exclude=exclude,
                                              **filters)}

    @app.get("/api/metrics")
    async def metrics(request: Request, agent_id: str | None = None):
        return await svc(request).metrics.snapshot(agent_id=agent_id)

    return app


app = create_app()
