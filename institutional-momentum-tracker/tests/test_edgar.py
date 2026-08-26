import pytest
import responses

from momentum.edgar import DATA_HOST, EdgarClient, SecBlockedError, SecRequestError


def test_pad_cik_variants():
    assert EdgarClient.pad_cik(320193) == "0000320193"
    assert EdgarClient.pad_cik("320193") == "0000320193"
    assert EdgarClient.pad_cik("0000320193") == "0000320193"
    assert EdgarClient.pad_cik("CIK0000320193") == "0000320193"
    with pytest.raises(ValueError):
        EdgarClient.pad_cik("AAPL")


@responses.activate
def test_user_agent_is_sent_on_every_request(settings, submissions):
    responses.add(
        responses.GET,
        f"{DATA_HOST}/submissions/CIK0000320193.json",
        json=submissions,
    )
    EdgarClient(settings).get_submissions(320193)

    sent = responses.calls[0].request.headers["User-Agent"]
    assert sent == "Test Harness test@example.org"
    assert "gzip" in responses.calls[0].request.headers["Accept-Encoding"]


@responses.activate
def test_403_raises_immediately_without_retrying(settings):
    """A 403 from the SEC means bad User-Agent or a block; retrying deepens it."""
    url = f"{DATA_HOST}/submissions/CIK0000320193.json"
    responses.add(responses.GET, url, status=403)

    with pytest.raises(SecBlockedError, match="User-Agent"):
        EdgarClient(settings).get_submissions(320193)

    assert len(responses.calls) == 1


@responses.activate
def test_429_is_retried_then_succeeds(settings, submissions, monkeypatch):
    monkeypatch.setattr("momentum.edgar.time.sleep", lambda _s: None)
    url = f"{DATA_HOST}/submissions/CIK0000320193.json"
    responses.add(responses.GET, url, status=429)
    responses.add(responses.GET, url, json=submissions)

    result = EdgarClient(settings).get_submissions(320193)

    assert result["name"] == "Apple Inc."
    assert len(responses.calls) == 2


@responses.activate
def test_gives_up_after_max_retries(settings, monkeypatch):
    monkeypatch.setattr("momentum.edgar.time.sleep", lambda _s: None)
    url = f"{DATA_HOST}/submissions/CIK0000320193.json"
    responses.add(responses.GET, url, status=503)

    with pytest.raises(SecRequestError, match="Giving up"):
        EdgarClient(settings, max_retries=2).get_submissions(320193)

    assert len(responses.calls) == 3


def test_rate_limiter_spaces_requests():
    from momentum.edgar import _RateLimiter

    limiter = _RateLimiter(per_sec=20)  # 50ms apart
    import time

    start = time.monotonic()
    for _ in range(3):
        limiter.acquire()
    assert time.monotonic() - start >= 0.09  # two enforced gaps
