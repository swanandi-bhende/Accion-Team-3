"""Register (or update) Team 3C's three demo agents in Redis.

Run from the agentlifecycle folder, after agentlifecycle/.env has the
AGENT_WALLET_KEY_* values:

    .venv\\Scripts\\python seed_agents.py

Prints each agent's ID, capabilities and wallet ADDRESS (never keys).
Safe to run again: existing agents get their name/manifest/configuration/
wallet updated and their state reset to REGISTERED.
"""

from __future__ import annotations

import asyncio
import os
import sys

import redis.asyncio as redis

from agents.models import AgentState
from agents.team3c_agents import team3c_agent_definitions
from chain.settings import load_local_env
from registry.redis_registry import RedisAgentRegistry
from wallet.local_wallet import EnvWalletManager, WalletConfigurationError


async def main() -> int:
    load_local_env()
    try:
        definitions = team3c_agent_definitions(EnvWalletManager())
    except WalletConfigurationError as exc:
        print(f"SETUP FAILED: {exc}")
        return 1
    client = redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"),
                            decode_responses=True)
    try:
        await client.ping()
    except Exception as exc:
        print(f"SETUP FAILED: Redis not reachable ({type(exc).__name__}). Start Redis first.")
        return 1
    registry = RedisAgentRegistry(client)
    for definition in definitions:
        existing = await registry.get(definition.agent_id)
        if existing is None:
            await registry.register(definition)
            action = "registered"
        else:
            updated = existing.model_copy(update={
                "name": definition.name,
                "capability_manifest": definition.capability_manifest,
                "configuration": definition.configuration,
                "wallet_address": definition.wallet_address,
                "state": AgentState.REGISTERED,
            })
            await registry.update(updated)
            action = "updated"
        print(f"{action:10} {definition.agent_id:13} {definition.wallet_address}  "
              f"{', '.join(definition.capability_manifest)}")
    await client.aclose()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
