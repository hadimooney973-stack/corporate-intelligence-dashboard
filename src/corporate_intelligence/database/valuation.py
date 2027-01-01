"""Issuer-level market data and filing-based share counts."""

from collections import defaultdict
from datetime import UTC, date, datetime

from sqlalchemy import Engine, delete, insert, select

from .schema import market_caps, share_counts, sources, symbols


def replace_caps(engine: Engine, prices: dict[str, int], url: str) -> int:
    """Atomically replace the local snapshot with one market cap per matched CIK."""
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    with engine.begin() as db:
        by_cik = defaultdict(list)
        by_ticker = defaultdict(set)
        for cik, ticker in db.execute(select(symbols.c.cik, symbols.c.ticker)):
            if ticker in prices:
                by_cik[cik].append(ticker)
                by_ticker[ticker].add(cik)
        records = []
        for cik, tickers in by_cik.items():
            if len(tickers) != 1 or len(by_ticker[tickers[0]]) != 1:
                continue
            ticker = tickers[0]
            records.append(
                dict(cik=cik, ticker=ticker, usd=prices[ticker], retrieved=stamp, source_url=url)
            )
        if not records:
            raise ValueError("No unambiguous market cap matches for local issuers")
        db.execute(delete(market_caps))
        db.execute(insert(market_caps), records)
    return len(records)


def snapshot(engine: Engine) -> dict[str, dict]:
    """Return the last successful local market snapshot by CIK."""
    with engine.connect() as db:
        return {row.cik: dict(row._mapping) for row in db.execute(select(market_caps))}


def annual_shares(engine: Engine, cik: str, end: date) -> tuple[int, str] | None:
    """Use the most recent share disclosure for this issuer and exact fiscal close."""
    query = (
        select(share_counts.c.shares, sources.c.source_url)
        .select_from(share_counts)
        .join(sources)
        .where(
            sources.c.cik == cik,
            sources.c.report_end == end,
            sources.c.form.in_(["10-K", "10-K/A"]),
        )
        .order_by(sources.c.filed.desc(), sources.c.form.desc(), sources.c.accession.desc())
        .limit(1)
    )
    with engine.connect() as db:
        row = db.execute(query).first()
        return (row.shares, row.source_url) if row else None
