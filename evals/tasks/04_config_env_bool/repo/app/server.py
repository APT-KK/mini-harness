from app.config import load_config
from app.routes import ROUTES


def create_server(env=None):
    cfg = load_config(env)
    return {"port": cfg["port"], "debug": cfg["debug"], "routes": list(ROUTES)}
