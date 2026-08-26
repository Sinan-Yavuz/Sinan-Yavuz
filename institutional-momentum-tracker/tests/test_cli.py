import json

import responses

import fetch_form4 as cli
from momentum.edgar import DATA_HOST


def _stub_sec(submissions, form4_xml, monkeypatch, settings):
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    responses.add(
        responses.GET, f"{DATA_HOST}/submissions/CIK0000320193.json", json=submissions
    )
    responses.add(
        responses.GET,
        "https://www.sec.gov/Archives/edgar/data/320193/000112760226021432/wf-form4_176331000012345.xml",
        body=form4_xml,
    )


@responses.activate
def test_text_output_flags_the_open_market_buy(
    capsys, monkeypatch, settings, submissions, form4_xml
):
    _stub_sec(submissions, form4_xml, monkeypatch, settings)

    assert cli.main(["--cik", "320193", "--limit", "1"]) == 0

    out = capsys.readouterr().out
    assert "Apple Inc. (AAPL)" in out
    assert "DOE JANE [Chief Financial Officer]" in out
    assert "OPEN MARKET BUY" in out
    assert "$2,679,625" in out


@responses.activate
def test_json_output_is_machine_readable(
    capsys, monkeypatch, settings, submissions, form4_xml
):
    _stub_sec(submissions, form4_xml, monkeypatch, settings)

    assert cli.main(["--cik", "320193", "--limit", "1", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["issuer_ticker"] == "AAPL"
    assert payload[0]["transactions"][0]["code"] == "P"
    assert payload[0]["ref"]["filing_date"] == "2026-07-22"


@responses.activate
def test_no_detail_lists_without_downloading_documents(
    capsys, monkeypatch, settings, submissions, form4_xml
):
    _stub_sec(submissions, form4_xml, monkeypatch, settings)

    assert cli.main(["--cik", "320193", "--no-detail"]) == 0

    assert len(responses.calls) == 1  # submissions only, no XML fetches
    assert "0001127602-26-021432" in capsys.readouterr().out


def test_missing_user_agent_exits_with_config_error(capsys, monkeypatch):
    from momentum.config import ConfigError

    def boom():
        raise ConfigError("SEC_USER_AGENT is empty.")

    monkeypatch.setattr(cli, "load_settings", boom)

    assert cli.main(["--cik", "320193"]) == 2
    assert "SEC_USER_AGENT is empty" in capsys.readouterr().err
