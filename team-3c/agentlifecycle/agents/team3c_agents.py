"""Team 3C's three demo agents, their real capabilities, and the catalogue.

An agent = the reusable framework + (1) a handler in the capability
registry, (2) the ID in its capability_manifest, (3) the ID with a one-line
description in the capability catalogue so the Task Reader can recognise it.

HOW TO GIVE AN AGENT A NEW REAL CAPABILITY LATER
1. Write a pure handler in runtime/team3c_capabilities.py (+ tests).
2. Add it to TEAM3C_HANDLERS below.
3. Add its ID + one-sentence description to TEAM3C_CAPABILITY_CATALOGUE.
4. Add the ID to the agent's manifest in TEAM3C_AGENT_SPECS.
5. Run seed_agents.py and restart the service. initialize() refuses a
   manifest entry without a handler, so a typo fails loudly.
"""

from __future__ import annotations

from agents.models import AgentDefinition
from decision_engine.task_reading.catalogue import CapabilityCatalogue
from runtime.capabilities import analyze_text
from runtime.team3c_capabilities import csv_statistics, extract_keywords, summarize_text

# Exact wording matters: the Task Reader LLM maps task descriptions onto these.
TEAM3C_CAPABILITY_CATALOGUE = CapabilityCatalogue(
    {
        "analyze_text": (
            "Count the words and characters of a supplied plain-text input "
            "and return the totals."
        ),
        "extract_keywords": (
            "Find the most frequent meaningful keywords in a supplied "
            "plain-text input."
        ),
        "summarize_text": (
            "Produce a short extractive summary (the most important sentences) "
            "of a supplied plain-text input."
        ),
        "csv_statistics": (
            "Compute descriptive statistics (count, mean, min, max, standard "
            "deviation) for every numeric column of supplied CSV data."
        ),
    }
)

TEAM3C_HANDLERS = {
    "analyze_text": analyze_text,
    "extract_keywords": extract_keywords,
    "summarize_text": summarize_text,
    "csv_statistics": csv_statistics,
}

# agent_id -> (name, capability_manifest). text-analyst and summarizer both
# have analyze_text on purpose: a word-count task gets two competing bids.
TEAM3C_AGENT_SPECS: dict[str, tuple[str, list[str]]] = {
    "text-analyst": ("Text Analyst Agent", ["analyze_text", "extract_keywords"]),
    "summarizer": ("Summarizer Agent", ["summarize_text", "analyze_text"]),
    "data-analyst": ("Data Analyst Agent", ["csv_statistics"]),
}

DEFAULT_AGENT_CONFIGURATION = {"max_concurrent_tasks": 2}


def register_team3c_capabilities(registry) -> None:
    """Register every Team 3C handler in an InMemoryCapabilityRegistry."""
    for capability_id, handler in TEAM3C_HANDLERS.items():
        registry.register(capability_id, handler)


def team3c_agent_definitions(wallets) -> list[AgentDefinition]:
    """The three agents, each with its own wallet address from the env."""
    definitions = []
    for agent_id, (name, manifest) in TEAM3C_AGENT_SPECS.items():
        definitions.append(
            AgentDefinition(
                agent_id=agent_id,
                name=name,
                capability_manifest=list(manifest),
                configuration=dict(DEFAULT_AGENT_CONFIGURATION),
                wallet_address=wallets.wallet_for(agent_id).address,
            )
        )
    return definitions
