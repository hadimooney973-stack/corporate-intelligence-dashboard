"""Independent numerical and boundary checks for all fourteen financial measures."""

from dataclasses import replace
from datetime import date

import pytest

from corporate_intelligence.analytics.financial import Period, calculate


def annual(year: int, **values: float) -> Period:
    """Create a calendar-year test observation."""
    return Period("1", "annual", year, "FY", date(year, 1, 1), date(year, 12, 31), values)


def test_all_measures():
    history = [annual(2022, revenue=100), annual(2023, revenue=110, equity=40, assets=140)]
    current = annual(
        2024,
        revenue=121,
        gross_profit=60.5,
        operating_income=24.2,
        net_income=12.1,
        interest_expense=2,
        income_tax=5.9,
        depreciation_amortization=4,
        current_assets=60,
        current_liabilities=30,
        cash=12,
        short_term_investments=3,
        receivables=9,
        equity=60,
        assets=260,
        debt=45,
        capital_expenditures=10,
        operating_cash_flow=36.3,
    )
    assert calculate(current, history) == pytest.approx(
        dict(
            revenue_growth_yoy=0.1,
            revenue_cagr=0.1,
            gross_profit_margin=0.5,
            operating_profit_margin=0.2,
            net_profit_margin=0.1,
            ebitda=24,
            current_ratio=2,
            quick_ratio=0.8,
            debt_to_equity=0.75,
            return_on_equity=0.242,
            return_on_assets=0.0605,
            free_cash_flow=26.3,
            interest_coverage=10,
            operating_cash_flow_margin=0.3,
        )
    )


def test_missing_and_zero():
    assert set(calculate(annual(2024)).values()) == {None}
    result = calculate(
        annual(
            2024,
            revenue=0,
            net_income=0,
            interest_expense=0,
            income_tax=0,
            operating_cash_flow=0,
            capital_expenditures=0,
            current_assets=1,
            current_liabilities=0,
            assets=0,
            equity=0,
            debt=1,
        ),
        [annual(2023, revenue=0, assets=1, equity=1)],
    )
    assert result.pop("free_cash_flow") == 0
    assert set(result.values()) == {None}


def test_losses_and_negative_equity():
    current = annual(
        2024,
        revenue=100,
        net_income=-10,
        assets=100,
        equity=-1,
        debt=20,
        interest_expense=2,
        income_tax=-2,
        capital_expenditures=20,
        operating_cash_flow=5,
    )
    result = calculate(current, [annual(2023, revenue=-1, assets=100, equity=20)])
    assert result["net_profit_margin"] == result["return_on_assets"] == -0.1
    assert result["return_on_equity"] is result["debt_to_equity"] is None
    assert result["interest_coverage"] == -5
    assert result["free_cash_flow"] == -15
    assert result["revenue_cagr"] is result["revenue_growth_yoy"] is None


def test_nulls_and_incomplete_components():
    result = calculate(
        annual(
            2024,
            short_term_investments=float("nan"),
            cash=5,
            receivables=3,
            current_liabilities=2,
            capital_expenditures=-1,
            operating_cash_flow=5,
            current_debt=4,
            equity=5,
            interest_expense=2,
            net_income=5,
        )
    )
    for key in ["quick_ratio", "free_cash_flow", "debt_to_equity", "ebitda", "interest_coverage"]:
        assert result[key] is None


def test_calendar_gaps_and_zero_revenue():
    result = calculate(annual(2024, revenue=0), [annual(2023, revenue=10)])
    assert result["revenue_cagr"] == result["revenue_growth_yoy"] == -1
    gap = calculate(annual(2024, revenue=30, net_income=2), [annual(2022, revenue=10, equity=5)])
    assert gap["revenue_cagr"] is gap["revenue_growth_yoy"] is gap["return_on_equity"] is None


def test_quarterly_uses_same_quarter_for_growth_and_previous_for_returns():
    current = Period(
        "1",
        "quarterly",
        2024,
        "Q2",
        date(2024, 4, 1),
        date(2024, 6, 30),
        dict(revenue=150, net_income=10, assets=120),
    )
    earlier = replace(
        current,
        fy=2023,
        start=date(2023, 4, 1),
        end=date(2023, 6, 30),
        values=dict(revenue=100, assets=500),
    )
    q1 = replace(
        current,
        fp="Q1",
        start=date(2024, 1, 1),
        end=date(2024, 3, 31),
        values=dict(revenue=125, assets=80),
    )
    result = calculate(current, [earlier, q1])
    assert result["revenue_growth_yoy"] == 0.5
    assert result["return_on_assets"] == 0.1
    assert result["revenue_cagr"] is None
    for invalid in ([annual(2023)], [replace(q1, cik="2")], [q1, q1], [current]):
        with pytest.raises(ValueError):
            calculate(current, invalid)
    with pytest.raises(ValueError):
        calculate(replace(current, kind="ytd", start=date(2024, 1, 1)))
    with pytest.raises(ValueError):
        replace(current, start=date(2024, 1, 1))
    with pytest.raises(ValueError):
        replace(current, kind="annual", fp="FY")
