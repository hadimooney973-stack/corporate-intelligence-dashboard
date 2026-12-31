"""Opt-in live reconciliation with revenue transcribed from FY2024 Form 10-Ks."""

import os

import pytest

from corporate_intelligence.data.edgar import statements
from corporate_intelligence.data.sec_client import SECClient


@pytest.mark.skipif(os.getenv("SEC_LIVE") != "1", reason="requires SEC_LIVE=1 and SEC_USER_AGENT")
@pytest.mark.parametrize(
    "ticker,cik,end,millions,income",
    [
        ("AAPL", "0000320193", "2024-09-28", 391035, 93736),
        ("MSFT", "0000789019", "2024-06-30", 245122, 88136),
        ("GOOGL", "0001652044", "2024-12-31", 350018, 100118),
        ("AMZN", "0001018724", "2024-12-31", 637959, 59248),
        ("NVDA", "0001045810", "2024-01-28", 60922, 29760),
    ],
)
def test_sec_company(ticker: str, cik: str, end: str, millions: int, income: int) -> None:
    """Check identifiers, five fiscal years, quarterly coverage and reported revenue."""
    frame = statements(ticker, SECClient(), years=10)
    assert set(frame.cik) == {cik}
    assert not frame.duplicated(["metric", "period", "end"]).any()
    revenue = frame[frame.metric == "revenue"]
    annual = revenue[revenue.period == "annual"]
    assert annual.end.nunique() >= 5
    assert revenue[revenue.period == "quarterly"].end.nunique() >= 15
    assert annual.loc[annual.end == end, "value"].item() == millions * 1_000_000
    profits = frame[(frame.metric == "net_income") & (frame.period == "annual")]
    assert profits.loc[profits.end == end, "value"].item() == income * 1_000_000
    year = frame[(frame.period == "annual") & (frame.end == end)].set_index("metric")
    assert {
        "assets",
        "equity",
        "cash",
        "operating_cash_flow",
        "operating_income",
        "capital_expenditures",
        "long_term_debt_noncurrent",
    } <= set(year.index)
    capex = {"AMZN": 82999, "NVDA": 1069}
    if ticker in capex:
        assert year.loc["capital_expenditures", "value"] == capex[ticker] * 1_000_000
