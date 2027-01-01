"""Transactional import and parameterized queries for normalized EDGAR facts."""

from datetime import date

import pandas as pd
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.dialects.sqlite import insert

from ..analytics.financial import Period
from ..data.edgar import BALANCES, TAGS
from .schema import companies, industries, lines, metrics, periods, share_counts, sources, symbols

CASH = {"capital_expenditures", "operating_cash_flow", "depreciation_amortization"}


def _statement(name: str) -> str:
    if name in BALANCES:
        return "balance"
    return "cash_flow" if name in CASH else "income"


def save(engine: Engine, frame: pd.DataFrame) -> None:
    """Atomically merge one issuer, rejecting conflicts and skipping stale facts."""
    if (
        frame.empty
        or frame[["cik", "company", "tickers", "facts_url"]].drop_duplicates().shape[0] != 1
    ):
        raise ValueError("Expected one issuer and consistent metadata")
    first = frame.iloc[0]
    cik = str(first.cik).zfill(10)
    if frame.duplicated(["period", "end", "metric"]).any():
        raise ValueError("Duplicate statement line")
    filings = {}
    facts = []
    dates = []
    for (kind, end), group in frame.groupby(["period", "end"], dropna=False):
        starts = group.start.dropna().unique()
        if len(starts) > 1 or group[["fy", "fp"]].drop_duplicates().shape[0] != 1:
            raise ValueError("Inconsistent reporting periods")
        start = date.fromisoformat(starts[0]) if len(starts) else None
        row = group.iloc[0]
        p = Period(cik, kind, int(row.fy), row.fp, start, date.fromisoformat(end), {})
        dates.append(dict(cik=cik, kind=kind, start=start, end=p.end, fy=p.fy, fp=p.fp))
        for r in group.itertuples(index=False):
            if r.unit != "USD" or r.tag not in TAGS.get(r.metric, ()) or int(r.value) != r.value:
                raise ValueError("Expected a mapped integer USD fact")
            if (r.metric in BALANCES) != pd.isna(r.start) or (
                kind == "ytd" and r.metric in BALANCES
            ):
                raise ValueError("Invalid balance or duration")
            expected = "10-K" if kind == "annual" else "10-Q"
            source_end = date.fromisoformat(r.source_report_end)
            if (
                r.form not in (expected, expected + "/A")
                or source_end < p.end
                or (source_end != p.end and (kind != "annual" or r.metric in BALANCES))
            ):
                raise ValueError("Inconsistent filing and period")
            filing = dict(
                cik=cik,
                source_fy=int(r.source_fy) if pd.notna(getattr(r, "source_fy", None)) else None,
                accession=r.accession,
                form=r.form,
                filed=date.fromisoformat(r.filed),
                source_url=r.source_url,
                report_end=source_end,
            )
            if filings.setdefault(r.accession, filing) != filing:
                raise ValueError("Conflicting filing metadata")
            facts.append(
                dict(
                    cik=cik,
                    kind=kind,
                    end=p.end,
                    metric=r.metric,
                    tag=r.tag,
                    amount=int(r.value),
                    accession=r.accession,
                )
            )

    with engine.begin() as db:
        company = insert(companies).values(cik=cik, name=first.company, facts_url=first.facts_url)
        db.execute(
            company.on_conflict_do_update(
                index_elements=["cik"], set_={"name": first.company, "facts_url": first.facts_url}
            )
        )
        if "sic" in frame:
            if frame.sic.nunique(dropna=False) != 1:
                raise ValueError("Conflicting SEC industry codes")
            db.execute(delete(industries).where(industries.c.cik == cik))
            if pd.notna(first.sic) and str(first.sic).strip() not in ("", "0", "0000"):
                description = first.get("industry")
                db.execute(
                    insert(industries).values(
                        cik=cik,
                        sic=str(first.sic).zfill(4),
                        description=description if pd.notna(description) else "",
                    )
                )
        db.execute(delete(symbols).where(symbols.c.cik == cik))
        for symbol in set(str(first.tickers).split(",")) - {""}:
            db.execute(insert(symbols).values(cik=cik, ticker=symbol))
        db.execute(
            insert(metrics).on_conflict_do_nothing(),
            [dict(metric=m, statement_type=_statement(m), unit="USD") for m in TAGS],
        )
        # Balance-only filings have no flow start. A later flow may supply it.
        known = {
            (r.kind, r.end): r.start
            for r in db.execute(select(periods).where(periods.c.cik == cik))
        }
        for record in dates:
            key = record["kind"], record["end"]
            if key not in known:
                continue
            if record["start"] is None:
                record["start"] = known[key]
            elif known[key] is None:
                db.execute(
                    update(periods)
                    .where(periods.c.cik == cik, periods.c.kind == key[0], periods.c.end == key[1])
                    .values(start=record["start"])
                )
        counts = []
        if "diluted_shares" in frame:
            disclosed = frame.dropna(subset=["diluted_shares"])
            if (
                (disclosed.period != "annual") | (disclosed.end != disclosed.source_report_end)
            ).any():
                raise ValueError("Diluted shares must match the filing's annual reporting period")
            for accession, group in disclosed.groupby("accession"):
                number = group.diluted_shares.iloc[0]
                if group.diluted_shares.nunique() != 1 or int(number) != number or number <= 0:
                    raise ValueError("Invalid or conflicting diluted share count")
                counts.append(dict(cik=cik, accession=accession, shares=int(number)))
        for table, records in (
            (periods, dates),
            (sources, list(filings.values())),
            (share_counts, counts),
        ):
            if not records:
                continue
            db.execute(insert(table).on_conflict_do_nothing(), records)
            stored = {tuple(row) for row in db.execute(select(table).where(table.c.cik == cik))}
            if any(tuple(record[c.name] for c in table.c) not in stored for record in records):
                raise ValueError(f"Conflicting records in {table.name}")
        existing = {
            (r.kind, r.end, r.metric): r
            for r in db.execute(
                select(lines, sources.c.report_end, sources.c.filed, sources.c.form)
                .join(sources)
                .where(lines.c.cik == cik)
            )
        }
        updates = []
        for fact in facts:
            old = existing.get((fact["kind"], fact["end"], fact["metric"]))
            if old:
                if old.accession == fact["accession"]:
                    if (old.amount, old.tag) != (fact["amount"], fact["tag"]):
                        raise ValueError("Conflicting observation within a filing")
                    continue
                new = filings[fact["accession"]]
                if (
                    new["report_end"] == old.end,
                    new["filed"],
                    new["form"].endswith("/A"),
                    new["accession"],
                ) < (old.report_end == old.end, old.filed, old.form.endswith("/A"), old.accession):
                    continue
            updates.append(fact)
        if updates:
            stmt = insert(lines)
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=list(lines.primary_key),
                    set_={k: stmt.excluded[k] for k in ("amount", "tag", "accession")},
                ),
                updates,
            )


def history(engine: Engine, cik: str, kind: str) -> list[Period]:
    """Load exactly one frequency for a CIK, in chronological order."""
    query = (
        select(periods, lines.c.metric, lines.c.amount)
        .join(lines)
        .where(periods.c.cik == cik.zfill(10), periods.c.kind == kind)
        .order_by(periods.c.end)
    )
    groups = {}
    with engine.connect() as db:
        for r in db.execute(query):
            key = (r.cik, r.kind, r.fy, r.fp, r.start, r.end)
            groups.setdefault(key, {})[r.metric] = r.amount
    return [Period(*key, data) for key, data in groups.items()]


def delete_company(engine: Engine, cik: str) -> bool:
    """Delete an issuer and dependent filings, periods and facts in one transaction."""
    with engine.begin() as db:
        return db.execute(delete(companies).where(companies.c.cik == cik.zfill(10))).rowcount == 1
