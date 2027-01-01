"""Normalize SEC Company Facts against the issuer's actual filing calendar."""

import logging
import re
from datetime import date

import pandas as pd

from .sec_client import SECClient, SECError

_LOG = logging.getLogger(__name__)
FLOWS = {
    "cost_of_revenue": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
    "research_development": ("ResearchAndDevelopmentExpense",),
    "selling_general_admin": ("SellingGeneralAndAdministrativeExpense",),
    "sales_marketing": ("SellingAndMarketingExpense",),
    "general_admin": ("GeneralAndAdministrativeExpense",),
    "interest_expense": ("InterestExpenseNonoperating", "InterestExpense"),
    "income_tax": ("IncomeTaxExpenseBenefit",),
    "depreciation_amortization": (
        "DepreciationAndAmortization",
        "DepreciationDepletionAndAmortization",
    ),
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "operating_income": ("OperatingIncomeLoss",),
    "gross_profit": ("GrossProfit",),
    "operating_expenses": ("OperatingExpenses",),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capital_expenditures": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsForAdditionsToPropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ),
}
BALANCES = {
    "current_assets": ("AssetsCurrent",),
    "current_liabilities": ("LiabilitiesCurrent",),
    "receivables": ("AccountsReceivableNetCurrent",),
    "short_term_investments": ("MarketableSecuritiesCurrent", "ShortTermInvestments"),
    "assets": ("Assets",),
    "liabilities": ("Liabilities",),
    "equity": (
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",),
    "debt": (
        "DebtAndFinanceLeaseObligations",
        "DebtCurrentAndNoncurrent",
        "DebtAndCapitalLeaseObligations",
    ),
    "long_term_debt": ("LongTermDebt", "LongTermDebtAndFinanceLeaseObligations"),
    "current_debt": ("DebtCurrent",),
    "short_term_borrowings": ("ShortTermBorrowings",),
    "commercial_paper": ("CommercialPaper",),
    "long_term_debt_current": (
        "LongTermDebtCurrent",
        "LongTermDebtAndFinanceLeaseObligationsCurrent",
    ),
    "long_term_debt_noncurrent": (
        "LongTermDebtNoncurrent",
        "LongTermDebtAndFinanceLeaseObligationsNoncurrent",
    ),
}
TAGS = FLOWS | BALANCES
FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A"}


def resolve_cik(client: SECClient, identifier: str | int) -> str:
    """Resolve a ticker or numeric CIK to the SEC's padded string."""
    symbol = str(identifier).strip().upper()
    match = re.fullmatch(r"(?:CIK)?([0-9]{1,10})", symbol)
    if match:
        if not int(match[1]):
            raise ValueError("Invalid CIK")
        return match[1].zfill(10)
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", symbol) or re.fullmatch(r"CIK\d+", symbol):
        raise ValueError("Invalid ticker or CIK")
    for row in client.get("files/company_tickers.json").values():
        if not isinstance(row, dict):
            raise SECError("Malformed SEC ticker directory")
        if row.get("ticker") == symbol:
            number = str(row.get("cik_str"))
            if not re.fullmatch(r"[0-9]{1,10}", number) or not int(number):
                raise SECError("Invalid CIK in SEC ticker directory")
            return number.zfill(10)
    raise ValueError(f"Unknown SEC ticker {symbol}")


def _reports(block: dict) -> dict:
    """Index actual report dates so prior-year comparisons cannot shift fiscal labels."""
    result = {}
    for i, form in enumerate(block["form"]):
        if form in FORMS and block["reportDate"][i]:
            result[block["accessionNumber"][i]] = (form, block["reportDate"][i])
    return result


def _period(metric: str, fact: dict) -> str | None:
    """Distinguish standalone quarters, cumulative periods and 52/53-week years."""
    annual = fact["form"].startswith("10-K")
    if metric in BALANCES:
        if not fact.get("start"):
            return "annual" if annual else "quarterly"
        return None
    if not fact.get("start"):
        return None
    days = (date.fromisoformat(fact["end"]) - date.fromisoformat(fact["start"])).days + 1
    if annual:
        return "annual" if 350 <= days <= 380 else None
    if 75 <= days <= 105:
        return "quarterly"
    if (fact.get("fp") == "Q2" and 165 <= days <= 200) or (
        fact.get("fp") == "Q3" and 250 <= days <= 295
    ):
        return "ytd"
    return None


def _normalized(cik: str, facts: dict, reports: dict) -> list[dict]:
    """Select the latest filed non-null fact per period, retaining its source."""
    selected = {}
    calendar = {}
    for tag in TAGS["net_income"]:
        for item in facts.get(tag, {}).get("units", {}).get("USD", []):
            if (
                item.get("form") == "10-K"
                and reports.get(item.get("accn")) == ("10-K", item.get("end"))
                and item.get("fy")
                and _period("net_income", item) == "annual"
            ):
                calendar[(item["start"], item["end"])] = item["fy"]
    for metric, tags in TAGS.items():
        for priority, tag in enumerate(tags):
            for fact in facts.get(tag, {}).get("units", {}).get("USD", []):
                acc = fact.get("accn")
                if not acc or acc not in reports or fact.get("val") is None:
                    continue
                source_form, source_end = reports[acc]
                if source_form != fact.get("form"):
                    continue
                comparative = source_end != fact.get("end")
                dates = (fact.get("start"), fact.get("end"))
                if comparative and (
                    metric not in FLOWS
                    or source_form != "10-K"
                    or dates not in calendar
                    or source_end <= fact["end"]
                ):
                    continue
                if source_form.startswith("10-Q") and fact.get("fp") == "FY":
                    # A 10-Q can mislabel its interim period as FY. Anchor to a 10-K.
                    spans = [
                        (date.fromisoformat(source_end) - date.fromisoformat(begin)).days + 1
                        for begin, finish in calendar
                        if begin <= source_end <= finish
                    ]
                    if len(spans) == 1:
                        for quarter, lo, hi in [(1, 75, 105), (2, 165, 200), (3, 250, 295)]:
                            if lo <= spans[0] <= hi:
                                fact = dict(fact, fp=f"Q{quarter}")
                period = _period(metric, fact)
                if not period:
                    continue
                key = (fact["end"], period, metric)
                rank = (not comparative, fact["filed"], fact["form"].endswith("/A"), -priority, acc)
                if key in selected:
                    old_rank, old = selected[key]
                    if rank < old_rank:
                        continue
                    if rank == old_rank:
                        if old and (
                            old["value"] != fact["val"] or old["start"] != fact.get("start")
                        ):
                            _LOG.warning("Conflicting %s facts in %s, omitting", metric, acc)
                            selected[key] = (rank, None)
                        continue
                base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}"
                fiscal_year = calendar[dates] if comparative else fact.get("fy")
                if period != "annual":
                    # Some 10-Q filings label the year by its start instead of its end.
                    enclosing = {
                        fy
                        for (begin, finish), fy in calendar.items()
                        if begin <= (fact.get("start") or fact["end"]) <= fact["end"] <= finish
                    }
                    if len(enclosing) == 1:
                        fiscal_year = enclosing.pop()
                    elif calendar and not enclosing:
                        # An interim filing just after FY close can repeat the closed FY.
                        latest = max(calendar, key=lambda pair: pair[1])
                        elapsed = (
                            date.fromisoformat(source_end) - date.fromisoformat(latest[1])
                        ).days
                        if 0 < elapsed <= 295 and fiscal_year == calendar[latest]:
                            fiscal_year += 1
                selected[key] = (
                    rank,
                    dict(
                        cik=cik,
                        metric=metric,
                        value=fact["val"],
                        unit="USD",
                        period=period,
                        start=fact.get("start"),
                        end=fact["end"],
                        fy=fiscal_year,
                        source_fy=fact.get("fy"),
                        comparative=comparative,
                        source_report_end=source_end,
                        fp=fact.get("fp"),
                        form=fact["form"],
                        filed=fact["filed"],
                        accession=acc,
                        tag=tag,
                        source_url=f"{base}/{acc}-index.html",
                    ),
                )
    return [row for _, row in selected.values() if row]


