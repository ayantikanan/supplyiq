"""Orchestrator agent: drives the four remote A2A agents by their dependencies,
not by a fixed list.

Each agent declares what it needs (agents.common.NEEDS). The orchestrator groups
them into stages: a stage starts once everything it needs is done, and the agents
within a stage run in parallel:

    Data Steward  ->  Forecaster  ->  [ Stock Planner || Cost ]

It can also run any subset, e.g. one agent plus everything that depends on it
(agents.common.downstream), reusing earlier results already in the run-store.
It makes no LLM decisions itself, so a given request always runs the same plan.
"""
from __future__ import annotations

import os

from google.adk.agents import BaseAgent, ParallelAgent, SequentialAgent
from google.adk.agents.remote_a2a_agent import AGENT_CARD_WELL_KNOWN_PATH, RemoteA2aAgent

from agents.common import A2A_PORTS, ROLES, stages


def remote_agent(role: str) -> RemoteA2aAgent:
    """A client for one remote agent, found through its A2A agent card."""
    name, _, what = ROLES[role]
    base = os.environ.get("A2A_BASE", "http://localhost")
    url = os.environ.get(
        f"{role.upper().replace('-', '_')}_URL",
        f"{base}:{A2A_PORTS[role]}",
    ).rstrip("/") + AGENT_CARD_WELL_KNOWN_PATH
    return RemoteA2aAgent(name=name, agent_card=url, description=what)


def build_orchestrator(roles: list[str] | None = None) -> SequentialAgent:
    """Orchestrator for `roles` (default: all four). Builds a fresh agent tree on
    each call, since an ADK agent can only belong to one parent."""
    plan = stages(roles)
    steps: list[BaseAgent] = []
    for i, stage in enumerate(plan, 1):
        if len(stage) == 1:
            steps.append(remote_agent(stage[0]))
        else:
            steps.append(ParallelAgent(
                name=f"stage_{i}_parallel",
                description="Runs " + " and ".join(stage) + " at the same time.",
                sub_agents=[remote_agent(r) for r in stage]))
    return SequentialAgent(
        name="sop_orchestrator",
        description="Runs the S&OP agents by dependency: "
                    + " -> ".join(" || ".join(s) for s in plan) + ", over A2A.",
        sub_agents=steps,
    )


root_agent = build_orchestrator()
