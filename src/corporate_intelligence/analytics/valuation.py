"""Annual unlevered DCF and equity multiples. All amounts are USD and rates are fractions."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import isfinite
from statistics import median

import pandas as pd


@dataclass(frozen=True)
class Assumptions:
    """Scenario inputs, independent of the market-cap snapshot."""

    revenue: float
    margin: float
    target_margin: float
    growth: float
    tax: float
    reinvestment: float
    wacc: float
    terminal_growth: float
    terminal_roic: float
    years: int
    net_debt: float | None = None
    shares: float | None = None

    def validate(self) -> None:
        """Require viable cash flows and a finite perpetuity."""
        if not all(isfinite(v) for v in vars(self).values() if v is not None):
            raise ValueError("Use finite inputs.")
        if type(self.years) is not int or not 1 <= self.years <= 15:
            raise ValueError("Use a forecast horizon from 1 to 15 years.")
        if self.revenue <= 0 or not -1 < self.growth <= 1:
            raise ValueError("Use positive revenue and annual growth above −100% and up to 100%.")
        if not 0 < self.target_margin <= 1:
            raise ValueError(
                "Set a positive target margin to model profitable terminal operations."
            )
        if not 0 <= self.tax < 1 or not 0 <= self.reinvestment <= 1:
            raise ValueError("Tax must be below 100% and reinvestment between 0% and 100%.")
        if self.shares is not None and self.shares <= 0:
            raise ValueError("Share count must be positive or left blank.")
        if not 0 <= self.terminal_growth < self.wacc:
            raise ValueError("Terminal growth must be nonnegative and below WACC.")
        if self.terminal_growth >= self.terminal_roic:
            raise ValueError("Terminal ROIC must exceed terminal growth for positive cash flow.")


@dataclass(frozen=True)
class Projection:
    """One explicit forecast year and its discounted contribution."""

    year: int
    revenue: float
    margin: float
    operating_income: float
    nopat: float
    reinvestment: float
    fcff: float
    present_value: float


@dataclass(frozen=True)
class Valuation:
    """Value at the end of the base fiscal year."""

    forecast: tuple[Projection, ...]
    terminal_fcff: float
    terminal_value: float
    pv_terminal: float
    enterprise: float
    equity: float | None
    per_share: float | None


def dcf(a: Assumptions) -> Valuation:
    """Grow sales, fade margins linearly, and discount year-end FCFF and a growing perpetuity."""
    a.validate()
    rows = []
    for year in range(1, a.years + 1):
        revenue = a.revenue * (1 + a.growth) ** year
        margin = a.margin + (a.target_margin - a.margin) * year / a.years
        income = revenue * margin
        nopat = income - max(0, income) * a.tax
        investment = max(0, nopat) * a.reinvestment
        cash = nopat - investment
        rows.append(
            Projection(
                year, revenue, margin, income, nopat, investment, cash, cash / (1 + a.wacc) ** year
            )
        )
    # Stable reinvestment must support g at the assumed incremental return on capital.
    g = a.terminal_growth
    terminal_cash = rows[-1].nopat * (1 + g) * (1 - g / a.terminal_roic)
    terminal = terminal_cash / (a.wacc - g)
    discounted = terminal / (1 + a.wacc) ** a.years
    enterprise = sum(row.present_value for row in rows) + discounted
    equity = enterprise - a.net_debt if a.net_debt is not None else None
    price = equity / a.shares if equity is not None and equity >= 0 and a.shares else None
    return Valuation(tuple(rows), terminal_cash, terminal, discounted, enterprise, equity, price)


def sensitivity(a: Assumptions, measure: str) -> pd.DataFrame:
    """Recompute a centered WACC × terminal-growth grid. Invalid scenarios are blank."""
    if measure not in {"per_share", "equity", "enterprise"}:
        raise ValueError("Unknown sensitivity measure")
    a.validate()
    rates = [round(a.wacc + i * 0.01, 10) for i in range(-2, 3)]
    growth = [round(a.terminal_growth + i * 0.005, 10) for i in range(-2, 3)]
    grid = pd.DataFrame(index=rates, columns=growth, dtype=float)
    for wacc in rates:
        for g in growth:
            if 0 <= g < min(wacc, a.terminal_roic):
                value = dcf(replace(a, wacc=wacc, terminal_growth=g))
                grid.at[wacc, g] = getattr(value, measure)
    return grid


def debt_input(values: Mapping[str, float]) -> tuple[float | None, str]:
    """Identify an editable gross debt starting point without double-counting components."""

    def available(key: str) -> bool:
        amount = values.get(key)
        return amount is not None and isfinite(amount) and amount >= 0

    if available("debt"):
        return values["debt"], "Reported total debt"
    if available("current_debt") and available("long_term_debt_noncurrent"):
        total = values["current_debt"] + values["long_term_debt_noncurrent"]
        return total, "Current + noncurrent debt"
    if available("long_term_debt"):
        total = values["long_term_debt"]
    elif available("long_term_debt_current") and available("long_term_debt_noncurrent"):
        total = values["long_term_debt_current"] + values["long_term_debt_noncurrent"]
    else:
        return None, "No complete debt input. Enter a gross debt assumption for equity value."
    for tag in ("short_term_borrowings", "commercial_paper"):
        if available(tag):
            # Some issuers tag the same current maturity as short-term borrowing.
            if values[tag] > 0 and (
                values[tag] == values.get("long_term_debt_current")
                or (
                    available("long_term_debt_noncurrent")
                    and total - values["long_term_debt_noncurrent"] == values[tag]
                )
            ):
                return None, "Possible debt overlap. Check the filing and enter gross debt."
            return total + values[tag], "Proxy: long-term debt + " + tag.replace("_", " ")
    return total, "Proxy: long-term debt only. Verify any additional borrowings."


BASES = {"P/E": "net_income", "P/S": "revenue", "P/B": "equity"}


def relative(
    fundamentals: Mapping[str, Mapping[str, float]],
    caps: Mapping[str, float | None],
    focus: str,
    shares: float | None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply equal-weight peer medians to the target. Each CIK contributes at most once."""

    def positive(x: float | None) -> bool:
        return x is not None and isfinite(x) and x > 0

    target = fundamentals[focus]
    multiples = pd.DataFrame(
        index=[c for c in fundamentals if c != focus], columns=list(BASES), dtype=float
    )
    for cik in multiples.index:
        cap = caps.get(cik)
        for method, key in BASES.items():
            denominator = fundamentals[cik].get(key)
            if positive(cap) and positive(denominator):
                multiples.at[cik, method] = cap / denominator
    results = []
    target_cap = caps.get(focus)
    for method, key in BASES.items():
        valid = multiples[method].dropna()
        multiple = median(valid) if len(valid) >= 2 else None
        base = target.get(key)
        equity = multiple * base if multiple is not None and positive(base) else None
        price = equity / shares if equity is not None and positive(shares) else None
        observed = target_cap / base if positive(target_cap) and positive(base) else None
        difference = (
            equity / target_cap - 1 if equity is not None and positive(target_cap) else None
        )
        results.append(
            dict(
                method=method,
                observed=observed,
                difference=difference,
                peers=len(valid),
                multiple=multiple,
                base=base,
                equity=equity,
                low=valid.min() * base if equity is not None else None,
                high=valid.max() * base if equity is not None else None,
                per_share=price,
            )
        )
    return multiples, pd.DataFrame(results).set_index("method")
