"""MCP tool for the Data Steward agent: intake_sheets.

Served over MCP by this agent's own MCP server: `python -m agents.remote_a2a.data_steward.tool`
(started by agent.py inside the agent's container). Needs: the run's uploaded sheets.
Produces: intake.json."""
from __future__ import annotations

from engine import intake
from shared import run_store as S


def intake_sheets(run_id: str) -> str:
    """Read and validate every regional forecast sheet for this run, normalise
    the headers, and derive the per-SKU cost reference from the sheet columns."""
    if not S.has_inputs(run_id):
        return f"Cannot run yet: no regional sheets were uploaded for run {run_id}."
    res = intake.run(S.local_input_dir(run_id))
    S.write_json(run_id, "intake.json", {
        "data": S.df_to_obj(res.data),
        "cost_reference": S.df_to_obj(res.cost_reference),
        "usage_summary": S.df_to_obj(res.usage_summary),
        "usage_by_year": S.df_to_obj(res.usage_by_year),
        "issues": res.issues,
        "files_loaded": res.files_loaded,
        "notes": res.notes,
    })
    n_regions = res.data["Region"].nunique() if not res.data.empty else 0
    return (f"Intake done: {len(res.files_loaded)} sheet(s), {n_regions} region(s), "
            f"{len(res.data)} rows; cost reference for "
            f"{0 if res.cost_reference.empty else len(res.cost_reference)} SKU(s).")


if __name__ == "__main__":
    # This agent's own MCP server (stdio), started by agent.py inside the same
    # container. It serves only this agent's tool.
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("data_steward-tools")
    server.tool()(intake_sheets)
    server.run()
