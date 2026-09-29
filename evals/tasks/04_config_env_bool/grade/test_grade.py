import pytest
from app.config import load_config

@pytest.mark.parametrize("v", ["false", "0", "no", "off", "FALSE", " False "])
def test_false_values(v):
    assert load_config({"APP_DEBUG": v})["debug"] is False

@pytest.mark.parametrize("v", ["true", "1", "yes", "on", "TRUE"])
def test_true_values(v):
    assert load_config({"APP_DEBUG": v})["debug"] is True

def test_other_types():
    cfg = load_config({"APP_PORT": "9000", "APP_NAME": "api"})
    assert cfg["port"] == 9000 and cfg["name"] == "api"
    assert load_config({})["debug"] is False
