"""Bound, read-only queries for the dashboard."""

import pandas as pd
from sqlalchemy import Engine, select

from .schema import companies, industries, lines, metrics, periods, sources, symbols


def directory(engine: Engine) -> dict[str, str]:
    """Map searchable ticker and company labels to padded CIKs."""
    query = (
        select(symbols.c.ticker, companies.c.name, companies.c.cik)
        .join(companies)
        .order_by(symbols.c.ticker)
    )
    with engine.connect() as db:
        return {f"{r.ticker} · {r.name}": r.cik for r in db.execute(query)}


def observations(engine: Engine, cik: str | list[str], kind: str) -> pd.DataFrame:
    """Return selected lines with source links and fiscal metadata."""
    query = (
        select(
            lines,
            periods.c.start,
            periods.c.fy,
            periods.c.fp,
            metrics.c.statement_type,
            metrics.c.unit,
            sources.c.form,
            sources.c.filed,
            sources.c.report_end,
            sources.c.source_url,
        )
        .select_from(lines)
        .join(periods)
        .join(metrics)
        .join(sources)
        .where(lines.c.cik.in_([cik] if isinstance(cik, str) else cik), lines.c.kind == kind)
        .order_by(lines.c.end, lines.c.metric)
    )
    with engine.connect() as db:
        return pd.read_sql(query, db)


def classifications(engine: Engine) -> dict[str, tuple[str, str]]:
    """Return current SEC SIC and description by issuer, independent of share class."""
    with engine.connect() as db:
        return {r.cik: (r.sic, r.description) for r in db.execute(select(industries))}
