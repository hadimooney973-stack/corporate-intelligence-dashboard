"""Replay two SEC Company Concept observations using the Company Facts unit schema."""

from unittest.mock import Mock

import pytest

from corporate_intelligence.data.edgar import statements

TAG = "RevenueFromContractWithCustomerExcludingAssessedTax"


@pytest.mark.parametrize(
    "cik,fact,millions",
    [
        (
            320193,
            {
                "start": "2023-10-01",
                "end": "2024-09-28",
                "val": 391035000000,
                "accn": "0000320193-24-000123",
                "fy": 2024,
                "fp": "FY",
                "form": "10-K",
                "filed": "2024-11-01",
            },
            391035,
        ),
        (
            1652044,
            {
                "start": "2024-01-01",
                "end": "2024-12-31",
                "val": 350018000000,
                "accn": "0001652044-25-000014",
                "fy": 2024,
                "fp": "FY",
                "form": "10-K",
                "filed": "2025-02-05",
                "frame": "CY2024",
            },
            350018,
        ),
    ],
)
def test_filed_revenue(cik: int, fact: dict, millions: int) -> None:
    """Compare normalized SEC facts with independently transcribed 10-K amounts."""
    reports = {"form": ["10-K"], "reportDate": [fact["end"]], "accessionNumber": [fact["accn"]]}
    data = {TAG: {"units": {"USD": [fact]}}}
    client = Mock(
        get=Mock(
            side_effect=[
                {"cik": cik, "filings": {"recent": reports}},
                {"cik": cik, "facts": {"us-gaap": data}},
            ]
        )
    )
    row = statements(cik, client).iloc[0]
    assert row.metric == "revenue"
    assert row.value == millions * 1_000_000
    assert row.period == "annual"
