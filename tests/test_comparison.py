"""Verify calendar alignment, peer eligibility and comparison rendering."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from corporate_intelligence.analytics.comparison import align, benchmark
from corporate_intelligence.database.schema import initialize
from corporate_intelligence.database.store import save
from corporate_intelligence.ui.comparison import figures


def sample() -> pd.DataFrame:
    """One primary, two SIC peers, an alternate ticker and an unrelated issuer."""
    rows = []
    for n, (symbol, value) in enumerate(
        [("AAA", 100), ("BBB,BBX", 20), ("CCC", 40), ("DDD", 999)], 1
    ):
        for year in (2023, 2024):
            month = 6 if n == 2 else 12
            end = date(year, month, 30 if month == 6 else 31)
            start = date(year - 1, 7, 1) if month == 6 else date(year, 1, 1)
            for key, tag, amount in [
                ("revenue", "Revenues", value),
                ("net_income", "NetIncomeLoss", -5),
            ]:
                if key == "net_income" and n == 2:
                    continue
                rows.append(
                    dict(
                        cik=str(n).zfill(10),
                        company=symbol.split(",")[0],
                        tickers=symbol,
                        sic="3571" if n < 4 else "7372",
                        industry="Group",
                        facts_url="facts",
                        unit="USD",
                        kind="annual",
                        period="annual",
                        start=start,
                        end=end,
                        fp="FY",
                        fy=year,
                        metric=key,
                        tag=tag,
                        amount=amount,
                        value=amount,
                        accession=str(year),
                        filed=str(end),
                        source_report_end=str(end),
                        source_url="https://www.sec.gov/",
                        form="10-K",
                    )
                )
    return pd.DataFrame(rows)


def test_benchmark_eligibility_and_gaps():
    raw = sample()
    data = align(raw, date(2023, 1, 1), date(2024, 12, 31))
    ids = raw.cik.unique()
    medians, counts = benchmark(data, ids[0], set(ids[:3]))
    assert medians.revenue.tolist() == [30, 30]
    assert counts.net_income.tolist() == [1, 1]
    assert medians.net_income.isna().all()
    assert medians.debt_to_equity.isna().all()
    assert data[data.cik == ids[1]].end.iloc[-1] == date(2024, 6, 30)
    with pytest.raises(ValueError):
        benchmark(pd.concat([data, data]), ids[0], set(ids))
    raw.loc[0, "kind"] = "quarterly"
    with pytest.raises(ValueError):
        align(raw, date.min, date.max)


def test_quarterly_alignment_and_history():
    raw = (
        sample()
        .query("fy==2024")
        .assign(kind="quarterly", fp="Q1", start=date(2024, 10, 1), end=date(2024, 12, 31))
    )
    raw.loc[raw.company == "BBB", ["fp", "start", "end"]] = [
        "Q3",
        date(2024, 7, 1),
        date(2024, 9, 30),
    ]
    data = align(raw, date.min, date.max)
    assert set(data.window.astype(str)) == {"2024Q3", "2024Q4"}
    panel = data.pivot(index="window", columns="cik", values="revenue")
    bar, line = figures(panel, "revenue", panel.index[-1])
    assert list(line.data[0].y) == [None, 100]
    assert len(bar.data) == 3


def test_comparison_controls(tmp_path, monkeypatch):
    path = tmp_path / "compare.sqlite3"
    engine = initialize(path)
    for _, group in sample().groupby("cik"):
        save(engine, group.assign(start=group.start.astype(str), end=group.end.astype(str)))
    engine.dispose()
    monkeypatch.setenv("FINANCIAL_DB", str(path))
    app = AppTest.from_file(
        Path(__file__).resolve().parents[1] / "app.py", default_timeout=12
    ).run()
    app.radio[0].set_value("Peer Comparison").run()
    assert not app.exception and not app.error
    assert len(app.multiselect[0].options) == 3
    assert len(app.multiselect[0].value) == 2
    app.multiselect[0].set_value(["DDD · DDD"]).run()
    app.selectbox(key="compare_metric").set_value("revenue").run()
    assert not app.exception and not app.error
    assert [m.value for m in app.metric] == ["$100.00", "$30.00", "+$70.00"]
    table = app.dataframe[0].value
    assert table.loc["Revenue", "DDD"] == "$999.00"
    assert table.loc["Revenue", "Peers (n)"] == "2"
    app.date_input[0].set_value((date(2024, 8, 1), date(2024, 12, 31))).run()
    assert app.metric[1].value == "—"
    assert app.dataframe[0].value.loc["Revenue", "Peers (n)"] == "1"
