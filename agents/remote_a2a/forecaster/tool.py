"""MCP tool for the Forecaster agent: forecast_consensus.

Served over MCP by this agent's own MCP server: `python -m agents.remote_a2a.forecaster.tool`
(started by agent.py inside the agent's container).
Needs: intake.json (Data Steward). Produces: forecast.json (consensus plan +
forecast value added)."""
from __future__ import annotations

from engine import forecast
from shared import run_store as S


def forecast_consensus(run_id: str) -> str:
    """Build the SKU x month consensus plan vs. the statistical baseline and
    the forecast-value-added analysis."""
    if msg := S.not_ready(run_id, {"intake.json": "Data Steward"}):
        return msg
    intake = S.read_json(run_id, "intake.json")
    data = S.obj_to_df(intake.get("data"))
    fc = forecast.run(data)
    S.write_json(run_id, "forecast.json", {
        "consensus": S.df_to_obj(fc.consensus),
        "regional_detail": S.df_to_obj(fc.regional_detail),
        "fva": S.df_to_obj(fc.fva),
        "explanations": S.df_to_obj(fc.explanations),
        "notes": fc.notes,
    })
    skus = fc.consensus["SKU"].nunique() if not fc.consensus.empty else 0
    units = int(fc.consensus["Consensus_Units"].sum()) if not fc.consensus.empty else 0
    return f"Forecast done: {skus} SKUs, {units:,} consensus units."


if __name__ == "__main__":
    # This agent's own MCP server (stdio), started by agent.py inside the same
    # container. It serves only this agent's tool.
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("forecaster-tools")
    server.tool()(forecast_consensus)
    server.run()
