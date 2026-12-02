"""MCP server exposing the deterministic S&OP tools.

Two transports:
  * stdio (default for the agents): each agent starts its own copy inside its
    own container,  MCP_TOOLS=<its tool> python -m mcp_server.server , so it
    serves only that agent's tool and no agent depends on a shared tools service.
  * Streamable HTTP: served as its own Cloud Run service (SERVICE_ROLE=mcp) with
    all four tools, for other MCP clients (or agents with MCP_MODE=shared).

The tools operate on the shared run-store keyed by run_id (GCS in the cloud).
"""
from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

# Each agent owns its tool implementation (agents/remote_a2a/<agent>/tool.py);
# this server just registers and serves them over MCP.
from agents.remote_a2a.cost import tool as cost_tool
from agents.remote_a2a.data_steward import tool as data_steward_tool
from agents.remote_a2a.forecaster import tool as forecaster_tool
from agents.remote_a2a.stock_planner import tool as stock_planner_tool

mcp = FastMCP(
    "sop-tools",
    instructions="Deterministic S&OP planning tools: intake, consensus forecast, "
                 "supply risk and cost. Each tool takes a run_id.",
    streamable_http_path="/mcp",
    stateless_http=True,      # no server-side session -> any Cloud Run instance can serve
    json_response=True,       # plain JSON responses (no long-lived SSE stream needed)
    # Cloud Run fronts the service with its own hostname; host checks are not needed.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def intake_sheets(run_id: str) -> str:
    """Read + validate the regional forecast sheets and derive the cost reference."""
    return data_steward_tool.intake_sheets(run_id)


def forecast_consensus(run_id: str) -> str:
    """Build the SKU x month consensus plan and forecast value added."""
    return forecaster_tool.forecast_consensus(run_id)


def supply_risk(run_id: str) -> str:
    """Project stock vs. plan and grade each SKU's supply risk."""
    return stock_planner_tool.supply_risk(run_id)


def cost_plan(run_id: str) -> str:
    """Price the plan: drug cost + freight = landed cost, gross and net margin."""
    return cost_tool.cost_plan(run_id)


TOOLS = {f.__name__: f for f in (intake_sheets, forecast_consensus, supply_risk, cost_plan)}
# MCP_TOOLS="cost_plan" (comma-separated) serves only those tools; unset = all.
_only = {t.strip() for t in os.environ.get("MCP_TOOLS", "").split(",") if t.strip()}
for _name, _fn in TOOLS.items():
    if not _only or _name in _only:
        mcp.tool(name=_name)(_fn)


def http_app():
    """ASGI app for the Streamable HTTP transport (POST/GET <host>/mcp)."""
    return mcp.streamable_http_app()


if __name__ == "__main__":
    mcp.run()          # stdio
