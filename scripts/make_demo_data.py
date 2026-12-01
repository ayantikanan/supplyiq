"""Generate the demo regional forecast sheets: 5 years of monthly history plus a
6-month forecast, in a standard demand/supply planning layout.

Columns per row (one row = region x product x month):
  Region, SKU, Product, Month,
  Statistical_Baseline, Team_Forecast, Actual,          forecast vs actual usage
  Demand_Units, Supply_Units,                           demand vs supply that month
  Supply_Source, Supply_Lane,                           where it ships from, lane
  Unit_Drug_Cost, Unit_Commute_Cost, Unit_Price,        cost of drug, freight, price
  Max_Usage_5Y, Min_Usage_5Y, Avg_Usage_5Y              5-year usage stats

    python scripts/make_demo_data.py [out_dir]     (default: data/input)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from relabel_supply_cities import relabel  # noqa: E402  (city names for plants & lanes)

AS_OF = "2026-11"          # first forecast month
HISTORY_MONTHS = 60        # 5 years of actuals
FORECAST_MONTHS = 6
ANNUAL_GROWTH = 0.06

RNG = np.random.default_rng(2026)

PRODUCTS = [
    # SKU,       Product,             base/mo, drug cost, price, base freight/unit
    ("CARD-100", "Cardizem XR",        1200,  4.20,  18.00, 0.60),
    ("CARD-250", "Valsartan Plus",      900,  3.10,  12.50, 0.45),
    ("ONCO-050", "Oncovex 50mg",        300, 42.00, 180.00, 6.50),
    ("ONCO-120", "Immunora 120mg",      180, 65.00, 310.00, 9.00),
    ("NEURO-30", "Neurobalance 30",     650,  6.40,  22.00, 0.80),
    ("RESP-200", "Respiclear Inhaler", 1500,  2.80,   9.90, 0.70),
    ("DERM-015", "Dermasoft Cream",    2200,  1.10,   5.50, 0.35),
    ("VACC-001", "ImmuShield Vaccine",  800,  8.50,  29.00, 2.20),
]
# region key, display name, volume multiplier, team bias centre, bias spread
REGIONS = [("North_America", "North America", 1.00, 1.03, 0.04),
           ("Europe", "Europe", 0.85, 0.98, 0.03),
           ("LATAM", "Latin America", 0.45, 1.10, 0.08),
           ("APAC", "Asia-Pacific", 0.70, 1.05, 0.05),
           ("MEA", "Middle East & Africa", 0.35, 0.92, 0.06),
           ("Greater_China", "Greater China", 0.60, 1.01, 0.05)]

PLANTS = {"BSL": "Basel Plant, Switzerland", "CRK": "Cork Plant, Ireland",
          "NJ": "New Jersey Plant, USA", "HYD": "Hyderabad Plant, India",
          "SIN": "Singapore Plant, Singapore"}
SHORT = {"BSL": "Basel, CH", "CRK": "Cork, IE", "NJ": "New Jersey, US",
         "HYD": "Hyderabad, IN", "SIN": "Singapore, SG"}
# default source plant per product, with regional overrides (dual sourcing)
SOURCE = {"CARD-100": "BSL", "CARD-250": "BSL", "ONCO-050": "CRK", "ONCO-120": "CRK",
          "NEURO-30": "NJ", "RESP-200": "HYD", "DERM-015": "HYD", "VACC-001": "SIN"}
OVERRIDE = {("CARD-100", "APAC"): "SIN", ("CARD-100", "Greater_China"): "SIN",
            ("CARD-250", "APAC"): "SIN", ("RESP-200", "North_America"): "NJ",
            ("NEURO-30", "Europe"): "BSL"}
# freight multiplier by plant -> destination region (distance / mode)
LANE_FACTOR = {
    "BSL": {"North_America": 1.3, "Europe": 0.6, "LATAM": 1.5, "APAC": 1.6, "MEA": 1.0, "Greater_China": 1.5},
    "CRK": {"North_America": 1.2, "Europe": 0.7, "LATAM": 1.5, "APAC": 1.7, "MEA": 1.1, "Greater_China": 1.6},
    "NJ":  {"North_America": 0.6, "Europe": 1.2, "LATAM": 1.0, "APAC": 1.6, "MEA": 1.4, "Greater_China": 1.6},
    "HYD": {"North_America": 1.6, "Europe": 1.2, "LATAM": 1.8, "APAC": 0.9, "MEA": 0.8, "Greater_China": 1.0},
    "SIN": {"North_America": 1.6, "Europe": 1.3, "LATAM": 1.8, "APAC": 0.6, "MEA": 1.0, "Greater_China": 0.7},
}
# respiratory & vaccines are strongly seasonal (winter peaks)
SEASON_AMP = {"RESP-200": 0.30, "VACC-001": 0.35}


def months() -> list[str]:
    y, m = map(int, AS_OF.split("-"))
    start = y * 12 + (m - 1) - HISTORY_MONTHS
    out = []
    for k in range(HISTORY_MONTHS + FORECAST_MONTHS):
        yy, mm = divmod(start + k, 12)
        out.append(f"{yy:04d}-{mm + 1:02d}")
    return out


def demand(base: float, sku: str, i: int, month: str) -> float:
    trend = (1 + ANNUAL_GROWTH) ** ((i - HISTORY_MONTHS) / 12)
    m = int(month[5:7])
    seasonal = 1 + SEASON_AMP.get(sku, 0.10) * np.cos((m - 1) / 12 * 2 * np.pi)  # Jan peak
    return base * trend * seasonal


def fill_rate(sku: str, month: str, history: bool) -> float:
    """Share of demand actually supplied (history) or planned (forecast)."""
    m = int(month[5:7])
    if history:
        f = min(1.0, RNG.normal(0.985, 0.015))
        if month[:4] == "2022" and m <= 4:                     # 2022 supply disruption
            f = min(f, RNG.normal(0.82, 0.03))
        if sku.startswith("ONCO") and month[:4] == "2023" and 7 <= m <= 9:
            f = min(f, RNG.normal(0.88, 0.02))                   # oncology capacity squeeze
        if sku == "VACC-001" and m in (12, 1):
            f = min(f, RNG.normal(0.92, 0.02))                   # winter vaccine peak
        return max(0.6, f)
    # forecast: planned supply (allocation) — constrained where capacity is tight
    if sku == "VACC-001" and m in (12, 1, 2):
        return 0.90
    if sku == "ONCO-120" and m in (1, 2, 3):
        return 0.94
    return 1.0


def build_region(region: str, display: str, mult: float, bias_c: float, bias_s: float) -> pd.DataFrame:
    ms = months()
    rows = []
    for sku, name, base, drug_cost, price, freight in PRODUCTS:
        plant = OVERRIDE.get((sku, region), SOURCE[sku])
        lane = f"{SHORT[plant]} → {display}"
        unit_freight = round(freight * LANE_FACTOR[plant][region], 2)
        sku_rows, actuals = [], []
        for i, month in enumerate(ms):
            history = i < HISTORY_MONTHS
            baseline = max(0.0, demand(base * mult, sku, i, month) * RNG.normal(1, 0.04))
            team = max(0.0, baseline * RNG.normal(bias_c, bias_s))
            if history:
                dem = int(round(max(0.0, ((baseline + team) / 2) * RNG.normal(1, 0.06))))
                sup = int(round(dem * fill_rate(sku, month, True)))
                actual = sup                          # usage = what was actually supplied
                actuals.append(actual)
            else:
                dem = int(round(team))
                sup = int(round(dem * fill_rate(sku, month, False)))
                actual = None
            sku_rows.append({
                "Region": region, "SKU": sku, "Product": name, "Month": month,
                "Statistical_Baseline": int(round(baseline)), "Team_Forecast": int(round(team)),
                "Actual": actual, "Demand_Units": dem, "Supply_Units": sup,
                "Supply_Source": relabel(PLANTS[plant]), "Supply_Lane": relabel(lane),
                "Unit_Drug_Cost": drug_cost, "Unit_Commute_Cost": unit_freight,
                "Unit_Price": price})
        mx, mn, av = max(actuals), min(actuals), int(round(sum(actuals) / len(actuals)))
        for r in sku_rows:
            r.update(Max_Usage_5Y=mx, Min_Usage_5Y=mn, Avg_Usage_5Y=av)
        rows.extend(sku_rows)
    return pd.DataFrame(rows)


def format_sheet(path: Path) -> None:
    """Make an input sheet readable: sized columns, styled header row, frozen
    header, filters, and currency format on the per-unit cost/price columns."""
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = load_workbook(path)
    ws = wb.active
    fill, font = PatternFill("solid", fgColor="1F3864"), Font(color="FFFFFF", bold=True)
    for c in ws[1]:
        c.fill, c.font = fill, font
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22
    for i, col in enumerate(ws.iter_cols(min_row=1, max_row=min(ws.max_row, 400)), 1):
        width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 3, 10), 44)
        if str(col[0].value).startswith("Unit_"):
            for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                row[0].number_format = '"$"#,##0.00'
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(path)


def main() -> None:
    out = (Path(sys.argv[1]) if len(sys.argv) > 1
           else Path(__file__).resolve().parent.parent / "data" / "input")
    out.mkdir(parents=True, exist_ok=True)
    for region, display, mult, bc, bs in REGIONS:
        df = build_region(region, display, mult, bc, bs)
        p = out / f"region_{region}.xlsx"
        df.to_excel(p, index=False, sheet_name="Forecast")
        format_sheet(p)
        print(f"  wrote {p.name}: {len(df)} rows x {len(df.columns)} cols, "
              f"{df['Month'].min()}..{df['Month'].max()}")


if __name__ == "__main__":
    main()
