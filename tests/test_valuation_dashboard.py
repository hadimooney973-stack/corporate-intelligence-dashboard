"""End-to-end valuation scenarios on an isolated SQLite database with mock prices."""

import json
from datetime import date
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pandas as pd
import pytest
import requests
from sqlalchemy import update
from streamlit.delta_generator import DeltaGenerator
from streamlit.testing.v1 import AppTest

from corporate_intelligence.data.market import DOWNLOAD, MarketDataError, fetch_caps
from corporate_intelligence.database.schema import initialize, market_caps
from corporate_intelligence.database.store import delete_company, save
from corporate_intelligence.database.valuation import annual_shares, replace_caps, snapshot

APP = Path(__file__).resolve().parents[1] / "app.py"
CIK = "0000000001"
END = date(2023, 12, 31)
CAPS = {"AAA": 2_000_000_000, "BBB": 1_000_000_000, "CCC": 3_000_000_000}


def filing(number: int, symbol: str) -> pd.DataFrame:
    """Build synthetic annual statements in dollars."""
    values = {
        "revenue": ("Revenues", 1000),
        "operating_income": ("OperatingIncomeLoss", 200),
        "net_income": ("NetIncomeLoss", 100),
        "cash": ("CashAndCashEquivalentsAtCarryingValue", 50),
        "debt": ("DebtCurrentAndNoncurrent", 150),
        "equity": ("StockholdersEquity", 500),
    }
    return pd.DataFrame(
        [
            dict(
                cik=str(number).zfill(10),
                company=symbol.split(",")[0],
                tickers=symbol,
                facts_url="facts",
                sic="3571",
                industry="Computers",
                period="annual",
                start=None if key in ("cash", "debt", "equity") else "2023-01-01",
                end="2023-12-31",
                fy=2023,
                fp="FY",
                unit="USD",
                form="10-K",
                accession="annual",
                source_url="https://www.sec.gov/",
                filed="2024-02-01",
                source_report_end="2023-12-31",
                tag=tag,
                metric=key,
                value=amount * 1_000_000,
                diluted_shares=10_000_000,
            )
            for key, (tag, amount) in values.items()
        ]
    )


@pytest.fixture
def issuers(tmp_path, monkeypatch):
    """Give one issuer multiple share classes to test deduplication by CIK."""
    path = tmp_path / "valuations.sqlite"
    monkeypatch.setenv("FINANCIAL_DB", str(path))
    engine = initialize(path)
    for i, symbol in enumerate(["AAA", "BBB,BBX", "CCC"], 1):
        save(engine, filing(i, symbol))
    yield engine
    engine.dispose()


def test_share_amendment_and_conflicts(issuers):
    data = filing(1, "AAA")
    save(issuers, data)
    with pytest.raises(ValueError, match="Conflicting"):
        save(issuers, data.assign(diluted_shares=42))
    assert annual_shares(issuers, CIK, END)[0] == 10_000_000
    assert annual_shares(issuers, CIK, date(2024, 12, 31)) is None
    save(
        issuers,
        data.assign(
            diluted_shares=11_000_000,
            accession="amended",
            form="10-K/A",
            filed="2024-03-01",
            source_url="amended",
        ),
    )
    save(issuers, data)
    assert annual_shares(issuers, CIK, END) == (11_000_000, "amended")
    delete_company(issuers, CIK)
    assert annual_shares(issuers, CIK, END) is None


def test_snapshot_rejects_ambiguity_and_preserves_prior_on_failure(issuers):
    assert replace_caps(issuers, CAPS, DOWNLOAD) == 3
    initial = snapshot(issuers)
    assert initial[CIK]["usd"] == CAPS["AAA"]
    with pytest.raises(ValueError):
        replace_caps(issuers, {"ZZZ": 5}, DOWNLOAD)
    assert snapshot(issuers) == initial
    assert replace_caps(issuers, dict(CAPS, BBX=123), DOWNLOAD) == 2
    assert "0000000002" not in snapshot(issuers)


def test_provider_parse_and_timeout(monkeypatch):
    response = Mock(content=b"Symbol,marketcap\naaa,42\nB,1\nB,2\nC,-1\nD,0\nE,\nF,NaN")
    get = Mock(side_effect=[response, Mock(content=b"<html>login</html>"), requests.Timeout()])
    monkeypatch.setattr(requests, "get", get)
    assert fetch_caps() == {"AAA": 42}
    assert get.call_args.kwargs["timeout"] == (5, 20)
    for _ in range(2):
        with pytest.raises(MarketDataError):
            fetch_caps()


