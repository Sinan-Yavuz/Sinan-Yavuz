"""Configuration loading and SEC compliance validation.

The single most important thing this module does is refuse to run without a
valid ``User-Agent``. The SEC does not warn you first -- an anonymous or
placeholder User-Agent gets the source IP blocked, and the block is not
instant to lift. Failing loudly at startup is much cheaper than failing at
request time.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

try:  # python-dotenv is convenient but not required
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - exercised only without the extra
    pass


# Deliberately permissive: we are checking "did a human put a real address
# here", not validating deliverability per RFC 5322.
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")

# Values people leave behind after copy-pasting the SEC's own example.
_PLACEHOLDERS = (
    "sample company name",
    "admincontact@sampledomain.com",
    "your name",
    "you@example.com",
    "email@host",
    "name@example.com",
)


class ConfigError(RuntimeError):
    """Raised when the environment is not safe to make SEC requests with."""


def validate_user_agent(user_agent: str) -> str:
    """Return ``user_agent`` if it satisfies the SEC's declared-contact rule.

    The SEC asks for a company or personal name *and* a contact email address
    in the same header, e.g. ``"Sample Company Name AdminContact@domain.com"``.
    """
    ua = (user_agent or "").strip()
    if not ua:
        raise ConfigError(
            "SEC_USER_AGENT is empty. The SEC EDGAR APIs require a User-Agent "
            'containing your name and email, e.g. "Jane Doe jane@example.com". '
            "Requests without one get the source IP blocked. "
            "Copy .env.example to .env and fill it in."
        )

    match = _EMAIL_RE.search(ua)
    if not match:
        raise ConfigError(
            f"SEC_USER_AGENT ({ua!r}) has no email address in it. "
            'Use the form "Name email@domain.com".'
        )

    # A name is whatever precedes the email; the SEC wants both parts present.
    name = ua[: match.start()].strip(" ,-")
    if not name:
        raise ConfigError(
            f"SEC_USER_AGENT ({ua!r}) is only an email address. "
            'Prefix it with your name or company: "Name email@domain.com".'
        )

    lowered = ua.lower()
    if any(placeholder in lowered for placeholder in _PLACEHOLDERS):
        raise ConfigError(
            f"SEC_USER_AGENT ({ua!r}) still contains placeholder text. "
            "Replace it with your real name and email."
        )

    return ua


@dataclass(frozen=True)
class Settings:
    """Runtime settings, validated at construction."""

    user_agent: str
    rate_limit_per_sec: float = 5.0
    mode: str = "alert"

    def __post_init__(self) -> None:
        validate_user_agent(self.user_agent)
        if not 0 < self.rate_limit_per_sec <= 10:
            raise ConfigError(
                "SEC_RATE_LIMIT_PER_SEC must be in (0, 10]; the SEC's published "
                f"ceiling is 10 requests/second, got {self.rate_limit_per_sec}."
            )
        if self.mode not in ("alert", "trade"):
            raise ConfigError(
                f"MOMENTUM_MODE must be 'alert' or 'trade', got {self.mode!r}."
            )

    @property
    def may_place_orders(self) -> bool:
        """Whether this process is permitted to place orders at all.

        Read by anything that talks to a broker. Defaults to False so that a
        misconfigured or partially configured environment can only ever watch.
        """
        return self.mode == "trade"


def load_settings() -> Settings:
    """Build :class:`Settings` from the environment, raising on bad config."""
    return Settings(
        user_agent=os.getenv("SEC_USER_AGENT", ""),
        rate_limit_per_sec=float(os.getenv("SEC_RATE_LIMIT_PER_SEC", "5")),
        mode=os.getenv("MOMENTUM_MODE", "alert").strip().lower(),
    )
