"""Offline SEC transport and fiscal-period regression tests."""

from unittest.mock import Mock

import pytest
import requests

from corporate_intelligence.data import sec_client
from corporate_intelligence.data.edgar import resolve_cik, statements
from corporate_intelligence.data.sec_client import SECClient, SECError

PATH = "files/company_tickers.json"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Use an isolated cache and a synthetic identity."""
    monkeypatch.setattr(sec_client, "_next_request", 0)
    return SECClient("Test Suite test@example.org", tmp_path)


def response(status=200, data=None):
    """Make a Requests-like response."""
    return Mock(status_code=status, headers={}, json=Mock(return_value=data))


def test_contact_required(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(ValueError):
        SECClient()


def test_identity_and_cache(client, monkeypatch):
    get = Mock(return_value=response(200, {"0": {"ticker": "AAPL", "cik_str": 320193}}))
    monkeypatch.setattr(requests, "get", get)
    for name in ["aapl", 320193, "CIK0000320193", "AAPL"]:
        assert resolve_cik(client, name) == "0000320193"
    with pytest.raises(ValueError, match="Unknown"):
        resolve_cik(client, "ZZZZZZ")
    get.assert_called_once_with(
        "https://www.sec.gov/" + PATH,
        headers=client.headers,
        timeout=(5, 45),
        allow_redirects=False,
    )
    client.ttl = 0
    resolve_cik(client, "AAPL")
    assert get.call_count == 2


@pytest.mark.parametrize("name", ["", "$BAD", "../abc", 0, "12345678901"])
def test_invalid(client, name):
    with pytest.raises(ValueError):
        resolve_cik(client, name)


def test_throttle_and_retry(client, monkeypatch):
    limited = response(429)
    limited.headers = {"Retry-After": "7"}
    get = Mock(
        side_effect=[limited, response(503), response(200, {"ok": 1}), response(200, {"ok": 1})]
    )
    clock = Mock(monotonic=Mock(return_value=100), time=Mock(return_value=100))
    monkeypatch.setattr(sec_client, "time", clock)
    monkeypatch.setattr(requests, "get", get)
    client.get(PATH)
    client.get("submissions/CIK0000320193.json")
    assert clock.sleep.call_args_list[0].args == (7,)
    assert clock.sleep.call_args_list[-1].args == (0.25,)


@pytest.mark.parametrize(
    "failure,count",
    [
        (requests.Timeout(), 4),
        (requests.ConnectionError(), 4),
        (response(429), 4),
        (response(403), 1),
        (response(404), 1),
    ],
)
def test_network_failure(client, monkeypatch, failure, count):
    get = Mock(side_effect=[failure] * 4)
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(sec_client, "_pace", Mock())
    with pytest.raises(SECError):
        client.get(PATH)
    assert get.call_count == count
    assert not (client.cache / PATH).exists()


def fixture_client(tags):
    """Model two fiscal periods and a partial amendment."""
    reports = {
        "form": ["10-K", "10-K/A", "10-Q"],
        "reportDate": ["2024-06-30"] * 2 + ["2024-12-31"],
        "accessionNumber": ["a", "b", "c"],
    }
    facts = {tag: {"units": {"USD": items}} for tag, items in tags.items()}
    return Mock(
        get=Mock(
            side_effect=[
                {"cik": 1, "filings": {"recent": reports}},
                {"cik": 1, "facts": {"us-gaap": facts}},
            ]
        )
    )


ANNUAL = dict(
    form="10-K",
    accn="a",
    fy=2024,
    fp="FY",
    filed="2024-08-01",
    start="2023-07-01",
    end="2024-06-30",
    val=12,
)
QUARTER = dict(
    form="10-Q",
    accn="c",
    fy=2025,
    fp="Q2",
    filed="2025-01-31",
    start="2024-10-01",
    end="2024-12-31",
    val=3,
)


def test_partial_amendment_and_comparatives():
    amended = dict(ANNUAL, form="10-K/A", accn="b", filed="2024-09-01", val=13)
    client = fixture_client(
        {
            "SalesRevenueNet": [ANNUAL, ANNUAL, amended],
            "NetIncomeLoss": [ANNUAL, dict(ANNUAL, end="2023-06-30", start="2022-07-01")],
            "GrossProfit": [dict(ANNUAL, val=None)],
        }
    )
    result = statements(1, client).set_index("metric")
    assert result.value.to_dict() == {"revenue": 13, "net_income": 12}
    assert result.loc["revenue", "accession"] == "b"
    assert result.loc["revenue", "filed"] == "2024-09-01"
    assert result.loc["net_income", "accession"] == "a"


def test_fiscal_quarter_and_missing():
    client = fixture_client(
        {
            "Revenues": [QUARTER, dict(QUARTER, start="2024-07-01", val=7)],
            "Assets": [dict(QUARTER, start=None, val=0)],
            "GrossProfit": [QUARTER, dict(QUARTER, val=4)],
        }
    )
    frame = statements(1, client)
    assert frame.value.tolist() == [0, 3, 7]
    assert frame.period.tolist() == ["quarterly", "quarterly", "ytd"]
    assert frame.fy.unique().tolist() == [2025]
    assert frame.source_url.str.endswith("c-index.html").all()


def test_missing_facts():
    with pytest.raises(SECError, match="No supported"):
        statements(1, fixture_client({}))


def test_archive_five_year_cutoff_and_53_weeks():
    """Retrieve older submissions and keep five annual filings plus the current quarter."""
    annual = [
        dict(
            ANNUAL,
            start=f"{year - 1}-07-01",
            end=f"{year}-06-30",
            fy=year,
            accn=str(year),
            filed=f"{year}-08-01",
        )
        for year in range(2019, 2025)
    ]
    annual[-1]["start"] = "2023-06-26"
    archive = {
        "form": ["10-K"] * 6,
        "reportDate": [f["end"] for f in annual],
        "accessionNumber": [f["accn"] for f in annual],
    }
    history = {
        "recent": {"form": ["10-Q"], "reportDate": [QUARTER["end"]], "accessionNumber": ["c"]},
        "files": [{"name": "CIK0000000001-submissions-001.json", "filingTo": "2024-08-01"}],
    }
    tags = {"Revenues": {"units": {"USD": [*annual, QUARTER]}}}
    client = Mock(
        get=Mock(
            side_effect=[
                {"cik": 1, "filings": history},
                {"cik": 1, "facts": {"us-gaap": tags}},
                archive,
            ]
        )
    )
    frame = statements(1, client)
    assert frame.fy.tolist() == list(range(2020, 2026))
    assert frame.period.tolist() == ["annual"] * 5 + ["quarterly"]


@pytest.mark.parametrize(
    "ticker,cik",
    [("AAPL", 320193), ("MSFT", 789019), ("GOOGL", 1652044), ("AMZN", 1018724), ("NVDA", 1045810)],
)
def test_mocked_issuer_export(ticker, cik, client, monkeypatch):
    """Exercise all requested mappings with synthetic data through the HTTP boundary."""
    flows = [
        "Revenues",
        "NetIncomeLoss",
        "OperatingIncomeLoss",
        "GrossProfit",
        "OperatingExpenses",
        "NetCashProvidedByUsedInOperatingActivities",
        "PaymentsToAcquirePropertyPlantAndEquipment",
    ]
    balances = [
        "Assets",
        "Liabilities",
        "StockholdersEquity",
        "DebtCurrentAndNoncurrent",
        "CashAndCashEquivalentsAtCarryingValue",
    ]
    tags = {
        tag: {"units": {"USD": [ANNUAL if tag in flows else dict(ANNUAL, start=None)]}}
        for tag in flows + balances
    }
    block = {"form": ["10-K"], "reportDate": [ANNUAL["end"]], "accessionNumber": ["a"]}
    get = Mock(
        side_effect=[
            response(data={"0": {"ticker": ticker, "cik_str": cik}}),
            response(
                data={"cik": str(cik).zfill(10), "filings": {"recent": block}, "tickers": [ticker]}
            ),
            response(data={"cik": cik, "facts": {"us-gaap": tags}}),
        ]
    )
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(sec_client, "_pace", Mock())
    frame = statements(ticker, client)
    assert set(frame.metric) == {
        "revenue",
        "net_income",
        "operating_income",
        "gross_profit",
        "operating_expenses",
        "assets",
        "liabilities",
        "equity",
        "debt",
        "operating_cash_flow",
        "capital_expenditures",
        "cash",
    }
    assert set(frame.cik) == {str(cik).zfill(10)}
    assert get.call_args.args[0] == f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"


def test_local_identity(tmp_path, monkeypatch):
    """Read the ignored file locally and prioritize explicit environment settings."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    config = tmp_path / ".env"
    config.write_text('SEC_USER_AGENT="Your Name contact@example.com"')
    with pytest.raises(ValueError):
        SECClient()
    config.write_text('SEC_USER_AGENT="Test User test@example.org"')
    assert SECClient().headers["User-Agent"] == "Test User test@example.org"
    monkeypatch.setenv("SEC_USER_AGENT", "Other User other@example.org")
    assert SECClient().headers["User-Agent"] == "Other User other@example.org"


