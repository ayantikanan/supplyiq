"""Forecaster agent — build the consensus demand plan and forecast value added.

Everything that defines this agent is in this folder:
    agent.py         the agent: Gemini model, its instructions, its one tool   (this file)
    tool.py          the tool it calls: forecast_consensus() — the actual work, no AI
    main.py          serves the agent over A2A (its own Cloud Run service)
    agent_card.json  its public A2A description (name, skills, provider)

How it works: a request arrives over A2A containing `run_id=<ID>`. Gemini reads
the instructions below and calls the tool forecast_consensus(run_id). The tool reads
intake.json (from the Data Steward) from the shared run-store, does the calculation, writes forecast.json,
and returns a one-line summary that the agent sends back as its reply.
"""
from __future__ import annotations

import os
import sys

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset
from mcp import StdioServerParameters

# Gemini runs on Vertex AI as this service's Google Cloud identity (no API key).
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "true")
os.environ.setdefault("GOOGLE_CLOUD_PROJECT", os.environ.get("GEMINI_PROJECT", "qi-ai-sbx"))
os.environ.setdefault("GOOGLE_CLOUD_LOCATION", os.environ.get("GEMINI_LOCATION", "us-central1"))

NAME = "forecaster"
TOOL = "forecast_consensus"
MODEL = os.environ.get("ADK_MODEL", "gemini-2.5-flash")

INSTRUCTION = (
    "You are the forecaster agent in an S&OP consolidation pipeline. "
    "Your job: Build the consensus demand plan and forecast value added.\n"
    "The conversation contains a line formatted exactly as `run_id=<ID>`. "
    "Call your single tool exactly once, passing that <ID> as the `run_id` "
    "argument. Then reply with ONLY the tool's returned summary text — no "
    "extra words, even when the tool says it cannot run yet. If you cannot "
    "find a run_id, say 'no run_id found'."
)

# The agent's tool, over MCP. The agent starts its own MCP server inside this
# container — `python -m agents.remote_a2a.forecaster.tool` — which serves only
# forecast_consensus. So this agent depends on no other service for its tool.
tools = MCPToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=sys.executable,
            args=["-m", "agents.remote_a2a.forecaster.tool"],
            env=dict(os.environ),
        ),
        timeout=120,
    ),
    tool_filter=[TOOL],
)

root_agent = LlmAgent(
    name=NAME,
    model=MODEL,
    description="Build the consensus demand plan and forecast value added.",
    instruction=INSTRUCTION,
    tools=[tools],
)
