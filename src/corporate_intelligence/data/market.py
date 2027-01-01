"""Optional, unauthenticated bulk market capitalization snapshot."""

import csv
from io import StringIO

import requests

SOURCE = "https://companiesmarketcap.com/usa/largest-companies-in-the-usa-by-market-cap/"
DOWNLOAD = SOURCE + "?download=csv"


class MarketDataError(RuntimeError):
    """An external snapshot could not be used."""


def fetch_caps() -> dict[str, int]:
    """Read positive USD market caps. Drop ambiguous symbols and malformed amounts."""
    try:
        response = requests.get(
            DOWNLOAD,
            timeout=(5, 20),
            headers={"User-Agent": "Corporate Intelligence Dashboard/1.0"},
        )
        response.raise_for_status()
        rows = csv.DictReader(StringIO(response.content.decode("utf-8-sig")))
        if not {"Symbol", "marketcap"}.issubset(rows.fieldnames or []):
            raise MarketDataError("Unexpected market data columns")
        values: dict[str, set[int]] = {}
        for row in rows:
            symbol = (row["Symbol"] or "").strip().upper()
            value = (row["marketcap"] or "").strip()
            if symbol and value.isdecimal() and len(value) <= 18 and int(value) > 0:
                values.setdefault(symbol, set()).add(int(value))
    except (requests.RequestException, UnicodeError, csv.Error) as exc:
        raise MarketDataError("Could not download market values") from exc
    return {ticker: next(iter(caps)) for ticker, caps in values.items() if len(caps) == 1}
