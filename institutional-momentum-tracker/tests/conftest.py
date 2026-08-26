import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def submissions() -> dict:
    return json.loads((FIXTURES / "submissions_sample.json").read_text())


@pytest.fixture
def form4_xml() -> str:
    return (FIXTURES / "form4_sample.xml").read_text()


@pytest.fixture
def settings():
    from momentum.config import Settings

    # rate_limit set high so the limiter does not slow the suite down
    return Settings(user_agent="Test Harness test@example.org", rate_limit_per_sec=10)
