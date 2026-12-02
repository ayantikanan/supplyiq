"""
Cost agent  (new vs. the reference architecture)
================================================
Prices the consensus demand plan using the product master's unit COGS and unit
price, so the S&OP review pack carries a financial view alongside the volumes.

Outputs:
  * line_items - SKU x Month: units, COGS, revenue, gross margin, margin %
  * by_sku     - SKU roll-up over the horizon, with a low-margin flag
  * totals     - single-row grand total (units, COGS, revenue, margin, margin %)
  * waste      - cost of the expiry write-off risk surfaced by the supply agent
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from . import config as C
from .utils import safe_div


@dataclass
class CostResult:
    line_items: pd.DataFrame = field(default_factory=pd.DataFrame)
    by_sku: pd.DataFrame = field(default_factory=pd.DataFrame)
    totals: pd.DataFrame = field(default_factory=pd.DataFrame)
    waste: pd.DataFrame = field(default_factory=pd.DataFrame)
    notes: list[str] = field(default_factory=list)


def run(
    consensus: pd.DataFrame,
    product_master: pd.DataFrame,
    supply_risk: pd.DataFrame | None = None,
) -> CostResult:
    result = CostResult()
    if consensus is None or consensus.empty:
        result.notes.append("Cost agent: no consensus plan to cost.")
        return result
    if product_master is None or product_master.empty:
        result.notes.append("Cost agent: product master missing — costing skipped.")
        return result

    # The commute (freight/transport) cost column is optional; accept either
    # name and default to 0 so older product masters still cost cleanly.
    commute_col = next(
        (c for c in ("Unit_Commute_Cost", "Unit_Freight_Cost", "Unit_Logistics_Cost")
         if c in product_master.columns),
        None,
    )
    cols = ["Unit_COGS", "Unit_Price"] + ([commute_col] if commute_col else [])
    pm = product_master.set_index("SKU")[cols]

    df = consensus.merge(
        pm, left_on="SKU", right_index=True, how="left"
    )
    missing_cost = df["Unit_COGS"].isna()
    if missing_cost.any():
        skus = ", ".join(sorted(df.loc[missing_cost, "SKU"].unique()))
        result.notes.append(f"Cost agent: no cost data for {skus}; treated as 0.")
    df["Unit_COGS"] = df["Unit_COGS"].fillna(0.0)
    df["Unit_Price"] = df["Unit_Price"].fillna(0.0)
    if commute_col:
        df["Unit_Commute_Cost"] = df[commute_col].fillna(0.0)
    else:
        df["Unit_Commute_Cost"] = 0.0
        result.notes.append(
            "Cost agent: no commute/freight cost column in the product master; "
            "commute cost treated as 0 (net margin = gross margin)."
        )

    # ---- Line items (SKU x Month) ---------------------------------------- #
    df["Units"] = df["Consensus_Units"]
    df["COGS"] = (df["Units"] * df["Unit_COGS"]).round(2)
    df["Commute_Cost"] = (df["Units"] * df["Unit_Commute_Cost"]).round(2)
    df["Landed_Cost"] = (df["COGS"] + df["Commute_Cost"]).round(2)
    df["Revenue"] = (df["Units"] * df["Unit_Price"]).round(2)
    df["Gross_Margin"] = (df["Revenue"] - df["COGS"]).round(2)
    df["Net_Margin"] = (df["Revenue"] - df["Landed_Cost"]).round(2)
    df["Margin_Pct"] = df.apply(lambda r: safe_div(r["Gross_Margin"], r["Revenue"]), axis=1)
    df["Net_Margin_Pct"] = df.apply(lambda r: safe_div(r["Net_Margin"], r["Revenue"]), axis=1)

    result.line_items = df[
        ["SKU", "Product", "Month", "Units", "Unit_COGS", "Unit_Commute_Cost", "Unit_Price",
         "COGS", "Commute_Cost", "Landed_Cost", "Revenue",
         "Gross_Margin", "Net_Margin", "Net_Margin_Pct"]
    ].sort_values(["SKU", "Month"])

    # ---- By SKU roll-up --------------------------------------------------- #
    by_sku = (
        df.groupby(["SKU", "Product"], as_index=False)
        .agg(
            Units=("Units", "sum"),
            COGS=("COGS", "sum"),
            Commute_Cost=("Commute_Cost", "sum"),
            Landed_Cost=("Landed_Cost", "sum"),
            Revenue=("Revenue", "sum"),
            Gross_Margin=("Gross_Margin", "sum"),
            Net_Margin=("Net_Margin", "sum"),
        )
    )
    by_sku["Margin_Pct"] = by_sku.apply(
        lambda r: safe_div(r["Gross_Margin"], r["Revenue"]), axis=1
    )
    by_sku["Net_Margin_Pct"] = by_sku.apply(
        lambda r: safe_div(r["Net_Margin"], r["Revenue"]), axis=1
    )
    by_sku["Avg_Unit_COGS"] = by_sku.apply(
        lambda r: round(safe_div(r["COGS"], r["Units"]), 2), axis=1
    )
    by_sku["Avg_Unit_Commute"] = by_sku.apply(
        lambda r: round(safe_div(r["Commute_Cost"], r["Units"]), 2), axis=1
    )
    # Low-margin flag now reflects the all-in (net) margin after commute cost.
    by_sku["Low_Margin_Flag"] = by_sku["Net_Margin_Pct"] < C.LOW_MARGIN_PCT
    result.by_sku = by_sku.sort_values("Net_Margin", ascending=False)

    # ---- Grand totals ----------------------------------------------------- #
    total_units = float(by_sku["Units"].sum())
    total_cogs = float(by_sku["COGS"].sum())
    total_commute = float(by_sku["Commute_Cost"].sum())
    total_landed = float(by_sku["Landed_Cost"].sum())
    total_rev = float(by_sku["Revenue"].sum())
    total_margin = float(by_sku["Gross_Margin"].sum())
    total_net = float(by_sku["Net_Margin"].sum())
    result.totals = pd.DataFrame(
        [
            {
                "Metric": "Total Units (plan)", "Value": round(total_units, 0),
            },
            {"Metric": f"Total COGS — goods ({C.CURRENCY})", "Value": round(total_cogs, 2)},
            {"Metric": f"Total Commute Cost — freight ({C.CURRENCY})", "Value": round(total_commute, 2)},
            {"Metric": f"Total Landed Cost ({C.CURRENCY})", "Value": round(total_landed, 2)},
            {"Metric": f"Total Revenue ({C.CURRENCY})", "Value": round(total_rev, 2)},
            {"Metric": f"Gross Margin ({C.CURRENCY})", "Value": round(total_margin, 2)},
            {"Metric": "Gross Margin %", "Value": round(safe_div(total_margin, total_rev), 4)},
            {"Metric": f"Net Margin after commute ({C.CURRENCY})", "Value": round(total_net, 2)},
            {"Metric": "Net Margin % after commute", "Value": round(safe_div(total_net, total_rev), 4)},
            {"Metric": f"Avg Unit COGS ({C.CURRENCY})",
             "Value": round(safe_div(total_cogs, total_units), 2)},
            {"Metric": f"Avg Unit Commute ({C.CURRENCY})",
             "Value": round(safe_div(total_commute, total_units), 2)},
        ]
    )

    # ---- Cost of expiry write-off risk (needs the supply agent's output) --- #
    # Optional here: when the Cost and Stock Planner agents run in parallel the
    # write-off is priced afterwards with writeoff_cost().
    waste, note = writeoff_cost(supply_risk, product_master)
    if not waste.empty:
        result.waste = waste
        result.notes.append(note)

    result.notes.insert(
        0,
        f"Costed plan: {C.CURRENCY} {total_rev:,.0f} revenue, "
        f"{C.CURRENCY} {total_cogs:,.0f} goods (COGS) + "
        f"{C.CURRENCY} {total_commute:,.0f} commute (freight) = "
        f"{C.CURRENCY} {total_landed:,.0f} landed cost; "
        f"{safe_div(total_margin, total_rev):.0%} gross -> "
        f"{safe_div(total_net, total_rev):.0%} net margin after commute.",
    )
    return result


def writeoff_cost(supply_risk: pd.DataFrame | None,
                  product_master: pd.DataFrame | None) -> tuple[pd.DataFrame, str]:
    """Price the expiry write-off risk the supply agent found: units at risk x
    unit COGS. Returns (table, note); an empty table when there is nothing at risk."""
    empty = pd.DataFrame()
    if (supply_risk is None or supply_risk.empty
            or "Expiry_Writeoff_Units" not in supply_risk.columns
            or product_master is None or product_master.empty
            or "Unit_COGS" not in product_master.columns):
        return empty, ""
    waste = supply_risk[supply_risk["Expiry_Writeoff_Units"] > 0][
        ["SKU", "Product", "Expiry_Writeoff_Units"]
    ].copy()
    if waste.empty:
        return empty, ""
    unit_cogs = product_master.set_index("SKU")["Unit_COGS"]
    waste["Unit_COGS"] = waste["SKU"].map(unit_cogs).fillna(0.0)
    waste["Writeoff_Cost"] = (waste["Expiry_Writeoff_Units"] * waste["Unit_COGS"]).round(2)
    waste = waste.sort_values("Writeoff_Cost", ascending=False)
    total = float(waste["Writeoff_Cost"].sum())
    return waste, (f"Expiry write-off exposure: {C.CURRENCY} {total:,.0f} "
                   f"across {len(waste)} SKU(s).")