def valuation_page() -> AppTest:
    """Open valuation from quarterly mode to check that annual data stays independent."""
    a = AppTest.from_file(APP, default_timeout=12).run()
    a.segmented_control[0].set_value("Quarterly").run()
    a.radio[0].set_value("Valuation").run()
    assert not a.exception and not a.error
    return a


def test_adjust_rates_reset_and_change_peers(issuers):
    replace_caps(issuers, CAPS, DOWNLOAD)
    a = valuation_page()
    assert len(a.multiselect[0].value) == 2
    assert a.dataframe[1].value.loc["P/E", "Per share"] == "$200.00"
    assert len(a.get("plotly_chart")) == 3
    baseline = a.metric[2].value
    grid = json.loads(a.get("plotly_chart")[1].proto.spec)["data"][0]
    assert grid["text"][2][2] == baseline
    assert grid["z"][2][2] > grid["z"][3][2]
    a.number_input[3].set_value(11.0).run()
    assert a.metric[2].value != baseline
    a.number_input[4].set_value(11.0).run()
    assert "below WACC" in a.warning[0].value
    assert not a.metric and a.dataframe[0].value.loc["P/E", "Per share"] == "$200.00"
    a.button[0].click().run()
    assert a.metric[2].value == baseline
    a.multiselect[0].set_value([]).run()
    assert not a.exception and not a.error
    assert a.dataframe[1].value.loc["P/E", "Implied equity"] == "—"
    assert len(a.get("plotly_chart")) == 2


def test_manual_caps_and_refresh_failure(issuers, monkeypatch):
    a = valuation_page()
    assert a.dataframe[1].value.loc["P/S", "Median"] == "—"
    widgets = {v.label: v for v in a.number_input}
    widgets["BBB cap ($M)"].set_value(1000.0)
    widgets["CCC cap ($M)"].set_value(2000.0)
    a.run()
    assert a.dataframe[1].value.loc["P/S", "Median"] == "1.50×"
    assert not snapshot(issuers)
    monkeypatch.setattr(requests, "get", Mock(side_effect=requests.Timeout()))
    a.button[1].click().run()
    assert "refresh failed" in a.warning[0].value
    assert a.dataframe[1].value.loc["P/S", "Median"] == "1.50×"


def test_outdated_prices_are_unavailable(issuers):
    replace_caps(issuers, CAPS, DOWNLOAD)
    with issuers.begin() as db:
        db.execute(update(market_caps).values(retrieved="2024-01-01T00:00:00+00:00"))
    a = valuation_page()
    assert a.warning and a.dataframe[1].value.loc["P/E", "Valid peers"] == 0
    assert a.metric and not a.exception


def test_export_reconciles_after_dilution_override(issuers, monkeypatch):
    """Verify the ZIP delivered to the browser uses the same inputs as both views."""
    replace_caps(issuers, CAPS, DOWNLOAD)
    downloads = {}

    def capture(_self, label, data, *args, **kwargs):
        downloads[label] = data

    monkeypatch.setattr(DeltaGenerator, "download_button", capture)
    a = valuation_page()
    shares = next(field for field in a.number_input if field.label == "Diluted shares (M)")
    shares.set_value(20.0).run()
    assert a.dataframe[1].value.loc["P/E", "Per share"] == "$100.00"
    with ZipFile(BytesIO(downloads["Export ZIP"])) as archive:
        files = {name: pd.read_csv(archive.open(name)) for name in archive.namelist()}
    assumptions = files["assumptions.csv"].iloc[0]
    assert assumptions.shares == 20_000_000 and assumptions.reported_shares == 10_000_000
    assert len(files["forecast.csv"]) == 5
    assert set(files["filing_lines.csv"].kind) == {"annual"}
    assert files["implied_values.csv"].per_share.tolist() == [100, 100, 100]
    value = files["dcf.csv"].iloc[0]
    assert value.per_share == pytest.approx(files["sensitivity_per_share.csv"].iloc[2, 3])
    assert value.equity == pytest.approx(value.enterprise - 100_000_000)
    assert a.metric[2].value == f"${value.per_share:,.2f}"
    assert annual_shares(issuers, CIK, END)[0] == 10_000_000
