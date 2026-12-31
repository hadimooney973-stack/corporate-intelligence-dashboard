"""Export normalized filings to CSV without requiring Streamlit."""

import argparse
from pathlib import Path

from .edgar import statements
from .sec_client import SECClient, SECError


def main() -> None:
    """Download one or more issuers, surfacing incomplete coverage."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identifiers", nargs="+")
    parser.add_argument("--years", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path("exports"))
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    try:
        client = SECClient(ttl=0 if args.refresh else 21600)
        args.output.mkdir(parents=True, exist_ok=True)
        for identifier in args.identifiers:
            frame = statements(identifier, client, args.years)
            path = args.output / f"CIK{frame.cik.iloc[0]}.csv"
            frame.to_csv(path, index=False)
            print(identifier, path, frame.groupby("period").end.nunique().to_dict())
    except (ValueError, SECError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
