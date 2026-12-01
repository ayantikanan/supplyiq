"""Orchestrator agent: an ADK SequentialAgent that drives the four remote A2A
agents in order (Data Steward -> Forecaster -> Stock Planner -> Cost). It makes
no LLM decisions itself, so the pipeline order is guaranteed."""
from __future__ import annotations

import os

from google.adk.agents import SequentialAgent
from google.adk.agents.remote_a2a_agent import AGENT_CARD_WELL_KNOWN_PATH, RemoteA2aAgent

from agents.common import A2A_PORTS, PIPELINE_ORDER, ROLES


def build_orchestrator() -> SequentialAgent:
    """Orchestrator: runs the four sub-agents in order, each over A2A."""
    base = os.environ.get("A2A_BASE", "http://localhost")
    remotes = []
    for role in PIPELINE_ORDER:
        name, _, what = ROLES[role]
        url = os.environ.get(
            f"{role.upper().replace('-', '_')}_URL",
            f"{base}:{A2A_PORTS[role]}",
        ).rstrip("/") + AGENT_CARD_WELL_KNOWN_PATH
        remotes.append(RemoteA2aAgent(name=name, agent_card=url, description=what))
    return SequentialAgent(
        name="sop_orchestrator",
        description="Coordinates data-steward -> forecaster -> stock-planner -> cost over A2A.",
        sub_agents=remotes,
    )


root_agent = build_orchestrator()
