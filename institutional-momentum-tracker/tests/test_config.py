import pytest

from momentum.config import ConfigError, Settings, validate_user_agent


@pytest.mark.parametrize(
    "ua",
    [
        "Sinan Yavuz yavuzsinan@gmail.com",
        "Acme Research LLC ops@acme.io",
        "Jane Doe, jane.doe@sub.domain.co.uk",
    ],
)
def test_accepts_compliant_user_agents(ua):
    assert validate_user_agent(ua) == ua


@pytest.mark.parametrize(
    "ua",
    [
        "",                                   # missing entirely -> instant IP block
        "python-requests/2.31.0",             # library default, no contact
        "Mozilla/5.0",                        # browser spoof, no contact
        "jane@example.org",                   # email but no name
        "Sample Company Name AdminContact@sampledomain.com",  # SEC's own placeholder
    ],
)
def test_rejects_non_compliant_user_agents(ua):
    with pytest.raises(ConfigError):
        validate_user_agent(ua)


def test_rate_limit_ceiling_enforced():
    with pytest.raises(ConfigError):
        Settings(user_agent="Jane Doe jane@example.org", rate_limit_per_sec=25)


def test_alert_mode_is_the_default_and_cannot_trade():
    settings = Settings(user_agent="Jane Doe jane@example.org")
    assert settings.mode == "alert"
    assert settings.may_place_orders is False


def test_trade_mode_must_be_explicit():
    settings = Settings(user_agent="Jane Doe jane@example.org", mode="trade")
    assert settings.may_place_orders is True

    with pytest.raises(ConfigError):
        Settings(user_agent="Jane Doe jane@example.org", mode="yolo")
