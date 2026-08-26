"""Fetch and parse Form 4 filings (insider transactions) from SEC EDGAR.

Form 4 is the highest-signal filing in the delayed-but-attributed bucket: an
officer, director, or 10% owner must report a trade within two business days,
so it is close to real time *and* it names the buyer.

Two layers here, deliberately separable:

``recent_form4``  -- list Form 4 submissions for a CIK (metadata + URLs) from
                     the ``submissions`` JSON API.
``fetch_form4``   -- download and parse one filing's ownership XML into typed
                     transactions.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterator

from .edgar import WWW_HOST, EdgarClient

# Form 4 primary documents are usually the XSL-rendered view, e.g.
# "xslF345X05/wf-form4_1234.xml". Dropping that prefix yields the raw XML.
_XSL_PREFIX_RE = re.compile(r"^xslF345X\d+/")

# https://www.sec.gov/about/forms/form4data.pdf (Table I / II footnote codes)
TRANSACTION_CODES = {
    "P": "Open-market or private purchase",
    "S": "Open-market or private sale",
    "V": "Voluntary early report",
    "A": "Grant/award from the issuer",
    "D": "Disposition to the issuer",
    "F": "Shares withheld to cover tax",
    "I": "Discretionary transaction",
    "M": "Exercise/conversion of derivative",
    "C": "Conversion of derivative",
    "E": "Expiration of short position",
    "H": "Expiration of long position",
    "O": "Out-of-the-money option exercise",
    "X": "In-the-money option exercise",
    "G": "Bona fide gift",
    "L": "Small acquisition",
    "W": "Acquisition/disposition by will",
    "Z": "Deposit/withdrawal from voting trust",
    "J": "Other (see footnotes)",
    "K": "Equity swap or similar",
    "U": "Tender of shares in a change of control",
}

# The subset that reflects a discretionary decision to buy with real money.
# Grants (A) and tax withholding (F) are compensation mechanics, not conviction.
CONVICTION_CODES = frozenset({"P"})


@dataclass(frozen=True)
class FilingRef:
    """One Form 4 submission as listed in the ``submissions`` API."""

    cik: str
    accession_number: str
    form: str
    filing_date: date
    report_date: date | None
    primary_document: str
    acceptance_datetime: str | None = None

    @property
    def _accession_nodash(self) -> str:
        return self.accession_number.replace("-", "")

    @property
    def index_url(self) -> str:
        """Human-readable filing index page."""
        return (
            f"{WWW_HOST}/Archives/edgar/data/{int(self.cik)}/"
            f"{self._accession_nodash}/{self.accession_number}-index.htm"
        )

    @property
    def document_url(self) -> str:
        """The primary document exactly as EDGAR lists it (often XSL-rendered)."""
        return (
            f"{WWW_HOST}/Archives/edgar/data/{int(self.cik)}/"
            f"{self._accession_nodash}/{self.primary_document}"
        )

    @property
    def xml_url(self) -> str:
        """The machine-readable ownership XML behind the rendered document."""
        raw = _XSL_PREFIX_RE.sub("", self.primary_document)
        return (
            f"{WWW_HOST}/Archives/edgar/data/{int(self.cik)}/"
            f"{self._accession_nodash}/{raw}"
        )


@dataclass(frozen=True)
class Transaction:
    """A single Table I / Table II line from a Form 4."""

    security_title: str
    transaction_date: date | None
    code: str
    shares: float | None
    price_per_share: float | None
    acquired_disposed: str  # "A" acquired, "D" disposed
    shares_owned_after: float | None
    is_derivative: bool = False

    @property
    def code_label(self) -> str:
        return TRANSACTION_CODES.get(self.code, f"Unknown code {self.code!r}")

    @property
    def value(self) -> float | None:
        """Notional dollar value, when both shares and price are reported."""
        if self.shares is None or self.price_per_share is None:
            return None
        return round(self.shares * self.price_per_share, 2)

    @property
    def is_conviction_buy(self) -> bool:
        """An open-market purchase -- the signal worth alerting on."""
        return self.code in CONVICTION_CODES and self.acquired_disposed == "A"


@dataclass(frozen=True)
class ReportingOwner:
    name: str
    cik: str | None = None
    is_director: bool = False
    is_officer: bool = False
    is_ten_percent_owner: bool = False
    officer_title: str | None = None

    @property
    def role(self) -> str:
        roles = []
        if self.is_director:
            roles.append("Director")
        if self.is_officer:
            roles.append(self.officer_title or "Officer")
        if self.is_ten_percent_owner:
            roles.append("10% owner")
        return ", ".join(roles) or "Other"


@dataclass(frozen=True)
class Form4:
    """A parsed Form 4 filing."""

    issuer_name: str
    issuer_cik: str
    issuer_ticker: str | None
    period_of_report: date | None
    owners: tuple[ReportingOwner, ...]
    transactions: tuple[Transaction, ...]
    ref: FilingRef | None = None
    footnotes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def conviction_buys(self) -> tuple[Transaction, ...]:
        return tuple(t for t in self.transactions if t.is_conviction_buy)

    @property
    def net_shares(self) -> float:
        """Non-derivative shares acquired minus disposed."""
        total = 0.0
        for t in self.transactions:
            if t.is_derivative or t.shares is None:
                continue
            total += t.shares if t.acquired_disposed == "A" else -t.shares
        return total


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _iter_recent(block: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Transpose EDGAR's column-oriented filing arrays into row dicts.

    ``filings.recent`` stores each field as its own parallel array, so entry
    *i* is assembled from index *i* of every column.
    """
    forms = block.get("form") or []
    for i in range(len(forms)):
        yield {key: col[i] for key, col in block.items() if isinstance(col, list) and i < len(col)}


