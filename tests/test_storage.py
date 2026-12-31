"""SQLite integration tests using independent, disposable database files."""

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

from corporate_intelligence.analytics.financial import calculate
from corporate_intelligence.database.schema import (
    companies,
    initialize,
    lines,
    periods,
    sources,
    symbols,
)
from corporate_intelligence.database.store import delete_company, history, save

CIK = "0000320193"


def export() -> pd.DataFrame:
    """Apple FY2024 annual amounts in USD, from the Form 10-K linked in the README."""
    data = {
        "revenue": ("Revenues", 391035),
        "net_income": ("NetIncomeLoss", 93736),
        "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities", 118254),
        "capital_expenditures": ("PaymentsToAcquirePropertyPlantAndEquipment", 9447),
    }
    return pd.DataFrame(
        [
            dict(
                cik=CIK,
                company="Apple Inc.",
                tickers="AAPL",
                facts_url="facts",
                period="annual",
                start="2023-10-01",
                end="2024-09-28",
                fy=2024,
                fp="FY",
                unit="USD",
                form="10-K",
                accession="0000320193-24-000123",
                source_url="filing",
                filed="2024-11-01",
                source_report_end="2024-09-28",
                tag=tag,
                metric=m,
                value=n * 1000000,
            )
            for m, (tag, n) in data.items()
        ]
    )


def test_round_trip_and_reconciliation(tmp_path):
    path = tmp_path / "test.sqlite"
    engine = initialize(path)
    save(engine, export())
    engine.dispose()
    engine = initialize(path)
    save(engine, export())
    assert inspect(engine).get_indexes("financial_statements")
    rows = history(engine, "320193", "annual")
    assert len(rows) == 1
    values = calculate(rows[0])
    assert values["free_cash_flow"] == 108807000000
    assert values["net_profit_margin"] == pytest.approx(0.239712558)
    assert values["operating_cash_flow_margin"] == pytest.approx(0.302412827)
    assert history(engine, CIK, "annual' OR 1=1 --") == []
    assert history(engine, "' OR 1=1 --", "annual") == []
    with engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(lines)) == 4
    assert delete_company(engine, CIK)
    assert not delete_company(engine, CIK)
    with engine.connect() as db:
        for table in (companies, symbols, sources, lines, periods):
            assert not db.execute(select(table)).all()


def test_partial_update_and_rollback():
    engine = initialize(":memory:")
    base = export()
    save(engine, base)
    amended = base.iloc[:1].assign(form="10-K/A", accession="amended", filed="2024-12-01", value=42)
    save(engine, amended)
    save(engine, base)
    row = history(engine, CIK, "annual")[0]
    assert row.values["revenue"] == 42
    assert row.values["net_income"] == 93736000000
    with pytest.raises(ValueError, match="Conflicting observation"):
        save(engine, amended.assign(value=43, company="rollback"))
    with engine.connect() as db:
        assert db.scalar(select(companies.c.name)) == "Apple Inc."
        assert db.scalar(select(lines.c.accession).where(lines.c.metric == "revenue")) == "amended"


def test_sql_constraints():
    engine = initialize(":memory:")
    save(engine, export())
    with engine.connect() as db:
        row = dict(db.execute(select(lines)).mappings().first())
    for changes in ({}, {"cik": "1234567890"}, {"end": date(2024, 9, 29)}, {"metric": "unknown"}):
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(lines.insert().values(row | changes))
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(lines.update().values(accession="missing"))


def test_frequency_and_input_integrity():
    engine = initialize(":memory:")
    base = export()
    q = base.assign(
        period="quarterly",
        form="10-Q",
        fp="Q2",
        accession="q",
        start="2024-03-31",
        end="2024-06-29",
        source_report_end="2024-06-29",
        value=8,
    )
    cumulative = q.assign(period="ytd", start="2023-12-31", value=15)
    save(engine, pd.concat([base, q, cumulative]))
    assert history(engine, CIK, "quarterly")[0].values["revenue"] == 8
    assert history(engine, CIK, "ytd")[0].values["revenue"] == 15
    assert history(engine, CIK, "annual")[0].values["revenue"] == 391035000000
    for bad in (
        pd.concat([base, base]),
        q.assign(form="10-K"),
        base.assign(unit="EUR"),
        base.assign(start=["2023-10-02"] + ["2023-10-01"] * 3),
        base.assign(value=1.5),
    ):
        with pytest.raises(ValueError):
            save(engine, bad)


def test_balance_only_import_then_flow_and_balance_amendment():
    engine = initialize(":memory:")
    balance = export().iloc[:1].assign(metric="assets", tag="Assets", start=None, value=20)
    save(engine, balance)
    save(engine, export())
    save(engine, balance.assign(accession="new", form="10-K/A", filed="2024-11-20", value=21))
    row = history(engine, CIK, "annual")[0]
    assert row.start == date(2023, 10, 1)
    assert row.values["assets"] == 21
    assert row.values["revenue"] == 391035000000
