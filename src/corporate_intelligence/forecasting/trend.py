"""Annual financial trends with pointwise uncertainty and expanding-window tests."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import t
from sklearn.linear_model import LinearRegression

from ..analytics.comparison import build_series

TARGETS = ("revenue", "net_income", "free_cash_flow")


@dataclass(frozen=True)
class Forecast:
    """Amounts in USD, indexed by fiscal year."""

    actual: pd.Series
    future: pd.DataFrame
    tests: pd.DataFrame

    def scores(self) -> dict[str, float]:
        """Compare one-step errors with the last observed value on identical years."""
        error = self.tests.predicted - self.tests.actual
        return {
            "MAE": error.abs().mean(),
            "RMSE": np.sqrt((error**2).mean()),
            "Prior-year MAE": (self.tests.prior - self.tests.actual).abs().mean(),
        }


def annual_inputs(raw: pd.DataFrame) -> pd.DataFrame:
    """Keep the newest contiguous fiscal calendar for one issuer, preserving missing facts."""
    if raw.empty or set(raw.kind) != {"annual"} or raw.cik.nunique() != 1:
        raise ValueError("Expected one issuer's annual filings")
    values, _ = build_series(raw)
    years = raw.groupby("end").fy.first().reindex(values.index).astype(int)
    days = pd.to_datetime(values.index).to_series().diff().dt.days.to_numpy()
    breaks = (years.diff() != 1) | (days < 350) | (days > 380)
    values.index = years.to_numpy()
    return values.iloc[np.flatnonzero(breaks)[-1] :].reindex(columns=TARGETS)


def forecast(series: pd.Series, horizon: int = 3, confidence: int = 95) -> Forecast:
    """Fit a fiscal-year trend with Student-t mean and individual prediction intervals."""
    if horizon not in (1, 2, 3, 4, 5) or confidence not in (80, 90, 95):
        raise ValueError("Choose 1–5 years and 80%, 90% or 95% confidence.")
    series = series.astype(float)
    gaps = np.flatnonzero(~np.isfinite(series))
    actual = series.iloc[gaps[-1] + 1 :] if gaps.size else series
    n = len(actual)
    if n < 5 or not np.all(np.diff(actual.index) == 1):
        raise ValueError("Requires five consecutive annual observations through the latest year.")
    x = np.arange(n, dtype=float)
    y = actual.to_numpy()
    # Each test point stays outside the training slice, including preprocessing.
    predictions = [
        LinearRegression().fit(x[:i, None], y[:i]).predict([[i]])[0] for i in range(3, n)
    ]
    tests = pd.DataFrame(
        {"actual": y[3:], "predicted": predictions, "prior": y[2:-1]}, index=actual.index[3:]
    )
    model = LinearRegression().fit(x[:, None], y)
    years = np.arange(n, n + horizon)
    point = model.predict(years[:, None])
    residuals = y - model.predict(x[:, None])
    sigma = np.sqrt(residuals @ residuals / (n - 2))
    leverage = 1 / n + (years - x.mean()) ** 2 / np.sum((x - x.mean()) ** 2)
    scale = t.ppf(0.5 + confidence / 200, n - 2) * sigma
    mean = scale * np.sqrt(leverage)
    prediction = scale * np.sqrt(1 + leverage)
    future = pd.DataFrame(
        dict(
            estimate=point,
            mean_low=point - mean,
            mean_high=point + mean,
            prediction_low=point - prediction,
            prediction_high=point + prediction,
        ),
        index=actual.index[-1] + np.arange(1, horizon + 1),
    )
    return Forecast(actual, future, tests)