def recent_form4(
    client: EdgarClient,
    cik: str | int,
    limit: int = 20,
    since: date | None = None,
    include_amendments: bool = True,
    follow_history: bool = False,
) -> list[FilingRef]:
    """Return the most recent Form 4 filings associated with ``cik``.

    Works with either the issuer's CIK (every insider of that company) or a
    reporting owner's CIK (that person across every company).

    Args:
        client: a configured :class:`~momentum.edgar.EdgarClient`.
        cik: issuer or reporting-owner CIK, any zero padding.
        limit: maximum filings to return, newest first.
        since: skip filings filed before this date.
        include_amendments: include ``4/A`` corrections alongside ``4``.
        follow_history: also page into the older ``filings.files`` shards.
            Off by default -- each shard is another request.
    """
    padded = EdgarClient.pad_cik(cik)
    submissions = client.get_submissions(padded)
    filings = submissions.get("filings", {})

    wanted = {"4", "4/A"} if include_amendments else {"4"}
    results: list[FilingRef] = []

    def collect(block: dict[str, Any]) -> bool:
        """Add matching rows; return True once ``limit`` is reached."""
        for row in _iter_recent(block):
            if row.get("form") not in wanted:
                continue
            filed = _parse_date(row.get("filingDate"))
            if filed is None or (since and filed < since):
                continue
            results.append(
                FilingRef(
                    cik=padded,
                    accession_number=row.get("accessionNumber", ""),
                    form=row["form"],
                    filing_date=filed,
                    report_date=_parse_date(row.get("reportDate")),
                    primary_document=row.get("primaryDocument", ""),
                    acceptance_datetime=row.get("acceptanceDateTime"),
                )
            )
            if len(results) >= limit:
                return True
        return False

    done = collect(filings.get("recent", {}))

    if not done and follow_history:
        for shard in filings.get("files", []):
            name = shard.get("name")
            if not name:
                continue
            if collect(client.get_json(f"/submissions/{name}")):
                break

    results.sort(key=lambda f: f.filing_date, reverse=True)
    return results[:limit]


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _strip_ns(tag: str) -> str:
    return tag.rpartition("}")[2]


