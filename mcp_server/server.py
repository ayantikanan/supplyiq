"""MCP server exposing the deterministic S&OP tools.

All four tools in one MCP server, for other MCP clients (e.g. another team's
agent, or Claude). Deployed as the optional Cloud Run service adk-mcp-tools
(SERVICE_ROLE=mcp, Streamable HTTP at /mcp), or run over stdio with
python -m mcp_server.server .

The SupplyIQ agents do not use this server: each one runs its own tool server
(Streamable HTTP on its own port, 9101-9104) inside its own container.

The tools operate on the shared run-store keyed by run_id (GCS in the cloud).
"""
from __future__ import annotations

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


for _fn in (intake_sheets, forecast_consensus, supply_risk, cost_plan):
    mcp.tool()(_fn)


def http_app():
    """ASGI app for the Streamable HTTP transport (POST/GET <host>/mcp)."""
    return mcp.streamable_http_app()


if __name__ == "__main__":
    mcp.run()          # stdio
