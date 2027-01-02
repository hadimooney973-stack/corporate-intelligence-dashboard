"""Dashboard interaction and Plotly checks using isolated SQLite fixtures."""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from corporate_intelligence.database.schema import initialize
from corporate_intelligence.database.store import save
from corporate_intelligence.ui.dashboard import PAGES

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    """Two companies with distinct quarterly, annual and cumulative observations."""
    path = tmp_path / "test.sqlite3"
    monkeypatch.setenv("FINANCIAL_DB", str(path))
    engine = initialize(path)
    for cik, ticker, name in [("0000000001", "AAA", "First"), ("0000000002", "BBB", "Second")]:
        rows = []
        for kind, start, end, fy, fp, revenue in [
            ("annual", "2023-01-01", "2023-12-31", 2023, "FY", 100),
            ("annual", "2024-01-01", "2024-12-31", 2024, "FY", 125),
            ("quarterly", "2024-04-01", "2024-06-30", 2024, "Q2", 40),
            ("ytd", "2024-01-01", "2024-06-30", 2024, "Q2", 75),
        ]:
            if ticker == "BBB" and kind != "annual":
                continue
            for metric, tag, amount in [
                ("revenue", "Revenues", revenue),
                ("net_income", "NetIncomeLoss", 25),
            ]:
                if ticker == "BBB" and metric == "net_income":
                    continue
                rows.append(
                    dict(
                        cik=cik,
                        tickers=ticker,
                        company=name,
                        facts_url="facts",
                        period=kind,
                        start=start,
                        end=end,
                        fy=fy,
                        fp=fp,
                        metric=metric,
                        tag=tag,
                        value=amount * 1000000 * int(cik),
                        unit="USD",
                        form="10-K" if fp == "FY" else "10-Q",
                        filed=end,
                        source_report_end=end,
                        accession=end,
                        source_url="https://www.sec.gov/",
                    )
                )
        save(engine, pd.DataFrame(rows))
    engine.dispose()
    return AppTest.from_file(APP, default_timeout=12).run()


def traces(app, index=0):
    """Read the actual Plotly specification delivered to Streamlit."""
    return json.loads(app.get("plotly_chart")[index].proto.spec)["data"]


def test_chart_and_date_range(dashboard):
    a = dashboard
    assert not a.exception and not a.error
    assert traces(a)[0]["y"] == [100000000, 125000000]
    assert traces(a, 1)[0]["y"] == [0.25, 0.2]
    assert a.dataframe[0].value.loc["Operating income", "FY 2024"] == "—"
    assert len(a.get("download_button")) == 1
    a.date_input[0].set_value((date(2024, 1, 1), date(2024, 12, 31))).run()
    assert traces(a)[0]["x"] == ["FY 2024"]
    assert traces(a)[0]["y"] == [125000000]
    assert len(a.dataframe[1].value) == 1
    a.date_input[0].set_value((date(2024, 1, 1), date(2024, 4, 1))).run()
    assert a.warning and not a.get("plotly_chart")


def test_quarter_and_company_switch(dashboard):
    a = dashboard
    a.segmented_control[0].set_value("Quarterly").run()
    assert traces(a)[0]["y"] == [40000000]
    assert traces(a)[0]["x"] == ["Q2 FY2024"]
    a.selectbox[0].select("BBB · Second").run()
    assert a.info and not a.get("plotly_chart")
    a.segmented_control[0].set_value("Annual").run()
    assert traces(a)[0]["y"] == [200000000, 250000000]
    assert a.dataframe[0].value.loc["Net income", "FY 2024"] == "—"
    assert not a.exception


@pytest.mark.parametrize("text", ["UNKNOWN", "aaa", "Second"])
def test_search(dashboard, text):
    # AppTest's selectbox.set_value only accepts existing choices.
    a = AppTest.from_file(APP)
    a.session_state["issuer"] = text
    a.run()
    assert not a.exception
    if text == "UNKNOWN":
        assert a.warning and not a.get("plotly_chart")
    else:
        assert traces(a)[0]["y"][-1] == (125000000 if text == "aaa" else 250000000)


def test_all_views(dashboard):
    for page in PAGES:
        a = dashboard.radio[0].set_value(page).run()
        assert not a.exception and not a.error
        if page == "Forecasting":
            assert a.info and not a.get("plotly_chart")
            continue
        assert len(a.dataframe) == 2
        if page == "Financial Ratios":
            assert a.dataframe[0].value.loc["Revenue growth YoY", "FY 2024"] == "25.00%"


def test_uninitialized(tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCIAL_DB", str(tmp_path / "missing.sqlite"))
    a = AppTest.from_file(APP).run()
    assert a.info and not a.exception and not a.dataframe
