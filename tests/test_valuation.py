"""Independent DCF examples, sensitivity behavior and comparable-company coverage."""

from dataclasses import replace

import pandas as pd
import pytest

from corporate_intelligence.analytics.valuation import (
    Assumptions,
    dcf,
    debt_input,
    relative,
    sensitivity,
)

BASE = Assumptions(
    revenue=1000,
    margin=0.1,
    target_margin=0.2,
    growth=0.1,
    tax=0.2,
    reinvestment=0.25,
    wacc=0.1,
    terminal_growth=0.02,
    terminal_roic=0.1,
    years=2,
    net_debt=100,
    shares=10,
)


def test_two_year_dcf_reconciles():
    """Hand-worked example with 15% and 20% EBIT margins and 20% stable reinvestment."""
    v = dcf(BASE)
    assert [r.revenue for r in v.forecast] == pytest.approx([1100, 1210])
    assert [r.operating_income for r in v.forecast] == pytest.approx([165, 242])
    assert [r.nopat for r in v.forecast] == pytest.approx([132, 193.6])
    assert [r.reinvestment for r in v.forecast] == pytest.approx([33, 48.4])
    assert [r.fcff for r in v.forecast] == pytest.approx([99, 145.2])
    assert [r.present_value for r in v.forecast] == pytest.approx([90, 120])
    assert v.terminal_fcff == pytest.approx(157.9776)
    assert v.terminal_value == pytest.approx(1974.72)
    assert v.pv_terminal == pytest.approx(1632)
    assert v.enterprise == pytest.approx(1842)
    assert v.equity == pytest.approx(1742)
    assert v.per_share == pytest.approx(174.2)


@pytest.mark.parametrize("years", [1, 5, 15])
def test_flat_perpetuity_is_independent_of_horizon(years):
    a = replace(
        BASE,
        years=years,
        margin=0.2,
        growth=0,
        tax=0.25,
        reinvestment=0,
        terminal_growth=0,
        net_debt=-100,
    )
    # A constant $150 per year at 10% is worth $1,500, plus $100 in net cash.
    assert dcf(a).per_share == pytest.approx(160)


@pytest.mark.parametrize(
    "change",
    [
        {"wacc": 0.02},
        {"wacc": 0},
        {"terminal_growth": -0.01},
        {"terminal_roic": 0.02},
        {"shares": 0},
        {"growth": -1},
        {"target_margin": 0},
        {"tax": 1},
        {"reinvestment": -1},
        {"years": 0},
        {"years": 2.5},
        {"years": 16},
        {"revenue": 0},
        {"margin": float("nan")},
        {"net_debt": float("inf")},
    ],
)
def test_invalid_assumptions(change):
    with pytest.raises(ValueError):
        dcf(replace(BASE, **change))


def test_losses_missing_bridge_and_insolvency():
    first = dcf(replace(BASE, margin=-0.4)).forecast[0]
    assert first.nopat == pytest.approx(-110)
    assert first.reinvestment == 0
    assert first.fcff == first.nopat
    partial = dcf(replace(BASE, net_debt=None))
    assert partial.enterprise == pytest.approx(1842)
    assert partial.equity is partial.per_share is None
    equity_only = dcf(replace(BASE, shares=None))
    assert equity_only.equity == pytest.approx(1742) and equity_only.per_share is None
    insolvent = dcf(replace(BASE, net_debt=2000))
    assert insolvent.equity < 0 and insolvent.per_share is None


def test_sensitivity_revalues_each_cell_and_skips_invalid_perpetuities():
    grid = sensitivity(BASE, "per_share")
    assert grid.shape == (5, 5)
    assert grid.at[0.10, 0.02] == pytest.approx(174.2)
    assert grid[0.02].is_monotonic_decreasing
    edge = sensitivity(replace(BASE, wacc=0.015, terminal_growth=0.005), "enterprise")
    assert pd.isna(edge.at[0.005, 0.005]) and pd.isna(edge.at[0.015, -0.005])
    assert edge.at[0.025, 0] > 0
    assert sensitivity(replace(BASE, net_debt=10_000), "per_share").isna().all().all()


def test_gross_debt_priority_and_no_double_counting():
    inputs = dict(
        long_term_debt=80,
        long_term_debt_current=10,
        long_term_debt_noncurrent=70,
        commercial_paper=5,
        short_term_borrowings=8,
    )
    assert debt_input(inputs)[0] == 88
    assert debt_input(dict(inputs, current_debt=25))[0] == 95
    assert debt_input(dict(inputs, debt=0))[0] == 0
    assert debt_input(dict(inputs, short_term_borrowings=10))[0] is None
    assert debt_input({"long_term_debt_noncurrent": 70})[0] is None


def test_peer_eligibility_median_and_target_multiple():
    financials = {
        "target": dict(net_income=10, revenue=100, equity=-5),
        "B": dict(net_income=10, revenue=100, equity=50),
        "C": dict(net_income=20, revenue=150, equity=100),
        "D": dict(net_income=-2, revenue=0),
        "E": dict(net_income=1, revenue=1, equity=1),
    }
    caps = {"target": 250, "B": 100, "C": 300, "D": 100, "E": None}
    peers, results = relative(financials, caps, "target", 5)
    assert "target" not in peers.index
    assert peers.loc[["D", "E"]].isna().all().all()
    assert results.loc["P/E"].to_dict() == pytest.approx(
        dict(
            observed=25,
            difference=-0.5,
            peers=2,
            multiple=12.5,
            base=10,
            equity=125,
            low=100,
            high=150,
            per_share=25,
        )
    )
    assert results.at["P/S", "equity"] == 150
    assert results.at["P/B", "multiple"] == 2.5
    assert pd.isna(results.at["P/B", "equity"])
    _, sparse = relative(financials, {"B": 100, "D": 100}, "target", None)
    assert sparse.at["P/E", "peers"] == 1 and sparse.multiple.isna().all()
    _, unpriced = relative(financials, {"B": 100, "C": 300}, "target", None)
    assert unpriced.at["P/S", "equity"] == 150
    assert unpriced[["per_share", "observed", "difference"]].isna().all().all()
