"""Load EDGAR data into SQLite and show the latest financial metrics."""

import argparse
import json

from sqlalchemy.exc import SQLAlchemyError

from ..analytics.financial import calculate
from ..data.edgar import statements
from ..data.sec_client import SECClient, SECError
from .schema import initialize
from .store import history, save


def main() -> None:
    """Import issuers and output JSON for the selected reporting frequency."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("issuers", nargs="+")
    parser.add_argument("--database", default="financials.sqlite3")
    parser.add_argument("--period", choices=["annual", "quarterly"], default="annual")
    parser.add_argument("--years", type=int, default=5)
    args = parser.parse_args()
    try:
        engine = initialize(args.database)
        client = SECClient()
        for name in args.issuers:
            frame = statements(name, client, args.years)
            save(engine, frame)
            ends = set(frame.loc[frame.period == args.period, "end"])
            rows = [
                p
                for p in history(engine, frame.cik.iloc[0], args.period)
                if p.end.isoformat() in ends
            ]
            if not rows:
                raise ValueError(f"No {args.period} data for {name}")
            print(
                json.dumps(
                    dict(
                        issuer=name,
                        period=args.period,
                        end=rows[-1].end.isoformat(),
                        metrics=calculate(rows[-1], rows[:-1]),
                    ),
                    allow_nan=False,
                )
            )
    except (SQLAlchemyError, SECError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
