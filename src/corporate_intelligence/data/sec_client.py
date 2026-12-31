"""SEC JSON transport with a shared, process-local request budget."""

import json
import logging
import os
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import requests
from dotenv import dotenv_values

_LOG = logging.getLogger(__name__)
_LOCK = Lock()
_next_request = 0.0


class SECError(RuntimeError):
    """SEC data was unavailable or unusable."""


def _pace(delay: float = 0) -> None:
    """Reserve a request slot or defer all clients after throttling."""
    global _next_request
    with _LOCK:
        if delay:
            _next_request = max(_next_request, time.monotonic() + delay)
            return
        remaining = _next_request - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        _next_request = time.monotonic() + 0.25


def _delay(header: str, attempt: int) -> float:
    """Honor Retry-After seconds or HTTP dates."""
    minimum = 2**attempt
    if header.isdigit():
        return max(minimum, int(header))
    try:
        return max(minimum, (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return minimum


class SECClient:
    """Fetch official documents, caching successful JSON for six hours."""

    def __init__(
        self, user_agent: str | None = None, cache: Path | None = None, ttl: int = 21600
    ) -> None:
        agent = (
            user_agent
            or os.getenv("SEC_USER_AGENT")
            or dotenv_values(".env", interpolate=False).get("SEC_USER_AGENT")
            or ""
        ).strip()
        if (
            not re.fullmatch(r"[ -~]+ [^\s@]+@[^\s@]+\.[^\s@]+", agent)
            or not agent.isascii()
            or agent.lower().endswith("@example.com")
        ):
            raise ValueError("Set SEC_USER_AGENT to a name followed by a monitored email")
        self.headers = {"User-Agent": agent}
        self.cache = cache or Path.home() / ".cache" / "corporate-intelligence" / "sec"
        self.ttl = ttl

    def get(self, path: str) -> dict:
        """Read a whitelisted SEC resource. Never send contact details to redirects."""
        if path == "files/company_tickers.json":
            host = "www.sec.gov"
        elif re.fullmatch(
            r"(?:api/xbrl/companyfacts|submissions)/CIK\d{10}(?:-submissions-\d+)?\.json", path
        ):
            host = "data.sec.gov"
        else:
            raise ValueError("Unsupported SEC path")
        url = f"https://{host}/{path}"
        target = self.cache / path
        try:
            if time.time() - target.stat().st_mtime < self.ttl:
                cached = json.loads(target.read_bytes())
                if isinstance(cached, dict) and cached:
                    return cached
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            _LOG.warning("Unreadable SEC cache for %s", path)
        data = self._download(url)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
                temp.write(json.dumps(data).encode())
            Path(temp.name).replace(target)
        except OSError:
            _LOG.warning("Could not cache %s", path)
        return data

    def _download(self, url: str) -> dict:
        """Retry transient errors at most three times and fail closed on denial."""
        for attempt in range(4):
            _pace()
            delay = 2**attempt
            try:
                response = requests.get(
                    url, headers=self.headers, timeout=(5, 45), allow_redirects=False
                )
                status = response.status_code
                if status == 200:
                    data = response.json()
                    if isinstance(data, dict) and data:
                        return data
                    raise SECError(f"Unexpected JSON from {url}")
                if status not in (429, 500, 502, 503, 504):
                    raise SECError(f"SEC HTTP {status} at {url}")
                delay = _delay(response.headers.get("Retry-After", ""), attempt)
                reason = f"HTTP {status}"
            except (requests.RequestException, ValueError) as exc:
                reason = type(exc).__name__
            _pace(delay)
            if attempt == 3 or delay > 60:
                raise SECError(f"{reason} at {url}. Retry after {delay:g}s")
            _LOG.warning("%s at %s, retrying in %gs", reason, url, delay)
        raise SECError("Retry limit reached")
