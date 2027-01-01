"""SQLite schema. Composite keys scope filings and periods to their issuer."""

import sqlite3
from pathlib import Path

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    Engine,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import URL

metadata = MetaData()
companies = Table(
    "companies",
    metadata,
    Column("cik", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("facts_url", Text, nullable=False),
    CheckConstraint("length(cik)=10 AND cik NOT GLOB '*[^0-9]*'"),
)
industries = Table(
    "issuer_industries",
    metadata,
    Column("cik", ForeignKey("companies.cik", ondelete="CASCADE"), primary_key=True),
    Column("sic", Text, nullable=False, index=True),
    Column("description", Text, nullable=False),
    CheckConstraint("length(sic)=4 AND sic NOT GLOB '*[^0-9]*'"),
)
symbols = Table(
    "symbols",
    metadata,
    Column("cik", ForeignKey("companies.cik", ondelete="CASCADE"), primary_key=True),
    Column("ticker", Text, primary_key=True, index=True),
)
periods = Table(
    "reporting_periods",
    metadata,
    Column("cik", ForeignKey("companies.cik", ondelete="CASCADE"), primary_key=True),
    Column("kind", Text, primary_key=True),
    Column("end", Date, primary_key=True),
    Column("start", Date),
    Column("fy", Integer, nullable=False),
    Column("fp", Text, nullable=False),
    UniqueConstraint("cik", "kind", "fy", "fp"),
    CheckConstraint("start IS NULL OR start <= [end]"),
    CheckConstraint("""(kind='annual' AND fp='FY') OR
      (kind='quarterly' AND fp IN ('Q1','Q2','Q3','Q4')) OR
      (kind='ytd' AND fp IN ('Q2','Q3'))"""),
)
sources = Table(
    "data_sources",
    metadata,
    Column("cik", ForeignKey("companies.cik", ondelete="CASCADE"), primary_key=True),
    Column("accession", Text, primary_key=True),
    Column("filed", Date, nullable=False, index=True),
    Column("report_end", Date, nullable=False),
    Column("source_fy", Integer),
    Column("form", Text, nullable=False),
    Column("source_url", Text, nullable=False),
    CheckConstraint("filed >= report_end"),
)
share_counts = Table(
    "filing_diluted_shares",
    metadata,
    Column("cik", Text, primary_key=True),
    Column("accession", Text, primary_key=True),
    Column("shares", Integer, nullable=False),
    CheckConstraint("typeof(shares)='integer' AND shares>0"),
    ForeignKeyConstraint(
        ["cik", "accession"], [sources.c.cik, sources.c.accession], ondelete="CASCADE"
    ),
)
market_caps = Table(
    "market_caps",
    metadata,
    Column("cik", ForeignKey("companies.cik", ondelete="CASCADE"), primary_key=True),
    Column("ticker", Text, nullable=False),
    Column("usd", Integer, nullable=False),
    Column("retrieved", Text, nullable=False),
    Column("source_url", Text, nullable=False),
    CheckConstraint("typeof(usd)='integer' AND usd>0"),
)
metrics = Table(
    "financial_metrics",
    metadata,
    Column("metric", Text, primary_key=True),
    Column("statement_type", Text, nullable=False),
    Column("unit", Text, nullable=False),
    CheckConstraint("unit='USD'"),
    CheckConstraint("statement_type IN ('income','balance','cash_flow')"),
)

# Each row is one selected statement line. The source can vary by line after an amendment.
lines = Table(
    "financial_statements",
    metadata,
    Column("cik", Text, primary_key=True),
    Column("kind", Text, primary_key=True),
    Column("end", Date, primary_key=True),
    Column("metric", ForeignKey(metrics.c.metric), primary_key=True),
    Column("accession", Text, nullable=False),
    Column("tag", Text, nullable=False),
    Column("amount", Integer, nullable=False),
    CheckConstraint("typeof(amount)='integer'"),
    ForeignKeyConstraint(
        ["cik", "kind", "end"], [periods.c.cik, periods.c.kind, periods.c.end], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["cik", "accession"], [sources.c.cik, sources.c.accession], ondelete="CASCADE"
    ),
)
Index("ix_metric_history", lines.c.cik, lines.c.kind, lines.c.metric, lines.c.end)
Index("ix_source_lines", lines.c.cik, lines.c.accession)


def initialize(path: Path | str = "financials.sqlite3") -> Engine:
    """Open a local SQLite file or :memory: and create missing tables and indexes."""
    engine = create_engine(
        URL.create("sqlite", database=str(path)), connect_args={"autocommit": False}
    )

    @event.listens_for(engine, "connect")
    def configure(connection: sqlite3.Connection, _record: object) -> None:
        """Enable SQLite foreign key enforcement on every pooled connection."""
        connection.autocommit = True
        connection.execute("PRAGMA foreign_keys=ON")
        connection.autocommit = False

    metadata.create_all(engine)
    return engine
