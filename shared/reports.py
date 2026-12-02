"""Read a run's results from the run-store and build the views used by the UI,
the Analyst agent and the Excel workbook: summary, analyst context, demand vs
supply lookups, supply lanes, the consolidated row-level table, the workbook."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from engine import config as C
from engine import cost as cost_agent
from engine import forecast as forecast_agent
from engine import intake as intake_agent
from engine import narrative as narrative_agent
from engine import supply as supply_agent
from engine.workbook import PipelineResult, build_workbook, merge_cost_reference
from shared import run_store as S


def _intake_data(run_id: str) -> pd.DataFrame:
    return S.obj_to_df(S.read_json(run_id, "intake.json").get("data"))


def lanes_table(data: pd.DataFrame) -> pd.DataFrame:
    """One row per region x product: where it ships from, the lane, unit costs."""
    if data.empty or "Supply_Source" not in data.columns:
        return pd.DataFrame()
    cols = [c for c in ["Region", "SKU", "Product", "Supply_Source", "Supply_Lane",
                        "Unit_COGS", "Unit_Commute_Cost", "Unit_Price"] if c in data.columns]
    t = (data[cols].dropna(subset=["Supply_Source"])
         .drop_duplicates(subset=["Region", "SKU"]).sort_values(["SKU", "Region"]))
    return t.rename(columns={"Unit_COGS": "Unit_Drug_Cost"}).reset_index(drop=True)


def demand_supply_monthly(data: pd.DataFrame, horizon: str | None = None) -> pd.DataFrame:
    """Network demand vs supply per product per month."""
    if data.empty or not {"Demand_Units", "Supply_Units"} <= set(data.columns):
        return pd.DataFrame()
    d = data if horizon is None else data[data["Horizon"] == horizon]
    g = (d.groupby(["Month", "SKU", "Product"], as_index=False)[["Demand_Units", "Supply_Units"]]
         .sum())
    g["Demand_Units"] = g["Demand_Units"].round(0).astype(int)
    g["Supply_Units"] = g["Supply_Units"].round(0).astype(int)
    g["Gap_Units"] = g["Demand_Units"] - g["Supply_Units"]
    g["Fill_Rate"] = [round(s / dm, 4) if dm else 1.0
                      for s, dm in zip(g["Supply_Units"], g["Demand_Units"])]
    return g.sort_values(["SKU", "Month"]).reset_index(drop=True)


def _md(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in r.tolist()) + " |")
    return "\n".join(lines)


def query_demand_supply(run_id: str, product: str = "", region: str = "",
                        month: str = "") -> str:
    """Look up demand vs supply for a run, filtered by product (SKU or name),
    region (e.g. 'North America', 'LATAM') and/or month ('YYYY-MM' or 'YYYY').
    Returns demand, supply, gap, the supply source plant, the shipping lane,
    freight (commute) cost per unit and drug cost per unit."""
    d = _intake_data(run_id)
    if d.empty or "Demand_Units" not in d.columns:
        return "The uploaded sheets do not contain Demand_Units / Supply_Units fields."
    if product:
        p = product.lower()
        d = d[d["SKU"].str.lower().str.contains(p, regex=False)
              | d["Product"].str.lower().str.contains(p, regex=False)]
    if region:
        rg = region.lower().replace("_", " ")
        d = d[d["Region"].str.lower().str.replace("_", " ").str.contains(rg, regex=False)]
    if month:
        d = d[d["Month"].str.startswith(month.strip()[:7])]
    if d.empty:
        return "No rows match those filters."

    d = d.copy()
    d["Gap_Units"] = d["Demand_Units"].fillna(0) - d["Supply_Units"].fillna(0)
    cols = [c for c in ["Region", "SKU", "Month", "Horizon", "Demand_Units", "Supply_Units",
                        "Gap_Units", "Supply_Source", "Supply_Lane", "Unit_Commute_Cost",
                        "Unit_COGS"] if c in d.columns]
    view = d[cols].rename(columns={"Unit_COGS": "Unit_Drug_Cost",
                                   "Unit_Commute_Cost": "Freight_Per_Unit"})
    for c in ("Demand_Units", "Supply_Units", "Gap_Units"):
        view[c] = view[c].round(0).astype("Int64")
    totals = (f"Totals for {len(view)} row(s): demand={int(d['Demand_Units'].sum()):,}, "
              f"supply={int(d['Supply_Units'].sum()):,}, gap={int(d['Gap_Units'].sum()):,}, "
              f"freight cost=${d['Supply_Units'].mul(d.get('Unit_Commute_Cost', 0)).sum():,.2f} (USD).")
    if len(view) > 40:
        agg = (d.groupby(["Month"], as_index=False)[["Demand_Units", "Supply_Units", "Gap_Units"]]
               .sum().tail(18))
        for c in ("Demand_Units", "Supply_Units", "Gap_Units"):
            agg[c] = agg[c].round(0).astype(int)
        return (f"{len(view)} rows match — showing totals by month (latest 18). Narrow by "
                f"region/month/product for row detail.\n{totals}\n\n{_md(agg)}")
    return totals + "\n\n" + _md(view.sort_values(["Month", "Region"]))


def writeoff(run_id: str, co: dict | None = None, sp: dict | None = None,
             master: pd.DataFrame | None = None) -> tuple[pd.DataFrame, str]:
    """Expiry write-off cost for a run. It needs both the Stock Planner's risk
    (units at risk) and the cost data (unit COGS); those two agents run in
    parallel, so it is priced here, after both have finished."""
    co = S.read_json(run_id, "cost.json") if co is None else co
    stored = S.obj_to_df(co.get("waste"))
    if not stored.empty:
        return stored, ""
    sp = S.read_json(run_id, "supply.json") if sp is None else sp
    if master is None:
        intake = S.read_json(run_id, "intake.json")
        master = merge_cost_reference(S.load_master(run_id),
                                      S.obj_to_df(intake.get("cost_reference")))
    return cost_agent.writeoff_cost(S.obj_to_df(sp.get("risk")), master)


def build_summary(run_id: str) -> dict:
    """Key figures from a consolidated run, for the UI summary panel."""
    co = S.read_json(run_id, "cost.json")
    fc = S.read_json(run_id, "forecast.json")
    sp = S.read_json(run_id, "supply.json")
    intake = S.read_json(run_id, "intake.json")
    cons = S.obj_to_df(fc.get("consensus"))
    totals = S.obj_to_df(co.get("totals"))
    risk = S.obj_to_df(sp.get("risk"))
    data = S.obj_to_df(intake.get("data"))

    tmap = dict(zip(totals["Metric"], totals["Value"])) if not totals.empty else {}

    def find(sub):
        for k, v in tmap.items():
            if sub.lower() in str(k).lower():
                return v
        return None

    units = int(cons["Consensus_Units"].sum()) if not cons.empty else 0
    base = int(cons["Baseline_Units"].sum()) if not cons.empty else 0
    top_risks = []
    if not risk.empty:
        for _, r in risk[risk["Risk_Level"] != "Low"].head(5).iterrows():
            top_risks.append({"sku": r.get("SKU"), "product": r.get("Product"),
                              "level": r.get("Risk_Level"), "issues": r.get("Issues")})

    def num(x):
        try:
            return round(float(x), 2)
        except Exception:
            return 0.0

    usage = S.obj_to_df(intake.get("usage_summary"))
    usage_rows = []
    if not usage.empty:
        for _, r in usage.iterrows():
            usage_rows.append({"sku": r.get("SKU"), "product": r.get("Product"),
                               "min": int(r.get("Min_Usage_5Y") or 0),
                               "avg": int(r.get("Avg_Usage_5Y") or 0),
                               "max": int(r.get("Max_Usage_5Y") or 0)})
    ds = {}
    fut = demand_supply_monthly(data, "Forecast")
    if not fut.empty:
        dem, sup = int(fut["Demand_Units"].sum()), int(fut["Supply_Units"].sum())
        ds = {"demand": dem, "supply": sup, "gap": dem - sup,
              "fill_rate": round(sup / dem, 4) if dem else 1.0,
              "short_months": int((fut["Gap_Units"] > 0).sum())}
    lanes = lanes_table(data)
    # drug-by-drug unit economics: drug cost, freight (volume-weighted across lanes,
    # plus its min-max range by lane), landed cost and price — all per unit
    by_sku = S.obj_to_df(co.get("by_sku"))
    drug_costs = []
    if not by_sku.empty:
        for _, r in by_sku.sort_values("SKU").iterrows():
            sku_units = float(r.get("Units") or 0)   # NOT `units` — that's the plan total
            drug = float(r.get("Avg_Unit_COGS") or 0)
            fr = float(r.get("Avg_Unit_Commute") or 0)
            lr = lanes[lanes["SKU"] == r.get("SKU")] if not lanes.empty else pd.DataFrame()
            drug_costs.append({
                "sku": r.get("SKU"), "product": r.get("Product"),
                "drug_cost": round(drug, 2), "freight": round(fr, 2),
                "freight_min": round(float(lr["Unit_Commute_Cost"].min()), 2) if not lr.empty else round(fr, 2),
                "freight_max": round(float(lr["Unit_Commute_Cost"].max()), 2) if not lr.empty else round(fr, 2),
                "landed": round(drug + fr, 2),
                "price": round(float(r.get("Revenue") or 0) / sku_units, 2) if sku_units else 0.0})
    return {
        "drug_costs": drug_costs,
        "demand_supply": ds,
        "sources": sorted(lanes["Supply_Source"].unique().tolist()) if not lanes.empty else [],
        "lanes": int(len(lanes)),
        "usage": usage_rows,
        "history_months": int(usage["Months_Of_History"].max()) if not usage.empty else 0,
        "currency": "USD",
        "regions": int(data["Region"].nunique()) if not data.empty and "Region" in data else 0,
        "skus": int(cons["SKU"].nunique()) if not cons.empty else 0,
        "months": int(cons["Month"].nunique()) if not cons.empty else 0,
        "consensus_units": units,
        "baseline_units": base,
        "adj_pct": round((units - base) / base, 4) if base else 0.0,
        "revenue": num(find("Total Revenue")),
        "goods": num(find("goods")),
        "commute": num(find("Commute Cost")),
        "landed": num(find("Landed Cost")),
        "gross_margin": num(find("Gross Margin (US")),
        "gross_pct": num(find("Gross Margin %")),
        "net_margin": num(find("Net Margin after")),
        "net_pct": num(find("Net Margin % after")),
        "high_risk": int((risk["Risk_Level"] == "High").sum()) if not risk.empty else 0,
        "top_risks": top_risks,
    }


def build_analyst_context(run_id: str) -> str:
    """Compact text view of the consolidated data for the supply-chain analyst
    chatbot: cost/margin, on-hand inventory, months of cover, stock-out timing,
    reorder guidance, expiry, and freight/commute cost."""
    co = S.read_json(run_id, "cost.json")
    sp = S.read_json(run_id, "supply.json")
    fc = S.read_json(run_id, "forecast.json")
    by_sku = S.obj_to_df(co.get("by_sku"))
    totals = S.obj_to_df(co.get("totals"))
    risk = S.obj_to_df(sp.get("risk"))
    proj = S.obj_to_df(sp.get("projection"))
    reg = S.obj_to_df(fc.get("regional_detail"))
    master = merge_cost_reference(S.load_master(run_id),
                                  S.obj_to_df(S.read_json(run_id, "intake.json").get("cost_reference")))
    m = master.set_index("SKU") if not master.empty and "SKU" in master.columns else None

    def mget(sku, col, default="n/a"):
        try:
            return m.loc[sku, col] if m is not None and sku in m.index and col in m.columns else default
        except Exception:
            return default

    L = ["CONSOLIDATED S&OP DATA (currency USD, planning horizon 6 months). "
         "'Commute' cost = freight/transport (export) cost; tracked per unit and "
         "per product, not as point-to-point lane rates. 'Months cover' = how many "
         "months of demand current stock covers. Reorder guidance: place an order "
         "before projected stock falls below safety stock within the lead time."]

    if not totals.empty:
        L.append("\nPLAN TOTALS:")
        for _, r in totals.iterrows():
            L.append(f"  {r['Metric']}: {r['Value']}")

    if not by_sku.empty:
        L.append("\nCOST / MARGIN BY PRODUCT (SKU | product | units | goods/COGS | "
                 "commute/freight total | avg freight per unit | revenue | gross margin | net margin):")
        for _, r in by_sku.iterrows():
            L.append(f"  {r.get('SKU')} | {r.get('Product')} | {r.get('Units')} | {r.get('COGS')} | "
                     f"{r.get('Commute_Cost')} | {r.get('Avg_Unit_Commute')} | {r.get('Revenue')} | "
                     f"{r.get('Gross_Margin')} | {r.get('Net_Margin')}")

    if not risk.empty:
        L.append("\nINVENTORY & SUPPLY BY PRODUCT (on-hand units | safety stock | monthly capacity | "
                 "lead time (months) | total demand (horizon) | min months cover | risk | issues):")
        for _, r in risk.iterrows():
            sku = r.get("SKU")
            L.append(f"  {sku} {r.get('Product')}: on_hand={r.get('On_Hand_Units')} | "
                     f"safety={mget(sku,'Safety_Stock_Units')} | capacity/mo={mget(sku,'Monthly_Capacity_Units')} | "
                     f"lead_time={mget(sku,'Lead_Time_Months')} | demand={r.get('Total_Demand_Units')} | "
                     f"min_cover={r.get('Min_Months_Cover')} | risk={r.get('Risk_Level')} | {r.get('Issues')}")

    if not proj.empty and "Closing_Stock" in proj.columns:
        L.append("\nMONTHLY STOCK PROJECTION (SKU: month=closing_stock(cover) …) — "
                 "watch where closing stock trends toward safety/zero (stock running out):")
        for sku, g in proj.groupby("SKU"):
            cells = " ".join(f"{row['Month']}={int(row['Closing_Stock'])}({row['Months_Cover']})"
                             for _, row in g.iterrows())
            L.append(f"  {sku}: {cells}")

    # Expiry
    exp_lines = []
    if m is not None and "Batch_Expiry_Month" in master.columns:
        for sku in master["SKU"]:
            bm = mget(sku, "Batch_Expiry_Month"); eu = mget(sku, "Expiring_Units")
            if bm not in ("n/a", None):
                exp_lines.append(f"  {sku}: batch expires {bm}, expiring_units={eu}")
    waste, _ = writeoff(run_id, co=co, sp=sp, master=master)
    if not waste.empty:
        for _, r in waste.iterrows():
            exp_lines.append(f"  {r.get('SKU')} {r.get('Product')}: write-off risk "
                             f"{r.get('Expiry_Writeoff_Units')} units = USD {r.get('Writeoff_Cost')}")
    if exp_lines:
        L.append("\nEXPIRY / BATCH:")
        L.extend(exp_lines)

    intake_j = S.read_json(run_id, "intake.json")
    data_all = S.obj_to_df(intake_j.get("data"))
    lanes = lanes_table(data_all)
    if not lanes.empty:
        L.append("\nSUPPLY LANES (region | product | supplied from | lane | freight per unit | "
                 "drug cost per unit | price):")
        for _, r in lanes.iterrows():
            L.append(f"  {r.get('Region')} | {r.get('SKU')} {r.get('Product')} | "
                     f"{r.get('Supply_Source')} | {r.get('Supply_Lane')} | "
                     f"{r.get('Unit_Commute_Cost')} | {r.get('Unit_Drug_Cost')} | {r.get('Unit_Price')}")
    fut = demand_supply_monthly(data_all, "Forecast")
    if not fut.empty:
        L.append("\nDEMAND vs SUPPLY — FORECAST HORIZON, NETWORK (product: month=demand/supply …). "
                 "For region- or month-specific detail call query_demand_supply:")
        for sku, g in fut.groupby("SKU"):
            L.append(f"  {sku}: " + " ".join(f"{m}={dm}/{sp}" for m, dm, sp in
                                             zip(g["Month"], g["Demand_Units"], g["Supply_Units"])))
    usage = S.obj_to_df(intake_j.get("usage_summary"))
    if not usage.empty:
        L.append("\n5-YEAR USAGE HISTORY BY PRODUCT (network monthly usage in units: "
                 "min | avg | max | peak month | lowest month | total over 5y):")
        for _, r in usage.iterrows():
            L.append(f"  {r.get('SKU')} {r.get('Product')}: min={r.get('Min_Usage_5Y')} | "
                     f"avg={r.get('Avg_Usage_5Y')} | max={r.get('Max_Usage_5Y')} | "
                     f"peak={r.get('Peak_Month')} | low={r.get('Low_Month')} | "
                     f"total={r.get('Total_Usage_5Y')}")
    yearly = S.obj_to_df(intake_j.get("usage_by_year"))
    if not yearly.empty:
        L.append("\nANNUAL USAGE BY PRODUCT (units per year):")
        for sku, g in yearly.groupby("SKU"):
            L.append(f"  {sku}: " + ", ".join(f"{y}={u}" for y, u in zip(g["Year"], g["Usage_Units"])))

    if not reg.empty and "Region" in reg.columns:
        L.append(f"\nREGIONS/MARKETS in the plan: {', '.join(sorted(map(str, reg['Region'].unique())))}")
    return "\n".join(L)[:20000]


def assemble_workbook(run_id: str, enable_gemini: bool = True,
                      project: str | None = None, location: str | None = None) -> Path:
    intake = S.read_json(run_id, "intake.json")
    fc = S.read_json(run_id, "forecast.json")
    sp = S.read_json(run_id, "supply.json")
    co = S.read_json(run_id, "cost.json")

    ir = intake_agent.IntakeResult(
        data=S.obj_to_df(intake.get("data")),
        issues=intake.get("issues", []),
        files_loaded=intake.get("files_loaded", []),
        notes=intake.get("notes", []),
        cost_reference=S.obj_to_df(intake.get("cost_reference")),
    )
    fr = forecast_agent.ForecastResult(
        consensus=S.obj_to_df(fc.get("consensus")),
        regional_detail=S.obj_to_df(fc.get("regional_detail")),
        fva=S.obj_to_df(fc.get("fva")),
        explanations=S.obj_to_df(fc.get("explanations")),
        notes=fc.get("notes", []),
    )
    sr = supply_agent.SupplyResult(
        projection=S.obj_to_df(sp.get("projection")),
        risk=S.obj_to_df(sp.get("risk")),
        notes=sp.get("notes", []),
    )
    cr = cost_agent.CostResult(
        line_items=S.obj_to_df(co.get("line_items")),
        by_sku=S.obj_to_df(co.get("by_sku")),
        totals=S.obj_to_df(co.get("totals")),
        notes=list(co.get("notes", [])),
    )
    master = merge_cost_reference(S.load_master(run_id), ir.cost_reference)
    cr.waste, waste_note = writeoff(run_id, co=co, sp=sp, master=master)
    if waste_note:
        cr.notes.append(waste_note)
    log = ["[ADK Orchestrator] Ran intake -> forecast -> (supply || cost) over A2A; "
           "Stock Planner and Cost ran in parallel."]
    for tag, notes in (("Data Steward", ir.notes), ("Forecaster", fr.notes),
                       ("Stock Planner", sr.notes), ("Cost", cr.notes)):
        log += [f"[{tag}] {n}" for n in notes]

    result = PipelineResult(intake=ir, forecast=fr, supply=sr, cost=cr,
                            product_master=master,
                            log=log)
    narrative = narrative_agent.run(result, enable_gemini=enable_gemini,
                                    project=project, location=location)
    result.narrative = narrative
    log += [f"[Narrative] {n}" for n in narrative.notes]

    out = S.run_dir(run_id) / "consolidated_forecast.xlsx"
    build_workbook(result, out)

    # 5-year usage history sheet (min / avg / max monthly usage + annual totals)
    usage = S.obj_to_df(intake.get("usage_summary"))
    yearly = S.obj_to_df(intake.get("usage_by_year"))
    if not usage.empty:
        from openpyxl import load_workbook
        from engine import excel_writer as X
        wb = load_workbook(out)
        ws = wb.create_sheet("Usage History (5Y)", index=2)
        nxt = X.write_table(ws, usage,
                            title="5-year usage summary by product (network monthly units)")
        if not yearly.empty:
            pivot = (yearly.pivot_table(index=["SKU", "Product"], columns="Year",
                                        values="Usage_Units", aggfunc="sum").reset_index())
            pivot.columns = [str(c) for c in pivot.columns]
            X.write_table(ws, pivot, start_row=nxt + 1, title="Annual usage by product (units)")
        wb.save(out)

    # Demand vs supply + supply lanes sheets
    data_all = S.obj_to_df(intake.get("data"))
    dsm = demand_supply_monthly(data_all)
    lanes = lanes_table(data_all)
    if not dsm.empty or not lanes.empty:
        from openpyxl import load_workbook
        from engine import excel_writer as X
        wb = load_workbook(out)
        if not dsm.empty:
            ws = wb.create_sheet("Demand vs Supply", index=3)
            fut = dsm[dsm["Month"] >= C.AS_OF_MONTH]
            nxt = X.write_table(ws, fut, title="Demand vs supply — forecast horizon (network, units)")
            X.write_table(ws, dsm[dsm["Month"] < C.AS_OF_MONTH], start_row=nxt + 1,
                          title="Demand vs supply — 5-year history (network, units)")
        if not lanes.empty:
            ws = wb.create_sheet("Supply Lanes", index=4)
            X.write_table(ws, lanes, title="Where each product is supplied from, lane, and unit costs")
        wb.save(out)

    # Consolidated Data: every region stacked, with ALL input columns kept
    full = consolidated_rows(data_all)
    if not full.empty:
        from openpyxl import load_workbook
        from engine import excel_writer as X
        wb = load_workbook(out)
        ws = wb.create_sheet("Consolidated Data", index=2)
        X.write_table(ws, full, title=f"Consolidated data — all regions, all fields "
                                      f"({len(full):,} rows)")
        ws.freeze_panes = "E3"
        wb.save(out)
    return out


CONSOLIDATED_ORDER = [
    "Region", "SKU", "Product", "Month", "Horizon",
    "Statistical_Baseline", "Team_Forecast", "Actual",
    "Demand_Units", "Supply_Units", "Gap_Units",
    "Supply_Source", "Supply_Lane",
    "Unit_Drug_Cost", "Unit_Commute_Cost", "Unit_Price",
    "Freight_Cost", "Landed_Cost",
    "Max_Usage_5Y", "Min_Usage_5Y", "Avg_Usage_5Y", "Source_File",
]


def consolidated_rows(data: pd.DataFrame) -> pd.DataFrame:
    """All regional rows stacked with every input field kept, plus per-row
    gap, freight cost and landed cost."""
    if data is None or data.empty:
        return pd.DataFrame()
    d = data.rename(columns={"Unit_COGS": "Unit_Drug_Cost", "__source_file": "Source_File"}).copy()
    if {"Demand_Units", "Supply_Units"} <= set(d.columns):
        d["Gap_Units"] = (d["Demand_Units"].fillna(0) - d["Supply_Units"].fillna(0)).round(0)
    if {"Supply_Units", "Unit_Commute_Cost"} <= set(d.columns):
        d["Freight_Cost"] = (d["Supply_Units"].fillna(0) * d["Unit_Commute_Cost"].fillna(0)).round(2)
    if {"Supply_Units", "Unit_Drug_Cost", "Unit_Commute_Cost"} <= set(d.columns):
        d["Landed_Cost"] = (d["Supply_Units"].fillna(0)
                            * (d["Unit_Drug_Cost"].fillna(0) + d["Unit_Commute_Cost"].fillna(0))).round(2)
    cols = [c for c in CONSOLIDATED_ORDER if c in d.columns]
    cols += [c for c in d.columns if c not in cols]          # keep any extra input columns
    return d[cols].sort_values(["Region", "SKU", "Month"]).reset_index(drop=True)