def _annual_shares(facts: dict, reports: dict) -> dict[str, int]:
    """Keep unambiguous full-year diluted share counts keyed by their filing."""
    tag = facts.get("WeightedAverageNumberOfDilutedSharesOutstanding", {})
    values: dict[str, set[int]] = {}
    for item in tag.get("units", {}).get("shares", []):
        acc, form, end = item.get("accn"), item.get("form"), item.get("end")
        amount = item.get("val")
        if (
            form in {"10-K", "10-K/A"}
            and reports.get(acc) == (form, end)
            and type(amount) is int
            and amount > 0
            and _period("diluted_shares", item) == "annual"
        ):
            values.setdefault(acc, set()).add(amount)
    return {acc: next(iter(items)) for acc, items in values.items() if len(items) == 1}


def statements(
    identifier: str | int, client: SECClient | None = None, years: int = 5
) -> pd.DataFrame:
    """Return long-form USD facts for the latest completed fiscal years and interim filings."""
    if years < 1:
        raise ValueError("years must be positive")
    client = client or SECClient()
    cik = resolve_cik(client, identifier)
    submissions = client.get(f"submissions/CIK{cik}.json")
    payload = client.get(f"api/xbrl/companyfacts/CIK{cik}.json")
    try:
        if any(int(item["cik"]) != int(cik) for item in (submissions, payload)):
            raise SECError("SEC company identifiers disagree")
        history = submissions["filings"]
        reports = _reports(history["recent"])
        for archive in sorted(history.get("files", []), key=lambda a: a["filingTo"], reverse=True):
            annual = {end for form, end in reports.values() if form == "10-K"}
            if len(annual) > years:
                break
            reports.update(_reports(client.get("submissions/" + archive["name"])))
        facts = payload["facts"].get("us-gaap", {})
        rows = _normalized(cik, facts, reports)
        shares = _annual_shares(facts, reports)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        raise SECError(f"Malformed SEC data for CIK {cik}") from exc
    if not rows:
        raise SECError(f"No supported USD facts for CIK {cik}")
    annual_ends = sorted({end for form, end in reports.values() if form == "10-K"})
    cutoff = annual_ends[-years - 1] if len(annual_ends) > years else ""
    frame = pd.DataFrame(rows)
    frame["diluted_shares"] = frame.accession.map(shares).where(~frame.comparative).astype("Int64")
    frame["company"] = submissions.get("name")
    frame["sic"] = submissions.get("sic")
    frame["industry"] = submissions.get("sicDescription")
    frame["tickers"] = ",".join(submissions.get("tickers", []))
    frame["facts_url"] = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    frame = frame.loc[frame.end > cutoff]
    if frame.empty:
        raise SECError(f"No supported facts in requested window for CIK {cik}")
    return frame.sort_values(["end", "period", "metric"], ignore_index=True)
