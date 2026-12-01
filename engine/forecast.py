"""
Forecast agent
==============
Turns the normalised regional rows into a single consensus demand plan and
measures forecast quality.

Outputs:
  * consensus   - SKU x Month table: baseline vs consensus (sum of team numbers)
                  for the forecast horizon, with the manual adjustment %.
  * fva         - Forecast Value Added: on completed (history) months, did the
                  teams' manual overrides beat the statistical baseline?
                  FVA% > 0 means the manual process added value.
  * explanations- plain-language notes for the largest manual adjustments.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import config as C
from .utils import safe_div


@dataclass
class ForecastResult:
    consensus: pd.DataFrame = field(default_factory=pd.DataFrame)
    regional_detail: pd.DataFrame = field(default_factory=pd.DataFrame)
    fva: pd.DataFrame = field(default_factory=pd.DataFrame)
    explanations: pd.DataFrame = field(default_factory=pd.DataFrame)
    notes: list[str] = field(default_factory=list)


def _mape(actual: pd.Series, forecast: pd.Series) -> float:
    """Mean absolute percentage error, ignoring zero-actual rows."""
    a = actual.to_numpy(dtype=float)
    f = forecast.to_numpy(dtype=float)
    mask = a > 0
    if not mask.any():
        return float("nan")
    return float(np.mean(np.abs(a[mask] - f[mask]) / a[mask]))


def run(intake_data: pd.DataFrame) -> ForecastResult:
    result = ForecastResult()
    if intake_data is None or intake_data.empty:
        result.notes.append("Forecast agent: no data to process.")
        return result

    df = intake_data.copy()
    future = df[df["Horizon"] == "Forecast"]
    history = df[df["Horizon"] == "History"]

    # ---- Consensus demand plan (forecast horizon) ------------------------- #
    consensus = (
        future.groupby(["SKU", "Product", "Month"], as_index=False)
        .agg(
            Baseline_Units=("Statistical_Baseline", "sum"),
            Consensus_Units=("Team_Forecast", "sum"),
            Regions=("Region", "nunique"),
        )
        .sort_values(["SKU", "Month"])
    )
    consensus["Adjustment_Units"] = consensus["Consensus_Units"] - consensus["Baseline_Units"]
    consensus["Adjustment_Pct"] = consensus.apply(
        lambda r: safe_div(r["Adjustment_Units"], r["Baseline_Units"]), axis=1
    )
    result.consensus = consensus

    # ---- Regional detail (tidy, for drill-down) --------------------------- #
    regional = future[
        ["Region", "SKU", "Product", "Month", "Statistical_Baseline", "Team_Forecast"]
    ].copy()
    regional["Adjustment_Units"] = (
        regional["Team_Forecast"] - regional["Statistical_Baseline"]
    )
    regional["Adjustment_Pct"] = regional.apply(
        lambda r: safe_div(r["Adjustment_Units"], r["Statistical_Baseline"]), axis=1
    )
    result.regional_detail = regional.sort_values(["SKU", "Region", "Month"])

    # ---- FVA on completed months ----------------------------------------- #
    if not history.empty and history["Actual"].notna().any():
        hist = history.dropna(subset=["Actual"])
        fva_rows = []
        for (region, sku, product), g in hist.groupby(["Region", "SKU", "Product"]):
            base_mape = _mape(g["Actual"], g["Statistical_Baseline"])
            team_mape = _mape(g["Actual"], g["Team_Forecast"])
            fva = base_mape - team_mape  # positive => team reduced error
            fva_rows.append(
                {
                    "Region": region,
                    "SKU": sku,
                    "Product": product,
                    "Baseline_MAPE": base_mape,
                    "Team_MAPE": team_mape,
                    "FVA_Pct": fva,
                    "Verdict": _verdict(fva),
                }
            )
        fva_df = pd.DataFrame(fva_rows).sort_values("FVA_Pct")
        result.fva = fva_df

        added = int((fva_df["FVA_Pct"] > 0).sum())
        hurt = int((fva_df["FVA_Pct"] < 0).sum())
        result.notes.append(
            f"FVA: on {len(fva_df)} region/SKU series, manual overrides added value "
            f"in {added} and hurt accuracy in {hurt}."
        )
    else:
        result.notes.append("FVA: no completed-month actuals available to score.")

    # ---- Explanations for the biggest manual adjustments ------------------ #
    # Flag both net consensus swings and the largest single-region overrides,
    # since regional moves often net out at the consensus level.
    expl_rows: list[dict] = []

    cons_big = consensus[consensus["Adjustment_Pct"].abs() >= C.LARGE_ADJUSTMENT_PCT]
    for _, r in cons_big.iterrows():
        expl_rows.append(_explain("Consensus (all regions)", r["SKU"], r["Product"],
                                  r["Month"], r["Baseline_Units"], r["Consensus_Units"],
                                  r["Adjustment_Pct"]))

    reg = result.regional_detail
    reg_big = reg[(reg["Adjustment_Pct"].abs() >= C.LARGE_ADJUSTMENT_PCT)
                  & (reg["Statistical_Baseline"] >= 25)]
    # keep the most material (by unit impact) to avoid a wall of small SKUs
    reg_big = reg_big.reindex(
        reg_big["Adjustment_Units"].abs().sort_values(ascending=False).index
    ).head(15)
    for _, r in reg_big.iterrows():
        expl_rows.append(_explain(r["Region"], r["SKU"], r["Product"], r["Month"],
                                  r["Statistical_Baseline"], r["Team_Forecast"],
                                  r["Adjustment_Pct"]))

    if expl_rows:
        result.explanations = (
            pd.DataFrame(expl_rows)
            .sort_values("Adjustment_Pct", key=lambda s: s.abs(), ascending=False)
            .reset_index(drop=True)
        )

    total_units = int(consensus["Consensus_Units"].sum())
    result.notes.insert(
        0,
        f"Consensus plan built: {consensus['SKU'].nunique()} SKUs x "
        f"{consensus['Month'].nunique()} months, {total_units:,} total units; "
        f"{len(expl_rows)} line(s) flagged for large manual adjustment.",
    )
    return result


def _explain(scope, sku, product, month, baseline, forecast, pct) -> dict:
    direction = "above" if pct > 0 else "below"
    delta = int(round(forecast - baseline))
    return {
        "Scope": scope,
        "SKU": sku,
        "Product": product,
        "Month": month,
        "Baseline_Units": int(round(baseline)),
        "Forecast_Units": int(round(forecast)),
        "Adjustment_Pct": pct,
        "Explanation": (
            f"Set {abs(pct):.0%} {direction} the statistical baseline "
            f"({delta:+,} units). Review the demand driver before approval."
        ),
    }


def _verdict(fva: float) -> str:
    if np.isnan(fva):
        return "n/a"
    if fva > 0.01:
        return "Added value"
    if fva < -0.01:
        return "Hurt accuracy"
    return "Neutral"
