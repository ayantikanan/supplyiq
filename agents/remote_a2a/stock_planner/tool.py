"""MCP tool for the Stock Planner agent: supply_risk.

Served over MCP by this agent's own MCP server: `python -m agents.remote_a2a.stock_planner.tool`
(started by agent.py inside the agent's container). Needs: forecast.json (Forecaster) + the product master.
Produces: supply.json. Runs in parallel with the Cost agent."""
from __future__ import annotations

from engine import supply
from shared import run_store as S


def supply_risk(run_id: str) -> str:
    """Project stock vs. the plan and grade each SKU's supply risk."""
    if msg := S.not_ready(run_id, {"forecast.json": "Forecaster"}):
        return msg
    fc = S.read_json(run_id, "forecast.json")
    consensus = S.obj_to_df(fc.get("consensus"))
    master = S.load_master(run_id)
    sp = supply.run(consensus, master)
    S.write_json(run_id, "supply.json", {
        "projection": S.df_to_obj(sp.projection),
        "risk": S.df_to_obj(sp.risk),
        "notes": sp.notes,
    })
    high = int((sp.risk["Risk_Level"] == "High").sum()) if not sp.risk.empty else 0
    return f"Supply done: {0 if sp.risk.empty else len(sp.risk)} SKUs assessed, {high} high-risk."


if __name__ == "__main__":
    # This agent's own MCP server (stdio), started by agent.py inside the same
    # container. It serves only this agent's tool.
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("stock_planner-tools")
    server.tool()(supply_risk)
    server.run()
