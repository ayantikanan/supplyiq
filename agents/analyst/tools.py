"""Function tools for the Analyst (planning assistant) agent. ADK turns each
function into a tool the LLM can call; the figures come from the consolidated
run, never from the model."""
from __future__ import annotations

from shared import reports


def query_planning_data(run_id: str) -> str:
    """Query the consolidated S&OP plan for this run_id. Returns cost & margin by
    product, freight/commute cost, on-hand inventory, months of cover, stock-out
    timing, reorder/lead-time info, monthly stock projection, and batch expiry."""
    return reports.build_analyst_context(run_id)


def query_demand_supply(run_id: str, product: str = "", region: str = "",
                        month: str = "") -> str:
    """Look up demand vs supply rows for this run_id, filtered by product (SKU or
    name), region (e.g. 'North America', 'LATAM', 'APAC') and/or month ('YYYY-MM',
    or 'YYYY' for a whole year). Returns demand, supply, gap, the supply source
    plant, the shipping lane (origin -> destination), freight per unit and drug
    cost per unit, plus totals."""
    return reports.query_demand_supply(run_id, product, region, month)
