"""Hidden acceptance tests (the agent never sees these)."""

import pytest

from timeparse import parse_duration


@pytest.mark.parametrize("text, seconds", [
    ("2h", 7200), ("90m", 5400), ("45s", 45), ("1h30m", 5400), ("1h2m3s", 3723), ("0s", 0), ("10m5s", 605),
])
def test_valid(text, seconds):
    assert parse_duration(text) == seconds
    assert isinstance(parse_duration(text), int)


@pytest.mark.parametrize("text", ["", "abc", "1x", "h", "30m1h", "1.5h", "-1h", "1h 30m"])
def test_invalid(text):
    with pytest.raises(ValueError):
        parse_duration(text)
