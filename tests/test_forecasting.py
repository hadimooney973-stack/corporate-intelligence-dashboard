"""Forecast arithmetic, annual data boundaries and dashboard controls."""

import json
from math import sqrt
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from corporate_intelligence.database.dashboard import observations
from corporate_intelligence.database.schema import initialize
from corporate_intelligence.database.store import save
from corporate_intelligence.forecasting.trend import annual_inputs, forecast

DATA = pd.Series([1, 2, 3, 4, 6], index=range(2020, 2025))


def test_line_intervals_and_scores():
    """Slope 1.2, intercept 0.8, SSE 0.4 and three residual degrees of freedom."""
    r = forecast(DATA)
    assert r.future.estimate.tolist() == pytest.approx([6.8, 8, 9.2])
    first = r.future.loc[2025]
    assert first.mean_low == pytest.approx(6.8 - 3.182446 * sqrt(0.4 / 3 * 1.1))
    assert first.prediction_high == pytest.approx(6.8 + 3.182446 * sqrt(0.4 / 3 * 2.1))
    assert r.tests.predicted.tolist() == pytest.approx([4, 5])
    assert r.scores() == pytest.approx({"MAE": 0.5, "RMSE": sqrt(0.5), "Prior-year MAE": 1.5})
    narrow = forecast(DATA, confidence=80)
    assert first.mean_low < narrow.future.mean_low.iloc[0]
    assert first.prediction_high - first.estimate < r.future.prediction_high.iloc[-1] - 9.2


def test_holdouts_never_in_training():
    changed = DATA.copy()
    changed.iloc[-1] = -500
    pd.testing.assert_series_equal(
        forecast(DATA).tests.predicted, forecast(changed).tests.predicted
    )
    assert forecast(changed).future.estimate.iloc[0] < 0
    assert forecast(DATA * 0).future.eq(0).all().all()


@pytest.mark.parametrize(
    "bad",
    [
        DATA.iloc[:4],
        DATA.mask(DATA == 3),
        DATA.mask(DATA == 6),
        DATA.set_axis([2019, 2021, 2022, 2023, 2024]),
        DATA.replace(4, float("inf")),
    ],
)
def test_no_imputation(bad):
    with pytest.raises(ValueError, match="consecutive"):
        forecast(bad)


@pytest.fixture
def financials(tmp_path, monkeypatch):
    """Annual USD amounts with uneven growth and independently derived FCF."""
    path = tmp_path / "forecast.sqlite"
    monkeypatch.setenv("FINANCIAL_DB", str(path))
    engine = initialize(path)
    rows = []
    for year, value in DATA.items():
        end = f"{year}-12-31"
        for metric, tag, amount in [
            ("revenue", "Revenues", value * 10),
            ("net_income", "NetIncomeLoss", value - 3),
            ("operating_cash_flow", "NetCashProvidedByUsedInOperatingActivities", value + 2),
            ("capital_expenditures", "PaymentsToAcquirePropertyPlantAndEquipment", 2),
        ]:
            rows.append(
                dict(
                    cik="0000000001",
                    company="Example",
                    tickers="AAA",
                    facts_url="facts",
                    period="annual",
                    start=f"{year}-01-01",
                    end=end,
                    fy=year,
                    fp="FY",
                    unit="USD",
                    form="10-K",
                    accession=end,
                    source_url="https://www.sec.gov/",
                    filed=end,
                    source_report_end=end,
                    tag=tag,
                    metric=metric,
                    value=amount * 1000000,
                )
            )
    save(engine, pd.DataFrame(rows))
    raw = observations(engine, "0000000001", "annual")
    engine.dispose()
    return raw


def test_calendar_and_missing_cash_flow(financials):
    raw = financials
    assert annual_inputs(raw).free_cash_flow.tolist() == (DATA * 1e6).tolist()
    partial = raw[~((raw.fy == 2024) & (raw.metric == "capital_expenditures"))]
    assert pd.isna(annual_inputs(partial).free_cash_flow.iloc[-1])
    assert annual_inputs(raw[raw.fy != 2022]).index.tolist() == [2023, 2024]
    with pytest.raises(ValueError):
        annual_inputs(raw.assign(kind=raw.fy.map(lambda y: "quarterly" if y == 2022 else "annual")))


def test_dashboard_forecast_and_intervals(financials):
    a = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py", default_timeout=15).run()
    a.radio[0].set_value("Forecasting").run()
    assert not a.exception and not a.error
    assert [m.value for m in a.metric] == ["$68.00M", "$3.80M", "$6.80M"]
    a.segmented_control[0].set_value("free_cash_flow").run()
    chart = json.loads(a.get("plotly_chart")[0].proto.spec)["data"]
    assert chart[-1]["y"] == pytest.approx([6800000, 8000000, 9200000])
    assert chart[-2]["y"] == (DATA * 1e6).tolist()
    assert a.dataframe[1].value.loc["Free cash flow", "MAE"] == 0.5
    original = a.dataframe[0].value.iloc[0]["Mean high"]
    a.selectbox[1].select(1).run()
    a.selectbox[2].select(80).run()
    assert not a.exception and len(a.dataframe[0].value) == 1
    assert a.dataframe[0].value.iloc[0]["Mean high"] < original
    assert len(a.get("download_button")) == 1
