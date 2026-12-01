"""MCP tool for the Stock Planner agent: supply_risk.

Served by the shared MCP server (mcp_server/server.py) over Streamable HTTP.
Reads forecast.json + the product master, projects stock, grades risk, writes
supply.json."""
from __future__ import annotations

from engine import supply
from shared import run_store as S


def supply_risk(run_id: str) -> str:
    """Project stock vs. the plan and grade each SKU's supply risk."""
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
