from datetime import date

import responses

from momentum.edgar import DATA_HOST, WWW_HOST, EdgarClient
from momentum.form4 import FilingRef, fetch_form4, parse_form4_xml, recent_form4


# -- listing ---------------------------------------------------------------


@responses.activate
def test_recent_form4_filters_to_ownership_forms(settings, submissions):
    responses.add(
        responses.GET, f"{DATA_HOST}/submissions/CIK0000320193.json", json=submissions
    )
    refs = recent_form4(EdgarClient(settings), 320193)

    assert [r.form for r in refs] == ["4", "4", "4/A"]  # 10-Q and 10-K excluded
    assert [r.filing_date for r in refs] == [
        date(2026, 7, 22),
        date(2026, 5, 9),
        date(2025, 11, 14),
    ]


@responses.activate
def test_amendments_can_be_excluded(settings, submissions):
    responses.add(
        responses.GET, f"{DATA_HOST}/submissions/CIK0000320193.json", json=submissions
    )
    refs = recent_form4(EdgarClient(settings), 320193, include_amendments=False)

    assert [r.form for r in refs] == ["4", "4"]


@responses.activate
def test_since_and_limit_are_applied(settings, submissions):
    responses.add(
        responses.GET, f"{DATA_HOST}/submissions/CIK0000320193.json", json=submissions
    )
    client = EdgarClient(settings)

    assert len(recent_form4(client, 320193, since=date(2026, 1, 1))) == 2
    assert len(recent_form4(client, 320193, limit=1)) == 1


def test_urls_are_built_from_the_accession_number():
    ref = FilingRef(
        cik="0000320193",
        accession_number="0001127602-26-021432",
        form="4",
        filing_date=date(2026, 7, 22),
        report_date=date(2026, 7, 20),
        primary_document="xslF345X05/wf-form4_176331000012345.xml",
    )
    base = f"{WWW_HOST}/Archives/edgar/data/320193/000112760226021432"

    assert ref.index_url == f"{base}/0001127602-26-021432-index.htm"
    assert ref.document_url == f"{base}/xslF345X05/wf-form4_176331000012345.xml"
    # the XSL wrapper is stripped to reach the machine-readable XML
    assert ref.xml_url == f"{base}/wf-form4_176331000012345.xml"


# -- parsing ---------------------------------------------------------------


def test_parses_issuer_and_owner(form4_xml):
    filing = parse_form4_xml(form4_xml)

    assert filing.issuer_name == "Apple Inc."
    assert filing.issuer_ticker == "AAPL"
    assert filing.period_of_report == date(2026, 7, 20)

    owner = filing.owners[0]
    assert owner.name == "DOE JANE"
    assert owner.is_officer and not owner.is_director
    assert owner.role == "Chief Financial Officer"


def test_parses_all_transactions_across_both_tables(form4_xml):
    filing = parse_form4_xml(form4_xml)

    assert [t.code for t in filing.transactions] == ["P", "F", "M"]
    assert [t.is_derivative for t in filing.transactions] == [False, False, True]


def test_conviction_buy_is_isolated_from_compensation_mechanics(form4_xml):
    """An open-market purchase is signal; a tax-withholding disposal is not."""
    filing = parse_form4_xml(form4_xml)
    buys = filing.conviction_buys

    assert len(buys) == 1
    assert buys[0].code == "P"
    assert buys[0].shares == 12500
    assert buys[0].price_per_share == 214.37
    assert buys[0].value == 2679625.0
    assert buys[0].code_label == "Open-market or private purchase"


def test_net_shares_ignores_derivatives(form4_xml):
    # +12,500 bought, -4,200 withheld; the 8,000 RSU line is derivative
    assert parse_form4_xml(form4_xml).net_shares == 8300


def test_missing_price_does_not_crash_value():
    xml = """<ownershipDocument>
      <issuer><issuerName>Test Co</issuerName><issuerCik>0000000001</issuerCik></issuer>
      <nonDerivativeTable><nonDerivativeTransaction>
        <securityTitle><value>Common Stock</value></securityTitle>
        <transactionCoding><transactionCode>G</transactionCode></transactionCoding>
        <transactionAmounts>
          <transactionShares><value>500</value></transactionShares>
          <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
        </transactionAmounts>
      </nonDerivativeTransaction></nonDerivativeTable>
    </ownershipDocument>"""
    txn = parse_form4_xml(xml).transactions[0]

    assert txn.price_per_share is None
    assert txn.value is None
    assert txn.is_conviction_buy is False


def test_namespaced_xml_is_handled():
    xml = """<ownershipDocument xmlns="http://www.sec.gov/edgar/ownership">
      <issuer><issuerName>NS Co</issuerName><issuerTradingSymbol>NSC</issuerTradingSymbol></issuer>
    </ownershipDocument>"""
    assert parse_form4_xml(xml).issuer_ticker == "NSC"


# -- end to end (mocked) ---------------------------------------------------


@responses.activate
def test_fetch_form4_downloads_and_parses(settings, submissions, form4_xml):
    responses.add(
        responses.GET, f"{DATA_HOST}/submissions/CIK0000320193.json", json=submissions
    )
    client = EdgarClient(settings)
    ref = recent_form4(client, 320193, limit=1)[0]
    responses.add(responses.GET, ref.xml_url, body=form4_xml)

    filing = fetch_form4(client, ref)

    assert filing.issuer_ticker == "AAPL"
    assert filing.ref is ref
    assert filing.footnotes[0].startswith("Shares withheld")


@responses.activate
def test_utf8_names_survive_a_missing_charset_header(settings, submissions):
    """EDGAR serves text/xml with no charset; requests then decodes as latin-1."""
    responses.add(
        responses.GET, f"{DATA_HOST}/submissions/CIK0000320193.json", json=submissions
    )
    client = EdgarClient(settings)
    ref = recent_form4(client, 320193, limit=1)[0]

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<ownershipDocument><issuer><issuerName>Sociéte Générale</issuerName>"
        "</issuer></ownershipDocument>"
    ).encode("utf-8")
    responses.add(
        responses.GET, ref.xml_url, body=xml, content_type="text/xml"
    )

    assert fetch_form4(client, ref).issuer_name == "Sociéte Générale"