def test_comparative_only_fills_exact_gap():
    """Preserve historical labels and prefer original records over later comparisons."""
    later = dict(ANNUAL, accn="later", filed="2025-08-01", fy=2025, val=18)
    reports = {
        "form": ["10-K", "10-K"],
        "reportDate": ["2024-06-30", "2025-06-30"],
        "accessionNumber": ["a", "later"],
    }
    tags = {
        "NetIncomeLoss": {"units": {"USD": [ANNUAL, later]}},
        "PaymentsToAcquireProductiveAssets": {"units": {"USD": [later]}},
        "GrossProfit": {"units": {"USD": [dict(later, start="2023-07-02")]}},
    }
    client = Mock(
        get=Mock(
            side_effect=[
                {"cik": 1, "filings": {"recent": reports}},
                {"cik": 1, "facts": {"us-gaap": tags}},
            ]
        )
    )
    result = statements(1, client).set_index("metric")
    assert result.value.to_dict() == {"net_income": 12, "capital_expenditures": 18}
    capex = result.loc["capital_expenditures"]
    assert capex.fy == 2024 and capex.comparative
    assert capex.accession == "later" and capex.source_report_end == "2025-06-30"


def test_quarter_label_from_enclosing_annual_filing():
    """Keep the reported year even when a later annual report resolves its ambiguity."""
    annual = dict(ANNUAL, fy=2025, start="2024-07-01", end="2025-06-30", filed="2025-08-01")
    quarter = dict(QUARTER, fy=2024)
    reports = {
        "form": ["10-K", "10-Q"],
        "reportDate": [annual["end"], quarter["end"]],
        "accessionNumber": ["a", "c"],
    }
    tags = {"NetIncomeLoss": {"units": {"USD": [annual, quarter]}}}
    client = Mock(
        get=Mock(
            side_effect=[
                {"cik": 1, "filings": {"recent": reports}},
                {"cik": 1, "facts": {"us-gaap": tags}},
            ]
        )
    )
    result = statements(1, client).iloc[0]
    assert result.fy == 2025 and result.source_fy == 2024 and result.fp == "Q2"


