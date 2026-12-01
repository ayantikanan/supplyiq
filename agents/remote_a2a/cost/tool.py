"""MCP tool for the Cost agent: cost_plan.

Served by the shared MCP server (mcp_server/server.py) over Streamable HTTP.
Reads intake/forecast/supply results, prices the plan in US dollars (drug cost
+ freight = landed cost, margins), writes cost.json."""
from __future__ import annotations

from engine import cost
from engine.workbook import merge_cost_reference
from shared import run_store as S


def cost_plan(run_id: str) -> str:
    """Price the plan: goods (drug cost) + commute (freight) = landed cost, and the
    resulting gross and net margin. Cost comes from the sheets' cost reference
    overlaid on the product master."""
    intake = S.read_json(run_id, "intake.json")
    fc = S.read_json(run_id, "forecast.json")
    sp = S.read_json(run_id, "supply.json")
    consensus = S.obj_to_df(fc.get("consensus"))
    cost_ref = S.obj_to_df(intake.get("cost_reference"))
    master = merge_cost_reference(S.load_master(run_id), cost_ref)
    risk = S.obj_to_df(sp.get("risk"))
    co = cost.run(consensus, master, risk)
    S.write_json(run_id, "cost.json", {
        "line_items": S.df_to_obj(co.line_items),
        "by_sku": S.df_to_obj(co.by_sku),
        "totals": S.df_to_obj(co.totals),
        "waste": S.df_to_obj(co.waste),
        "notes": co.notes,
    })
    return "Cost done: " + (co.notes[0] if co.notes else "costed plan.")
