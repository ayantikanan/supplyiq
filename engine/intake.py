"""
Intake agent
============
Reads the 5-6 regional forecast sheets, validates them, normalises headers to
the canonical schema, and stacks everything into one tidy long DataFrame.

Returns an `IntakeResult` carrying the clean data plus a data-quality issue log
(errors block a region's rows; warnings are kept but flagged).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from . import config as C
from .utils import parse_month


@dataclass
class IntakeResult:
    data: pd.DataFrame                       # normalised long table
    issues: list[dict] = field(default_factory=list)
    files_loaded: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cost_reference: pd.DataFrame = field(default_factory=pd.DataFrame)  # per-SKU cost/price from the sheets
    usage_summary: pd.DataFrame = field(default_factory=pd.DataFrame)   # per-SKU 5-year usage stats
    usage_by_year: pd.DataFrame = field(default_factory=pd.DataFrame)   # per-SKU yearly actual usage

    def add_issue(self, source: str, severity: str, message: str) -> None:
        self.issues.append({"Source": source, "Severity": severity, "Message": message})


def _normalise_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename = {}
    for col in df.columns:
        key = str(col).strip().lower().replace(" ", "_")
        rename[col] = C.COLUMN_ALIASES.get(key, str(col).strip())
    return df.rename(columns=rename)


def _validate_month(value) -> bool:
    try:
        parse_month(value)
        return True
    except Exception:
        return False


def run(input_dir: Path | None = None) -> IntakeResult:
    input_dir = input_dir or C.INPUT_DIR
    files = sorted(input_dir.glob("region_*.xlsx")) + sorted(input_dir.glob("*.xlsx"))
    # de-duplicate while preserving order
    seen, ordered = set(), []
    for f in files:
        if f.name not in seen:
            seen.add(f.name)
            ordered.append(f)

    result = IntakeResult(data=pd.DataFrame())
    frames: list[pd.DataFrame] = []

    if not ordered:
        result.add_issue(str(input_dir), "ERROR", "No regional forecast files found.")
        return result

    for path in ordered:
        try:
            raw = pd.read_excel(path)
        except Exception as exc:  # pragma: no cover - defensive
            result.add_issue(path.name, "ERROR", f"Could not read file: {exc}")
            continue

        df = _normalise_columns(raw)

        # Core identity columns are mandatory; for the forecast number we accept
        # EITHER a statistical baseline OR a team/final forecast (or both). This
        # lets real sheets with a single forecast column flow through.
        core = ["Region", "SKU", "Product", "Month"]
        missing_core = [c for c in core if c not in df.columns]
        has_baseline = "Statistical_Baseline" in df.columns
        has_team = "Team_Forecast" in df.columns
        if missing_core or not (has_baseline or has_team):
            need = list(missing_core)
            if not (has_baseline or has_team):
                need.append("a forecast column (Statistical_Baseline or Team_Forecast)")
            result.add_issue(
                path.name, "ERROR",
                f"Missing required column(s): {', '.join(need)} — file skipped.",
            )
            continue

        # Fill in whichever forecast column is absent from the one present.
        if not has_baseline:
            df["Statistical_Baseline"] = df["Team_Forecast"]
            result.add_issue(
                path.name, "WARNING",
                "No statistical baseline column; using the team/final forecast as the "
                "baseline (adjustment % and FVA will be zero/n-a for this file).",
            )
        if not has_team:
            df["Team_Forecast"] = df["Statistical_Baseline"]
            result.add_issue(
                path.name, "WARNING",
                "No team/final forecast column; using the statistical baseline as the "
                "team number.",
            )

        if "Actual" not in df.columns:
            df["Actual"] = pd.NA

        # Standard forecast sheets may carry per-unit cost/price columns on each
        # row (Unit_COGS, Unit_Commute_Cost, Unit_Price). Keep whichever exist.
        present_cost = [c for c in C.FORECAST_COST_COLUMNS + C.USAGE_COLUMNS
                        + C.DEMAND_SUPPLY_NUMERIC if c in df.columns]
        present_text = [c for c in C.DEMAND_SUPPLY_TEXT if c in df.columns]
        keep = C.REQUIRED_FORECAST_COLUMNS + ["Actual"] + present_cost + present_text
        df = df[keep].copy()
        for c in present_cost:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        for c in present_text:
            df[c] = df[c].where(df[c].isna(), df[c].astype(str).str.strip())
        df["__source_file"] = path.name

        # --- type coercion & validation -----------------------------------
        before = len(df)
        bad_month = ~df["Month"].apply(_validate_month)
        if bad_month.any():
            result.add_issue(
                path.name, "WARNING",
                f"{int(bad_month.sum())} row(s) have an unparseable Month and were dropped.",
            )
            df = df[~bad_month]
        df["Month"] = df["Month"].apply(lambda v: str(v).strip()[:7])

        for num_col in ["Statistical_Baseline", "Team_Forecast", "Actual"]:
            df[num_col] = pd.to_numeric(df[num_col], errors="coerce")

        # negative volumes are invalid -> clip to 0 with a warning
        for num_col in ["Statistical_Baseline", "Team_Forecast"]:
            neg = df[num_col] < 0
            if neg.any():
                result.add_issue(
                    path.name, "WARNING",
                    f"{int(neg.sum())} negative value(s) in {num_col} set to 0.",
                )
                df.loc[neg, num_col] = 0

        # rows with no usable forecast number at all are dropped
        empty = df["Statistical_Baseline"].isna() & df["Team_Forecast"].isna()
        if empty.any():
            result.add_issue(
                path.name, "WARNING",
                f"{int(empty.sum())} row(s) had no forecast values and were dropped.",
            )
            df = df[~empty]
        df["Statistical_Baseline"] = df["Statistical_Baseline"].fillna(0)
        df["Team_Forecast"] = df["Team_Forecast"].fillna(df["Statistical_Baseline"])

        # duplicate (Region, SKU, Month) -> keep last, warn
        dup = df.duplicated(subset=["Region", "SKU", "Month"], keep="last")
        if dup.any():
            result.add_issue(
                path.name, "WARNING",
                f"{int(dup.sum())} duplicate Region/SKU/Month row(s) — last kept.",
            )
            df = df[~dup]

        dropped = before - len(df)
        result.notes.append(
            f"{path.name}: loaded {len(df)} rows"
            + (f" ({dropped} dropped)" if dropped else "")
        )
        result.files_loaded.append(path.name)
        frames.append(df)

    if frames:
        data = pd.concat(frames, ignore_index=True)
        # tag history vs forecast horizon
        data["Horizon"] = data["Month"].apply(
            lambda m: "History" if m < C.AS_OF_MONTH else "Forecast"
        )
        result.data = data

        # Derive a per-SKU cost reference from the cost columns the sheets carry.
        # This lets costing run off the forecast sheets themselves (standard
        # template) even when no separate product master is uploaded.
        present_cost = [c for c in C.FORECAST_COST_COLUMNS if c in data.columns]
        if present_cost:
            # Weight each region's rate by its forecast volume, so lane-specific
            # freight (and any regional cost differences) blend correctly.
            w = data["Team_Forecast"].where(data["Horizon"] == "Forecast", 0).fillna(0)
            recs = []
            for sku, g in data.groupby("SKU"):
                wg = w.loc[g.index]
                rec = {"SKU": sku, "Product": g["Product"].iloc[0]}
                for c in present_cost:
                    v = g[c]
                    m = v.notna() & (wg > 0)
                    rec[c] = (float((v[m] * wg[m]).sum() / wg[m].sum()) if m.any()
                              else float(v.mean()))
                recs.append(rec)
            ref = pd.DataFrame(recs)
            for c in present_cost:
                ref[c] = ref[c].round(2)
            result.cost_reference = ref
            result.notes.append(
                f"Cost reference derived from sheet columns {present_cost} for "
                f"{len(ref)} SKU(s)."
            )

        # 5-year usage summary per SKU (network total across regions). Prefer the
        # actual monthly history; fall back to the sheet's usage columns.
        hist = data[(data["Horizon"] == "History") & data["Actual"].notna()]
        if not hist.empty:
            monthly = (hist.groupby(["SKU", "Product", "Month"], as_index=False)["Actual"]
                       .sum())
            us = (monthly.groupby(["SKU", "Product"], as_index=False)
                  .agg(Max_Usage_5Y=("Actual", "max"), Min_Usage_5Y=("Actual", "min"),
                       Avg_Usage_5Y=("Actual", "mean"), Months_Of_History=("Month", "nunique"),
                       Total_Usage_5Y=("Actual", "sum")))
            peak = monthly.loc[monthly.groupby("SKU")["Actual"].idxmax(), ["SKU", "Month"]]
            low = monthly.loc[monthly.groupby("SKU")["Actual"].idxmin(), ["SKU", "Month"]]
            us = (us.merge(peak.rename(columns={"Month": "Peak_Month"}), on="SKU")
                    .merge(low.rename(columns={"Month": "Low_Month"}), on="SKU"))
            for c in ("Max_Usage_5Y", "Min_Usage_5Y", "Avg_Usage_5Y", "Total_Usage_5Y"):
                us[c] = us[c].round(0).astype(int)
            result.usage_summary = us

            monthly["Year"] = monthly["Month"].str[:4]
            yearly = (monthly.groupby(["SKU", "Product", "Year"], as_index=False)["Actual"]
                      .sum().rename(columns={"Actual": "Usage_Units"}))
            yearly["Usage_Units"] = yearly["Usage_Units"].round(0).astype(int)
            result.usage_by_year = yearly
            result.notes.append(
                f"Usage history: {us['Months_Of_History'].max()} months "
                f"({monthly['Year'].nunique()} years) summarised for {len(us)} SKU(s).")

    n_regions = result.data["Region"].nunique() if not result.data.empty else 0
    result.notes.insert(
        0,
        f"Intake complete: {len(result.files_loaded)} file(s), "
        f"{n_regions} region(s), {len(result.data)} rows.",
    )
    return result
