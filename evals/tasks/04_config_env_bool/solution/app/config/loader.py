import os

from .defaults import DEFAULTS


def _coerce(value, default):
    if isinstance(default, bool):
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        return int(value)
    return value


def load_config(env=None):
    """Start from DEFAULTS and apply APP_<KEY> environment overrides."""
    env = os.environ if env is None else env
    cfg = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        env_key = "APP_" + key.upper()
        if env_key in env:
            cfg[key] = _coerce(env[env_key], default)
    return cfg
