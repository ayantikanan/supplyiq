"""
Supply agent
============
Compares the consensus demand plan against supply-side reality from the product
master: on-hand stock, monthly capacity, safety stock and expiring batches.

Outputs:
  * projection - SKU x Month: demand, opening/closing stock, capacity use, flags
  * risk       - one row per SKU summarising the worst issue (shortage, capacity
                 breach, safety-stock breach, expiry write-off risk)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from . import config as C
from .utils import safe_div


@dataclass
class SupplyResult:
    projection: pd.DataFrame = field(default_factory=pd.DataFrame)
    risk: pd.DataFrame = field(default_factory=pd.DataFrame)
    notes: list[str] = field(default_factory=list)


def run(consensus: pd.DataFrame, product_master: pd.DataFrame) -> SupplyResult:
    result = SupplyResult()
    if consensus is None or consensus.empty:
        result.notes.append("Supply agent: no consensus plan to assess.")
        return result
    if product_master is None or product_master.empty:
        result.notes.append("Supply agent: product master missing — supply checks skipped.")
        return result

    pm = product_master.set_index("SKU")
    months = sorted(consensus["Month"].unique())

    proj_rows: list[dict] = []
    risk_rows: list[dict] = []

    for sku, g in consensus.groupby("SKU"):
        if sku not in pm.index:
            result.notes.append(f"No product-master row for {sku}; supply checks skipped.")
            continue
        info = pm.loc[sku]
        product = info["Product"]
        on_hand = float(info["On_Hand_Units"])
        capacity = float(info["Monthly_Capacity_Units"])
        safety = float(info["Safety_Stock_Units"])
        expiry_month = str(info["Batch_Expiry_Month"])
        expiring = float(info["Expiring_Units"])

        g = g.set_index("Month").reindex(months).fillna({"Consensus_Units": 0})
        opening = on_hand
        worst_cover = float("inf")
        max_util = 0.0
        shortage_month = None
        capacity_breach_month = None
        safety_breach_month = None
        cum_demand = 0.0

        for month in months:
            demand = float(g.loc[month, "Consensus_Units"])
            # We replenish each month up to demand, but never more than capacity
            # allows. If demand exceeds capacity, the gap eats into stock.
            replenished = min(capacity, demand)
            closing = opening + replenished - demand
            util = safe_div(demand, capacity)
            cover = safe_div(opening, demand, default=float("inf"))
            cum_demand += demand

            flags = []
            if closing < 0:
                flags.append("STOCK-OUT")
                shortage_month = shortage_month or month
            if util > C.CAPACITY_BREACH_UTILISATION:
                flags.append("CAPACITY-BREACH")
                capacity_breach_month = capacity_breach_month or month
            elif util > C.CAPACITY_WARN_UTILISATION:
                flags.append("CAPACITY-WATCH")
            if 0 <= closing < safety:
                flags.append("SAFETY-BREACH")
                safety_breach_month = safety_breach_month or month

            proj_rows.append(
                {
                    "SKU": sku,
                    "Product": product,
                    "Month": month,
                    "Demand_Units": int(round(demand)),
                    "Opening_Stock": int(round(opening)),
                    "Capacity_Units": int(round(capacity)),
                    "Capacity_Utilisation": util,
                    "Closing_Stock": int(round(closing)),
                    "Months_Cover": round(cover, 2) if cover != float("inf") else None,
                    "Flags": ", ".join(flags),
                }
            )
            worst_cover = min(worst_cover, cover)
            max_util = max(max_util, util)
            opening = closing

        # expiry write-off risk: units expiring that demand won't consume in time
        months_to_expiry = [m for m in months if m <= expiry_month]
        demand_before_expiry = float(
            g.loc[g.index.isin(months_to_expiry), "Consensus_Units"].sum()
        )
        expiry_writeoff = max(0.0, expiring - demand_before_expiry) if expiring else 0.0

        issues = []
        if shortage_month:
            issues.append(f"Stock-out risk from {shortage_month}")
        if capacity_breach_month:
            issues.append(f"Capacity breach from {capacity_breach_month}")
        if safety_breach_month:
            issues.append(f"Safety-stock breach from {safety_breach_month}")
        if expiry_writeoff > 0:
            issues.append(f"{int(expiry_writeoff):,} units expiry write-off risk ({expiry_month})")

        risk_rows.append(
            {
                "SKU": sku,
                "Product": product,
                "On_Hand_Units": int(on_hand),
                "Total_Demand_Units": int(round(cum_demand)),
                "Peak_Capacity_Utilisation": max_util,
                "Min_Months_Cover": round(worst_cover, 2) if worst_cover != float("inf") else None,
                "Expiry_Writeoff_Units": int(round(expiry_writeoff)),
                "Risk_Level": _risk_level(shortage_month, capacity_breach_month,
                                          safety_breach_month, expiry_writeoff),
                "Issues": "; ".join(issues) if issues else "None",
            }
        )

    result.projection = pd.DataFrame(proj_rows)
    result.risk = pd.DataFrame(risk_rows).sort_values(
        "Risk_Level", key=lambda s: s.map({"High": 0, "Medium": 1, "Low": 2}).fillna(3)
    )

    high = int((result.risk["Risk_Level"] == "High").sum()) if not result.risk.empty else 0
    med = int((result.risk["Risk_Level"] == "Medium").sum()) if not result.risk.empty else 0
    result.notes.insert(
        0,
        f"Supply assessed for {result.risk.shape[0] if not result.risk.empty else 0} SKUs: "
        f"{high} high-risk, {med} medium-risk.",
    )
    return result


def _risk_level(shortage, capacity_breach, safety_breach, expiry_writeoff) -> str:
    if shortage or capacity_breach or expiry_writeoff > 0:
        return "High"
    if safety_breach:
        return "Medium"
    return "Low"