@pytest.mark.parametrize(
    "end,start,fy,fp,expected",
    [
        ("2023-09-30", "2023-07-01", 2024, "FY", (2024, "Q1")),
        ("2023-12-31", "2023-10-01", 2024, "FY", (2024, "Q2")),
        ("2024-09-30", "2024-07-01", 2024, "Q1", (2025, "Q1")),
    ],
)
def test_interim_label_corrections(end, start, fy, fp, expected):
    """Cover the mislabeled Dell and Oracle interim period patterns."""
    interim = dict(QUARTER, start=start, end=end, fy=fy, fp=fp)
    reports = {
        "form": ["10-K", "10-Q"],
        "reportDate": [ANNUAL["end"], end],
        "accessionNumber": ["a", "c"],
    }
    tags = {"NetIncomeLoss": {"units": {"USD": [ANNUAL, interim]}}}
    client = Mock(
        get=Mock(
            side_effect=[
                {"cik": 1, "filings": {"recent": reports}},
                {"cik": 1, "facts": {"us-gaap": tags}},
            ]
        )
    )
    row = statements(1, client).query("period=='quarterly'").iloc[0]
    assert (row.fy, row.fp) == expected
    assert row.source_fy == fy


def test_diluted_share_disclosures():
    """Annual share units must agree and match the primary filing period."""
    from corporate_intelligence.data.edgar import _annual_shares

    reports = {"a": ("10-K", ANNUAL["end"]), "c": ("10-Q", QUARTER["end"])}
    items = [
        ANNUAL,
        ANNUAL,
        QUARTER,
        dict(ANNUAL, start="2024-04-01", val=25),
        dict(ANNUAL, start="2022-07-01", end="2023-06-30", val=16),
    ]
    facts = {"WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": items}}}
    assert _annual_shares(facts, reports) == {"a": 12}
    items.append(dict(ANNUAL, val=44))
    assert _annual_shares(facts, reports) == {}
