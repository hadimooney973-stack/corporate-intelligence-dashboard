"""Compute financial history and issuer-weighted SEC industry benchmarks."""

from datetime import date

import pandas as pd

from .financial import Period, calculate


def build_series(data: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Compute comparisons before display filtering, with full same-frequency history."""
    rows = []
    history = []
    for end, group in data.groupby("end", sort=True):
        r = group.iloc[0]
        starts = group.start.dropna().unique()
        if len(starts) > 1:
            raise ValueError("Multiple start dates in one period")
        values = dict(zip(group.metric, group.amount, strict=True))
        period = Period(
            r.cik, r.kind, int(r.fy), r.fp, starts[0] if len(starts) else None, end, values
        )
        ratios = calculate(period, history)
        history.append(period)
        name = f"FY {period.fy}" if period.kind == "annual" else f"{period.fp} FY{period.fy}"
        rows.append({"end": end, "label": name, **values, **ratios})
    return pd.DataFrame(rows).set_index("end"), list(ratios)


MEASURES = [
    "revenue",
    "net_income",
    "operating_income",
    "gross_profit",
    "assets",
    "liabilities",
    "equity",
    "cash",
    "operating_cash_flow",
    "capital_expenditures",
    "free_cash_flow",
    "ebitda",
    "revenue_growth_yoy",
    "revenue_cagr",
    "gross_profit_margin",
    "operating_profit_margin",
    "net_profit_margin",
    "operating_cash_flow_margin",
    "return_on_assets",
    "return_on_equity",
    "current_ratio",
    "quick_ratio",
    "debt_to_equity",
    "interest_coverage",
]


def align(raw: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Keep one report per issuer and calendar closing interval, preserving fiscal labels."""
    if raw.empty or raw.kind.nunique() != 1 or raw.kind.iloc[0] not in {"annual", "quarterly"}:
        raise ValueError("Select one standalone frequency")
    freq = "Y" if raw.kind.iloc[0] == "annual" else "Q"
    frames = []
    for cik, group in raw.groupby("cik"):
        series, _ = build_series(group)
        series = series.loc[start:end].reset_index()
        series["cik"] = cik
        frames.append(series.dropna(axis=1, how="all") if not series.empty else series.iloc[:0, :0])
    if not any(len(frame) for frame in frames):
        return pd.DataFrame(columns=["window", "cik", "label", "end", *MEASURES])
    result = pd.concat(frames, ignore_index=True)
    result["window"] = pd.to_datetime(result.end).dt.to_period(freq)
    return (
        result.sort_values("end")
        .drop_duplicates(["window", "cik"], keep="last")
        .reindex(columns=["window", "cik", "label", "end", *MEASURES])
    )


def benchmark(
    data: pd.DataFrame, focus: str, industry: set[str]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return per-metric medians and valid counts, excluding the focus from its own cohort."""
    peers = data[data.cik.isin(industry - {focus})]
    if peers.duplicated(["window", "cik"]).any():
        raise ValueError("Multiple observations per peer")
    grouped = peers.astype(dict.fromkeys(MEASURES, "float64")).groupby("window")[MEASURES]
    counts = grouped.count()
    return grouped.median().where(counts >= 2), counts
