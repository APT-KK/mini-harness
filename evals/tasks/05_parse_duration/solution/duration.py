import re

_PATTERN = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")


def parse_duration(text):
    """Parse strings like '1h30m', '45s', '2h', '1h5m10s' into seconds."""
    text = text.strip().lower()
    m = _PATTERN.fullmatch(text)
    if not text or not m or not any(m.groups()):
        raise ValueError(f"invalid duration: {text!r}")
    h, mi, s = (int(g) if g else 0 for g in m.groups())
    return h * 3600 + mi * 60 + s
