import pytest
from duration import parse_duration

@pytest.mark.parametrize("s,expected", [
    ("1h30m", 5400), ("45s", 45), ("2h", 7200), ("1h5m10s", 3910), (" 10M ", 600), ("90m", 5400),
])
def test_valid(s, expected):
    assert parse_duration(s) == expected

@pytest.mark.parametrize("s", ["abc", "10x", "", "   ", "5s1h", "h"])
def test_invalid(s):
    with pytest.raises(ValueError):
        parse_duration(s)
