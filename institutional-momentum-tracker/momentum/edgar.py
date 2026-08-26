"""A small, compliance-first HTTP client for the SEC EDGAR APIs.

Everything the SEC asks of automated clients is enforced here rather than left
to each call site:

* a ``User-Agent`` declaring a real name and email address (validated in
  :mod:`momentum.config`) -- omitting it gets your IP blocked;
* a client-side rate limit below the published 10 requests/second ceiling;
* ``gzip`` acceptance, which the SEC asks bulk consumers to use;
* bounded retries with backoff on throttling and transient server errors.

Reference: https://www.sec.gov/about/developer-resources
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

import requests

from .config import Settings, load_settings

log = logging.getLogger(__name__)

# JSON metadata APIs (submissions, XBRL frames/facts) live on data.sec.gov;
# the filing documents themselves live under www.sec.gov/Archives.
DATA_HOST = "https://data.sec.gov"
WWW_HOST = "https://www.sec.gov"

# Retried automatically. 403 is excluded on purpose: from the SEC it means
# "your User-Agent is unacceptable" or "you are blocked", and hammering a 403
# is what turns a soft block into a long one.
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class SecRequestError(RuntimeError):
    """A request to the SEC failed in a way retrying will not fix."""


class SecBlockedError(SecRequestError):
    """The SEC rejected the client outright (bad User-Agent or an IP block)."""


class _RateLimiter:
    """Spaces calls at most ``per_sec`` apart. Thread-safe."""

    def __init__(self, per_sec: float) -> None:
        self._min_interval = 1.0 / per_sec
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._next_allowed - now
            if wait > 0:
                time.sleep(wait)
                now = time.monotonic()
            self._next_allowed = now + self._min_interval


class EdgarClient:
    """Thin ``requests`` wrapper that is safe to point at the SEC.

    >>> client = EdgarClient()                     # doctest: +SKIP
    >>> client.get_json("/submissions/CIK0000320193.json")   # doctest: +SKIP
    """

    def __init__(
        self,
        settings: Settings | None = None,
        session: requests.Session | None = None,
        max_retries: int = 4,
        timeout: float = 15.0,
    ) -> None:
        self.settings = settings or load_settings()
        self.max_retries = max_retries
        self.timeout = timeout
        self._limiter = _RateLimiter(self.settings.rate_limit_per_sec)

        self.session = session or requests.Session()
        # THE header. Without it the SEC returns 403 and may block the IP.
        self.session.headers.update(
            {
                "User-Agent": self.settings.user_agent,
                "Accept-Encoding": "gzip, deflate",
                "Accept": "application/json, text/html, application/xml;q=0.9, */*;q=0.8",
            }
        )

    # -- low level ---------------------------------------------------------

    def get(self, url: str) -> requests.Response:
        """GET ``url`` (absolute, or a path relative to ``data.sec.gov``)."""
        if url.startswith("/"):
            url = DATA_HOST + url

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._limiter.acquire()
            try:
                response = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:  # network-level failure
                last_error = exc
                log.warning("SEC request error for %s: %s", url, exc)
            else:
                if response.status_code == 403:
                    raise SecBlockedError(
                        f"SEC returned 403 for {url}. This almost always means the "
                        f"User-Agent ({self.settings.user_agent!r}) was rejected, or "
                        "this IP is rate-limit blocked. Verify SEC_USER_AGENT "
                        "contains a real name and email, then wait before retrying."
                    )
                if response.status_code == 404:
                    raise SecRequestError(f"SEC returned 404 for {url}.")
                if response.status_code not in RETRY_STATUSES:
                    response.raise_for_status()
                    return response

                last_error = SecRequestError(
                    f"SEC returned {response.status_code} for {url}."
                )
                log.warning(
                    "SEC returned %s for %s (attempt %s/%s)",
                    response.status_code,
                    url,
                    attempt + 1,
                    self.max_retries + 1,
                )

            if attempt < self.max_retries:
                backoff = 2.0**attempt  # 1s, 2s, 4s, 8s
                log.info("Backing off %.0fs before retrying %s", backoff, url)
                time.sleep(backoff)

        raise SecRequestError(
            f"Giving up on {url} after {self.max_retries + 1} attempts."
        ) from last_error

    def get_json(self, url: str) -> Any:
        return self.get(url).json()

    def get_text(self, url: str) -> str:
        return self.get(url).text

    def get_bytes(self, url: str) -> bytes:
        """Raw body, undecoded.

        Prefer this for XML. ``requests`` guesses a response's charset from the
        HTTP headers and falls back to ISO-8859-1, which mangles UTF-8 names in
        filings; handing raw bytes to the XML parser lets the document's own
        encoding declaration win instead.
        """
        return self.get(url).content

    # -- EDGAR endpoints ---------------------------------------------------

    @staticmethod
    def pad_cik(cik: str | int) -> str:
        """Zero-pad a CIK to the 10 digits the submissions API requires.

        >>> EdgarClient.pad_cik(320193)
        '0000320193'
        >>> EdgarClient.pad_cik("CIK0000320193")
        '0000320193'
        """
        digits = str(cik).upper().removeprefix("CIK").strip().lstrip("0")
        if not digits.isdigit():
            raise ValueError(f"Not a valid CIK: {cik!r}")
        if len(digits) > 10:
            raise ValueError(f"CIK has more than 10 digits: {cik!r}")
        return digits.zfill(10)

    def get_submissions(self, cik: str | int) -> dict[str, Any]:
        """Return the filing history JSON for one entity.

        Covers roughly the last 1,000 filings; older ones are paged out into
        the ``filings.files`` list, which :func:`momentum.form4.recent_form4`
        follows when it needs to reach further back.
        """
        return self.get_json(f"/submissions/CIK{self.pad_cik(cik)}.json")

    def resolve_ticker(self, ticker: str) -> str:
        """Map a ticker symbol to its zero-padded CIK.

        Downloads the SEC's full ticker->CIK map (~1 MB), so cache the result
        if you are resolving more than a handful of symbols.
        """
        wanted = ticker.strip().upper()
        mapping = self.get_json(f"{WWW_HOST}/files/company_tickers.json")
        for row in mapping.values():
            if str(row.get("ticker", "")).upper() == wanted:
                return self.pad_cik(row["cik_str"])
        raise SecRequestError(f"No CIK found for ticker {ticker!r}.")
