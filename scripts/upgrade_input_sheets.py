"""Upgrade existing regional forecast sheets to the full demand/supply layout,
in place, preserving each file's own products, regions and header names.

For every file it:
  * backs the original up to <folder>/_backup_before_upgrade/<name>
  * extends the history back to 5 years (60 months before the forecast start)
  * adds Demand_Units, Supply_Units, Supply_Source, Supply_Lane,
    Unit_Drug_Cost, Unit_Commute_Cost, Unit_Price,
    Max_Usage_5Y, Min_Usage_5Y, Avg_Usage_5Y

    python scripts/upgrade_input_sheets.py <file.xlsx> [<file.xlsx> ...]
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_demo_data as G  # noqa: E402  (plants, lanes, fill rules, products)

RNG = np.random.default_rng(7)
ALIASES = {
    "region": "Region", "market": "Region", "territory": "Region",
    "sku": "SKU", "product_code": "SKU", "material": "SKU",
    "product": "Product", "product_name": "Product", "brand": "Product",
    "month": "Month", "period": "Month", "date": "Month",
    "statistical_baseline": "Statistical_Baseline", "baseline": "Statistical_Baseline",
    "stat_forecast": "Statistical_Baseline", "system_forecast": "Statistical_Baseline",
    "team_forecast": "Team_Forecast", "final_forecast": "Team_Forecast",
    "consensus": "Team_Forecast", "forecast": "Team_Forecast",
    "actual": "Actual", "actuals": "Actual", "actual_units": "Actual",
}
NEW_COLS = ["Demand_Units", "Supply_Units", "Supply_Source", "Supply_Lane",
            "Unit_Drug_Cost", "Unit_Commute_Cost", "Unit_Price",
            "Max_Usage_5Y", "Min_Usage_5Y", "Avg_Usage_5Y"]

# --- product costs: the 8 global demo SKUs, plus any product master next to the file
COSTS = {sku: (cogs, price, freight) for sku, _n, _b, cogs, price, freight in G.PRODUCTS}

# --- extra geographies -------------------------------------------------------
G.LANE_FACTOR["BSL"].update(India=1.1, Nordics=0.7)
G.LANE_FACTOR["CRK"].update(India=1.2, Nordics=0.8)
G.LANE_FACTOR["NJ"].update(India=1.6, Nordics=1.3)
G.LANE_FACTOR["HYD"].update(India=0.3, Nordics=1.3)
G.LANE_FACTOR["SIN"].update(India=0.7, Nordics=1.4)
GLOBAL_DISPLAY = {r: d for r, d, *_ in G.REGIONS} | {"India": "India", "Nordics": "Nordics"}
INDIA_SOURCE = {"ONCO-050": "CRK", "ONCO-120": "CRK", "VACC-001": "SIN"}  # else Hyderabad

# domestic network for the test sheets (Central / East / North / South / West)
DOM_PLANTS = {"CEN": ("Central Manufacturing Plant", "Central Plant"),
              "EST": ("East Coast Cold-Chain Plant", "East Coast Plant"),
              "WST": ("West Plant", "West Plant")}
DOM_SOURCE = {"RX-ALPHA": "CEN", "RX-BETA": "CEN", "RX-GAMMA": "CEN",
              "RX-DELTA": "EST", "RX-OMEGA": "WST"}
DOM_FACTOR = {"CEN": {"Central": 0.3, "North": 0.6, "South": 0.6, "East": 0.7, "West": 0.7},
              "EST": {"East": 0.3, "Central": 0.7, "North": 0.8, "South": 0.8, "West": 1.1},
              "WST": {"West": 0.3, "Central": 0.7, "North": 0.8, "South": 0.8, "East": 1.1}}


def lane_for(region: str, sku: str) -> tuple[str, str, float]:
    """(source plant, lane label, freight multiplier) for a region/product."""
    if region in DOM_FACTOR["CEN"]:                             # domestic test network
        p = DOM_SOURCE.get(sku, "CEN")
        full, short = DOM_PLANTS[p]
        return full, f"{short} → {region} Region", DOM_FACTOR[p][region]
    if region == "India":
        p = INDIA_SOURCE.get(sku, "HYD")
    elif region == "Nordics":
        p = G.OVERRIDE.get((sku, "Europe"), G.SOURCE.get(sku, "BSL"))
    else:
        p = G.OVERRIDE.get((sku, region), G.SOURCE.get(sku, "BSL"))
    factor = G.LANE_FACTOR[p].get(region, 1.2)
    return G.PLANTS[p], f"{G.SHORT[p]} → {GLOBAL_DISPLAY.get(region, region)}", factor


def seasonal_amp(sku: str, product: str) -> float:
    name = f"{sku} {product}".lower()
    return 0.35 if "vacc" in name or "delta" in name else 0.30 if "inhal" in name or "resp" in name else 0.10


def season(m: str, amp: float) -> float:
    return 1 + amp * np.cos((int(m[5:7]) - 1) / 12 * 2 * np.pi)


def fill(sku: str, product: str, month: str, history: bool) -> float:
    name = f"{sku} {product}".lower()
    vacc = "vacc" in name or "delta" in name
    m = int(month[5:7])
    if history:
        f = min(1.0, RNG.normal(0.985, 0.015))
        if month[:4] == "2022" and m <= 4:
            f = min(f, RNG.normal(0.82, 0.03))
        if (sku.startswith("ONCO") or "omega" in name) and month[:4] == "2023" and 7 <= m <= 9:
            f = min(f, RNG.normal(0.88, 0.02))
        if vacc and m in (12, 1):
            f = min(f, RNG.normal(0.92, 0.02))
        return max(0.6, f)
    if vacc and m in (12, 1, 2):
        return 0.90
    if sku in ("ONCO-120", "RX-OMEGA") and m in (1, 2, 3):
        return 0.94
    return 1.0


def add_months(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    yy, mm = divmod(y * 12 + (m - 1) + n, 12)
    return f"{yy:04d}-{mm + 1:02d}"


def upgrade(path: Path) -> str:
    raw = pd.read_excel(path)
    if set(NEW_COLS) <= set(raw.columns):
        return f"skip (already upgraded): {path.name}"
    # map canonical role -> original column name
    role = {}
    for c in raw.columns:
        key = str(c).strip().lower().replace(" ", "_")
        if key in ALIASES and ALIASES[key] not in role:
            role[ALIASES[key]] = c
    for need in ("Region", "SKU", "Product", "Month"):
        if need not in role:
            return f"skip (no {need} column): {path.name}"
    fc_col = role.get("Team_Forecast") or role.get("Statistical_Baseline")
    base_col = role.get("Statistical_Baseline") or fc_col
    act_col = role.get("Actual")

    # costs from a product master sitting next to the file (e.g. the test set)
    costs = dict(COSTS)
    pm = path.parent / "product_master.xlsx"
    if pm.exists():
        pmd = pd.read_excel(pm)
        for _, r in pmd.iterrows():
            if r.get("SKU") not in costs and pd.notna(r.get("Unit_COGS")):
                price = float(r.get("Unit_Price") or 0)
                vacc = "vacc" in str(r.get("Product", "")).lower()
                costs[r["SKU"]] = (float(r["Unit_COGS"]), price,
                                   2.20 if vacc else max(0.30, round(price * 0.04, 2)))

    df = raw.copy()
    long_dates = df[role["Month"]].astype(str).str.len().max() >= 10
    df["_m"] = df[role["Month"]].astype(str).str[:7]
    first_hist = add_months(G.AS_OF, -G.HISTORY_MONTHS)

    # --- 1) backfill history to 5 years, in the file's own header style -----
    new_rows = []
    for (reg, sku), g in df.groupby([role["Region"], role["SKU"]], sort=False):
        g = g.sort_values("_m")
        first = g.iloc[0]
        m0 = first["_m"]
        if m0 <= first_hist:
            continue
        prod = first[role["Product"]]
        amp = seasonal_amp(str(sku), str(prod))
        b0 = float(first[base_col] if pd.notna(first[base_col]) else first[fc_col])
        k, m = 1, add_months(m0, -1)
        while m >= first_hist:
            b = max(0.0, b0 * (1 + G.ANNUAL_GROWTH) ** (-k / 12)
                    * season(m, amp) / season(m0, amp) * RNG.normal(1, 0.04))
            t = max(0.0, b * RNG.normal(1.02, 0.04))
            row = {c: first[c] for c in raw.columns}                # carry notes etc.
            row[role["Month"]] = f"{m}-01" if long_dates else m
            if role.get("Statistical_Baseline"):
                row[role["Statistical_Baseline"]] = int(round(b))
            if role.get("Team_Forecast"):
                row[role["Team_Forecast"]] = int(round(t))
            if act_col:
                dem = max(0.0, (b + t) / 2 * RNG.normal(1, 0.06))
                row[act_col] = int(round(dem * fill(str(sku), str(prod), m, True)))
            row["_m"] = m
            new_rows.append(row)
            k, m = k + 1, add_months(m, -1)
    if new_rows:
        df = pd.concat([pd.DataFrame(new_rows), df], ignore_index=True)
    df = df.sort_values([role["Region"], role["SKU"], "_m"]).reset_index(drop=True)

    # --- 2) demand / supply / lane / cost columns ---------------------------
    dem_l, sup_l, src_l, lane_l, drug_l, fr_l, price_l = [], [], [], [], [], [], []
    for _, r in df.iterrows():
        sku, prod, reg, m = str(r[role["SKU"]]), str(r[role["Product"]]), str(r[role["Region"]]), r["_m"]
        history = m < G.AS_OF
        if history and act_col and pd.notna(r[act_col]):
            sup = int(r[act_col])                                    # usage = supplied
            dem = int(round(sup / fill(sku, prod, m, True)))
        else:
            dem = int(round(float(r[fc_col]) if pd.notna(r[fc_col]) else 0))
            sup = int(round(dem * fill(sku, prod, m, history)))
        src, lane, factor = lane_for(reg, sku)
        cogs, price, base_fr = costs.get(sku, (0.0, 0.0, 0.5))
        dem_l.append(dem); sup_l.append(sup); src_l.append(src); lane_l.append(lane)
        drug_l.append(cogs); fr_l.append(round(base_fr * factor, 2)); price_l.append(price)
    df["Demand_Units"], df["Supply_Units"] = dem_l, sup_l
    df["Supply_Source"] = [G.relabel(s) for s in src_l]
    df["Supply_Lane"] = [G.relabel(s) for s in lane_l]
    df["Unit_Drug_Cost"], df["Unit_Commute_Cost"], df["Unit_Price"] = drug_l, fr_l, price_l

    # --- 3) 5-year usage stats per region/product --------------------------
    usage_src = act_col if act_col else "Supply_Units"
    hist = df[df["_m"] < G.AS_OF]
    stats = hist.groupby([role["Region"], role["SKU"]])[usage_src].agg(["max", "min", "mean"])
    df = df.join(stats, on=[role["Region"], role["SKU"]])
    df["Max_Usage_5Y"] = df["max"].round(0).astype("Int64")
    df["Min_Usage_5Y"] = df["min"].round(0).astype("Int64")
    df["Avg_Usage_5Y"] = df["mean"].round(0).astype("Int64")
    df = df.drop(columns=["max", "min", "mean", "_m"])

    # --- 4) back up the original, write the upgraded file -------------------
    bdir = path.parent / "_backup_before_upgrade"
    bdir.mkdir(exist_ok=True)
    if not (bdir / path.name).exists():
        shutil.copy2(path, bdir / path.name)
    df.to_excel(path, index=False, sheet_name="Forecast")
    G.format_sheet(path)
    return (f"upgraded {path.name}: {len(raw)} -> {len(df)} rows, "
            f"{len(raw.columns)} -> {len(df.columns)} cols")


if __name__ == "__main__":
    for a in sys.argv[1:]:
        print("  " + upgrade(Path(a)))
