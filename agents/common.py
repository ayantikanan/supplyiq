"""Shared building blocks for every agent: Gemini/Vertex setup, the role
registry, the MCP toolset (Streamable HTTP or stdio) and the A2A server factory."""
from __future__ import annotations

import os
import sys

# ADK uses Gemini on Vertex AI via these env vars.
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "true")
os.environ.setdefault("GOOGLE_CLOUD_PROJECT",
                      os.environ.get("GEMINI_PROJECT", "qi-ai-sbx"))
os.environ.setdefault("GOOGLE_CLOUD_LOCATION",
                      os.environ.get("GEMINI_LOCATION", "us-central1"))

import json
from pathlib import Path
from urllib.parse import urlparse

from a2a.types import AgentCard
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.agents import LlmAgent
from google.adk.agents.remote_a2a_agent import AGENT_CARD_WELL_KNOWN_PATH  # noqa: F401
from google.adk.tools.mcp_tool.mcp_session_manager import (
    StdioConnectionParams, StreamableHTTPConnectionParams)
from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset
from mcp import StdioServerParameters

MODEL = os.environ.get("ADK_MODEL", "gemini-2.5-flash")

MCP_URL = os.environ.get("MCP_URL", "").strip().rstrip("/")

ROLES = {
    "data-steward": ("data_steward", "intake_sheets",
                     "Validate and normalise the regional forecast sheets."),
    "forecaster": ("forecaster", "forecast_consensus",
                   "Build the consensus demand plan and forecast value added."),
    "stock-planner": ("stock_planner", "supply_risk",
                      "Project stock vs. plan and grade supply risk per SKU."),
    "cost": ("cost", "cost_plan",
             "Price the plan: goods + commute = landed cost, net margin."),
}

A2A_PORTS = {"data-steward": 8101, "forecaster": 8102,
             "stock-planner": 8103, "cost": 8104}

PIPELINE_ORDER = ["data-steward", "forecaster", "stock-planner", "cost"]


def _mcp_toolset(tool_name: str) -> MCPToolset:
    """Connect the agent to the sop-tools MCP server and expose only this
    agent's single tool. Streamable HTTP when MCP_URL is set, else stdio."""
    if MCP_URL:
        conn = StreamableHTTPConnectionParams(
            url=f"{MCP_URL}/mcp", timeout=120, sse_read_timeout=300)
    else:
        conn = StdioConnectionParams(
            server_params=StdioServerParameters(
                command=sys.executable,
                args=["-m", "mcp_server.server"],
                env=dict(os.environ),
            ),
            timeout=120,
        )
    return MCPToolset(connection_params=conn, tool_filter=[tool_name])


def _instruction(role: str, what: str) -> str:
    return (
        f"You are the {role} agent in an S&OP consolidation pipeline. "
        f"Your job: {what}\n"
        "The conversation contains a line formatted exactly as `run_id=<ID>`. "
        "Call your single tool exactly once, passing that <ID> as the `run_id` "
        "argument. Then reply with ONLY the tool's returned summary text — no "
        "extra words. If you cannot find a run_id, say 'no run_id found'."
    )


def build_tool_agent(role: str) -> LlmAgent:
    """One Gemini-powered ADK agent that reaches its single tool over MCP."""
    name, tool_name, what = ROLES[role]
    return LlmAgent(
        name=name,
        model=MODEL,
        description=what,
        instruction=_instruction(role, what),
        tools=[_mcp_toolset(tool_name)],
    )


AGENTS_DIR = Path(__file__).resolve().parent


def load_agent_card(card_path: Path, url: str) -> AgentCard:
    """Read an agent's own agent_card.json and fill in the live endpoint URL."""
    data = json.loads(card_path.read_text(encoding="utf-8"))
    data["url"] = url
    return AgentCard.model_validate(data)


def a2a_app(agent: LlmAgent, role: str):
    """Serve an agent over A2A with the agent card from its own folder
    (agents/remote_a2a/<agent>/agent_card.json). On Cloud Run set PUBLIC_URL to
    the service URL so the card advertises the right (https) endpoint."""
    pub = os.environ.get("PUBLIC_URL", "").strip()
    if pub:
        u = urlparse(pub)
        proto = u.scheme or "https"
        host, port = u.hostname, u.port or (443 if proto == "https" else 80)
        url = f"{proto}://{host}/"
    else:
        proto, host = "http", os.environ.get("A2A_HOST", "127.0.0.1")
        port = int(os.environ.get("PORT", A2A_PORTS[role]))
        url = f"http://{host}:{port}/"
    card_file = AGENTS_DIR / "remote_a2a" / ROLES[role][0] / "agent_card.json"
    card = load_agent_card(card_file, url) if card_file.exists() else None
    return to_a2a(agent, host=host, protocol=proto, port=port, agent_card=card)
