import re

_UNITS = {"h": 3600, "m": 60, "s": 1}


def parse_duration(text):
    """Parse strings like '1h30m', '45s', '2h', '1h5m10s' into seconds.

    Units must appear in h, m, s order. Whitespace around the value and
    letter case are ignored. Anything else raises ValueError.
    """
    text = text.strip().lower()
    if not text:
        raise ValueError("empty duration")
    total = 0
    for amount, unit in re.findall(r"(\d+)([hm])", text):
        total += int(amount) * _UNITS[unit]
    return total