def _text(node: ET.Element | None, *path: str) -> str | None:
    """Read text at ``path``, tolerating the ``<value>`` wrapper EDGAR uses.

    Ownership XML wraps most leaves as ``<transactionShares><value>100</value>``
    but omits the wrapper in some filings, so try both shapes.
    """
    if node is None:
        return None
    current = node
    for part in path:
        found = current.find(part)
        if found is None:
            return None
        current = found
    value = current.find("value")
    target = value if value is not None else current
    return (target.text or "").strip() or None


def _number(node: ET.Element | None, *path: str) -> float | None:
    raw = _text(node, *path)
    if raw is None:
        return None
    try:
        return float(raw.replace(",", "").replace("$", ""))
    except ValueError:
        return None


def _flag(node: ET.Element | None, *path: str) -> bool:
    raw = _text(node, *path)
    return raw is not None and raw.strip().lower() in {"1", "true", "y", "yes"}


def _parse_transaction(node: ET.Element, is_derivative: bool) -> Transaction:
    return Transaction(
        security_title=_text(node, "securityTitle") or "",
        transaction_date=_parse_date(_text(node, "transactionDate")),
        code=_text(node, "transactionCoding", "transactionCode") or "",
        shares=_number(node, "transactionAmounts", "transactionShares"),
        price_per_share=_number(
            node, "transactionAmounts", "transactionPricePerShare"
        ),
        acquired_disposed=_text(
            node, "transactionAmounts", "transactionAcquiredDisposedCode"
        )
        or "",
        shares_owned_after=_number(
            node, "postTransactionAmounts", "sharesOwnedFollowingTransaction"
        ),
        is_derivative=is_derivative,
    )


def parse_form4_xml(xml: str | bytes, ref: FilingRef | None = None) -> Form4:
    """Parse ownership XML (Form 4/4A) into a :class:`Form4`."""
    root = ET.fromstring(xml)
    # Some filings arrive namespaced; normalise so paths below stay simple.
    for element in root.iter():
        element.tag = _strip_ns(element.tag)

    owners = tuple(
        ReportingOwner(
            name=_text(owner, "reportingOwnerId", "rptOwnerName") or "Unknown",
            cik=_text(owner, "reportingOwnerId", "rptOwnerCik"),
            is_director=_flag(owner, "reportingOwnerRelationship", "isDirector"),
            is_officer=_flag(owner, "reportingOwnerRelationship", "isOfficer"),
            is_ten_percent_owner=_flag(
                owner, "reportingOwnerRelationship", "isTenPercentOwner"
            ),
            officer_title=_text(owner, "reportingOwnerRelationship", "officerTitle"),
        )
        for owner in root.findall("reportingOwner")
    )

    transactions: list[Transaction] = []
    for table, derivative in (
        ("nonDerivativeTable/nonDerivativeTransaction", False),
        ("derivativeTable/derivativeTransaction", True),
    ):
        transactions.extend(
            _parse_transaction(node, derivative) for node in root.findall(table)
        )

    footnotes = tuple(
        (node.text or "").strip()
        for node in root.findall("footnotes/footnote")
        if (node.text or "").strip()
    )

    return Form4(
        issuer_name=_text(root, "issuer", "issuerName") or "Unknown",
        issuer_cik=_text(root, "issuer", "issuerCik") or "",
        issuer_ticker=_text(root, "issuer", "issuerTradingSymbol"),
        period_of_report=_parse_date(_text(root, "periodOfReport")),
        owners=owners,
        transactions=tuple(transactions),
        ref=ref,
        footnotes=footnotes,
    )


def fetch_form4(client: EdgarClient, ref: FilingRef) -> Form4:
    """Download and parse the ownership XML for one listed filing."""
    return parse_form4_xml(client.get_bytes(ref.xml_url), ref=ref)
