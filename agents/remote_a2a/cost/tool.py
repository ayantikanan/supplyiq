"""MCP tool for the Cost agent: cost_plan.

Served over MCP by this agent's own MCP server: `python -m agents.remote_a2a.cost.tool`
(started by agent.py inside the agent's container).
Needs: intake.json (Data Steward) + forecast.json (Forecaster). Produces: cost.json
(drug cost + freight = landed cost, margins, in US dollars). It does not need the
Stock Planner, so the two run in parallel; the expiry write-off, which needs both,
is priced when the workbook is assembled (engine.cost.writeoff_cost)."""
from __future__ import annotations

from engine import cost
from engine.workbook import merge_cost_reference
from shared import run_store as S


def cost_plan(run_id: str) -> str:
    """Price the plan: goods (drug cost) + commute (freight) = landed cost, and the
    resulting gross and net margin. Cost comes from the sheets' cost reference
    overlaid on the product master."""
    if msg := S.not_ready(run_id, {"intake.json": "Data Steward", "forecast.json": "Forecaster"}):
        return msg
    intake = S.read_json(run_id, "intake.json")
    fc = S.read_json(run_id, "forecast.json")
    consensus = S.obj_to_df(fc.get("consensus"))
    cost_ref = S.obj_to_df(intake.get("cost_reference"))
    master = merge_cost_reference(S.load_master(run_id), cost_ref)
    co = cost.run(consensus, master)
    S.write_json(run_id, "cost.json", {
        "line_items": S.df_to_obj(co.line_items),
        "by_sku": S.df_to_obj(co.by_sku),
        "totals": S.df_to_obj(co.totals),
        "waste": S.df_to_obj(co.waste),
        "notes": co.notes,
    })
    return "Cost done: " + (co.notes[0] if co.notes else "costed plan.")


if __name__ == "__main__":
    # This agent's own MCP server (stdio), started by agent.py inside the same
    # container. It serves only this agent's tool.
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("cost-tools")
    server.tool()(cost_plan)
    server.run()
