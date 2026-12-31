"""Calculate financial metrics from comparable, issuer-specific USD periods."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from math import isfinite


@dataclass(frozen=True)
class Period:
    """One issuer's fiscal period, including flows and closing balances."""

    cik: str
    kind: str
    fy: int
    fp: str
    start: date | None
    end: date
    values: Mapping[str, int | float | None]

    def __post_init__(self) -> None:
        limits = {
            "annual": {"FY": (350, 380)},
            "quarterly": {q: (75, 105) for q in ("Q1", "Q2", "Q3", "Q4")},
            "ytd": {"Q2": (165, 200), "Q3": (250, 295)},
        }
        bounds = limits.get(self.kind, {}).get(self.fp)
        if not bounds:
            raise ValueError("Inconsistent fiscal period label")
        if self.start is not None:
            days = (self.end - self.start).days + 1
            if not bounds[0] <= days <= bounds[1]:
                raise ValueError("Inconsistent period duration")

    def get(self, name: str) -> float | None:
        """Treat absent and nonfinite observations as unavailable."""
        n = self.values.get(name)
        return n if n is not None and isfinite(n) else None


def _adjacent(earlier: Period, later: Period) -> bool:
    if not later.start or (later.start - earlier.end).days != 1:
        return False
    if later.kind == "annual":
        return earlier.fy + 1 == later.fy
    return 4 * (later.fy - earlier.fy) + int(later.fp[1]) - int(earlier.fp[1]) == 1


def _ratio(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b is not None and b > 0 else None


def _total(*terms: float | None) -> float | None:
    return None if None in terms else sum(t for t in terms if t is not None)


def calculate(current: Period, history: Sequence[Period] = ()) -> dict[str, float | None]:
    """Return fractional rates, multiples and USD. History must precede this period."""
    if current.kind == "ytd":
        raise ValueError("Cumulative flows cannot be analyzed as standalone periods")
    prior = {}
    for p in history:
        if (p.cik, p.kind) != (current.cik, current.kind) or p.end >= current.end:
            raise ValueError("Expected earlier periods of the same issuer and frequency")
        key = (p.fy, p.fp)
        if key in prior or key == (current.fy, current.fp):
            raise ValueError("Duplicate fiscal period")
        prior[key] = p
    ordered = sorted(history, key=lambda p: p.end)
    previous = ordered[-1] if ordered and _adjacent(ordered[-1], current) else None
    last = prior.get((current.fy - 1, current.fp))
    get = current.get
    revenue = get("revenue")
    growth = cagr = None
    if (
        last
        and last.start
        and current.start
        and (current.kind != "annual" or _adjacent(last, current))
        and 350 <= (current.end - last.end).days <= 380
        and (350 <= (current.start - last.start).days <= 380)
    ):
        factor = _ratio(revenue, last.get("revenue"))
        if factor is not None and factor >= 0:
            growth = factor - 1
    if current.kind == "annual":
        first = current
        for p in reversed(ordered):
            if not _adjacent(p, first) or not p.start:
                break
            first = p
        if first is not current:
            factor = _ratio(revenue, first.get("revenue"))
            if factor is not None and factor >= 0:
                cagr = factor ** (1 / (current.fy - first.fy)) - 1

    def average(name: str) -> float | None:
        opening = previous.get(name) if previous else None
        closing = get(name)
        if opening is None or closing is None or min(opening, closing) <= 0:
            return None
        return (opening + closing) / 2

    income = get("net_income")
    interest = get("interest_expense")
    ebit = (
        _total(income, get("income_tax"), interest)
        if interest is not None and interest >= 0
        else None
    )
    quick = _total(get("cash"), get("short_term_investments"), get("receivables"))
    debt = get("debt")
    if debt is None:
        debt = _total(get("current_debt"), get("long_term_debt_noncurrent"))
    capex = get("capital_expenditures")
    cashflow = get("operating_cash_flow")
    return {
        "revenue_growth_yoy": growth,
        "revenue_cagr": cagr,
        "gross_profit_margin": _ratio(get("gross_profit"), revenue),
        "operating_profit_margin": _ratio(get("operating_income"), revenue),
        "net_profit_margin": _ratio(income, revenue),
        "ebitda": _total(ebit, get("depreciation_amortization")),
        "current_ratio": _ratio(get("current_assets"), get("current_liabilities")),
        "quick_ratio": _ratio(quick, get("current_liabilities")),
        "debt_to_equity": _ratio(debt, get("equity")),
        "return_on_equity": _ratio(income, average("equity")),
        "return_on_assets": _ratio(income, average("assets")),
        "free_cash_flow": cashflow - capex
        if cashflow is not None and capex is not None and capex >= 0
        else None,
        "interest_coverage": _ratio(ebit, interest),
        "operating_cash_flow_margin": _ratio(cashflow, revenue),
    }
