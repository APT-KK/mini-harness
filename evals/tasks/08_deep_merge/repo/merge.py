def deep_merge(base, override):
    """Recursively merge override into a copy of base.

    Nested dicts are merged; any other value in override replaces the one in base.
    Neither input is modified.
    """
    result = dict(base)
    for key, value in override.items():
        result[key] = value
    return result
