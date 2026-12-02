"""Forecaster agent — build the consensus demand plan and forecast value added.

Everything that defines this agent is in this folder:
    agent.py         the agent: Gemini model, its instructions, its one tool   (this file)
    tool.py          the tool it calls: forecast_consensus() — the actual work, no AI —
                     and its MCP server (Streamable HTTP, port 9102)
    main.py          serves the agent over A2A (its own Cloud Run service)
    agent_card.json  its public A2A description (name, skills, provider)

How it works: a request arrives over A2A containing `run_id=<ID>`. Gemini reads
the instructions below and calls the tool forecast_consensus(run_id) over MCP
(HTTP, http://127.0.0.1:9102/mcp). The tool reads
intake.json (from the Data Steward) from the shared run-store, does the calculation, writes forecast.json,
and returns a one-line summary that the agent sends back as its reply.
"""
from __future__ import annotations

import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset

from . import tool as tool_server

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

# The agent's tool, over MCP (Streamable HTTP). tool.py runs this agent's own
# MCP server on its own port (9102) inside this container; it serves only
# forecast_consensus. Set FORECASTER_MCP_URL to use a tool server at another address instead.
MCP_URL = os.environ.get("FORECASTER_MCP_URL") or tool_server.start_mcp_server()

tools = MCPToolset(
    connection_params=StreamableHTTPConnectionParams(
        url=MCP_URL,
        timeout=30,              # seconds to connect / send
        sse_read_timeout=300,    # seconds to wait for the tool's reply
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
